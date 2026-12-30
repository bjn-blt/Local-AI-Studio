"""Fetch a few licensed FLEURS clips by bounded streaming, never full archives."""
import csv
import datetime
import hashlib
import io
import json
from pathlib import Path
import tarfile
import urllib.request

ROOT=Path(r'C:\AI')
REV='70bb2e84b976b7e960aa89f1c648e09c59f894dd'
OUT=ROOT/'reports/fleurs-samples.json'
if OUT.exists():raise SystemExit('Sample receipt exists; inspect before repeating.')
BASE=f'https://huggingface.co/datasets/google/fleurs/resolve/{REV}/data/'
class LimitedReader:
 def __init__(self,source,limit):self.source=source;self.limit=limit;self.total=0
 def read(self,size=-1):
  if size<0:size=self.limit-self.total+1
  if self.total+size>self.limit:raise RuntimeError('Bounded sample stream byte cap reached')
  data=self.source.read(size);self.total+=len(data);return data
result={'source':'https://huggingface.co/datasets/google/fleurs','revision':REV,'license':'CC-BY-4.0','attribution':'FLEURS, Google / Conneau et al., 2022. Audio copied unchanged; transcriptions used for local evaluation.','archive_download_cap_bytes_per_language':12*1024**2,'integrity_scope':'Pinned repository revision over HTTPS; selected member SHA256 retained. Full gzip archive not downloaded or independently checksum-verified.','samples':[]}
try:
 for config,language in [('en_us','en'),('ru_ru','ru'),('kk_kz','kk')]:
  with urllib.request.urlopen(BASE+config+'/test.tsv',timeout=30) as response:data=response.read(4*1024**2)
  rows={Path(row[1]).name:row for row in csv.reader(io.StringIO(data.decode('utf-8')),delimiter='\t')}
  directory=ROOT/'inputs/speech/fleurs'/config;directory.mkdir(parents=True,exist_ok=True)
  seen=set();count=0
  with urllib.request.urlopen(BASE+config+'/audio/test.tar.gz',timeout=30) as source:
   stream=LimitedReader(source,12*1024**2)
   with tarfile.open(fileobj=stream,mode='r|gz') as archive:
    for member in archive:
     name=Path(member.name).name
     if not member.isfile() or name not in rows or rows[name][0] in seen:continue
     if not name.endswith('.wav') or member.size>4*1024**2:continue
     row=rows[name];seen.add(row[0])
     audio=archive.extractfile(member).read()
     path=directory/name
     if path.exists():raise RuntimeError('Sample already exists without receipt; inspect '+str(path))
     path.write_bytes(audio)
     result['samples'].append({'config':config,'language':language,'sentence_id':row[0],'filename':name,'input':str(path),'reference':row[2],'normalized_reference':row[3],'bytes':len(audio),'sha256':hashlib.sha256(audio).hexdigest()})
     count+=1
     if count==3:break
   result.setdefault('archive_bytes_read',{})[config]=stream.total
  assert count==3,'Insufficient samples before cap'
  print(f'Fetched three distinct {config} clips; {stream.total} archive bytes read',flush=True)
 result['complete']=True
except Exception as exc:result['error']=str(exc);raise
finally:
 result['recorded_at']=datetime.datetime.now().astimezone().isoformat()
 OUT.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
