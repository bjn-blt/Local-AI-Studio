"""Bounded local speech subprocess, shared GPU-job mutex and resource evidence."""
import contextlib
import ctypes
from ctypes import wintypes
import datetime
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import psutil
from gpu_support import query_nvidia
from platform_runtime import python_executable,is_legacy_workstation

from platform_runtime import ROOT
HTTP=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def api(url,body=None):
 data=None if body is None else json.dumps(body).encode()
 with HTTP.open(urllib.request.Request(url,data=data,headers={'Content-Type':'application/json'}),timeout=15) as response:
  raw=response.read()
  return json.loads(raw) if raw else {}

def job_lock():
    from platform_runtime import gpu_lock
    return gpu_lock(root=ROOT)

def owned_running(name):
 path=ROOT/f'logs/{name}-process.json'
 if not path.exists():return False
 state=json.loads(path.read_text(encoding='utf-8-sig'))
 try:process=psutil.Process(state['pid'])
 except psutil.NoSuchProcess:return False
 expected=datetime.datetime.fromisoformat(state['started'].replace('Z','+00:00')).timestamp()
 if Path(process.exe()).resolve()!=Path(state['executable']).resolve() or abs(process.create_time()-expected)>0.1:
  raise RuntimeError(f'Recorded {name} identity changed; refusing automatic handoff')
 return True

def prepare_memory():
 if owned_running('comfyui'):
  queue=api('http://127.0.0.1:8188/queue')
  if queue.get('queue_running') or queue.get('queue_pending'):raise RuntimeError('Image work is queued or running')
  api('http://127.0.0.1:8188/free',{'unload_models':True,'free_memory':True})
 if owned_running('ollama'):
  for model in api('http://127.0.0.1:11434/api/ps').get('models',[]):
   api('http://127.0.0.1:11434/api/generate',{'model':model['name'],'keep_alive':0})
 from memory_recovery import wait_before_loading
 wait_before_loading()

def run_job(kind,request):
 if kind not in ('tts','asr','embedding'):raise ValueError('Unknown worker')
 if not request.get('selection') and not is_legacy_workstation():
  from model_capabilities import select_model
  request={**request,'selection':select_model('search' if kind=='embedding' else kind)}
 if kind=='asr' and request.get('model')=='turbo' and any(case.get('task')=='translate' for case in request.get('cases',[])):
  raise ValueError('Whisper turbo is not trained for translation; select small for this preset')
 stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
 directory=ROOT/'benchmarks/raw/speech';directory.mkdir(parents=True,exist_ok=True)
 request_path=directory/f'{kind}-{stamp}.request.json';output_path=directory/f'{kind}-{stamp}.output.json'
 receipt_path=directory/f'{kind}-{stamp}.json';log_path=ROOT/f'logs/{kind}-{stamp}.log'
 request_path.write_text(json.dumps(request,ensure_ascii=False),encoding='utf-8')
 result={'kind':kind,'started':datetime.datetime.now().astimezone().isoformat(),'request':request,'samples':[],'passed':False,'worker_log':str(log_path)}
 child=None
 with job_lock():
  try:
   if kind in ('tts','asr') and not request.get('selection'):
    install=json.loads((ROOT/'reports/speech-model-install.json').read_text())
    assert install['verified'],'Speech model integrity not verified'
    needed='kokoro' if kind=='tts' else 'whisper-small'
    if kind=='tts' or request.get('model','small')=='small':
     for item in install['files']:
      if Path(item['path']).parent.name==needed:assert Path(item['path']).stat().st_size==item['bytes']
   if kind=='embedding' and not request.get('selection'):
    install=json.loads((ROOT/'reports/embedding-install.json').read_text(encoding='utf-8-sig'))
    assert install['verified'] and owned_running('ollama'),'Verified project embedding/Ollama required'
    for item in install['blobChecks']:
     assert (ROOT/'models/llm/blobs'/item['digest'].replace(':','-')).stat().st_size==item['bytes']
   if kind=='asr' and request.get('model')=='turbo' and not request.get('selection'):
    turbo=json.loads((ROOT/'reports/whisper-turbo-install.json').read_text())
    assert turbo['verified'],'Turbo integrity not verified'
    for item in turbo['files']:assert Path(item['path']).stat().st_size==item['bytes']
   prepare_memory()
   interpreter=python_executable('tts' if kind=='tts' else 'whisper',ROOT)
   start=time.perf_counter()
   with log_path.open('w',encoding='utf-8') as log:
    child=subprocess.Popen([str(interpreter),str(ROOT/'scripts/automation/speech_worker.py'),kind,str(request_path),str(output_path)],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
    low=0
    while child.poll() is None:
     available=psutil.virtual_memory().available
     memory=0
     try:
      parent=psutil.Process(child.pid)
      for process in [parent]+parent.children(recursive=True):
       try:memory+=process.memory_info().rss
       except psutil.NoSuchProcess:pass
     except psutil.NoSuchProcess:pass
     sample={'time':time.time(),'available_ram_bytes':available,'worker_tree_rss_bytes':memory}
     try:sample['gpu_csv']=query_nvidia('memory.used,utilization.gpu,temperature.gpu')
     except Exception as exc:sample['telemetry_error']=str(exc)
     result['samples'].append(sample)
     low=low+1 if available<1024**3 else 0
     if low>=3:raise RuntimeError('Speech worker stopped: available RAM below 1 GiB for three samples')
     if time.perf_counter()-start>600:raise TimeoutError('Speech worker exceeded 600 seconds')
     time.sleep(0.5)
   result['wall_seconds']=time.perf_counter()-start
   if child.returncode:
    if output_path.exists():result['worker_partial']=json.loads(output_path.read_text(encoding='utf-8'))
    raise RuntimeError(f'Worker exit {child.returncode}; inspect {log_path}')
   result['worker']=json.loads(output_path.read_text(encoding='utf-8'))
   result['passed']=True
  except Exception as exc:
   result['error']=str(exc)
   if child is not None and child.poll() is None:
    try:
     spawned=psutil.Process(child.pid)
     # Only terminate descendants of this newly spawned, still-live worker.
     for process in reversed(spawned.children(recursive=True)):
      try:process.terminate()
      except psutil.NoSuchProcess:pass
     child.terminate();child.wait(timeout=10)
    except psutil.NoSuchProcess:pass
   raise
  finally:
   result['finished']=datetime.datetime.now().astimezone().isoformat()
   result['receipt_path']=str(receipt_path)
   result['limitations']=['Resource samples may miss spikes; RSS sums only this worker process tree.','Wall time includes interpreter startup, model load, work and polling.','Valid audio/transcript is not an expert quality assessment.']
   receipt_path.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
 return result

if __name__=='__main__':
 sys.stdout.reconfigure(encoding='utf-8')
 if len(sys.argv)!=3:raise SystemExit('Usage: speech_job.py tts|asr request.json')
 print(json.dumps(run_job(sys.argv[1],json.loads(Path(sys.argv[2]).read_text(encoding='utf-8-sig'))),indent=2,ensure_ascii=False))
