"""Explicit first-run engine/model setup; never installs on import or GET."""
import hashlib
import importlib
import json
from pathlib import Path
import sys
import threading
import time
import uuid

from atomic_json import save_json
from platform_runtime import ROOT,system_name

_LOCK=threading.RLock()
_PLANS={}
_OPERATION=None

def _modules():
    directory=str(Path(__file__).resolve().parents[1]/'native')
    if directory not in sys.path:sys.path.insert(0,directory)
    return importlib.import_module('model_packs'),importlib.import_module('model_runtime'),importlib.import_module('runtimes')

def busy():
    with _LOCK:return bool(_OPERATION and _OPERATION['status']=='running')

def _operation_path():
    path=ROOT/'state/native-setup/operation.json'
    if path.resolve()!=path:raise ValueError('Setup state folder is redirected')
    return path

def operation():
    with _LOCK:
        if _OPERATION:return dict(_OPERATION)
    path=_operation_path()
    if not path.is_file():return None
    if path.stat().st_size>1024**2:raise ValueError('Setup state is too large')
    value=json.loads(path.read_text(encoding='utf-8'))
    if value.get('status')=='running':value.update(status='interrupted',detail='Setup was interrupted. Inspect the plan and retry; existing files are preserved.')
    return value

def setup():
    packs,models,engines=_modules();runtimes=[]
    for identifier in ('ollama','tts','whisper','comfyui','research-models'):
        try:
            item=(engines if identifier=='ollama' else models).plan_runtime(identifier,ROOT)
            item.update(supported=True,installed=bool(item.get('existing')))
            if identifier=='ollama':
                config=ROOT/'configs/native-runtime.json'
                selected=json.loads(config.read_text(encoding='utf-8')).get('executables',{}).get('ollama') if config.is_file() else None
                item['installed']=bool(selected and Path(selected).is_file()) or (ROOT/'apps/ollama/ollama.exe').is_file()
            runtimes.append(item)
        except (ValueError,RuntimeError,FileNotFoundError) as exc:runtimes.append({'id':identifier,'name':identifier.capitalize(),'supported':False,'reason':str(exc)})
    choices=[]
    for item in packs.list_packs(ROOT):
        choices.append({**item,'installed':item['files_present'],'supported':item['capability']['supported'],'reason':item['capability']['reason'],'download_bytes':item['total_bytes']})
    return {'platform':system_name(),'runtimes':runtimes,'packs':choices,'operation':operation()}

def _fingerprint(plan):
    stable={key:value for key,value in plan.items() if key not in ('free_disk_bytes','plan_sha256')}
    return hashlib.sha256(json.dumps(stable,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def _plan(kind,identifier):
    if kind not in ('runtime','model') or not isinstance(identifier,str) or len(identifier)>80:raise ValueError('Choose a listed engine or model')
    packs,models,engines=_modules()
    value=packs.plan_pack(identifier,ROOT) if kind=='model' else (engines if identifier=='ollama' else models).plan_runtime(identifier,ROOT)
    if value.get('capability',{}).get('supported') is False:raise ValueError(value['capability']['reason'])
    return {**value,'type':kind}

def plan(kind,identifier):
    value=_plan(kind,identifier);value['plan_sha256']=_fingerprint(value)
    with _LOCK:
        current=time.monotonic()
        for key in list(_PLANS):
            if _PLANS[key][0]<current-900:del _PLANS[key]
        if len(_PLANS)>=32:_PLANS.pop(next(iter(_PLANS)))
        _PLANS[value['plan_sha256']]=(current,kind,identifier)
    return value

def install(kind,identifier,accept,plan_sha256):
    global _OPERATION
    if accept is not True:raise ValueError('Review the download plan and license before installing')
    with _LOCK:
        if busy():raise ValueError('Another setup operation is still running')
        issued=_PLANS.get(plan_sha256)
        if not issued or issued[1:]!=(kind,identifier) or issued[0]<time.monotonic()-900:raise ValueError('Review a fresh installation plan')
        current=_plan(kind,identifier)
        if _fingerprint(current)!=plan_sha256:raise ValueError('The installation plan changed. Review it again.')
        _OPERATION={'id':uuid.uuid4().hex,'type':kind,'target':identifier,'status':'running','detail':'Preparing the reviewed installation','started':time.time()}
        save_json(_operation_path(),_OPERATION)
        _PLANS.pop(plan_sha256,None)
        threading.Thread(target=_run,args=(kind,identifier),daemon=True).start()
        return dict(_OPERATION)

def _publish(**values):
    with _LOCK:
        _OPERATION.update(values)
        save_json(_operation_path(),_OPERATION)

def _run(kind,identifier):
    try:
        packs,models,engines=_modules()
        def progress(value):
            _publish(detail=str(value.get('state') or value.get('stage') or 'Installing').replace('_',' ').capitalize(),progress={key:value[key] for key in ('bytes','total_bytes','total') if key in value})
        if kind=='model':packs.install_pack(identifier,ROOT,accept_license=True,progress=progress)
        else:(engines if identifier=='ollama' else models).install_runtime(identifier,ROOT,accept=True,progress=progress)
        _publish(status='completed',detail='Installation completed. Select the installed model when creating a task.',finished=time.time())
    except Exception as exc:
        _publish(status='failed',detail='Setup stopped; existing files were preserved.',error=str(exc)[:1500],finished=time.time())
