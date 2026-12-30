"""Guarded native ComfyUI geometry/upscale jobs; no new dependencies."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import struct
import time
import urllib.error

import numpy as np
from PIL import Image
import psutil
from generate_image import ROOT,api,gpu_job_lock,recorded_process,sample,unload_llm
from memory_recovery import wait_before_loading,check_running_memory,paused_seconds
from model_capabilities import require_supported,select_model

def node(kind,**inputs):return {'class_type':kind,'inputs':inputs}

def graph_for(kind,image,seed,octree,algorithm='surface net',selection=None):
    execution=(selection or {}).get('execution',{});tuning=(selection or {}).get('tuning',{})
    if kind=='upscaler':
        return {'1':node('LoadImage',image=image),'2':node('UpscaleModelLoader',model_name=execution.get('checkpoint','RealESRGAN_x2plus.pth')),
                '3':node('ImageUpscaleWithModel',upscale_model=['2',0],image=['1',0]),'4':node('SaveImage',images=['3',0],filename_prefix='upscaled/realesrgan2x')}
    return {'1':node('ImageOnlyCheckpointLoader',ckpt_name=execution.get('checkpoint','hunyuan3d-mini-turbo-fp16.safetensors')),
            '2':node('LoadImage',image=image),'3':node('CLIPVisionEncode',clip_vision=['1',1],image=['2',0],crop='none'),
            '4':node('Hunyuan3Dv2Conditioning',clip_vision_output=['3',0]),'5':node('FluxGuidance',conditioning=['4',0],guidance=tuning.get('guidance',6.0)),
            '6':node('EmptyLatentHunyuan3Dv2',resolution=3072,batch_size=1),
            '7':node('KSampler',model=['1',0],positive=['5',0],negative=['4',1],latent_image=['6',0],seed=seed,steps=tuning.get('steps',8),cfg=tuning.get('cfg',1.0),sampler_name='euler',scheduler='simple',denoise=1.0),
            '8':node('VAEDecodeHunyuan3D',samples=['7',0],vae=['1',2],num_chunks=4000,octree_resolution=octree),
            '9':node('VoxelToMesh',voxel=['8',0],algorithm=algorithm,threshold=.6),
            '10':node('SaveGLB',mesh=['9',0],filename_prefix='3d/hunyuan-mini'+('-basic' if algorithm=='basic' else ''))}

def parse_glb(path):
    raw=path.read_bytes();magic,version,length=struct.unpack_from('<4sII',raw)
    assert magic==b'glTF' and version==2 and length==len(raw)
    at=12;doc=None;binary=None
    while at<len(raw):
        size,kind=struct.unpack_from('<II',raw,at);payload=raw[at+8:at+8+size];assert len(payload)==size
        if kind==0x4e4f534a:doc=json.loads(payload)
        if kind==0x004e4942:binary=payload
        at+=8+size
    assert at==len(raw) and doc and binary
    assert not any('uri' in b for b in doc.get('buffers',[])), 'Unexpected external buffer'
    primitive=doc['meshes'][0]['primitives'][0];assert primitive.get('mode',4)==4
    def array(index):
        a=doc['accessors'][index];view=doc['bufferViews'][a['bufferView']]
        dtype={5126:'<f4',5125:'<u4',5123:'<u2',5121:'u1'}[a['componentType']]
        columns={'SCALAR':1,'VEC3':3}[a['type']];assert not view.get('byteStride')
        offset=view.get('byteOffset',0)+a.get('byteOffset',0)
        return np.frombuffer(binary,dtype=dtype,count=a['count']*columns,offset=offset).reshape(-1,columns)
    vertices=array(primitive['attributes']['POSITION']);faces=array(primitive['indices']).reshape(-1,3)
    assert len(vertices)>20 and len(faces)>20 and np.isfinite(vertices).all()
    assert faces.min()>=0 and faces.max()<len(vertices) and np.all(np.ptp(vertices,axis=0)>.01)
    preview=path.with_suffix('.preview.npz');np.savez_compressed(preview,vertices=vertices,faces=faces)
    return {'vertices':len(vertices),'triangles':len(faces),'bounds_min':vertices.min(axis=0).tolist(),'bounds_max':vertices.max(axis=0).tolist(),
            'finite':True,'index_bounds_valid':True,'geometry_arrays':str(preview),'textured':bool(doc.get('textures'))}

def run(kind,image,seed=42,octree=128,algorithm='surface net',selection=None):
    assert Path(image).name==image
    from input_storage import image_path
    source=image_path(image,ROOT);assert source.is_file()
    selection=select_model('upscale' if kind=='upscaler' else kind,selection)
    if selection['adapter']!=('comfy_3d' if kind=='3d' else 'comfy_upscale'):raise ValueError('Use a compatible '+kind+' model')
    require_supported(selection['adapter'])
    receipt={'files':selection['components']}
    state=json.loads((ROOT/'logs/comfyui-process.json').read_text(encoding='utf-8-sig'));assert state['preset']=='advanced'
    assert algorithm in ('basic','surface net')
    graph=graph_for(kind,image,seed,octree,algorithm,selection)
    stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f');directory=ROOT/f'benchmarks/raw/{kind}';directory.mkdir(exist_ok=True,parents=True)
    target=directory/(kind+'-'+stamp+'.json')
    result={'started':datetime.datetime.now().astimezone().isoformat(),'kind':kind,'workflow':graph,'model_files':receipt['files'],
            'input':{'path':str(source),'sha256':hashlib.sha256(source.read_bytes()).hexdigest()},'passed':False,'samples':[],'outputs':[],'receipt_path':str(target)}
    if selection:result['model_selection']=selection
    prompt_id=None
    with gpu_job_lock():
      try:
        process=recorded_process('comfyui');unload_llm();queue=api('/queue');assert not queue.get('queue_running') and not queue.get('queue_pending')
        api('/free',{'unload_models':True,'free_memory':True});time.sleep(1)
        result['preflight_ram_bytes']=psutil.virtual_memory().available
        result['preflight_wait_seconds']=wait_before_loading()
        start=time.perf_counter()
        try:response=api('/prompt',{'prompt':graph,'client_id':'local-ai-extra'})
        except urllib.error.HTTPError as exc:result['validation_response']=exc.read().decode();raise
        prompt_id=response['prompt_id'];result['prompt_id']=prompt_id;low=0
        while True:
            item=sample(process);result['samples'].append(item);low=check_running_memory(item['free_ram_bytes'],prompt_id,low)
            history=api('/history/'+prompt_id).get(prompt_id)
            if history:
                result['history']=history;assert history.get('status',{}).get('status_str')=='success',json.dumps(history.get('status'));break
            if time.perf_counter()-start-paused_seconds(prompt_id)>600:raise TimeoutError('Extra model job exceeded 600 active seconds')
            time.sleep(.5)
        result['wall_seconds_including_polling']=time.perf_counter()-start
        result['memory_pause_seconds']=paused_seconds(prompt_id)
        for output in history['outputs'].values():
            for values in output.values():
                if not isinstance(values,list):continue
                for info in values:
                    if not isinstance(info,dict) or info.get('type')!='output' or 'filename' not in info:continue
                    path=(ROOT/'outputs'/info.get('subfolder','')/info['filename']).resolve()
                    assert path.is_relative_to((ROOT/'outputs'/('3d' if kind=='3d' else 'upscaled')).resolve())
                    if path.suffix.lower() not in ('.png','.glb'):continue
                    record={'path':str(path),'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
                    if kind=='3d':record.update(parse_glb(path))
                    else:
                        scale=selection['execution']['scale'] if selection else 2
                        with Image.open(source) as im:expected=tuple(v*scale for v in im.size)
                        with Image.open(path) as im:
                            pixels=np.asarray(im.convert('RGB'));assert im.size==expected and pixels.std()>3
                            record.update(width=im.width,height=im.height,pixel_std=float(pixels.std()))
                    result['outputs'].append(record)
        assert result['outputs'];result['passed']=True
      except Exception as exc:
        result['error']=str(exc)
        if prompt_id:
            try:api('/interrupt',{'prompt_id':prompt_id})
            except Exception as cancel:result['cancel_error']=str(cancel)
        raise
      finally:
        result['finished']=datetime.datetime.now().astimezone().isoformat()
        result['limitations']=['Sampled telemetry can miss peaks.','Valid geometry/image is not an expert visual-quality score.','3D uses one image, no texture model or remeshing.']
        target.write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('kind',choices=['3d','upscaler']);p.add_argument('--image',required=True);p.add_argument('--seed',type=int,default=42);p.add_argument('--octree',type=int,choices=[64,128,192,256],default=128);p.add_argument('--algorithm',choices=['basic','surface net'],default='surface net')
    result=run(**vars(p.parse_args()));print(json.dumps({k:result[k] for k in ('passed','outputs','receipt_path','wall_seconds_including_polling')},indent=2))
