"""Enroll an existing FFmpeg/ffprobe pair; no download, copying or PATH changes."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
from platform_runtime import ROOT
from atomic_json import save_json

def configure(ffmpeg,ffprobe,root=ROOT):
    root=Path(root).resolve(strict=True);target=root/'configs/native-runtime.json'
    if target.resolve()!=target:raise ValueError('Runtime configuration is redirected')
    value=json.loads(target.read_text(encoding='utf-8')) if target.is_file() else {'schema':1,'backend':'auto','executables':{}}
    if value.get('schema')!=1 or not isinstance(value.get('executables'),dict):raise ValueError('Existing runtime configuration is invalid; preserved')
    value.setdefault('binary_sha256',{})
    for name,path in (('ffmpeg',ffmpeg),('ffprobe',ffprobe)):
        binary=Path(path).expanduser().resolve(strict=True)
        if not binary.is_file() or binary.name not in (name,name+'.exe'):raise ValueError('Choose the native '+name+' executable')
        old=value['executables'].get(name)
        if old and Path(old).resolve()!=binary:raise ValueError('The existing '+name+' selection is preserved; review configuration before switching')
        result=subprocess.run([str(binary),'-version'],capture_output=True,text=True,encoding='utf-8',errors='replace',check=True,timeout=15)
        if not result.stdout.startswith(name+' version '):raise ValueError('The selected binary did not identify itself as '+name)
        with binary.open('rb') as reader:checksum=hashlib.file_digest(reader,'sha256').hexdigest()
        value['executables'][name]=str(binary);value['binary_sha256'][name]=checksum
    save_json(target,value)
    return {'configured':['ffmpeg','ffprobe'],'download_bytes':0,'copied':False,'existing_applications_changed':False}

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--ffmpeg',type=Path,required=True);parser.add_argument('--ffprobe',type=Path,required=True);parser.add_argument('--root',type=Path,default=ROOT)
    args=parser.parse_args();print(json.dumps(configure(args.ffmpeg,args.ffprobe,args.root),indent=2))
