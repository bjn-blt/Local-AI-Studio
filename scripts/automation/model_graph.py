"""Bounded, read-only tensor explorer for registered model components.

Safetensors/GGUF contain stored tensors, not a serialized computation graph.
Their tree is a hierarchy of the actual stored names; no dataflow is invented.
ONNX's serialized main graph is parsed directly with tensor values skipped.
Specification: github.com/onnx/onnx/blob/main/onnx/onnx.proto and GGUF/ggml.h.
No model runtime, pickle, torch, GPU, network, shape inference or external data.
"""
from collections import Counter,OrderedDict
import copy
import json
import math
import re
import struct
import threading

from model_registry import REGISTRY

MAX_TENSORS=50000
MAX_NODES=20000
MAX_GRAPH_ITEMS=100000
MAX_HEADER=32*1024**2
MAX_CACHED_TENSORS=60000
LOCK=threading.RLock()
CACHE=OrderedDict()
SCOPE='Read-only registered metadata. No tensor arrays, live activations, model runtime, training, inference or GPU allocation.'
TREE_NOTE='Groups follow stored tensor names. They are not proven runtime layers or computation edges.'
WEIGHT_NOTE='Weights-only comparisons; exclude activations, KV cache, workspace, runtime buffers and offloading. Stored tensors can include constants and buffers, not just trainable parameters.'
SAFETENSOR_BITS={'BOOL':8,'U8':8,'I8':8,'F8_E4M3':8,'F8_E4M3FN':8,'F8_E5M2':8,'F8_E8M0':8,
 'I16':16,'U16':16,'F16':16,'BF16':16,'I32':32,'U32':32,'F32':32,'I64':64,'U64':64,'F64':64}
# GGML block layouts needed by the installed Q4_K/Q8_0/F16 files. Unknown
# encodings remain inspectable and explicitly report their padded storage span.
GGML={0:('F32',1,4),1:('F16',1,2),2:('Q4_0',32,18),3:('Q4_1',32,20),
 6:('Q5_0',32,22),7:('Q5_1',32,24),8:('Q8_0',32,34),9:('Q8_1',32,40),
 10:('Q2_K',256,84),11:('Q3_K',256,110),12:('Q4_K',256,144),13:('Q5_K',256,176),
 14:('Q6_K',256,210),15:('Q8_K',256,292),24:('I8',1,1),25:('I16',1,2),
 26:('I32',1,4),27:('I64',1,8),28:('F64',1,8),30:('BF16',1,2)}
ONNX_TYPES={1:('FLOAT32',32),2:('UINT8',8),3:('INT8',8),4:('UINT16',16),5:('INT16',16),
 6:('INT32',32),7:('INT64',64),8:('STRING',None),9:('BOOL',8),10:('FLOAT16',16),
 11:('FLOAT64',64),12:('UINT32',32),13:('UINT64',64),14:('COMPLEX64',64),15:('COMPLEX128',128),
 16:('BFLOAT16',16),17:('FLOAT8E4M3FN',8),18:('FLOAT8E4M3FNUZ',8),19:('FLOAT8E5M2',8),
 20:('FLOAT8E5M2FNUZ',8),21:('UINT4',4),22:('INT4',4),23:('FLOAT4E2M1',4),24:('FLOAT8E8M0',8)}
CONFIG_KEYS={'model_type','architectures','hidden_size','intermediate_size','num_hidden_layers','num_attention_heads',
 'num_key_value_heads','vocab_size','max_position_embeddings','sample_rate','sampling_rate','audio','inference',
 'num_speakers','phoneme_type','version','model','speed_priors','voice_aliases','encoder','head_layers','max_len'}


def _json_safe(value,depth=0):
    if depth>6:return '(nested metadata omitted)'
    if isinstance(value,float) and not math.isfinite(value):return str(value)
    if isinstance(value,str):return value[:8192]
    if isinstance(value,list):return [_json_safe(item,depth+1) for item in value[:256]]
    if isinstance(value,dict):return {str(key)[:256]:_json_safe(found,depth+1) for key,found in list(value.items())[:256]}
    return value


def _elements(shape):
    if not isinstance(shape,list) or len(shape)>16 or any(type(n) is not int or not 0<=n<=2**40 for n in shape):raise ValueError('Invalid stored tensor shape')
    value=math.prod(shape)
    if value>2**53-1:raise ValueError('Tensor shape exceeds the bounded explorer')
    return value


def _row(name,shape,dtype,size,**extra):
    if not isinstance(name,str) or len(name)>4096:raise ValueError('Invalid tensor name')
    name.encode('utf-8')
    if '\0' in name or not isinstance(dtype,str) or len(dtype)>64:raise ValueError('Invalid tensor name or dtype')
    parts=[part for part in re.split(r'[./]+',name) if part]
    return {'name':name,'shape':shape,'dtype':dtype,'parameters':_elements(shape),'bytes':size,
            'layer':'/'.join(parts[:-1]),**extra}


def _safetensors(path,size):
    with path.open('rb') as stream:
        prefix=stream.read(8)
        if len(prefix)!=8:raise ValueError('Incomplete safetensors header')
        length=struct.unpack('<Q',prefix)[0]
        if not 2<=length<=MAX_HEADER or length+8>size:raise ValueError('Safetensors header exceeds the bounded explorer')
        header=json.loads(stream.read(length).decode('utf-8'))
    if not isinstance(header,dict) or len(header)>MAX_TENSORS+1:raise ValueError('Too many stored tensors')
    rows=[];ranges=[];data_size=size-length-8
    for name,value in header.items():
        if name=='__metadata__':continue
        if not isinstance(value,dict):raise ValueError('Invalid safetensors tensor entry')
        offsets=value.get('data_offsets');shape=value.get('shape');dtype=value.get('dtype')
        _elements(shape)
        if not isinstance(dtype,str) or not isinstance(offsets,list) or len(offsets)!=2 or any(type(n) is not int for n in offsets):raise ValueError('Invalid stored tensor offsets')
        start,end=offsets
        if not 0<=start<=end<=data_size:raise ValueError('Tensor data is outside the registered file')
        bits=SAFETENSOR_BITS.get(dtype)
        if bits and math.ceil(_elements(shape)*bits/8)!=end-start:raise ValueError('Stored tensor shape and byte span disagree')
        rows.append(_row(name,shape,dtype,end-start,origin='stored_tensor'));ranges.append((start,end))
    at=0
    for start,end in sorted(ranges):
        if start!=at:raise ValueError('Stored tensor data overlaps or has gaps')
        at=end
    if at!=data_size:raise ValueError('Unexpected safetensors trailing bytes')
    return {'format':'Safetensors','rows':rows,'configuration':{},'shape_order':'Stored tensor dimensions','graph':None,
            'compression':'Per-tensor dtype; encoded tensor bytes exclude the JSON header.'}


def _gguf(path,size):
    with path.open('rb') as stream:
        def read(count):
            if count<0 or stream.tell()+count>min(size,64*1024**2):raise ValueError('GGUF metadata exceeds the bounded explorer')
            raw=stream.read(count)
            if len(raw)!=count:raise ValueError('Incomplete GGUF metadata')
            return raw
        def unpack(fmt):return struct.unpack(fmt,read(struct.calcsize(fmt)))[0]
        def string(keep=True):
            count=unpack('<Q')
            if count>16*1024**2:raise ValueError('GGUF string is too long')
            if not keep:
                if stream.tell()+count>min(size,64*1024**2):raise ValueError('GGUF metadata exceeds its file')
                stream.seek(count,1);return None
            if count>8192:raise ValueError('GGUF metadata name is too long')
            return read(count).decode('utf-8')
        scalar={0:'<B',1:'<b',2:'<H',3:'<h',4:'<I',5:'<i',6:'<f',7:'<?',10:'<Q',11:'<q',12:'<d'}
        def value(kind,keep=False,depth=0):
            if depth>2:raise ValueError('GGUF metadata nesting is too deep')
            if kind in scalar:return unpack(scalar[kind])
            if kind==8:return string(keep)
            if kind==9:
                subtype=unpack('<I');count=unpack('<Q')
                if count>1_000_000:raise ValueError('GGUF array is too long')
                if subtype in scalar:
                    skip=struct.calcsize(scalar[subtype])*count
                    if stream.tell()+skip>min(size,64*1024**2):raise ValueError('Invalid GGUF array span')
                    stream.seek(skip,1)
                else:
                    for _ in range(count):value(subtype,False,depth+1)
                return {'array_length':count}
            raise ValueError('Unsupported GGUF metadata encoding')
        if read(4)!=b'GGUF':raise ValueError('Invalid GGUF signature')
        version=unpack('<I');tensor_count=unpack('<Q');metadata_count=unpack('<Q')
        if version not in (2,3) or tensor_count>MAX_TENSORS or metadata_count>10000:raise ValueError('GGUF metadata exceeds supported limits')
        config={'gguf_version':version};alignment=32
        for _ in range(metadata_count):
            key=string();kind=unpack('<I')
            keep=key in ('general.architecture','general.name','general.file_type','general.alignment') or (not key.startswith('tokenizer.') and key.endswith(('.block_count','.embedding_length','.feed_forward_length','.context_length','.attention.head_count','.attention.head_count_kv')))
            found=value(kind,keep)
            if keep and len(config)<128:config[key]=_json_safe(found)
            if key=='general.alignment':alignment=found
        if type(alignment) is not int or not 1<=alignment<=4096 or alignment&(alignment-1):raise ValueError('Invalid GGUF alignment')
        rows=[];names=set()
        for _ in range(tensor_count):
            name=string();dimensions=unpack('<I')
            if name in names or not 1<=dimensions<=4:raise ValueError('Invalid GGUF tensor descriptors')
            names.add(name);shape=[unpack('<Q') for _ in range(dimensions)]
            encoding=unpack('<I');offset=unpack('<Q');elements=_elements(shape)
            dtype,block,block_size=GGML.get(encoding,('GGML type '+str(encoding),None,None))
            encoded=(elements//block)*block_size if block and elements%block==0 else None
            rows.append(_row(name,shape,dtype,encoded,origin='stored_tensor',storage_offset=offset,ggml_type=encoding))
        data_start=(stream.tell()+alignment-1)//alignment*alignment
        ordered=sorted(rows,key=lambda row:row['storage_offset'])
        for index,row in enumerate(ordered):
            span=(ordered[index+1]['storage_offset'] if index+1<len(ordered) else size-data_start)-row['storage_offset']
            if span<0 or row['storage_offset']+data_start>size or row['bytes'] is not None and row['bytes']>span:raise ValueError('GGUF tensor data exceeds its file')
            row['storage_span_bytes']=span
            if row['bytes'] is None:row['bytes_note']='Encoding size is unknown; storage_span_bytes includes any alignment padding.'
    return {'format':'GGUF','rows':rows,'configuration':config,'shape_order':'GGUF native dimensions (GGML order)',
            'graph':None,'compression':'GGML block quantization can include scales and alignment; exact byte sizes are reported for recognized encodings.'}


class _Proto:
    """Small protobuf wire reader that seeks over embedded tensor payloads."""
    def __init__(self,stream,size):self.stream=stream;self.size=size;self.read_bytes=0;self.fields=0;self.scalar_bytes=0
    def read(self,count):
        if count<0 or self.stream.tell()+count>self.size or self.read_bytes+count>MAX_HEADER:raise ValueError('ONNX metadata exceeds the bounded explorer')
        result=self.stream.read(count);self.read_bytes+=len(result)
        if len(result)!=count:raise ValueError('Incomplete ONNX metadata')
        return result
    def varint(self):
        value=0
        for shift in range(0,70,7):
            byte=self.read(1)[0];value|=(byte&127)<<shift
            if not byte&128:return value
        raise ValueError('Invalid protobuf varint')
    def fields_in(self,end):
        while self.stream.tell()<end:
            self.fields+=1
            if self.fields>2_000_000:raise ValueError('Too many ONNX metadata fields')
            tag=self.varint();field=tag>>3;wire=tag&7
            if not field:raise ValueError('Invalid protobuf field')
            if wire==0:
                start=self.stream.tell();value=self.varint();self.scalar_bytes=self.stream.tell()-start
                if self.stream.tell()>end:raise ValueError('Protobuf field exceeds its enclosing message')
                yield field,wire,value,None
            elif wire in (1,5):
                count=8 if wire==1 else 4;start=self.stream.tell();stop=start+count
                if stop>end:raise ValueError('Protobuf field exceeds its enclosing message')
                yield field,wire,count,stop;self.stream.seek(stop)
            elif wire==2:
                count=self.varint();start=self.stream.tell();stop=start+count
                if stop>end or stop>self.size:raise ValueError('Protobuf message exceeds its file')
                yield field,wire,count,stop;self.stream.seek(stop)
            else:raise ValueError('Unsupported protobuf wire encoding')
        if self.stream.tell()!=end:raise ValueError('ONNX message boundary mismatch')
    def text(self,count):
        if count>8192:raise ValueError('ONNX name is too long')
        return self.read(count).decode('utf-8')


def _onnx(path,size):
    rows=[];nodes=[];values=[];configuration={};graph_name='';warnings=[]
    with path.open('rb') as stream:
        proto=_Proto(stream,size);graph_items=0
        def item_budget():
            nonlocal graph_items
            graph_items+=1
            if graph_items>MAX_GRAPH_ITEMS:raise ValueError('ONNX graph metadata exceeds the bounded explorer')
        def tensor(end,origin='initializer',fallback=''):
            shape=[];dtype=0;name='';raw_bytes=0;external=False
            for field,wire,value,stop in proto.fields_in(end):
                if field==1:
                    if wire==0:shape.append(value)
                    elif wire==2:
                        while stream.tell()<stop:
                            if len(shape)>=16:raise ValueError('Too many ONNX tensor dimensions')
                            shape.append(proto.varint())
                elif field==2 and wire==0:dtype=value
                elif field==8 and wire==2:name=proto.text(value)
                elif field in (4,5,6,7,9,10,11):raw_bytes+=value if wire!=0 else proto.scalar_bytes
                elif field==14 and wire==0:external=value==1
            label,bits=ONNX_TYPES.get(dtype,('ONNX type '+str(dtype),None))
            count=_elements(shape);logical=math.ceil(count*bits/8) if bits else None
            location=(fallback+'/'+name if name else fallback) if origin=='node_attribute' else name or fallback
            return _row(location,shape,label,None if external else raw_bytes,origin=origin,
                        logical_bytes=logical,external_data=external,**({'stored_name':name} if origin=='node_attribute' and name else {}))
        def attribute(end,node_id):
            result={};name='';nested=False
            for field,wire,value,stop in proto.fields_in(end):
                if field==1 and wire==2:name=proto.text(value)
                elif field==2 and wire==5:result['value']=_json_safe(struct.unpack('<f',proto.read(4))[0])
                elif field==3 and wire==0:result['value']=value-(1<<64) if value>=1<<63 else value
                elif field==4 and wire==2:result['value']=proto.text(value) if value<=256 else '(long string omitted)'
                elif field==5 and wire==2:
                    item=tensor(stop,'node_attribute','@node/'+node_id+'/'+(name or 'tensor'))
                    if len(rows)>=MAX_TENSORS:raise ValueError('Too many ONNX tensors')
                    rows.append(item);result['tensor']={'shape':item['shape'],'dtype':item['dtype'],'parameters':item['parameters']}
                elif field in (6,11):nested=True
                elif field in (7,8,9,10):result['note']='Array/tensor-list values omitted from metadata preview'
            return {'name':name or '(unnamed)',**result,**({'subgraph':True} if nested else {})}
        def value_info(end,kind):
            entry={'kind':kind};shape=[]
            for field,wire,value,stop in proto.fields_in(end):
                if field==1 and wire==2:entry['name']=proto.text(value)
                elif field==2 and wire==2:
                    for outer,outer_wire,outer_value,outer_stop in proto.fields_in(stop):
                        if outer!=1 or outer_wire!=2:continue
                        for inner,inner_wire,inner_value,inner_stop in proto.fields_in(outer_stop):
                            if inner==1 and inner_wire==0:entry['dtype']=ONNX_TYPES.get(inner_value,('ONNX type '+str(inner_value),None))[0]
                            elif inner==2 and inner_wire==2:
                                for dimension,dimension_wire,dimension_value,dimension_stop in proto.fields_in(inner_stop):
                                    if dimension!=1 or dimension_wire!=2:continue
                                    found=None
                                    for dim,dim_wire,dim_value,dim_stop in proto.fields_in(dimension_stop):
                                        if dim==1 and dim_wire==0:found=dim_value
                                        elif dim==2 and dim_wire==2:found=proto.text(dim_value)
                                    shape.append(found)
            entry['shape']=shape;return entry
        def parse_graph(end):
            nonlocal graph_name
            for field,wire,value,stop in proto.fields_in(end):
                if field==1 and wire==2:
                    if len(nodes)>=MAX_NODES:raise ValueError('ONNX graph exceeds the bounded explorer')
                    node={'id':str(len(nodes)),'name':'','op_type':'','domain':'','inputs':[],'outputs':[],'attributes':[]}
                    for key,node_wire,node_value,node_stop in proto.fields_in(stop):
                        if key in (1,2) and node_wire==2:
                            target=node['inputs' if key==1 else 'outputs']
                            if len(target)>=256:raise ValueError('ONNX node has too many values')
                            item_budget()
                            target.append(proto.text(node_value))
                        elif key in (3,4,7) and node_wire==2:node[{3:'name',4:'op_type',7:'domain'}[key]]=proto.text(node_value)
                        elif key==5 and node_wire==2:
                            if len(node['attributes'])>=64:raise ValueError('ONNX node has too many attributes')
                            item_budget()
                            node['attributes'].append(attribute(node_stop,node['id']))
                    nodes.append(node)
                elif field==2 and wire==2:graph_name=proto.text(value)
                elif field==5 and wire==2:
                    if len(rows)>=MAX_TENSORS:raise ValueError('Too many ONNX tensors')
                    rows.append(tensor(stop,fallback='@initializer/'+str(len(rows))))
                elif field in (11,12,13) and wire==2:
                    if len(values)<MAX_TENSORS:
                        item_budget();values.append(value_info(stop,{11:'input',12:'output',13:'intermediate'}[field]))
                elif field==15:warnings.append('Sparse initializer metadata is not expanded in this preview.')
        for field,wire,value,stop in proto.fields_in(size):
            if field==1 and wire==0:configuration['ir_version']=value
            elif field in (2,3) and wire==2:configuration[{2:'producer_name',3:'producer_version'}[field]]=proto.text(value)
            elif field==7 and wire==2:parse_graph(stop)
        if not nodes and not rows:raise ValueError('No supported ONNX main graph metadata found')
    return {'format':'ONNX','rows':rows,'configuration':configuration,'shape_order':'Declared ONNX tensor dimensions',
        'graph':{'name':graph_name,'nodes':nodes,'values':values},'warnings':list(dict.fromkeys(warnings)),
        'compression':'Initializer dtype and serialized tensor-data bytes; external tensor data is never opened.'}


def _component(identifier,role):
    _,models,_=REGISTRY.manifests()
    if identifier not in models:raise ValueError('Unknown registered model')
    matches=[entry for entry in models[identifier]['components'] if entry['role']==role]
    if len(matches)!=1:raise ValueError('Unknown registered component role')
    item=matches[0];path=REGISTRY.local_path(item['path']);stat=path.stat()
    if not path.is_file() or stat.st_size!=item['bytes']:raise ValueError('A registered model file is unavailable or changed')
    return models[identifier],item,path,stat


def _load(identifier,role):
    model,component,path,stat=_component(identifier,role)
    key=(str(path),stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,component['sha256'])
    with LOCK:
        if key in CACHE:CACHE.move_to_end(key);return CACHE[key]
        with path.open('rb') as stream:magic=stream.read(8)
        suffix=path.suffix.lower()
        if suffix=='.safetensors':value=_safetensors(path,stat.st_size)
        elif magic[:4]==b'GGUF':value=_gguf(path,stat.st_size)
        elif suffix=='.onnx':value=_onnx(path,stat.st_size)
        elif suffix=='.json' and stat.st_size<=65536:
            config=json.loads(path.read_text(encoding='utf-8'))
            value={'format':'JSON configuration','rows':[],'configuration':_json_safe({key:found for key,found in config.items() if key in CONFIG_KEYS}) if isinstance(config,dict) else {},'graph':None}
        else:
            value={'format':{'.pt':'PyTorch checkpoint','.pth':'PyTorch checkpoint','.bin':'Runtime-specific binary','.yaml':'YAML configuration','.npz':'NumPy archive'}.get(suffix,'Auxiliary component'),
                'rows':[],'configuration':{},'graph':None,'unsupported':True,
                'note':'This format has no supported safe tensor-header parser here. No pickle, tensor values or model runtime is loaded.'}
        after=path.stat()
        if (after.st_size,after.st_mtime_ns,after.st_ctime_ns)!=(stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns):raise ValueError('Model file changed during metadata inspection')
        value['rows'].sort(key=lambda row:row['name'])
        value['integrity']={'registered_sha256':component['sha256'],'check':'Canonical registered path and byte size checked; full-file SHA256 is not reverified by the metadata explorer.'}
        value['file_bytes']=stat.st_size;value['modified_ns']=stat.st_mtime_ns
        if not value['rows'] and not value.get('graph'):return value
        CACHE[key]=value
        while len(CACHE)>3 or sum(len(entry['rows']) for entry in CACHE.values())>MAX_CACHED_TENSORS:
            CACHE.popitem(last=False)
        return value


def _paging(offset,limit):
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=200:raise ValueError('Use a nonnegative offset and a limit between 1 and 200')


def overview(identifier):
    _,models,_=REGISTRY.manifests()
    if identifier not in models:raise ValueError('Unknown registered model')
    model=models[identifier];components=[]
    for component in model['components']:
        entry={'role':component['role'],'bytes':component['bytes']}
        try:
            value=_load(identifier,component['role']);rows=value['rows'];elements=sum(row['parameters'] for row in rows)
            known=[row['bytes'] for row in rows if row['bytes'] is not None]
            entry.update(format=value['format'],supported=not value.get('unsupported',False),tensor_count=len(rows) if rows else None,
                stored_parameters=elements if rows else None,stored_tensor_bytes=sum(known) if rows else None,
                unknown_tensor_bytes=sum(row['bytes'] is None for row in rows),dtypes=dict(Counter(row['dtype'] for row in rows)),
                views=(['hierarchy','tensors'] if rows else [])+(['graph'] if value.get('graph') else []),
                configuration=value.get('configuration',{}),compression=value.get('compression'),shape_order=value.get('shape_order'),
                weights_only={'fp32_bytes':elements*4,'fp16_bytes':elements*2,'bf16_bytes':elements*2,'int8_bytes':elements,'note':WEIGHT_NOTE} if rows else None,
                integrity=value['integrity'],modified_ns=value['modified_ns'],note=value.get('note'),warnings=value.get('warnings',[]))
            if value.get('graph'):entry.update(operator_count=len(value['graph']['nodes']),operators=dict(Counter(node['op_type'] for node in value['graph']['nodes'])))
        except (OSError,ValueError,UnicodeError,struct.error) as exc:entry.update(supported=False,views=[],note=str(exc))
        components.append(entry)
    return {'model_id':identifier,'name':model['name'],'architecture':model['architecture'],'components':components,'scope':SCOPE,'hierarchy_note':TREE_NOTE}


def tensors(identifier,role,query='',offset=0,limit=100):
    _paging(offset,limit)
    if not isinstance(query,str) or len(query)>200:raise ValueError('Tensor search is limited to 200 characters')
    value=_load(identifier,role);needle=query.casefold()
    rows=[row for row in value['rows'] if not needle or needle in (row['name']+' '+row['dtype']+' '+str(row['shape'])).casefold()]
    return {'model_id':identifier,'role':role,'format':value['format'],'items':copy.deepcopy(rows[offset:offset+limit]),
            'total':len(rows),'offset':offset,'limit':limit,'scope':SCOPE,'note':value.get('note')}


def hierarchy(identifier,role,parent='',offset=0,limit=100):
    _paging(offset,limit)
    if not isinstance(parent,str) or len(parent)>2048:raise ValueError('Invalid tensor group')
    value=_load(identifier,role);prefix=[part for part in parent.split('/') if part];groups={}
    for row in value['rows']:
        parts=[part for part in re.split(r'[./]+',row['name']) if part]
        if parts[:len(prefix)]!=prefix or len(parts)<=len(prefix):continue
        index=len(prefix);identifier_path='/'.join(parts[:index+1]);leaf=len(parts)==index+1
        item=groups.setdefault(identifier_path,{'id':identifier_path,'name':parts[index],'kind':'tensor' if leaf else 'group',
            'tensor_count':0,'parameters':0,'bytes':0,'unknown_tensor_bytes':0,'has_children':not leaf})
        item['tensor_count']+=1;item['parameters']+=row['parameters']
        if row['bytes'] is None:item['unknown_tensor_bytes']+=1
        else:item['bytes']+=row['bytes']
        if leaf:item['tensor']=row['name']
    items=sorted(groups.values(),key=lambda entry:entry['id'])
    return {'model_id':identifier,'role':role,'parent':parent,'items':copy.deepcopy(items[offset:offset+limit]),'total':len(items),
            'offset':offset,'limit':limit,'graph_type':'stored-tensor-hierarchy','note':TREE_NOTE}


def graph(identifier,role,offset=0,limit=100):
    _paging(offset,limit);value=_load(identifier,role);graph=value.get('graph')
    if graph is None:return {'model_id':identifier,'role':role,'supported':False,'nodes':[],'edges':[],'note':'This component stores weights/configuration, not a serialized computation graph. '+TREE_NOTE}
    nodes=graph['nodes'];selected=nodes[offset:offset+limit];producer={}
    for node in nodes:
        for name in node['outputs']:
            if not name:continue
            if name in producer:raise ValueError('Duplicate ONNX output values make this graph ambiguous')
            producer[name]=node['id']
    edges=[{'source':producer[name],'target':node['id'],'value':name} for node in selected for name in node['inputs'] if name in producer]
    return {'model_id':identifier,'role':role,'supported':True,'graph_type':'onnx-main-graph','name':graph['name'],
        'nodes':copy.deepcopy(selected),'edges':edges,'values':copy.deepcopy(graph['values'][:200]),'total':len(nodes),'offset':offset,'limit':limit,
        'note':'Actual serialized ONNX main-graph connections. Shapes are declared metadata, not inferred activations. Nested graphs/functions and large attribute arrays are omitted here; use the full ONNX viewer.'}


def _canvas_target(identifier,role=None,parent=''):
    return {'modelId':identifier,'role':role,'parent':parent}


def _canvas_file(component):
    """Manifest identity plus a size/stat check, without hashing all weights."""
    result={'role':component['role'],'path':component['path'],'bytes':component['bytes'],
            'registered_sha256':component['sha256'],
            'integrity_check':'Canonical registered path and byte size checked; no full-file hash or model execution.'}
    try:
        path=REGISTRY.local_path(component['path']);stat=path.stat()
        if not path.is_file() or stat.st_size!=component['bytes']:raise ValueError('Registered file is missing or its byte size changed')
        result.update(installed=True,modified_ns=stat.st_mtime_ns)
    except (OSError,ValueError):
        result.update(installed=False,note='Registered file is unavailable or changed; metadata is from its manifest only.')
    return result


def canvas(identifier,role=None,parent='',query='',offset=0,limit=48):
    """Bounded workspace for every registered model; never invent dataflow.

    Root nodes are actual manifest components (or declared pipeline stages).
    Component drill-down uses the same safe tensor parsers as the explorer.
    Opaque checkpoints retain an honest manifest page, never a pickle parser.
    ``@root`` is the renderer-created current context node, not an execution op.
    """
    _paging(offset,limit)
    if not isinstance(parent,str) or len(parent)>2048 or '\\' in parent or '\0' in parent:raise ValueError('Invalid tensor group')
    if not isinstance(query,str) or len(query)>200:raise ValueError('Canvas search is limited to 200 characters')
    if role is not None and (not isinstance(role,str) or not role):raise ValueError('Invalid registered component role')
    _,models,state=REGISTRY.manifests()
    if identifier not in models:raise ValueError('Unknown registered model')
    model=models[identifier];root_target=_canvas_target(identifier)
    breadcrumbs=[{'id':'@model','label':model['name'],'target':root_target}]
    details={'model_id':identifier,'architecture':model['architecture'],'adapter':model['adapter'],
             'description':model.get('description',''),'license':model.get('license'),
             'provenance':_json_safe(model.get('provenance',{})),
             'enabled_for_new_tasks':bool(state['enabled'].get(identifier,model.get('enabled',True)))}
    result={'model_id':identifier,'role':role,'parent':parent,'query':query,'kind':'manifest',
            'title':model['name'],'description':'Registered model components. Lines show containment, not runtime dataflow.',
            'breadcrumbs':breadcrumbs,'nodes':[],'edges':[],'total':0,'offset':offset,'limit':limit,
            'details':details,'scope':SCOPE,'capabilities':{'hierarchy':False,'tensors':False,'onnx_graph':False}}
    if role is None:
        if parent:raise ValueError('Choose a component before a tensor group')
        nodes=[]
        if model['adapter']=='pipeline':
            result.update(kind='pipeline',description='Actual configured stage-to-model references. Lines do not claim execution order or tensor dataflow.')
            for stage,model_id in model['execution'].get('components',{}).items():
                referenced=models.get(model_id)
                metadata={'stage':stage,'model_id':model_id,'registered':referenced is not None}
                if referenced:
                    installed,_=REGISTRY.available(referenced)
                    metadata.update(name=referenced['name'],architecture=referenced['architecture'],installed=installed)
                nodes.append({'id':'stage:'+stage,'label':stage,'kind':'stage','expandable':referenced is not None,
                              'metadata':metadata,**({'target':_canvas_target(model_id)} if referenced else {})})
        else:
            for component in model['components']:
                metadata=_canvas_file(component)
                nodes.append({'id':'component:'+component['role'],'label':component['role'],'kind':'component',
                              'expandable':metadata['installed'],'metadata':metadata,
                              **({'target':_canvas_target(identifier,component['role'])} if metadata['installed'] else {})})
        needle=query.casefold()
        if needle:nodes=[node for node in nodes if needle in (node['label']+' '+json.dumps(node['metadata'],ensure_ascii=False)).casefold()]
        result.update(nodes=nodes[offset:offset+limit],total=len(nodes))
        relation='Configured stage' if result['kind']=='pipeline' else 'Contains'
        result['edges']=[{'source':'@root','target':node['id'],'label':relation} for node in result['nodes']]
        return result

    # Load only the selected component. A model with many GB of registered
    # weights can open its component map without parsing every weight header.
    model,component,path,stat=_component(identifier,role)
    value=_load(identifier,role);rows=value['rows'];details.update(_canvas_file(component))
    details.update(format=value['format'],configuration=copy.deepcopy(value.get('configuration',{})),
                   tensor_count=len(rows) if rows else None,stored_parameters=sum(row['parameters'] for row in rows) if rows else None,
                   compression=value.get('compression'),shape_order=value.get('shape_order'),
                   integrity=copy.deepcopy(value['integrity']),warnings=copy.deepcopy(value.get('warnings',[])))
    result['capabilities']={'hierarchy':bool(rows),'tensors':bool(rows),'onnx_graph':bool(value.get('graph'))}
    breadcrumbs.append({'id':'@component','label':role,'target':_canvas_target(identifier,role)})
    parts=[part for part in parent.split('/') if part]
    if '/'.join(parts)!=parent:raise ValueError('Use a canonical stored tensor group')
    for index,part in enumerate(parts):
        group='/'.join(parts[:index+1])
        breadcrumbs.append({'id':'group:'+group,'label':part,'target':_canvas_target(identifier,role,group)})
    result['title']=parts[-1] if parts else role
    if not rows:
        if parent:raise ValueError('This component has no safely readable stored tensor groups')
        result['description']=value.get('note') or 'Registered configuration metadata. No computation graph or tensor arrays are loaded.'
        if value.get('graph'):
            result['description']='This ONNX graph has no stored tensor descriptors. Open its computation graph to inspect actual operators.'
            details['operator_count']=len(value['graph']['nodes'])
        # Keep one selectable, real component identity instead of presenting a
        # fabricated layer graph for opaque .pt/.pth/.bin or auxiliary files.
        nodes=[{'id':'registered-component','label':role,'kind':'component','expandable':False,
                'metadata':copy.deepcopy(details)}]
        if query and query.casefold() not in (role+' '+json.dumps(details,ensure_ascii=False)).casefold():nodes=[]
        result.update(nodes=nodes[offset:offset+limit],total=len(nodes))
        return result

    result['kind']='containment';result['description']=TREE_NOTE
    if parent and not any(row['layer']==parent or row['layer'].startswith(parent+'/') for row in rows):raise ValueError('Unknown stored tensor group')
    if query:
        found=tensors(identifier,role,query,offset,limit);items=found['items']
        result['nodes']=[{'id':'tensor:'+item['name'],'label':item['name'],'kind':'tensor','expandable':False,'metadata':item} for item in items]
        # A search spans the whole selected component, matching the tensor
        # table. Its root breadcrumb remains the component, not a false group.
        result.update(parent='',title=role+' search',breadcrumbs=breadcrumbs[:2],total=found['total'])
        result['description']='Matching stored tensors in this component. Lines show containment, not execution or attention connections.'
    else:
        found=hierarchy(identifier,role,parent,offset,limit);nodes=[]
        for item in found['items']:
            metadata=copy.deepcopy(item)
            if item['kind']=='tensor':
                actual=next((row for row in rows if row['name']==item.get('tensor')),None)
                if actual is not None:metadata.update(copy.deepcopy(actual))
            nodes.append({'id':'group:'+item['id'],'label':item['name'],'kind':item['kind'],
                          'expandable':bool(item['has_children']),'metadata':metadata,
                          **({'target':_canvas_target(identifier,role,item['id'])} if item['has_children'] else {})})
        result.update(nodes=nodes,total=found['total'])
    result['edges']=[{'source':'@root','target':node['id'],'label':'Contains'} for node in result['nodes']]
    return result
