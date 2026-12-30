"""Fetch the already announced, pinned model expansion plan without inference.

Preserves other downloads, mismatching existing files and all old models. Own
partial files support bounded Range resumption; no service or global install.
"""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts/automation'))
from atomic_json import save_json
PLAN=json.loads((ROOT/'reports/model-expansion-download-plan.json').read_text(encoding='utf-8'))
RECEIPT=ROOT/'reports/model-expansion-downloads.json'
HTTP=urllib.request.build_opener(urllib.request.ProxyHandler({}))
LOCK=threading.RLock()
REPORT={'started':time.strftime('%Y-%m-%dT%H:%M:%S%z'),'planned_bytes':PLAN['total_new_bytes'],'files':{},'status':'running'}


def hashes(path):
    size=path.stat().st_size;sha=hashlib.sha256();git=hashlib.sha1(b'blob '+str(size).encode()+b'\0')
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024**2),b''):sha.update(block);git.update(block)
    return size,sha.hexdigest(),git.hexdigest()


def publish(row,**details):
    with LOCK:
        REPORT['files'][row['target']]={**REPORT['files'].get(row['target'],{}),'expected_bytes':row['bytes'],**details}
        save_json(RECEIPT,REPORT)


def download(row):
    target=(ROOT/row['target']).absolute()
    if target.resolve()!=target or not target.is_relative_to(ROOT/'models'):raise ValueError('Invalid model target')
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():
        size,digest,git=hashes(target)
        if size==row['bytes'] and (digest==row['sha256'] if row.get('sha256') else not row.get('git_blob') or git==row['git_blob']):
            publish(row,status='verified_existing',bytes=size,sha256=digest);return
        raise FileExistsError('Existing model differs and was preserved: '+str(target))
    suffix=(row.get('sha256') or row.get('git_blob') or 'official-release')[:16]
    partial=target.with_name(target.name+'.catalog-'+suffix+'.part')
    offset=partial.stat().st_size if partial.exists() else 0
    if offset>row['bytes']:raise ValueError('Oversized transport partial preserved: '+str(partial))
    if shutil.disk_usage(str(ROOT)).free-(row['bytes']-offset)<75*1024**3:raise RuntimeError('75GiB project disk reserve would be exceeded')
    publish(row,status='downloading',bytes_received=offset)
    for attempt in range(5):
        offset=partial.stat().st_size if partial.exists() else 0
        if offset==row['bytes']:break
        headers={'User-Agent':'LocalAIStudio-pinned-model-installer/1'}
        if offset:headers['Range']=f'bytes={offset}-'
        try:
            request=urllib.request.Request(row['url'],headers=headers)
            with HTTP.open(request,timeout=60) as response:
                if offset and response.status!=206:raise RuntimeError('Source refused resume; own partial retained')
                if response.status==206 and not response.headers.get('Content-Range','').startswith(f'bytes {offset}-'):
                    raise RuntimeError('Unexpected download range; own partial retained')
                with partial.open('ab' if partial.exists() else 'xb') as output:
                    updated=time.monotonic()
                    while True:
                        block=response.read(1024**2)
                        if not block:break
                        if offset+len(block)>row['bytes']:raise ValueError('Source exceeded its pinned content size')
                        output.write(block);offset+=len(block)
                        if time.monotonic()-updated>=5:
                            publish(row,status='downloading',bytes_received=offset);updated=time.monotonic()
            if offset!=row['bytes']:raise OSError('Incomplete download; partial retained')
            break
        except (OSError,urllib.error.URLError):
            if attempt==4:raise
            time.sleep(min(2**attempt,8))
    size,digest,git=hashes(partial)
    # A Hugging Face LFS entry's Git OID hashes its pointer, not its weight data.
    # LFS SHA256 is authoritative for large files; Git blob hashes apply only
    # to ordinary Git files that do not have a content SHA256 in the plan.
    if size!=row['bytes'] or (digest!=row['sha256'] if row.get('sha256') else row.get('git_blob') and git!=row['git_blob']):
        raise ValueError('Model content verification failed; partial retained: '+str(partial))
    # Windows rename refuses an existing destination. Never replace user files.
    partial.rename(target)
    publish(row,status='verified',bytes=size,sha256=digest,git_blob=git)
    print('Verified '+row['target'],flush=True)


if __name__=='__main__':
    if shutil.disk_usage(str(ROOT)).free-PLAN['total_new_bytes']<75*1024**3:raise SystemExit('Insufficient space for the announced plan and reserve')
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures={pool.submit(download,row):row for row in PLAN['files']}
        for future in concurrent.futures.as_completed(futures):
            row=futures[future]
            try:future.result()
            except Exception as exc:
                publish(row,status='failed',error=str(exc));print('Download failed: '+row['target']+': '+str(exc),flush=True)
    failures=[value for value in REPORT['files'].values() if value.get('status')=='failed']
    if not failures:
        for name,model in PLAN['ollama'].items():
            blob=ROOT/'models/llm/blobs'/('sha256-'+model['digest'])
            size,digest,git=hashes(blob)
            if digest!=model['digest']:raise RuntimeError('Ollama manifest changed before registration')
            target=ROOT/model['registration_path'];target.parent.mkdir(parents=True,exist_ok=True)
            raw=json.dumps({'schemaVersion':2,'mediaType':'application/vnd.ollama.manifest.list.v2+json','manifests':[
                {'mediaType':'application/vnd.docker.distribution.manifest.v2+json','digest':'sha256:'+digest,'runner':'llamacpp','format':'gguf'}]},separators=(',',':')).encode('utf-8')
            if target.exists():
                if target.read_bytes()!=raw:raise FileExistsError('Existing Ollama tag differs and was preserved')
            else:
                with target.open('xb') as stream:stream.write(raw)
    REPORT.update(status='failed' if failures else 'verified',finished=time.strftime('%Y-%m-%dT%H:%M:%S%z'))
    save_json(RECEIPT,REPORT)
    print(json.dumps({'status':REPORT['status'],'verified_files':sum(v.get('status') in ('verified','verified_existing') for v in REPORT['files'].values()),'failed_files':len(failures)}),flush=True)
    raise SystemExit(1 if failures else 0)
