"""Shared bounded operations for queued jobs and the content studio."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import urllib.request

from speech_job import ROOT, HTTP, api, job_lock, owned_running, prepare_memory
from gpu_support import load_ollama_gpu
from atomic_json import save_json
from input_storage import engine_directory,is_project_input
from platform_runtime import is_legacy_workstation

PWSH=str(ROOT/'apps/powershell/pwsh.exe')

def save(path,value):
    save_json(path,value)

def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024**2),b''):h.update(block)
    return h.hexdigest()

def progress(stage,detail='',fraction=None):
    print(json.dumps({'stage':stage,'detail':detail,'fraction':fraction}),flush=True)
    if os.environ.get('C_AI_PROGRESS'):
        save(os.environ['C_AI_PROGRESS'],{'stage':stage,'detail':detail,'fraction':fraction,'updated':datetime.datetime.now().astimezone().isoformat()})

def project_file(value,*,images=False):
    if isinstance(value,str) and value.startswith('upload:'):
        from file_store import STORE
        return STORE.stage(value,images=images)
    path=Path(value)
    if not path.is_absolute():
        if images:
            staged=engine_directory(ROOT)/path
            path=staged if staged.is_file() else ROOT/'inputs/images'/path
        else:path=ROOT/path
    path=path.resolve()
    if not (any(is_project_input(path,ROOT,category) for category in ('images','uploads','indexes','meshes'))) or not path.is_file():raise ValueError('Choose an uploaded file or an existing project input/output file')
    return path

def image_input(value):
    path=project_file(value,images=True)
    if path.suffix.lower() not in ('.png','.jpg','.jpeg','.webp'):raise ValueError('Use PNG/JPEG/WebP input')
    if isinstance(value,str) and value.startswith('upload:'):return path.name
    destination=engine_directory(ROOT)/('studio-'+digest(path)[:16]+path.suffix.lower())
    if destination.is_symlink() or destination.resolve()!=destination:raise ValueError('Working image changed')
    if not destination.exists():
        with path.open('rb') as reader,destination.open('xb') as writer:shutil.copyfileobj(reader,writer,1024**2)
    if digest(path)!=digest(destination):raise ValueError('Working image copy changed')
    return destination.name

def control(name,*arguments,logdir=None):
    allowed={'start-llm.ps1','start-images.ps1','stop-images.ps1','start-video.ps1','start-music.ps1','start-speech.ps1','stop-speech.ps1'}
    if name not in allowed:raise ValueError('Unsupported control')
    from platform_runtime import run_control
    return run_control(name,*arguments,root=ROOT,logdir=logdir)

def stop_comfy():
    if owned_running('comfyui'):
        queue=api('http://127.0.0.1:8188/queue')
        if queue.get('queue_running') or queue.get('queue_pending'):raise RuntimeError('ComfyUI has active or queued work')
        control('stop-images.ps1')

def chat(prompt,*,context=2048,limit=256,schema=None,images=None,selection=None):
    if selection is None and not is_legacy_workstation():
        from model_capabilities import select_model
        selection=select_model('text')
    stop_comfy();control('start-llm.ps1')
    config=json.loads((ROOT/'configs/llm-baseline.json').read_text(encoding='utf-8-sig')) if is_legacy_workstation() else {'options':{}}
    options={**config['options']}
    if selection:
        from model_registry import verify_selection
        selection=verify_selection(selection)
        config={**config,'model':selection['execution']['model'],'expected_digest':selection['execution']['digest']}
        options.update(selection.get('tuning',{}))
        if images and not selection['execution'].get('vision',False):raise ValueError('This model does not support image input')
    with job_lock():
        prepare_memory()
        assert any(m['name']==config['model'] and m['digest']==config['expected_digest'] for m in api('http://127.0.0.1:11434/api/tags')['models']), 'Model digest changed'
        execution=load_ollama_gpu(config['model'],{**options,'num_ctx':context})
        body={'model':config['model'],'messages':[{'role':'user','content':prompt}],'think':False,'stream':False,'keep_alive':0,'options':{**options,'num_ctx':context,'num_predict':limit}}
        if schema:body['format']=schema
        if images:
            import base64
            body['messages'][0]['images']=[base64.b64encode(project_file(p,images=True).read_bytes()).decode() for p in images]
        request=urllib.request.Request('http://127.0.0.1:11434/api/chat',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
        with HTTP.open(request,timeout=300) as response:result=json.load(response)
        result['execution']=execution
    return result

def ffmpeg_bins():
    if not is_legacy_workstation():
        path=ROOT/'configs/native-runtime.json'
        config=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        result={}
        for key in ('ffmpeg','ffprobe'):
            value=config.get('executables',{}).get(key)
            expected=config.get('binary_sha256',{}).get(key)
            if not value or not expected:raise RuntimeError('Complete video needs FFmpeg and ffprobe. Enroll existing binaries with scripts/native/configure_media.py; other tasks remain available.')
            binary=Path(value)
            if not binary.is_absolute() or not binary.is_file() or digest(binary)!=expected:raise RuntimeError('The enrolled '+key+' binary changed; review and enroll it again')
            result[key]=str(binary)
        return result
    receipt=json.loads((ROOT/'reports/ffmpeg-install.json').read_text(encoding='utf-8'))
    for item in receipt['binaries'].values():
        if digest(item['path'])!=item['sha256']:raise RuntimeError('FFmpeg binary changed')
    return {key:item['path'] for key,item in receipt['binaries'].items()}

def artifact(path):
    path=Path(path).resolve()
    if not path.is_relative_to((ROOT/'outputs').resolve()):raise ValueError('Output outside workspace outputs')
    return {'path':str(path),'bytes':path.stat().st_size,'sha256':digest(path),'url':'/artifacts/'+path.relative_to(ROOT/'outputs').as_posix()}
