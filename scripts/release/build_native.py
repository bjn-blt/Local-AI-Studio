"""Build privacy-allowlisted native preview archives, without publishing anything.

Default builds contain launchable installer scripts, not downloaded runtimes.
--bundle-uv is an explicit small pinned bootstrap download for CI/release builds.
The old Windows offline package is never opened or changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request
import uuid
import zipfile

from build_package import collect, json_bytes, relative_name, source_license, verify

ROOT = Path(__file__).resolve().parents[2]
PLATFORMS = ('windows-x86_64', 'macos-arm64', 'macos-x86_64', 'linux-x86_64', 'linux-arm64')


def fetch_uv(pin, directory):
    target = directory/pin['name']
    if target.exists():
        with target.open('rb') as file:
            checksum = hashlib.file_digest(file, 'sha256').hexdigest()
        if target.stat().st_size != pin['bytes'] or checksum != pin['sha256']:
            raise ValueError('Existing uv release asset differs from its pin')
        return target
    partial = target.with_name(target.name+'.part-'+uuid.uuid4().hex)
    try:
        request = urllib.request.Request(pin['url'], headers={'User-Agent': 'Local-AI-Studio-native-package'})
        with urllib.request.urlopen(request, timeout=60) as source, partial.open('xb') as destination:
            if not source.geturl().startswith('https://'):
                raise ValueError('Bootstrap download redirected away from HTTPS')
            checksum = hashlib.sha256()
            count = 0
            for block in iter(lambda: source.read(1024**2), b''):
                count += len(block)
                if count > pin['bytes']:
                    raise ValueError('Bootstrap download exceeded pinned size')
                checksum.update(block)
                destination.write(block)
            if count != pin['bytes'] or checksum.hexdigest() != pin['sha256']:
                raise ValueError('Bootstrap download failed size/SHA-256 verification')
        if target.exists():
            raise FileExistsError('Bootstrap artifact appeared during build')
        partial.rename(target)
        return target
    finally:
        partial.unlink(missing_ok=True)


def compile_windows_setup(source, output, *, compiler=None):
    compiler = Path(compiler or r'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe')
    if not compiler.is_file():
        raise FileNotFoundError('Windows .NET Framework C# compiler is required for the optional native Setup.exe')
    if output.exists():
        raise FileExistsError('Refusing to overwrite a compiled installer')
    subprocess.run([str(compiler), '/nologo', '/target:exe', '/platform:x64', '/optimize+',
        '/r:System.IO.Compression.dll', '/r:System.IO.Compression.FileSystem.dll',
        '/out:'+str(output), str(source/'scripts/native/NativeSetup.cs')], check=True)
    return output


def build_native(root, output, target, *, bundle_uv=False, windows_setup=None, reserve_bytes=75*1024**3):
    root, output = Path(root).resolve(), Path(output).resolve()
    if target not in PLATFORMS:
        raise ValueError('Unknown native release platform')
    if output.exists():
        raise FileExistsError('Release output already exists')
    output.parent.mkdir(parents=True, exist_ok=True)
    config = json.loads((root/'configs/native-platforms.json').read_text(encoding='utf-8'))
    selected = collect(root, 'native-source')
    license_id = source_license(root, selected)
    # Old C:\AI start/stop scripts are not the installed native launchers.
    selected.pop('Start Local AI Studio.cmd', None)
    selected.pop('Stop Local AI Studio.cmd', None)
    if windows_setup is not None:
        if target != 'windows-x86_64':
            raise ValueError('Windows Setup.exe belongs only in a Windows release')
        selected['Setup.exe'] = Path(windows_setup).resolve()
    estimated = sum(len(v) if isinstance(v, bytes) else v.stat().st_size for v in selected.values())
    if bundle_uv:
        estimated += config['uv'][target]['bytes']
    if shutil.disk_usage(output.parent).free < reserve_bytes+estimated+1024**2:
        raise RuntimeError('Native package would violate the free-disk reserve')
    with tempfile.TemporaryDirectory(prefix='studio-native-build-') as temp:
        if bundle_uv:
            pin = config['uv'][target]
            selected['native-tools/'+pin['name']] = fetch_uv(pin, Path(temp))
        entries = []
        partial = output.with_name(output.name+'.partial-'+uuid.uuid4().hex)
        try:
            with zipfile.ZipFile(partial, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                for name, value in sorted(selected.items()):
                    relative_name(name)
                    content = value if isinstance(value, bytes) else value.read_bytes()
                    info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                    info.create_system = 3
                    info.external_attr = (stat.S_IFREG | (0o755 if name.endswith(('.sh', '.command', '.exe')) else 0o644)) << 16
                    info.compress_type = zipfile.ZIP_DEFLATED
                    archive.writestr(info, content)
                    entries.append({'path': name, 'bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest()})
                manifest = {'schema': 1, 'profile': 'native-source', 'product': 'Local AI Studio',
                    'version': config['version'], 'platform': target, 'files': len(entries),
                    'logical_bytes': sum(i['bytes'] for i in entries), 'entries': entries,
                    'runtime_included': False, 'bootstrap_tool_included': bundle_uv,
                    'install_prefix': 'per-user application data', 'recipient_acceptance_required': True,
                    'source_license': license_id,
                    'redistribution_status': 'Preview build. See LICENSE and separate third-party notices.',
                    'models_included': False, 'junctions': [], 'license_notice': 'docs/release-notices.md'}
                archive.writestr('package-manifest.json', json_bytes(manifest))
            if output.exists():
                raise FileExistsError('Release output appeared during build')
            partial.rename(output)
            verified = verify(output)
            with output.open('rb') as file:
                checksum = hashlib.file_digest(file, 'sha256').hexdigest()
            sidecar = output.with_suffix(output.suffix+'.sha256')
            with sidecar.open('x', encoding='utf-8') as file:
                file.write(checksum+'  '+output.name+'\n')
            return {**verified, 'platform': target, 'archive': str(output), 'archive_bytes': output.stat().st_size,
                'sha256': checksum, 'bootstrap_tool_included': bundle_uv, 'source_license_selected': bool(license_id)}
        finally:
            partial.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--platform', choices=PLATFORMS, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--bundle-uv', action='store_true', help='Explicitly download the pinned 14–17 MB official uv archive')
    parser.add_argument('--windows-setup', type=Path)
    args = parser.parse_args()
    print(json.dumps(build_native(args.root, args.output, args.platform,
        bundle_uv=args.bundle_uv, windows_setup=args.windows_setup), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
