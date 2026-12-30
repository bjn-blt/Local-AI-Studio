"""Native adapter decisions with fake runtimes, never model inference."""
import ast
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch
import zipfile
from software_fixtures import temporary_directory

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts/automation'))
sys.path.insert(0,str(ROOT/'scripts/native'))
import model_capabilities as capabilities
import model_packs
import model_runtime


class Capabilities(unittest.TestCase):
    def test_asr_auto_checks_cuda_libraries_and_does_not_assume_nvidia_means_ready(self):
        with temporary_directory() as folder,patch('ctypes.CDLL',side_effect=OSError('Not installed')):
            self.assertFalse(capabilities.asr_cuda_libraries_available(folder,'Windows'))
            self.assertFalse(capabilities.asr_cuda_libraries_available(folder,'Darwin'))
        with temporary_directory() as folder,patch('ctypes.CDLL',return_value=object()) as load:
            self.assertTrue(capabilities.asr_cuda_libraries_available(folder,'Linux'));self.assertEqual(load.call_count,2)

    def test_macos_research_and_fp8_are_explicitly_unavailable(self):
        for adapter in ('research_laya','research_ncm','comfy_video','comfy_music','comfy_3d','pipeline'):
            value=capabilities.model_capability(adapter,'macOS',machine='arm64')
            self.assertFalse(value['supported']);self.assertTrue(value['reason'])

    def test_apple_image_and_native_cpu_transcription(self):
        self.assertEqual(capabilities.model_capability('comfy_image','Darwin',machine='arm64')['devices'],['mps'])
        self.assertFalse(capabilities.model_capability('comfy_image','Darwin',machine='x86_64')['supported'])
        self.assertEqual(capabilities.requested_speech_device('asr',operating_system='Darwin'),'cpu')

    def test_coreml_only_if_provider_present(self):
        ort=Mock();ort.get_available_providers.return_value=['CoreMLExecutionProvider','CPUExecutionProvider']
        device,providers=capabilities.onnx_providers(ort,'auto',operating_system='Darwin')
        self.assertEqual(device,'coreml');self.assertEqual(providers[0][0],'CoreMLExecutionProvider')
        ort.get_available_providers.return_value=['CPUExecutionProvider']
        self.assertEqual(capabilities.onnx_providers(ort,'auto',operating_system='Darwin'),('cpu',['CPUExecutionProvider']))

    def test_cuda_explicit_never_silent_cpu(self):
        ort=Mock();ort.get_available_providers.return_value=['CPUExecutionProvider']
        with self.assertRaisesRegex(RuntimeError,'cannot silently'):capabilities.onnx_providers(ort,'cuda',operating_system='Linux')
        with self.assertRaisesRegex(RuntimeError,'CUDA is unavailable'):capabilities.requested_speech_device('tts','cuda','Darwin')

    def test_cuda_auto_prefers_installed_gpu_provider(self):
        ort=Mock();ort.get_available_providers.return_value=['CUDAExecutionProvider','CPUExecutionProvider']
        device,providers=capabilities.onnx_providers(ort,'auto',operating_system='Windows')
        self.assertEqual(device,'cuda');self.assertEqual(providers[0][0],'CUDAExecutionProvider')
        session=Mock();session.get_providers.return_value=['CPUExecutionProvider']
        with self.assertRaises(RuntimeError):capabilities.verify_onnx_session(session,device)

    def test_posix_never_calls_windows_dll_api(self):
        ort=Mock()
        with temporary_directory() as folder,patch.object(capabilities.os,'add_dll_directory',create=True) as dll:
            self.assertIsNone(capabilities.prepare_cuda_libraries(folder,ort,operating_system='Linux'))
            dll.assert_not_called();ort.preload_dlls.assert_called_once_with(directory=None)

    def test_historical_runtime_markers_translate_on_posix(self):
        with temporary_directory() as folder:
            base=Path(folder)/'environments/tts/lib/python3.12/site-packages/piper';base.mkdir(parents=True);(base/'__init__.py').touch()
            marker='environments/tts-addons/piper/__init__.py'
            self.assertTrue(capabilities.runtime_file_available(marker,folder,'Linux'))
            self.assertFalse(capabilities.runtime_file_available(marker,folder,'Windows'))

    def test_workers_use_portable_root_and_catalog_not_private_install_receipts(self):
        for name in ('speech_worker.py','tts_adapters.py','research_worker.py','research_job.py','semantic-search.py'):
            source=(ROOT/'scripts/automation'/name).read_text(encoding='utf-8');ast.parse(source)
            self.assertNotIn("Path(r'C:\\AI')",source)
        source=(ROOT/'scripts/automation/speech_worker.py').read_text(encoding='utf-8')
        self.assertNotIn('reports/embedding-install.json',source)
        self.assertNotIn('os.add_dll_directory',source)


class Packs(unittest.TestCase):
    def setUp(self):
        self.temporary=temporary_directory();self.root=Path(self.temporary.name).resolve();(self.root/'configs').mkdir()
        self.raw=b'fixture model bytes';self.sha=hashlib.sha256(self.raw).hexdigest()
        self.row={'path':'models/test/model.gguf','bytes':len(self.raw),'sha256':self.sha,'url':'https://github.com/example/release/model.gguf'}
        self.model={'id':'test-model','name':'Test','adapter':'ollama','kinds':['text'],'components':[{key:self.row[key] for key in ('path','bytes','sha256')}]}
        self.pack={'id':'test-model','model_id':'test-model','name':'Test','runtime':'ollama','license':'MIT','provenance':{'url':'https://github.com/example'},'files':[self.row],'runtime_note':'Configure Ollama'}
        self.publish()
        self.disk=patch.object(model_packs.shutil,'disk_usage',return_value=Mock(free=200*1024**3));self.disk.start()
    def tearDown(self):self.disk.stop();self.temporary.cleanup()
    def publish(self):
        (self.root/'configs/model-registry.json').write_text(json.dumps({'models':[self.model]}),encoding='utf-8')
        (self.root/'configs/native-model-packs.json').write_text(json.dumps({'version':1,'packs':[self.pack]}),encoding='utf-8')
    def response(self,raw,status=200,headers=None):
        stream=io.BytesIO(raw);stream.status=status;stream.headers=headers or {};stream.geturl=lambda:self.row['url'];return stream
    def test_plan_and_list_are_network_free(self):
        with patch.object(model_packs.urllib.request,'build_opener',side_effect=AssertionError('Network forbidden')):
            plan=model_packs.plan_pack('test-model',self.root)
            self.assertEqual(plan['download_bytes'],len(self.raw));self.assertEqual(len(model_packs.list_packs(self.root)),1)
    def test_requires_license_acceptance(self):
        with self.assertRaisesRegex(ValueError,'accept'):model_packs.install_pack('test-model',self.root)
        self.assertFalse((self.root/'state').exists())
    def test_manifest_is_bound_to_catalog_hash(self):
        self.pack['files'][0]['sha256']='0'*64;self.publish()
        with self.assertRaisesRegex(ValueError,'does not match'):model_packs.plan_pack('test-model',self.root)
    def test_untrusted_http_and_traversal_are_rejected(self):
        for value in ('http://github.com/model','https://127.0.0.1/model','https://github.com.evil.invalid/model','https://user:secret@github.com/model'):
            with self.assertRaises(ValueError):model_packs._url(value)
        with self.assertRaises(ValueError):model_packs._path(self.root,'models/../state/file')
    def test_streamed_install_and_existing_reuse(self):
        http=Mock();http.open.return_value=self.response(self.raw)
        with patch.object(model_packs.urllib.request,'build_opener',return_value=http),patch.object(model_packs,'gpu_lock',return_value=contextlib.nullcontext()):
            value=model_packs.install_pack('test-model',self.root,accept_license=True)
            self.assertEqual(value['status'],'verified');self.assertEqual((self.root/self.row['path']).read_bytes(),self.raw)
            http.reset_mock();model_packs.install_pack('test-model',self.root,accept_license=True);http.open.assert_not_called()
    def test_changed_existing_file_is_preserved(self):
        target=self.root/self.row['path'];target.parent.mkdir(parents=True);target.write_bytes(b'user data')
        with self.assertRaises(FileExistsError):model_packs._download(self.row,self.root,Mock(),lambda _:None)
        self.assertEqual(target.read_bytes(),b'user data')
    def test_partial_resume_requires_exact_range(self):
        target=self.root/self.row['path'];target.parent.mkdir(parents=True)
        partial=target.with_name(target.name+'.native-'+self.sha[:16]+'.part');partial.write_bytes(self.raw[:5])
        http=Mock();http.open.return_value=self.response(self.raw[5:],206,{'Content-Range':f'bytes 5-{len(self.raw)-1}/{len(self.raw)}'})
        model_packs._download(self.row,self.root,http,lambda _:None)
        self.assertEqual(http.open.call_args[0][0].get_header('Range'),'bytes=5-');self.assertEqual(target.read_bytes(),self.raw)
    def test_corrupt_source_never_publishes(self):
        http=Mock();http.open.return_value=self.response(b'x'*len(self.raw))
        with self.assertRaisesRegex(ValueError,'SHA256'):model_packs._download(self.row,self.root,http,lambda _:None)
        self.assertFalse((self.root/self.row['path']).exists())


class ModelRuntime(unittest.TestCase):
    def test_soundfile_plan_prefers_the_wheel_with_its_native_library(self):
        with patch.object(model_runtime.platform,'system',return_value='Windows'),patch.object(model_runtime.platform,'machine',return_value='AMD64'):
            plan=model_runtime.plan_runtime('tts',ROOT)
        soundfile=next(row for row in plan['files'] if row['filename'].lower().startswith('soundfile-'))
        self.assertTrue(soundfile['filename'].endswith('-win_amd64.whl'))

    def test_explicit_acceptance_before_mutation(self):
        with temporary_directory() as folder:
            with self.assertRaises(PermissionError):model_runtime.install_runtime('tts',folder)
            self.assertEqual(list(Path(folder).iterdir()),[])
    def test_plans_do_not_download_or_install(self):
        with patch.object(model_runtime.urllib.request,'urlopen',side_effect=AssertionError('No network')):
            plan=model_runtime.plan_runtime('tts',ROOT)
            self.assertEqual(plan['download_bytes'],sum(row['bytes'] for row in plan['files']));self.assertFalse(plan['models_included']);self.assertFalse(plan['automatic_start'])
    def test_pinned_comfy_tree_has_exact_unique_content(self):
        value=json.loads((ROOT/'configs/native-comfy-source.json').read_text(encoding='utf-8'))
        self.assertEqual(len({row['path'] for row in value['files']}),len(value['files']))
        self.assertTrue(all(re.fullmatch(r'[a-f0-9]{40}',row['git_blob_sha1']) for row in value['files']))
    def test_source_extract_verifies_git_blob_and_rejects_extra_files(self):
        with temporary_directory() as folder:
            root=Path(folder);raw=b'print("safe")\n';revision='a'*40
            row={'path':'main.py','bytes':len(raw),'git_blob_sha1':hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()}
            manifest={'files':[row],'revision':revision};archive=root/'source.zip'
            with zipfile.ZipFile(archive,'w') as output:output.writestr('ComfyUI-'+revision+'/main.py',raw)
            target=root/'unpacked';target.mkdir();model_runtime._source_extract(archive,target,manifest);self.assertEqual((target/'main.py').read_bytes(),raw)
            with zipfile.ZipFile(archive,'a') as output:output.writestr('ComfyUI-'+revision+'/evil.py',raw)
            target=root/'bad';target.mkdir()
            with self.assertRaisesRegex(ValueError,'Unexpected'):model_runtime._source_extract(archive,target,manifest)
    def test_patch_requires_exact_source_context(self):
        with temporary_directory() as folder:
            root=Path(folder);(root/'comfy').mkdir();target=root/'comfy/test.py';target.write_text('value = 1\n',encoding='utf-8')
            change='--- a/comfy/test.py\n+++ b/comfy/test.py\n@@ -1 +1 @@\n-value = 1\n+value = 2\n'
            model_runtime._apply_patch(root,change);self.assertEqual(target.read_text(encoding='utf-8'),'value = 2\n')
            with self.assertRaisesRegex(ValueError,'context changed'):model_runtime._apply_patch(root,change)

    def test_native_speech_plans_have_compatible_pinned_wheels_on_all_five_targets(self):
        for system,machine in [('Windows','AMD64'),('Darwin','arm64'),('Darwin','x86_64'),('Linux','x86_64'),('Linux','aarch64')]:
            for identifier in ('tts','whisper'):
                with self.subTest(system=system,machine=machine,runtime=identifier),patch.object(model_runtime.platform,'system',return_value=system),patch.object(model_runtime.platform,'machine',return_value=machine),patch.object(model_runtime.platform,'mac_ver',return_value=('14.0',('','',''),'arm64')),patch.object(model_runtime.platform,'libc_ver',return_value=('glibc','2.28')):
                    plan=model_runtime.plan_runtime(identifier,ROOT)
                    self.assertGreater(plan['wheel_bytes'],0)
                    self.assertTrue(all(0<row['bytes']<=10_000_000_000 for row in plan['files']))

    def test_comfy_and_research_supported_runtime_plans(self):
        for system,machine in [('Windows','AMD64'),('Linux','x86_64'),('Darwin','arm64')]:
            for identifier in ('comfyui','research-models'):
                with self.subTest(system=system,runtime=identifier),patch.object(model_runtime.platform,'system',return_value=system),patch.object(model_runtime.platform,'machine',return_value=machine),patch.object(model_runtime.platform,'mac_ver',return_value=('14.0',('','',''),'arm64')),patch.object(model_runtime.platform,'libc_ver',return_value=('glibc','2.28')):
                    if identifier=='research-models' and system=='Darwin':
                        with self.assertRaises(RuntimeError):model_runtime.plan_runtime(identifier,ROOT)
                    else:self.assertGreater(model_runtime.plan_runtime(identifier,ROOT)['download_bytes'],0)


if __name__=='__main__':unittest.main()
