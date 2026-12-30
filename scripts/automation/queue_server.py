"""Loopback-only persistent FIFO queue; one subprocess worker for every modality."""
import contextlib
import datetime
import http.server
import json
import logging
import math
import mimetypes
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
import time
import urllib.parse
import uuid

import psutil
from platform_runtime import worker_python,system_name,backend_policy
import native_provisioning
from job_runtime import ROOT,save
from queue_contracts import FIELDS,DEFAULTS,REQUIRED,validate,effective_settings
from file_store import STORE,choose_folder,upload_extensions,file_policy,READABLE_RESULT_KINDS,RetryInputsUnavailable
from speech_job import api,job_lock,owned_running
from gpu_support import read_gpus,observe_job,waiting_memory
from memory_recovery import queue_memory_path,read_memory_state
from task_estimates import estimate
from runtime_context import snapshot as runtime_context_snapshot

BASE='http://127.0.0.1:8002';STATE=ROOT/'state/queue';LOGS=ROOT/'logs/queue'
STOP=threading.Event();WAKE=threading.Event();LOCK=threading.RLock()
ID=re.compile(r'^[a-f0-9]{32}$')
ACTIVE=None
MEMORY_SNAPSHOT=None
MEMORY_SNAPSHOT_LOCK=threading.Lock()
ESTIMATE_HISTORY=None
ESTIMATE_HISTORY_LOCK=threading.Lock()

def now():return datetime.datetime.now().astimezone().isoformat()
@contextlib.contextmanager
def database():
    con=sqlite3.connect(STATE/'jobs.sqlite3',timeout=10);con.row_factory=sqlite3.Row
    try:yield con;con.commit()
    finally:con.close()
def initialize_database():
    """Create owned storage only when explicitly starting the queue service."""
    STATE.mkdir(parents=True,exist_ok=True);LOGS.mkdir(parents=True,exist_ok=True)
    with database() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY,kind TEXT,input TEXT,status TEXT,created TEXT,started TEXT,finished TEXT,result TEXT,error TEXT,pid INTEGER,process_started REAL)')

def find(job_id):
    if not ID.fullmatch(job_id):raise KeyError('Invalid job id')
    with database() as db:row=db.execute('SELECT * FROM jobs WHERE id=?',(job_id,)).fetchone()
    if not row:raise KeyError('Job not found')
    value=dict(row);value['input']=json.loads(value['input'])
    if value['result']:value['result']=json.loads(value['result'])
    try:value['settings']=STORE.settings(job_id) or {'values':value['input'],'captured':False}
    except (OSError,sqlite3.Error,ValueError):
        # Optional display metadata must never enter the job failure path.
        value['settings']={'values':value['input'],'captured':False}
    progress=LOGS/(job_id+'.progress.json')
    if progress.exists():
        try:value['progress']=json.loads(progress.read_text(encoding='utf-8'))
        except (ValueError,OSError):pass
    gpu=LOGS/(job_id+'.gpu.json')
    if gpu.exists():
        try:value['gpu']=json.loads(gpu.read_text(encoding='utf-8'))
        except (ValueError,OSError):pass
    memory=read_memory_state(queue_memory_path(job_id))
    if memory:
        value['memory']=memory
        if memory.get('state')=='waiting' and value['status']=='running':
            value['progress']={**value.get('progress',{}),'stage':'waiting_memory','detail':memory['detail']}
    return value

def summary(job_id):
    job=find(job_id)
    job['can_retry']=job['status'] in ('failed','cancelled','interrupted')
    try:job['estimate']=estimate(job['kind'],job['input'],estimate_history())
    except (OSError,ValueError,sqlite3.Error):job['estimate']=estimate(job['kind'],job['input'])
    if job.get('result'):
        value=job['result'];job['result']={key:value[key] for key in ('artifacts','text','title','synopsis','matches') if key in value}
        if isinstance(value.get('result'),dict):
            job['result']['message']=value['result'].get('english_translation') or value['result'].get('text')
            job['result']['warning']=' '.join(v for v in [value.get('warning'),value.get('storage_warning'),value['result'].get('warning')] if v)
        else:job['result']['warning']=' '.join(v for v in [value.get('warning'),value.get('storage_warning')] if v)
        if value.get('save_folder'):job['result']['save_folder']=value['save_folder']
    return job


def execution_calendar(reference=None):
    """Calendar boundaries use local wall-clock midnights, not rolling 24 hours."""
    if reference is None:
        current=datetime.datetime.now().astimezone()
        # Resolve each local midnight separately so OS daylight-saving rules apply.
        boundary=lambda day:datetime.datetime.combine(day,datetime.time.min).astimezone()
    else:
        if reference.tzinfo is None or reference.utcoffset() is None:raise ValueError('Calendar reference must include a timezone')
        current=reference
        boundary=lambda day:datetime.datetime.combine(day,datetime.time.min,tzinfo=current.tzinfo)
    today=current.date()
    return {'local_date':today.isoformat(),'timezone':current.tzname() or current.strftime('%z'),
        'yesterday_start':boundary(today-datetime.timedelta(days=1)).isoformat(),
        'today_start':boundary(today).isoformat(),'tomorrow_start':boundary(today+datetime.timedelta(days=1)).isoformat(),
        'basis':'started'}


def execution_epoch(value):
    """Keep subsecond midnight boundaries exact; ignore malformed/naive legacy dates."""
    if not isinstance(value,str) or len(value)>64:return None
    try:
        instant=datetime.datetime.fromisoformat(value)
        if instant.tzinfo is None or instant.utcoffset() is None:return None
        return instant.timestamp()
    except (ValueError,OverflowError,OSError):return None


def job_page(query='',reference=None):
    """Bounded display pages with all-history execution-day counts; no job writes."""
    values=urllib.parse.parse_qs(query,strict_parsing=True,keep_blank_values=True,max_num_fields=2)
    if set(values)-{'period','offset'} or any(len(value)!=1 for value in values.values()):raise ValueError('Unsupported job-list query')
    period=values.get('period',['all'])[0]
    if period not in ('all','today','yesterday'):raise ValueError('Unsupported job period')
    raw_offset=values.get('offset',['0'])[0]
    if not re.fullmatch(r'0|[1-9][0-9]{0,6}',raw_offset):raise ValueError('Invalid job-list offset')
    offset=int(raw_offset)
    if offset>1000000 or (period=='all' and offset):raise ValueError('Unsupported job-list offset')
    calendar=execution_calendar(reference);limit=40
    today_sql='execution_epoch(started)>=? AND execution_epoch(started)<?'
    with database() as db:
        db.create_function('execution_epoch',1,execution_epoch,deterministic=True)
        row=db.execute('SELECT COUNT(*) AS total, '
            "COALESCE(SUM(status IN ('queued','running','cancelling')),0) AS active, "
            'COALESCE(SUM('+today_sql+'),0) AS today, '
            'COALESCE(SUM('+today_sql+'),0) AS yesterday FROM jobs',
            tuple(execution_epoch(calendar[key]) for key in ('today_start','tomorrow_start','yesterday_start','today_start'))).fetchone()
        calendar.update(dict(row));calendar.update(period=period,offset=offset,limit=limit)
        calendar['matching']=calendar['total' if period=='all' else period]
        calendar['has_more']=period!='all' and offset+limit<calendar['matching']
        if period=='all':
            ids=[row['id'] for row in db.execute('SELECT id FROM jobs ORDER BY created DESC LIMIT ?',(limit,))]
        else:
            low,high=(calendar['today_start'],calendar['tomorrow_start']) if period=='today' else (calendar['yesterday_start'],calendar['today_start'])
            ids=[row['id'] for row in db.execute('SELECT id FROM jobs WHERE '+today_sql+' ORDER BY execution_epoch(started) DESC,id DESC LIMIT ? OFFSET ?',(execution_epoch(low),execution_epoch(high),limit,offset))]
    return {'jobs':[summary(identifier) for identifier in ids],'calendar':calendar}


def estimate_history():
    """Bounded, cached metadata only; never opens input files or loads models."""
    global ESTIMATE_HISTORY
    key=(str(STATE),str(LOGS),str(STORE.state))
    with ESTIMATE_HISTORY_LOCK:
        if ESTIMATE_HISTORY and ESTIMATE_HISTORY[0]==key and time.monotonic()-ESTIMATE_HISTORY[1]<10:
            return ESTIMATE_HISTORY[2]
        with database() as db:
            jobs=[dict(row) for row in db.execute("SELECT * FROM jobs WHERE status='completed' ORDER BY finished DESC LIMIT 128")]
        settings={}
        if jobs and STORE.state.exists():
            try:
                with sqlite3.connect(STORE.state.resolve().as_uri()+'?mode=ro',uri=True,timeout=1) as con:
                    identifiers=[job['id'] for job in jobs]
                    rows=con.execute('SELECT job_id,value FROM settings WHERE job_id IN ('+','.join('?' for _ in identifiers)+')',identifiers)
                    for identifier,value in rows:
                        try:settings[identifier]=json.loads(value)
                        except (ValueError,TypeError):pass
            except (OSError,sqlite3.Error):pass
        for job in jobs:
            job['settings']=settings.get(job['id'],{})
            for label in ('memory','progress'):
                path=LOGS/(job['id']+'.'+label+'.json')
                try:
                    if path.stat().st_size<=65536:job[label]=json.loads(path.read_text(encoding='utf-8'))
                except (OSError,ValueError):pass
        ESTIMATE_HISTORY=(key,time.monotonic(),jobs)
        return jobs


def estimate_input(kind,payload,attachments=()):
    """Check a partial draft without required prompts or resolving file tokens."""
    if kind not in FIELDS:raise ValueError('Unknown modality')
    if not isinstance(payload,dict):raise ValueError('input must be an object')
    if set(payload)-set(FIELDS[kind]):raise ValueError('Unknown input fields')
    file_slots={slot for slot,spec in FIELDS[kind].items() if spec[0]=='file'}
    if not isinstance(attachments,(list,tuple)) or any(not isinstance(slot,str) or slot not in file_slots for slot in attachments):
        raise ValueError('Invalid attachment fields')
    if len(attachments)!=len(set(attachments)):raise ValueError('Duplicate attachment fields')
    for name,value in payload.items():
        spec=FIELDS[kind][name];mode=spec[0]
        if mode in ('str','optional_str'):
            if not isinstance(value,str) or len(value.strip())>spec[1]:raise ValueError(name+' has invalid text length')
        elif mode=='file':
            if not isinstance(value,str) or len(value)>500:raise ValueError('Invalid file selection')
        elif mode=='bool':
            if type(value) is not bool:raise ValueError(name+' must be boolean')
        elif mode=='object':
            if not isinstance(value,dict):raise ValueError(name+' must be an object')
        elif mode=='enum':
            if isinstance(value,bool) or value not in spec[1]:raise ValueError(name+' has unsupported value')
        elif mode in ('int','dim'):
            if type(value) is not int or not spec[1]<=value<=spec[2]:raise ValueError(name+' outside supported integer range')
            if mode=='dim' and value%spec[3]:raise ValueError(name+' has unsupported alignment')
        elif mode=='number':
            if type(value) not in (int,float) or not math.isfinite(value) or not spec[1]<=value<=spec[2]:
                raise ValueError(name+' outside supported range')
    values={**DEFAULTS.get(kind,{}),**payload}
    for slot in file_slots:
        if slot in values:values[slot]=bool(values[slot])
    for slot in attachments:values[slot]=True
    if kind!='service' and ('model_id' in values or 'tuning' in values):
        from model_registry import validate_selection
        if kind=='decision' and values.get('model_id')=='laya-english' and 'max_length' not in payload:values['max_length']=512
        selected=validate_selection(kind,values)
        if selected:values.update(model_id=selected['id'],tuning=selected['tuning'])
    return values

def update(job_id,**values):
    with database() as db:db.execute('UPDATE jobs SET '+','.join(k+'=?' for k in values)+' WHERE id=?',(*values.values(),job_id))

def sample_job_gpu(job_id,record):
    # Telemetry is diagnostic; neither querying nor saving it may fail a job.
    try:
        observe_job(record,read_gpus())
        record.pop('telemetry_error',None)
    except Exception as exc:record['telemetry_error']=str(exc)
    previous_error=record.pop('persistence_error',None)
    try:save(LOGS/(job_id+'.gpu.json'),record)
    except Exception as exc:
        record['persistence_error']=str(exc)
        if previous_error!=str(exc):
            logging.getLogger(__name__).warning('GPU telemetry snapshot not saved for %s: %s',job_id,exc)

def cancel_comfy(job_id):
    if not owned_running('comfyui'):return
    queue=api('http://127.0.0.1:8188/queue')
    for record in queue.get('queue_running',[])+queue.get('queue_pending',[]):
        if len(record)>3 and record[3].get('client_id')=='queue-'+job_id:
            if record in queue.get('queue_running',[]):api('http://127.0.0.1:8188/interrupt',{'prompt_id':record[1]})
            else:api('http://127.0.0.1:8188/queue',{'delete':[record[1]]})

def terminate_worker(process,job_id):
    try:cancel_comfy(job_id)
    except Exception:pass
    protected=set()
    for name in ('comfyui','ollama','speech'):
        state=ROOT/f'logs/{name}-process.json'
        if state.exists():
            try:
                item=json.loads(state.read_text(encoding='utf-8-sig'));protected.update(p for p in (item.get('pid'),item.get('launcherPid')) if p)
            except (OSError,ValueError):pass
    try:
        parent=psutil.Process(process.pid)
        children=parent.children(recursive=True)
        for child in reversed(children):
            if child.pid in protected:continue
            if any(ancestor.pid in protected for ancestor in child.parents()):continue
            try:child.terminate()
            except psutil.NoSuchProcess:pass
        process.terminate()
        try:process.wait(timeout=10)
        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
    except psutil.NoSuchProcess:pass

def worker():
    global ACTIVE
    # A crash does not silently repeat completed/partially executed inference.
    with database() as db:previous=[dict(r) for r in db.execute("SELECT * FROM jobs WHERE status IN ('running','cancelling')")]
    for old in previous:
        if old['pid']:
            try:
                process=psutil.Process(old['pid'])
                if abs(process.create_time()-(old['process_started'] or 0))<.1 and 'job_worker.py' in ' '.join(process.cmdline()):
                    while process.is_running() and not STOP.wait(1):pass
            except psutil.NoSuchProcess:pass
        result_path=LOGS/(old['id']+'.result.json')
        result=json.loads(result_path.read_text(encoding='utf-8')) if result_path.exists() else None
        complete=bool(result and 'error' not in result)
        update(old['id'],status='completed' if complete else 'interrupted',finished=now(),result=json.dumps(result) if result else None,error=None if complete else 'Server interrupted; partial outputs retained. Resubmit deliberately to resume.')
    while not STOP.is_set():
        if native_provisioning.busy():STOP.wait(1);continue
        with database() as db:row=db.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY created,id LIMIT 1").fetchone()
        if not row:WAKE.wait(1);WAKE.clear();continue
        job_id=row['id']
        try:
            with job_lock():pass
        except RuntimeError:STOP.wait(1);continue
        pending=find(job_id)
        reason=waiting_memory(pending['kind'],psutil.virtual_memory().available)
        if reason:
            save(LOGS/(job_id+'.progress.json'),{'stage':'waiting_memory','detail':reason,'updated':now()})
            STOP.wait(2);continue
        with LOCK:
            if native_provisioning.busy():continue
            if find(job_id)['status']!='queued':continue
            update(job_id,status='running',started=now());ACTIVE=job_id
        job=find(job_id);request_path=STATE/(job_id+'.request.json');result_path=LOGS/(job_id+'.result.json');save(request_path,{'id':job_id,'kind':job['kind'],'input':job['input'],'settings':job.get('settings',{})})
        env=os.environ.copy();env.update(C_AI_QUEUE_JOB_ID=job_id,C_AI_PROGRESS=str(LOGS/(job_id+'.progress.json')),PYTHONUTF8='1',PYTHONIOENCODING='utf-8')
        process=None
        gpu_record={'job_id':job_id,'kind':job['kind'],'devices':{},'samples':0}
        try:
            with (LOGS/(job_id+'.log')).open('w',encoding='utf-8') as log:
                process=subprocess.Popen([str(worker_python(job['kind'],ROOT)),str(ROOT/'scripts/automation/job_worker.py'),str(request_path),str(result_path)],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
                update(job_id,pid=process.pid,process_started=psutil.Process(process.pid).create_time())
                started=time.monotonic()
                sampled_at=0
                while process.poll() is None:
                    if time.monotonic()-sampled_at>=1:
                        sample_job_gpu(job_id,gpu_record);sampled_at=time.monotonic()
                    if find(job_id)['status']=='cancelling':terminate_worker(process,job_id);break
                    if time.monotonic()-started>3600:
                        terminate_worker(process,job_id);raise TimeoutError('Job exceeded one hour')
                    STOP.wait(.4)
                sample_job_gpu(job_id,gpu_record)
            state=find(job_id)['status'];result=json.loads(result_path.read_text(encoding='utf-8')) if result_path.exists() else None
            cancelled=state=='cancelling'
            update(job_id,status='cancelled' if cancelled else ('completed' if process.returncode==0 and result and 'error' not in result else 'failed'),finished=now(),result=json.dumps(result) if result else None,error=None if process.returncode==0 or cancelled else (result or {}).get('error','Worker failed; read job log'))
        except Exception as exc:
            if process and process.poll() is None:terminate_worker(process,job_id)
            update(job_id,status='failed',finished=now(),error=str(exc))
        finally:
            if not process or process.poll() is not None:
                with contextlib.suppress(OSError,ValueError,sqlite3.Error):STORE.clean_staging(job['input'])
            ACTIVE=None

def top_memory_processes(limit=3):
    """Group readable working sets by executable; never read command lines."""
    groups={}
    for process in psutil.process_iter(['name','memory_info'],ad_value=None):
        try:
            info=process.info;name=info.get('name');memory=info.get('memory_info')
            if not name or not memory or memory.rss<=0:continue
            item=groups.setdefault(name.casefold(),{'name':name,'rss_bytes':0,'processes':0})
            item['rss_bytes']+=memory.rss;item['processes']+=1
        except (psutil.NoSuchProcess,psutil.AccessDenied):continue
    return sorted(groups.values(),key=lambda item:(-item['rss_bytes'],item['name'].casefold()))[:limit]

def memory_process_snapshot():
    global MEMORY_SNAPSHOT
    with MEMORY_SNAPSHOT_LOCK:
        if MEMORY_SNAPSHOT and time.monotonic()-MEMORY_SNAPSHOT[0]<10:
            return MEMORY_SNAPSHOT[1]
        data={'top_memory_processes':top_memory_processes(),'process_memory_sampled_at':now(),
            'process_memory_method':'Grouped working sets; shared pages may overlap. Estimates are not additive or equivalent to memory freed by closing an app.'}
        MEMORY_SNAPSHOT=(time.monotonic(),data)
        return data

def resources():
    memory=psutil.virtual_memory()
    # psutil's Windows extension requires str; pathlib is not accepted here.
    data={'ram_available_bytes':memory.available,'ram_total_bytes':memory.total,'disk_free_bytes':psutil.disk_usage(str(ROOT)).free,'active_job':ACTIVE}
    data.update(platform=system_name(),workspace=str(ROOT),compute_backend=backend_policy())
    data.update(runtime_context_snapshot())
    try:
        data.update(memory_process_snapshot())
    except Exception as exc:data['process_memory_error']=str(exc)
    if ACTIVE:
        current=find(ACTIVE);data['active_kind']=current['kind'];data['active_stage']=current.get('progress',{}).get('stage')
        if current.get('memory',{}).get('state')=='waiting':
            data['queue_wait_reason']=current['memory']['detail'];data['active_memory_wait']=True
    try:
        data['gpus']=read_gpus();data['gpu_reading_at']=now()
        if data['gpus']:
            first=data['gpus'][0]
            data['gpu_csv']=', '.join(str(first[key]) if first[key] is not None else 'N/A' for key in ('memory_used_mib','memory_total_mib','utilization_percent','temperature_c'))
    except Exception as exc:data['gpu_error']=str(exc)
    with database() as db:pending=db.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY created,id LIMIT 1").fetchone()
    if pending:
        job=find(pending['id'])
        if job.get('progress',{}).get('stage')=='waiting_memory':data['queue_wait_reason']=job['progress']['detail']
    data['policy']='CUDA first; no CPU-only model fallback by default. Idle models are unloaded; CPU preprocessing/media utilities remain necessary.' if backend_policy()=='cuda' else 'Compatible accelerator first; CPU is used for supported tasks when no accelerator is available. Idle models are unloaded.'
    return data

def model_backend_names():
    from model_registry import public_catalog
    catalog=public_catalog();models={item['id']:item for item in catalog['models']}
    return {kind:' / '.join(models[identifier]['name'] for identifier in identifiers if models[identifier]['available'])
            for kind,identifiers in catalog['by_kind'].items() if kind!='pipeline'}

class Handler(http.server.BaseHTTPRequestHandler):
    def json(self,status,value):
        raw=json.dumps(value,ensure_ascii=False).encode('utf-8');self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(raw)
    def safe_host(self):
        if self.headers.get('Host') not in ('127.0.0.1:8002','localhost:8002'):raise ValueError('Unsupported Host')
        if self.headers.get('Origin') not in (None,BASE,'http://localhost:8002'):raise ValueError('Cross-origin request rejected')
    def do_GET(self):
        try:
            self.safe_host();path=urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
            if path=='/health':return self.json(200,{'status':'ok','bind':BASE,'queue':'persistent FIFO, one worker','active_job':ACTIVE,'memory_waiting':bool(ACTIVE and find(ACTIVE).get('memory',{}).get('state')=='waiting')})
            if path=='/system/resources':return self.json(200,resources())
            if path=='/native/setup':return self.json(200,native_provisioning.setup())
            if path=='/model-catalog':
                from model_registry import public_catalog
                return self.json(200,public_catalog())
            explorer=re.fullmatch(r'/models/([^/]+)/(structure|tensors|hierarchy|graph|canvas|viewer)',path)
            if explorer:
                identifier,action=explorer.groups()
                allowed={'structure':set(),'tensors':{'role','query','offset','limit'},'hierarchy':{'role','parent','offset','limit'},'graph':{'role','offset','limit'},'canvas':{'role','parent','query','offset','limit'},'viewer':{'role'}}[action]
                query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,strict_parsing=True,keep_blank_values=True,max_num_fields=6)
                if set(query)-allowed or any(len(value)!=1 for value in query.values()):raise ValueError('Unsupported explorer query')
                values={key:value[0] for key,value in query.items()}
                if action not in ('structure','canvas') and not values.get('role'):raise ValueError('Choose a registered component role')
                for key in ('offset','limit'):
                    if key in values:
                        if not re.fullmatch(r'\d{1,8}',values[key]):raise ValueError('Invalid metadata page')
                        values[key]=int(values[key])
                if action=='viewer':
                    from netron_viewer import information
                    return self.json(200,information(identifier,values['role']))
                import model_graph
                function={'structure':model_graph.overview,'tensors':model_graph.tensors,'hierarchy':model_graph.hierarchy,'graph':model_graph.graph,'canvas':model_graph.canvas}[action]
                return self.json(200,function(identifier,**values))
            viewer=re.fullmatch(r'/model-viewer/([^/]+)/([^/]+)/',path)
            if viewer:
                from netron_viewer import viewer as viewer_page
                raw,headers=viewer_page(*viewer.groups());self.send_response(200)
                for name,value in headers.items():self.send_header(name,value)
                self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);return
            if path.startswith('/model-viewer-assets/'):
                from netron_viewer import asset
                return self.file(asset(path.removeprefix('/model-viewer-assets/')),{'Cache-Control':'no-cache','Cross-Origin-Resource-Policy':'same-origin'})
            viewer_data=re.fullmatch(r'/model-viewer-data/([^/]+)/([^/]+)/([^/]+)',path)
            if viewer_data:
                from netron_viewer import component
                identifier,role,name=viewer_data.groups();target=component(identifier,role)
                if name!=target.name:raise ValueError('Only the registered component is available')
                return self.file(target,{'Cache-Control':'no-store','Cross-Origin-Resource-Policy':'same-origin'})
            if path.startswith('/models/') and path.endswith('/inspect'):
                from model_inspector import inspect
                return self.json(200,inspect(path.split('/')[2]))
            if path=='/n8n':
                from n8n_integration import capabilities
                return self.json(200,capabilities())
            if path=='/n8n/dashboard':
                from n8n_integration import dashboard_state
                return self.json(200,dashboard_state())
            if path=='/n8n/template':
                from n8n_integration import workflow
                return self.json(200,workflow())
            if path=='/models':
                services={}
                for name,url in [('ollama','http://127.0.0.1:11434'),('comfyui','http://127.0.0.1:8188'),('speech','http://127.0.0.1:8001')]:
                    try:services[name]={'running':owned_running(name),'url':url}
                    except Exception as exc:services[name]={'running':False,'error':str(exc),'url':url}
                return self.json(200,{'modalities':list(FIELDS),'platform':{'os':system_name(),'default_output':str(ROOT/'outputs')},'backends':model_backend_names(),'services':services,'input_contracts':FIELDS,'required_inputs':REQUIRED,'defaults':DEFAULTS,'file_policy':{kind:file_policy(kind) for kind in FIELDS},'upload_rules':{kind:{slot:sorted(upload_extensions(kind,slot)) for slot,spec in fields.items() if spec[0]=='file'} for kind,fields in FIELDS.items()}})
            if path=='/jobs':
                return self.json(200,job_page(urllib.parse.urlsplit(self.path).query))
            if path.startswith('/jobs/'):
                parts=path.strip('/').split('/');job=find(parts[1])
                if len(parts)==3 and parts[2]=='result':return self.json(200 if job['status']=='completed' else 202,{'id':job['id'],'status':job['status'],'result':job['result'],'error':job['error']})
                if len(parts)==3 and parts[2]=='log':
                    p=LOGS/(job['id']+'.log');return self.json(200,{'log':p.read_text(encoding='utf-8',errors='replace')[-16000:] if p.exists() else ''})
                if len(parts)==2:return self.json(200,job)
            if path.startswith('/artifacts/'):
                p=(ROOT/'outputs'/path[len('/artifacts/'):]).resolve()
                if not p.is_relative_to((ROOT/'outputs').resolve()) or p.suffix.lower() not in ('.png','.jpg','.jpeg','.mp4','.wav','.flac','.glb','.obj','.srt','.txt','.json'):raise ValueError('Unsupported output path')
                return self.file(p)
            if path.startswith('/files/artifacts/'):
                return self.file(STORE.artifact_path(path.removeprefix('/files/artifacts/')))
            static={'/native-setup.js':'native-setup.js','/native-setup.css':'native-setup.css','/':'index.html','/model-graph':'model-graph.html','/model-graph.js':'model-graph.js','/model-structure-canvas.js':'model-structure-canvas.js','/model-structure-canvas.css':'model-structure-canvas.css','/model-graph.css':'model-graph.css','/app.js':'app.js','/dashboard-data.js':'dashboard-data.js','/model-panel.js':'model-panel.js','/model-import.js':'model-import.js','/model-explorer.js':'model-explorer.js','/model-explorer.css':'model-explorer.css','/n8n-panel.js':'n8n-panel.js','/n8n-panel.css':'n8n-panel.css','/style.css':'style.css','/favicon.svg':'favicon.svg','/favicon.ico':'favicon.ico'}
            if path in static:return self.file(ROOT/'scripts/control-panel'/static[path])
            self.json(404,{'error':'Not found'})
        except KeyError as exc:self.json(404,{'error':str(exc)})
        except (ValueError,FileNotFoundError) as exc:self.json(400,{'error':str(exc)})
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as exc:self.json(500,{'error':str(exc)})
    def file(self,path,extra_headers=None):
        size=path.stat().st_size;start=0;end=size-1;partial=False
        requested=self.headers.get('Range')
        if requested:
            match=re.fullmatch(r'bytes=(\d*)-(\d*)',requested)
            if not match or not any(match.groups()):self.send_error(416);return
            if match[1]:start=int(match[1]);end=min(int(match[2]),end) if match[2] else end
            else:start=max(0,size-int(match[2]))
            if start>=size or end<start:self.send_error(416);return
            partial=True
        media_type=mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
        if media_type.startswith('text/') or media_type in ('application/javascript','application/json','image/svg+xml'):
            media_type+='; charset=utf-8'
        self.send_response(206 if partial else 200);self.send_header('Content-Type',media_type);self.send_header('Content-Length',str(end-start+1));self.send_header('Accept-Ranges','bytes');self.send_header('X-Content-Type-Options','nosniff')
        for name,value in (extra_headers or {}).items():self.send_header(name,value)
        if path.parent==ROOT/'scripts/control-panel':self.send_header('Cache-Control','no-cache')
        if partial:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
        self.end_headers()
        with path.open('rb') as f:
            f.seek(start);remaining=end-start+1
            while remaining:
                block=f.read(min(256*1024,remaining))
                if not block:break
                self.wfile.write(block);remaining-=len(block)
    def do_POST(self):
        try:
            self.safe_host();path=urllib.parse.urlsplit(self.path).path
            if path=='/model-files/upload':
                if self.headers.get('Content-Type','').split(';')[0]!='application/octet-stream':raise ValueError('Use a model file upload')
                query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,strict_parsing=True)
                if set(query)!={'session','role','name'} or any(len(v)!=1 for v in query.values()):raise ValueError('Invalid model upload fields')
                self.connection.settimeout(60)
                from model_imports import receive_import
                return self.json(201,receive_import(*(query[key][0] for key in ('session','role','name')),int(self.headers.get('Content-Length','0')),self.rfile))
            if path=='/files/upload':
                if self.headers.get('Content-Type','').split(';')[0]!='application/octet-stream':raise ValueError('Use A File Upload')
                query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,strict_parsing=True)
                if set(query)!={'destination','kind','slot','name'} or any(len(v)!=1 for v in query.values()):raise ValueError('Invalid Upload Fields')
                self.connection.settimeout(60)
                return self.json(201,STORE.receive(*(query[key][0] for key in ('destination','kind','slot','name')),int(self.headers.get('Content-Length','0')),self.rfile))
            if self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('Use application/json')
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=65536:raise ValueError('Body must be 1–65536 bytes')
            body=json.loads(self.rfile.read(length))
            if not isinstance(body,dict):raise ValueError('JSON body must be an object')
            if path=='/native/plan':
                if set(body)!={'type','id'}:raise ValueError('Choose a listed engine or model')
                return self.json(200,native_provisioning.plan(body['type'],body['id']))
            if path=='/native/install':
                if set(body)!={'type','id','accept','plan_sha256'}:raise ValueError('Accept a reviewed installation plan')
                with LOCK:
                    if ACTIVE:raise ValueError('Wait for the current task to finish before installing')
                    result=native_provisioning.install(body['type'],body['id'],body['accept'],body['plan_sha256'])
                return self.json(202,result)
            if path=='/models/import/prepare':
                if set(body)!={'template_id'}:raise ValueError('Choose a compatible model template')
                from model_imports import prepare_import
                return self.json(201,prepare_import(body['template_id']))
            if path=='/models/import/commit':
                if 'session' not in body or set(body)-{'session','id','name','license','description'}:raise ValueError('Invalid model import metadata')
                from model_imports import commit_import
                from ollama_import import register_ollama
                return self.json(201,commit_import(body['session'],{key:value for key,value in body.items() if key!='session'},register_ollama=register_ollama))
            if path=='/models/import/release':
                if set(body)!={'session'}:raise ValueError('Choose an uncommitted import session')
                from model_imports import release_import
                return self.json(200,release_import(body['session']))
            if path=='/models/enabled':
                if set(body)!={'id','enabled'} or type(body['enabled']) is not bool:raise ValueError('Choose a model and enabled state')
                from model_registry import set_enabled
                return self.json(200,set_enabled(body['id'],body['enabled']))
            if path=='/n8n/owned':
                if set(body)!={'action'} or body['action'] not in ('start','stop'):raise ValueError('Choose start or stop for the Studio n8n instance')
                from n8n_integration import owned_action,dashboard_state,safe_error
                try:
                    owned_action(body['action'])
                    return self.json(200,{'action':body['action'],'message':'Studio n8n action completed. Refresh status for readiness.','dashboard':dashboard_state()})
                except Exception as exc:return self.json(409,{'error':safe_error(exc)['message'],'code':safe_error(exc)['code']})
            if path=='/n8n/template':
                if set(body)!={'kind','input','source'}:raise ValueError('Choose a workflow source and task settings')
                from n8n_integration import studio_workflow
                return self.json(200,studio_workflow(body['kind'],body['input'],body['source']))
            if path in ('/n8n/status','/n8n/import'):
                if set(body)-{'url','api_key','allow_remote','kind','input','source'}:raise ValueError('Unsupported n8n connection field')
                from n8n_integration import N8nClient,workflow,studio_workflow,connection_status,safe_error
                try:
                    if path.endswith('status'):return self.json(200,connection_status(body.get('url','http://127.0.0.1:5678'),body.get('api_key'),allow_remote=body.get('allow_remote') is True))
                    prepared=studio_workflow(body.get('kind','text'),body.get('input',{}),body['source']) if 'source' in body else workflow(kind=body.get('kind','text'),payload=body.get('input',{}))
                    client=N8nClient(body.get('url','http://127.0.0.1:5678'),body.get('api_key'),allow_remote=body.get('allow_remote') is True)
                    return self.json(200,client.import_workflow(prepared))
                except Exception as exc:return self.json(400,{'error':safe_error(exc)['message'],'code':safe_error(exc)['code']})
            if path=='/estimate':
                if set(body)-{'kind','input','attachments'} or 'kind' not in body:raise ValueError('Invalid estimate fields')
                kind=body['kind'];payload=estimate_input(kind,body.get('input',{}),body.get('attachments',[]))
                try:history=estimate_history()
                except (OSError,ValueError,sqlite3.Error):history=()
                return self.json(200,estimate(kind,payload,history))
            if path=='/files/prepare':
                if set(body)!={'kind'}:raise ValueError('Invalid upload session fields')
                return self.json(201,STORE.prepare_uploads(body['kind']))
            if path=='/files/release':
                if set(body)!={'upload_session'}:raise ValueError('Invalid upload session fields')
                return self.json(200,STORE.release_uploads(body['upload_session']))
            if path=='/storage/default':
                if set(body)!={'kind'}:raise ValueError('Invalid default storage fields')
                return self.json(201,STORE.default_destination(body['kind']))
            if path=='/storage/choose':
                if set(body)!={'kind'}:raise ValueError('Invalid storage selection fields')
                kind=body.get('kind')
                if kind not in FIELDS or kind=='service':raise ValueError('Unsupported Task')
                folder=choose_folder()
                return self.json(200,STORE.create_destination(folder,kind) if folder else {'cancelled':True})
            if path.startswith('/jobs/') and path.endswith('/requeue'):
                if body:raise ValueError('Requeue accepts no changed inputs')
                with LOCK:
                    original=find(path.split('/')[2]);kind=original['kind']
                    if original['status'] not in ('failed','cancelled','interrupted'):
                        return self.json(409,{'error':'Only failed, cancelled or interrupted tasks can be requeued'})
                    with database() as db:
                        count=db.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running','cancelling')").fetchone()[0]
                    if count>=16:return self.json(429,{'error':'Queue is full (16 jobs)'})
                    settings=STORE.settings(original['id']) or {'values':original['input'],'captured':False}
                    captured=settings.get('values') if settings.get('captured') and isinstance(settings.get('values'),dict) else {}
                    retry_payload={**captured,**original['input']}
                    file_slots=[slot for slot,spec in FIELDS[kind].items() if spec[0]=='file']
                    try:
                        plan=STORE.retry_plan(original['id'],kind,retry_payload,settings,file_slots)
                        job_id=uuid.uuid4().hex
                        with STORE.retry_copy(plan,job_id) as (payload,copied_settings):
                            validate(kind,payload)
                            with database() as db:
                                db.execute('INSERT INTO jobs (id,kind,input,status,created) VALUES (?,?,?,?,?)',
                                    (job_id,kind,json.dumps(payload),'queued',now()))
                    except RetryInputsUnavailable as exc:
                        values={**settings.get('values',{}),**original['input']}
                        restored={key:value for key,value in values.items() if key in FIELDS[kind] and key not in file_slots
                                  and isinstance(value,(str,int,float,bool,dict,type(None)))}
                        return self.json(409,{'error':str(exc),'missing_inputs':exc.missing_inputs,
                            'retry_input':restored,'save_folder_required':exc.save_folder_required})
                WAKE.set()
                return self.json(202,{'id':job_id,'status':'queued','status_url':'/jobs/'+job_id,
                    'result_url':'/jobs/'+job_id+'/result','retried_from':original['id']})
            if path.startswith('/jobs/') and path.endswith('/save'):
                job=find(path.split('/')[2]);destination=body.get('destination','')
                selected=STORE.record('destinations',destination)
                if job['status']!='completed' or not job.get('result'):raise ValueError('Wait For The Task To Complete')
                if selected['kind']!=job['kind'] or selected['job_id']:raise ValueError('Choose A New Folder For This Task')
                result=STORE.publish(job['id'],job['result'],destination=destination)
                STORE.bind(destination,job['id'],job['settings'])
                update(job['id'],result=json.dumps(result))
                return self.json(200,summary(job['id']))
            if path=='/shutdown':
                with database() as db:busy=db.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running','cancelling')").fetchone()[0]
                if busy:return self.json(409,{'error':'Cancel/wait for queued and active jobs before shutdown'})
                self.json(200,{'status':'stopping'});STOP.set();threading.Thread(target=self.server.shutdown,daemon=True).start();return
            if path.startswith('/jobs/') and path.endswith('/cancel'):
                job_id=path.split('/')[2]
                with LOCK:
                    job=find(job_id)
                    if job['status']=='queued':
                        update(job_id,status='cancelled',finished=now())
                        with contextlib.suppress(OSError,ValueError,sqlite3.Error):STORE.clean_staging(job['input'])
                    elif job['status']=='running':update(job_id,status='cancelling')
                return self.json(200,find(job_id))
            aliases={'/generate/text':'text','/generate/image':'image','/generate/video':'video','/generate/speech':'tts','/generate/music':'music','/generate/3d':'3d','/transcribe':'asr','/search':'search','/pipeline':'pipeline'}
            if path=='/jobs':kind=body.get('kind');payload=body.get('input',{})
            elif path in aliases:kind=aliases[path];payload=body
            else:return self.json(404,{'error':'Not found'})
            validate(kind,payload)
            destination=body.get('destination');upload_session=body.get('upload_session')
            if destination and upload_session:raise ValueError('Choose either a save folder or a temporary input session')
            if destination:
                selected=STORE.record('destinations',destination)
                if selected['kind']!=kind or selected['job_id']:raise ValueError('Choose A New Save Folder For This Task')
                STORE.validate_inputs(kind,payload,destination)
            elif upload_session:
                selected=STORE.record('upload_sessions',upload_session)
                if kind not in READABLE_RESULT_KINDS or selected['kind']!=kind or selected['job_id']:
                    raise ValueError('This upload session belongs to another task')
                STORE.validate_inputs(kind,payload,upload_session)
            elif any(isinstance(value,str) and value.startswith('upload:') for value in payload.values()):raise ValueError('Choose an input session or save folder for these attachments')
            payload,settings=effective_settings(kind,payload)
            with LOCK:
                with database() as db:
                    count=db.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running','cancelling')").fetchone()[0]
                    if count>=16:return self.json(429,{'error':'Queue is full (16 jobs)'})
                    job_id=uuid.uuid4().hex
                    if destination:STORE.bind(destination,job_id,settings)
                    elif upload_session:STORE.bind_uploads(upload_session,kind,job_id,payload,settings)
                    else:STORE.capture(job_id,settings)
                    db.execute('INSERT INTO jobs (id,kind,input,status,created) VALUES (?,?,?,?,?)',(job_id,kind,json.dumps(payload),'queued',now()))
            WAKE.set();self.json(202,{'id':job_id,'status':'queued','status_url':'/jobs/'+job_id,'result_url':'/jobs/'+job_id+'/result'})
        except (ValueError,TypeError,KeyError,json.JSONDecodeError) as exc:self.json(400,{'error':str(exc)})
        except Exception as exc:self.json(500,{'error':str(exc)})
    def log_message(self,format,*args):print(now(),format%args,flush=True)

if __name__=='__main__':
    initialize_database()
    server=http.server.ThreadingHTTPServer(('127.0.0.1',8002),Handler)
    threading.Thread(target=worker,daemon=True).start()
    print('Local control: '+BASE,flush=True)
    try:server.serve_forever()
    finally:STOP.set();server.server_close()
