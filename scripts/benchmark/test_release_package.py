"""Fast disposable release/installer fixtures, never the live install prefix."""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from software_fixtures import temporary_directory
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('release_builder', ROOT/'scripts/release/build_package.py')
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = temporary_directory()
        self.base = Path(self.temporary.name)
        self.source = self.base/'source'
        self.source.mkdir()
        self.write('scripts/control-panel/index.html', '<p>Fixture only · UTF-8</p>')
        self.write('docs/release-notices.md', 'Fixture license notice')

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, name, value):
        path = self.source/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding='utf-8')

    def build(self, name='fixture.zip'):
        target = self.base/name
        BUILDER.build(self.source, target, 'core',reserve_bytes=0)
        return target

    def run_installer(self, archive, target, *arguments):
        bundled=ROOT/'apps/powershell/pwsh.exe'
        powershell=str(bundled) if bundled.is_file() else shutil.which('pwsh')
        self.assertTrue(powershell,'Windows legacy installer fixtures require native PowerShell 7')
        return subprocess.run([powershell, '-NoProfile', '-NonInteractive', '-File',
            str(ROOT/'scripts/release/install_package.ps1'), '-PackagePath', str(archive), '-Target', str(target),
            *arguments], capture_output=True, text=True, encoding='utf-8', timeout=30)

    def test_allowlist_excludes_personal_data_and_exports_only_technical_receipts(self):
        for name in ('inputs/secret.png', 'outputs/private.txt', 'state/queue/jobs.sqlite3',
                     'cache/private.txt', 'logs/request.json', 'backups/personal.txt',
                     'scripts/automation/.env', 'scripts/automation/id_ed25519',
                     'scripts/automation/signing.pfx', 'scripts/automation/client.p12',
                     'scripts/automation/files.sqlite3-wal', 'scripts/automation/files.sqlite3-shm',
                     'models/music/.cache/metadata', 'models/music/training/private.safetensors'):
            self.write(name, 'PRIVATE SENTINEL')
        self.write('models/music/diffusion_models/installed.safetensors', 'MODEL FIXTURE')
        self.write('reports/music-model-install.json', json.dumps({'verified': True, 'files': [],
                   'approval': 'PRIVATE SENTINEL', 'inference_evidence': 'PRIVATE SENTINEL'}))
        selected = BUILDER.collect(self.source, 'personal-offline')
        self.assertIn('models/music/diffusion_models/installed.safetensors', selected)
        receipt = selected['reports/music-model-install.json']
        self.assertEqual(json.loads(receipt), {'verified': True, 'files': []})
        for value in selected.values():
            content = value if isinstance(value, bytes) else value.read_bytes()
            self.assertNotIn(b'PRIVATE SENTINEL', content)

    def test_reproducible_archive_and_full_member_verification(self):
        first = self.build('first.zip')
        second = self.build('second.zip')
        self.assertEqual(first.read_bytes(), second.read_bytes())
        result = BUILDER.verify(first)
        self.assertTrue(result['verified'])
        self.assertEqual(result['files'], 2)
        with self.assertRaises(FileExistsError):
            BUILDER.build(self.source, first, 'core')

    def test_pinned_viewer_assets_and_notices_ship_without_unlisted_files(self):
        payload='// pinned fixture'
        self.write('apps/netron/9.3.2/assets/index.js',payload)
        self.write('apps/netron/9.3.2/LICENSE','MIT fixture')
        self.write('apps/netron/9.3.2/STUDIO-NOTICE.txt','Local patches fixture')
        self.write('apps/netron/9.3.2/private.txt','PRIVATE SENTINEL')
        self.write('.gitignore','/apps/\n/state/\n')
        self.write('reports/netron-viewer-install.json',json.dumps({'version':'9.3.2','files':[
            {'name':'index.js','bytes':len(payload),'sha256':hashlib.sha256(payload.encode()).hexdigest()}]}))
        for profile in BUILDER.PROFILES:
            selected=BUILDER.collect(self.source,profile)
            self.assertIn('apps/netron/9.3.2/assets/index.js',selected)
            self.assertIn('apps/netron/9.3.2/LICENSE',selected)
            self.assertIn('reports/netron-viewer-install.json',selected)
            self.assertNotIn('apps/netron/9.3.2/private.txt',selected)
            if profile == 'public-source':
                self.assertIn(b'!/apps/netron/9.3.2/', selected['.gitignore'])
                self.assertIn(b'/apps/*\n', selected['.gitignore'])
        self.write('apps/netron/9.3.2/assets/index.js',payload.upper())
        with self.assertRaisesRegex(ValueError,'integrity'):
            BUILDER.collect(self.source,'core')

    def test_catalog_selection_excludes_unregistered_weights_and_keeps_local_manifest_dependencies(self):
        payload = 'registered model fixture'
        digest = hashlib.sha256(payload.encode()).hexdigest()
        metadata = '{"fixture":"local manifest metadata"}'
        metadata_hash = hashlib.sha256(metadata.encode()).hexdigest()
        component = 'models/llm/blobs/sha256-' + digest
        extra = 'models/llm/blobs/sha256-' + metadata_hash
        self.write(component, payload);self.write(extra, metadata)
        self.write('models/image/checkpoints/personal.safetensors', 'PRIVATE SENTINEL')
        tag = 'models/llm/manifests/registry.ollama.ai/library/fixture/tag'
        self.write(tag, json.dumps({'layers': [{'digest': 'sha256:' + digest}, {'digest': 'sha256:' + metadata_hash}]}))
        self.write('configs/model-registry.json', json.dumps({'version': 1, 'models': [{
            'adapter': 'ollama', 'execution': {'model': 'fixture:tag'},
            'components': [{'path': component, 'bytes': len(payload), 'sha256': digest}]}]}))
        selected = BUILDER.collect(self.source, 'personal-offline')
        self.assertIn(component, selected);self.assertIn(extra, selected);self.assertIn(tag, selected)
        self.assertNotIn('models/image/checkpoints/personal.safetensors', selected)

    def test_malformed_paths_and_changed_payload_are_rejected(self):
        for name in ('../outside', 'a/../outside', 'a\\outside', 'C:/outside', 'a/con.txt', 'a/file. ', '/outside',
                     'a/file?.txt', 'a/file*.txt', 'a/file|name', 'a/file<name', 'a/file"name', 'a/file\x01name'):
            with self.assertRaises(ValueError, msg=name):
                BUILDER.relative_name(name)
        original = self.build()
        changed = self.base/'changed.zip'
        with zipfile.ZipFile(original) as source, zipfile.ZipFile(changed, 'w') as output:
            for entry in source.infolist():
                data = source.read(entry.filename)
                if entry.filename.endswith('.html'):
                    data = b'X' * len(data)
                output.writestr(entry, data)
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            BUILDER.verify(changed)

    def test_disk_reserve_and_incomplete_offline_runtime_fail_before_archive(self):
        target = self.base/'reserve.zip'
        with self.assertRaisesRegex(RuntimeError, 'reserve'):
            BUILDER.build(self.source, target, 'core', reserve_bytes=shutil.disk_usage(self.base).free + 1)
        self.assertFalse(target.exists())
        with self.assertRaisesRegex(RuntimeError, 'incomplete'):
            BUILDER.build(self.source, self.base/'offline.zip', 'personal-offline',reserve_bytes=0)

    def test_public_source_keeps_current_guides_tests_and_notices_without_private_history(self):
        self.write('README.md', '# Public project guide')
        self.write('AGENTS.md', 'PRIVATE SENTINEL')
        self.write('reports/progress.md', 'PRIVATE SENTINEL')
        self.write('reports/hardware-audit.md', 'PRIVATE SENTINEL')
        self.write('benchmarks/results/sample.json', 'PRIVATE SENTINEL')
        self.write('scripts/benchmark/test_queue.py', '# software fixture')
        self.write('scripts/benchmark/test-form.cjs', '// software fixture')
        self.write('scripts/benchmark/benchmark-images.py', '# model inference benchmark')
        self.write('workflows/comfyui/upstream-reference.json', 'PRIVATE SENTINEL')
        self.write('workflows/comfyui/sdxl-lightning-author.json', 'PRIVATE SENTINEL')
        self.write('configs/example-installed.txt', 'PRIVATE SENTINEL')
        self.write('configs/comfyui-requirements.in', '-r comfyui-upstream-requirements.txt')
        self.write('configs/comfyui-upstream-requirements.txt', 'fixture-dependency==1.0')
        self.write('scripts/benchmark/run-software-tests.py', '# reviewed runner')
        self.write('docs/testing.md', '# Software tests')
        self.write('docs/gpu-execution.md', '[Local evidence](../reports/private.json)')
        self.write('docs/licenses/original.md', 'License bytes\r\n[Original](../reports/unchanged)\r\n')
        self.write('LICENSE.md', 'Chosen license bytes\r\n')
        self.write('.gitignore', '/state/\n/models/\n')
        selected = BUILDER.collect(self.source, 'public-source')
        self.assertEqual(selected['README.md'], b'# Public project guide')
        for name in ('scripts/benchmark/test_queue.py', 'scripts/benchmark/test-form.cjs',
                     'scripts/benchmark/run-software-tests.py', 'docs/testing.md', '.gitignore',
                     'configs/comfyui-upstream-requirements.txt'):
            self.assertIn(name, selected)
        for name in ('AGENTS.md', 'reports/progress.md', 'reports/hardware-audit.md',
                     'benchmarks/results/sample.json', 'scripts/benchmark/benchmark-images.py',
                     'workflows/comfyui/upstream-reference.json'):
            self.assertNotIn(name, selected)
        self.assertNotIn(b'](../reports/', selected['docs/gpu-execution.md'])
        self.assertEqual(selected['docs/licenses/original.md'].read_bytes(),
            (self.source/'docs/licenses/original.md').read_bytes())
        self.assertEqual(selected['LICENSE.md'].read_bytes(), (self.source/'LICENSE.md').read_bytes())
        for value in selected.values():
            self.assertNotIn(b'PRIVATE SENTINEL', value if isinstance(value, bytes) else value.read_bytes())
        archive = self.base/'public-source.zip'
        result = BUILDER.build(self.source, archive, 'public-source',reserve_bytes=0)
        self.assertEqual(result['platform'], 'cross-platform')
        self.assertEqual(result['install_prefix'], 'per-user application data')
        self.assertFalse(result['models_included'])
        self.assertFalse(result['runtime_included'])
        self.assertTrue(BUILDER.verify(archive)['verified'])

    @unittest.skipUnless(os.name == 'nt', 'Windows PowerShell installer fixture')
    def test_installer_requires_acceptance_verifies_and_refuses_existing_target(self):
        archive = self.build()
        target = self.base/'extracted'
        declined = self.run_installer(archive, target, '-ExtractOnly')
        self.assertNotEqual(declined.returncode, 0)
        self.assertFalse(target.exists())
        verified = self.run_installer(archive, target, '-VerifyOnly')
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertFalse(target.exists())
        result = self.run_installer(archive, target, '-ExtractOnly', '-AcceptLicenses')
        if shutil.disk_usage(self.base).free < 75 * 1024**3 + 64 * 1024**2:
            # Small Windows runners must exercise the real refusal path.
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('75 GiB', result.stderr)
            self.assertFalse(target.exists())
            self.assertFalse(list(self.base.glob('.extracted.install-*')))
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((target/'scripts/control-panel/index.html').read_text(encoding='utf-8'), '<p>Fixture only · UTF-8</p>')
        original = (target/'scripts/control-panel/index.html').read_bytes()
        again = self.run_installer(archive, target, '-ExtractOnly', '-AcceptLicenses')
        self.assertNotEqual(again.returncode, 0)
        self.assertEqual((target/'scripts/control-panel/index.html').read_bytes(), original)

    @unittest.skipUnless(os.name == 'nt', 'Windows PowerShell installer fixture')
    def test_installer_rejects_traversal_before_creating_staging(self):
        original = self.build()
        malicious = self.base/'malicious.zip'
        with zipfile.ZipFile(original) as source, zipfile.ZipFile(malicious, 'w') as output:
            for entry in source.infolist():
                output.writestr(entry, source.read(entry.filename))
            output.writestr('../outside.txt', 'must never escape')
        target = self.base/'malicious-target'
        result = self.run_installer(malicious, target, '-ExtractOnly', '-AcceptLicenses')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(target.exists())
        self.assertFalse((self.base/'outside.txt').exists())
        self.assertEqual(list(self.base.glob('.malicious-target.install-*')), [])


if __name__ == '__main__':
    unittest.main()
