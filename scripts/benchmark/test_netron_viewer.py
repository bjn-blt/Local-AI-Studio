"""Registered graph/static serving boundaries; no model execution or UI."""
import contextlib
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from software_fixtures import rewrite_fixture, temporary_directory
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
import netron_viewer as viewer


class Registry:
    def __init__(self,root,entries):self.root=root;self.entries=entries
    def manifests(self):return {},{'test-model':{'components':self.entries}},{}
    def local_path(self,value):
        path=self.root/value
        if path.resolve()!=path.absolute() or not path.is_relative_to(self.root/'models'):raise ValueError('Model path changed')
        return path


class ViewerTests(unittest.TestCase):
    def setUp(self):
        self.temporary=temporary_directory();self.root=Path(self.temporary.name)
        self.path=self.root/'models/test.onnx';self.path.parent.mkdir();self.path.write_bytes(b'\x08\x08\x3a\x02\x12\x00')
        self.entry={'role':'model','path':'models/test.onnx','bytes':self.path.stat().st_size,'sha256':hashlib.sha256(self.path.read_bytes()).hexdigest()}
        self.stack=contextlib.ExitStack();self.stack.enter_context(mock.patch.object(viewer,'REGISTRY',Registry(self.root,[self.entry])))
        self.stack.enter_context(mock.patch.object(viewer.psutil,'virtual_memory',return_value=type('Memory',(),{'available':4*1024**3})()))
        viewer._cache.clear()
    def tearDown(self):self.stack.close();self.temporary.cleanup()
    def test_only_registered_onnx_component_is_readable(self):
        self.assertEqual(viewer.component('test-model','model'),self.path)
        for identifier,role in [('unknown-model','model'),('test-model','voices'),('../private','model'),('test-model','../model')]:
            with self.subTest(identifier=identifier,role=role),self.assertRaises(ValueError):viewer.component(identifier,role)
        self.entry['path']='models/private.py'
        with self.assertRaises(ValueError):viewer.component('test-model','model')
    def test_changed_same_size_bytes_fail_hash_validation(self):
        viewer.component('test-model','model');rewrite_fixture(self.path, b'x'*self.entry['bytes'])
        with self.assertRaises(ValueError):viewer.component('test-model','model')
    def test_memory_and_size_guards_do_not_start_jobs(self):
        with mock.patch.object(viewer.psutil,'virtual_memory',return_value=type('Memory',(),{'available':1024**3})()):
            with self.assertRaisesRegex(ValueError,'2 GiB'):viewer.component('test-model','model')
        self.entry['bytes']=viewer.MAX_MODEL_BYTES+1
        with self.assertRaisesRegex(ValueError,'384 MiB'):viewer.component('test-model','model')
    def test_html_embeds_only_fixed_model_endpoint_and_local_assets(self):
        source=self.root/'index.html';source.write_text('<html><head><meta name="version" content="9.3.2"><title>Netron</title><link href="grapher.css"><script src="index.js"></script><a href="https://example.com">Docs</a></head></html>',encoding='utf-8')
        with mock.patch.object(viewer,'asset',return_value=source):body,headers=viewer.viewer('test-model','model')
        text=body.decode('utf-8');self.assertIn('/model-viewer-data/test-model/model/test.onnx',text);self.assertIn('/model-viewer-assets/index.js',text)
        self.assertNotIn('href="https://',text);self.assertIn("connect-src 'self'",headers['Content-Security-Policy']);self.assertIn("frame-ancestors 'self'",headers['Content-Security-Policy'])
        self.assertEqual(headers['Cache-Control'],'no-store');self.assertEqual(headers['X-Frame-Options'],'SAMEORIGIN')
        self.assertNotIn(str(self.root),text)
    def test_static_asset_allowlist_and_integrity(self):
        assets=self.root/'assets';assets.mkdir();path=assets/'browser.js';path.write_text('// fixture',encoding='utf-8')
        entry={'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
        with mock.patch.object(viewer,'ASSET_ROOT',assets),mock.patch.object(viewer,'_asset_manifest',{'browser.js':entry}):
            self.assertEqual(viewer.asset('browser.js'),path)
            for name in ('../private.py','private.py','browser.js/other','C:\\private.txt'):
                with self.subTest(name=name),self.assertRaises(ValueError):viewer.asset(name)
            rewrite_fixture(path, b'// changed')
            with self.assertRaises(ValueError):viewer.asset('browser.js')


if __name__=='__main__':unittest.main()
