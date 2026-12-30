"""Registry controls, immutable bindings and bounded data-only model imports."""
import copy
import contextlib
import hashlib
import io
import json
import math
from pathlib import Path
import sys
import tempfile
from software_fixtures import rewrite_fixture, temporary_directory
import struct
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
from model_registry import ModelRegistry
from model_imports import ModelImports,inspect_sdxl


class RegistryTests(unittest.TestCase):
    def setUp(self):
        # Adapter/native-hardware admission is exercised in the platform suite;
        # these registry tests check bindings, hashes and import boundaries on
        # every CI runner, including Intel Macs without a Comfy MPS runtime.
        self.stack=contextlib.ExitStack();self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch('model_capabilities.require_supported',return_value={'supported':True}))
        self.stack.enter_context(mock.patch('model_capabilities.model_capability',return_value={'supported':True,'reason':None}))
        self.stack.enter_context(mock.patch('model_imports.shutil.disk_usage',return_value=mock.Mock(free=200*1024**3)))
        self.temporary=temporary_directory();self.root=Path(self.temporary.name)
        self.path=self.root/'models/image/checkpoints/base.safetensors';self.path.parent.mkdir(parents=True);self.path.write_bytes(b'own fixture weights')
        self.entry={'id':'fixture-sdxl','name':'Fixture SDXL','kinds':['image'],'adapter':'comfy_image','architecture':'sdxl',
            'execution':{'checkpoint':self.path.name},'components':[{'role':'checkpoint','path':self.path.relative_to(self.root).as_posix(),'bytes':self.path.stat().st_size,'sha256':hashlib.sha256(self.path.read_bytes()).hexdigest()}],
            'tuning_schema':{'steps':{'type':'int','min':1,'max':40},'cfg':{'type':'number','min':0,'max':10}},'tuning_defaults':{'steps':4,'cfg':1},
            'enabled':True,'inference_tested':False,'limits':{'width_max':1024,'height_max':1024}}
        (self.root/'configs').mkdir();self.catalog=self.root/'configs/model-registry.json';self.write_catalog()
        self.registry=ModelRegistry(self.root);self.imports=ModelImports(self.registry)

    def tearDown(self):self.temporary.cleanup()
    def write_catalog(self):self.catalog.write_text(json.dumps({'version':1,'defaults':{'image':self.entry['id']},'models':[self.entry]}),encoding='utf-8')

    def test_selection_captures_effective_tuning_without_mutating_the_request(self):
        request={'model_id':'fixture-sdxl','tuning':{'steps':8},'prompt':'Keep My Words','width':768,'height':768}
        before=copy.deepcopy(request);selected=self.registry.validate_selection('image',request)
        self.assertEqual(request,before);self.assertEqual(selected['tuning'],{'steps':8,'cfg':1})
        self.assertEqual(self.registry.verify_selection(selected),selected)
        self.assertTrue(self.registry.public_catalog()['models'][0]['available'])
        with self.assertRaises(ValueError):self.registry.resolve('text','fixture-sdxl')
        with self.assertRaises(ValueError):self.registry.resolve('image',tuning={'steps':False})
        with self.assertRaises(ValueError):self.registry.resolve('image',tuning={'cfg':float('nan')})
        with self.assertRaises(ValueError):self.registry.resolve('image',tuning={'node_graph':{}})
        with self.assertRaises(ValueError):self.registry.validate_selection('image',{'width':2048})

    def test_disable_is_persistent_preserves_weights_and_captured_jobs_remain_verifiable(self):
        selected=self.registry.resolve('image');original=self.path.read_bytes()
        self.registry.set_enabled('fixture-sdxl',False)
        with self.assertRaises(ValueError):ModelRegistry(self.root).resolve('image')
        self.assertEqual(self.registry.verify_selection(selected),selected)
        self.assertEqual(self.path.read_bytes(),original)
        self.registry.set_enabled('fixture-sdxl',True);self.assertTrue(self.registry.resolve('image'))

    def test_display_metadata_changes_do_not_change_binding_but_inference_rules_do(self):
        selected=self.registry.resolve('image');self.entry['name']='Readable renamed model';self.entry['inference_tested']=True;self.write_catalog()
        self.assertEqual(self.registry.verify_selection(selected)['name'],'Readable renamed model')
        self.entry['tuning_defaults']['steps']=5;self.write_catalog()
        with self.assertRaises(ValueError):self.registry.verify_selection(selected)

    def test_integrity_check_detects_same_length_weight_changes_and_ignores_request_execution(self):
        selected=self.registry.resolve('image');selected['execution']['checkpoint']='evil.py'
        self.assertEqual(self.registry.verify_selection(selected)['execution']['checkpoint'],self.path.name)
        rewrite_fixture(self.path, b'x'*self.path.stat().st_size)
        with self.assertRaises(ValueError):self.registry.verify_selection(selected)

    def test_compatible_import_cannot_change_adapter_code_paths_schema_or_existing_id(self):
        new=self.path.with_name('second.safetensors');new.write_bytes(b'Own new weights')
        component={'role':'checkpoint','path':new.relative_to(self.root).as_posix(),'bytes':new.stat().st_size,'sha256':hashlib.sha256(new.read_bytes()).hexdigest()}
        overrides={'id':'new-sdxl','name':'My model','execution':{'checkpoint':new.name},'components':[component],'license':'My local-use license'}
        imported=self.registry.import_manifest('fixture-sdxl',overrides)
        self.assertFalse(imported['inference_tested']);self.assertEqual(self.registry.resolve('image','new-sdxl')['components'],[component])
        for bad in ({**overrides,'id':'fixture-sdxl'},{**overrides,'id':'other','command':'cmd.exe'},
                    {**overrides,'id':'other','execution':{'checkpoint':'../evil.py'}},
                    {**overrides,'id':'other','execution':{'checkpoint':'wrong.safetensors'}}):
            with self.assertRaises(ValueError):self.registry.import_manifest('fixture-sdxl',bad)
        for value in ('../personal.dat','C:/Windows/private.dat','models/../../private','models\\bad.py'):
            with self.assertRaises(ValueError):self.registry.local_path(value)

    def test_streamed_import_uses_opaque_session_and_preserves_existing_weights(self):
        selected=self.imports.prepare_import('fixture-sdxl');original=self.path.read_bytes();data=b'fixture import bytes long enough for the upload contract'
        with mock.patch('model_imports.inspect_sdxl',return_value={'format':'safetensors','architecture':'sdxl'}) as checked:
            received=self.imports.receive_import(selected['id'],'checkpoint','../../untrusted-name.safetensors',len(data),io.BytesIO(data))
        self.assertEqual(received['sha256'],hashlib.sha256(data).hexdigest());checked.assert_called_once()
        imported=self.imports.commit_import(selected['id'],{'id':'uploaded-sdxl','name':'Uploaded SDXL','license':'Local-use rights recorded'})
        self.assertEqual(self.registry.resolve('image','uploaded-sdxl')['id'],imported['id'])
        self.assertEqual(self.path.read_bytes(),original)
        path=self.root/imported['components'][0]['path'];self.assertEqual(path.read_bytes(),data)
        with self.assertRaises(ValueError):self.imports.commit_import(selected['id'],{'id':'duplicate','name':'Duplicate','license':'MIT'})

    def test_pickle_upload_bad_session_and_incomplete_checkpoint_never_register(self):
        selected=self.imports.prepare_import('fixture-sdxl')
        with self.assertRaises(ValueError):self.imports.receive_import(selected['id'],'checkpoint','unsafe.pth',100,io.BytesIO(b'pickle'))
        with self.assertRaises(ValueError):self.imports.receive_import(selected['id'],'checkpoint','bad.safetensors',64,io.BytesIO(b'x'*64))
        with self.assertRaises(ValueError):self.imports.receive_import('../outside','checkpoint','bad.safetensors',64,io.BytesIO(b'x'*64))
        self.assertIsNone(self.imports.session(selected['id'])['file'])
        self.assertEqual(len(self.registry.public_catalog()['models']),1)

    def test_complete_sdxl_header_and_payload_spans_match_the_reviewed_import_family(self):
        # Sparse fixture validates the real SDXL dimensions and complete payload
        # bounds without needing any installed/proprietary model bytes.
        shapes={
            'conditioner.embedders.0.transformer.text_model.embeddings.token_embedding.weight':[49408,768],
            'conditioner.embedders.1.model.token_embedding.weight':[49408,1280],
            'first_stage_model.decoder.conv_out.weight':[3,128,3,3],
            'model.diffusion_model.input_blocks.0.0.weight':[320,4,3,3],
        }
        header={};offset=0
        for name,shape in shapes.items():
            end=offset+math.prod(shape)
            header[name]={'dtype':'U8','shape':shape,'data_offsets':[offset,end]};offset=end
        encoded=json.dumps(header).encode('utf-8');fixture=self.root/'complete-sdxl.safetensors'
        with fixture.open('wb') as stream:
            stream.write(struct.pack('<Q',len(encoded)));stream.write(encoded)
            stream.seek(offset-1,1);stream.write(b'\0')
        self.assertEqual(inspect_sdxl(fixture),{'format':'safetensors','architecture':'sdxl','tensor_count':4})
        with fixture.open('r+b') as stream:stream.truncate(fixture.stat().st_size-1)
        with self.assertRaisesRegex(ValueError,'Tensor data'):inspect_sdxl(fixture)


if __name__=='__main__':unittest.main()
