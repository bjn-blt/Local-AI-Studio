"""Windows sharing conflicts and diagnostic failures must not lose completed work."""
import contextlib
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import tempfile
from software_fixtures import temporary_directory
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
from atomic_json import save_json
import gpu_support
import queue_server as queue


class SnapshotTests(unittest.TestCase):
    @unittest.skipUnless(os.name=='nt','Windows file-sharing regression')
    def test_locked_reader_releases_then_atomic_save_succeeds(self):
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.CreateFileW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,wintypes.LPVOID,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
        kernel.CreateFileW.restype=wintypes.HANDLE
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        with temporary_directory() as directory:
            path=Path(directory)/'gpu.json';save_json(path,{'sample':0})
            # Emulate a reader that shares reads but not deletion/renaming.
            handle=kernel.CreateFileW(str(path),0x80000000,1,None,3,0,None)
            self.assertNotEqual(handle,wintypes.HANDLE(-1).value)
            probe=Path(directory)/'probe.tmp';probe.write_text('{}')
            try:
                with self.assertRaises(PermissionError):probe.replace(path)
            except BaseException:
                kernel.CloseHandle(handle);raise
            released=threading.Event()
            def unlock():
                time.sleep(.12);kernel.CloseHandle(handle);released.set()
            thread=threading.Thread(target=unlock);thread.start()
            try:save_json(path,{'sample':1})
            finally:thread.join()
            self.assertTrue(released.is_set())
            self.assertEqual(json.loads(path.read_text()),{'sample':1})
            self.assertFalse(list(Path(directory).glob('.gpu.json.*.tmp')))

    def test_concurrent_writers_and_polling_readers_never_see_partial_json(self):
        with temporary_directory() as directory:
            path=Path(directory)/'gpu.json';save_json(path,{'value':'start','payload':'start'*1000})
            errors=[];done=threading.Event();observed=[];reader_ready=threading.Event()
            def write(label):
                try:
                    for i in range(20):
                        value=f'{label}-{i}';save_json(path,{'value':value,'payload':value*1000})
                except BaseException as exc:errors.append(exc)
            def read():
                while not done.is_set():
                    try:
                        data=json.loads(path.read_text());self.assertEqual(data['payload'],data['value']*1000)
                        observed.append(data['value']);reader_ready.set()
                    except PermissionError:pass
                    except BaseException as exc:errors.append(exc);break
                    # A polling reader must yield between opens. A continuously
                    # reopened Windows non-delete-sharing handle can otherwise
                    # starve a deliberately bounded atomic-rename retry budget.
                    done.wait(.002)
            reader=threading.Thread(target=read);reader.start()
            self.assertTrue(reader_ready.wait(2),'The reader must observe valid JSON before writers begin')
            writers=[threading.Thread(target=write,args=(str(i),)) for i in range(3)]
            for thread in writers:thread.start()
            for thread in writers:thread.join()
            done.set();reader.join()
            self.assertEqual(errors,[])
            self.assertTrue(observed)
            self.assertFalse(list(Path(directory).glob('*.tmp')))

    def test_permanent_write_failure_is_bounded_and_preserves_old_essential_data(self):
        with temporary_directory() as directory:
            path=Path(directory)/'result.json';save_json(path,{'kept':True})
            with mock.patch.object(Path,'replace',side_effect=PermissionError('persistent lock')):
                started=time.monotonic()
                with self.assertRaises(PermissionError):save_json(path,{'kept':False},retry_seconds=.03)
            self.assertLess(time.monotonic()-started,.5)
            self.assertEqual(json.loads(path.read_text()),{'kept':True})
            self.assertFalse(list(Path(directory).glob('*.tmp')))


class TelemetryTests(unittest.TestCase):
    def test_service_identity_allows_canonical_path_but_rejects_other_executable(self):
        import speech_job
        with temporary_directory() as directory:
            root=Path(directory);(root/'logs').mkdir();(root/'alias').mkdir()
            executable=root/'python.exe';executable.touch()
            save_json(root/'logs/speech-process.json',{'pid':123,'executable':str(root/'alias/../python.exe'),'started':'1970-01-01T00:00:01+00:00'})
            process=mock.Mock(exe=lambda:str(executable),create_time=lambda:1)
            with mock.patch.object(speech_job,'ROOT',root),mock.patch.object(speech_job.psutil,'Process',return_value=process):
                self.assertTrue(speech_job.owned_running('speech'))
                process.exe=lambda:str(root/'other.exe')
                with self.assertRaisesRegex(RuntimeError,'identity changed'):speech_job.owned_running('speech')

    def test_nvidia_failure_includes_driver_diagnostic(self):
        error=gpu_support.subprocess.CalledProcessError(255,['nvidia-smi'],output='Failed to initialize NVML: Unknown Error')
        with mock.patch.object(gpu_support.shutil,'which',return_value='nvidia-smi'),mock.patch.object(gpu_support.subprocess,'check_output',side_effect=error):
            with self.assertRaisesRegex(RuntimeError,'Failed to initialize NVML'):gpu_support.read_gpus()

    def test_recovered_sample_clears_old_query_and_persistence_errors(self):
        record={'telemetry_error':'old query','persistence_error':'old save'}
        with mock.patch.object(queue,'read_gpus',return_value=[]),mock.patch.object(queue,'save'):
            queue.sample_job_gpu('a'*32,record)
        self.assertNotIn('telemetry_error',record);self.assertNotIn('persistence_error',record)
        self.assertEqual(record['samples'],1)

    def test_worker_completes_successful_result_even_when_all_gpu_saves_are_denied(self):
        with temporary_directory() as directory:
            root=Path(directory);state=root/'state';logs=root/'logs';state.mkdir();logs.mkdir()
            stopped=threading.Event();job_id='b'*32;result={'text':'Completed fixture, no model inference'}
            save_json(logs/(job_id+'.result.json'),result)
            class Process:
                pid=123;returncode=0;polls=0
                def poll(self):
                    self.polls+=1
                    if self.polls==1:return None
                    stopped.set();return 0
            def save(path,value):
                if str(path).endswith('.gpu.json'):raise PermissionError('persistent telemetry lock')
                save_json(path,value)
            with contextlib.ExitStack() as stack:
                for name,value in [('STATE',state),('LOGS',logs),('STOP',stopped),('save',save),('job_lock',contextlib.nullcontext),('read_gpus',lambda:[])]:
                    stack.enter_context(mock.patch.object(queue,name,value))
                stack.enter_context(mock.patch.object(queue,'waiting_memory',return_value=None))
                stack.enter_context(mock.patch.object(queue.STORE,'settings',side_effect=OSError('optional metadata unavailable')))
                stack.enter_context(mock.patch.object(queue.subprocess,'Popen',return_value=Process()))
                stack.enter_context(mock.patch.object(queue.psutil,'Process',return_value=mock.Mock(create_time=lambda:1)))
                terminate=stack.enter_context(mock.patch.object(queue,'terminate_worker'))
                with queue.database() as db:
                    db.execute('CREATE TABLE jobs (id TEXT PRIMARY KEY,kind TEXT,input TEXT,status TEXT,created TEXT,started TEXT,finished TEXT,result TEXT,error TEXT,pid INTEGER,process_started REAL)')
                    db.execute('INSERT INTO jobs (id,kind,input,status,created) VALUES (?,?,?,?,?)',(job_id,'text','{}','queued','now'))
                with self.assertLogs(queue.__name__,level='WARNING'):queue.worker()
                job=queue.find(job_id)
                self.assertEqual(job['status'],'completed');self.assertEqual(job['result'],result)
                self.assertIsNone(job['error']);terminate.assert_not_called()


if __name__=='__main__':unittest.main()
