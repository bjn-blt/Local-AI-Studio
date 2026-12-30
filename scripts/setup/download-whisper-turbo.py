"""Reviewed MIT Whisper quality alternative; pinned metadata/hash verification."""
import datetime
import hashlib
import json
from pathlib import Path
import shutil
from huggingface_hub import get_hf_file_metadata,hf_hub_download,hf_hub_url
ROOT=Path(r'C:\AI');OUT=ROOT/'reports/whisper-turbo-install.json'
if OUT.exists():raise SystemExit('Turbo receipt exists; inspect before repeating.')
selection=json.loads((ROOT/'reports/whisper-turbo-selection.json').read_text(encoding='utf-8-sig'))
assert selection['revision']=='0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf' and selection['license']=='mit' and not selection['gated']
assert shutil.disk_usage(ROOT).free-selection['totalBytes']>75*1024**3
result={'repo':selection['repo'],'revision':selection['revision'],'license':'MIT; user explicitly approved Whisper turbo download and MIT license on 2026-10-20','started':datetime.datetime.now().astimezone().isoformat(),'files':[],'verified':False}
try:
 for item in selection['files']:
  name=item['rfilename'];url=hf_hub_url(selection['repo'],name,revision=selection['revision'])
  meta=get_hf_file_metadata(url,token=False)
  assert meta.size==item['size'] and meta.commit_hash==selection['revision']
  path=Path(hf_hub_download(selection['repo'],name,revision=selection['revision'],token=False,local_dir=ROOT/'models/speech/whisper-turbo'))
  digest=hashlib.sha256()
  with path.open('rb') as stream:
   for chunk in iter(lambda:stream.read(4*1024**2),b''):digest.update(chunk)
  sha=digest.hexdigest();assert path.stat().st_size==item['size']
  if len(meta.etag)==64:assert sha==meta.etag
  else:
   data=path.read_bytes();assert hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()==meta.etag
  result['files'].append({'path':str(path),'bytes':item['size'],'sha256':sha,'metadata_verified':True,'source':url})
  print('Verified turbo '+name,flush=True)
 result['verified']=True
except Exception as exc:result['error']=str(exc);raise
finally:
 result['finished']=datetime.datetime.now().astimezone().isoformat()
 OUT.write_text(json.dumps(result,indent=2),encoding='utf-8')
