"""Prepare optional isolated speech/ComfyUI runtimes after an explicit plan.

Uses only project uv and hash-locked wheels. No global Python, drivers, shell
profile, service installation or automatic inference. Existing runtimes remain
untouched. Source archives are checked against the pinned upstream Git tree.
"""
from __future__ import annotations
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path,PurePosixPath
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

SOURCE=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(SOURCE/'scripts/automation'))
from atomic_json import save_json
from platform_runtime import ROOT,gpu_lock,python_executable

GIB=1024**3
PROFILES={
    'tts':{'environment':'tts','lock':'native-tts-requirements.lock','budget':512*1024**2,'license':'Apache-2.0/MIT speech components; Piper runtime GPL-3.0-or-later','probe':'import kokoro_onnx,onnxruntime,soundfile,piper,phonemizer,espeakng_loader'},
    'whisper':{'environment':'whisper','lock':'whisper-requirements.lock','budget':2*GIB,'license':'MIT faster-whisper and its separately licensed dependencies','probe':'import faster_whisper,ctranslate2,av'},
    'comfyui':{'environment':'comfyui','budget':12*GIB,'license':'GPL-3.0 ComfyUI; separately licensed PyTorch and dependency packages','probe':'import torch,torchvision,numpy,PIL,av,psutil,yaml'},
    'research-models':{'environment':'research-models','license':'Apache-2.0 Laya; MIT NCM; BSD ANTLR runtime and separately licensed dependencies','probe':'import torch,transformers,omegaconf,hydra,safetensors,psutil'},
}


def _wheel_compatible(filename,system=None,machine=None,mac_version=None,glibc_version=None):
    """The fixed CPython 3.12 installer accepts native/abi3/pure wheel tags."""
    system=system or platform.system();machine=(machine or platform.machine()).lower()
    try:python_tag,abi,platform_tag=filename[:-4].rsplit('-',3)[-3:]
    except ValueError:return False
    if not filename.endswith('.whl'):return False
    python_tags=python_tag.split('.')
    python_ok=any(tag in ('py3','py312','cp312') or abi=='abi3' and re.fullmatch(r'cp3\d+',tag) and 32<=int(tag[2:])<=312 for tag in python_tags)
    if not python_ok or abi not in ('none','abi3','cp312'):return False
    if platform_tag=='any':return True
    if system=='Windows':return machine in ('amd64','x86_64') and platform_tag=='win_amd64'
    if system=='Darwin':
        version=mac_version or tuple(int(part) for part in platform.mac_ver()[0].split('.')[:2])
        if not version:return False
        architecture='arm64' if machine in ('arm64','aarch64') else 'x86_64'
        for tag in platform_tag.split('.'):
            found=re.fullmatch(r'macosx_(\d+)_(\d+)_(arm64|x86_64|universal2)',tag)
            if found and found[3] in (architecture,'universal2') and (int(found[1]),int(found[2]))<=version:return True
        return False
    if system=='Linux':
        architecture='aarch64' if machine in ('arm64','aarch64') else 'x86_64'
        version=glibc_version or tuple(int(part) for part in platform.libc_ver()[1].split('.')[:2] if part.isdigit())
        for tag in platform_tag.split('.'):
            if tag=='linux_'+architecture:return True
            found=re.fullmatch(r'manylinux_(\d+)_(\d+)_(x86_64|aarch64)',tag)
            if found and found[3]==architecture and version and (int(found[1]),int(found[2]))<=version:return True
            if tag=='manylinux2014_'+architecture and version>=(2,17):return True
            if tag=='manylinux2010_'+architecture and version>=(2,12):return True
            if tag=='manylinux1_'+architecture and version>=(2,5):return True
    return False


def _wheels(root,spec):
    value=json.loads((root/'configs/native-runtime-wheels.json').read_text(encoding='utf-8'))
    profile=value['locks'].get(spec['lock'])
    if value.get('version')!=1 or not profile or profile['sha256']!=spec['lock_sha256']:raise ValueError('The runtime wheel catalog does not match its dependency lock')
    wheels=[]
    for package in profile['packages']:
        candidates=[row for row in package['wheels'] if _wheel_compatible(row['filename']) or package['name']=='antlr4-python3-runtime' and package['version']=='4.9.3' and row.get('source') is True]
        if not candidates:raise RuntimeError('No pinned native wheel is available for '+package['name']+' on this platform')
        # Prefer a native wheel over a pure-Python alternative: packages such
        # as SoundFile bundle their native library only in platform wheels.
        row=sorted(candidates,key=lambda item:(item['filename'].endswith('-any.whl'),item['filename']))[0]
        if not 0<row['bytes']<=10_000_000_000 or not re.fullmatch(r'[a-f0-9]{64}',row['sha256']):raise ValueError('A runtime wheel exceeds the allowed size or lacks a SHA256 pin')
        if not row['url'].startswith(('https://files.pythonhosted.org/','https://download.pytorch.org/whl/','https://download-r2.pytorch.org/whl/')):raise ValueError('Unexpected runtime wheel publisher')
        wheels.append(row)
    if spec['environment']=='tts':wheels.append({'filename':'kittentts-0.8.1-py3-none-any.whl','bytes':22210,'sha256':'482a436c4f1f3192153710376e459ff3689517ebcda7c2b051e2fd4187b41851','url':'https://github.com/KittenML/KittenTTS/releases/download/0.8.1/kittentts-0.8.1-py3-none-any.whl'})
    return wheels


def _root(root=None):
    path=Path(root or ROOT).absolute()
    if path.resolve()!=path:raise ValueError('The installation folder is redirected')
    return path


def _safe(root,relative):
    target=(root/relative).absolute()
    if target.resolve()!=target or not target.is_relative_to(root):raise ValueError('Runtime path is redirected')
    return target


def _profile(identifier,root):
    if identifier not in PROFILES:raise ValueError('Unknown optional model runtime')
    spec=dict(PROFILES[identifier]);system=platform.system();machine=platform.machine().lower()
    if system not in ('Windows','Darwin','Linux'):raise ValueError('Unsupported native platform')
    if identifier in ('tts','whisper') and system=='Darwin' and machine in ('x86_64','amd64'):
        spec['lock']='native-'+identifier+'-macos-x86_64.lock'
    if identifier=='research-models':
        if system not in ('Windows','Linux') or machine not in ('amd64','x86_64'):raise RuntimeError('This research runtime requires an x86_64 Windows/Linux CUDA host; Metal/CPU fallbacks are not supported')
        spec['lock']='native-research-'+('windows' if system=='Windows' else 'linux')+'-x86_64.lock'
    if identifier=='comfyui':
        if system=='Darwin':
            if machine not in ('arm64','aarch64'):raise RuntimeError('This pinned ComfyUI runtime requires Apple Silicon on macOS')
            version=tuple(int(part) for part in platform.mac_ver()[0].split('.')[:2])
            if version and version<(14,0):raise RuntimeError('This ComfyUI wheel set requires macOS 14 or newer')
            spec['lock']='native-comfy-macos-arm64.lock'
        elif system=='Linux':
            if machine not in ('x86_64','amd64'):raise RuntimeError('The pinned CUDA ComfyUI runtime supports Linux x86_64; other Linux machines can use the core and speech tasks')
            spec['lock']='native-comfy-linux-x86_64.lock'
        else:spec['lock']='comfyui-requirements.lock'
    lock=_safe(root,'configs/'+spec['lock'])
    if not lock.is_file():raise ValueError('The pinned runtime dependency lock is missing')
    spec['lock_sha256']=hashlib.sha256(lock.read_bytes()).hexdigest()
    return spec


def plan_runtime(identifier,root=None):
    root=_root(root);spec=_profile(identifier,root)
    interpreter=python_executable(spec['environment'],root)
    source=json.loads((root/'configs/native-comfy-source.json').read_text(encoding='utf-8')) if identifier=='comfyui' else (json.loads((root/'configs/native-research-source.json').read_text(encoding='utf-8')) if identifier=='research-models' else None)
    source_budget=(source['maximum_archive_bytes'] if identifier=='comfyui' else sum(row['bytes'] for row in source['files'])) if source else 0
    wheels=_wheels(root,spec);wheel_bytes=sum(row['bytes'] for row in wheels)
    return {'id':identifier,'name':{'tts':'Speech synthesis','whisper':'Transcription','comfyui':'Image and media engine','research-models':'CUDA research models'}[identifier],
            'environment':spec['environment'],'license':spec['license'],'existing':interpreter.is_file(),
            'download_bytes':wheel_bytes+source_budget,'wheel_bytes':wheel_bytes,'source_upper_bound_bytes':source_budget,'download_is_upper_bound':identifier=='comfyui',
            'download_note':'Exact selected native wheel total plus the stated source-archive bound. Cached verified wheels may reduce transfer.',
            'disk_reserve_bytes':75*GIB,'free_disk_bytes':shutil.disk_usage(str(root)).free,
            'required_free_bytes':75*GIB+3*(wheel_bytes+source_budget),
            'dependency_lock':spec['lock'],'lock_sha256':spec['lock_sha256'],
            'source_revision':source.get('revision',source.get('source_revisions')) if source else None,'automatic_start':False,'models_included':False,
            'files':[{'filename':row['filename'],'bytes':row['bytes'],'sha256':row['sha256']} for row in wheels],
            'verification':'Installation checks imports only. Real target-hardware inference is a separate acceptance check.'}


def _run(command,root,environment,progress,timeout):
    folder=_safe(root,'logs/native-runtime');folder.mkdir(parents=True,exist_ok=True)
    path=folder/(str(time.time_ns())+'.log');child=None;started=time.monotonic()
    with path.open('x',encoding='utf-8') as stream:
        try:
            child=subprocess.Popen(command,cwd=root,env=environment,stdout=stream,stderr=subprocess.STDOUT)
            while child.poll() is None:
                if time.monotonic()-started>timeout:raise TimeoutError('The isolated runtime preparation step timed out')
                if shutil.disk_usage(str(root)).free<75*GIB:raise RuntimeError('The free-disk reserve was reached during runtime preparation')
                progress({'stage':'preparing_runtime'})
                time.sleep(.5)
            if child.returncode:raise RuntimeError('The isolated runtime preparation failed. Inspect its local native-runtime log.')
        finally:
            if child is not None and child.poll() is None:
                child.terminate()
                try:child.wait(timeout=5)
                except subprocess.TimeoutExpired:child.kill();child.wait(timeout=5)


def _source_extract(archive,destination,manifest):
    expected={row['path']:row for row in manifest['files']};seen=set();prefix='ComfyUI-'+manifest['revision']+'/'
    with zipfile.ZipFile(archive) as entries:
        for info in entries.infolist():
            if not info.filename.startswith(prefix):raise ValueError('Unexpected source archive prefix')
            name=info.filename[len(prefix):]
            if not name or info.is_dir():continue
            relative=PurePosixPath(name)
            if relative.is_absolute() or '\\' in name or ':' in name or '..' in relative.parts or name not in expected or name in seen:raise ValueError('Unexpected source archive entry')
            row=expected[name]
            if info.file_size!=row['bytes'] or ((info.external_attr>>16)&0o170000)==0o120000:raise ValueError('Source entry size/type differs from the pinned Git tree')
            target=destination/Path(*relative.parts);target.parent.mkdir(parents=True,exist_ok=True)
            checksum=hashlib.sha1(b'blob '+str(row['bytes']).encode()+b'\0');count=0
            with entries.open(info) as reader,target.open('xb') as writer:
                while block:=reader.read(1024**2):
                    count+=len(block)
                    if count>row['bytes']:raise ValueError('Source entry exceeded its pinned size')
                    checksum.update(block);writer.write(block)
            if count!=row['bytes'] or checksum.hexdigest()!=row['git_blob_sha1']:raise ValueError('Source file failed its pinned Git blob verification')
            if row.get('executable'):target.chmod(0o755)
            seen.add(name)
    if seen!=set(expected):raise ValueError('The source archive is incomplete')


def _apply_patch(base,text):
    """Apply only reviewed unified text hunks, requiring exact source context."""
    lines=text.splitlines(keepends=True);index=0
    while index<len(lines):
        if not lines[index].startswith('--- a/'):
            index+=1;continue
        before=lines[index][6:].strip();index+=1
        if index>=len(lines) or lines[index].strip()!='+++ b/'+before:raise ValueError('Unexpected patch target')
        if not before.startswith('comfy/') or '..' in PurePosixPath(before).parts:raise ValueError('Unsupported native patch target')
        target=base/before;source=target.read_text(encoding='utf-8').splitlines(keepends=True);index+=1;cursor=0;output=[]
        while index<len(lines) and not lines[index].startswith('--- a/'):
            if not lines[index].startswith('@@ '):index+=1;continue
            header=re.fullmatch(r'@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@.*\n?',lines[index])
            if not header:raise ValueError('Invalid source patch hunk')
            start=int(header.group(1))-1
            if start<cursor or start>len(source):raise ValueError('Source patch position changed')
            output.extend(source[cursor:start]);cursor=start;index+=1
            while index<len(lines) and lines[index][:1] in (' ','+','-') and not lines[index].startswith('--- a/'):
                marker=lines[index][0];body=lines[index][1:]
                if marker in (' ','-'):
                    if cursor>=len(source) or source[cursor]!=body:raise ValueError('Source patch context changed')
                    cursor+=1
                if marker in (' ','+'):output.append(body)
                index+=1
        output.extend(source[cursor:]);content=''.join(output);ast.parse(content);target.write_text(content,encoding='utf-8')


def _prepare_comfy_source(root,progress):
    target=_safe(root,'apps/comfyui')
    if target.exists():raise FileExistsError('Existing ComfyUI source was preserved; configure it rather than overwriting it')
    manifest=json.loads((root/'configs/native-comfy-source.json').read_text(encoding='utf-8'))
    url='https://codeload.github.com/Comfy-Org/ComfyUI/zip/'+manifest['revision']
    if manifest.get('archive_url')!=url or not re.fullmatch(r'[a-f0-9]{40}',manifest['revision']):raise ValueError('Invalid pinned source revision')
    folder=_safe(root,'cache/native-source');folder.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='comfy-',dir=folder) as temporary:
        work=Path(temporary);archive=work/'source.zip';count=0
        with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Local-AI-Studio-native-installer'}),timeout=60) as response,archive.open('xb') as output:
            if not response.geturl().startswith('https://codeload.github.com/'):raise ValueError('Unexpected source download redirect')
            while block:=response.read(1024**2):
                count+=len(block)
                if count>manifest['maximum_archive_bytes']:raise ValueError('Source archive exceeded its announced bound')
                if shutil.disk_usage(str(root)).free<75*GIB:raise RuntimeError('Source download reached the free-disk reserve')
                output.write(block);progress({'stage':'source_download','bytes':count,'total':manifest['maximum_archive_bytes']})
        tree=work/'tree';tree.mkdir();_source_extract(archive,tree,manifest)
        for name in ('ace-planner-off.patch','ace-dit-instruction.patch'):_apply_patch(tree,(root/'configs'/name).read_text(encoding='utf-8'))
        target.parent.mkdir(parents=True,exist_ok=True)
        _safe(root,'apps/comfyui')
        if target.exists():raise FileExistsError('A ComfyUI source appeared during preparation')
        tree.rename(target)


def _prepare_research_source(root,progress):
    from runtimes import download
    value=json.loads((root/'configs/native-research-source.json').read_text(encoding='utf-8'))
    if any(_safe(root,'apps/'+name).exists() for name in ('laya','ncm')):raise FileExistsError('Existing research source was preserved; configure it rather than overwriting it')
    for row in value['files']:
        if not row['path'].startswith(('apps/laya/','apps/ncm/')) or not row['url'].startswith('https://raw.githubusercontent.com/') or row['bytes']>10_000_000_000:raise ValueError('Unreviewed research source target')
        source=download(row,root,progress=progress);target=_safe(root,row['path']);target.parent.mkdir(parents=True,exist_ok=True)
        with source.open('rb') as reader,target.open('xb') as writer:shutil.copyfileobj(reader,writer)


def install_runtime(identifier,root=None,*,accept=False,progress=None):
    if accept is not True:raise PermissionError('Inspect the runtime plan and accept its licenses/download bound before installing')
    root=_root(root);spec=_profile(identifier,root);plan=plan_runtime(identifier,root)
    if plan['existing']:raise FileExistsError('This isolated runtime already exists and was preserved')
    if plan['free_disk_bytes']<plan['required_free_bytes']:raise RuntimeError('The runtime download/extraction bound and 75 GiB free-disk reserve do not fit')
    uv=_safe(root,'apps/uv/'+('uv.exe' if platform.system()=='Windows' else 'uv'))
    if not uv.is_file():raise RuntimeError('The private installer runtime is missing; run the native Studio installer first')
    notify=progress or (lambda value:None);environment={**os.environ,'PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1','UV_NO_CONFIG':'1',
        'UV_NO_MANAGED_PYTHON':'1','UV_PYTHON_DOWNLOADS':'never','UV_CACHE_DIR':str(root/'cache/uv'),
        'UV_PYTHON_INSTALL_DIR':str(root/'apps/python'),'LOCAL_AI_STUDIO_HOME':str(root)}
    receipt=_safe(root,'state/model-runtimes/'+identifier+'.json');target=_safe(root,'environments/'+spec['environment'])
    record={'id':identifier,'status':'preparing','lock_sha256':spec['lock_sha256'],'download_upper_bound_bytes':plan['download_bytes']}
    with gpu_lock(root=root):
        save_json(receipt,record)
        try:
            # Fetch only the exact compatible wheels from the published plan.
            # uv then installs offline: it cannot resolve or fetch extra files.
            from runtimes import download
            wheel_directory=_safe(root,'downloads/native');wheel_directory.mkdir(parents=True,exist_ok=True)
            for row in _wheels(root,spec):download(row,root,progress=notify)
            if identifier=='comfyui':_prepare_comfy_source(root,notify)
            if identifier=='research-models':_prepare_research_source(root,notify)
            notify({'stage':'environment','id':identifier})
            _run([str(uv),'--no-config','venv','--python',sys.executable,'--no-python-downloads',str(target)],root,environment,notify,180)
            interpreter=python_executable(spec['environment'],root)
            notify({'stage':'dependencies','id':identifier,'download_upper_bound_bytes':plan['download_bytes']})
            command=[str(uv),'--no-config','pip','sync','--python',str(interpreter),'--require-hashes','--only-binary',':all:','--no-index','--find-links',str(wheel_directory),'--offline',str(root/'configs'/spec['lock'])]
            if identifier=='research-models':
                # The original ANTLR 4.9.3 release has only a small source
                # distribution. Build it offline with explicitly pinned tools;
                # all other packages remain wheels, not arbitrary source builds.
                artifacts=_wheels(root,spec)
                tooling=[str(wheel_directory/row['filename']) for row in artifacts if row['filename'].startswith(('setuptools-','wheel-'))]
                _run([str(uv),'--no-config','pip','install','--python',str(interpreter),'--no-deps','--offline',*tooling],root,environment,notify,300)
                locked=json.loads((root/'configs/native-runtime-wheels.json').read_text(encoding='utf-8'))['locks'][spec['lock']]['packages']
                binary=','.join(package['name'] for package in locked if package['name']!='antlr4-python3-runtime')
                command[command.index(':all:')]=binary;command.insert(4,'--no-build-isolation')
            _run(command,root,environment,notify,3600)
            _run([str(uv),'--no-config','pip','check','--python',str(interpreter)],root,environment,notify,120)
            if identifier=='tts':
                # The fixed Kitten adapter reads only the published vocabulary
                # source; it does not import upstream's optional NLP pipeline.
                wheel=root/'downloads/native/kittentts-0.8.1-py3-none-any.whl'
                _run([str(uv),'--no-config','pip','install','--python',str(interpreter),'--no-deps','--offline',str(wheel)],root,environment,notify,300)
            if identifier=='comfyui':
                _run([str(interpreter),'-B',str(root/'scripts/setup/install-memory-recovery.py')],root,environment,notify,30)
            _run([str(interpreter),'-B','-c',spec['probe']],root,environment,notify,120)
            record.update(status='prepared',models_included=False,inference_tested=False);save_json(receipt,record)
            notify({'stage':'prepared','id':identifier});return record
        except Exception as error:
            # Keep exact partial environments for inspection/recovery. Never
            # remove an existing source tree or user-selected model weights.
            record.update(status='failed',error=str(error));save_json(receipt,record);raise


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=('plan','install'));parser.add_argument('runtime',choices=tuple(PROFILES));parser.add_argument('--root',type=Path);parser.add_argument('--accept',action='store_true');args=parser.parse_args()
    result=plan_runtime(args.runtime,args.root) if args.action=='plan' else install_runtime(args.runtime,args.root,accept=args.accept,progress=lambda value:print(json.dumps(value),flush=True))
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
