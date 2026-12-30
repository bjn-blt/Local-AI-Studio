"""One local speech worker; parent controls concurrency, memory and timeout."""
import datetime
from dataclasses import asdict
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import sys
import time
import unicodedata

from platform_runtime import ROOT
from model_capabilities import (select_model,requested_speech_device,prepare_onnx_import,
                                prepare_cuda_libraries,onnx_providers,verify_onnx_session,asr_cuda_libraries_available)
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',HF_HOME=str(ROOT/'cache/huggingface'),OMP_NUM_THREADS='4')
kind,request_path,output_path=sys.argv[1:]
request=json.loads(Path(request_path).read_text(encoding='utf-8'))
selection=select_model('search' if kind=='embedding' else kind,request.get('selection'),
                       'whisper-small' if kind=='asr' and request.get('model')=='small' else None)
result={'kind':kind,'started':datetime.datetime.now().astimezone().isoformat(),'cases':[]}
def checkpoint():
 Path(output_path).write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
started=time.perf_counter()
if kind=='tts' and selection['adapter'] in ('piper','kitten'):
 from tts_adapters import run
 result.update(run(selection,request['cases'],requested_speech_device('tts',request.get('device'))))
 checkpoint()
elif kind=='tts':
 device=requested_speech_device('tts',request.get('device'))
 prepare_onnx_import(ROOT,device)
 import numpy as np
 import onnxruntime as ort
 import soundfile as sf
 from kokoro_onnx import Kokoro
 options=ort.SessionOptions();options.intra_op_num_threads=4;options.inter_op_num_threads=1
 options.enable_cpu_mem_arena=False
 options.enable_mem_pattern=False
 if request.get('profile_gpu'):
  options.enable_profiling=True
  options.profile_file_prefix=str(ROOT/'benchmarks/raw/speech'/('kokoro-cuda-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')))
 model_path=ROOT/selection['execution']['model_path']
 dll_handle=prepare_cuda_libraries(ROOT,ort) if device=='cuda' or device=='auto' and 'CUDAExecutionProvider' in ort.get_available_providers() else None
 device,providers=onnx_providers(ort,device,memory_gib=4)
 session=ort.InferenceSession(str(model_path),sess_options=options,providers=providers)
 verify_onnx_session(session,device)
 model=Kokoro.from_session(session,str(ROOT/selection['execution']['voices_path']))
 result.update(model_load_seconds=time.perf_counter()-started,device=device,providers=session.get_providers(),onnxruntime=ort.__version__,runtime_path=str(Path(ort.__file__).parent),voices=list(model.voices.keys()),threads=4,cpu_arena=False,model_precision='float32 ONNX release')
 for index,case in enumerate(request['cases']):
  text=case['text'];voice=case.get('voice','af_heart');speed=case.get('speed',1.0)
  assert 0<len(text)<=1500 and voice in model.voices and 0.5<=speed<=2
  tick=time.perf_counter()
  audio,sr=model.create(text,voice=voice,speed=speed,lang=case.get('lang','en-us'))
  elapsed=time.perf_counter()-tick
  assert sr==24000 and len(audio)>sr and np.isfinite(audio).all()
  peak=float(np.abs(audio).max());rms=float(np.sqrt(np.mean(np.square(audio))))
  assert 0.0001<rms<0.9 and peak<=1.1,'Silent or severely invalid audio'
  directory=ROOT/'outputs/speech';directory.mkdir(parents=True,exist_ok=True)
  stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
  path=directory/f'kokoro-{stamp}-{index}.wav'
  sf.write(path,audio,sr,subtype='PCM_16')
  info=sf.info(path);assert info.samplerate==sr and info.frames==len(audio)
  result['cases'].append({'text':text,'voice':voice,'lang':case.get('lang','en-us'),'speed':speed,'device':device,'providers':session.get_providers(),'seconds':elapsed,'audio_seconds':len(audio)/sr,'rtf':elapsed/(len(audio)/sr),'sample_rate':sr,'samples':len(audio),'peak':peak,'rms':rms,'clipped_sample_fraction':float((np.abs(audio)>=1).mean()),'output':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
  checkpoint()
 model.voices.close()
 if dll_handle is not None:dll_handle.close()
 if request.get('profile_gpu'):
  profile=session.end_profiling();events=json.loads(Path(profile).read_text(encoding='utf-8'));counts={}
  for event in events:
   provider=event.get('args',{}).get('provider')
   if provider:counts[provider]=counts.get(provider,0)+1
  result['provider_profile']={'path':profile,'kernel_event_counts':counts}
  if device=='cuda':assert counts.get('CUDAExecutionProvider',0)>0,'No actual CUDA kernel events in TTS profile'
 result['versions']={name:importlib.metadata.version(name) for name in ('kokoro-onnx','onnxruntime','numpy','phonemizer','espeakng-loader')}
 result['versions']['onnxruntime']=ort.__version__
 if device=='cuda':result['versions']['onnxruntime-gpu']=importlib.metadata.version('onnxruntime-gpu')
elif kind=='asr':
 device=requested_speech_device('asr',request.get('device'))
 if device=='auto':
  import ctranslate2
  device='cuda' if ctranslate2.get_cuda_device_count()>0 and asr_cuda_libraries_available(ROOT) else 'cpu'
 compute=request.get('compute_type','int8_float16' if device=='cuda' else 'int8')
 assert device in ('cpu','cuda') and compute in ('int8','int8_float16','float16')
 dll_handle=None
 if device=='cuda':dll_handle=prepare_cuda_libraries(ROOT)
 if device=='cpu' and compute!='int8':raise ValueError('CPU transcription uses the int8 preset; select CUDA for float16')
 from faster_whisper import WhisperModel
 from faster_whisper.audio import decode_audio
 choice=selection['execution']['model_key'];assert choice in ('small','turbo')
 if choice=='turbo' and any(case.get('task')=='translate' for case in request['cases']):raise ValueError('Whisper turbo does not support translation; select Whisper small')
 model=WhisperModel(str(ROOT/selection['execution']['path']),device=device,compute_type=compute,cpu_threads=4,num_workers=1,local_files_only=True)
 revision='536b0662742c02347bc0e980a01041f333bce120' if choice=='small' else '0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf'
 result.update(model_load_seconds=time.perf_counter()-started,model=choice,device=device,requested_compute_type=compute,actual_compute_type=model.model.compute_type,threads=4,revision=revision,dll_source='Installed process-local CUDA libraries' if device=='cuda' else None)
 def words(text):return re.findall(r'[^\W_]+',unicodedata.normalize('NFKC',text).lower(),flags=re.UNICODE)
 def wer(reference,hypothesis):
  a,b=words(reference),words(hypothesis);row=list(range(len(b)+1))
  for i,x in enumerate(a,1):
   new=[i]
   for j,y in enumerate(b,1):new.append(min(row[j]+1,new[j-1]+1,row[j-1]+(x!=y)))
   row=new
  return {'edit_distance':row[-1],'reference_word_count':len(a),'wer':row[-1]/len(a) if a else None,'normalization':'Unicode NFKC, lowercase, alphanumeric words; punctuation ignored'}
 for case in request['cases']:
  path=Path(case['input']).resolve()
  from input_storage import is_project_input
  assert path.is_file() and is_project_input(path,ROOT,'uploads'),'Use uploaded audio or project input/output audio paths'
  audio=decode_audio(str(path),sampling_rate=16000);duration=len(audio)/16000
  assert 0<duration<=120,'This bounded preset supports at most 120 seconds'
  tick=time.perf_counter()
  task=case.get('task','transcribe')
  assert task in ('transcribe','translate')
  tuning=selection.get('tuning',{}) if selection else {}
  segments,info=model.transcribe(audio,beam_size=tuning.get('beam_size',5),language=case.get('language'),task=task,vad_filter=tuning.get('vad_filter',True),condition_on_previous_text=False,word_timestamps=True,temperature=tuning.get('temperature',0))
  segments=list(segments)
  elapsed=time.perf_counter()-tick
  text=''.join(segment.text for segment in segments).strip()
  assert text,'Empty transcript'
  entry={'input':str(path),'input_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'text':text,'language':info.language,'language_probability':info.language_probability,'task':task,'audio_seconds':duration,'seconds':elapsed,'rtf':elapsed/duration,'segments':[asdict(segment) for segment in segments]}
  if case.get('reference'):entry['reference']=case['reference'];entry['word_error']=wer(case['reference'],text)
  result['cases'].append(entry)
  checkpoint()
 directory=ROOT/'outputs/transcriptions';directory.mkdir(parents=True,exist_ok=True)
 stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
 transcript=directory/f'whisper-{stamp}.json'
 def subtitle_time(seconds):
  total=round(seconds*1000);hours,total=divmod(total,3600000);minutes,total=divmod(total,60000);seconds,millis=divmod(total,1000)
  return f'{hours:02}:{minutes:02}:{seconds:02},{millis:03}'
 for index,entry in enumerate(result['cases']):
  plain=directory/f'whisper-{stamp}-{index}.txt';plain.write_text(entry['text']+'\n',encoding='utf-8');entry['text_path']=str(plain)
  subtitle=directory/f'whisper-{stamp}-{index}.srt'
  blocks=[]
  for number,segment in enumerate(entry['segments'],1):
   assert 0<=segment['start']<=segment['end']<=entry['audio_seconds']+1
   blocks.append(f"{number}\n{subtitle_time(segment['start'])} --> {subtitle_time(segment['end'])}\n{segment['text'].strip()}\n")
  subtitle.write_text('\n'.join(blocks),encoding='utf-8');entry['subtitle_path']=str(subtitle)
 result['versions']={name:importlib.metadata.version(name) for name in ('faster-whisper','ctranslate2','onnxruntime','av')}
 result['transcript_path']=str(transcript)
 # Namedtuple words need a JSON fallback, preserving all actual timestamp fields.
 transcript.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=lambda value:value._asdict()),encoding='utf-8')
elif kind=='embedding':
 import math
 import urllib.request
 http=urllib.request.build_opener(urllib.request.ProxyHandler({}))
 def ollama(path,body=None):
  data=None if body is None else json.dumps(body,ensure_ascii=False).encode('utf-8')
  with http.open(urllib.request.Request('http://127.0.0.1:11434'+path,data=data,headers={'Content-Type':'application/json'}),timeout=240) as response:return json.load(response)
 name=selection['execution']['model'];digest=selection['execution']['digest']
 dimensions=selection['execution']['dimensions']
 document_prefix=selection['execution'].get('document_prefix','')
 query_prefix=selection['execution'].get('query_prefix','')
 assert any(x['name']==name and x['digest']==digest for x in ollama('/api/tags')['models'])
 from gpu_support import load_ollama_gpu
 result['execution']=load_ollama_gpu(name,{'num_ctx':512,'num_batch':128},embedding=True)
 reused=request.get('reuse_index')
 if reused:
  from input_storage import is_project_input
  saved_path=Path(reused).resolve();assert is_project_input(saved_path,ROOT,'indexes') and saved_path.is_file() and saved_path.stat().st_size<=16*1024**2
  saved=json.loads(saved_path.read_text(encoding='utf-8-sig'));assert saved['model']==name and saved['digest']==digest
  docs=saved['documents'];vectors=saved['vectors'];assert len(vectors)==len(docs) and all(len(v)==dimensions and all(math.isfinite(x) for x in v) for v in vectors)
 else:docs=request['documents']
 queries=request['queries']
 assert 1<=len(docs)<=32 and 1<=len(queries)<=32 and all(len(x['text'])<=1500 for x in docs+queries)
 def embed(texts):
  tick=time.perf_counter();response=ollama('/api/embed',{'model':name,'input':texts,'truncate':False,'keep_alive':'2m','options':{'num_ctx':512,'num_batch':128}})
  elapsed=time.perf_counter()-tick;vectors=response['embeddings']
  assert len(vectors)==len(texts) and all(len(v)==dimensions and all(math.isfinite(x) for x in v) for v in vectors)
  return vectors,{'wall_seconds':elapsed,'total_duration_ns':response.get('total_duration'),'load_duration_ns':response.get('load_duration'),'prompt_eval_count':response.get('prompt_eval_count')}
 if reused:doc_timing={'reused_index':str(saved_path),'wall_seconds':0,'note':'No document embedding request this job'}
 else:vectors,doc_timing=embed([document_prefix+x['text'] for x in docs])
 query_vectors,query_timing=embed([query_prefix+x['text'] for x in queries])
 def cosine(a,b):return sum(x*y for x,y in zip(a,b))/(math.sqrt(sum(x*x for x in a))*math.sqrt(sum(x*x for x in b)))
 for query,vector in zip(queries,query_vectors):
  ranked=sorted([{'id':doc['id'],'score':cosine(vector,vectors[i])} for i,doc in enumerate(docs)],key=lambda x:x['score'],reverse=True)
  result['cases'].append({'query':query,'ranking':ranked,'top1_correct':ranked[0]['id']==query['expected_id'] if 'expected_id' in query else None})
 directory=ROOT/'outputs/embeddings';directory.mkdir(parents=True,exist_ok=True)
 stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f');index_path=saved_path if reused else directory/f'workstation-index-{stamp}.json'
 if not reused:index_path.write_text(json.dumps({'model':name,'digest':digest,'dimensions':dimensions,'documents':docs,'vectors':vectors},indent=2,ensure_ascii=False),encoding='utf-8')
 result.update(model=name,digest=digest,dimensions=dimensions,document_timing=doc_timing,query_timing=query_timing,index_path=str(index_path),top1_hits=sum(bool(x['top1_correct']) for x in result['cases']),query_count=len(queries),vector_norms=[math.sqrt(sum(x*x for x in v)) for v in vectors])
 checkpoint()
 # Empty generation + keep_alive=0 unloads this model before the LLM stage.
 result['embedding_unload']=ollama('/api/generate',{'model':name,'keep_alive':0})
 assert not ollama('/api/ps')['models'],'Embedding remained resident before RAG'
 if request.get('rag_demo'):
  config=json.loads((ROOT/'configs/llm-baseline.json').read_text(encoding='utf-8-sig'))
  assert any(x['name']==config['model'] and x['digest']==config['expected_digest'] for x in ollama('/api/tags')['models'])
  chosen=next(x for x in result['cases'] if x['query']['id']=='gpu_en')['ranking'][0]['id']
  context=next(x for x in docs if x['id']==chosen)
  prompt=f"Use only this source [{context['id']}]: {context['text']}\nQuestion: How many MiB of dedicated VRAM does this GPU have? Return JSON with integer answer_mib and source identifier."
  result['rag_execution']=load_ollama_gpu(config['model'],config['options'])
  tick=time.perf_counter();reply=ollama('/api/chat',{'model':config['model'],'messages':[{'role':'user','content':prompt}],'format':{'type':'object','properties':{'answer_mib':{'type':'integer'},'source':{'type':'string'}},'required':['answer_mib','source'],'additionalProperties':False},'think':False,'stream':False,'keep_alive':0,'options':config['options']})
  answer=json.loads(reply['message']['content'])
  source_id=str(answer.get('source','')).strip().strip('[]')
  result['rag']={'context':context,'question':prompt,'answer':answer,'normalized_source':source_id,'wall_seconds':time.perf_counter()-tick,'correct':answer.get('answer_mib')==6141 and source_id=='gpu','ollama_stats':{k:reply.get(k) for k in ('load_duration','eval_count','eval_duration','prompt_eval_count')}}
  checkpoint()
  assert result['rag']['correct'],'RAG answer/source check failed'
 result['limitations']=['Local corpus retrieval only; not a general multilingual quality benchmark.','Worker RSS excludes the separate Ollama server; whole-system free RAM and whole-GPU samples are the relevant resource evidence.']
else:raise ValueError('Unknown worker mode')
result['finished']=datetime.datetime.now().astimezone().isoformat()
Path(output_path).write_text(json.dumps(result,indent=2,ensure_ascii=False,default=lambda value:value._asdict()),encoding='utf-8')
