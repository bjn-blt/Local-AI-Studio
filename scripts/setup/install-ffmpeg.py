"""Install reviewed portable FFmpeg without registry/PATH/installer changes."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import urllib.request
import zipfile

root=Path(r'C:\AI');receipt=root/'reports/ffmpeg-install.json'
assert not receipt.exists(),'Inspect existing FFmpeg receipt; do not reinstall'
spec=json.loads((root/'reports/ffmpeg-selection.json').read_text())
assert spec['.ver']=='9.0.2' and spec['bytes']==114768076
assert spec['.sha256']=='60f467265b1e312373dbcd92200c2618a74850f98d3d078e94296bb3fa2047ba'
assert shutil.disk_usage(root).free-spec['bytes']*5>75*1024**3
archive=root/'downloads/ffmpeg-9.0.2-essentials_build.zip'
if not archive.exists():
 part=archive.with_suffix('.zip.part');assert not part.exists(),'Inspect existing partial archive'
 with urllib.request.urlopen(spec['resolved_url'],timeout=60) as response,part.open('xb') as out:shutil.copyfileobj(response,out,4*1024**2)
 assert part.stat().st_size==spec['bytes'] and hashlib.sha256(part.read_bytes()).hexdigest()==spec['.sha256']
 part.rename(archive)
assert archive.stat().st_size==spec['bytes'] and hashlib.sha256(archive.read_bytes()).hexdigest()==spec['.sha256']
destination=root/'apps/ffmpeg-9.0.2';assert not destination.exists(),'Preserve existing destination'
with zipfile.ZipFile(archive) as z:
 for info in z.infolist():
  target=(destination/info.filename).resolve()
  assert target.is_relative_to(destination.resolve()),'Unsafe archive member'
  # Keep only required executables plus the provider's documentation/licenses.
  if info.is_dir() or (target.suffix.lower()=='.exe' and target.name not in ('ffmpeg.exe','ffprobe.exe')):continue
  target.parent.mkdir(parents=True,exist_ok=True)
  with z.open(info) as source,target.open('xb') as out:shutil.copyfileobj(source,out)
result={**spec,'archive_sha256_verified':True,'provenance':'https://ffmpeg.org/download.html links Gyan Windows builds; provider checksum over HTTPS, not an Authenticode/PGP verification','license':'Provider identifies static builds as GPLv3; archive documentation retained','binaries':{}}
for name in ('ffmpeg','ffprobe'):
 path=next(destination.rglob(name+'.exe'))
 version=subprocess.check_output([str(path),'-version'],text=True,encoding='utf-8',timeout=15)
 result['binaries'][name]={'path':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'version_output':version}
receipt.write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps({name:item['version_output'].splitlines()[0] for name,item in result['binaries'].items()},indent=2))
