"""Build portable model manifests from pinned project installation evidence.

No downloads, inference, services, user files or original receipts are changed.
Unknown hashes are never treated as installed: rebuild after approved downloads
to record the small official release assets without publisher SHA256 metadata.
"""
import copy
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
def read(name):return json.loads((ROOT/'reports'/name).read_text(encoding='utf-8'))
PLAN=read('model-expansion-download-plan.json')
def file(role,path,size,digest=None):
    relative=Path(path)
    if relative.is_absolute():relative=relative.relative_to(ROOT)
    target=ROOT/relative
    if not digest and target.is_file():
        h=hashlib.sha256()
        with target.open('rb') as stream:
            for block in iter(lambda:stream.read(1024**2),b''):h.update(block)
        digest=h.hexdigest()
    return {'role':role,'path':relative.as_posix(),'bytes':size,'sha256':digest or '0'*64}
def planned(target,role):
    row=next(r for r in PLAN['files'] if r['target']==target)
    return file(role,target,row['bytes'],row.get('sha256'))
def receipt(name,roles):
    values=read(name)['files']
    return [file(role,v['path'],v['bytes'],v['sha256']) for role,v in zip(roles,values)]
def enum(values,label=None):return {'type':'enum','values':values,'label':label}
def number(low,high,label=None):return {'type':'number','min':low,'max':high,'label':label}
def integer(low,high,label=None):return {'type':'int','min':low,'max':high,'label':label}
SAMPLER=enum(['euler','euler_ancestral','heun','dpmpp_2m'],'Sampler')
SCHEDULER=enum(['sgm_uniform','normal','karras','simple'],'Noise schedule')
TEXT_SCHEMA={'temperature':number(0,1.5,'Temperature'),'top_p':number(.1,1,'Nucleus sampling'),'repeat_penalty':number(1,1.5,'Repetition penalty')}
TEXT_TUNING={'temperature':0,'top_p':.9,'repeat_penalty':1.1}
DIFF_SCHEMA={'steps':integer(1,40,'Denoising steps'),'cfg':number(0,10,'Guidance'),'sampler':SAMPLER,'scheduler':SCHEDULER}
models=[]
def model(identifier,name,kind,adapter,architecture,execution,components,description,license,source,*,schema=None,tuning=None,tested=False,quality=None,limits=None,runtime=None):
    value={'id':identifier,'name':name,'kinds':[kind],'adapter':adapter,'architecture':architecture,'execution':execution,
           'components':components,'description':description,'license':license,'provenance':source,'enabled':True,
           'tuning_schema':schema or {},'tuning_defaults':tuning or {},'inference_tested':tested,
           'quality_note':quality or ('Baseline execution verified; quality depends on input.' if tested else 'Installed choices require a targeted validation before a performance or quality claim.'),
           'resources':{'device':'CUDA first','min_free_ram_gib':2,'resume_free_ram_gib':2.25,'vram_gib':6,'sequential':True,'note':'Model weights may be offloaded; system RAM is still required.'},
           'limits':limits or {}}
    if runtime:value['runtime_files']=runtime
    models.append(value);return value
def ollama_components(name,tag,digest=None):
    if digest:
        target='models/llm/blobs/sha256-'+digest;raw=(ROOT/target).read_bytes();manifest=json.loads(raw)
    else:
        saved=PLAN['ollama'][name];digest=saved['digest'];raw=saved['manifest_raw'].encode();manifest=saved['manifest'];target='models/llm/blobs/sha256-'+digest
    components=[file('manifest',target,len(raw),digest)]
    for index,value in enumerate([manifest['config']]+manifest['layers']):
        role='config' if index==0 else value['mediaType'].rsplit('.',1)[-1]
        if role=='projector':role='vision'
        sha=value['digest'].removeprefix('sha256:')
        components.append(file(role,'models/llm/blobs/sha256-'+sha,value['size'],sha))
    return digest,components

digest,components=ollama_components('qwen3.5','4b','d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04')
qwen=model('qwen35-4b','Qwen 3.5 4B','text','ollama','qwen35-vision',{'model':'qwen3.5:4b','digest':digest,'vision':True},components,
    'Autoregressive language and image-understanding model. A vision encoder projects image features into the language model; sampling settings shape text generation.','Apache-2.0',{'url':'https://ollama.com/library/qwen3.5','revision':digest},schema=TEXT_SCHEMA,tuning=TEXT_TUNING,tested=True,limits={'contexts':[2048,4096]})
digest,components=ollama_components('qwen3.5','2b')
model('qwen35-2b','Qwen 3.5 2B','text','ollama','qwen35-vision',{'model':'qwen3.5:2b','digest':digest,'vision':True},components,
    'Smaller separately trained vision-language checkpoint. Lower resource use trades some capability for headroom; it is not a second preset of the 4B weights.','Apache-2.0',{'url':'https://ollama.com/library/qwen3.5:2b','revision':digest},schema=TEXT_SCHEMA,tuning=TEXT_TUNING,limits={'contexts':[2048,4096]})

sd=read('sdxl-lightning-install.json');image_schema={**DIFF_SCHEMA,'negative_prompt':{'type':'string','max_length':2000,'label':'Negative prompt'}}
for steps in (4,8):
    target=f'models/image/checkpoints/sdxl_lightning_{steps}step.safetensors'
    component=file('checkpoint',target,sd['bytes'],sd['sha256']) if steps==4 else planned(target,'checkpoint')
    model(f'sdxl-lightning-{steps}step',f'SDXL Lightning {steps}-step','image','comfy_image','sdxl',{'checkpoint':Path(target).name},[component],
        'Latent diffusion: two CLIP text encoders condition a denoising UNet; a VAE decodes the latent into pixels. This checkpoint was distilled for its stated step count.',
        'CreativeML Open RAIL++-M',{'url':'https://huggingface.co/ByteDance/SDXL-Lightning','revision':sd['revision']},schema=image_schema,
        tuning={'steps':steps,'cfg':1,'sampler':'euler','scheduler':'sgm_uniform','negative_prompt':''},tested=steps==4,
        quality='Use the matching distilled step count for expected quality. Other bounded inference settings are experimental.',limits={'width_max':1024,'height_max':1024,'recommended_steps':steps})

video=receipt('video-model-install.json',['checkpoint','text_encoder'])
video_schema={**DIFF_SCHEMA,'scheduler':enum(['native','simple','normal','karras','sgm_uniform'],'Noise schedule')}
for identifier,name,target in [('ltxv-2b-098-distilled','LTX Video 2B 0.9.8 distilled',video[0]['path']),('ltxv-2b-096-distilled','LTX Video 2B 0.9.6 distilled','models/video/checkpoints/ltxv-2b-0.9.6-distilled-04-25.safetensors')]:
    component=video[0] if identifier=='ltxv-2b-098-distilled' else planned(target,'checkpoint')
    model(identifier,name,'video','comfy_video','ltxv-2b',{'checkpoint':Path(target).name,'text_encoder':Path(video[1]['path']).name},[component,video[1]],
        'A 2B video diffusion transformer denoises compressed video latents from T5 text features; its causal video VAE reconstructs frames. Image conditioning can guide an initial frame.',
        'LTXV Open Weights 0.X; shared T5 Apache-2.0',{'url':'https://huggingface.co/Lightricks/LTX-Video','revision':'8984fa25007f376c1a299016d0957a37a2f797bb'},schema=video_schema,
        tuning={'steps':8,'cfg':1,'sampler':'euler','scheduler':'native'},tested=identifier=='ltxv-2b-098-distilled',limits={'width_max':640,'height_max':512,'frames_max':49,'fps':24,'native_steps':8})

music=receipt('music-model-install.json',['checkpoint','text_encoder','vae'])+receipt('music-planner-install.json',['planner'])
for variant,steps in [('turbo',8),('base',32)]:
    target=f'models/music/diffusion_models/acestep_v1.5_{variant}.safetensors'
    component=music[0] if variant=='turbo' else planned(target,'checkpoint')
    model('ace15-'+variant,'ACE-Step 1.5 '+variant,'music','comfy_music','ace-step-15',
        {'checkpoint':Path(target).name,'text_encoder':Path(music[1]['path']).name,'vae':Path(music[2]['path']).name,'planner':Path(music[3]['path']).name},[component]+music[1:],
        'Text encoder and audio-code planner condition a diffusion transformer; the audio VAE turns its latent into stereo sound. Supplied lyrics require vocal conditioning and the planner.',
        'Apache-2.0',{'url':'https://huggingface.co/Comfy-Org/ace_step_1.5_ComfyUI_files','revision':'6707deb277e9e0907fd9c14ce6b6f1d695c6a3fc'},schema=DIFF_SCHEMA,
        tuning={'steps':steps,'cfg':1 if variant=='turbo' else 7,'sampler':'euler','scheduler':'simple'},tested=variant=='turbo',quality='Generated music and lyric adherence need review. Base is slower and is a distinct trained checkpoint.',limits={'seconds_min':10,'seconds_max':30})

speech=read('speech-model-install.json')['files'];kokoro=[file('model',speech[4]['path'],speech[4]['bytes'],speech[4]['sha256']),file('voices',speech[5]['path'],speech[5]['bytes'],speech[5]['sha256'])]
model('kokoro-82m','Kokoro 82M','tts','kokoro','kokoro-styletts',{'model_path':kokoro[0]['path'],'voices_path':kokoro[1]['path']},kokoro,
    'Compact neural speech model with voice-style embeddings and phoneme input. The GPU ONNX runtime synthesizes English speech; CPU phoneme preprocessing remains necessary.',
    'Apache-2.0 model; MIT ONNX wrapper',{'url':'https://huggingface.co/hexgrad/Kokoro-82M','revision':'kokoro-v1.0'},tested=True,limits={'languages':['en-us','en-gb'],'voices':['af_heart','bf_emma']})
piper=[planned('models/speech/piper-ljspeech/'+n,role) for n,role in [('en_US-ljspeech-high.onnx','model'),('en_US-ljspeech-high.onnx.json','config')]]
model('piper-ljspeech-high','Piper LJSpeech high','tts','piper','piper-vits',{'model_path':piper[0]['path'],'config_path':piper[1]['path'],'speaker_id':0},piper,
    'A separately trained VITS speech checkpoint: phoneme encoder, duration model, flow and waveform decoder. This single-speaker model was trained from scratch on public-domain LJ Speech.',
    'Voice repository MIT; training dataset public domain; Piper runtime GPL-3.0',{'url':'https://huggingface.co/rhasspy/piper-voices','revision':'5041a7a49ae5b3a0f30e6837769eb03fdbb231bd'},
    schema={'noise_scale':number(0,1.5),'noise_w_scale':number(0,1.5),'volume':number(.1,2)},tuning={'noise_scale':.667,'noise_w_scale':.8,'volume':1},
    limits={'languages':['en-us'],'voices':['LJSpeech']},runtime=['environments/tts-addons/piper/__init__.py'])
kitten=[planned('models/speech/kitten-nano/'+n,role) for n,role in [('kitten_tts_nano_v0_8.onnx','model'),('config.json','config'),('voices.npz','voices')]]
model('kitten-nano','Kitten TTS Nano 0.8 FP32','tts','kitten','kitten-tts-onnx2',{'model_path':kitten[0]['path'],'config_path':kitten[1]['path'],'voices_path':kitten[2]['path']},kitten,
    'Small 15M-parameter neural speech model with its own ONNX2 architecture and voice embeddings; distinct from Kokoro and Piper.',
    'Apache-2.0',{'url':'https://huggingface.co/KittenML/kitten-tts-nano-0.8-fp32','revision':'7a1db645b1f3ab9420761d87428e042b9cec3f26'},
    schema={'voice':enum(['Bella','Jasper','Luna','Bruno','Rosie','Hugo','Kiki','Leo']),'volume':number(.1,2)},tuning={'voice':'Jasper','volume':1},
    limits={'languages':['en-us'],'voices':['Bella','Jasper','Luna','Bruno','Rosie','Hugo','Kiki','Leo']},runtime=['scripts/automation/tts_adapters.py','environments/tts-cuda-runtime/onnxruntime/capi/onnxruntime_providers_cuda.dll'])
for key in ('small','turbo'):
    values=speech[:4] if key=='small' else read('whisper-turbo-install.json')['files']
    components=[file('model' if Path(v['path']).name=='model.bin' else Path(v['path']).name.replace('.','_'),v['path'],v['bytes'],v['sha256']) for v in values]
    model('whisper-'+key,'Whisper '+('small' if key=='small' else 'large-v3-turbo'),'asr','whisper','whisper-ctranslate2',{'model_key':key,'path':'models/speech/whisper-'+key},components,
        'Encoder-decoder Transformer: audio features become a token transcript. The multilingual small model supports translation; turbo prioritizes transcription throughput.',
        'MIT',{'url':'https://huggingface.co/'+('Systran/faster-whisper-small' if key=='small' else 'dropbox-dash/faster-whisper-large-v3-turbo'),'revision':'536b0662742c02347bc0e980a01041f333bce120' if key=='small' else '0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf'},
        schema={'beam_size':integer(1,5),'vad_filter':{'type':'bool'}},tuning={'beam_size':5,'vad_filter':True},tested=True,limits={'audio_seconds_max':120,'supports_translate':key=='small'})

geometry=receipt('3d-install.json',['checkpoint'])[0]
for variant,steps in [('turbo',8),('fast',12)]:
    target=f'models/3d/checkpoints/hunyuan3d-mini-{variant}-fp16.safetensors'
    component=geometry if variant=='turbo' else planned(target,'checkpoint')
    model('hunyuan3d-mini-'+variant,'Hunyuan3D mini '+variant,'3d','comfy_3d','hunyuan3d-mini',{'checkpoint':Path(target).name},[component],
        'A vision encoder conditions a 0.6B shape diffusion transformer. The shape VAE decodes a volumetric field, followed by explicit mesh extraction; output has no learned texture here.',
        'Tencent Hunyuan Community; territorial and training/output-use conditions',{'url':'https://huggingface.co/tencent/Hunyuan3D-2mini','revision':'f90a0f7df7d5e6f71109cf333f6a95a0ae3194a6'},
        schema={'steps':integer(1,30),'guidance':number(1,8)},tuning={'steps':steps,'guidance':6},tested=variant=='turbo',quality='Rough untextured geometry; neither topology nor appearance is print-certified.',limits={'octree_max':256})
upscale=receipt('upscaler-install.json',['checkpoint'])[0]
for scale in (2,4):
    target=f'models/image/upscale_models/RealESRGAN_x{scale}plus.pth'
    component=upscale if scale==2 else planned(target,'checkpoint')
    model(f'realesrgan-x{scale}',f'RealESRGAN x{scale} Plus','upscale','comfy_upscale','realesrgan-rrdb',{'checkpoint':Path(target).name,'scale':scale},[component],
        'A learned RRDB restoration network predicts higher-resolution detail from an input image. This is not diffusion and it may change fine details.',
        'BSD-3-Clause',{'url':'https://github.com/xinntao/Real-ESRGAN','revision':'v0.2.1' if scale==2 else 'v0.1.0'},tested=scale==2,limits={'scale':scale})
for identifier,name,digest,dimensions,prefix in [('qwen3-embedding-06b','Qwen3 Embedding 0.6B','ac6da0dfba84a81fdbfbaf330198c33cd77c4cdfc53e8bc50eb581914a15621d',1024,False),('nomic-embed-v15','Nomic Embed Text v1.5',None,768,True)]:
    tag='qwen3-embedding' if identifier.startswith('qwen') else 'nomic-embed-text'
    digest,components=ollama_components(tag,'0.6b' if not prefix else 'latest',digest)
    model(identifier,name,'search','ollama_embed','qwen3-embedding' if not prefix else 'nomic-bert',
        {'model':'qwen3-embedding:0.6b' if not prefix else 'nomic-embed-text:latest','digest':digest,'dimensions':dimensions,'document_prefix':'search_document: ' if prefix else '', 'query_prefix':'search_query: ' if prefix else ''},components,
        'An embedding Transformer maps text into vectors for cosine similarity. Indexes must use the same model, dimension and task prefixes as their queries; models cannot share vectors.',
        'Apache-2.0',{'url':'https://ollama.com/library/'+tag,'revision':digest},tested=not prefix,limits={'dimensions':dimensions,'requires_matching_index':True})
research=read('research-models-artifacts.json')['files']
for variant in ('multilingual','english'):
    folder='models/research/laya-'+variant
    if variant=='multilingual':
        entries=[v for v in research if str(Path(v['path']).relative_to(ROOT)).replace('\\','/').startswith(folder+'/')]
        components=[file(Path(v['path']).relative_to(ROOT/folder).as_posix().replace('/','_'),v['path'],v['bytes'],v['sha256']) for v in entries]
    else:
        components=[planned(folder+'/'+n,n.replace('/','_')) for n in ('model.safetensors','config.json','rl_agent_config.json','encoder/config.json','tokenizer/tokenizer.json','tokenizer/tokenizer_config.json')]
    model('laya-'+variant,'Laya '+variant,'decision','research_laya','laya-xlm-roberta' if variant=='multilingual' else 'laya-modernbert',{'model_path':folder,'tokenizer_path':folder+'/tokenizer'},components,
        'An encoder and typed decision heads predict choices, ordinal scores or yes/no probabilities in one forward pass. It does not generate a chat answer token by token.',
        'Apache-2.0',{'url':'https://huggingface.co/convaiinnovations/laya','revision':'1720e3e3357cfe1e281542e223f8273b0890ca34' if variant=='multilingual' else '7b928d828b7b0e022f929d9bd2e44165aa270148'},
        tested=variant=='multilingual',quality='Experimental decisions may be overconfident; scores are not calibrated guarantees.',limits={'max_length':1024 if variant=='multilingual' else 512})
folders=('models/research/ncm-xsum/','models/research/gpt2-tokenizer/')
components=[file(Path(v['path']).relative_to(ROOT/'models/research').as_posix().replace('/','_'),v['path'],v['bytes'],v['sha256']) for v in research if any(str(Path(v['path']).relative_to(ROOT)).replace('\\','/').startswith(folder) for folder in folders)]
model('ncm-xsum','NCM XSum','ncm','research_ncm','next-concept-transformer',{'model_path':'models/research/ncm-xsum','tokenizer_path':'models/research/ncm-xsum/tokenizer.pt','pre_tokenizer_path':'models/research/gpt2-tokenizer'},components,
    'A learned concept tokenizer and next-concept Transformer refine a short summary through multiple concept levels. Only one public XSum checkpoint exists; this is not a general chat model.',
    'MIT',{'url':'https://huggingface.co/hazyresearch/ncm-checkpoints','revision':'d342ce8aaea58830eef3b8ad473664673e41f692'},tested=True,
    quality='First local summary changed facts and repeated a word. Experimental; review every output.',limits={'input_tokens':512,'output_tokens':48,'concept_levels':9})
summary=copy.deepcopy(qwen);summary.update(id='qwen35-summary',name='Qwen 3.5 summary (autoregressive)',kinds=['ncm'],adapter='ollama_summary',inference_tested=False,
    description='A practical summarization alternative using the installed Qwen model. This is an autoregressive language model, not a second NCM checkpoint.',quality_note='Different architecture; summary quality still requires review.')
models.append(summary)
defaults={'text':'qwen35-4b','image':'sdxl-lightning-4step','video':'ltxv-2b-098-distilled','music':'ace15-turbo','tts':'kokoro-82m','asr':'whisper-turbo','3d':'hunyuan3d-mini-turbo','upscale':'realesrgan-x2','search':'qwen3-embedding-06b','decision':'laya-multilingual','ncm':'ncm-xsum','pipeline':'pipeline-local'}
model('pipeline-local','Modular local video pipeline','pipeline','pipeline','modular-multimodal',{'components':{key:defaults[key] for key in ('text','image','video','tts','asr','music')}},[],
    'Sequential orchestration of independent models: planning, scene images, short animation, narration, subtitles, music and FFmpeg assembly. Stage models remain distinct and swappable.',
    'Component model licenses apply independently',{'url':'local:docs/studio.md','revision':'project'},tested=True,
    quality='Assembles short scenes; it does not generate a continuous minutes-long shot.')
target=ROOT/'configs/model-registry.json'
target.write_text(json.dumps({'version':1,'defaults':defaults,'models':models,'exceptions':{'ncm':'Only one public XSum NCM checkpoint; Qwen is a labeled autoregressive alternative.','recolor':'Deterministic pixel operation, not a neural model.','mesh_cleanup':'Deterministic geometry operation, not a neural model.'}},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(f'Built {len(models)} architecture-specific model entries')
