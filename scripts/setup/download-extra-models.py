"""Download the three reviewed candidates under the user's standing model approval."""
import datetime
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import time
import urllib.request
from huggingface_hub import get_hf_file_metadata, hf_hub_url

ROOT=Path(r'C:\AI')
parser=argparse.ArgumentParser();parser.add_argument('--only',choices=['music-planner','3d','upscaler']);args=parser.parse_args()
planner=json.loads((ROOT/'configs/music-planner-candidate.json').read_text(encoding='utf-8-sig'))
specs=[{**{k:planner[k] for k in ('repo','revision','file','bytes','sha256','license')},'kind':'music-planner','target':'models/music/text_encoders/qwen_1.7b_ace15.safetensors'},
       {'kind':'3d','repo':'tencent/Hunyuan3D-2mini','revision':'f90a0f7df7d5e6f71109cf333f6a95a0ae3194a6','file':'hunyuan3d-dit-v2-mini-turbo/model.fp16.safetensors','bytes':3822584202,'sha256':'bdbcef30dd0149a281e17d5b5b1fdad1122c904e098a42f3100e04e03c247bc4','license':'Tencent Hunyuan Community','target':'models/3d/checkpoints/hunyuan3d-mini-turbo-fp16.safetensors'},
       {'kind':'upscaler','url':'https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.1/RealESRGAN_x2plus.pth','bytes':67061725,'license':'BSD-3-Clause','target':'models/image/upscale_models/RealESRGAN_x2plus.pth'}]
approval='User explicitly approved planner and standing routine model downloads/license acceptance on 2026-10-20; see AGENTS.md'
total=sum(s['bytes'] for s in specs)
assert total==7598169287 and shutil.disk_usage(ROOT).free-total>75*1024**3
(ROOT/'configs/extra-model-downloads.json').write_text(json.dumps({'approval':approval,'combined_bytes':total,'files':specs},indent=2),encoding='utf-8')
def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(8*1024**2),b''):h.update(chunk)
    return h.hexdigest()
def ranged_download(spec):
    # Bounded requests avoid intermediaries buffering a whole multi-GB response.
    staged=ROOT/'downloads'/('ranged-'+spec['kind']+'.partial')
    offset=staged.stat().st_size if staged.exists() else 0
    assert offset<=spec['bytes']
    url=hf_hub_url(spec['repo'],spec['file'],revision=spec['revision'])
    failures=0
    while offset<spec['bytes']:
        end=min(offset+64*1024**2,spec['bytes'])-1
        request=urllib.request.Request(url+f'?download=true&range_part={offset}',headers={'Range':f'bytes={offset}-{end}'})
        try:
            with urllib.request.urlopen(request,timeout=45) as src:
                assert src.status==206 and src.headers.get('Content-Range')==f'bytes {offset}-{end}/{spec["bytes"]}', 'Unexpected HTTP range'
                with staged.open('ab') as dst:
                    remaining=end-offset+1
                    while remaining:
                        chunk=src.read(min(1024**2,remaining));assert chunk,'Unexpected range EOF'
                        dst.write(chunk);remaining-=len(chunk)
            offset=staged.stat().st_size;failures=0
            print(f"{spec['kind']}: {offset}/{spec['bytes']} bytes",flush=True)
        except Exception as exc:
            failures+=1;offset=staged.stat().st_size if staged.exists() else 0
            print(f"Range transport retry {failures}: {type(exc).__name__}",flush=True)
            if failures>=3:raise
            time.sleep(2)
    return staged
for spec in specs:
    if args.only and spec['kind']!=args.only:continue
    receipt=ROOT/f"reports/{spec['kind']}-install.json"
    result=json.loads(receipt.read_text(encoding='utf-8')) if receipt.exists() else {'approval':approval,'started':datetime.datetime.now().astimezone().isoformat(),'verified':False,'inferenceTested':False,'files':[]}
    try:
        target=ROOT/spec['target'];assert target.resolve().is_relative_to((ROOT/'models').resolve())
        target.parent.mkdir(parents=True,exist_ok=True)
        if not target.exists():
            print('Downloading',spec['kind'],spec['bytes'],flush=True)
            if 'repo' in spec:
                meta=get_hf_file_metadata(hf_hub_url(spec['repo'],spec['file'],revision=spec['revision']),token=False)
                assert (meta.size,meta.commit_hash,meta.etag)==(spec['bytes'],spec['revision'],spec['sha256'])
                staged=ranged_download(spec)
            else:
                staged=ROOT/'downloads/RealESRGAN_x2plus.pth.partial'
                with urllib.request.urlopen(spec['url'],timeout=60) as src, staged.open('wb') as dst:shutil.copyfileobj(src,dst,1024**2)
            assert staged.stat().st_size==spec['bytes']
            if 'sha256' in spec:assert digest(staged)==spec['sha256']
            staged.rename(target)
        assert target.stat().st_size==spec['bytes']
        sha=digest(target)
        if 'sha256' in spec:assert sha==spec['sha256']
        result['files']=[{**spec,'path':str(target),'sha256':sha,'integrity_scope':'Pinned HF LFS SHA256 matched' if 'repo' in spec else 'Official GitHub asset over HTTPS, expected size; local SHA256 recorded. Release has no publisher digest/signature.'}]
        result.update(verified=True,updated=datetime.datetime.now().astimezone().isoformat());result.pop('error',None)
        print('Verified',spec['kind'],sha,flush=True)
    except Exception as exc:result['error']=str(exc);raise
    finally:receipt.write_text(json.dumps(result,indent=2),encoding='utf-8')
