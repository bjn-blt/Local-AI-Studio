"""Data-only model manifests and fixed-adapter selections for the local Studio.

Manifests describe compatible weights, not Python plugins. They cannot select a
command, module, URL at execution time, arbitrary node graph or global setting.
Enable/disable state never deletes weights; captured jobs retain their model ID,
manifest fingerprint and effective inference tuning.
"""
import copy
import hashlib
import json
import math
from pathlib import Path, PureWindowsPath
import re
import threading

from atomic_json import save_json

from platform_runtime import ROOT
IDENTIFIER=re.compile(r'^[a-z0-9][a-z0-9-]{1,79}$')
SHA256=re.compile(r'^[a-f0-9]{64}$')
OLLAMA_NAME=re.compile(r'^[a-z0-9][a-z0-9._/-]{0,95}(?::[a-z0-9._-]{1,40})?$')
ADAPTERS={
 'ollama':{'model','digest','vision'},'ollama_summary':{'model','digest','vision'},
 'ollama_embed':{'model','digest','dimensions','document_prefix','query_prefix'},
 'comfy_image':{'checkpoint'},'comfy_video':{'checkpoint','text_encoder'},
 'comfy_music':{'checkpoint','text_encoder','vae','planner'},'comfy_3d':{'checkpoint'},
 'comfy_upscale':{'checkpoint','scale'},'whisper':{'model_key','path'},
 'kokoro':{'model_path','voices_path'},'piper':{'model_path','config_path','speaker_id'},
 'kitten':{'model_path','config_path','voices_path'},
 'research_laya':{'model_path','tokenizer_path'},'research_ncm':{'model_path','tokenizer_path','pre_tokenizer_path'},
 'pipeline':{'components'},
}
PATH_FIELDS={'path','model_path','voices_path','config_path','tokenizer_path','pre_tokenizer_path'}
FILENAME_FIELDS={'checkpoint','text_encoder','vae','planner'}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')).hexdigest()


def manifest_fingerprint(item):
    # Display names, validation notes and enable-state updates do not change a
    # submitted model. Weight/component identities and inference rules do.
    return fingerprint({key:item.get(key) for key in ('id','kinds','adapter','architecture','execution','components','tuning_schema','tuning_defaults','limits')})


class ModelRegistry:
    def __init__(self,root=ROOT,manifest_path=None):
        self.root=Path(root).resolve()
        self.manifest_path=Path(manifest_path or self.root/'configs/model-registry.json')
        self.state_path=self.root/'state/models/registry.json'
        self.lock=threading.RLock();self.hashes={}

    def local_path(self,value,*,models_only=True):
        if not isinstance(value,str) or not value or '\\' in value or ':' in value or value.startswith('/'):
            raise ValueError('Model files must use project-relative paths')
        relative=Path(value)
        if '..' in relative.parts or (models_only and relative.parts[0]!='models'):raise ValueError('Unsupported model path')
        path=self.root/relative
        if path.resolve()!=path.absolute() or not path.resolve().is_relative_to(self.root):raise ValueError('Model folder changed or leaves this project')
        return path

    def state(self):
        if not self.state_path.exists():return {'version':1,'enabled':{},'imported':[]}
        if self.state_path.stat().st_size>2*1024**2:raise ValueError('Model registry state is too large')
        value=json.loads(self.state_path.read_text(encoding='utf-8'))
        if not isinstance(value,dict) or value.get('version')!=1 or not isinstance(value.get('enabled'),dict) or not isinstance(value.get('imported'),list):
            raise ValueError('Invalid model registry state')
        return value

    def manifests(self):
        value=json.loads(self.manifest_path.read_text(encoding='utf-8'))
        if value.get('version')!=1 or not isinstance(value.get('models'),list):raise ValueError('Invalid model manifest catalog')
        state=self.state();models={}
        for item in value['models']+state['imported']:
            self.validate_manifest(item)
            if item['id'] in models:raise ValueError('Duplicate model ID')
            models[item['id']]=item
        return value,models,state

    def validate_manifest(self,item):
        if not isinstance(item,dict) or not IDENTIFIER.fullmatch(item.get('id','')):raise ValueError('Invalid model ID')
        if item.get('adapter') not in ADAPTERS:raise ValueError('Unsupported model adapter')
        if not isinstance(item.get('name'),str) or not 1<=len(item['name'])<=150:raise ValueError('Invalid model name')
        if not isinstance(item.get('architecture'),str) or not item['architecture']:raise ValueError('Missing model architecture')
        if not isinstance(item.get('kinds'),list) or not item['kinds'] or any(not isinstance(k,str) for k in item['kinds']):raise ValueError('Invalid model tasks')
        execution=item.get('execution')
        if not isinstance(execution,dict) or set(execution)-ADAPTERS[item['adapter']]:raise ValueError('Unsupported model execution fields')
        for key,value in execution.items():
            if key in PATH_FIELDS:self.local_path(value)
            elif key in FILENAME_FIELDS:
                if not isinstance(value,str) or Path(value).name!=value or PureWindowsPath(value).name!=value or ':' in value:raise ValueError('Invalid model component filename')
            elif key=='model':
                if not isinstance(value,str) or not OLLAMA_NAME.fullmatch(value) or '..' in value.split('/'):raise ValueError('Invalid local Ollama model name')
            elif key=='digest':
                if not isinstance(value,str) or not SHA256.fullmatch(value.removeprefix('sha256:')):raise ValueError('Invalid local model digest')
            elif key=='vision':
                if type(value) is not bool:raise ValueError('Invalid vision capability')
            elif key=='components':
                if not isinstance(value,dict) or any(not isinstance(v,str) or not IDENTIFIER.fullmatch(v) for v in value.values()):raise ValueError('Invalid pipeline components')
            elif key in ('scale','dimensions','speaker_id'):
                if type(value) is not int or not 0<=value<=32768:raise ValueError('Invalid model dimension or scale')
            elif not isinstance(value,str) or len(value)>200:raise ValueError('Invalid model execution value')
        components=item.get('components')
        if not isinstance(components,list) or len(components)>128:raise ValueError('Invalid model components')
        roles=set()
        for component in components:
            if not isinstance(component,dict) or not isinstance(component.get('role'),str) or component['role'] in roles:raise ValueError('Invalid component role')
            roles.add(component['role']);self.local_path(component.get('path'))
            if type(component.get('bytes')) is not int or component['bytes']<=0:raise ValueError('Invalid component size')
            if not SHA256.fullmatch(component.get('sha256','')):raise ValueError('Invalid component SHA256')
        by_role={component['role']:component for component in components}
        for key in FILENAME_FIELDS:
            if key in execution and key in by_role and execution[key]!=Path(by_role[key]['path']).name:
                raise ValueError('Execution filename does not match its registered component')
        for key,role in (('model_path','model'),('voices_path','voices'),('config_path','config')):
            if key in execution and role in by_role and execution[key]!=by_role[role]['path']:
                raise ValueError('Execution path does not match its registered component')
        if item['adapter'].startswith('ollama') and 'manifest' in by_role:
            if execution.get('digest','').removeprefix('sha256:')!=by_role['manifest']['sha256']:raise ValueError('Ollama manifest digest does not match its registered data')
            if execution.get('vision') and 'vision' not in by_role:raise ValueError('A vision model requires its compatible projector')
        for value in item.get('runtime_files',[]):self.local_path(value,models_only=False)
        schema=item.get('tuning_schema',{})
        if not isinstance(schema,dict) or len(schema)>30:raise ValueError('Invalid tuning schema')
        self.tuning(item,item.get('tuning_defaults',{}))
        return item

    def tuning(self,item,overrides=None):
        overrides={} if overrides is None else overrides
        if not isinstance(overrides,dict):raise ValueError('Model tuning must be an object')
        schema=item.get('tuning_schema',{})
        if set(overrides)-set(schema):raise ValueError('Unsupported tuning: '+', '.join(sorted(set(overrides)-set(schema))))
        values={**item.get('tuning_defaults',{}),**overrides}
        for key,value in values.items():
            spec=schema.get(key,{})
            if spec.get('type')=='enum':
                if isinstance(value,bool) or value not in spec.get('values',[]):raise ValueError('Unsupported '+key)
            elif spec.get('type')=='bool':
                if type(value) is not bool:raise ValueError(key+' must be boolean')
            elif spec.get('type')=='string':
                if not isinstance(value,str) or len(value)>spec.get('max_length',0):raise ValueError(key+' exceeds its text limit')
            elif spec.get('type') in ('int','number'):
                if type(value) not in ((int,) if spec['type']=='int' else (int,float)) or not math.isfinite(value) or not spec['min']<=value<=spec['max']:
                    raise ValueError(key+' is outside its safe range')
            else:raise ValueError('Unsupported tuning type')
        return values

    def available(self,item):
        try:
            for component in item['components']:
                if component['sha256']=='0'*64:return False,'Model installation needs a recorded content hash'
                path=self.local_path(component['path'])
                if not path.is_file() or path.stat().st_size!=component['bytes']:return False,'Required model files are missing or changed'
            for value in item.get('runtime_files',[]):
                from model_capabilities import runtime_file_available
                if not runtime_file_available(value,self.root):return False,'The isolated model runtime is not installed'
            return True,None
        except (OSError,ValueError):return False,'A model file or folder is unavailable'

    def public_catalog(self):
        base,models,state=self.manifests();items=[];by_kind={}
        for identifier,item in models.items():
            installed,reason=self.available(item);enabled=state['enabled'].get(identifier,item.get('enabled',True))
            from model_capabilities import model_capability
            capability=model_capability(item['adapter'])
            public={**copy.deepcopy(item),'enabled':bool(enabled),'installed':installed,'available':bool(installed and enabled and capability['supported']),
                    'platform':capability,'reason':capability['reason'] if not capability['supported'] else reason if not installed else (None if enabled else 'Disabled for new tasks'),
                    'manifest_sha256':manifest_fingerprint(item),'integrity':'Known hashes recorded; availability checks file size'}
            items.append(public)
            for kind in item['kinds']:by_kind.setdefault(kind,[]).append(identifier)
        return {'revision':1,'models':items,'by_kind':by_kind,'defaults':base.get('defaults',{}),
                'import_formats':['sdxl-safetensors','gguf'],'architecture_bound':True}

    def resolve(self,kind,model_id=None,tuning=None,*,allow_disabled=False):
        base,models,state=self.manifests()
        identifier=model_id or base.get('defaults',{}).get(kind)
        if identifier is None:
            if tuning:raise ValueError('This task has no neural model tuning')
            return None
        if identifier not in models or kind not in models[identifier]['kinds']:raise ValueError('The selected model does not support this task')
        item=models[identifier]
        from model_capabilities import require_supported
        require_supported(item['adapter'])
        if not allow_disabled and not state['enabled'].get(identifier,item.get('enabled',True)):raise ValueError('The selected model is disabled')
        available,reason=self.available(item)
        if not available:raise ValueError(reason)
        return {key:copy.deepcopy(item[key]) for key in ('id','name','adapter','architecture','execution','components')}|{
            'kind':kind,'tuning':self.tuning(item,tuning),'manifest_sha256':manifest_fingerprint(item)}

    def validate_selection(self,kind,payload):
        identifier=payload.get('model_id')
        if identifier is None and kind=='asr' and payload.get('model')=='small':identifier='whisper-small'
        selected=self.resolve(kind,identifier,payload.get('tuning'))
        if selected is None:return None
        _,models,_=self.manifests();limits=models[selected['id']].get('limits',{})
        if kind=='text' and payload.get('image') and not selected['execution'].get('vision'):raise ValueError('The selected language model does not support images')
        for field,maximum in (('width','width_max'),('height','height_max'),('frames','frames_max'),('octree','octree_max')):
            if field in payload and maximum in limits and payload[field]>limits[maximum]:raise ValueError(field+' exceeds the selected model limit')
        if 'max_length' in payload and 'max_length' in limits and payload['max_length']>limits['max_length']:raise ValueError('Input token budget exceeds the selected model limit')
        if selected['adapter']=='comfy_video' and selected['tuning'].get('scheduler')=='native' and selected['tuning'].get('steps')!=limits.get('native_steps',8):
            raise ValueError('The native distilled video schedule requires eight steps; choose another schedule for experimental step counts')
        if kind=='asr' and payload.get('task')=='translate' and not limits.get('supports_translate',False):raise ValueError('The selected transcription model does not support direct translation')
        return selected

    def capture_selection(self,kind,payload):return self.validate_selection(kind,payload)

    def verify_selection(self,selection):
        if not isinstance(selection,dict):raise ValueError('Missing captured model selection')
        canonical=self.resolve(selection.get('kind'),selection.get('id'),selection.get('tuning'),allow_disabled=True)
        if not canonical or canonical['manifest_sha256']!=selection.get('manifest_sha256'):raise ValueError('The captured model manifest changed; submit a new task deliberately')
        # Execution fields always come from this catalog, never from the request.
        with self.lock:
            for component in canonical['components']:
                path=self.local_path(component['path']);stat=path.stat()
                key=(str(path),stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,component['sha256'])
                if key not in self.hashes:
                    digest=hashlib.sha256()
                    with path.open('rb') as stream:
                        for block in iter(lambda:stream.read(1024**2),b''):digest.update(block)
                    if digest.hexdigest()!=component['sha256']:raise ValueError('A selected model file failed its integrity check')
                    self.hashes[key]=True
            if len(self.hashes)>1024:self.hashes.clear()
        return canonical

    def set_enabled(self,identifier,enabled):
        if type(enabled) is not bool:raise ValueError('Enabled must be boolean')
        with self.lock:
            _,models,state=self.manifests()
            if identifier not in models:raise ValueError('Unknown model ID')
            state['enabled'][identifier]=enabled;save_json(self.state_path,state)
        return next(item for item in self.public_catalog()['models'] if item['id']==identifier)

    def import_manifest(self,template_id,overrides):
        """Register trusted local compatible data, inheriting fixed adapter rules."""
        with self.lock:
            _,models,state=self.manifests()
            if template_id not in models:raise ValueError('Unknown compatible model template')
            if not isinstance(overrides,dict) or set(overrides)-{'id','name','description','execution','components','provenance','license','tuning_defaults'}:
                raise ValueError('Unsupported manifest fields; code and commands cannot be imported')
            if overrides.get('id') in models:raise ValueError('Model IDs are immutable; use a new ID')
            item={**copy.deepcopy(models[template_id]),**copy.deepcopy(overrides),'inference_tested':False,'enabled':True}
            item['quality_note']='User-supplied compatible weights; inference quality has not been certified.'
            template=models[template_id]
            if set(item['execution'])!=set(template['execution']):raise ValueError('Compatible model execution fields must match its template')
            expected={c['role']:c for c in template['components']}
            if {c.get('role') for c in item['components']}!=set(expected):raise ValueError('Every compatible model component is required')
            for component in item['components']:
                path=self.local_path(component.get('path'))
                if path.parent!=self.local_path(expected[component['role']]['path']).parent:raise ValueError('Place compatible weights in the documented model folder')
                if path.suffix.lower() not in ('.safetensors','.gguf','.onnx','.json','.txt','.yaml','.bin') or path.suffix.lower()=='.bin' and component['role'] not in ('voices','manifest','tokenizer'):
                    raise ValueError('This file format requires a dedicated reviewed adapter')
            self.validate_manifest(item)
            # Temporarily use the same canonical hash verifier without exposing
            # unverified manifests in the persistent catalog.
            for component in item['components']:
                path=self.local_path(component['path'])
                if not path.is_file() or path.stat().st_size!=component['bytes']:raise ValueError('Imported model files are missing or changed')
                digest=hashlib.sha256()
                with path.open('rb') as stream:
                    for block in iter(lambda:stream.read(1024**2),b''):digest.update(block)
                if digest.hexdigest()!=component['sha256']:raise ValueError('Imported model hash mismatch')
            state['imported'].append(item);save_json(self.state_path,state)
        return item


REGISTRY=ModelRegistry()
def public_catalog():return REGISTRY.public_catalog()
def validate_selection(kind,payload):return REGISTRY.validate_selection(kind,payload)
def capture_selection(kind,payload):return REGISTRY.capture_selection(kind,payload)
def verify_selection(selection):return REGISTRY.verify_selection(selection)
def set_enabled(identifier,enabled):return REGISTRY.set_enabled(identifier,enabled)
def import_manifest(template_id,overrides):return REGISTRY.import_manifest(template_id,overrides)
