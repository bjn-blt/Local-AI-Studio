"""Cooperative RAM recovery. Never suspends a process or unloads live tensors."""
import datetime
import json
import os
from pathlib import Path
import re
import sys
import threading
import time

import psutil
if __package__=='comfy':
    from .project_atomic_json import save_json
else:
    from atomic_json import save_json

ROOT=Path(os.environ.get('LOCAL_AI_STUDIO_HOME') or Path(__file__).resolve().parents[3 if __package__=='comfy' else 2])
GIB=1024**3
START_BYTES=2*GIB
RESUME_BYTES=int(2.25*GIB)
CRITICAL_BYTES=256*1024**2
WAIT_LIMIT=1800


def queue_memory_path(job_id=None):
    job_id=job_id or os.environ.get('C_AI_QUEUE_JOB_ID','')
    return ROOT/'logs/queue'/(job_id+'.memory.json') if re.fullmatch('[a-f0-9]{32}',job_id) else None


def publish(path,value):
    if path is None:return
    value={**value,'updated':datetime.datetime.now().astimezone().isoformat()}
    save_json(path,value)


class MemoryGate:
    def __init__(self,path=None,*,phase='before_loading',prompt_id=None):
        self.path=path;self.phase=phase;self.prompt_id=prompt_id;self.paused_seconds=0.0

    def state(self,status,available,started=None,detail=None):
        value={'state':status,'phase':self.phase,'prompt_id':self.prompt_id,'available_bytes':available,
               'pause_started_epoch':started,'paused_seconds':self.paused_seconds,'owner_pid':os.getpid(),
               'detail':detail or ('Waiting for RAM: close unused apps. Execution resumes automatically after at least 2.25 GiB is free for three checks.' if status=='waiting' else 'RAM recovered; continuing the same job.')}
        publish(self.path,value)

    def wait(self,*,available=None,check_cancel=None,sleep=None,clock=None,epoch=None):
        available=available or (lambda:psutil.virtual_memory().available)
        sleep=sleep or time.sleep;clock=clock or time.monotonic;epoch=epoch or time.time
        if check_cancel:check_cancel()
        free=available()
        if free>=START_BYTES:return 0.0
        started=clock();wall=epoch();stable=0;critical_since=None
        while True:
            if check_cancel:check_cancel()
            self.state('waiting',free,wall)
            if free>=RESUME_BYTES:stable+=1
            else:stable=0
            if stable>=3:
                waited=clock()-started;self.paused_seconds+=waited
                self.state('resumed',free);return waited
            if free<CRITICAL_BYTES:
                if critical_since is None:critical_since=clock()
                if clock()-critical_since>=5:
                    detail='RAM remained below 256 MiB for five seconds; stopping safely to release this job.'
                    self.state('aborted',free,detail=detail);raise MemoryError(detail)
            else:critical_since=None
            if clock()-started>=WAIT_LIMIT:
                detail='RAM recovery wait exceeded 30 minutes; this job stopped with partial files retained.'
                self.state('aborted',free,detail=detail);raise TimeoutError(detail)
            sleep(1);free=available()


def wait_before_loading():
    return MemoryGate(queue_memory_path()).wait()


def read_memory_state(path):
    try:return json.loads(Path(path).read_text(encoding='utf-8')) if path else {}
    except (OSError,ValueError):return {}


def paused_seconds(prompt_id):
    path=queue_memory_path() or ROOT/'logs'/('comfy-memory-'+prompt_id+'.json')
    state=read_memory_state(path)
    if state.get('prompt_id')!=prompt_id:return 0.0
    duration=state.get('paused_seconds',0)
    if state.get('state')=='waiting' and state.get('pause_started_epoch'):
        duration+=max(0,time.time()-state['pause_started_epoch'])
    return duration


def check_running_memory(free_bytes,prompt_id,low_samples):
    """Only replace the old emergency guard when this prompt acknowledged a pause."""
    path=queue_memory_path() or ROOT/'logs'/('comfy-memory-'+prompt_id+'.json')
    state=read_memory_state(path)
    waiting=state.get('prompt_id')==prompt_id and state.get('state')=='waiting'
    low_samples=low_samples+1 if free_bytes<GIB and not waiting else 0
    if low_samples>=3:
        raise MemoryError('Available RAM stayed below 1 GiB without a cooperative checkpoint; stopping this job to protect the system.')
    return low_samples


_checkpoint_lock=threading.RLock()
_checked_at=0.0
_active_key=None
_active_gate=None


def comfy_checkpoint():
    """Called outside Comfy's interrupt mutex, at its existing cancellation points."""
    global _checked_at,_active_key,_active_gate
    current=time.monotonic()
    if current-_checked_at<0.25:return
    # This pinned Comfy/Python version names its dedicated execution thread this
    # way. Never block its HTTP event loop, including validation of new prompts.
    if not threading.current_thread().name.endswith('(prompt_worker)'):return
    module=sys.modules.get('server');server=getattr(getattr(module,'PromptServer',None),'instance',None)
    if server is None:return
    with _checkpoint_lock:
        _checked_at=time.monotonic()
        running,_=server.prompt_queue.get_current_queue()
        if not running:return
        record=running[0];prompt_id=record[1];client=record[3].get('client_id','')
        job_id=client[6:] if client.startswith('queue-') else ''
        path=queue_memory_path(job_id) if job_id else None
        if path is None:
            if client not in ('local-ai-workstation','local-ai-advanced','local-ai-extra'):return
            if not re.fullmatch('[a-fA-F0-9-]{1,64}',prompt_id):return
            path=ROOT/'logs'/('comfy-memory-'+prompt_id+'.json')
        key=(client,prompt_id)
        if key!=_active_key:
            _active_key=key;_active_gate=MemoryGate(path,phase='inference',prompt_id=prompt_id)
            _active_gate.state('running',psutil.virtual_memory().available,detail='Cooperative RAM checkpoints active.')
        management=sys.modules['comfy.model_management']
        def cancelled():
            if management.processing_interrupted():raise management.InterruptProcessingException()
        _active_gate.wait(check_cancel=cancelled)
