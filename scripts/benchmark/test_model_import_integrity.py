"""Reject corrupt GGUF payloads before import; no model runtime or live state."""
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
from software_fixtures import temporary_directory
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
from model_imports import ModelImports,inspect_gguf
from model_registry import ModelRegistry


def gguf(*,encoding=0,shape=(1,),offsets=None,truncate=False,architecture='qwen2'):
    def text(value):
        raw=value.encode('utf-8');return struct.pack('<Q',len(raw))+raw
    metadata=text('general.architecture')+struct.pack('<I',8)+text(architecture)
    offsets=offsets if offsets is not None else [index*32 for index in range(10)]
    descriptors=b''.join(text('blk.'+str(index)+'.weight')+struct.pack('<I',len(shape))+
        b''.join(struct.pack('<Q',dimension) for dimension in shape)+struct.pack('<IQ',encoding,offset)
        for index,offset in enumerate(offsets))
    header=b'GGUF'+struct.pack('<IQQ',3,10,1)+metadata+descriptors
    prefix=header+b'\0'*((-len(header))%32)
    # Known payloads are F32 scalars or one Q4_0 block per descriptor. Unknown
    # encodings still get a bounded placeholder payload, never model values.
    width=18 if encoding==2 else 4
    return prefix+(b'' if truncate else b'\0'*(max(offsets)+width))


class ImportIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temporary=temporary_directory();self.root=Path(self.temporary.name)
        self.path=self.root/'weights.gguf'
        self.disk=mock.patch('model_imports.shutil.disk_usage',return_value=mock.Mock(free=200*1024**3))
        self.disk.start();self.addCleanup(self.disk.stop)
    def tearDown(self):self.temporary.cleanup()
    def inspect(self,data):self.path.write_bytes(data);return inspect_gguf(self.path)

    def test_complete_aligned_float_and_quantized_payloads_are_accepted(self):
        self.assertEqual(self.inspect(gguf())['stored_parameters'],10)
        result=self.inspect(gguf(encoding=2,shape=(32,)))
        self.assertEqual(result['stored_parameters'],320)
        self.assertEqual(result['architecture'],'qwen2');self.assertFalse(result['vision'])

    def test_metadata_without_any_tensor_payload_is_rejected(self):
        # The previous duplicate parser accepted this complete metadata header
        # because each relative offset was below the total metadata-file size.
        with self.assertRaisesRegex(ValueError,'tensor data'):
            self.inspect(gguf(truncate=True))

    def test_overlapping_out_of_bounds_and_misaligned_descriptors_are_rejected(self):
        for offsets in ([0]*10,[index*32 for index in range(9)]+[10_000],
                        [index*32 for index in range(9)]+[289]):
            data=gguf(offsets=offsets)
            if offsets[-1]==10_000:data=data[:-100]
            with self.subTest(offsets=offsets),self.assertRaises(ValueError):self.inspect(data)

    def test_unknown_encoding_empty_dimensions_and_unsupported_architecture_are_rejected(self):
        for data in (gguf(encoding=4),gguf(shape=(0,)),gguf(architecture='unreviewed')):
            with self.subTest(bytes=len(data)),self.assertRaises(ValueError):self.inspect(data)

    def test_truncated_upload_is_removed_without_registering_or_changing_original(self):
        original=self.root/'models/llm/base.gguf';original.parent.mkdir(parents=True)
        original.write_bytes(gguf());original_hash=hashlib.sha256(original.read_bytes()).hexdigest()
        entry={'id':'fixture-text','name':'Fixture text','kinds':['text'],'adapter':'ollama','architecture':'gguf-qwen2',
            'execution':{'model':'fixture','digest':'a'*64,'vision':False},
            'components':[{'role':'model','path':original.relative_to(self.root).as_posix(),
                           'bytes':original.stat().st_size,'sha256':original_hash}],
            'tuning_schema':{},'tuning_defaults':{}}
        (self.root/'configs').mkdir()
        (self.root/'configs/model-registry.json').write_text(json.dumps({'version':1,'defaults':{'text':entry['id']},'models':[entry]}),encoding='utf-8')
        registry=ModelRegistry(self.root);imports=ModelImports(registry)
        session=imports.prepare_import(entry['id']);data=gguf(truncate=True)
        with self.assertRaises(ValueError):
            imports.receive_import(session['id'],'model','truncated.gguf',len(data),io.BytesIO(data))
        self.assertIsNone(imports.session(session['id'])['file'])
        self.assertEqual(list(imports.directory(session['id']).iterdir()),[])
        self.assertEqual(len(registry.public_catalog()['models']),1)
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(),original_hash)
        imports.release_import(session['id'])


if __name__=='__main__':unittest.main()
