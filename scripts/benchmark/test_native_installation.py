"""Software-only native installer/archive tests. No downloads or processes."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts/native'))
sys.path.insert(0, str(ROOT/'scripts/release'))
import bootstrap
import build_native
import runtimes


def payload_archive(path, files, *, mutate=None):
    entries = [{'path': name, 'bytes': len(value), 'sha256': hashlib.sha256(value).hexdigest()} for name, value in files.items()]
    manifest = {'schema': 1, 'profile': 'native-source', 'entries': entries, 'files': len(entries),
        'logical_bytes': sum(e['bytes'] for e in entries)}
    if mutate:
        mutate(manifest)
    with zipfile.ZipFile(path, 'x') as archive:
        for name, value in files.items():
            archive.writestr(name, value)
        archive.writestr('package-manifest.json', json.dumps(manifest))


class NativeInstallation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='studio-native-test-')
        self.base = Path(self.temp.name).resolve()

    def tearDown(self):
        self.temp.cleanup()

    def source(self):
        directory = self.base/'source'
        directory.mkdir()
        files = {'configs/native-platforms.json': (ROOT/'configs/native-platforms.json').read_bytes(),
            'LICENSE': (ROOT/'LICENSE').read_bytes(),
            'configs/native-core-requirements.lock': b'psutil==7.2.2\n',
            'scripts/automation/native_services.py': b'print("fixture")\n',
            'README.md': b'fixture only\n'}
        entries = []
        for name, value in files.items():
            target = directory/name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(value)
            entries.append({'path': name, 'bytes': len(value), 'sha256': hashlib.sha256(value).hexdigest()})
        (directory/'package-manifest.json').write_text(json.dumps({'schema': 1, 'profile': 'native-source', 'entries': entries}), encoding='utf-8')
        return directory

    def test_five_supported_architectures(self):
        self.assertEqual(bootstrap.platform_id('Windows', 'AMD64'), 'windows-x86_64')
        self.assertEqual(bootstrap.platform_id('Darwin', 'arm64'), 'macos-arm64')
        self.assertEqual(bootstrap.platform_id('Darwin', 'x86_64'), 'macos-x86_64')
        self.assertEqual(bootstrap.platform_id('Linux', 'x86_64'), 'linux-x86_64')
        self.assertEqual(bootstrap.platform_id('Linux', 'aarch64'), 'linux-arm64')
        with self.assertRaises(RuntimeError):
            bootstrap.platform_id('Windows', 'ARM64')

    def test_private_default_roots(self):
        environment = {'HOME': '/users/person', 'LOCALAPPDATA': 'C:/Users/person/AppData/Local', 'XDG_DATA_HOME': '/data'}
        self.assertEqual(bootstrap.default_home('Windows', environment), Path(environment['LOCALAPPDATA'])/'Local AI Studio')
        self.assertEqual(bootstrap.default_home('Darwin', environment), Path('/users/person/Library/Application Support/Local AI Studio'))
        self.assertEqual(bootstrap.default_home('Linux', environment), Path('/data/local-ai-studio'))

    def test_source_inventory_hashes_before_install(self):
        source = self.source()
        self.assertEqual(len(bootstrap.source_files(source)), 5)
        (source/'README.md').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'integrity'):
            bootstrap.source_files(source)

    def test_extract_rejects_traversal_and_duplicates(self):
        for index, name in enumerate(('../outside', 'C:/outside', 'x\\y', 'NUL.txt')):
            archive = self.base/f'bad{index}.zip'
            payload_archive(archive, {name: b'x'})
            with self.assertRaises(ValueError):
                bootstrap.safe_extract(archive, self.base/f'target{index}')
        archive = self.base/'duplicate.zip'
        payload_archive(archive, {'a.txt': b'x', 'A.txt': b'y'})
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            bootstrap.safe_extract(archive, self.base/'dupe-target')

    def test_extract_hash_failure_removes_only_new_tree(self):
        archive = self.base/'hash.zip'
        payload_archive(archive, {'README.md': b'actual'}, mutate=lambda value: value['entries'][0].update(sha256='0'*64))
        destination = self.base/'extracted'
        with self.assertRaisesRegex(ValueError, 'hash'):
            bootstrap.safe_extract(archive, destination)
        self.assertFalse(destination.exists())
        self.assertTrue(archive.exists())

    def test_extract_preserves_existing_destination(self):
        archive = self.base/'good.zip'
        payload_archive(archive, {'README.md': b'good'})
        destination = self.base/'extracted'
        destination.mkdir()
        (destination/'personal.txt').write_text('keep', encoding='utf-8')
        with self.assertRaises(FileExistsError):
            bootstrap.safe_extract(archive, destination)
        self.assertEqual((destination/'personal.txt').read_text(encoding='utf-8'), 'keep')

    def test_extract_verified_payload(self):
        archive = self.base/'good.zip'
        payload_archive(archive, {'README.md': b'good', 'Install.command': b'#!/bin/sh\n'})
        destination = self.base/'extracted'
        bootstrap.safe_extract(archive, destination)
        self.assertEqual((destination/'README.md').read_bytes(), b'good')
        self.assertEqual(len(bootstrap.source_files(destination)), 2)

    def test_install_requires_acceptance_and_refuses_existing_or_workstation(self):
        source = self.source()
        with self.assertRaises(PermissionError):
            bootstrap.install(source, self.base/'install', self.base/'uv')
        existing = self.base/'existing'
        existing.mkdir()
        (existing/'personal.txt').write_text('keep', encoding='utf-8')
        with self.assertRaises(FileExistsError):
            bootstrap.install(source, existing, self.base/'uv', accept=True)
        with self.assertRaises(ValueError):
            bootstrap.install(source, source, self.base/'uv', accept=True)

    def test_install_core_mock_and_no_automatic_upgrade(self):
        source = self.source()
        home = self.base/'install'
        uv = self.base/'uv.exe'
        uv.write_bytes(b'fixture-executable')
        calls = []
        def run(command, **kwargs):
            calls.append(command)
            stdout = ''
            if command[-1] == '--version':
                stdout = 'uv 0.13.3 (fixture)'
            elif 'find' in command:
                interpreter = home/'apps/python/cpython/python.exe'
                interpreter.parent.mkdir(parents=True, exist_ok=True)
                interpreter.write_bytes(b'fixture')
                stdout = str(interpreter)
            elif 'venv' in command:
                python = home/'environments/studio'/('Scripts/python.exe' if bootstrap.platform.system() == 'Windows' else 'bin/python')
                python.parent.mkdir(parents=True, exist_ok=True)
                python.write_bytes(b'fixture')
            return types.SimpleNamespace(stdout=stdout, returncode=0)
        result = bootstrap.install(source, home, uv, accept=True, run=run, reserve_bytes=0)
        self.assertEqual(result['status'], 'installed')
        self.assertTrue((home/'outputs').is_dir())
        self.assertFalse((home/'inputs').exists())
        self.assertTrue(any('--require-hashes' in command and '--only-binary' in command for command in calls))
        self.assertFalse(any('native_services.py' in str(value) for command in calls for value in command))
        receipt = json.loads((home/bootstrap.RECEIPT).read_text(encoding='utf-8'))
        self.assertFalse(receipt['models_included'])
        with self.assertRaises(FileExistsError):
            bootstrap.install(source, home, uv, accept=True, resume=True, run=run, reserve_bytes=0)

    def test_incomplete_resume_refuses_modified_source(self):
        source = self.source()
        home = self.base/'incomplete'
        home.mkdir()
        (home/'README.md').write_text('modified', encoding='utf-8')
        config = bootstrap.manifest(source)
        bootstrap.json_write(home/bootstrap.RECEIPT, {'schema': 1, 'version': config['version'], 'status': 'incomplete',
            'source_sha256': {'README.md': '0'*64}})
        with self.assertRaisesRegex(ValueError, 'changed'):
            bootstrap.install(source, home, self.base/'uv', accept=True, resume=True, reserve_bytes=0)

    def test_native_mac_and_linux_launchers(self):
        home = self.base/'native home'
        home.mkdir()
        python = home/'environments/studio/bin/python'
        mac = bootstrap.write_launchers(home, python, 'Darwin')
        self.assertIn('Local AI Studio.app', mac)
        self.assertTrue((home/'Local AI Studio.app/Contents/Info.plist').is_file())
        linux = bootstrap.write_launchers(home, python, 'Linux')
        self.assertIn('Local AI Studio.desktop', linux)
        content = (home/'Start Local AI Studio.sh').read_text(encoding='utf-8')
        self.assertIn('native_services.py', content)
        self.assertIn('--open', content)
        self.assertNotIn('sudo', content)

    def test_windows_launcher_path_escaping(self):
        home = self.base/'native home - Қазақ'
        home.mkdir()
        bootstrap.write_launchers(home, home/'python.exe', 'Windows')
        text = (home/'Start Local AI Studio.cmd').read_text(encoding='utf-8')
        self.assertIn('DisableDelayedExpansion', text)
        self.assertIn('%~dp0', text)
        text.encode('ascii')
        self.assertNotIn('Start-Process', text)
        with self.assertRaises(ValueError):
            bootstrap.write_launchers(home, home/'bad%path/python.exe', 'Windows')

    def test_pinned_wrapper_provenance_matches_manifest(self):
        config = json.loads((ROOT/'configs/native-platforms.json').read_text(encoding='utf-8'))
        shell = (ROOT/'scripts/native/install.sh').read_text(encoding='utf-8')
        windows = (ROOT/'scripts/native/install.ps1').read_text(encoding='utf-8')
        csharp = (ROOT/'scripts/native/NativeSetup.cs').read_text(encoding='utf-8')
        for target, pin in config['uv'].items():
            self.assertIn(pin['sha256'], windows if target.startswith('windows') else shell)
        self.assertIn(config['uv']['windows-x86_64']['sha256'], csharp)
        for text in (shell, windows, csharp):
            self.assertNotIn('ExecutionPolicy Bypass', text)
            self.assertIn('3.12.15', text)

    def test_runtime_archive_boundaries_and_executable_bits(self):
        archive = self.base/'runtime.tgz'
        with tarfile.open(archive, 'w:gz') as writer:
            content = b'#!/bin/sh\n'
            entry = tarfile.TarInfo('bin/ollama')
            entry.size = len(content)
            entry.mode = 0o755
            writer.addfile(entry, io.BytesIO(content))
        destination = self.base/'runtime'
        result = runtimes.extract_archive(archive, destination, limit=1024)
        self.assertEqual(result['files'], 1)
        self.assertEqual((destination/'bin/ollama').read_bytes(), b'#!/bin/sh\n')
        bad = self.base/'bad-runtime.tgz'
        with tarfile.open(bad, 'w:gz') as writer:
            entry = tarfile.TarInfo('../outside')
            entry.size = 1
            writer.addfile(entry, io.BytesIO(b'x'))
        with self.assertRaises(ValueError):
            runtimes.extract_archive(bad, self.base/'bad-runtime', limit=1024)
        self.assertFalse((self.base/'bad-runtime').exists())

    def test_runtime_plan_only_and_explicit_install_acceptance(self):
        plan = runtimes.plan_runtime('ollama', ROOT)
        self.assertGreater(plan['download_bytes'], 100*1024**2)
        self.assertFalse(plan['automatic_start'])
        with self.assertRaises(PermissionError):
            runtimes.install_runtime('ollama', ROOT)

    def test_ci_is_explicit_not_an_installer_reserve_bypass(self):
        script = (ROOT/'scripts/native/ci_smoke.py').read_text(encoding='utf-8')
        self.assertIn("os.environ.get('GITHUB_ACTIONS') != 'true'", script)
        self.assertIn('output.is_relative_to(temporary)', script)
        parser_source = (ROOT/'scripts/native/bootstrap.py').read_text(encoding='utf-8')
        self.assertNotIn("add_argument('--reserve", parser_source)

    def test_declared_license_requires_the_license_text(self):
        source = self.source()
        (source/'LICENSE').rename(source/'missing.txt')
        with self.assertRaisesRegex(ValueError, 'MIT license'):
            build_native.build_native(source, self.base/'incomplete.zip', 'macos-arm64', reserve_bytes=0)

    def test_native_release_manifest_executable_scripts_and_privacy(self):
        source = self.source()
        (source/'Install.command').write_text('#!/bin/sh\n', encoding='utf-8')
        (source/'outputs').mkdir()
        (source/'outputs/personal.txt').write_text('private', encoding='utf-8')
        (source/'state').mkdir()
        (source/'state/private.json').write_text('secret', encoding='utf-8')
        package = self.base/'macos.zip'
        result = build_native.build_native(source, package, 'macos-arm64', reserve_bytes=0)
        self.assertTrue(result['verified'])
        self.assertFalse(result['bootstrap_tool_included'])
        with zipfile.ZipFile(package) as archive:
            value = json.loads(archive.read('package-manifest.json'))
            self.assertEqual(value['platform'], 'macos-arm64')
            self.assertEqual(value['source_license'], 'MIT')
            self.assertEqual(archive.read('LICENSE'), (ROOT/'LICENSE').read_bytes())
            self.assertFalse(value['models_included'])
            self.assertFalse(any(name.startswith(('state/', 'outputs/')) for name in archive.namelist()))
            self.assertTrue(archive.getinfo('Install.command').external_attr >> 16 & 0o111)
        with self.assertRaises(FileExistsError):
            build_native.build_native(source, package, 'macos-arm64', reserve_bytes=0)

    def test_runtime_tar_rejects_external_links(self):
        archive = self.base/'linked.tgz'
        with tarfile.open(archive, 'w:gz') as writer:
            entry = tarfile.TarInfo('bin/escape')
            entry.type = tarfile.SYMTYPE
            entry.linkname = '../../outside'
            writer.addfile(entry)
        destination = self.base/'links'
        with self.assertRaises(ValueError):
            runtimes.extract_archive(archive, destination)
        self.assertFalse(destination.exists())

    def test_runtime_downloads_reuse_verified_bytes_and_preserve_wrong_archive(self):
        home = self.base/'runtime-download'
        directory = home/'downloads/native'
        directory.mkdir(parents=True)
        archive = directory/'fixture.zip'
        archive.write_bytes(b'verified')
        pin = {'filename': archive.name, 'bytes': 8, 'sha256': hashlib.sha256(b'verified').hexdigest()}
        self.assertEqual(runtimes.download(pin, home), archive)
        archive.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'preserved'):
            runtimes.download(pin, home)
        self.assertEqual(archive.read_bytes(), b'changed')


if __name__ == '__main__':
    unittest.main()
