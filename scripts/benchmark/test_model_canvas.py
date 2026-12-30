"""Every registered model has an honest, bounded canvas without inference."""
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
import model_graph as graph
import test_model_graph as fixtures


class CanvasTests(unittest.TestCase):
    setUp=fixtures.GraphTests.setUp
    tearDown=fixtures.GraphTests.tearDown
    register=fixtures.GraphTests.register

    def test_disabled_registered_model_opens_actual_components_without_parsing_weights(self):
        self.register('model.safetensors',fixtures.safetensors())
        with mock.patch.object(graph,'_load',side_effect=AssertionError('Root must not parse weights')):
            page=graph.canvas('fixture-model')
        self.assertEqual(page['kind'],'manifest');self.assertEqual(page['total'],1)
        self.assertFalse(page['details']['enabled_for_new_tasks'])
        node=page['nodes'][0];self.assertEqual(node['metadata']['bytes'],len(fixtures.safetensors()))
        self.assertEqual(node['metadata']['registered_sha256'],hashlib.sha256(fixtures.safetensors()).hexdigest())
        self.assertEqual(node['target'],{'modelId':'fixture-model','role':'weights','parent':''})
        self.assertEqual(page['edges'],[{'source':'@root','target':'component:weights','label':'Contains'}])

    def test_safe_stored_hierarchy_drills_to_real_tensor_and_breadcrumb_targets(self):
        self.register('model.safetensors',fixtures.safetensors())
        root=graph.canvas('fixture-model','weights');node=root['nodes'][0]
        self.assertEqual(node['label'],'layers');self.assertTrue(node['expandable'])
        layer=graph.canvas('fixture-model','weights','layers/0')
        self.assertEqual(layer['kind'],'containment')
        self.assertEqual([n['label'] for n in layer['nodes']],['bias','weight'])
        weight=layer['nodes'][1]
        self.assertFalse(weight['expandable']);self.assertNotIn('target',weight)
        self.assertEqual(weight['metadata']['shape'],[2,2]);self.assertEqual(weight['metadata']['dtype'],'F32')
        self.assertEqual(layer['breadcrumbs'][-1]['target']['parent'],'layers/0')
        self.assertTrue(layer['capabilities']['tensors']);self.assertFalse(layer['capabilities']['onnx_graph'])
        self.assertIn('not proven runtime layers',layer['description'])

    def test_tensor_search_pages_actual_descriptors_not_guessed_edges(self):
        self.register('model.safetensors',fixtures.safetensors())
        page=graph.canvas('fixture-model','weights',query='weight',offset=1,limit=1)
        self.assertEqual(page['total'],2);self.assertEqual(len(page['nodes']),1)
        self.assertEqual(page['nodes'][0]['metadata']['name'],'layers.1.weight')
        self.assertEqual(page['nodes'][0]['metadata']['shape'],[2,2])
        self.assertEqual(page['edges'][0]['label'],'Contains')
        self.assertEqual(page['breadcrumbs'][-1]['target']['parent'],'')

    def test_gguf_without_extension_has_actual_quantized_tensor_groups(self):
        self.register('sha256-real-blob',fixtures.gguf())
        page=graph.canvas('fixture-model','weights','vision/blocks/0')
        self.assertEqual(page['details']['format'],'GGUF')
        self.assertEqual(page['nodes'][0]['metadata']['dtype'],'Q4_0')
        self.assertEqual(page['details']['configuration']['general.architecture'],'clip')
        self.assertEqual(page['nodes'][0]['metadata']['bytes'],36)

    def test_onnx_retains_computation_capability_without_returning_weights(self):
        self.register('model.onnx',fixtures.onnx(1024))
        page=graph.canvas('fixture-model','weights')
        self.assertTrue(page['capabilities']['onnx_graph']);self.assertTrue(page['capabilities']['hierarchy'])
        self.assertEqual(page['nodes'][0]['label'],'encoder')
        serialized=json.dumps(page)
        self.assertNotIn('raw_data',serialized);self.assertNotIn('tensor_values',serialized)
        self.assertIn('No tensor arrays',page['scope'])

    def test_opaque_checkpoint_is_visible_with_manifest_identity_without_pickle(self):
        data=b'cos\nsystem\n(S"never execute"\ntR.'
        self.register('generator.pt',data)
        with mock.patch('pickle.loads',side_effect=AssertionError('No pickle')):
            page=graph.canvas('fixture-model','weights')
        self.assertEqual(page['kind'],'manifest');self.assertEqual(page['total'],1)
        self.assertEqual(page['nodes'][0]['metadata']['format'],'PyTorch checkpoint')
        self.assertIsNone(page['details']['tensor_count']);self.assertIsNone(page['details']['stored_parameters'])
        self.assertEqual(page['details']['registered_sha256'],hashlib.sha256(data).hexdigest())
        self.assertFalse(page['capabilities']['hierarchy']);self.assertFalse(page['nodes'][0]['expandable'])
        self.assertIn('No pickle',page['description']);self.assertEqual(page['edges'],[])
        self.assertEqual(graph.canvas('fixture-model','weights',query='PyTorch')['total'],1)
        self.assertEqual(graph.canvas('fixture-model','weights',query='no-match')['nodes'],[])
        self.assertEqual(graph.canvas('fixture-model','weights',offset=1)['nodes'],[])

    def test_pipeline_links_exact_declared_models_without_fake_execution_order(self):
        self.register('model.safetensors',fixtures.safetensors())
        manifest=self.root/'configs/model-registry.json'
        value=json.loads(manifest.read_text(encoding='utf-8'))
        value['models'].append({'id':'pipeline-fixture','name':'Fixture pipeline','adapter':'pipeline',
            'architecture':'declared-pipeline','kinds':['pipeline'],'execution':{'components':{'image':'fixture-model','music':'missing-model'}},
            'components':[],'tuning_schema':{},'tuning_defaults':{}})
        manifest.write_text(json.dumps(value),encoding='utf-8')
        page=graph.canvas('pipeline-fixture')
        self.assertEqual(page['kind'],'pipeline');self.assertEqual(page['total'],2)
        self.assertEqual(page['nodes'][0]['target'],{'modelId':'fixture-model','role':None,'parent':''})
        self.assertFalse(page['nodes'][1]['expandable']);self.assertNotIn('target',page['nodes'][1])
        self.assertEqual([edge['label'] for edge in page['edges']],['Configured stage','Configured stage'])
        self.assertTrue(all(edge['source']=='@root' for edge in page['edges']))
        self.assertIn('do not claim execution order',page['description'])
        self.assertEqual(graph.canvas('pipeline-fixture',query='image')['total'],1)
        self.assertEqual(graph.canvas('pipeline-fixture',query='no-match')['nodes'],[])

    def test_component_search_and_paging_is_bounded(self):
        self.register('model.safetensors',fixtures.safetensors())
        self.assertEqual(graph.canvas('fixture-model',query='weights')['total'],1)
        self.assertEqual(graph.canvas('fixture-model',query='no-match')['nodes'],[])
        self.assertEqual(graph.canvas('fixture-model',offset=1)['nodes'],[])
        for kwargs in ({'limit':201},{'offset':-1},{'query':'x'*201},{'query':[]},{'parent':'x'*2049},{'parent':'x'}, {'role':''}):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):graph.canvas('fixture-model',**kwargs)

    def test_metadata_size_paths_and_group_membership_cannot_be_bypassed(self):
        path=self.register('model.safetensors',fixtures.safetensors())
        for role,parent in (('../private',''),('weights','not/stored'),('weights','layers//0'),('weights','/layers'),('weights','layers\\0')):
            with self.subTest(role=role,parent=parent),self.assertRaises(ValueError):graph.canvas('fixture-model',role,parent)
        path.write_bytes(path.read_bytes()+b'x')
        root=graph.canvas('fixture-model');self.assertFalse(root['nodes'][0]['expandable'])
        self.assertFalse(root['nodes'][0]['metadata']['installed'])
        with self.assertRaises(ValueError):graph.canvas('fixture-model','weights')
        with self.assertRaises(ValueError):graph.canvas('not-registered')


if __name__=='__main__':unittest.main()
