"""Whitelisted queued operations; never executes model-provided commands."""
import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import traceback
from platform_runtime import python_executable

from job_runtime import ROOT,artifact,chat,control,image_input,progress,project_file,save,stop_comfy
from speech_job import run_job

def extra_module():
    spec=importlib.util.spec_from_file_location('extra',ROOT/'scripts/automation/generate-extra.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

def execute(kind,p,work,selection=None,stage_models=None):
    progress('starting',kind,0)
    if kind=='text':
        result=chat(p['prompt'],context=p.get('context',2048),limit=p.get('max_tokens',256),schema='json' if p.get('json') else None,images=[p['image']] if p.get('image') else None,selection=selection)
        text=result['message']['content'];path=work/'answer.txt';path.write_text(text,encoding='utf-8')
        return {'text':text,'response':result,'artifacts':[artifact(path)]}
    if kind in ('tts','asr'):
        stop_comfy()
        if kind=='tts':request={'device':p.get('device','auto'),'cases':[{'text':p['text'],'voice':p.get('voice','af_heart'),'lang':p.get('lang','en-us'),'speed':p.get('speed',1)}]}
        else:request={'model':p.get('model','turbo'),'device':p.get('device','auto'),'cases':[{'input':str(project_file(p['input'])),'language':p.get('language','en'),'task':'transcribe' if p.get('task')=='translate_via_text' else p.get('task','transcribe')}]}
        if selection:request['selection']=selection
        receipt=run_job(kind,request);case=receipt['worker']['cases'][0]
        files=[case['output']] if kind=='tts' else [case[key] for key in ('text_path','subtitle_path') if key in case]
        if kind=='asr' and p.get('task')=='translate_via_text':
            progress('translation','Translating the recognized text to English')
            response=chat('Translate this recognized '+p.get('language','en')+' transcript into English. Preserve its meaning and numbers. Do not invent names or facts. Return only the translation. Transcript:\n'+case['text'],context=4096,limit=512)
            path=work/'translation-en.txt';path.write_text(response['message']['content'],encoding='utf-8');files.append(str(path));case={**case,'english_translation':response['message']['content'],'translation_method':'Whisper transcription followed by Qwen text translation; recognition errors may propagate.'}
        if kind=='asr' and p.get('language')=='kk':
            case={**case,'review_required':True,'warning':'Kazakh recognition and translation can change names, entities and meaning. Correct the transcript and review translations before use.'}
        return {'result':case,'receipt':receipt['receipt_path'],'artifacts':[artifact(f) for f in files]}
    if kind=='search':
        stop_comfy();control('start-llm.ps1')
        command=[str(python_executable('whisper',ROOT) if python_executable('whisper',ROOT).is_file() else __import__('sys').executable),str(ROOT/'scripts/automation/semantic-search.py'),'--query',p['query']]
        if p.get('index'):command+=['--index',str(project_file(p['index']))]
        if selection:
            selected_file=work/'embedding-selection.json';save(selected_file,selection);command+=['--selection',str(selected_file)]
        result=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=300)
        if result.returncode:raise RuntimeError('Semantic search failed: '+result.stderr[-2000:])
        value=json.loads(result.stdout);path=work/'search-results.json';save(path,value)
        return {**value,'artifacts':[artifact(path)]}
    if kind=='pipeline':
        from studio_pipeline import make_story
        return make_story(p,work,stage_models=stage_models)
    if kind in ('decision','ncm'):
        if kind=='ncm' and selection and selection['adapter']=='ollama_summary':
            response=chat('Summarize the following article in one short factual English paragraph. Preserve names and numbers. Use only information in the article. Article:\n'+p['article'],context=2048,limit=256,selection=selection)
            path=work/'summary.txt';path.write_text(response['message']['content'],encoding='utf-8')
            return {'text':response['message']['content'],'response':response,'artifacts':[artifact(path)],'warning':'Autoregressive summary alternative; review factual details.'}
        from research_job import run_research
        return run_research(kind,p,work,selection=selection)
    if kind=='service':
        names={'text':'start-llm.ps1','speech':'start-speech.ps1','image':'start-images.ps1','video':'start-video.ps1','music':'start-music.ps1','3d':'start-video.ps1'}
        if p['action']=='start':control(names[p['service']])
        elif p['service']=='speech':control('stop-speech.ps1')
        elif p['service'] in ('image','video','music','3d'):stop_comfy()
        else:
            from speech_job import api,job_lock,owned_running
            with job_lock():
                if owned_running('ollama'):
                    for m in api('http://127.0.0.1:11434/api/ps').get('models',[]):api('http://127.0.0.1:11434/api/generate',{'model':m['name'],'keep_alive':0})
        return {'service':p['service'],'action':p['action']}
    if kind=='mesh_cleanup':
        from repair_mesh import repair
        result=repair(project_file(p['input']),work)
        return {**result,'artifacts':[artifact(result['path'])]}
    if kind=='recolor':
        from recolor_image import recolor
        return recolor(p['image'],p['mask'],p['color'],work)
    try:
        stop_comfy()
        if kind=='image':
            from generate_image import generate
            control('start-images.ps1')
            result=generate(p['prompt'],width=p.get('width',768),height=p.get('height',768),seed=p.get('seed',42),label='studio',input_image=image_input(p['image']) if p.get('image') else None,denoise=p.get('denoise',1),mask_image=image_input(p['mask']) if p.get('mask') else None,selection=selection)
        elif kind in ('video','music'):
            from generate_advanced import generate
            control('start-music.ps1' if kind=='music' else 'start-video.ps1')
            result=generate(kind,p['prompt'],seed=p.get('seed',42),width=p.get('width',384),height=p.get('height',256),frames=p.get('frames',17),seconds=p.get('seconds',10),image=image_input(p['image']) if p.get('image') else None,planner=kind=='music',lyrics=p.get('lyrics'),vocal_language=p.get('vocal_language','en'),selection=selection)
        elif kind in ('3d','upscale'):
            control('start-video.ps1');module=extra_module()
            result=module.run('3d' if kind=='3d' else 'upscaler',image_input(p['image']),p.get('seed',42),p.get('octree',128),'basic' if kind=='3d' else 'surface net',selection=selection)
            if kind=='3d' and p.get('cleanup',True):
                from repair_mesh import repair
                result['cleanup']=repair(Path(result['outputs'][0]['path']),work)
        else:raise ValueError('Unsupported job kind')
        files=[artifact(o['path']) for o in result['outputs']]
        if result.get('cleanup'):files.append(artifact(result['cleanup']['path']))
        return {'result':result,'artifacts':files}
    finally:stop_comfy()

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('request',type=Path);parser.add_argument('output',type=Path);args=parser.parse_args()
    job=json.loads(args.request.read_text(encoding='utf-8'));work=ROOT/'outputs/jobs'/job['id'];work.mkdir(parents=True,exist_ok=True)
    try:
        selection=job.get('settings',{}).get('model');stages=job.get('settings',{}).get('stage_models',{})
        if selection or stages or job['input'].get('model_id'):
            from model_registry import validate_selection,verify_selection
            selection=verify_selection(selection or validate_selection(job['kind'],job['input'])) if selection or job['input'].get('model_id') else None
            stages={key:verify_selection(value) for key,value in stages.items()}
        result=execute(job['kind'],job['input'],work,selection,stages)
        if selection:result['model_selection']=selection
        # Preserve successful generation before any optional destination copying.
        save(args.output,result)
        from file_store import STORE
        try:result=STORE.publish(job['id'],result)
        except Exception:
            result={**result,'storage_warning':'Generated Results Are Retained. Use Save Results To Choose Another Folder.'}
        save(args.output,result);progress('complete','Outputs Saved',1)
    except Exception as exc:
        save(args.output,{'error':str(exc),'error_type':type(exc).__name__});traceback.print_exc();sys.exit(1)
    finally:
        try:
            from file_store import STORE
            STORE.clean_staging(job['input'])
        except OSError:pass
