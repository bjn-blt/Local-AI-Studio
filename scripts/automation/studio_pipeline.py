"""Resumable plan -> scenes -> I2V -> narration/music -> edited MP4s."""
import datetime
import json
import math
from pathlib import Path
import shutil
import subprocess
import time

import av
from job_runtime import ROOT,artifact,chat,control,digest,ffmpeg_bins,image_input,progress,save,stop_comfy
from speech_job import run_job

def make_story(options,work,stage_models=None):
    from model_registry import verify_selection
    selected={key:verify_selection(value) for key,value in (stage_models or {}).items()}
    # Capture the exact weights and controls before any generation or reuse.
    def signature(models):
        return {key:{field:value[field] for field in ('id','manifest_sha256','tuning')} for key,value in models.items()}
    scenes_count=options.get('scenes',2);preset=options.get('preset','balanced')
    directory=Path(work)/'story';directory.mkdir(parents=True,exist_ok=True);manifest=directory/'story.json'
    state={'topic':options['topic'],'options':options,'started':datetime.datetime.now().astimezone().isoformat(),'stages':{},'outputs':[],'passed':False}
    if selected:state['stage_models']=selected
    if options.get('resume'):
        from job_runtime import project_file
        prior=json.loads(project_file(options['resume']).read_text(encoding='utf-8-sig'));state['stages']=prior.get('stages',{})
        if prior['topic']!=options['topic']:raise ValueError('Resume topic must match')
        for key,default in [('scenes',2),('preset','balanced'),('animate',True),('music',True)]:
            if prior.get('options',{}).get(key,default)!=options.get(key,default):raise ValueError('Resume generation settings must match: '+key)
        if prior.get('options',{}).get('style','warm cinematic storybook illustration')!=options.get('style','warm cinematic storybook illustration'):raise ValueError('Resume style must match')
        if signature(prior.get('stage_models',{}))!=signature(selected):raise ValueError('Resume models and inference controls must match the original story')
        state['resumed_from']=options['resume']
    def checkpoint():save(manifest,state)
    def cached(key):
        entry=state['stages'].get(key)
        if not entry:return None
        for record in entry.get('files',[]):
            path=Path(record['path']).resolve()
            if not path.is_relative_to((ROOT/'outputs').resolve()) or not path.is_file() or digest(path)!=record['sha256']:raise ValueError('Resume artifact changed: '+str(path))
        return entry
    def remember(key,value,files=()):
        state['stages'][key]={**value,'files':[artifact(path) for path in files]};checkpoint();return state['stages'][key]
    try:
        if not cached('plan'):
            progress('planning','Writing the story and scene prompts',.03)
            schema={'type':'object','properties':{'title':{'type':'string'},'synopsis':{'type':'string'},'scenes':{'type':'array','minItems':scenes_count,'maxItems':scenes_count,'items':{'type':'object','properties':{'narration':{'type':'string'},'image_prompt':{'type':'string'},'motion_prompt':{'type':'string'}},'required':['narration','image_prompt','motion_prompt'],'additionalProperties':False}}},'required':['title','synopsis','scenes'],'additionalProperties':False}
            prompt=f'Plan a short visual story about: {options["topic"]}. Make exactly {scenes_count} sequential scenes. Each narration is one simple English sentence of 9 to 14 words. Give each scene a detailed visual image prompt and a simple subtle motion prompt. Keep the same subject and visual style across scenes. No visible lettering. Return the required JSON. Style: '+options.get('style','warm cinematic storybook illustration')
            tick=time.perf_counter();response=chat(prompt,context=4096,limit=1024,schema=schema,selection=selected.get('text'))
            plan=json.loads(response['message']['content'])
            if len(plan['scenes'])!=scenes_count:raise ValueError('Planner returned wrong scene count')
            for scene in plan['scenes']:
                if not all(isinstance(scene[k],str) and 1<=len(scene[k])<=1200 for k in ('narration','image_prompt','motion_prompt')):raise ValueError('Planner output outside limits')
            plan_file=directory/'plan.json';save(plan_file,{'plan':plan,'raw_response':response})
            remember('plan',{'plan':plan,'wall_seconds':time.perf_counter()-tick},[plan_file])
        plan=state['stages']['plan']['plan']
        if len(plan['scenes'])!=scenes_count:raise ValueError('Resume scene count must match')
        missing=[i for i in range(scenes_count) if not cached('image_'+str(i))]
        if missing:
            from generate_image import generate
            stop_comfy();control('start-images.ps1')
            try:
                for i in missing:
                    progress('reference_images',f'Creating scene {i+1} of {scenes_count}',.10+.17*i/scenes_count)
                    image=generate(plan['scenes'][i]['image_prompt'],width=768 if preset=='fast' else 1024,height=512 if preset=='fast' else 576,seed=70+i,label='story-scene',selection=selected.get('image'))
                    remember('image_'+str(i),{'receipt':image['receipt_path'],'output':image['outputs'][0]['path'],'wall_seconds':image['wall_seconds_including_polling']},[image['outputs'][0]['path']])
            finally:stop_comfy()
        if options.get('animate',True):
            from generate_advanced import generate
            for i,scene in enumerate(plan['scenes']):
                if cached('video_'+str(i)):continue
                progress('animation',f'Animating scene {i+1} of {scenes_count}',.30+.22*i/scenes_count)
                image=image_input(state['stages']['image_'+str(i)]['output']);stop_comfy();control('start-video.ps1')
                try:video=generate('video',scene['motion_prompt'],seed=80+i,width=384 if preset=='fast' else 512,height=256 if preset=='fast' else 320,frames=17 if preset=='fast' else 49,image=image,selection=selected.get('video'))
                finally:stop_comfy()
                remember('video_'+str(i),{'receipt':video['receipt_path'],'output':video['outputs'][0]['path'],'wall_seconds':video['wall_seconds_including_polling']},[video['outputs'][0]['path']])
        stop_comfy()
        for i,scene in enumerate(plan['scenes']):
            if cached('narration_'+str(i)):continue
            progress('narration',f'Speaking scene {i+1} of {scenes_count}',.55+.10*i/scenes_count)
            tts_request={'cases':[{'text':scene['narration'],'voice':'af_heart','lang':'en-us','speed':1}]}
            if selected.get('tts'):tts_request['selection']=selected['tts']
            tts=run_job('tts',tts_request);case=tts['worker']['cases'][0]
            remember('narration_'+str(i),{'receipt':tts['receipt_path'],'output':case['output'],'audio_seconds':case['audio_seconds'],'wall_seconds':tts['wall_seconds']},[case['output']])
        for i,scene in enumerate(plan['scenes']):
            if cached('transcript_'+str(i)):continue
            progress('subtitles',f'Transcribing scene {i+1} of {scenes_count}',.66+.10*i/scenes_count)
            asr_request={'model':selected['asr']['execution']['model_key'] if selected.get('asr') else 'turbo','device':'cuda','compute_type':'int8_float16','cases':[{'input':state['stages']['narration_'+str(i)]['output'],'language':'en','reference':scene['narration']}]}
            if selected.get('asr'):asr_request['selection']=selected['asr']
            asr=run_job('asr',asr_request);case=asr['worker']['cases'][0]
            remember('transcript_'+str(i),{'receipt':asr['receipt_path'],'segments':case['segments'],'text':case['text'],'word_error':case['word_error']},[case['subtitle_path']])
        if options.get('music',True) and not cached('music'):
            progress('soundtrack','Creating an original background track',.78)
            from generate_advanced import generate
            stop_comfy();control('start-music.ps1')
            try:music=generate('music','Gentle cinematic instrumental background, warm piano, soft ambient pads, calm steady pulse, no vocals',seed=94,seconds=10,planner=True,selection=selected.get('music'))
            finally:stop_comfy()
            remember('music',{'receipt':music['receipt_path'],'output':music['outputs'][0]['path'],'wall_seconds':music['wall_seconds_including_polling']},[music['outputs'][0]['path']])
        bins=ffmpeg_bins();transition=.35
        durations=[state['stages']['narration_'+str(i)]['audio_seconds']+.75 for i in range(scenes_count)]
        total=sum(durations)-transition*(scenes_count-1)
        if total>90:raise ValueError('Narration exceeded the bounded story duration')
        def timestamp(seconds):
            ms=round(max(0,seconds)*1000);h,ms=divmod(ms,3600000);m,ms=divmod(ms,60000);s,ms=divmod(ms,1000);return f'{h:02}:{m:02}:{s:02},{ms:03}'
        subtitles=[];offset=0;index=1
        for i in range(scenes_count):
            for segment in state['stages']['transcript_'+str(i)]['segments']:
                start=offset+.15+max(0,segment['start']);end=min(offset+.15+segment['end'],offset+durations[i]-.1)
                if end<=start:continue
                subtitles.append(f'{index}\n{timestamp(start)} --> {timestamp(end)}\n{segment["text"].strip()}\n');index+=1
            offset+=durations[i]-transition
        (directory/'story.srt').write_text('\n'.join(subtitles),encoding='utf-8')
        def ffmpeg(command,name,timeout=180):
            run=subprocess.run([bins['ffmpeg'],'-nostdin','-n','-hide_banner',*command],cwd=directory,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',timeout=timeout)
            (directory/(name+'.log')).write_text(run.stderr,encoding='utf-8')
            if run.returncode:raise RuntimeError('FFmpeg failed: '+run.stderr[-2000:])
        for width,height,label in ((640,360,'landscape'),(360,640,'portrait')):
            if cached('export_'+label):continue
            progress('editing',f'Assembling {label}: scene transitions, subtitles and audio',.84 if label=='landscape' else .93)
            parts=[]
            for i,scene in enumerate(plan['scenes']):
                part=directory/(label+f'-scene-{i}.mp4');parts.append(part)
                if part.exists():continue
                moving=options.get('animate',True);source=state['stages'][('video_' if moving else 'image_')+str(i)]['output']
                inputs=['-stream_loop','-1','-i',source] if moving else ['-loop','1','-framerate','24','-i',source]
                vf=f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps=24,format=yuv420p'
                ffmpeg(['-filter_threads','2',*inputs,'-i',state['stages']['narration_'+str(i)]['output'],'-t',str(durations[i]),'-vf',vf,'-af','adelay=150|150,apad','-c:v','libx264','-preset','veryfast','-crf','20','-threads','2','-c:a','aac','-ar','48000','-ac','2',str(part)],label+f'-scene-{i}')
            inputs=[]
            for part in parts:inputs+=['-i',str(part)]
            filters=[]
            for i in range(scenes_count):filters.append(f'[{i}:v]settb=AVTB,setpts=PTS-STARTPTS[v{i}];[{i}:a]asetpts=PTS-STARTPTS[a{i}]')
            video='v0';audio='a0';offset=durations[0]
            for i in range(1,scenes_count):
                next_video=f'vx{i}';next_audio=f'ax{i}';filters.append(f'[{video}][v{i}]xfade=transition=fade:duration={transition}:offset={offset-transition}[{next_video}];[{audio}][a{i}]acrossfade=d={transition}:c1=tri:c2=tri[{next_audio}]');video=next_video;audio=next_audio;offset+=durations[i]-transition
            if options.get('music',True):
                inputs+=['-stream_loop','-1','-i',state['stages']['music']['output']]
                filters.append(f'[{audio}]asplit=2[voice][side];[{scenes_count}:a]volume=0.10[music];[music][side]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=300[ducked];[voice][ducked]amix=inputs=2:duration=first:normalize=0[mixed]');audio='mixed'
            filters.append(f'[{video}]subtitles=story.srt:force_style=\'FontName=Segoe UI,FontSize=18,Outline=1,MarginV=12\',fade=t=in:st=0:d=0.15,fade=t=out:st={total-.2:.4f}:d=0.2[vout];[{audio}]loudnorm=I=-18:TP=-2:LRA=7[aout]')
            output=directory/(label+'.mp4');tick=time.perf_counter()
            ffmpeg(['-filter_complex_threads','2',*inputs,'-filter_complex',';'.join(filters),'-map','[vout]','-map','[aout]','-t',str(total),'-c:v','libx264','-preset','veryfast','-crf','20','-threads','2','-pix_fmt','yuv420p','-c:a','aac','-b:a','128k','-ar','48000','-ac','2','-movflags','+faststart',str(output)],label+'-final')
            probe=json.loads(subprocess.check_output([bins['ffprobe'],'-v','error','-show_streams','-show_format','-of','json',str(output)],text=True,encoding='utf-8',timeout=20))
            streams={s['codec_type']:s for s in probe['streams']}
            if streams['video']['codec_name']!='h264' or streams['audio']['codec_name']!='aac' or abs(float(probe['format']['duration'])-total)>.2:raise ValueError('Export verification failed')
            with av.open(str(output)) as container:
                count=0
                for frame in container.decode(video=0):
                    count+=1
                    if count==36:frame.to_image().save(directory/(label+'-preview.png'))
            if count<int(total*24)-2:raise ValueError('Export decode incomplete')
            remember('export_'+label,{'output':str(output),'width':width,'height':height,'duration_seconds':float(probe['format']['duration']),'decoded_frames':count,'render_wall_seconds':time.perf_counter()-tick,'probe':probe},[output])
        state['outputs']=[state['stages']['export_'+label]['files'][0] for label in ('landscape','portrait')]
        state['passed']=True;state['finished']=datetime.datetime.now().astimezone().isoformat();state['limitations']=['Short native LTX clips are looped to match narration; not a single long continuous generation.','Portrait letterboxes scenes; no generative reframing.','Subtitles use actual ASR segments; timestamps are not forced-alignment certified.','Music style/naturalness remains a qualitative limitation.','Balanced and quality share the highest validated generation sizes.'];checkpoint()
        return {'title':plan['title'],'synopsis':plan['synopsis'],'manifest':str(manifest),'duration_seconds':total,'scene_count':scenes_count,'artifacts':state['outputs']+[artifact(manifest)]+([artifact(directory/'plan.json')] if (directory/'plan.json').exists() else [])}
    except Exception as exc:
        state['error']=str(exc);state['finished']=datetime.datetime.now().astimezone().isoformat();checkpoint();raise
    finally:stop_comfy()
