"""Small explicit request contracts; no shell commands or arbitrary backend URLs."""
import math
from pathlib import Path
from job_runtime import project_file
from platform_runtime import system_name,is_legacy_workstation

FIELDS={
 'decision':{'state':('str',8000),'question':('str',600),'decision_type':('enum',['choice','noul','score']),'options':('optional_str',1500),'max_length':('enum',[512,1024])},
 'ncm':{'article':('str',5000),'seed':('int',0,2147483647)},
 'text':{'prompt':('str',4000),'context':('enum',[2048,4096]),'max_tokens':('int',16,1024),'json':('bool',),'image':('file',True)},
 'image':{'prompt':('str',4000),'width':('dim',512,1024,64),'height':('dim',512,1024,64),'seed':('int',0,2147483647),'image':('file',True),'mask':('file',True),'denoise':('number',.1,1)},
 'video':{'prompt':('str',4000),'width':('dim',256,640,32),'height':('dim',256,512,32),'frames':('enum',[17,25,33,49]),'seed':('int',0,2147483647),'image':('file',True)},
 'music':{'prompt':('str',4000),'seconds':('int',10,30),'seed':('int',0,2147483647),'lyrics':('str',1200),'vocal_language':('enum',['en','ru','es','fr','de','it','pt','ja','ko','zh','ms','tr','uk'])},
 'tts':{'text':('str',1200),'voice':('enum',['af_heart','bf_emma']),'lang':('enum',['en-us','en-gb']),'speed':('number',.75,1.25),'device':('enum',['auto','cuda','coreml','cpu'])},
 'asr':{'input':('file',False),'language':('enum',['en','ru','kk']),'model':('enum',['small','turbo']),'device':('enum',['auto','cpu','cuda']),'task':('enum',['transcribe','translate','translate_via_text'])},
 'search':{'query':('str',1000),'index':('file',False)},
 '3d':{'image':('file',True),'seed':('int',0,2147483647),'octree':('enum',[64,128,192,256]),'cleanup':('bool',)},
 'upscale':{'image':('file',True)},
 'recolor':{'image':('file',True),'mask':('file',True),'color':('str',7)},
 'mesh_cleanup':{'input':('file',False)},
 'pipeline':{'topic':('str',500),'scenes':('int',1,4),'preset':('enum',['fast','balanced','quality']),'animate':('bool',),'music':('bool',),'style':('optional_str',300),'resume':('file',False)},
 'service':{'service':('enum',['text','speech','image','video','music','3d']),'action':('enum',['start','stop'])}
}
REQUIRED={'text':['prompt'],'image':['prompt'],'video':['prompt'],'music':['prompt'],'tts':['text'],'asr':['input'],'search':['query'],'3d':['image'],'upscale':['image'],'recolor':['image','mask','color'],'mesh_cleanup':['input'],'pipeline':['topic'],'service':['service','action']}
REQUIRED.update(decision=['state','question'],ncm=['article'])
for kind,fields in FIELDS.items():
    if kind!='service':fields.update(model_id=('str',80),tuning=('object',))
FIELDS['pipeline'].update(stage_models=('object',),stage_tuning=('object',))

DEFAULTS={
 'decision':{'decision_type':'choice','options':'','max_length':1024},'ncm':{'seed':42},
 'pipeline':{'scenes':2,'preset':'balanced','animate':True,'music':True,'style':'warm cinematic storybook illustration'},
 'text':{'context':2048,'max_tokens':256,'json':False},
 'image':{'width':768,'height':768,'seed':42,'denoise':1},
 'video':{'width':384,'height':256,'frames':17,'seed':42},
 'music':{'seconds':10,'seed':42,'vocal_language':'en'},
 'tts':{'voice':'af_heart','lang':'en-us','speed':1,'device':'cuda'},
 'asr':{'language':'en','model':'turbo','device':'cuda','task':'transcribe'},
 '3d':{'seed':42,'octree':128,'cleanup':True},'upscale':{},'mesh_cleanup':{},'recolor':{},'search':{},'service':{}}

PRESETS={
 'decision':{'Model':'Laya multilingual 322M','Device':'CUDA','Precision':'FP16 autocast','Backend':'Eager','Calibration':'Uncalibrated research trial'},
 'ncm':{'Model':'NCM XSum','Device':'CUDA','Precision':'FP32','Concept levels':9,'Input token limit':512,'Output token limit':48},
 'text':{'Model':'Qwen 3.5 4B','Thinking':'Off'},
 'image':{'Model':'SDXL Lightning','Steps':4,'Guidance':1,'Sampler':'Euler','Scheduler':'SGM Uniform'},
 'video':{'Model':'LTX Video 2B','Steps':8,'Frames Per Second':24},
 'music':{'Model':'ACE-Step 1.5 Turbo','Planner':'Qwen 1.7B','Steps':8,'Guidance':1,'Sampler':'Euler','Tempo':100,'Key':'C Major','Time Signature':'4/4'},
 'tts':{'Model':'Kokoro 82M'},'asr':{'Backend':'Faster Whisper'},'search':{'Model':'Qwen 3 Embedding 0.6B'},
 '3d':{'Model':'Hunyuan Mini Turbo','Steps':8,'Guidance':1,'Mesh Method':'Basic'},
 'upscale':{'Model':'RealESRGAN x2 Plus','Scale':'2×'},'mesh_cleanup':{'Method':'Voxel Surface Cleanup'},
 'recolor':{'Method':'Exact Mask Color Replacement'},'pipeline':{'Engine':'Qwen → SDXL → LTX → Kokoro → Whisper → ACE-Step → FFmpeg'}}

if not is_legacy_workstation():
    DEFAULTS['tts']['device']='auto';DEFAULTS['asr']['device']='auto'

def effective_settings(kind,payload):
    values={**DEFAULTS[kind],**payload}
    settings={'values':values,'presets':PRESETS.get(kind,{}),'captured':True}
    if kind=='music':
        from music_conditioning import conditioning
        settings['music_conditioning']=conditioning(values['prompt'],values.get('lyrics'),values['vocal_language'])
    if kind!='service' and ('model_id' in payload or 'tuning' in payload or not is_legacy_workstation()):
        from model_registry import capture_selection
        if kind=='decision' and payload.get('model_id')=='laya-english' and 'max_length' not in payload:values['max_length']=512
        selected=capture_selection(kind,values)
        if selected is None:return values,settings
        settings['model']=selected
        values.update(model_id=selected['id'],tuning=selected['tuning'])
        labels={'cfg':'Guidance','bpm':'Tempo','top_p':'Nucleus sampling','noise_w_scale':'Noise width','noise_scale':'Noise scale'}
        settings['presets']={'Model':selected['name'],'Architecture':selected['architecture'],'Adapter':selected['adapter'],
            'Device':values.get('device','Auto' if not is_legacy_workstation() else 'CUDA'),**{labels.get(key,key.replace('_',' ').capitalize()):value for key,value in selected['tuning'].items()}}
        if kind=='video':settings['presets']['Frames per second']=24
        if kind=='music':settings['presets'].update(Planner='Qwen 1.7B',Key='C major',**{'Time signature':'4/4'})
        if kind=='3d':settings['presets']['Mesh method']='Basic'
        if selected['adapter']=='research_ncm':settings['presets'].update({'Concept levels':9,'Input token limit':512,'Output token limit':48})
        if kind=='asr':values['model']=selected['execution']['model_key']
        if kind=='tts' and selected['adapter'] in ('piper','kitten'):
            values.pop('voice',None);values['lang']='en-us'
    if kind=='pipeline' and ('model_id' in payload or 'stage_models' in payload or 'stage_tuning' in payload or not is_legacy_workstation()):
        settings['stage_models']=stage_selections(values)
    return values,settings

def stage_selections(payload):
    from model_registry import validate_selection
    models=payload.get('stage_models',{});tuning=payload.get('stage_tuning',{})
    allowed={'text','image','video','tts','asr','music'}
    if not isinstance(models,dict) or not isinstance(tuning,dict) or (set(models)|set(tuning))-allowed:raise ValueError('Unsupported pipeline stage')
    return {kind:validate_selection(kind,{'model_id':models.get(kind),'tuning':tuning.get(kind,{})}) for kind in allowed}

def validate(kind,payload):
    if kind not in FIELDS:raise ValueError('Unknown modality')
    if not isinstance(payload,dict):raise ValueError('input must be an object')
    if set(payload)-set(FIELDS[kind]):raise ValueError('Unknown input fields: '+', '.join(sorted(set(payload)-set(FIELDS[kind]))))
    for name in REQUIRED[kind]:
        if name not in payload:raise ValueError('Missing '+name)
    for name,value in payload.items():
        spec=FIELDS[kind][name];mode=spec[0]
        if mode=='str' and (not isinstance(value,str) or not 1<=len(value.strip())<=spec[1]):raise ValueError(name+' has invalid text length')
        if mode=='optional_str' and (not isinstance(value,str) or len(value.strip())>spec[1]):raise ValueError(name+' has invalid text length')
        if mode=='bool' and type(value) is not bool:raise ValueError(name+' must be boolean')
        if mode=='object' and not isinstance(value,dict):raise ValueError(name+' must be an object')
        if mode=='enum' and (isinstance(value,bool) or value not in spec[1]):raise ValueError(name+' has unsupported value')
        if mode in ('int','dim') and (type(value) is not int or not spec[1]<=value<=spec[2]):raise ValueError(name+' outside supported integer range')
        if mode=='dim' and value%spec[3]:raise ValueError(name+' has unsupported alignment')
        if mode=='number' and (type(value) not in (int,float) or not math.isfinite(value) or not spec[1]<=value<=spec[2]):raise ValueError(name+' outside supported range')
        if mode=='file':
            if not isinstance(value,str) or len(value)>500:raise ValueError('Choose A File For '+name.title())
            if value.startswith('upload:'):
                from file_store import STORE
                path=Path(STORE.uploaded(value)['path'])
            else:path=project_file(value,images=spec[1])
            if spec[1] and path.suffix.lower() not in ('.png','.jpg','.jpeg','.webp'):raise ValueError('Unsupported image format')
    if kind=='asr' and not payload.get('model_id') and payload.get('task')=='translate' and payload.get('model','turbo')=='turbo':raise ValueError('Use small for English translation')
    if kind=='image' and payload.get('mask') and not payload.get('image'):raise ValueError('A mask needs an input image')
    if kind=='decision':
        from research_inputs import decision_question
        decision_question({**DEFAULTS['decision'],**payload})
    if kind!='service' and ('model_id' in payload or 'tuning' in payload):
        from model_registry import validate_selection
        selected=validate_selection(kind,payload)
        if kind=='text' and payload.get('image') and not selected['execution'].get('vision',False):raise ValueError('This model does not accept images')
    if kind=='pipeline' and ('stage_models' in payload or 'stage_tuning' in payload):stage_selections(payload)
    return payload
