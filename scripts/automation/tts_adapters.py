"""Offline Piper and Kitten ONNX adapters; fixed code, verified local weights.

Kitten token preparation follows KittenML/KittenTTS 0.8.1 (Apache-2.0).
Its package/source and license are retained in environments/tts-addons. This
small adapter avoids the upstream download helper and unused NLP dependencies.
"""
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import time

from platform_runtime import ROOT
from model_capabilities import (requested_speech_device,prepare_onnx_import,
                                prepare_cuda_libraries,onnx_providers,verify_onnx_session)


def run(selection,cases,device):
    from model_registry import verify_selection
    selection=verify_selection(selection);execution=selection['execution'];tuning=selection['tuning']
    device=requested_speech_device('tts',device)
    addons=ROOT/'environments/tts-addons'
    if addons.is_dir():sys.path.insert(0,str(addons))
    prepare_onnx_import(ROOT,device)
    import numpy as np
    import soundfile as sf
    import onnxruntime as ort
    dll=prepare_cuda_libraries(ROOT,ort) if device=='cuda' or device=='auto' and 'CUDAExecutionProvider' in ort.get_available_providers() else None
    options=ort.SessionOptions();options.intra_op_num_threads=4;options.inter_op_num_threads=1
    options.enable_cpu_mem_arena=False;options.enable_mem_pattern=False
    profile_dir=ROOT/'outputs/speech/profiles';profile_dir.mkdir(parents=True,exist_ok=True)
    options.enable_profiling=True;options.profile_file_prefix=str(profile_dir/selection['id'])
    device,providers=onnx_providers(ort,device)
    started=time.perf_counter();voices=None
    if selection['adapter']=='piper':
        from piper import PiperVoice,SynthesisConfig
        config=json.loads((ROOT/execution['config_path']).read_text(encoding='utf-8'))
        from piper.config import PiperConfig
        session=ort.InferenceSession(str(ROOT/execution['model_path']),sess_options=options,providers=providers)
        voice=PiperVoice(session=session,config=PiperConfig.from_dict(config))
        sr=voice.config.sample_rate
        def render(text,speed):
            chunks=list(voice.synthesize(text,syn_config=SynthesisConfig(speaker_id=execution.get('speaker_id'),length_scale=1/speed,noise_scale=tuning.get('noise_scale',.667),noise_w_scale=tuning.get('noise_w_scale',.8),volume=tuning.get('volume',1))))
            return np.concatenate([chunk.audio_float_array for chunk in chunks])
    elif selection['adapter']=='kitten':
        import espeakng_loader
        from phonemizer.backend.espeak.wrapper import EspeakWrapper
        from phonemizer.backend import EspeakBackend
        EspeakWrapper.set_library(espeakng_loader.get_library_path())
        EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
        phonemizer=EspeakBackend(language='en-us',preserve_punctuation=True,with_stress=True)
        config=json.loads((ROOT/execution['config_path']).read_text(encoding='utf-8'))
        voices=np.load(ROOT/execution['voices_path'],allow_pickle=False)
        # Use the exact published vocabulary; its indices are part of the model.
        import ast
        source_path=ROOT/'environments/tts-addons/kittentts/onnx_model.py'
        if not source_path.is_file():
            spec=importlib.util.find_spec('kittentts')
            if spec is None or not spec.origin:raise RuntimeError('The isolated Kitten TTS runtime is not installed')
            source_path=Path(spec.origin).parent/'onnx_model.py'
        source=source_path.read_text(encoding='utf-8')
        tree=ast.parse(source);definition=next(node for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='TextCleaner')
        literals={node.targets[0].id:ast.literal_eval(node.value) for node in definition.body[0].body if isinstance(node,ast.Assign) and isinstance(node.targets[0],ast.Name) and node.targets[0].id.startswith('_') and isinstance(node.value,ast.Constant)}
        symbols=[literals['_pad']]+list(literals['_punctuation'])+list(literals['_letters'])+list(literals['_letters_ipa'])
        token_map={char:index for index,char in enumerate(symbols)}
        voice_name=config.get('voice_aliases',{}).get(tuning.get('voice','Jasper'),tuning.get('voice','Jasper'))
        if voice_name not in voices:raise ValueError('Unsupported Kitten voice')
        session=ort.InferenceSession(str(ROOT/execution['model_path']),sess_options=options,providers=providers);sr=24000
        def render(text,speed):
            output=[]
            for sentence in re.split(r'[.!?]+',text):
                sentence=sentence.strip()
                if not sentence:continue
                # Bound each chunk; never silently discard a long sentence.
                words=sentence.split();chunks=[];chunk=''
                for word in words:
                    if len(chunk)+len(word)+1>400 and chunk:chunks.append(chunk);chunk=''
                    chunk=(chunk+' '+word).strip()
                if chunk:chunks.append(chunk)
                for chunk in chunks:
                    if chunk[-1] not in '.!?,;:':chunk+=','
                    phonemes=phonemizer.phonemize([chunk])[0]
                    phonemes=' '.join(re.findall(r'\w+|[^\w\s]',phonemes))
                    tokens=[0]+[token_map[char] for char in phonemes if char in token_map]+[10,0]
                    reference=min(len(chunk),voices[voice_name].shape[0]-1)
                    inputs={'input_ids':np.array([tokens],dtype=np.int64),'style':voices[voice_name][reference:reference+1],
                            'speed':np.array([speed*config.get('speed_priors',{}).get(voice_name,1)],dtype=np.float32)}
                    audio=session.run(None,inputs)[0][...,:-5000].reshape(-1)
                    output.append(audio)
            if not output:raise ValueError('No speakable text')
            return np.concatenate(output)*tuning.get('volume',1)
    else:raise ValueError('Unsupported speech adapter')
    verify_onnx_session(session,device)
    result={'model':selection['name'],'model_load_seconds':time.perf_counter()-started,'device':device,'providers':session.get_providers(),'cases':[]}
    try:
        for index,case in enumerate(cases):
            text=case['text'];speed=case.get('speed',1)
            if not isinstance(text,str) or not 0<len(text)<=1500 or not .5<=speed<=2:raise ValueError('Speech input is outside supported bounds')
            tick=time.perf_counter();audio=np.asarray(render(text,speed),dtype=np.float32).reshape(-1);elapsed=time.perf_counter()-tick
            if len(audio)<sr*.1 or not np.isfinite(audio).all():raise ValueError('Invalid generated speech')
            peak=float(np.abs(audio).max());rms=float(np.sqrt(np.mean(audio**2)))
            if rms<.0001:raise ValueError('Generated speech is silent')
            if peak>1:audio=audio/peak*.99
            folder=ROOT/'outputs/speech';folder.mkdir(exist_ok=True,parents=True)
            path=folder/(selection['id']+'-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')+f'-{index}.wav')
            sf.write(path,audio,sr,subtype='PCM_16')
            result['cases'].append({'text':text,'output':str(path),'sample_rate':sr,'samples':len(audio),'audio_seconds':len(audio)/sr,'seconds':elapsed,
                                    'rtf':elapsed/(len(audio)/sr),'rms':rms,'peak':peak,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'providers':session.get_providers(),'device':device})
        profile=session.end_profiling();events=json.loads(Path(profile).read_text(encoding='utf-8'));counts={}
        for event in events:
            provider=event.get('args',{}).get('provider')
            if provider:counts[provider]=counts.get(provider,0)+1
        result['provider_profile']={'path':profile,'kernel_event_counts':counts}
        if device=='cuda' and not counts.get('CUDAExecutionProvider'):raise RuntimeError('No actual CUDA speech kernel events were recorded')
    finally:
        if voices is not None:voices.close()
        if dll is not None:dll.close()
    return result
