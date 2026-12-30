"""Real stored hierarchies/ONNX edges, bounded parsing, no model execution."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
from software_fixtures import rewrite_fixture, temporary_directory
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
import model_graph as graph
import model_inspector
from model_registry import ModelRegistry


def safetensors():
    header={};at=0
    for name,shape,dtype,size in [('layers.0.weight',[2,2],'F32',16),('layers.0.bias',[2],'F32',8),('layers.1.weight',[2,2],'F16',8)]:
        header[name]={'shape':shape,'dtype':dtype,'data_offsets':[at,at+size]};at+=size
    encoded=json.dumps(header,separators=(',',':')).encode()
    return struct.pack('<Q',len(encoded))+encoded+b'\0'*at


def gguf():
    def text(value):raw=value.encode();return struct.pack('<Q',len(raw))+raw
    metadata=text('general.architecture')+struct.pack('<I',8)+text('clip')
    first=text('vision.blocks.0.weight')+struct.pack('<IQQIQ',2,32,2,2,0)
    second=text('vision.blocks.1.bias')+struct.pack('<IQIQ',1,2,0,64)
    header=b'GGUF'+struct.pack('<IQQ',3,2,1)+metadata+first+second
    return header+b'\0'*((-len(header))%32)+b'\0'*72


def varint(value):
    raw=bytearray()
    while value>127:raw.append((value&127)|128);value>>=7
    return bytes(raw)+bytes([value])
def message(number,value):return varint(number*8+2)+varint(len(value))+value
def integer(number,value):return varint(number*8)+varint(value)
def text(number,value):return message(number,value.encode())
def onnx(raw_bytes=2*1024**2):
    # Main graph has actual MatMul -> Relu dataflow and a large embedded weight
    # payload that the inspector must seek over, never materialize.
    initializer=integer(1,raw_bytes//4)+integer(2,1)+text(8,'encoder.weight')+message(9,b'\0'*raw_bytes)
    matmul=text(1,'input')+text(1,'encoder.weight')+text(2,'hidden')+text(3,'projection')+text(4,'MatMul')
    relu=text(1,'hidden')+text(2,'output')+text(3,'activation')+text(4,'Relu')
    dimension=message(1,integer(1,1))+message(1,integer(1,2))
    input_info=text(1,'input')+message(2,message(1,integer(1,1)+message(2,dimension)))
    body=message(1,matmul)+message(1,relu)+text(2,'fixture')+message(5,initializer)+message(11,input_info)
    return integer(1,9)+text(2,'own fixture')+message(7,body)


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.temporary=temporary_directory();self.root=Path(self.temporary.name)
        (self.root/'configs').mkdir();(self.root/'models/fixtures').mkdir(parents=True)
        self.registry=ModelRegistry(self.root);self.patch=mock.patch.object(graph,'REGISTRY',self.registry);self.patch.start()
        with graph.LOCK:graph.CACHE.clear()
    def tearDown(self):
        self.patch.stop()
        with graph.LOCK:graph.CACHE.clear()
        self.temporary.cleanup()
    def register(self,name,data,role='weights'):
        path=self.root/'models/fixtures'/name;path.write_bytes(data)
        entry={'id':'fixture-model','name':'Fixture model','adapter':'comfy_image','architecture':'fixture',
            'kinds':['image'],'execution':{'checkpoint':name},'components':[{'role':role,'path':path.relative_to(self.root).as_posix(),
            'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}],'tuning_schema':{},'tuning_defaults':{},'enabled':False}
        (self.root/'configs/model-registry.json').write_text(json.dumps({'version':1,'defaults':{'image':'fixture-model'},'models':[entry]}),encoding='utf-8')
        return path

    def test_safetensors_actual_groups_search_shapes_counts_and_weights_only(self):
        self.register('model.safetensors',safetensors())
        overview=graph.overview('fixture-model');component=overview['components'][0]
        self.assertEqual(component['tensor_count'],3);self.assertEqual(component['stored_parameters'],10)
        self.assertEqual(component['stored_tensor_bytes'],32);self.assertEqual(component['weights_only']['fp32_bytes'],40)
        self.assertIn('full-file SHA256 is not reverified',component['integrity']['check'])
        root=graph.hierarchy('fixture-model','weights');self.assertEqual(root['items'][0]['name'],'layers')
        layer=graph.hierarchy('fixture-model','weights','layers/0')
        self.assertEqual([row['name'] for row in layer['items']],['bias','weight'])
        self.assertEqual(sum(row['parameters'] for row in layer['items']),6)
        page=graph.tensors('fixture-model','weights','f16',limit=1)
        self.assertEqual(page['total'],1);self.assertEqual(page['items'][0]['shape'],[2,2])
        self.assertFalse(graph.graph('fixture-model','weights')['supported'])

    def test_gguf_projector_architecture_and_quantized_bytes_are_not_runtime_gated(self):
        self.register('sha256-unextended-blob',gguf())
        component=graph.overview('fixture-model')['components'][0]
        self.assertEqual(component['format'],'GGUF');self.assertEqual(component['configuration']['general.architecture'],'clip')
        self.assertEqual(component['stored_parameters'],66);self.assertEqual(component['stored_tensor_bytes'],44)
        rows=graph.tensors('fixture-model','weights')['items']
        self.assertEqual(rows[0]['dtype'],'Q4_0');self.assertEqual(rows[0]['bytes'],36)
        self.assertEqual(rows[0]['storage_span_bytes'],64);self.assertEqual(rows[0]['shape'],[32,2])

    def test_onnx_stream_skips_large_weights_and_reports_only_actual_edges(self):
        self.register('model.onnx',onnx());read=graph._Proto.read;requested=[]
        def watched(instance,count):requested.append(count);return read(instance,count)
        with mock.patch.object(graph._Proto,'read',watched):component=graph.overview('fixture-model')['components'][0]
        self.assertEqual(component['format'],'ONNX');self.assertEqual(component['operator_count'],2)
        self.assertEqual(component['stored_tensor_bytes'],2*1024**2)
        self.assertLess(sum(requested),65536);self.assertLess(max(requested),8192)
        actual=graph.graph('fixture-model','weights')
        self.assertEqual(actual['edges'],[{'source':'0','target':'1','value':'hidden'}])
        self.assertEqual(actual['values'][0]['shape'],[1,2])
        self.assertEqual(actual['nodes'][0]['op_type'],'MatMul')

    def test_pickle_and_runtime_binaries_remain_explicitly_unsupported(self):
        self.register('unsafe.pt',b'cos\nsystem\n(S"must never execute"\ntR.')
        with mock.patch('pickle.loads',side_effect=AssertionError('Never deserialize a checkpoint')):
            component=graph.overview('fixture-model')['components'][0]
        self.assertFalse(component['supported']);self.assertEqual(component['views'],[])
        self.assertIn('No pickle',component['note'])

    def test_onnx_unpacked_integer_payload_bytes_and_parent_boundaries(self):
        initializer=integer(1,2)+integer(2,7)+text(8,'counter')+integer(7,1)+integer(7,256)
        self.register('model.onnx',message(7,message(5,initializer)))
        item=graph.tensors('fixture-model','weights')['items'][0]
        self.assertEqual(item['bytes'],3);self.assertEqual(item['logical_bytes'],16)
        # A scalar varint cannot consume bytes beyond its enclosing message.
        self.register('bad.onnx',message(7,message(5,b'\x08\x80'))+b'\x01')
        result=graph.overview('fixture-model')['components'][0]
        self.assertFalse(result['supported']);self.assertIn('enclosing',result['note'])

    def test_paging_role_guards_registered_size_and_malformed_headers(self):
        path=self.register('model.safetensors',safetensors())
        with self.assertRaises(ValueError):graph.tensors('fixture-model','../private')
        with self.assertRaises(ValueError):graph.tensors('fixture-model','weights',limit=201)
        with self.assertRaises(ValueError):graph.tensors('fixture-model','weights',offset=-1)
        with self.assertRaises(ValueError):graph.tensors('fixture-model','weights',query='x'*201)
        path.write_bytes(path.read_bytes()+b'x')
        with self.assertRaises(ValueError):graph.tensors('fixture-model','weights')
        self.register('bad.safetensors',struct.pack('<Q',graph.MAX_HEADER+1)+b'{}')
        result=graph.overview('fixture-model')['components'][0]
        self.assertFalse(result['supported']);self.assertIn('bounded',result['note'])

    def test_cache_reuses_metadata_but_invalidates_after_a_file_stat_change(self):
        path=self.register('model.safetensors',safetensors());original=graph._safetensors
        with mock.patch.object(graph,'_safetensors',wraps=original) as parsed:
            graph.tensors('fixture-model','weights');graph.hierarchy('fixture-model','weights')
            self.assertEqual(parsed.call_count,1)
            changed=bytearray(path.read_bytes());changed[-1]=1;rewrite_fixture(path, changed)
            graph.tensors('fixture-model','weights');self.assertEqual(parsed.call_count,2)

    def test_compact_inspector_keeps_original_sample_contract(self):
        self.register('model.safetensors',safetensors())
        value=model_inspector.inspect('fixture-model')
        self.assertEqual(value['model_id'],'fixture-model');self.assertTrue(value['explorer']['available'])
        self.assertEqual(set(value['components'][0]['sample_tensors'][0]),{'name','shape','dtype'})


if __name__=='__main__':unittest.main()
