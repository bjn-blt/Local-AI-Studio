"""Plan or fetch the approved, pinned Laya/NCM trial artifacts.

Only official metadata is read during planning. Downloads preserve existing files,
check provider hashes and keep the workstation's free-space reserve.
"""
import argparse
import concurrent.futures
import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import urllib.parse
import urllib.request

from packaging.tags import sys_tags
from packaging.utils import parse_wheel_filename

ROOT=Path(r'C:\AI')
PLAN=ROOT/'reports/research-models-download-plan.json'
HTTP=urllib.request.build_opener()


def request_json(url):
    request=urllib.request.Request(url,headers={'User-Agent':'Local-AI-research-setup'})
    with HTTP.open(request,timeout=45) as response:return json.load(response)


def package_plan():
    lock=(ROOT/'configs/research-models-requirements.lock').read_text(encoding='utf-8')
    requirements=re.findall(r'^([a-zA-Z0-9_-]+)==([^\s\\]+)',lock,re.M)
    tags=list(sys_tags());rank={tag:index for index,tag in enumerate(tags)}
    def package(item):
        name,version=item
        if name=='torch':
            url='https://download.pytorch.org/whl/cu128/torch-2.10.0%2Bcu128-cp312-cp312-win_amd64.whl'
            with HTTP.open(urllib.request.Request(url,method='HEAD'),timeout=45) as response:size=int(response.headers['Content-Length'])
            block=lock.split('torch=='+version,1)[1].split('\n\n',1)[0]
            # Official Windows CPython 3.12 wheel digest from its index link.
            with HTTP.open('https://download.pytorch.org/whl/cu128/torch/',timeout=45) as response:index=response.read().decode('utf-8')
            match=re.search(r'href="([^" ]*torch-2\.10\.0(?:%2B|\+)cu128-cp312-cp312-win_amd64\.whl)#sha256=([a-f0-9]{64})',index)
            if not match:raise RuntimeError('Pinned official CUDA wheel not found')
            digest=match[2]
            if digest not in block:raise RuntimeError('CUDA wheel digest differs from lock')
            return {'package':name,'version':version,'bytes':size,'sha256':digest,'url':url,'filename':urllib.parse.unquote(url.rsplit('/',1)[1])}
        meta=request_json('https://pypi.org/pypi/'+name+'/'+version+'/json')
        wheels=[]
        for file in meta['urls']:
            if file['filename'].endswith('.whl'):
                _,_,_,supported=parse_wheel_filename(file['filename'])
                compatible=[rank[tag] for tag in supported if tag in rank]
                if compatible:wheels.append((min(compatible),file))
        file=min(wheels,key=lambda entry:entry[0])[1] if wheels else next(file for file in meta['urls'] if file['packagetype']=='sdist')
        digest=file['digests']['sha256']
        if digest not in lock:raise RuntimeError('Selected package hash missing from lock: '+name)
        return {'package':name,'version':version,'bytes':file['size'],'sha256':digest,'url':file['url'],'filename':file['filename']}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:return list(pool.map(package,requirements))


def build_plan():
    research=json.loads((ROOT/'reports/system-one-ncm-research.json').read_text(encoding='utf-8'))
    files=[]
    for candidate in research['candidates']:
        repo=candidate['model'];revision=candidate['revision']
        meta=request_json('https://huggingface.co/api/models/'+repo+'/revision/'+revision+'?blobs=true')
        assert meta['sha']==revision and not meta.get('gated')
        siblings={item['rfilename']:item for item in meta['siblings']}
        folder=ROOT/'models/research'/('laya-multilingual' if repo.startswith('convai') else 'ncm-xsum')
        for selected in candidate['files']:
            item=siblings[selected['path']]
            assert item['size']==selected['bytes']
            path=selected['path'].removeprefix('xsum/')
            files.append({'path':str(folder/path),'url':'https://huggingface.co/'+repo+'/resolve/'+revision+'/'+selected['path'],
                          'bytes':item['size'],'sha256':(item.get('lfs') or {}).get('sha256'),'git_blob':item.get('blobId'),'repository':repo,'revision':revision})
    repo='openai-community/gpt2';revision='607a30d783dfa663caf39e06633721c8d4cfcd7e'
    meta=request_json('https://huggingface.co/api/models/'+repo+'/revision/'+revision+'?blobs=true')
    assert meta['sha']==revision
    for item in meta['siblings']:
        if item['rfilename'] in ('config.json','tokenizer.json','tokenizer_config.json','vocab.json','merges.txt'):
            files.append({'path':str(ROOT/'models/research/gpt2-tokenizer'/item['rfilename']),
                          'url':'https://huggingface.co/'+repo+'/resolve/'+revision+'/'+item['rfilename'],
                          'bytes':item['size'],'sha256':(item.get('lfs') or {}).get('sha256'),'git_blob':item.get('blobId'),'repository':repo,'revision':revision})
    for name in ('laya','ncm'):
        source=json.loads((ROOT/f'reports/{name}-source-plan.json').read_text(encoding='utf-8'))
        for item in source['files']:
            files.append({'path':str(ROOT/'apps'/name/item['path']),
                          'url':'https://raw.githubusercontent.com/'+source['repository']+'/'+source['revision']+'/'+item['path'],
                          'bytes':item['size'],'sha256':None,'git_blob':item['sha'],'repository':source['repository'],'revision':source['revision']})
    packages=package_plan()
    value={'created':datetime.datetime.now().astimezone().isoformat(),'files':files,'packages':packages,
           'artifact_total_bytes':sum(item['bytes'] for item in files),'package_archive_total_bytes':sum(item['bytes'] for item in packages),
           'license_authorization':'User approved both trials; standing free local-use model permission retained.',
           'package_note':'Archive-size upper bound; uv can reuse existing project cache. Isolated environment only.'}
    value['total_archive_upper_bound_bytes']=value['artifact_total_bytes']+value['package_archive_total_bytes']
    assert all(item['bytes']<10_000_000_000 for item in files+packages)
    PLAN.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({key:value[key] for key in ('artifact_total_bytes','package_archive_total_bytes','total_archive_upper_bound_bytes')},indent=2),flush=True)


def fetch():
    plan=json.loads(PLAN.read_text(encoding='utf-8'))
    if shutil.disk_usage(str(ROOT)).free<75*1024**3+4*plan['total_archive_upper_bound_bytes']:raise RuntimeError('75 GiB reserve would be violated')
    def download(item):
        path=Path(item['path']);path.parent.mkdir(parents=True,exist_ok=True)
        assert path.resolve().is_relative_to(ROOT)
        def verify(path):
            size=path.stat().st_size
            if size!=item['bytes']:raise ValueError('Unexpected size: '+str(path))
            sha256=hashlib.sha256();blob=hashlib.sha1(b'blob '+str(size).encode()+b'\0')
            with path.open('rb') as stream:
                for block in iter(lambda:stream.read(4*1024**2),b''):sha256.update(block);blob.update(block)
            if item.get('sha256') and sha256.hexdigest()!=item['sha256']:raise ValueError('SHA256 mismatch: '+str(path))
            if not item.get('sha256') and item.get('git_blob') and blob.hexdigest()!=item['git_blob']:raise ValueError('Git blob mismatch: '+str(path))
            if not item.get('sha256') and not item.get('git_blob'):raise ValueError('No provider hash: '+str(path))
            return sha256.hexdigest()
        if path.exists():digest=verify(path)
        else:
            temporary=path.with_name(path.name+'.download')
            try:
                with HTTP.open(item['url'],timeout=120) as response,temporary.open('wb') as output:
                    shutil.copyfileobj(response,output,4*1024**2)
                digest=verify(temporary)
                if path.exists():raise FileExistsError(str(path))
                temporary.rename(path)
            except Exception:
                # Retain a diagnostic partial, never overwrite a verified installed file.
                raise
        print('Verified '+str(path.relative_to(ROOT)),flush=True)
        return {**item,'sha256':digest,'verified':True}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:verified=list(pool.map(download,plan['files']))
    receipt={'completed':datetime.datetime.now().astimezone().isoformat(),'files':verified,'verified':True,
             'license_notice':'Laya Apache-2.0; NCM MIT; GPT-2 tokenizer MIT. Preserve upstream notices.'}
    (ROOT/'reports/research-models-artifacts.json').write_text(json.dumps(receipt,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--download',action='store_true');args=parser.parse_args()
    fetch() if args.download else build_plan()
