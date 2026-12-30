"""Bounded native ComfyUI video/music jobs with actual media validation and receipts."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import time
import urllib.error

import av
import numpy as np
from PIL import Image
import psutil
from generate_image import ROOT, api, gpu_job_lock, recorded_process, sample, unload_llm
from memory_recovery import wait_before_loading,check_running_memory,paused_seconds
from music_conditioning import conditioning
from input_storage import image_path
from model_capabilities import require_supported,select_model

def node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}

def video_graph(prompt, seed, width, height, frames, image=None, selection=None):
    execution=(selection or {}).get('execution',{});tuning=(selection or {}).get('tuning',{})
    graph = {
        "1": node("CheckpointLoaderSimple", ckpt_name=execution.get('checkpoint','ltxv-2b-0.9.8-distilled-fp8.safetensors')),
        "2": node("CLIPLoader", clip_name=execution.get('text_encoder','t5xxl_fp8_e4m3fn.safetensors'), type="ltxv", device="default"),
        "3": node("CLIPTextEncode", clip=["2",0], text=prompt),
        "4": node("ConditioningZeroOut", conditioning=["3",0]),
        "5": node("LTXVConditioning", positive=["3",0], negative=["4",0], frame_rate=24.0),
        "6": node("EmptyLTXVLatentVideo", width=width, height=height, length=frames, batch_size=1),
        "7": node("KSamplerSelect", sampler_name=tuning.get('sampler','euler')),
        "8": node("ManualSigmas", sigmas="1.0, 0.9937, 0.9875, 0.9812, 0.9750, 0.9094, 0.7250, 0.4219, 0.0"),
        "9": node("SamplerCustom", model=["1",0], add_noise=True, noise_seed=seed, cfg=tuning.get('cfg',1.0),
                  positive=["5",0], negative=["5",1], sampler=["7",0], sigmas=["8",0], latent_image=["6",0]),
        "10": node("VAEDecodeTiled", samples=["9",0], vae=["1",2], tile_size=256, overlap=64, temporal_size=16, temporal_overlap=8),
        "11": node("CreateVideo", images=["10",0], fps=24.0),
        "12": node("SaveVideo", video=["11",0], filename_prefix="video/ltx-local", format="mp4", **{"format.codec":"h264"}),
    }
    if tuning.get('steps',8)!=8 or tuning.get('scheduler','native')!='native':
        graph['8']=node('BasicScheduler',model=['1',0],scheduler=tuning.get('scheduler','simple') if tuning.get('scheduler')!='native' else 'simple',steps=tuning.get('steps',8),denoise=1.0)
    if image:
        assert Path(image).name == image and image_path(image,ROOT).is_file()
        graph["13"] = node("LoadImage", image=image)
        graph["6"] = node("LTXVImgToVideo", positive=["5",0], negative=["5",1], image=["13",0], vae=["1",2],
                          width=width, height=height, length=frames, batch_size=1, strength=0.8)
        graph["9"]["inputs"].update(positive=["6",0], negative=["6",1], latent_image=["6",2])
    return graph

def music_graph(prompt, seed, seconds, planner=False, lyrics=None, vocal_language='en', selection=None):
    execution=(selection or {}).get('execution',{});tuning=(selection or {}).get('tuning',{})
    resolved=conditioning(prompt,lyrics,vocal_language)
    if resolved['mode']=='Vocals' and not planner:raise ValueError('Sung Music Requires The Installed Music Planner')
    graph = {
        "1": node("UNETLoader", unet_name=execution.get('checkpoint','acestep_v1.5_turbo.safetensors'), weight_dtype="default"),
        "2": node("CLIPLoader", clip_name=execution.get('text_encoder','qwen_0.6b_ace15.safetensors'), type="ace", device="default"),
        "3": node("VAELoader", vae_name=execution.get('vae','ace_1.5_vae.safetensors')),
        "4": node("TextEncodeAceStepAudio1.5", clip=["2",0], tags=resolved['effective_prompt'], lyrics="", seed=seed,
                  bpm=tuning.get('bpm',100), duration=float(seconds), timesignature="4", language="unknown", keyscale="C major",
                  generate_audio_codes=False, cfg_scale=2.0, temperature=0.85, top_p=0.9, top_k=0, min_p=0.0),
        "5": node("ConditioningZeroOut", conditioning=["4",0]),
        "6": node("EmptyAceStep1.5LatentAudio", seconds=float(seconds), batch_size=1),
        "7": node("ModelSamplingAuraFlow", model=["1",0], shift=3.0),
        "8": node("KSampler", model=["7",0], seed=seed, steps=tuning.get('steps',8), cfg=tuning.get('cfg',1.0), sampler_name=tuning.get('sampler','euler'), scheduler=tuning.get('scheduler','simple'),
                  positive=["4",0], negative=["5",0], latent_image=["6",0], denoise=1.0),
        "9": node("VAEDecodeAudio", samples=["8",0], vae=["3",0]),
        "10": node("SaveAudioAdvanced", audio=["9",0], filename_prefix="music/ace-local", format="flac"),
    }
    if planner:
        graph['2']=node('DualCLIPLoader',clip_name1=execution.get('text_encoder','qwen_0.6b_ace15.safetensors'),clip_name2=execution.get('planner','qwen_1.7b_ace15.safetensors'),type='ace',device='default')
        graph['4']['inputs'].update(generate_audio_codes=True,lyrics=resolved['effective_lyrics'],language=resolved['vocal_language'])
        graph['10']['inputs']['filename_prefix']='music/ace-planner'
    return graph

def inspect_media(path, modality, expected, evidence):
    result={"path":str(path), "bytes":path.stat().st_size, "sha256":hashlib.sha256(path.read_bytes()).hexdigest()}
    if modality == "video":
        with av.open(str(path)) as container:
            stream=container.streams.video[0]
            arrays=[frame.to_ndarray(format="rgb24") for frame in container.decode(video=0)]
            result.update(frame_count=len(arrays), width=stream.width, height=stream.height, fps=float(stream.average_rate))
        assert len(arrays)==expected["frames"] and (result["width"],result["height"])==(expected["width"],expected["height"])
        result["frame_pixel_std"]=[float(a.std()) for a in arrays]
        result["adjacent_frame_mean_absolute_difference"]=[float(np.abs(a.astype(np.float32)-b).mean()) for a,b in zip(arrays,arrays[1:])]
        assert min(result["frame_pixel_std"])>3 and max(result["adjacent_frame_mean_absolute_difference"])>0.25, "Blank or static video"
        selected=[arrays[0],arrays[len(arrays)//2],arrays[-1]]
        strip=Image.new("RGB",(result["width"]*3,result["height"]))
        for i,a in enumerate(selected):strip.paste(Image.fromarray(a),(i*result["width"],0))
        strip.save(evidence)
        result["contact_sheet"]=str(evidence)
        result["duration_seconds"]=len(arrays)/result["fps"]
    else:
        with av.open(str(path)) as container:
            stream=container.streams.audio[0]
            decoded=list(container.decode(audio=0))
            arrays=[frame.to_ndarray() for frame in decoded]
            audio=np.concatenate(arrays,axis=-1).astype(np.float32)
            if stream.format.name.startswith("s16"):audio/=32768
            elif stream.format.name.startswith("s32"):audio/=2147483648
            result.update(sample_rate=stream.rate, channels=len(stream.layout.channels), duration_seconds=sum(frame.samples for frame in decoded)/stream.rate,
                          rms=float(np.sqrt(np.mean(audio**2))), peak=float(np.abs(audio).max()), finite=bool(np.isfinite(audio).all()),
                          clipped_sample_fraction=float(np.mean(np.abs(audio)>=.99995)),dc_mean=float(audio.mean()))
        result["validation_passed"]=bool(result["finite"] and result["rms"]>0.001 and abs(result["duration_seconds"]-expected["seconds"])<1)
        result["quality_scope"]="Finite non-silent generated audio; no listening, musicality or style-adherence score."
    return result

def generate(modality, prompt, seed=42, width=384, height=256, frames=17, seconds=10, image=None, planner=False, lyrics=None, vocal_language='en',selection=None):
    assert 0<len(prompt)<=4000 and width%32==height%32==0 and 256<=width<=640 and 256<=height<=512
    assert frames in (17,25,33,49) and 10<=seconds<=30
    selection=select_model(modality,selection)
    if selection['adapter']!='comfy_'+modality:raise ValueError('Use a compatible '+modality+' model')
    require_supported(selection['adapter'])
    receipt={'files':selection['components']}
    if planner and (modality!='music' or not selection['execution'].get('planner')):raise ValueError('The selected music model has no installed planner')
    state=json.loads((ROOT/"logs/comfyui-process.json").read_text(encoding="utf-8-sig"))
    assert state.get("preset")=="advanced", "Use start-images.ps1 -Preset advanced"
    graph=video_graph(prompt,seed,width,height,frames,image,selection) if modality=="video" else music_graph(prompt,seed,seconds,planner,lyrics,vocal_language,selection)
    stamp=datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    directory=ROOT/f"benchmarks/raw/{modality}";directory.mkdir(parents=True,exist_ok=True)
    target=directory/f"{modality}-{stamp}.json"
    result={"started":datetime.datetime.now().astimezone().isoformat(),"workflow":graph,"samples":[],"outputs":[],"passed":False,
            "model_files":receipt["files"],"planner_enabled":planner,"preset":state,"receipt_path":str(target)}
    if selection:result['model_selection']=selection
    if modality=='music':result['conditioning']=conditioning(prompt,lyrics,vocal_language)
    if image:
        source=image_path(image,ROOT)
        result["input_image"]={"path":str(source),"sha256":hashlib.sha256(source.read_bytes()).hexdigest()}
    prompt_id=None
    with gpu_job_lock():
      try:
        process=recorded_process("comfyui");unload_llm()
        queue=api("/queue");assert not queue.get("queue_running") and not queue.get("queue_pending")
        api("/free",{"unload_models":True,"free_memory":True});time.sleep(1)
        result["preflight_free_ram_bytes"]=psutil.virtual_memory().available
        result['preflight_wait_seconds']=wait_before_loading()
        start=time.perf_counter()
        try:response=api("/prompt",{"prompt":graph,"client_id":"local-ai-advanced"})
        except urllib.error.HTTPError as exc:
            result["validation_response"]=exc.read().decode();raise
        prompt_id=response["prompt_id"];result["prompt_id"]=prompt_id
        low=0
        while True:
            item=sample(process);result["samples"].append(item)
            low=check_running_memory(item['free_ram_bytes'],prompt_id,low)
            history=api("/history/"+prompt_id).get(prompt_id)
            if history:
                result["history"]=history
                assert history.get("status",{}).get("status_str")=="success",json.dumps(history.get("status"))
                break
            if time.perf_counter()-start-paused_seconds(prompt_id)>600:raise TimeoutError("Advanced job exceeded 600 active seconds")
            time.sleep(0.5)
        result["wall_seconds_including_polling"]=time.perf_counter()-start
        result['memory_pause_seconds']=paused_seconds(prompt_id)
        for output in history["outputs"].values():
            for values in output.values():
                if not isinstance(values,list):continue
                for info in values:
                    if not isinstance(info,dict) or info.get("type")!="output" or "filename" not in info:continue
                    path=(ROOT/"outputs"/info.get("subfolder","")/info["filename"]).resolve()
                    assert path.is_relative_to((ROOT/"outputs"/modality).resolve())
                    if path.suffix.lower() not in (".mp4",".flac"):continue
                    result["outputs"].append(inspect_media(path,modality,locals(),directory/f"contact-{stamp}.png"))
        assert result["outputs"],"No generated media file found"
        assert all(item.get("validation_passed",True) for item in result["outputs"]),"Generated media failed saved finite/duration/non-silence checks"
        result["passed"]=True
      except Exception as exc:
        result["error"]=str(exc)
        if prompt_id:
            try:api("/interrupt",{"prompt_id":prompt_id})
            except Exception as cancel:result["cancel_error"]=str(cancel)
        raise
      finally:
        result["finished"]=datetime.datetime.now().astimezone().isoformat()
        target.write_text(json.dumps(result,indent=2),encoding="utf-8")
    return result

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("modality",choices=["video","music"])
    p.add_argument("--prompt",required=True);p.add_argument("--seed",type=int,default=42)
    p.add_argument("--width",type=int,default=384);p.add_argument("--height",type=int,default=256)
    p.add_argument("--frames",type=int,default=17);p.add_argument("--seconds",type=int,default=10);p.add_argument("--image")
    p.add_argument('--planner',action='store_true')
    result=generate(**vars(p.parse_args()))
    print(json.dumps({key:result[key] for key in ("passed","outputs","wall_seconds_including_polling","receipt_path")},indent=2))
