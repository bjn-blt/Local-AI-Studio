"""Prompt -> local LLM -> image/narration -> FFmpeg MP4, with resumable verified stages."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

import av
from PIL import Image
import psutil
from generate_image import ROOT,generate

parser=argparse.ArgumentParser();parser.add_argument('--resume',type=Path);parser.add_argument('--topic',default='a small orange robot reading a blue book in a quiet library');parser.add_argument('--reuse-image',action='store_true');parser.add_argument('--background-music',type=Path);args=parser.parse_args()
pwsh=str(ROOT/'apps/powershell/pwsh.exe')
def control(name):
    # Windows descendants can retain a captured pipe after PowerShell exits.
    # A real log file lets the launcher return without waiting for server EOF.
    log_path=directory/('control-'+name+'.log')
    with log_path.open('w',encoding='utf-8') as log:
        subprocess.run([pwsh,'-NoProfile','-NonInteractive','-File',str(ROOT/'scripts/launch'/name)],cwd=ROOT,check=True,stdout=log,stderr=subprocess.STDOUT,timeout=180)
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()

stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
directory=ROOT/'outputs/pipelines'/('video-'+stamp);directory.mkdir(parents=True,exist_ok=False)
manifest=directory/'pipeline.json'
result={'started':datetime.datetime.now().astimezone().isoformat(),'passed':False,'stages':{},'outputs':[],'output_manifest':str(manifest)}
def checkpoint():manifest.write_text(json.dumps(result,indent=2),encoding='utf-8')
try:
    if args.resume:
        source=args.resume.resolve();assert source.is_relative_to((ROOT/'outputs/pipelines').resolve())
        prior=json.loads(source.read_text(encoding='utf-8'));assert prior['passed']
        result['resumed_verified_manifest']={'path':str(source),'sha256':digest(source)}
    else:
        worker=subprocess.run([str(ROOT/'environments/whisper/Scripts/python.exe'),str(ROOT/'scripts/automation/content-pipeline.py'),'--topic',args.topic],cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=600)
        assert worker.returncode==0,worker.stderr;prior=json.loads(worker.stdout)
    result['stages'].update(prior['stages']);caption=prior['stages']['text']['output']
    tts_receipt=Path(prior['stages']['tts']['receipt']).resolve();assert tts_receipt.is_relative_to((ROOT/'benchmarks/raw/speech').resolve())
    tts=json.loads(tts_receipt.read_text(encoding='utf-8'));assert tts['passed']
    audio=Path(prior['stages']['tts']['output']).resolve();assert audio.is_relative_to((ROOT/'outputs/speech').resolve())
    assert digest(audio)==tts['worker']['cases'][0]['sha256']
    asr_receipt=Path(prior['stages']['asr']['receipt']).resolve();assert asr_receipt.is_relative_to((ROOT/'benchmarks/raw/speech').resolve())
    asr=json.loads(asr_receipt.read_text(encoding='utf-8'));assert asr['passed']
    srt=Path(asr['worker']['cases'][0]['subtitle_path']).resolve();assert srt.is_relative_to((ROOT/'outputs/transcriptions').resolve()) and srt.exists()
    shutil.copyfile(srt,directory/'caption.srt');(directory/'caption.txt').write_text(caption,encoding='utf-8')
    checkpoint()
    image_prompt='A warm cinematic storybook illustration, '+caption+' Detailed friendly orange toy robot holding an open blue book, quiet library shelves, soft light, coherent composition, no writing or watermark.'
    if args.reuse_image:
        assert args.resume and 'image' in prior['stages'],'Image reuse needs a completed video pipeline manifest'
        original=prior['stages']['image'];path=Path(original['output']).resolve()
        assert path.is_relative_to((ROOT/'outputs/images').resolve()) and digest(path)==original['sha256']
        result['stages']['image']={**original,'reused_verified_image':True}
    else:
        control('start-images.ps1')
        try:image=generate(image_prompt,width=1024,height=576,seed=47,label='content-pipeline')
        finally:control('stop-images.ps1')
        result['stages']['image']={'prompt':image_prompt,'receipt':image['receipt_path'],'output':image['outputs'][0]['path'],'sha256':image['outputs'][0]['sha256'],'wall_seconds':image['wall_seconds_including_polling']}
    checkpoint()
    install=json.loads((ROOT/'reports/ffmpeg-install.json').read_text(encoding='utf-8'))
    bins={n:Path(v['path']) for n,v in install['binaries'].items()}
    for n,v in install['binaries'].items():assert digest(bins[n])==v['sha256'],'FFmpeg binary changed'
    duration=prior['stages']['tts']['audio_seconds']
    if args.background_music:
        music=args.background_music.resolve();assert music.is_relative_to((ROOT/'outputs/music').resolve())
        music_receipt=json.loads((ROOT/'benchmarks/results/music-planner-baseline.json').read_text(encoding='utf-8'))
        assert any(c['passed'] and any(Path(o['path']).resolve()==music and o['sha256']==digest(music) for o in c['outputs']) for c in music_receipt['cases']), 'Need a verified non-silent generated music output'
        result['background_music']={'path':str(music),'sha256':digest(music),'gain':.12,'sidechain_ratio':8,'quality_scope':'Verified non-silent candidate; musicality/style not rated'}
    assert psutil.virtual_memory().available>2*1024**3,'Need 2 GiB available before rendering'
    for width,height,label in ((640,360,'landscape'),(360,640,'portrait')):
        output=directory/(label+'.mp4')
        vf=f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fade=t=in:st=0:d=0.15,fade=t=out:st={max(0,duration-.2):.4f}:d=0.2,subtitles=caption.srt:force_style='FontName=Segoe UI,FontSize=18,Outline=1,MarginV=12'"
        inputs=['-loop','1','-framerate','24','-i',result['stages']['image']['output'],'-i',str(audio)]
        audio_options=['-af','loudnorm=I=-18:TP=-2:LRA=7:print_format=json']
        if args.background_music:
            inputs+=['-stream_loop','-1','-i',str(music)]
            audio_options=['-filter_complex_threads','2','-filter_complex','[1:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[voice][side];[2:a]volume=0.12[music];[music][side]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=300[ducked];[voice][ducked]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-18:TP=-2:LRA=7:print_format=json[mixed]','-map','0:v:0','-map','[mixed]']
        command=[str(bins['ffmpeg']),'-nostdin','-n','-hide_banner','-filter_threads','2',*inputs,'-t',str(duration),'-vf',vf,*audio_options,'-c:v','libx264','-preset','veryfast','-crf','20','-threads','2','-pix_fmt','yuv420p','-c:a','aac','-b:a','128k','-ar','48000','-ac','2','-movflags','+faststart','-shortest',str(output)]
        tick=time.perf_counter();run=subprocess.run(command,cwd=directory,capture_output=True,text=True,encoding='utf-8',timeout=120)
        (directory/(label+'-ffmpeg.log')).write_text(run.stderr,encoding='utf-8');assert run.returncode==0,run.stderr[-3000:]
        probe=json.loads(subprocess.check_output([str(bins['ffprobe']),'-v','error','-show_streams','-show_format','-of','json',str(output)],text=True,encoding='utf-8',timeout=15))
        video=next(s for s in probe['streams'] if s['codec_type']=='video');sound=next(s for s in probe['streams'] if s['codec_type']=='audio')
        assert video['codec_name']=='h264' and sound['codec_name']=='aac' and (video['width'],video['height'])==(width,height)
        assert abs(float(probe['format']['duration'])-duration)<.15
        with av.open(str(output)) as c:
            count=0
            for frame in c.decode(video=0):
                count+=1
                if count==48:frame.to_image().save(directory/(label+'-preview.png'))
        assert count>=int(duration*24)-1
        result['outputs'].append({'path':str(output),'bytes':output.stat().st_size,'sha256':digest(output),'width':width,'height':height,'frame_count_decoded':count,'duration_seconds':float(probe['format']['duration']),'render_wall_seconds':time.perf_counter()-tick,'command':command,'probe':probe});checkpoint()
    result['passed']=True
except Exception as exc:
    result['error']=str(exc);raise
finally:
    result['finished']=datetime.datetime.now().astimezone().isoformat();result['limitations']=['AI-generated still illustration with fades and narrated subtitles, not continuous AI video.','Portrait export letterboxes the same scene; no AI reframing claim.','Subtitle timestamps come from actual ASR; not manually aligned.','FFmpeg loudnorm is single-pass normalization, not a separately verified LUFS target.','Resumed stages retain their original timings; wall time spanning the resume gap is not an inference benchmark.'];checkpoint();print(json.dumps(result,indent=2))
if result['passed']:
    p=ROOT/'benchmarks/results/content-video-pipeline.json'
    if not p.exists():p.write_text(json.dumps(result,indent=2),encoding='utf-8')
