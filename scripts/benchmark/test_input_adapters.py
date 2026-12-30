"""Uploaded-cache inputs reach their software adapters without model execution."""
import contextlib
from dataclasses import dataclass
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
from software_fixtures import temporary_directory
import unittest
from types import ModuleType,SimpleNamespace
from unittest import mock

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts/automation'))
import job_runtime
import generate_advanced
import repair_mesh
import speech_job
import model_registry
import gpu_support
import platform_runtime
import model_capabilities
from input_storage import engine_directory,is_project_input

class CapturedOutput(io.StringIO):
    def reconfigure(self,**kwargs):pass


class InputAdapterTests(unittest.TestCase):
    def worker(self,base,kind,request):
        request_path=base/'request.json';request_path.write_text(json.dumps(request),encoding='utf-8')
        result_path=base/'worker-result.json'
        source=(ROOT/'scripts/automation/speech_worker.py').read_text(encoding='utf-8')
        # Execute the real worker with a fixture installation and a fixed,
        # reviewed fake selection; no installed models or model registry needed.
        selection=request.get('selection') or {'id':'fixture-whisper','adapter':'whisper',
            'execution':{'path':'models/fixture-whisper','model_key':'small'}}
        with mock.patch.dict(os.environ),mock.patch.object(platform_runtime,'ROOT',base),mock.patch.object(model_capabilities,'select_model',return_value=selection),mock.patch.object(sys,'argv',['speech_worker.py',kind,str(request_path),str(result_path)]),mock.patch('importlib.metadata.version',return_value='fixture'):
            exec(compile(source,'speech_worker.py','exec'),{'__name__':'software_fixture'})
        return json.loads(result_path.read_text(encoding='utf-8'))

    def test_actual_speech_worker_accepts_uploaded_audio_with_mocked_decoder_and_model(self):
        import numpy as np
        @dataclass
        class Segment:
            start:float=0
            end:float=.05
            text:str='Fixture transcript'
        class Model:
            model=SimpleNamespace(compute_type='int8')
            def __init__(self,*args,**kwargs):pass
            def transcribe(self,*args,**kwargs):return [Segment()],SimpleNamespace(language='en',language_probability=1)
        package=ModuleType('faster_whisper');package.WhisperModel=Model
        audio_module=ModuleType('faster_whisper.audio');audio_module.decode_audio=mock.Mock(return_value=np.zeros(1600))
        with temporary_directory() as folder:
            base=Path(folder);path=engine_directory(base,'uploads')/'audio.wav';path.write_bytes(b'Fixture audio')
            with mock.patch.dict(sys.modules,{'faster_whisper':package,'faster_whisper.audio':audio_module}):
                result=self.worker(base,'asr',{'device':'cpu','compute_type':'int8','cases':[{'input':str(path),'language':'en'}]})
            self.assertEqual(result['cases'][0]['text'],'Fixture transcript')
            self.assertTrue(Path(result['cases'][0]['text_path']).is_file())
            self.assertEqual(audio_module.decode_audio.call_args.args[0],str(path))

    def test_actual_embedding_worker_reuses_uploaded_index_with_mocked_engine_http(self):
        model='fixture-model';digest='fixture-digest'
        with temporary_directory() as folder:
            base=Path(folder);path=engine_directory(base,'indexes')/'index.json'
            path.write_text(json.dumps({'model':model,'digest':digest,'documents':[{'id':'one','text':'Fixture'}],'vectors':[[1,0]]}),encoding='utf-8')
            reports=base/'reports';reports.mkdir();(reports/'embedding-install.json').write_text(json.dumps({'model':{'name':model,'digest':digest}}),encoding='utf-8')
            def opened(request,**kwargs):
                uri=request.full_url
                if uri.endswith('/api/tags'):data={'models':[{'name':model,'digest':digest}]}
                elif uri.endswith('/api/embed'):data={'embeddings':[[1,0]]}
                elif uri.endswith('/api/ps'):data={'models':[]}
                elif uri.endswith('/api/generate'):data={}
                else:raise AssertionError('Unexpected engine route '+uri)
                return io.BytesIO(json.dumps(data).encode())
            selected={'execution':{'model':model,'digest':digest,'dimensions':2}}
            with mock.patch.object(model_registry,'verify_selection',side_effect=lambda x:x),mock.patch.object(gpu_support,'load_ollama_gpu',return_value={'fixture':True}),mock.patch('urllib.request.build_opener',return_value=SimpleNamespace(open=opened)):
                result=self.worker(base,'embedding',{'selection':selected,'reuse_index':str(path),'queries':[{'id':'test','text':'Fixture'}]})
            self.assertEqual(result['cases'][0]['ranking'][0]['id'],'one')
            self.assertEqual(result['document_timing']['reused_index'],str(path))

    def test_video_loadimage_uses_same_new_staging_directory_as_image_input(self):
        with temporary_directory() as folder:
            base=Path(folder);source=base/'outputs/source.png';source.parent.mkdir();source.write_bytes(b'image input bytes')
            with mock.patch.object(job_runtime,'ROOT',base),mock.patch.object(generate_advanced,'ROOT',base):
                filename=job_runtime.image_input(str(source))
                graph=generate_advanced.video_graph('Fixture',42,512,320,17,image=filename)
                self.assertEqual(graph['13']['inputs']['image'],filename)
                self.assertEqual((base/'cache/engine-inputs/images'/filename).read_bytes(),source.read_bytes())
                self.assertFalse((base/'inputs').exists())

    def test_uploaded_search_index_is_accepted_without_running_embedding_model(self):
        with temporary_directory() as temporary:
            base=Path(temporary)
            path=engine_directory(base,'indexes')/'audit-fixture.json'
            path.write_text(json.dumps({'documents':[{'id':'one','text':'An index fixture'}]}),encoding='utf-8')
            try:
                fake={'worker':{'cases':[{'ranking':[{'id':'one','score':.8}]}]},'samples':[],
                      'receipt_path':'fixture','wall_seconds':0}
                for samples in ([],[{'gpu_csv':'N/A, N/A','available_ram_bytes':1024}]):
                    fake['samples']=samples
                    with mock.patch.object(platform_runtime,'ROOT',base),mock.patch.object(sys,'argv',['semantic-search.py','--query','Fixture','--index',str(path)]),mock.patch.object(speech_job,'run_job',return_value=fake) as run,contextlib.redirect_stdout(CapturedOutput()) as output:
                        runpy.run_path(str(ROOT/'scripts/automation/semantic-search.py'),run_name='audit_fixture')
                    self.assertEqual(run.call_args.args[0],'embedding')
                    self.assertEqual(run.call_args.args[1]['documents'][0]['id'],'one')
                    result=json.loads(output.getvalue());self.assertEqual(result['matches'][0]['id'],'one')
                    self.assertIsNone(result['peak_sampled_gpu_mib'])
            finally:path.unlink(missing_ok=True)

    def test_uploaded_mesh_passes_source_guard_but_unrelated_cache_file_does_not(self):
        with temporary_directory() as folder:
            base=Path(folder);path=engine_directory(base,'meshes')/'fixture.glb';path.write_bytes(b'fixture')
            with mock.patch.object(repair_mesh,'ROOT',base),mock.patch.object(repair_mesh,'progress'),mock.patch.object(repair_mesh,'load_glb',side_effect=RuntimeError('Reached geometry parser')):
                with self.assertRaisesRegex(RuntimeError,'Reached geometry parser'):repair_mesh.repair(path,base/'outputs')
                unrelated=base/'cache/unrelated.glb';unrelated.write_bytes(b'private file')
                with self.assertRaisesRegex(ValueError,'uploaded'):repair_mesh.repair(unrelated,base/'outputs')

    def test_audio_and_reused_index_admission_accept_only_their_private_cache_category(self):
        with temporary_directory() as folder:
            base=Path(folder);audio=engine_directory(base,'uploads')/'audio.wav';audio.write_bytes(b'audio')
            index=engine_directory(base,'indexes')/'index.json';index.write_bytes(b'{}')
            self.assertTrue(is_project_input(audio,base,'uploads'))
            self.assertTrue(is_project_input(index,base,'indexes'))
            self.assertFalse(is_project_input(index,base,'uploads'))
            self.assertFalse(is_project_input(base/'cache/elsewhere.wav',base,'uploads'))

    def test_redirected_legacy_input_and_output_roots_do_not_expand_read_access(self):
        with temporary_directory() as folder:
            base=Path(folder);outside=base/'personal';outside.mkdir();private=outside/'private.json';private.write_bytes(b'private')
            resolve=Path.resolve
            for name in ('inputs','outputs'):
                legacy=base/name
                def redirected(path,*args,**kwargs):
                    if path==legacy:return outside
                    if path==legacy/'private.json':return private
                    return resolve(path,*args,**kwargs)
                with mock.patch.object(Path,'resolve',redirected),mock.patch.object(job_runtime,'ROOT',base):
                    with self.assertRaises(ValueError):job_runtime.project_file(str(legacy/'private.json'))


if __name__=='__main__':unittest.main()
