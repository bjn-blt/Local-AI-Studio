"""Explicit per-user native engine installation from pinned official archives.

List/plan never download. Install keeps a 75 GiB reserve and never starts an
engine, changes PATH, adds login items, or overwrites an existing runtime.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tarfile
import urllib.parse
import urllib.request
import uuid
import zipfile

from bootstrap import GIB, SOURCE, digest, json_write, manifest, platform_id, safe_name, unredirected


def runtime_manifest(root):
    data = json.loads((Path(root)/'configs/native-runtime-downloads.json').read_text(encoding='utf-8'))
    if data.get('schema') != 1:
        raise ValueError('Unsupported runtime download manifest')
    return data['runtimes']


def plan_runtime(identifier, root=SOURCE):
    runtimes = runtime_manifest(root)
    if identifier not in runtimes:
        raise ValueError('Unknown native runtime')
    runtime = runtimes[identifier]
    target = platform_id()
    if target not in runtime['platforms']:
        raise ValueError('Runtime is unavailable on this platform')
    item = runtime['platforms'][target]
    if not item['url'].startswith('https://github.com/') or not item['sha256'] or item['bytes'] > 10*GIB:
        raise ValueError('Runtime download is outside the reviewed limits')
    return {'id': identifier, 'version': runtime['version'], 'platform': target,
        'download_bytes': item['bytes'], 'unpacked_limit_bytes': runtime['unpacked_limit_bytes'],
        'license': runtime['license'], 'license_url': runtime['license_url'], 'provenance': runtime['provenance'],
        'destination': str(Path(root)/'apps/native'/identifier/runtime['version']),
        'models_included': False, 'automatic_start': False}


def download(item, root, *, opener=urllib.request.urlopen, progress=None):
    directory = unredirected(Path(root)/'downloads/native')
    directory.mkdir(parents=True, exist_ok=True)
    target = unredirected(directory/item['filename'])
    if target.exists():
        if target.is_file() and target.stat().st_size == item['bytes'] and digest(target) == item['sha256']:
            return target
        raise ValueError('Existing runtime archive differs from its pin; preserved: '+str(target))
    temporary = target.with_name(target.name+'.partial-'+uuid.uuid4().hex)
    request = urllib.request.Request(item['url'], headers={'User-Agent': 'Local-AI-Studio-native-installer'})
    try:
        with opener(request, timeout=60) as response, temporary.open('xb') as output:
            if urllib.parse.urlsplit(response.geturl()).scheme != 'https':
                raise ValueError('Runtime download redirected away from HTTPS')
            checksum = hashlib.sha256()
            count = 0
            while True:
                block = response.read(1024**2)
                if not block:
                    break
                count += len(block)
                if count > item['bytes']:
                    raise ValueError('Runtime download exceeded the pinned size')
                if shutil.disk_usage(directory).free < 75*GIB:
                    raise RuntimeError('Runtime download reached the free-disk reserve')
                checksum.update(block)
                output.write(block)
                if progress:
                    progress({'stage': 'download', 'bytes': count, 'total': item['bytes']})
            if count != item['bytes'] or checksum.hexdigest() != item['sha256']:
                raise ValueError('Runtime download size/SHA-256 mismatch')
        if target.exists():
            raise FileExistsError('A runtime archive appeared during the download')
        temporary.rename(target)
        return target
    finally:
        temporary.unlink(missing_ok=True)


def extract_archive(archive, destination, *, limit=8*GIB):
    """Bounded streaming extraction; links only within this NEW private tree."""
    destination = unredirected(destination)
    if destination.exists():
        raise FileExistsError('Runtime extraction target exists')
    destination.mkdir(parents=True)
    total = 0
    count = 0
    folded = set()
    links = []

    def admission(name, size):
        nonlocal total, count
        name = name.rstrip('/')
        if name == '.':
            return None
        while name.startswith('./'):
            name = name[2:]
        name = str(safe_name(name))
        if name.casefold() in folded:
            raise ValueError('Duplicate runtime archive entry')
        folded.add(name.casefold())
        total += size
        count += 1
        if total > limit or count > 100000 or size < 0:
            raise ValueError('Runtime archive exceeded its bounded size/count')
        return destination/name

    try:
        if str(archive).endswith('.zip'):
            with zipfile.ZipFile(archive) as entries:
                for info in entries.infolist():
                    path = admission(info.filename, info.file_size)
                    if path is None:
                        continue
                    if stat.S_ISLNK(info.external_attr >> 16):
                        raise ValueError('ZIP runtime links are unsupported')
                    if info.is_dir():
                        path.mkdir(parents=True, exist_ok=True)
                        continue
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with entries.open(info) as reader, path.open('xb') as writer:
                        shutil.copyfileobj(reader, writer, 1024**2)
        else:
            with contextlib.ExitStack() as stack:
                if str(archive).endswith('.tar.zst'):
                    import zstandard
                    raw = stack.enter_context(Path(archive).open('rb'))
                    reader = stack.enter_context(zstandard.ZstdDecompressor().stream_reader(raw))
                    entries = stack.enter_context(tarfile.open(fileobj=reader, mode='r|'))
                else:
                    entries = stack.enter_context(tarfile.open(archive, mode='r|gz'))
                for info in entries:
                    path = admission(info.name, info.size)
                    if path is None:
                        continue
                    if info.isdir():
                        path.mkdir(parents=True, exist_ok=True)
                        continue
                    if info.issym() or info.islnk():
                        # Defer links until regular files are complete. Never traverse links while extracting.
                        target_name = str(safe_name(info.linkname))
                        linked = path.parent/target_name if info.issym() else destination/target_name
                        if not linked.resolve().is_relative_to(destination.resolve()):
                            raise ValueError('Runtime archive link escapes the private runtime')
                        links.append((path, linked, info.issym(), info.linkname))
                        continue
                    if not info.isfile() or info.issparse():
                        raise ValueError('Runtime archive contains a device/special/sparse file')
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with entries.extractfile(info) as reader, path.open('xb') as writer:
                        shutil.copyfileobj(reader, writer, 1024**2)
                    path.chmod(0o755 if info.mode & 0o111 else 0o644)
            for path, target, symbolic, original in links:
                path.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists() or not target.resolve().is_relative_to(destination.resolve()):
                    raise ValueError('Runtime archive has an unresolved/outside link')
                if symbolic:
                    path.symlink_to(original, target_is_directory=target.is_dir())
                else:
                    os.link(target, path)
        return {'files': count, 'logical_bytes': total}
    except BaseException:
        # Only the exact fresh staging tree created above, never an installed runtime.
        shutil.rmtree(destination)
        raise


def install_runtime(identifier, root=SOURCE, *, accept=False, progress=None):
    if not accept:
        raise PermissionError('Inspect the runtime plan/license and explicitly accept installation')
    root = unredirected(Path(root).resolve())
    plan = plan_runtime(identifier, root)
    runtime = runtime_manifest(root)[identifier]
    item = runtime['platforms'][plan['platform']]
    target = unredirected(Path(plan['destination']))
    receipt_path = unredirected(root/'state/native-runtimes'/(identifier+'.json'))
    config_path = unredirected(root/'configs/native-runtime.json')
    config = json.loads(config_path.read_text(encoding='utf-8')) if config_path.is_file() else {'schema': 1, 'backend': 'auto', 'executables': {}}
    if config.get('schema') != 1 or not isinstance(config.get('executables'), dict):
        raise ValueError('Existing native runtime configuration is invalid; preserved')
    existing = config['executables'].get(identifier)

    def register(executable):
        if existing and Path(existing).resolve() != executable.resolve():
            raise ValueError('An existing runtime selection is preserved. Review it before switching.')
        config['executables'][identifier] = str(executable)
        json_write(config_path, config)

    if target.exists():
        if receipt_path.is_file():
            receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            executable = unredirected(root/str(safe_name(receipt['executable'])))
            if (receipt.get('archive_sha256') == item['sha256'] and executable.is_file()
                    and digest(executable) == receipt.get('executable_sha256')):
                register(executable)
                receipt['status'] = 'installed'
                json_write(receipt_path, receipt)
                return {**plan, 'status': 'already installed', 'executable': str(executable)}
        raise FileExistsError('Existing runtime is preserved; do not overwrite it automatically')
    if existing:
        raise ValueError('An existing runtime selection is preserved. Review it before installing another copy.')
    if shutil.disk_usage(root).free < 75*GIB+item['bytes']+runtime['unpacked_limit_bytes']:
        raise RuntimeError('Runtime installation would violate the 75 GiB free-disk reserve')
    archive = download(item, root, progress=progress)
    staging = target.with_name(target.name+'.staging-'+uuid.uuid4().hex)
    try:
        extracted = extract_archive(archive, staging, limit=runtime['unpacked_limit_bytes'])
        binaries = [staging/name for name in item['executables'] if (staging/name).is_file()]
        if len(binaries) != 1:
            raise ValueError('Expected exactly one reviewed runtime executable')
        binary_relative = binaries[0].relative_to(staging)
        binaries[0].chmod(0o755)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise FileExistsError('Runtime destination appeared during installation')
        executable = target/binary_relative
        receipt = {**plan, **extracted, 'schema': 1, 'status': 'prepared', 'archive_sha256': item['sha256'],
            'executable': executable.relative_to(root).as_posix(), 'executable_sha256': digest(binaries[0])}
        # A prepared receipt lets an interrupted configuration save recover
        # without extracting/redownloading or replacing an existing runtime.
        json_write(receipt_path, receipt)
        staging.rename(target)
        register(executable)
        receipt['status'] = 'installed'
        json_write(receipt_path, receipt)
        return {**plan, 'status': 'installed', 'executable': str(executable)}
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('list', 'plan', 'install'))
    parser.add_argument('runtime', nargs='?', choices=('ollama',))
    parser.add_argument('--root', type=Path, default=SOURCE)
    parser.add_argument('--accept', action='store_true')
    args = parser.parse_args()
    if args.action == 'list':
        result = [plan_runtime(key, args.root) for key in runtime_manifest(args.root)]
    elif not args.runtime:
        parser.error('Choose a runtime')
    elif args.action == 'plan':
        result = plan_runtime(args.runtime, args.root)
    else:
        result = install_runtime(args.runtime, args.root, accept=args.accept)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
