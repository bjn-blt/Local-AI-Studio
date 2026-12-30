"""Download only reviewed speech artifacts; verify pinned metadata and hashes."""
import datetime
import hashlib
import json
from pathlib import Path
import shutil
import urllib.request

from huggingface_hub import get_hf_file_metadata, hf_hub_download, hf_hub_url

ROOT=Path(r"C:\AI")
REV="536b0662742c02347bc0e980a01041f333bce120"
FILES={"config.json":2370,"model.bin":483546902,"tokenizer.json":2203239,"vocabulary.txt":459861}
KOKORO={
 "kokoro-v1.0.onnx":(325505369,"beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a"),
 "voices-v1.0.bin":(28214398,"bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d")}
RECEIPT=ROOT/"reports/speech-model-install.json"
if RECEIPT.exists(): raise SystemExit("Speech receipt exists; inspect it rather than repeating downloads.")
required=sum(FILES.values())+sum(v[0] for v in KOKORO.values())
assert shutil.disk_usage(ROOT).free-required>75*1024**3, "Disk reserve would be violated"
result={"started":datetime.datetime.now().astimezone().isoformat(),"expected_model_bytes":required,
 "license_approval":"User explicitly approved Whisper MIT, Kokoro Apache-2.0 and MIT ONNX wrapper in chat on 2026-10-20",
 "files":[],"verified":False}
def sha256(path):
 digest=hashlib.sha256()
 with path.open('rb') as stream:
  for chunk in iter(lambda:stream.read(4*1024**2),b''):digest.update(chunk)
 return digest.hexdigest()
try:
 for name,size in FILES.items():
  url=hf_hub_url("Systran/faster-whisper-small",name,revision=REV)
  meta=get_hf_file_metadata(url,token=False)
  assert meta.size==size and meta.commit_hash==REV, "Whisper metadata changed"
  path=Path(hf_hub_download("Systran/faster-whisper-small",name,revision=REV,token=False,local_dir=ROOT/"models/speech/whisper-small"))
  assert path.stat().st_size==size
  digest=sha256(path)
  if len(meta.etag)==64: assert digest==meta.etag
  else:
   data=path.read_bytes()
   assert hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()==meta.etag
  result["files"].append({"path":str(path),"bytes":size,"sha256":digest,"revision":REV,"source":url,"metadata_verified":True})
  print("Verified Whisper "+name,flush=True)
 for name,(size,digest) in KOKORO.items():
  directory=ROOT/"models/speech/kokoro";directory.mkdir(parents=True,exist_ok=True)
  path=directory/name
  url="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"+name
  if not path.exists():
   part=path.with_suffix(path.suffix+'.part')
   if part.exists():raise RuntimeError("Partial download exists; inspect before retrying: "+str(part))
   with urllib.request.urlopen(url,timeout=60) as response,part.open('xb') as output:
    if response.headers.get('Content-Length'):assert int(response.headers['Content-Length'])==size
    shutil.copyfileobj(response,output,4*1024**2)
   assert part.stat().st_size==size and sha256(part)==digest, "Kokoro checksum mismatch"
   part.rename(path)
  assert path.stat().st_size==size and sha256(path)==digest
  result["files"].append({"path":str(path),"bytes":size,"sha256":digest,"source":url,"published_digest_verified":True})
  print("Verified Kokoro "+name,flush=True)
 result["verified"]=True
except Exception as exc:
 result["error"]=str(exc)
 raise
finally:
 result['finished']=datetime.datetime.now().astimezone().isoformat()
 RECEIPT.write_text(json.dumps(result,indent=2),encoding='utf-8')
