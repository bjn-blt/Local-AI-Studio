"""Explicit, pinned native model downloads. No models are downloaded on import.

Source URLs and content identities come only from the shipped data catalog.
Existing files/tags are verified or preserved, never silently overwritten.
"""
from __future__ import annotations
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request

SOURCE=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(SOURCE/'scripts/automation'))
from atomic_json import save_json
from model_capabilities import model_capability
from platform_runtime import ROOT,gpu_lock

GIB=1024**3
HTTP_HOSTS=('huggingface.co','hf.co','github.com','githubusercontent.com','registry.ollama.ai','cloudflarestorage.com')
ID=re.compile(r'[a-z0-9][a-z0-9-]{1,79}\Z')
HASH=re.compile(r'[a-f0-9]{64}\Z')


def _root(root=None):
    path=Path(root or ROOT).absolute()
    if path.resolve()!=path:raise ValueError('The installation folder is redirected')
    return path


def _path(root,value,prefix='models'):
    if not isinstance(value,str) or '\\' in value or ':' in value:raise ValueError('Invalid model pack path')
    relative=PurePosixPath(value)
    if not relative.parts or relative.parts[0]!=prefix or relative.is_absolute() or any(part in ('.','..') for part in relative.parts):raise ValueError('Invalid model pack path')
    target=(root/Path(*relative.parts)).absolute()
    if target.resolve()!=target or not target.is_relative_to(root/prefix):raise ValueError('Model pack folder is redirected')
    return target


def _url(value):
    parsed=urllib.parse.urlparse(value)
    host=(parsed.hostname or '').lower()
    if parsed.scheme!='https' or parsed.username or parsed.password or parsed.port not in (None,443) or not any(host==name or host.endswith('.'+name) for name in HTTP_HOSTS):raise ValueError('Untrusted model source URL')
    return value


class _Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        _url(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def _catalog(root):
    value=json.loads((root/'configs/native-model-packs.json').read_text(encoding='utf-8'))
    models=json.loads((root/'configs/model-registry.json').read_text(encoding='utf-8'))
    if value.get('version')!=1 or not isinstance(value.get('packs'),list):raise ValueError('Invalid native model pack catalog')
    by_model={item['id']:item for item in models['models']};packs={}
    for pack in value['packs']:
        identifier=pack.get('id')
        if not isinstance(identifier,str) or not ID.fullmatch(identifier) or identifier in packs or pack.get('model_id') not in by_model:raise ValueError('Invalid native model pack identity')
        model=by_model[pack['model_id']]
        expected={(row['path'],row['bytes'],row['sha256']) for row in model['components']}
        actual=set()
        for row in pack['files']:
            _path(root,row['path']);_url(row['url'])
            if type(row['bytes']) is not int or not 0<row['bytes']<=10_000_000_000 or not HASH.fullmatch(row['sha256']):raise ValueError('Unbounded or unverified model artifact')
            actual.add((row['path'],row['bytes'],row['sha256']))
        if actual!=expected or len(actual)!=len(pack['files']):raise ValueError('Native pack does not match the registered model content')
        packs[identifier]=(pack,model)
    return value,packs


def _digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def _pack(identifier,root):
    _,packs=_catalog(root)
    if identifier not in packs:raise ValueError('Unknown native model pack')
    return packs[identifier]


def list_packs(root=None):
    root=_root(root);_,packs=_catalog(root);result=[]
    for pack,model in packs.values():
        capability=model_capability(model['adapter'])
        present=all((_path(root,row['path']).is_file() and _path(root,row['path']).stat().st_size==row['bytes']) for row in pack['files'])
        result.append({'id':pack['id'],'name':pack['name'],'model_id':pack['model_id'],'kinds':model['kinds'],
                       'runtime':pack['runtime'],'license':pack['license'],'total_bytes':sum(row['bytes'] for row in pack['files']),
                       'files_present':present,'capability':capability,'runtime_note':pack['runtime_note']})
    return result


def plan_pack(identifier,root=None):
    root=_root(root);pack,model=_pack(identifier,root);rows=[];required=0
    for row in pack['files']:
        path=_path(root,row['path'])
        present=path.is_file() and path.stat().st_size==row['bytes']
        # Planning is deliberately stat-only. Installation verifies every byte
        # before reuse; planning never rehashes gigabytes in a web request.
        if not present:required+=row['bytes']
        rows.append({'path':row['path'],'bytes':row['bytes'],'sha256':row['sha256'],'present':present,'source':row['url']})
    notices={
        'comfy_image':'sdxl-lightning-LICENSE.md','comfy_video':'ltx-video-Open-Weights-0.X.txt',
        'comfy_3d':'hunyuan3d-mini-LICENSE.txt','comfy_music':'ace-step15-Apache-2.0.txt',
        'comfy_upscale':'RealESRGAN-BSD3.txt','whisper':'whisper-MIT.txt','kokoro':'kokoro-Apache-2.0.txt',
        'piper':'piper-ljspeech-MODEL_CARD.txt','kitten':'kitten-nano-MODEL_CARD.md'}
    notice=root/'docs/licenses'/notices[model['adapter']] if model['adapter'] in notices else None
    license_text=notice.read_text(encoding='utf-8') if notice and notice.is_file() and notice.stat().st_size<=100000 else None
    restriction='Review territorial, commercial-use, attribution and training/output restrictions in the complete model terms.' if model['adapter']=='comfy_3d' else 'Use restrictions apply. A separate paid commercial license is required for qualifying entities with annual revenue of at least US$10 million.' if model['adapter']=='comfy_video' else None
    return {'id':identifier,'name':pack['name'],'model_id':pack['model_id'],'runtime':pack['runtime'],
            'license_text':license_text,'restrictions':restriction,
            'license':pack['license'],'provenance':pack['provenance'],'license_acceptance_required':True,
            'total_bytes':sum(row['bytes'] for row in pack['files']),'download_bytes':required,
            'disk_reserve_bytes':75*GIB,'free_disk_bytes':shutil.disk_usage(str(root)).free,
            'capability':model_capability(model['adapter']),'runtime_note':pack['runtime_note'],'files':rows,
            'note':'Weights only. Inference requires the listed isolated runtime. Existing content is fully hashed before reuse.'}


def _download(row,root,http,progress):
    target=_path(root,row['path']);target.parent.mkdir(parents=True,exist_ok=True)
    _path(root,row['path'])
    if target.exists():
        if target.is_file() and target.stat().st_size==row['bytes'] and _digest(target)==row['sha256']:
            progress({'state':'verified_existing','file':row['path'],'bytes':row['bytes'],'total_bytes':row['bytes']});return
        raise FileExistsError('An existing model file differs and was preserved: '+row['path'])
    partial=target.with_name(target.name+'.native-'+row['sha256'][:16]+'.part')
    if partial.resolve()!=partial or partial.is_symlink():raise ValueError('Model transport file is redirected')
    offset=partial.stat().st_size if partial.exists() else 0
    if offset>row['bytes']:raise ValueError('An oversized model partial was preserved')
    if shutil.disk_usage(str(root)).free-(row['bytes']-offset)<75*GIB:raise RuntimeError('The 75 GiB free-disk reserve would be exceeded')
    if offset<row['bytes']:
        headers={'User-Agent':'Local-AI-Studio-native-model-packs/1'}
        if offset:headers['Range']='bytes='+str(offset)+'-'
        with http.open(urllib.request.Request(row['url'],headers=headers),timeout=60) as response:
            _url(response.geturl())
            if offset and (response.status!=206 or not response.headers.get('Content-Range','').startswith('bytes '+str(offset)+'-')):raise RuntimeError('The source refused the exact resume range; partial preserved')
            if not offset and response.status not in (200,206):raise RuntimeError('Unexpected model download response')
            last=0.0
            with partial.open('ab' if offset else 'xb') as stream:
                while True:
                    block=response.read(1024**2)
                    if not block:break
                    if offset+len(block)>row['bytes']:raise ValueError('Model source exceeded the pinned artifact size')
                    if time.monotonic()-last>2:
                        if shutil.disk_usage(str(root)).free-len(block)<75*GIB:raise RuntimeError('The free-disk reserve was reached; partial preserved')
                        progress({'state':'downloading','file':row['path'],'bytes':offset,'total_bytes':row['bytes']});last=time.monotonic()
                    stream.write(block);offset+=len(block)
                stream.flush();os.fsync(stream.fileno())
    if partial.stat().st_size!=row['bytes'] or _digest(partial)!=row['sha256']:raise ValueError('Model download failed its pinned size/SHA256 check; partial preserved')
    _path(root,row['path'])
    # Exclusive hard-link publication works on the supported native filesystems
    # and refuses a racing destination on POSIX as well as Windows. No replace.
    os.link(partial,target)
    partial.unlink()
    progress({'state':'verified','file':row['path'],'bytes':row['bytes'],'total_bytes':row['bytes']})


def _ollama_registration(pack,root):
    spec=pack.get('ollama')
    if not spec:return
    name,tag=spec['name'].rsplit(':',1) if ':' in spec['name'] else (spec['name'],'latest')
    if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,70}',name) or not re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,40}',tag):raise ValueError('Invalid Ollama registration identity')
    blob=_path(root,spec['manifest_path'])
    if _digest(blob)!=spec['digest']:raise ValueError('Ollama manifest integrity changed')
    manifest=json.loads(blob.read_text(encoding='utf-8'))
    payload=json.dumps({'schemaVersion':2,'mediaType':'application/vnd.ollama.manifest.list.v2+json','manifests':[
        {'mediaType':'application/vnd.docker.distribution.manifest.v2+json','digest':'sha256:'+spec['digest'],
         **{key:manifest[key] for key in ('runner','format') if key in manifest}}]},separators=(',',':')).encode('utf-8')
    target=_path(root,'models/llm/manifests-v2/ollama.com/library/'+name+'/'+tag);target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():
        if target.read_bytes()!=payload:raise FileExistsError('An existing Ollama tag differs and was preserved')
    else:
        _path(root,target.relative_to(root).as_posix())
        with target.open('xb') as stream:stream.write(payload)


def install_pack(identifier,root=None,*,accept_license=False,progress=None):
    if accept_license is not True:raise ValueError('Review the model pack plan and explicitly accept its model licenses before downloading')
    root=_root(root);pack,model=_pack(identifier,root)
    capability=model_capability(model['adapter'])
    if not capability['supported']:raise RuntimeError(capability['reason'])
    plan=plan_pack(identifier,root)
    if plan['free_disk_bytes']-plan['download_bytes']<75*GIB:raise RuntimeError('The pack and 75 GiB free-disk reserve do not fit')
    notify=progress or (lambda value:None)
    receipt=_path(root,'state/model-packs/'+identifier+'.json',prefix='state')
    http=urllib.request.build_opener(urllib.request.ProxyHandler({}),_Redirect())
    with gpu_lock(root=root):
        record={'id':identifier,'status':'installing','started_epoch':time.time(),'license':pack['license'],'accepted':True,'files':[]}
        save_json(receipt,record)
        try:
            for row in pack['files']:
                _download(row,root,http,notify)
                record['files'].append({'path':row['path'],'sha256':row['sha256'],'bytes':row['bytes']});save_json(receipt,record)
            _ollama_registration(pack,root)
            record.update(status='verified',finished_epoch=time.time(),runtime=pack['runtime'],runtime_note=pack['runtime_note'])
            save_json(receipt,record);notify({'state':'verified','id':identifier})
            return record
        except Exception as error:
            record.update(status='failed',error=str(error),finished_epoch=time.time());save_json(receipt,record)
            raise


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=('list','plan','install'))
    parser.add_argument('pack',nargs='?');parser.add_argument('--root',type=Path);parser.add_argument('--accept-license',action='store_true')
    args=parser.parse_args()
    if args.action!='list' and not args.pack:parser.error('Select a pack ID')
    if args.action=='list':result=list_packs(args.root)
    elif args.action=='plan':result=plan_pack(args.pack,args.root)
    else:
        print(json.dumps(plan_pack(args.pack,args.root),ensure_ascii=False),flush=True)
        result=install_pack(args.pack,args.root,accept_license=args.accept_license,progress=lambda value:print(json.dumps(value,ensure_ascii=False),flush=True))
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
