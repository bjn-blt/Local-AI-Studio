"""Register a verified local GGUF through the owned loopback Ollama API.

No downloads, executable uploads, arbitrary templates or existing tag changes.
The caller is the fixed model importer, never a user-provided callback.
"""
import hashlib
import http.client
import json
from pathlib import Path
import re
import shutil
import uuid

from job_runtime import ROOT,control,digest
from speech_job import api,job_lock,owned_running
from model_imports import inspect_gguf
from model_registry import IDENTIFIER

HEX=re.compile(r'^[a-f0-9]{64}$')


def _owned_listener():
    if not owned_running('ollama'):raise RuntimeError('The owned Ollama service is unavailable')
    import psutil
    record=json.loads((ROOT/'logs/ollama-process.json').read_text(encoding='utf-8-sig'))
    listeners=[row for row in psutil.Process(record['pid']).net_connections(kind='tcp') if row.status==psutil.CONN_LISTEN]
    if not any(row.laddr.ip=='127.0.0.1' and row.laddr.port==11434 for row in listeners):raise RuntimeError('Ollama is not on its owned loopback listener')
    if any(row.laddr.ip not in ('127.0.0.1','::1') for row in listeners):raise RuntimeError('Unexpected nonlocal Ollama listener')


def _blob(source,sha):
    connection=http.client.HTTPConnection('127.0.0.1',11434,timeout=60)
    try:
        endpoint='/api/blobs/sha256:'+sha
        connection.request('HEAD',endpoint);response=connection.getresponse();response.read()
        if response.status==200:return
        if response.status!=404:raise RuntimeError('Ollama could not inspect the model blob')
        connection.putrequest('POST',endpoint)
        connection.putheader('Content-Type','application/octet-stream')
        connection.putheader('Content-Length',str(source.stat().st_size));connection.endheaders()
        with source.open('rb') as stream:
            for block in iter(lambda:stream.read(1024**2),b''):connection.send(block)
        response=connection.getresponse();body=response.read(65536)
        if response.status not in (200,201):raise RuntimeError('Ollama rejected the local model blob: '+body.decode('utf-8',errors='replace')[-500:])
    finally:connection.close()


def register_ollama(source,inspection,metadata):
    source=Path(source)
    if source.resolve()!=source.absolute() or source.parent!=ROOT/'models/llm/imports' or source.suffix!='.gguf' or not source.is_file():
        raise ValueError('Use the verified project GGUF import file')
    identifier=metadata.get('id','')
    if not IDENTIFIER.fullmatch(identifier):raise ValueError('Invalid imported model ID')
    actual=inspect_gguf(source)
    if actual!=inspection:raise ValueError('The GGUF inspection changed before registration')
    if shutil.disk_usage(str(ROOT)).free-source.stat().st_size<75*1024**3:raise ValueError('Keep at least 75 GiB free while registering weights')
    sha=digest(source);tag='studio-import/'+identifier[:56]+'-'+uuid.uuid4().hex[:12]+':latest'
    with job_lock():
        if not owned_running('ollama'):control('start-llm.ps1')
        _owned_listener()
        def exists():return any(item['name']==tag for item in api('http://127.0.0.1:11434/api/tags').get('models',[]))
        if exists():raise ValueError('The new model tag already exists; existing tags were preserved')
        _blob(source,sha)
        if digest(source)!=sha or exists():raise ValueError('Model or tag changed during registration')
        # Ollama derives its supported tokenizer/chat template from the GGUF.
        # No caller-controlled executable, prompt template, adapter or pull URL.
        import urllib.request
        from speech_job import HTTP
        body={'model':tag,'files':{source.name:'sha256:'+sha},'license':metadata['license'],'stream':False}
        request=urllib.request.Request('http://127.0.0.1:11434/api/create',data=json.dumps(body).encode('utf-8'),headers={'Content-Type':'application/json'})
        with HTTP.open(request,timeout=300) as response:value=json.load(response)
        if value.get('status')!='success':raise RuntimeError('Ollama did not finish local registration')
        item=next((item for item in api('http://127.0.0.1:11434/api/tags').get('models',[]) if item['name']==tag),None)
        if not item or not HEX.fullmatch(item.get('digest','')):raise RuntimeError('The registered model tag could not be verified')
        manifest=ROOT/'models/llm/blobs'/('sha256-'+item['digest'])
        if not manifest.is_file() or digest(manifest)!=item['digest']:raise RuntimeError('The registered manifest hash differs')
        raw=json.loads(manifest.read_text(encoding='utf-8'));components=[{'role':'manifest','path':manifest.relative_to(ROOT).as_posix(),'bytes':manifest.stat().st_size,'sha256':item['digest']}]
        seen={'manifest'}
        for layer in [raw['config']]+raw['layers']:
            value=layer['digest'].removeprefix('sha256:')
            if not HEX.fullmatch(value):raise RuntimeError('Invalid registered layer digest')
            path=ROOT/'models/llm/blobs'/('sha256-'+value)
            if path.resolve()!=path.absolute() or not path.is_file() or path.stat().st_size!=layer['size'] or digest(path)!=value:raise RuntimeError('The registered model layer failed verification')
            role=layer['mediaType'].rsplit('.',1)[-1]
            if role=='projector':raise ValueError('This importer supports text GGUF only; multimodal projectors need a dedicated adapter')
            if role in seen:role=role+'_'+str(len(components))
            seen.add(role);components.append({'role':role,'path':path.relative_to(ROOT).as_posix(),'bytes':layer['size'],'sha256':value})
        return {'execution':{'model':tag,'digest':item['digest'],'vision':False},'components':components}
