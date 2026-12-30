"""Regression for WindowsPath passed to psutil's Windows native extension."""
import sys
from pathlib import Path
import unittest
from unittest import mock
import contextlib
from software_fixtures import temporary_directory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'automation'))
import queue_server
import gpu_support


class ResourcesTests(unittest.TestCase):
    def setUp(self):
        self.stack=contextlib.ExitStack();self.addCleanup(self.stack.close)
        directory=self.stack.enter_context(temporary_directory())
        self.stack.enter_context(mock.patch.object(queue_server,'ROOT',Path(directory)))
        self.stack.enter_context(mock.patch.object(queue_server,'STATE',Path(directory)/'state/queue'))
        self.stack.enter_context(mock.patch.object(queue_server,'LOGS',Path(directory)/'logs/queue'))
        self.stack.enter_context(mock.patch.object(queue_server,'ACTIVE',None))
        self.stack.enter_context(mock.patch.object(queue_server,'MEMORY_SNAPSHOT',None))
        queue_server.initialize_database()

    def test_real_native_disk_reading_is_json_serializable(self):
        # Use the installed psutil/native disk call: mocking it hid this bug.
        with mock.patch.object(gpu_support, 'query_nvidia', return_value='0, GPU-test, NVIDIA RTX 4050, 0, 6141, 0, 41'):
            reading = queue_server.resources()
        self.assertGreater(reading['disk_free_bytes'], 0)
        self.assertGreater(reading['ram_total_bytes'], 0)
        self.assertEqual(reading['gpus'][0]['memory_total_mib'], 6141)
        queue_server.json.dumps(reading)

    def test_missing_gpu_telemetry_keeps_ram_and_disk(self):
        with mock.patch.object(queue_server,'read_gpus',side_effect=OSError('GPU telemetry unavailable')):
            reading = queue_server.resources()
        self.assertGreater(reading['disk_free_bytes'], 0)
        self.assertIn('GPU telemetry unavailable', reading['gpu_error'])

    def test_ram_users_group_process_names_and_skip_unreadable_values(self):
        from types import SimpleNamespace
        def process(name,rss):
            return SimpleNamespace(info={'name':name,'memory_info':SimpleNamespace(rss=rss) if rss is not None else None})
        values=[process('Firefox.exe',100),process('firefox.exe',200),process('other.exe',250),
                process('denied.exe',None),process(None,999),process('empty.exe',0),process('third.exe',50),process('fourth.exe',1)]
        with mock.patch.object(queue_server.psutil,'process_iter',return_value=values):
            groups=queue_server.top_memory_processes()
        self.assertEqual([item['rss_bytes'] for item in groups],[300,250,50])
        self.assertEqual(groups[0]['processes'],2)

    def test_process_inventory_failure_keeps_other_resource_readings(self):
        with mock.patch.object(queue_server,'top_memory_processes',side_effect=OSError('Unavailable')):
            with mock.patch.object(queue_server,'read_gpus',return_value=[]):
                reading=queue_server.resources()
        self.assertGreater(reading['ram_available_bytes'],0)
        self.assertEqual(reading['process_memory_error'],'Unavailable')


class GpuPolicyTests(unittest.TestCase):
    def setUp(self):
        # Preserve explicit strict-CUDA regression cases independently of the
        # runner's own GPU or a fresh native installation's Auto policy.
        self.policy=mock.patch.object(gpu_support,'backend_policy',return_value='cuda')
        self.policy.start();self.addCleanup(self.policy.stop)

    def test_low_memory_keeps_model_jobs_waiting_but_not_simple_utilities(self):
        from gpu_support import waiting_memory
        self.assertIn('Waiting for RAM', waiting_memory('text', 1024**3))
        self.assertIsNone(waiting_memory('text', 2 * 1024**3))
        self.assertIsNone(waiting_memory('recolor', 1024**3))

    def test_gpu_sample_peaks_survive_idle_and_unknown_readings(self):
        from gpu_support import observe_job
        record = {}
        observe_job(record, [{'uuid':'GPU-test','name':'RTX','memory_used_mib':3500,'utilization_percent':99}])
        observe_job(record, [{'uuid':'GPU-test','name':'RTX','memory_used_mib':0,'utilization_percent':0}])
        observe_job(record, [{'uuid':'GPU-test','name':'RTX','memory_used_mib':None,'utilization_percent':None}])
        self.assertEqual(record['devices']['GPU-test']['peak_sampled_vram_mib'],3500)
        self.assertEqual(record['devices']['GPU-test']['peak_sampled_utilization_percent'],99)

    def test_comfy_cpu_only_backend_is_rejected(self):
        from gpu_support import require_comfy_cuda
        with self.assertRaisesRegex(RuntimeError,'CPU generation requires an explicit CPU'):
            require_comfy_cuda({'devices':[{'type':'cpu','name':'cpu'}]})
        self.assertEqual(len(require_comfy_cuda({'devices':[{'type':'cuda','name':'cuda:0 RTX'}]})),1)

    def test_unknown_gpu_values_are_not_reported_as_zero(self):
        from gpu_support import read_gpus
        with mock.patch.object(gpu_support,'query_nvidia',return_value='0, GPU-test, RTX, N/A, 6141, N/A, 41'):
            reading=read_gpus()[0]
        self.assertIsNone(reading['memory_used_mib'])
        self.assertIsNone(reading['utilization_percent'])

    def test_ollama_cpu_only_placement_is_unloaded_and_rejected(self):
        import io,json
        from gpu_support import load_ollama_gpu
        http=mock.Mock()
        http.open.side_effect=[io.BytesIO(json.dumps(value).encode()) for value in [
            {'done':True},{'models':[{'name':'test-model','size_vram':0,'size':1000}]},{'done':True}]]
        with mock.patch('gpu_support.urllib.request.build_opener',return_value=http):
            with self.assertRaisesRegex(RuntimeError,'CPU-only fallback refused'):
                load_ollama_gpu('test-model',{'num_ctx':2048})
        final_request=http.open.call_args_list[-1].args[0]
        self.assertEqual(json.loads(final_request.data)['keep_alive'],0)

    def test_embedding_gpu_check_uses_embedding_api(self):
        import io,json
        from gpu_support import load_ollama_gpu
        http=mock.Mock()
        http.open.side_effect=[io.BytesIO(json.dumps(value).encode()) for value in [
            {'embeddings':[[1.0]]},{'models':[{'name':'embedding','size_vram':1000,'size':1000}]}]]
        with mock.patch('gpu_support.urllib.request.build_opener',return_value=http):
            result=load_ollama_gpu('embedding',{'num_ctx':512},embedding=True)
        self.assertTrue(http.open.call_args_list[0].args[0].full_url.endswith('/api/embed'))
        self.assertEqual(result['gpu_resident_bytes'],1000)


if __name__ == '__main__':
    unittest.main()
