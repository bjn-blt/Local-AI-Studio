"""Build privacy-allowlisted Windows source or personal offline ZIP64 packages.

Only installed files are read. No network, application launch, dependency change,
user-folder discovery, database access or credential collection is performed.
"""
from __future__ import annotations

import argparse
from email.parser import Parser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import uuid
import zipfile

GIB = 1024 ** 3
INSTALL_PREFIX = r'C:\AI'
PROFILES = ('core', 'public-source', 'native-source', 'personal-offline')
SOURCE_DIRS = ('scripts/automation', 'scripts/launch', 'scripts/setup', 'scripts/native',
               'scripts/control-panel', 'scripts/release', 'workflows', '.github')
RUNTIME_DIRS = ('apps/comfyui', 'apps/ffmpeg-9.0.2', 'apps/laya', 'apps/ncm',
                'apps/ollama', 'apps/powershell',
                'apps/python/cpython-3.12.15-windows-x86_64-none', 'apps/uv',
                'environments/comfyui', 'environments/whisper', 'environments/tts',
                'environments/tts-cuda-runtime', 'environments/tts-addons', 'environments/research-models')
MODEL_DIRS = ('models/3d', 'models/image', 'models/llm', 'models/music',
              'models/research', 'models/speech', 'models/video')
SKIP_DIRS = {'.git', '.cache', '__pycache__', 'node_modules', 'input', 'inputs',
             'output', 'outputs', 'user', 'users', 'temp', 'tmp', '.temp',
             'tests', 'tests-unit', 'tests-inference', 'adapters', 'training'}
PRIVATE_SUFFIXES = {'.pyc', '.pyo', '.pid', '.sqlite', '.sqlite3', '.db', '.key', '.pem', '.pfx', '.p12', '.log'}
ROOT_FILES = ('Start Local AI Studio.cmd', 'Stop Local AI Studio.cmd', 'Install.cmd', 'Install.sh', 'Install.command')
DOC_FILES = ('docs/studio.md', 'docs/gpu-execution.md', 'docs/n8n-integration.md','docs/release-packaging.md',
             'docs/release-notices.md', 'docs/release-readme.md', 'docs/models.md',
             'docs/model-explorer.md', 'docs/netron-viewer.md', 'docs/testing.md', 'docs/automation.md',
             'docs/native-installation.md', 'docs/native-compatibility.md', 'docs/native-service-controls.md')
CONFIG_JSON = {'llm-baseline.json', 'llm-long-context.json', 'speech-baseline.json',
               'validated-presets.json', 'advanced-model-downloads.json',
               'extra-model-downloads.json', 'model-registry.json', 'model-catalog.json',
               'release-components.json','studio-search-demo.json', 'native-platforms.json',
               'native-runtime-downloads.json', 'native-model-packs.json',
               'native-comfy-source.json', 'native-runtime-wheels.json', 'native-research-source.json'}
CONFIG_TEXT = {'comfyui-upstream-requirements.txt'}
RECEIPTS = ('sdxl-lightning-install', 'video-model-install', 'music-model-install',
            'music-planner-install', '3d-install', 'upscaler-install', 'ffmpeg-install',
            'research-models-artifacts', 'embedding-install', 'speech-model-install',
            'whisper-turbo-install')
RECEIPT_KEYS = {'repo', 'revision', 'filename', 'bytes', 'sha256', 'path', 'license',
                'metadata_checked', 'sha256_verified', 'verified', 'files', 'url',
                'resolved_url', '.sha256', '.ver', 'archive_sha256_verified',
                'provenance', 'binaries', 'model', 'blobChecks'}


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8')


def is_reparse(path):
    info = path.lstat()
    return path.is_symlink() or bool(getattr(info, 'st_file_attributes', 0) & 0x400)


def relative_name(value):
    """Reject Windows path aliases as well as ordinary ZIP traversal."""
    name = str(value)
    if not name or '\\' in name or ':' in name or name.startswith('/') or re.search(r'[<>"|?*\x00-\x1f]', name):
        raise ValueError('Unsafe archive path: ' + name)
    path = PurePosixPath(name)
    if str(path) != name or any(part in ('', '.', '..') or part.endswith(('.', ' ')) for part in path.parts):
        raise ValueError('Unsafe archive path: ' + name)
    reserved = {'CON', 'PRN', 'AUX', 'NUL'} | {f'{p}{n}' for p in ('COM', 'LPT') for n in range(1, 10)}
    if any(part.split('.')[0].upper() in reserved for part in path.parts):
        raise ValueError('Reserved Windows archive path: ' + name)
    return name


def eligible(path):
    name = path.name.lower()
    return (path.suffix.lower() not in PRIVATE_SUFFIXES and name != '.env' and
            not name.startswith(('.env.', 'id_ed25519', 'id_rsa')) and
            not name.endswith(('.tmp', '.partial', '.part', '.lock', '-wal', '-shm')))


def software_test_sources(root):
    """Keep regression fixtures, not benchmark outputs or inference entry points."""
    directory = root / 'scripts/benchmark'
    if not directory.is_dir():
        return
    for path in sorted(directory.iterdir()):
        if path.is_file() and (path.match('test_*.py') or path.match('test-*.cjs') or
                               path.name in ('run-software-tests.py', 'software_fixtures.py')):
            if is_reparse(path):
                raise ValueError('Reparse point in software test source')
            yield path.relative_to(root).as_posix(), path


def catalog_model_paths(root):
    catalog = root / 'configs/model-registry.json'
    if not catalog.is_file():
        return None
    value = json.loads(catalog.read_text(encoding='utf-8'))
    paths = set()
    for model in value['models']:
        for component in model['components']:
            name = relative_name(component['path'])
            if not name.startswith('models/'):
                raise ValueError('Catalog component is outside project model storage')
            paths.add(name)
        execution = model.get('execution', {})
        if model['adapter'] in ('ollama', 'ollama_summary', 'ollama_embed'):
            name, tag = execution['model'].rsplit(':', 1)
            name = name if '/' in name else 'library/' + name
            for prefix in ('models/llm/manifests/registry.ollama.ai/', 'models/llm/manifests-v2/ollama.com/'):
                candidate = relative_name(prefix + name + '/' + tag)
                if (root/candidate).is_file():
                    paths.add(candidate)
    # Ollama's local tag JSON can also reference small manifest-list blobs that
    # are not neural components. Retain their existing local closure, not any
    # unavailable optional runner weights or other unregistered model's blobs.
    pending = [name for name in paths if '/llm/' in name]
    inspected = set()
    while pending:
        name = pending.pop()
        if name in inspected:
            continue
        inspected.add(name)
        if len(inspected) > 2048:
            raise ValueError('Ollama manifest reference closure is too large')
        path = root/name
        if not path.is_file() or path.stat().st_size > 4 * 1024 ** 2:
            continue
        try:
            value = json.loads(path.read_text(encoding='utf-8'))
        except (UnicodeError, ValueError):
            continue
        todo = [value]
        while todo:
            item = todo.pop()
            if isinstance(item, dict):
                digest = item.get('digest', '')
                if isinstance(digest, str) and digest.startswith('sha256:') and len(digest) == 71 and all(c in '0123456789abcdef' for c in digest[7:]):
                    target = 'models/llm/blobs/' + digest.replace(':', '-')
                    if (root/target).is_file() and target not in paths:
                        paths.add(target);pending.append(target)
                todo.extend(item.values())
            elif isinstance(item, list):
                todo.extend(item)
    return paths


def walk(root, relative, *, source=False, vendor=False):
    base = root / relative
    if not base.exists():
        return
    ancestor = base
    while ancestor != root:
        if is_reparse(ancestor):
            raise ValueError('Reparse point in selected package tree: ' + relative)
        ancestor = ancestor.parent
    for current, directories, files in os.walk(base, followlinks=False):
        kept = []
        for name in sorted(directories):
            candidate = Path(current, name)
            ignored = {'.git', '.cache', '__pycache__', '.temp'} if vendor else SKIP_DIRS
            if name.lower() in ignored or (source and name.lower() in {'models', 'input', 'output', 'user', 'temp', 'custom_nodes'}):
                continue
            if is_reparse(candidate):
                raise ValueError('Reparse point in selected package tree: ' + str(candidate))
            kept.append(name)
        directories[:] = kept
        for name in sorted(files):
            candidate = Path(current, name)
            if not eligible(candidate):
                continue
            if is_reparse(candidate):
                raise ValueError('Reparse file in selected package tree: ' + str(candidate))
            yield relative_name(candidate.relative_to(root).as_posix()), candidate


def collect(root, profile):
    root = Path(root).resolve()
    if profile not in PROFILES:
        raise ValueError('Unknown package profile')
    selected = {}
    for relative in SOURCE_DIRS:
        selected.update(walk(root, relative))
    if profile in ('public-source', 'native-source'):
        selected = {name: value for name, value in selected.items()
                    if not name.startswith('workflows/comfyui/') or
                    (name.endswith('-api.json') and not Path(name).name.startswith('upstream-'))}
    selected.update(software_test_sources(root))
    for relative in ROOT_FILES + DOC_FILES:
        path = root / relative
        if path.is_file():
            if is_reparse(path):
                raise ValueError('Reparse point in selected source file')
            selected[relative] = path
    selected.update(walk(root, 'docs/licenses'))
    # Offline UI assets are software, not a model/runtime install. Retain the
    # pinned allowlist receipt because the local viewer verifies each asset.
    netron_receipt=root/'reports/netron-viewer-install.json'
    if netron_receipt.is_file():
        receipt=json.loads(netron_receipt.read_text(encoding='utf-8'))
        version=receipt.get('version','')
        if not isinstance(version,str) or not re.fullmatch(r'\d+\.\d+\.\d+',version):
            raise ValueError('Invalid pinned viewer version')
        vendor_files=dict(walk(root,'apps/netron/'+version,vendor=True))
        for entry in receipt['files']:
            name=relative_name('apps/netron/'+version+'/assets/'+entry['name'])
            path=root/name
            if name not in vendor_files or path.stat().st_size!=entry['bytes']:
                raise ValueError('Pinned viewer asset is unavailable: '+name)
            with path.open('rb') as source:
                if hashlib.file_digest(source,'sha256').hexdigest()!=entry['sha256']:
                    raise ValueError('Pinned viewer asset failed integrity: '+name)
            selected[name]=path
        for filename in ('LICENSE','STUDIO-NOTICE.txt'):
            name='apps/netron/'+version+'/'+filename
            if name not in vendor_files:raise ValueError('Missing viewer license notice')
            selected[name]=root/name
        selected['reports/netron-viewer-install.json']=netron_receipt
    release_readme = root/('README.md' if profile in ('public-source', 'native-source') else 'docs/release-readme.md')
    if release_readme.is_file():
        selected['README.md'] = release_readme.read_bytes()
    for filename in ('LICENSE', 'LICENSE.md', 'COPYING'):
        path = root/filename
        if path.is_file():
            if is_reparse(path):
                raise ValueError('Reparse point in project license')
            selected[filename] = path
    if profile in ('public-source', 'native-source'):
        for filename in ('.gitignore', '.gitattributes'):
            path = root/filename
            if path.is_file():
                if is_reparse(path):
                    raise ValueError('Reparse point in source configuration')
                selected[filename] = path
        if '.gitignore' in selected and netron_receipt.is_file():
            # A fresh Git repository must retain the bundled viewer while all
            # other installed apps remain ignored. Do not change the live ignore.
            ignored = selected['.gitignore'].read_text(encoding='utf-8')
            ignored = '\n'.join('/apps/*\n!/apps/netron/\n/apps/netron/*\n!/apps/netron/'+version+'/'
                if line == '/apps/' else line for line in ignored.splitlines())+'\n'
            if '/reports/*\n' not in ignored:ignored += '/reports/*\n!/reports/netron-viewer-install.json\n/software-tests*.json\n'
            selected['.gitignore'] = ignored.encode('utf-8')
        # Local validation records are deliberately absent. Keep their prose
        # context without shipping dangling links to private workstation history.
        for name, value in list(selected.items()):
            if name.endswith('.md') and not name.startswith('docs/licenses/') and name != 'LICENSE.md':
                content = (value if isinstance(value, bytes) else value.read_bytes()).decode('utf-8')
                content = re.sub(r'\[([^\]]+)\]\((?:\.\./)?reports/[^)]+\)',
                    r'\1 (local validation record; not included in this source export)', content)
                selected[name] = content.encode('utf-8')
    configs = root / 'configs'
    if configs.is_dir():
        for path in sorted(configs.iterdir()):
            if path.is_file() and (path.suffix in ('.in', '.lock', '.patch', '.yaml') or
                                   path.name in CONFIG_JSON or path.name in CONFIG_TEXT or
                                   (profile == 'personal-offline' and path.name.endswith('-installed.txt'))):
                if is_reparse(path):
                    raise ValueError('Reparse point in package configuration')
                selected[path.relative_to(root).as_posix()] = path
    if profile == 'personal-offline':
        for relative in RUNTIME_DIRS:
            selected.update(walk(root, relative, source=relative.startswith('apps/comfyui'), vendor=True))
        model_paths = catalog_model_paths(root)
        if model_paths is None:
            for relative in MODEL_DIRS:
                selected.update(walk(root, relative))
        else:
            for name in sorted(model_paths):
                path = root / name
                if not path.is_file():
                    continue
                ancestor = path
                while ancestor != root:
                    if is_reparse(ancestor):
                        raise ValueError('Reparse point in a selected catalog model')
                    ancestor = ancestor.parent
                selected[name] = path
        original_hook = root / 'backups/comfyui-model-management-before-memory-recovery.py'
        if original_hook.is_file():
            if is_reparse(original_hook):
                raise ValueError('Reparse point in required upstream source backup')
            selected[original_hook.relative_to(root).as_posix()] = original_hook
        # Only technical model/runtime receipts are exported, without approvals,
        # machine measurements, inference history or generated-output evidence.
        for name in RECEIPTS:
            path = root / 'reports' / (name + '.json')
            if path.is_file():
                value = json.loads(path.read_text(encoding='utf-8-sig'))
                selected['reports/' + name + '.json'] = json_bytes({key: value[key] for key in value if key in RECEIPT_KEYS})
        # Technical pinned URL/hash plans contain no user input or machine data.
        for name in ('model-expansion-download-plan.json','tts-addons-download.json'):
            path=root/'reports'/name
            if path.is_file():selected['reports/'+name]=path
        distributions = []
        for relative in RUNTIME_DIRS:
            if not relative.startswith('environments/'):
                continue
            package_root = root / relative
            metadata_root = package_root if relative.endswith(('tts-cuda-runtime', 'tts-addons')) else package_root/'Lib/site-packages'
            for metadata in sorted(metadata_root.glob('*.dist-info/METADATA')):
                headers = Parser().parsestr(metadata.read_text(encoding='utf-8', errors='replace'), headersonly=True)
                distributions.append({'environment': relative, 'name': headers.get('Name'),
                    'version': headers.get('Version'), 'license_expression': headers.get('License-Expression'),
                    'license_classifiers': [value for value in headers.get_all('Classifier', []) if value.startswith('License ::')],
                    'metadata': metadata.relative_to(root).as_posix()})
        selected['package-runtime-inventory.json'] = json_bytes({'python': '3.12.15',
            'platform': 'Windows x86-64', 'distributions': distributions,
            'note': 'Installed package metadata is an inventory, not a completed redistribution-rights audit. Original license/notice files are retained.'})
    folded = set()
    for name in selected:
        relative_name(name)
        if name.casefold() in folded:
            raise ValueError('Case-insensitive package path collision: ' + name)
        folded.add(name.casefold())
    return dict(sorted(selected.items()))


def source_license(root, selected):
    """Use the project's declaration only when the license accompanies the code."""
    config = Path(root)/'configs/native-platforms.json'
    if not config.is_file():
        return None
    declared = json.loads(config.read_text(encoding='utf-8')).get('source_license')
    if declared == 'MIT':
        if 'LICENSE' not in selected or not selected['LICENSE'].read_text(encoding='utf-8').startswith('MIT License\n'):
            raise ValueError('Missing or incorrect root MIT license')
        return declared
    return None


def plan(root, profile):
    selected = collect(root, profile)
    sizes = {name: len(value) if isinstance(value, bytes) else value.stat().st_size
             for name, value in selected.items()}
    groups = {}
    for name, size in sizes.items():
        key = '/'.join(name.split('/')[:2]) if '/' in name else 'project'
        groups.setdefault(key, {'files': 0, 'bytes': 0})
        groups[key]['files'] += 1
        groups[key]['bytes'] += size
    public = profile in ('public-source', 'native-source')
    return {'schema': 1, 'profile': profile, 'install_prefix': ('per-user application data' if public else INSTALL_PREFIX),
            'source_license': source_license(root, selected),
            'files': len(selected), 'logical_bytes': sum(sizes.values()),
            'archive_upper_bound_bytes': sum(sizes.values()) + len(selected) * 2048 + 1024 ** 2,
            'groups': groups, 'excluded': ['inputs', 'outputs', 'logs', 'state', 'cache',
                'downloads', 'personal backups (except the required original ComfyUI hook source)', '.git', 'hardware inventory', 'user-profile identities',
                'audit/reporting environments', 'existing n8n data/service'],
            'redistribution_status': ('See the included project license and separate third-party notices'
                if profile in ('core', 'public-source', 'native-source') else 'private offline copy; public redistribution not certified')}


def build(root, output, profile, *, reserve_bytes=75 * GIB):
    root = Path(root).resolve()
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError('Refusing to replace an existing package: ' + str(output))
    output.parent.mkdir(parents=True, exist_ok=True)
    if is_reparse(output.parent):
        raise ValueError('Package output directory is a reparse point')
    inventory = plan(root, profile)
    if shutil.disk_usage(output.parent).free < reserve_bytes + inventory['archive_upper_bound_bytes']:
        raise RuntimeError('Package would violate the 75 GiB free-disk reserve')
    selected = collect(root, profile)
    expected_models = {}
    catalog = root/'configs/model-registry.json'
    if profile == 'personal-offline' and catalog.is_file():
        for model in json.loads(catalog.read_text(encoding='utf-8'))['models']:
            for component in model['components']:
                name = component['path']
                value = (component['bytes'], component['sha256'])
                if name in expected_models and expected_models[name] != value:
                    raise ValueError('Conflicting catalog component hashes: ' + name)
                expected_models[name] = value
    if profile == 'personal-offline':
        required = ('scripts/automation/queue_server.py', 'scripts/launch/independent-service.ps1',
                    'apps/python/cpython-3.12.15-windows-x86_64-none/python.exe',
                    'apps/powershell/pwsh.exe', 'apps/ollama/ollama.exe',
                    'environments/whisper/Scripts/python.exe',
                    'environments/tts/Scripts/python.exe',
                    'environments/comfyui/Scripts/python.exe',
                    'environments/research-models/Scripts/python.exe',
                    'backups/comfyui-model-management-before-memory-recovery.py')
        absent = [name for name in required if name not in selected]
        absent.extend('reports/' + name + '.json' for name in RECEIPTS
                      if 'reports/' + name + '.json' not in selected)
        catalog_paths = catalog_model_paths(root)
        if catalog_paths is not None:
            absent.extend(name for name in sorted(catalog_paths) if name not in selected)
        if absent:
            raise RuntimeError('Offline package is incomplete: ' + ', '.join(absent))
    temporary = output.with_name(output.name + '.partial-' + uuid.uuid4().hex)
    entries = []
    try:
        with temporary.open('xb') as destination, zipfile.ZipFile(destination, 'w', allowZip64=True) as archive:
            copied_bytes=0;next_report=4*GIB
            for name, value in selected.items():
                info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                mode = 0o755 if name.endswith(('.sh', '.command')) else 0o644
                info.external_attr = (stat.S_IFREG | mode) << 16
                info.compress_type = zipfile.ZIP_DEFLATED if profile in ('core', 'public-source', 'native-source') else zipfile.ZIP_STORED
                hasher = hashlib.sha256()
                count = 0
                before = None if isinstance(value, bytes) else value.stat()
                with archive.open(info, 'w', force_zip64=True) as target:
                    if isinstance(value, bytes):
                        target.write(value); hasher.update(value); count = len(value)
                    else:
                        with value.open('rb') as source:
                            for block in iter(lambda: source.read(8 * 1024 ** 2), b''):
                                target.write(block); hasher.update(block); count += len(block)
                if before is not None:
                    after = value.stat()
                    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or count != before.st_size:
                        raise RuntimeError('Source changed during package build: ' + name)
                if name in expected_models and (count, hasher.hexdigest()) != expected_models[name]:
                    raise RuntimeError('Installed model differs from its pinned catalog: ' + name)
                if name.startswith('models/llm/blobs/sha256-') and hasher.hexdigest() != name.rsplit('sha256-', 1)[1]:
                    raise RuntimeError('Ollama blob filename/hash mismatch: ' + name)
                entries.append({'path': name, 'bytes': count, 'sha256': hasher.hexdigest()})
                copied_bytes+=count
                if profile=='personal-offline' and copied_bytes>=next_report:
                    print('Packaged %.1f GiB (%d files)'%(copied_bytes/GIB,len(entries)),flush=True)
                    next_report=copied_bytes+4*GIB
            manifest = {**inventory, 'files': len(entries), 'logical_bytes': sum(item['bytes'] for item in entries),
                        'product': 'Local AI Studio', 'platform': ('cross-platform' if profile in ('public-source', 'native-source') else 'windows-x86_64'),
                        'models_included': profile == 'personal-offline',
                        'runtime_included': profile == 'personal-offline', 'entries': entries,
                        'license_notice': 'docs/release-notices.md',
                        'recipient_acceptance_required': True,
                        'junctions': ([{'path': 'apps/python/cpython-3.12-windows-x86_64-none',
                                       'target': 'apps/python/cpython-3.12.15-windows-x86_64-none'}]
                                      if profile == 'personal-offline' else [])}
            info = zipfile.ZipInfo('package-manifest.json', (1980, 1, 1, 0, 0, 0))
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, json_bytes(manifest))
        # Windows rename refuses an existing destination. Never replace a release.
        if output.exists():
            raise FileExistsError('A package appeared at the destination during the build')
        temporary.rename(output)
        return manifest
    except BaseException:
        # This exact random path was created by this invocation, never user data.
        if temporary.is_file():
            temporary.unlink()
        raise


def verify(package):
    with zipfile.ZipFile(package) as archive:
        names = archive.namelist()
        if len(names) != len({name.casefold() for name in names}):
            raise ValueError('Duplicate ZIP entries')
        for name in names:
            relative_name(name)
        manifest = json.loads(archive.read('package-manifest.json').decode('utf-8'))
        if manifest.get('schema') != 1 or manifest.get('profile') not in PROFILES:
            raise ValueError('Unsupported package manifest')
        expected = {item['path']: item for item in manifest['entries']}
        if len(expected) != len(manifest['entries']) or set(names) != set(expected) | {'package-manifest.json'}:
            raise ValueError('ZIP entries do not match the manifest')
        if manifest['files'] != len(expected) or manifest['logical_bytes'] != sum(item['bytes'] for item in expected.values()):
            raise ValueError('Manifest count/size mismatch')
        total = 0
        for name, item in expected.items():
            info = archive.getinfo(name)
            if info.file_size != item['bytes'] or stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError('Invalid ZIP file metadata: ' + name)
            hasher = hashlib.sha256()
            with archive.open(name) as source:
                for block in iter(lambda: source.read(8 * 1024 ** 2), b''):
                    hasher.update(block)
            if hasher.hexdigest() != item['sha256']:
                raise ValueError('Package hash mismatch: ' + name)
            total += item['bytes']
        return {'verified': True, 'profile': manifest['profile'], 'files': len(expected), 'logical_bytes': total}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('plan', 'build', 'verify'))
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--profile', choices=PROFILES, default='core')
    parser.add_argument('--output', type=Path, required=True, help='New plan JSON/archive, or archive to verify')
    arguments = parser.parse_args()
    if arguments.action == 'plan':
        result = plan(arguments.root, arguments.profile)
        with arguments.output.open('xb') as file:
            file.write(json_bytes(result))
    elif arguments.action == 'build':
        result = build(arguments.root, arguments.output, arguments.profile)
        result = {key: result[key] for key in ('profile', 'files', 'logical_bytes', 'redistribution_status')}
    else:
        result = verify(arguments.output)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
