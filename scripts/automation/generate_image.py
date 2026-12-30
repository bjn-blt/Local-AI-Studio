"""One bounded, local SDXL-Lightning job with resource and output evidence."""
import argparse
import contextlib
import ctypes
from ctypes import wintypes
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import urllib.request

import numpy as np
from PIL import Image
import psutil
from input_storage import image_path
from gpu_support import require_comfy_cuda,query_nvidia
from memory_recovery import wait_before_loading,check_running_memory,paused_seconds

from platform_runtime import ROOT,is_legacy_workstation
BASE = "http://127.0.0.1:8188"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def api(path, body=None, base=BASE, timeout=15):
    if path=='/prompt':require_comfy_cuda(api('/system_stats'))
    if path=='/prompt' and body and os.environ.get('C_AI_QUEUE_JOB_ID'):
        body={**body,'client_id':'queue-'+os.environ['C_AI_QUEUE_JOB_ID']}
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(base+path, data=data, headers={"Content-Type":"application/json"})
    with HTTP.open(req, timeout=timeout) as response:
        raw = response.read()
        return json.loads(raw) if raw else {}

def gpu_job_lock():
    from platform_runtime import gpu_lock
    return gpu_lock(root=ROOT)

def recorded_process(name):
    state_path = ROOT / f"logs/{name}-process.json"
    state = json.loads(state_path.read_text(encoding="utf-8-sig"))
    process = psutil.Process(state["pid"])
    expected_time = datetime.datetime.fromisoformat(state["started"].replace("Z","+00:00")).timestamp()
    assert Path(process.exe()).resolve() == Path(state["executable"]).resolve(), "Process executable changed"
    assert abs(process.create_time()-expected_time)<0.1, "Process identity changed"
    return process

def unload_llm():
    try: recorded_process("ollama")
    except (FileNotFoundError,psutil.NoSuchProcess): return
    for model in api("/api/ps",base="http://127.0.0.1:11434").get("models",[]):
        api("/api/generate",{"model":model["name"],"keep_alive":0},base="http://127.0.0.1:11434",timeout=30)

def workflow(prompt, width, height, seed, label, input_image=None, denoise=1.0, mask_image=None, selection=None):
    execution=(selection or {}).get('execution',{});tuning=(selection or {}).get('tuning',{})
    nodes = {
      "1":{"class_type":"CheckpointLoaderSimple","inputs":{"ckpt_name":execution.get('checkpoint','sdxl_lightning_4step.safetensors')}},
      "2":{"class_type":"CLIPTextEncode","inputs":{"text":prompt,"clip":["1",1]}},
      "3":{"class_type":"CLIPTextEncode","inputs":{"text":tuning.get('negative_prompt',''),"clip":["1",1]}},
      "4":{"class_type":"EmptyLatentImage","inputs":{"width":width,"height":height,"batch_size":1}},
      "5":{"class_type":"KSampler","inputs":{"model":["1",0],"positive":["2",0],"negative":["3",0],"latent_image":["4",0],"seed":seed,"steps":tuning.get('steps',4),"cfg":tuning.get('cfg',1.0),"sampler_name":tuning.get('sampler','euler'),"scheduler":tuning.get('scheduler','sgm_uniform'),"denoise":denoise}},
      "6":{"class_type":"VAEDecodeTiled","inputs":{"samples":["5",0],"vae":["1",2],"tile_size":512,"overlap":64,"temporal_size":64,"temporal_overlap":8}},
      "7":{"class_type":"SaveImage","inputs":{"images":["6",0],"filename_prefix":f"workstation_{label}"}}
    }
    if input_image:
        nodes["8"]={"class_type":"LoadImage","inputs":{"image":input_image}}
        nodes["9"]={"class_type":"VAEEncode","inputs":{"pixels":["8",0],"vae":["1",2]}}
        nodes["5"]["inputs"]["latent_image"]=["9",0]
        del nodes["4"]
        if mask_image:
            nodes["10"]={"class_type":"LoadImage","inputs":{"image":mask_image}}
            nodes["11"]={"class_type":"ImageToMask","inputs":{"image":["10",0],"channel":"red"}}
            nodes["9"]={"class_type":"VAEEncodeForInpaint","inputs":{"pixels":["8",0],"vae":["1",2],"mask":["11",0],"grow_mask_by":8}}
            nodes["12"]={"class_type":"ImageCompositeMasked","inputs":{"destination":["8",0],"source":["6",0],"x":0,"y":0,"resize_source":False,"mask":["11",0]}}
            nodes["7"]["inputs"]["images"]=["12",0]
    return nodes

def sample(process):
    memory=process.memory_info()
    item={"time":time.time(),"free_ram_bytes":psutil.virtual_memory().available,
          "process_rss_bytes":memory.rss,"process_peak_working_set_bytes":getattr(memory,"peak_wset",None)}
    try:
        item["gpu_csv"]=query_nvidia('memory.used,memory.free,utilization.gpu,temperature.gpu',timeout=4)
    except Exception as exc: item["telemetry_error"]=str(exc)
    return item

def generate(prompt,width=768,height=768,seed=42,label="image",input_image=None,denoise=1.0,mask_image=None,selection=None):
    if selection is None and not is_legacy_workstation():
        from model_capabilities import select_model
        selection=select_model('image')
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}",label), "Invalid output label"
    assert width%64==height%64==0 and 512<=width<=1024 and 512<=height<=1024
    assert len(prompt)<=4000 and 0.1<=denoise<=1
    if input_image:
        assert Path(input_image).name==input_image, "Input must be an uploaded image filename"
        assert image_path(input_image,ROOT).is_file()
    if mask_image:
        assert input_image and Path(mask_image).name==mask_image
        for filename in (input_image,mask_image):
            with Image.open(image_path(filename,ROOT)) as source:assert source.size==(width,height),"Source/mask dimensions must match requested output"
    if selection:
        from model_registry import verify_selection
        selection=verify_selection(selection)
        if selection['adapter']!='comfy_image':raise ValueError('Use a compatible image model')
        receipt={'revision':selection['manifest_sha256'],'sha256':selection['components'][0]['sha256']}
    else:
        receipt=json.loads((ROOT/"reports/sdxl-lightning-install.json").read_text(encoding='utf-8'))
        assert receipt["sha256_verified"] and Path(receipt["path"]).stat().st_size==receipt["bytes"]
    stamp=datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    graph=workflow(prompt,width,height,seed,label,input_image,denoise,mask_image,selection)
    outdir=ROOT/"benchmarks/raw/images"
    outdir.mkdir(parents=True,exist_ok=True)
    result={"started_at":datetime.datetime.now().astimezone().isoformat(),"model_revision":receipt["revision"],
            "model_sha256":receipt["sha256"],"workflow":graph,"samples":[],"outputs":[],"passed":False}
    if selection:result['model_selection']=selection
    if input_image:
        result['inputs']=[{'path':str(image_path(filename,ROOT)),'sha256':hashlib.sha256((image_path(filename,ROOT)).read_bytes()).hexdigest()} for filename in (input_image,mask_image) if filename]
    prompt_id=None
    with gpu_job_lock():
      try:
        process=recorded_process("comfyui")
        unload_llm()
        queue=api("/queue")
        assert not queue.get("queue_running") and not queue.get("queue_pending"), "Other ComfyUI work is queued/running"
        result["preflight_free_ram_bytes"]=psutil.virtual_memory().available
        if result["preflight_free_ram_bytes"]<2*1024**3:
            api("/free",{"unload_models":True,"free_memory":True})
            time.sleep(1)
            result["preflight_released_cache"]=True
        result['preflight_wait_seconds']=wait_before_loading()
        start=time.perf_counter()
        response=api("/prompt",{"prompt":graph,"client_id":"local-ai-workstation"})
        prompt_id=response["prompt_id"]
        result["prompt_id"]=prompt_id
        result["queue_response"]=response
        low_samples=0
        while True:
            item=sample(process)
            result["samples"].append(item)
            low_samples=check_running_memory(item['free_ram_bytes'],prompt_id,low_samples)
            history=api("/history/"+prompt_id).get(prompt_id)
            if history:
                result["history"]=history
                if history.get("status",{}).get("status_str")!="success":
                    raise RuntimeError("ComfyUI execution failed: "+json.dumps(history.get("status")))
                break
            if time.perf_counter()-start-paused_seconds(prompt_id)>600: raise TimeoutError("Image job exceeded 600 active seconds")
            time.sleep(0.5)
        result["wall_seconds_including_polling"]=time.perf_counter()-start
        result['memory_pause_seconds']=paused_seconds(prompt_id)
        for output in history["outputs"].values():
            for info in output.get("images",[]):
                assert info["type"]=="output"
                path=(ROOT/"outputs/images"/info.get("subfolder","")/info["filename"]).resolve()
                assert path.is_relative_to((ROOT/"outputs/images").resolve())
                with Image.open(path) as image:
                    image.load()
                    assert image.size==(width,height)
                    pixels=np.asarray(image.convert("RGB"),dtype=np.float32)
                    standard_deviation=float(pixels.std())
                    assert standard_deviation>5, "Blank/nearly constant image"
                    result["outputs"].append({"path":str(path),"width":image.width,"height":image.height,
                        "bytes":path.stat().st_size,"pixel_std":standard_deviation,"sha256":hashlib.sha256(path.read_bytes()).hexdigest()})
        assert result["outputs"], "No image file produced"
        if mask_image:
            original=np.asarray(Image.open(image_path(input_image,ROOT)).convert('RGB'),dtype=np.int16)
            mask=np.asarray(Image.open(image_path(mask_image,ROOT)).convert('L'))>127
            assert mask.any() and (~mask).any(),'Mask must contain edited and preserved pixels'
            edited=np.asarray(Image.open(result['outputs'][0]['path']).convert('RGB'),dtype=np.int16)
            difference=np.abs(edited-original)
            result['mask_validation']={'outside_mask_max_channel_change':int(difference[~mask].max()),'inside_mask_mean_absolute_channel_change':float(difference[mask].mean()),'mask_pixel_count':int(mask.sum())}
            assert result['mask_validation']['outside_mask_max_channel_change']==0,'Unmasked pixels changed'
            assert result['mask_validation']['inside_mask_mean_absolute_channel_change']>1,'No meaningful masked edit'
        result["passed"]=True
      except Exception as exc:
        result["error"]=str(exc)
        if prompt_id:
            try: api("/interrupt",{"prompt_id":prompt_id})
            except Exception as cancel_error: result["cancel_error"]=str(cancel_error)
        raise
      finally:
        result["finished_at"]=datetime.datetime.now().astimezone().isoformat()
        result["limitations"]=["Wall time includes queue/polling overhead; raw history timestamps retained.",
            "Sampling can miss VRAM/RAM spikes; process peak is since this ComfyUI process started.",
            "A valid nonblank image is not a quality score; visual inspection is required."]
        result["receipt_path"]=str(outdir/f"{label}-{stamp}.json")
        Path(result["receipt_path"]).write_text(json.dumps(result,indent=2),encoding="utf-8")
    return result

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--prompt",required=True)
    parser.add_argument("--width",type=int,default=768)
    parser.add_argument("--height",type=int,default=768)
    parser.add_argument("--seed",type=int,default=42)
    parser.add_argument("--label",default="image")
    parser.add_argument("--input-image")
    parser.add_argument("--mask-image")
    parser.add_argument("--denoise",type=float,default=1.0)
    args=parser.parse_args()
    result=generate(args.prompt,args.width,args.height,args.seed,args.label,args.input_image,args.denoise,args.mask_image)
    print(json.dumps({k:result[k] for k in ("passed","outputs","wall_seconds_including_polling","receipt_path")},indent=2))
