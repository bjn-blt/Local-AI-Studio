"""Per-user native installer. No administrator, shell-profile or global Python changes.

This installs the software core. Optional engines and models are explicit packs;
no model weights, existing applications or system services are installed here.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
import zipfile

GIB = 1024 ** 3
SOURCE = Path(__file__).resolve().parents[2]
RECEIPT = 'state/native-install.json'
MUTABLE = {'apps', 'environments', 'models', 'outputs', 'inputs', 'cache', 'logs', 'state', 'backups', 'downloads', 'dist'}


def platform_id(system=None, machine=None):
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    arch = {'amd64': 'x86_64', 'x86_64': 'x86_64', 'aarch64': 'arm64', 'arm64': 'arm64'}.get(machine)
    os_id = {'Windows': 'windows', 'Darwin': 'macos', 'Linux': 'linux'}.get(system)
    value = f'{os_id}-{arch}'
    if value not in ('windows-x86_64', 'macos-x86_64', 'macos-arm64', 'linux-x86_64', 'linux-arm64'):
        raise RuntimeError('Unsupported native platform: '+system+' / '+machine)
    return value


def default_home(system=None, environ=None):
    env = os.environ if environ is None else environ
    system = system or platform.system()
    user = Path(env.get('HOME') or env.get('USERPROFILE') or Path.home())
    if system == 'Windows':
        return Path(env.get('LOCALAPPDATA') or user/'AppData/Local')/'Local AI Studio'
    if system == 'Darwin':
        return user/'Library/Application Support/Local AI Studio'
    if system == 'Linux':
        return Path(env.get('XDG_DATA_HOME') or user/'.local/share')/'local-ai-studio'
    raise RuntimeError('Unsupported operating system')


def safe_name(name):
    if not isinstance(name, str) or not name or '\\' in name or ':' in name or name.startswith('/'):
        raise ValueError('Unsafe package path')
    relative = PurePosixPath(name)
    if str(relative) != name or any(p in ('.', '..', '') or p.endswith((' ', '.')) for p in relative.parts):
        raise ValueError('Unsafe package path')
    if re.search(r'[<>"|?*\x00-\x1f]', name):
        raise ValueError('Unsafe package path')
    reserved = {'CON', 'PRN', 'AUX', 'NUL'} | {f'{p}{i}' for p in ('COM', 'LPT') for i in range(1, 10)}
    if any(p.split('.')[0].upper() in reserved for p in relative.parts):
        raise ValueError('Unsafe package path')
    return relative


def unredirected(path):
    path = Path(path).absolute()
    for ancestor in (path, *path.parents):
        if ancestor.exists() and (ancestor.is_symlink() or bool(getattr(ancestor.lstat(), 'st_file_attributes', 0) & 0x400)):
            raise ValueError('Install paths cannot contain symbolic links or junctions: '+str(ancestor))
    return path


def digest(path):
    with Path(path).open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def json_write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name+'.tmp-'+uuid.uuid4().hex)
    try:
        with temporary.open('x', encoding='utf-8', newline='\n') as file:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.write('\n')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def manifest(source):
    value = json.loads((source/'configs/native-platforms.json').read_text(encoding='utf-8'))
    if value.get('schema') != 1 or not re.fullmatch(r'\d+\.\d+\.\d+(?:-[a-z0-9.]+)?', value.get('version', '')):
        raise ValueError('Invalid native platform manifest')
    return value


def source_files(source, *, checkout=False):
    """Release trees verify every member; checkouts use the reviewed source export."""
    package = source/'package-manifest.json'
    if package.is_file():
        data = json.loads(package.read_text(encoding='utf-8'))
        if data.get('schema') != 1 or data.get('profile') not in ('public-source', 'native-source'):
            raise ValueError('Install from a native/source release, not the private Windows offline package')
        result = {}
        folded = set()
        for entry in data['entries']:
            name = str(safe_name(entry['path']))
            if name.casefold() in folded:
                raise ValueError('Duplicate source package path')
            folded.add(name.casefold())
            path = unredirected(source/name)
            if not path.is_file() or path.stat().st_size != entry['bytes'] or digest(path) != entry['sha256']:
                raise ValueError('Source release failed integrity: '+name)
            if name.startswith('native-tools/'):
                continue
            result[name] = path
        return result
    if not checkout:
        raise ValueError('Missing release manifest; use --source-checkout only for a trusted source checkout')
    path = source/'scripts/release/build_package.py'
    module_spec = importlib.util.spec_from_file_location('studio_package_builder', path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module.collect(source, 'public-source')


def safe_extract(package, target):
    """Extract a verified source ZIP to a NEW folder; never use extractall."""
    target = unredirected(target)
    if target.exists():
        raise FileExistsError('Extraction target already exists')
    with zipfile.ZipFile(package) as archive:
        infos = archive.infolist()
        names = [str(safe_name(i.filename)) for i in infos]
        if len(names) != len(set(n.casefold() for n in names)):
            raise ValueError('Duplicate archive path')
        data = json.loads(archive.read('package-manifest.json').decode('utf-8'))
        if data.get('profile') not in ('public-source', 'native-source'):
            raise ValueError('Not a native source package')
        expected = {item['path']: item for item in data['entries']}
        if len(expected) != len(data['entries']) or set(names) != set(expected) | {'package-manifest.json'}:
            raise ValueError('Archive inventory mismatch')
        if sum(i.file_size for i in infos) > 512 * 1024 ** 2:
            raise ValueError('Source archive exceeds the bounded extraction limit')
        for info in infos:
            if info.is_dir() or stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError('Archive contains a link/directory member')
            if info.filename in expected and info.file_size != expected[info.filename]['bytes']:
                raise ValueError('Archive size mismatch')
        target.mkdir(parents=True)
        try:
            for info in infos:
                destination = target/info.filename
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as reader, destination.open('xb') as writer:
                    shutil.copyfileobj(reader, writer, 1024 ** 2)
                if info.filename in expected and digest(destination) != expected[info.filename]['sha256']:
                    raise ValueError('Archive hash mismatch')
                if info.filename.endswith(('.sh', '.command')):
                    destination.chmod(0o755)
        except BaseException:
            # Exact new extraction directory, with no preexisting user files.
            shutil.rmtree(target)
            raise
    return data


def installation_plan(source, home, *, checkout=False):
    source, home = Path(source).resolve(), unredirected(home)
    if home == source or source.is_relative_to(home):
        raise ValueError('Install into a separate per-user folder, not over the source/workstation')
    config = manifest(source)
    target = platform_id()
    package = source/'package-manifest.json'
    if package.is_file():
        release = json.loads(package.read_text(encoding='utf-8'))
        if release.get('profile') == 'native-source' and release.get('platform') not in (None, 'cross-platform', target):
            raise ValueError('Choose the native release archive for this computer: '+target)
    files = source_files(source, checkout=checkout)
    total = sum(len(v) if isinstance(v, bytes) else v.stat().st_size for v in files.values())
    return config, files, {'platform': target, 'version': config['version'], 'home': str(home),
        'files': len(files), 'source_bytes': total, 'uv_archive_bytes': config['uv'][target]['bytes'],
        'core_wheel_maximum_bytes': sum(d['maximum_wheel_bytes'] for d in config['core_dependencies'].values()),
        'python': config['python'], 'minimum_free_disk_gib': config['minimum_free_disk_gib'],
        'python_download_note': 'Pinned uv manages and verifies CPython 3.12.15; allow up to 200 MiB for Python downloads/unpacking.',
        'models_included': False, 'system_changes': False}


def write_launchers(home, python, system=None):
    system = system or platform.system()
    launcher = home/'scripts/automation/native_services.py'
    result = []
    if system == 'Windows':
        # Keep .cmd bytes ASCII, so non-ASCII Windows account/folder names do
        # not depend on the user's current console code page.
        relative_python = Path(python).relative_to(home).as_posix().replace('/', '\\')
        if any(c in relative_python for c in '%!\r\n'):
            raise ValueError('Unsupported Windows interpreter path')
        for title, action in (('Start Local AI Studio', 'start'), ('Stop Local AI Studio', 'stop')):
            # No delayed expansion and no Start-Process tree-bound service launch.
            path = home/(title+'.cmd')
            path.write_text('@echo off\r\nsetlocal DisableDelayedExpansion\r\n'+
                '"%~dp0'+relative_python+'" "%~dp0scripts\\automation\\native_services.py" '+action+
                ' dashboard --root "%~dp0."'+(' --open' if action == 'start' else '')+
                '\r\nif errorlevel 1 pause\r\n', encoding='ascii', newline='')
            result.append(path.name)
    else:
        for title, action in (('Start Local AI Studio', 'start'), ('Stop Local AI Studio', 'stop')):
            args = [str(python), str(launcher), action, 'dashboard', '--root', str(home)]
            if action == 'start':
                args.append('--open')
            suffix = '.command' if system == 'Darwin' else '.sh'
            path = home/(title+suffix)
            path.write_text('#!/bin/sh\nset -eu\nexec '+shlex.join(args)+'\n', encoding='utf-8')
            path.chmod(0o755)
            result.append(path.name)
        if system == 'Darwin':
            app = home/'Local AI Studio.app/Contents'
            (app/'MacOS').mkdir(parents=True, exist_ok=True)
            executable = app/'MacOS/studio'
            executable.write_text('#!/bin/sh\nset -eu\nexec '+shlex.join([str(python), str(launcher), 'start', 'dashboard', '--root', str(home), '--open'])+'\n', encoding='utf-8')
            executable.chmod(0o755)
            import plistlib
            (app/'Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': 'local.ai.studio',
                'CFBundleName': 'Local AI Studio', 'CFBundleDisplayName': 'Local AI Studio',
                'CFBundleExecutable': 'studio', 'CFBundlePackageType': 'APPL', 'LSUIElement': True}))
            result.append('Local AI Studio.app')
        else:
            # This launcher is kept inside the installation; no unapproved desktop/menu modifications.
            def desktop_quote(value):
                value = str(value)
                if '\n' in value or '\r' in value:
                    raise ValueError('Invalid desktop launcher path')
                return '"'+value.replace('\\', '\\\\').replace('"', '\\"').replace('`', '\\`').replace('$', '\\$').replace('%', '%%')+'"'
            path = home/'Local AI Studio.desktop'
            args = [str(python), str(launcher), 'start', 'dashboard', '--root', str(home), '--open']
            path.write_text('[Desktop Entry]\nType=Application\nName=Local AI Studio\nComment=Local models and workflows\nExec='+
                ' '.join(desktop_quote(v) for v in args)+'\nTerminal=false\nCategories=Development;Science;\n', encoding='utf-8')
            path.chmod(0o755)
            result.append(path.name)
    return result


def install(source, home, uv, *, accept=False, checkout=False, resume=False, run=subprocess.run, reserve_bytes=None):
    if not accept:
        raise PermissionError('Read docs/native-installation.md and pass --accept to install dependencies into this per-user folder')
    config, files, plan = installation_plan(source, home, checkout=checkout)
    home = unredirected(home)
    old = None
    if home.exists() and any(home.iterdir()):
        receipt = home/RECEIPT
        if resume and receipt.is_file():
            old = json.loads(receipt.read_text(encoding='utf-8'))
        if not old or old.get('schema') != 1 or old.get('status') != 'incomplete' or old.get('version') != config['version']:
            raise FileExistsError('Existing installation/workstation is preserved. Use a new --home; --resume only repairs an incomplete matching install.')
        for name, expected in old.get('source_sha256', {}).items():
            path = unredirected(home/str(safe_name(name)))
            if path.exists() and (not path.is_file() or digest(path) != expected):
                raise ValueError('Incomplete install source changed; refusing to overwrite: '+name)
    ancestor = home
    while not ancestor.exists():
        ancestor = ancestor.parent
    required = config['minimum_free_disk_gib']*GIB if reserve_bytes is None else reserve_bytes
    if shutil.disk_usage(ancestor).free < required+plan['source_bytes']+512*1024**2:
        raise RuntimeError('Installation would violate the free-disk reserve')
    uv = Path(uv).resolve()
    if not uv.is_file():
        raise FileNotFoundError('Provide the verified bundled uv executable with --uv')
    version = run([str(uv), '--version'], check=True, capture_output=True, text=True).stdout.strip()
    if not version.startswith('uv '+config['uv_version']+' ') and version != 'uv '+config['uv_version']:
        raise ValueError('uv version differs from the pinned native manifest')
    home.mkdir(parents=True, exist_ok=True)
    recorded = {name: hashlib.sha256(value).hexdigest() if isinstance(value, bytes) else digest(value)
        for name, value in files.items() if name not in ('Start Local AI Studio.cmd', 'Stop Local AI Studio.cmd')}
    receipt = {'schema': 1, 'version': config['version'], 'platform': plan['platform'], 'status': 'incomplete',
        'created': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'source_sha256': recorded,
        'uv_archive_sha256': config['uv'][plan['platform']]['sha256'], 'uv_executable_sha256': digest(uv),
        'models_included': False, 'system_changes': False}
    # Save ownership before copying, so a stopped source copy can resume.
    json_write(home/RECEIPT, receipt)
    for name, value in files.items():
        # Never copy old workstation launchers into a native install; generated below.
        if name in ('Start Local AI Studio.cmd', 'Stop Local AI Studio.cmd'):
            continue
        destination = unredirected(home/str(safe_name(name)))
        content = value if isinstance(value, bytes) else value.read_bytes()
        if hashlib.sha256(content).hexdigest() != recorded[name]:
            raise ValueError('Source changed while it was being installed: '+name)
        if destination.exists():
            if not resume or digest(destination) != hashlib.sha256(content).hexdigest():
                raise FileExistsError('Install refuses to overwrite an existing file: '+name)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open('xb') as file:
                file.write(content)
        if name.endswith(('.sh', '.command')):
            destination.chmod(0o755)
    target_uv = home/'apps/uv'/('uv.exe' if platform.system() == 'Windows' else 'uv')
    target_uv.parent.mkdir(parents=True, exist_ok=True)
    if target_uv.exists() and digest(target_uv) != digest(uv):
        raise ValueError('Existing private uv executable changed')
    if not target_uv.exists():
        shutil.copyfile(uv, target_uv)
        target_uv.chmod(0o755)
    environment = {**os.environ, 'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1',
        'UV_NO_CONFIG': '1', 'UV_PYTHON_INSTALL_DIR': str(home/'apps/python'),
        'UV_CACHE_DIR': str(home/'cache/uv'), 'UV_PYTHON_INSTALL_BIN': '0',
        'UV_PYTHON_PREFERENCE': 'only-managed', 'LOCAL_AI_STUDIO_HOME': str(home)}
    command = [str(target_uv), '--no-config']
    run(command+['python', 'install', '--no-bin', config['python']], cwd=home, env=environment, check=True)
    found = run(command+['python', 'find', config['python']], cwd=home, env=environment,
        check=True, capture_output=True, text=True).stdout.strip()
    interpreter = Path(found).resolve()
    if not interpreter.is_relative_to((home/'apps/python').resolve()):
        raise ValueError('Managed Python escaped the private installation tree')
    venv = home/'environments/studio'
    python = venv/('Scripts/python.exe' if platform.system() == 'Windows' else 'bin/python')
    if not python.is_file():
        run(command+['venv', '--python', str(interpreter), str(venv)], cwd=home, env=environment, check=True)
    run(command+['pip', 'sync', '--python', str(python), '--require-hashes', '--only-binary', ':all:',
        str(home/'configs/native-core-requirements.lock')], cwd=home, env=environment, check=True)
    run([str(python), '-B', '-c', 'import psutil, numpy, PIL; import sqlite3; print("Studio core dependencies ready")'],
        cwd=home, env=environment, check=True)
    for name in ('models', 'outputs', 'logs', 'cache', 'state'):
        unredirected(home/name).mkdir(exist_ok=True)
    receipt['launchers'] = write_launchers(home, python)
    receipt['status'] = 'installed'
    receipt['completed'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    json_write(home/RECEIPT, receipt)
    return {**plan, 'status': 'installed', 'launchers': receipt['launchers'],
        'next': 'Use the Start Local AI Studio launcher. Install optional model packs explicitly; see docs/native-installation.md.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('plan', 'install', 'extract'))
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--home', type=Path, default=default_home())
    parser.add_argument('--uv', type=Path)
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--accept', action='store_true')
    parser.add_argument('--source-checkout', action='store_true')
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    if args.action == 'extract':
        if not args.archive:
            parser.error('--archive is required')
        result = safe_extract(args.archive, args.home)
        result = {'extracted': True, 'files': len(result['entries'])}
    elif args.action == 'plan':
        result = installation_plan(args.source, args.home, checkout=args.source_checkout)[2]
    else:
        if not args.uv:
            parser.error('--uv is required; use Install.cmd or Install.sh/.command')
        result = install(args.source, args.home, args.uv, accept=args.accept, checkout=args.source_checkout, resume=args.resume)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
