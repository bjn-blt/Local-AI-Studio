"""Opaque, streamed local SDXL/GGUF imports; no executable/plugin uploads.

Only architecture-aware data imports are supported. Other model families use
reviewed compatible manifests and their required component sets; filenames do
not make arbitrary weights interchangeable.
"""
import contextlib
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import struct
import threading
import time
import uuid

from atomic_json import save_json
from model_registry import REGISTRY,IDENTIFIER,fingerprint

TOKEN=re.compile(r'^[a-f0-9]{32}$')
LIMIT=10_000_000_000


def digest(path):
    value=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024**2),b''):value.update(block)
    return value.hexdigest()


def inspect_sdxl(path):
    size=Path(path).stat().st_size
    with Path(path).open('rb') as stream:
        first=stream.read(8)
        if len(first)!=8:raise ValueError('Use a complete SDXL safetensors checkpoint')
        length=struct.unpack('<Q',first)[0]
        if not 2<=length<=32*1024**2 or length+8>size:raise ValueError('Invalid safetensors header')
        header=json.loads(stream.read(length).decode('utf-8'))
    if not isinstance(header,dict):raise ValueError('Invalid safetensors tensor map')
    expected={
      'conditioner.embedders.0.transformer.text_model.embeddings.token_embedding.weight':[49408,768],
      'conditioner.embedders.1.model.token_embedding.weight':[49408,1280],
      'first_stage_model.decoder.conv_out.weight':[3,128,3,3],
      'model.diffusion_model.input_blocks.0.0.weight':[320,4,3,3],
    }
    for name,shape in expected.items():
        if not isinstance(header.get(name),dict) or header[name].get('shape')!=shape:raise ValueError('This is not a supported complete four-channel SDXL checkpoint')
    ranges=[];data_size=size-length-8
    widths={'F64':8,'F32':4,'F16':2,'BF16':2,'I64':8,'I32':4,'I16':2,'I8':1,'U8':1,'BOOL':1,'F8_E4M3':1,'F8_E5M2':1}
    for name,tensor in header.items():
        if name=='__metadata__':continue
        if not isinstance(tensor,dict) or tensor.get('dtype') not in widths:raise ValueError('Unsupported safetensors data type')
        shape=tensor.get('shape');offsets=tensor.get('data_offsets')
        if not isinstance(shape,list) or len(shape)>8 or any(type(n) is not int or n<0 for n in shape):raise ValueError('Invalid tensor shape')
        if not isinstance(offsets,list) or len(offsets)!=2 or any(type(n) is not int for n in offsets):raise ValueError('Invalid tensor offsets')
        start,end=offsets
        if not 0<=start<=end<=data_size or end-start!=math.prod(shape)*widths[tensor['dtype']]:raise ValueError('Tensor data exceeds its validated file')
        ranges.append((start,end))
    at=0
    for start,end in sorted(ranges):
        if start!=at:raise ValueError('Safetensors data overlaps or has gaps')
        at=end
    if at!=data_size:raise ValueError('Unexpected safetensors trailing data')
    return {'format':'safetensors','architecture':'sdxl','tensor_count':len(ranges)}


def inspect_gguf(path):
    """Validate descriptors and their actual payload spans without loading weights.

    Reuse the bounded metadata reader so import and exploration agree about
    storage bounds. Import is stricter: unknown GGML encodings need a reviewed
    adapter rather than a claim that unvalidated payload bytes are compatible.
    """
    from model_graph import _gguf,GGML

    path=Path(path);before=path.stat()
    parsed=_gguf(path,before.st_size);rows=parsed['rows'];config=parsed['configuration']
    architecture=config.get('general.architecture')
    if architecture not in ('qwen35','qwen3','qwen2','llama','gemma','gemma2','gemma3','phi3','phi2','mistral'):
        raise ValueError('This GGUF architecture needs a dedicated reviewed adapter')
    if not 10<=len(rows)<=50000:raise ValueError('Unsupported GGUF model size')
    alignment=config.get('general.alignment',32);parameters=0
    for row in rows:
        shape=row['shape'];layout=GGML.get(row['ggml_type'])
        if any(not 0<n<=1_000_000 for n in shape):raise ValueError('Unsupported GGUF tensor shape')
        if layout is None or row['bytes'] is None:
            raise ValueError('This GGUF tensor encoding needs a dedicated reviewed adapter')
        if shape[0]%layout[1] or row['storage_offset']%alignment:
            raise ValueError('Invalid GGUF tensor alignment')
        parameters+=row['parameters']
    if parameters>6_000_000_000:raise ValueError('This local import preset supports at most 6B stored parameters')
    after=path.stat()
    if (after.st_size,after.st_mtime_ns,after.st_ctime_ns)!=(before.st_size,before.st_mtime_ns,before.st_ctime_ns):
        raise ValueError('The GGUF model changed during validation')
    return {'format':'gguf','architecture':architecture,'tensor_count':len(rows),'stored_parameters':parameters,'vision':False}


class ModelImports:
    def __init__(self,registry=REGISTRY):
        self.registry=registry;self.root=registry.root;self.lock=threading.RLock()

    def state_path(self,identifier):
        if not isinstance(identifier,str) or not TOKEN.fullmatch(identifier):raise ValueError('Invalid model import session')
        path=self.root/'state/models/imports'/(identifier+'.json')
        if path.resolve()!=path.absolute():raise ValueError('Model import state folder changed')
        return path

    def directory(self,identifier):
        self.state_path(identifier)
        path=self.root/'cache/model-imports'/identifier
        if path.resolve()!=path.absolute() or not path.is_relative_to(self.root/'cache/model-imports'):raise ValueError('Model import folder changed')
        return path

    def session(self,identifier,*,allow_expired=False):
        path=self.state_path(identifier)
        if not path.is_file() or path.stat().st_size>16384:raise ValueError('Model import session is unavailable')
        value=json.loads(path.read_text(encoding='utf-8'))
        if value.get('status')!='prepared' or not allow_expired and time.time()-value['created']>86400:raise ValueError('Start a new model import session')
        return value

    def prepare_import(self,template_id):
        if shutil.disk_usage(str(self.root)).free<75*1024**3:raise ValueError('Keep at least75GiB free on the project drive')
        _,models,_=self.registry.manifests()
        if template_id not in models:raise ValueError('Unknown model template')
        template=models[template_id]
        if template['adapter']=='comfy_image' and template['architecture']=='sdxl':role='checkpoint';extension='.safetensors'
        elif template['adapter']=='ollama' and 'text' in template['kinds']:role='model';extension='.gguf'
        else:raise ValueError('This architecture requires a reviewed compatible-component manifest')
        identifier=uuid.uuid4().hex
        value={'id':identifier,'template_id':template_id,'template_sha256':fingerprint(template),'role':role,'extension':extension,
               'created':time.time(),'status':'prepared','file':None}
        save_json(self.state_path(identifier),value)
        return {'id':identifier,'template_id':template_id,'roles':[{'role':role,'extensions':[extension],'required':True}],
                'max_file_bytes':LIMIT,'note':'Compatible local weights only. Model architecture and output quality require review.'}

    def receive_import(self,identifier,role,name,length,stream):
        with self.lock:
            selected=self.session(identifier)
            if role!=selected['role'] or Path(str(name)).suffix.lower()!=selected['extension']:raise ValueError('Choose the required compatible model file')
            if selected['file']:raise ValueError('This session already has a model file')
            if type(length) is not int or not 32<=length<=LIMIT:raise ValueError('A model file must be between32bytes and10GB')
            if shutil.disk_usage(str(self.root)).free-length<75*1024**3:raise ValueError('Keep at least75GiB free on the project drive')
            directory=self.directory(identifier);directory.mkdir(parents=True,exist_ok=True)
            path=directory/(role+selected['extension']);temporary=directory/(uuid.uuid4().hex+'.tmp')
            remaining=length;sha=hashlib.sha256()
            try:
                with temporary.open('xb') as output:
                    while remaining:
                        block=stream.read(min(1024**2,remaining))
                        if not block:raise ValueError('The model upload was interrupted')
                        output.write(block);sha.update(block);remaining-=len(block)
                inspection=inspect_sdxl(temporary) if selected['extension']=='.safetensors' else inspect_gguf(temporary)
                if self.directory(identifier)!=directory:raise ValueError('Model import folder changed')
                temporary.rename(path)
                selected['file']={'role':role,'path':path.relative_to(self.root).as_posix(),'bytes':length,'sha256':sha.hexdigest(),'inspection':inspection}
                save_json(self.state_path(identifier),selected)
            except BaseException:
                with contextlib.suppress(OSError,ValueError):
                    if self.directory(identifier)==directory and temporary.is_file() and temporary.stat().st_size==length-remaining and digest(temporary)==sha.hexdigest():temporary.unlink()
                raise
            return {key:selected['file'][key] for key in ('role','bytes','sha256','inspection')}

    def commit_import(self,identifier,metadata,*,register_ollama=None):
        with self.lock:
            selected=self.session(identifier)
            if not isinstance(metadata,dict) or set(metadata)-{'id','name','license','description'}:raise ValueError('Only model identity and license text may be supplied')
            if not IDENTIFIER.fullmatch(metadata.get('id','')) or not isinstance(metadata.get('name'),str) or not 1<=len(metadata['name'])<=150:
                raise ValueError('Choose a readable model name and a unique lowercase ID')
            if not isinstance(metadata.get('license'),str) or not 1<=len(metadata['license'])<=1000:raise ValueError('Record the model license before importing')
            if not isinstance(metadata.get('description',''),str) or len(metadata.get('description',''))>2000:raise ValueError('Model description is too long')
            _,models,state=self.registry.manifests()
            if metadata['id'] in models:raise ValueError('This model ID already exists')
            template=models[selected['template_id']]
            if fingerprint(template)!=selected['template_sha256']:raise ValueError('Model template changed. Start a new import.')
            uploaded=selected.get('file')
            if not uploaded:raise ValueError('Upload compatible weights first')
            source=self.root/uploaded['path']
            if source.parent!=self.directory(identifier) or source.stat().st_size!=uploaded['bytes'] or digest(source)!=uploaded['sha256']:
                raise ValueError('The uploaded model changed')
            folder='models/image/checkpoints' if selected['extension']=='.safetensors' else 'models/llm/imports'
            target=self.registry.local_path(folder+'/'+metadata['id']+'-'+identifier[:8]+selected['extension'])
            target.parent.mkdir(parents=True,exist_ok=True)
            if target.exists():raise ValueError('The imported model filename already exists')
            if selected['extension']=='.gguf' and register_ollama is None:raise ValueError('The owned local Ollama registration adapter is unavailable')
            source.rename(target)
            selected['status']='committing';selected['committed_path']=target.relative_to(self.root).as_posix();save_json(self.state_path(identifier),selected)
            item=copy.deepcopy(template)
            item.update(id=metadata['id'],name=metadata['name'],license=metadata['license'],description=metadata.get('description') or template.get('description',''),
                enabled=True,inference_tested=False,quality_note='User-imported compatible weights; inference and quality are unverified.',
                provenance={'source':'Local user upload','sha256':uploaded['sha256'],'template_id':selected['template_id']})
            component={key:uploaded[key] for key in ('role','bytes','sha256')};component['path']=target.relative_to(self.root).as_posix()
            if selected['extension']=='.safetensors':
                item['execution']={'checkpoint':target.name};item['components']=[component]
                saved=self.registry.import_manifest(selected['template_id'],{key:item[key] for key in ('id','name','license','description','provenance','execution','components')})
            else:
                # The callback is trusted project code, never supplied by HTTP.
                # It can only register this already hash-verified local GGUF.
                registered=register_ollama(target,uploaded['inspection'],metadata)
                item['architecture']='gguf-'+uploaded['inspection']['architecture'];item['execution']=registered['execution']
                item['components']=registered['components'];item['kinds']=['text']
                self.registry.validate_manifest(item)
                for entry in item['components']:
                    path=self.registry.local_path(entry['path'])
                    if not path.is_file() or path.stat().st_size!=entry['bytes'] or digest(path)!=entry['sha256']:raise ValueError('Registered model components failed verification')
                with self.registry.lock:
                    _,current,state=self.registry.manifests()
                    if item['id'] in current:raise ValueError('This model ID already exists')
                    state['imported'].append(item);save_json(self.registry.state_path,state)
                saved=item
            selected['status']='committed';selected['model_id']=saved['id'];save_json(self.state_path(identifier),selected)
            return saved

    def release_import(self,identifier):
        with self.lock:
            selected=self.session(identifier,allow_expired=True);directory=self.directory(identifier)
            uploaded=selected.get('file')
            if uploaded:
                path=self.root/uploaded['path']
                if path.parent!=directory or path.resolve().parent!=directory.resolve():raise ValueError('Model import folder changed')
                if path.exists():
                    if path.is_symlink() or path.stat().st_size!=uploaded['bytes'] or digest(path)!=uploaded['sha256']:
                        raise ValueError('Changed model data was retained for safety')
                    path.unlink()
            with contextlib.suppress(OSError):directory.rmdir()
            selected['status']='released';save_json(self.state_path(identifier),selected)
        return {'released':True}


IMPORTS=ModelImports()
def prepare_import(template_id):return IMPORTS.prepare_import(template_id)
def receive_import(identifier,role,name,length,stream):return IMPORTS.receive_import(identifier,role,name,length,stream)
def commit_import(identifier,metadata,*,register_ollama=None):return IMPORTS.commit_import(identifier,metadata,register_ollama=register_ollama)
def release_import(identifier):return IMPORTS.release_import(identifier)
