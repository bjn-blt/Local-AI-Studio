"""Integrate experimental CUDA workers with the existing project job guard."""
import json
import os
from pathlib import Path
import subprocess
import time

import psutil

from job_runtime import ROOT,artifact,progress,save,stop_comfy
from memory_recovery import check_running_memory,queue_memory_path,read_memory_state
from speech_job import job_lock,prepare_memory
from platform_runtime import python_executable
from model_capabilities import require_supported,select_model


def run_research(kind,payload,work,selection=None):
    if kind not in ('decision','ncm'):raise ValueError('Unsupported research model')
    selection=select_model(kind,selection)
    require_supported(selection['adapter'])
    work=Path(work).resolve()
    if not work.is_relative_to((ROOT/'outputs').resolve()):raise ValueError('Research output must stay within the project working outputs')
    work.mkdir(parents=True,exist_ok=True)
    request=work/'research-request.json';output=work/'research-result.json';log=work/'research-engine.log'
    save(request,{'kind':kind,'input':payload,'selection':selection})
    # The PowerShell lifecycle helper acquires this same cross-process mutex.
    # Finish the idle-service handoff before taking the worker's ownership lock.
    stop_comfy()
    with job_lock():
        prepare_memory()
        env=os.environ.copy();env.update(PYTHONUTF8='1',PYTHONIOENCODING='utf-8',CUDA_VISIBLE_DEVICES='0')
        started=time.monotonic();child=None;low_samples=0
        with log.open('w',encoding='utf-8') as stream:
            try:
                child=subprocess.Popen([str(python_executable('research-models')),'-u',
                    str(ROOT/'scripts/automation/research_worker.py'),str(request),str(output)],cwd=ROOT,env=env,stdout=stream,stderr=subprocess.STDOUT)
                while child.poll() is None:
                    job_id=os.environ.get('C_AI_QUEUE_JOB_ID','research')
                    low_samples=check_running_memory(psutil.virtual_memory().available,job_id,low_samples)
                    state=read_memory_state(queue_memory_path())
                    paused=state.get('paused_seconds',0)
                    if state.get('state')=='waiting' and state.get('pause_started_epoch'):paused+=max(0,time.time()-state['pause_started_epoch'])
                    if time.monotonic()-started-paused>600:raise TimeoutError('Research worker exceeded ten minutes of active time')
                    time.sleep(.5)
                result=json.loads(output.read_text(encoding='utf-8')) if output.exists() else {}
                if child.returncode or 'error' in result:raise RuntimeError(result.get('error','Research worker failed; inspect '+str(log)))
            finally:
                if child is not None and child.poll() is None:
                    child.terminate()
                    try:child.wait(timeout=10)
                    except subprocess.TimeoutExpired:child.kill();child.wait(timeout=5)
    text_path=work/('decision.txt' if kind=='decision' else 'summary.txt');text_path.write_text(result['text'],encoding='utf-8')
    return {**result,'artifacts':[{**artifact(text_path),'label':'Decision' if kind=='decision' else 'Summary'},
                                {**artifact(output),'label':'Settings' if kind=='decision' else 'Concept refinements'}]}
