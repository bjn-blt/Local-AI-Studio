"""Exercise the real HTTP handler without starting a queue, DB or listener."""
import ast
import http.server
import io
import json
import mimetypes
from pathlib import Path
import re
import tempfile
from software_fixtures import temporary_directory
import types
import unittest
from unittest.mock import patch
import urllib.parse

ROOT=Path(__file__).resolve().parents[2]
tree=ast.parse((ROOT/'scripts/automation/queue_server.py').read_text(encoding='utf-8'))
handler=next(node for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='Handler')
namespace={'http':http,'json':json,'urllib':urllib,'re':re,'mimetypes':mimetypes,'ROOT':ROOT,'BASE':'http://127.0.0.1:8002'}
exec(compile(ast.Module(body=[handler],type_ignores=[]),'queue-handler-fixture','exec'),namespace)


class Request(namespace['Handler']):
    def __init__(self,path,headers=None):
        self.path=path;self.headers={'Host':'127.0.0.1:8002',**(headers or {})};self.wfile=io.BytesIO();self.response_headers={};self.status=None
    def send_response(self,status):self.status=status
    def send_header(self,name,value):self.response_headers[name]=value
    def end_headers(self):pass
    def send_error(self,status):self.status=status


class ExplorerRoutes(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        def function(action):
            def call(identifier,**kwargs):self.calls.append((action,identifier,kwargs));return {'action':action,**kwargs}
            return call
        self.graph=types.SimpleNamespace(**{name:function(name) for name in ('overview','tensors','hierarchy','graph','canvas')})
        self.modules=patch.dict('sys.modules',{'model_graph':self.graph});self.modules.start();self.addCleanup(self.modules.stop)
    def request(self,path,**kwargs):
        request=Request(path,**kwargs);request.do_GET();return request
    def test_metadata_pages_and_queries_have_typed_bounded_arguments(self):
        request=self.request('/models/qwen/hierarchy?role=model&parent=blk%2F2&offset=48&limit=48')
        self.assertEqual(request.status,200)
        self.assertEqual(self.calls,[('hierarchy','qwen',{'role':'model','parent':'blk/2','offset':48,'limit':48})])
        self.assertIn('charset=utf-8',request.response_headers['Content-Type'])
    def test_overview_and_operator_graph_use_read_only_functions(self):
        self.assertEqual(self.request('/models/qwen/structure').status,200)
        self.assertEqual(self.request('/models/piper/graph?role=model&limit=10').status,200)
        self.assertEqual([call[0] for call in self.calls],['overview','graph'])
    def test_extra_duplicate_missing_and_invalid_query_arguments_fail_before_read(self):
        for path in ['/models/qwen/structure?path=C%3A%5Csecret','/models/qwen/tensors?role=model&role=other',
                     '/models/qwen/tensors?query=x','/models/qwen/tensors?role=model&offset=-1',
                     '/models/qwen/graph?role=model&limit=1.5','/models/qwen/graph?role=model&limit=999999999']:
            with self.subTest(path=path):self.assertEqual(self.request(path).status,400)
        self.assertEqual(self.calls,[])
    def test_canvas_allows_model_overview_or_bounded_component_metadata(self):
        self.assertEqual(self.request('/models/pipeline-local/canvas?offset=0&limit=48').status,200)
        self.assertEqual(self.request('/models/qwen/canvas?role=model&parent=blk%2F2&query=norm&offset=0&limit=48').status,200)
        self.assertEqual(self.calls,[('canvas','pipeline-local',{'offset':0,'limit':48}),('canvas','qwen',{'role':'model','parent':'blk/2','query':'norm','offset':0,'limit':48})])
        self.assertEqual(self.request('/models/qwen/canvas?role=model&role=other').status,400)
        self.assertEqual(self.request('/models/qwen/canvas?path=C%3A%5Csecret').status,400)
    def test_cross_origin_and_wrong_host_rejected(self):
        for headers in [{'Origin':'https://example.com'},{'Host':'192.168.1.1:8002'}]:
            self.assertEqual(self.request('/models/qwen/structure',headers=headers).status,400)
        self.assertFalse(self.calls)
    def test_viewer_html_preserves_security_headers_and_does_not_load_a_job(self):
        viewer=types.SimpleNamespace(viewer=lambda identifier,role:(b'<html>local</html>',{'Content-Type':'text/html; charset=utf-8','Content-Security-Policy':"default-src 'none'"}))
        with patch.dict('sys.modules',{'netron_viewer':viewer}):request=self.request('/model-viewer/piper/model/')
        self.assertEqual(request.status,200);self.assertEqual(request.wfile.getvalue(),b'<html>local</html>')
        self.assertEqual(request.response_headers['Content-Security-Policy'],"default-src 'none'")
    def test_model_data_serves_exact_registered_name_and_preserves_ranges(self):
        with temporary_directory() as directory:
            path=Path(directory)/'registered.onnx';path.write_bytes(b'0123456789')
            viewer=types.SimpleNamespace(component=lambda identifier,role:path)
            with patch.dict('sys.modules',{'netron_viewer':viewer}):
                good=self.request('/model-viewer-data/piper/model/registered.onnx',headers={'Range':'bytes=2-5'})
                wrong=self.request('/model-viewer-data/piper/model/sibling.onnx')
            self.assertEqual(good.status,206);self.assertEqual(good.wfile.getvalue(),b'2345')
            self.assertEqual(good.response_headers['Cache-Control'],'no-store');self.assertEqual(wrong.status,400)
    def test_new_static_modules_are_allowlisted(self):
        for name in ['model-structure-canvas.js','model-structure-canvas.css','model-import.js','model-explorer.js','model-explorer.css','model-graph.html','model-graph.js','model-graph.css']:
            request=self.request('/model-graph' if name=='model-graph.html' else '/'+name);self.assertEqual(request.status,200)
            self.assertEqual(request.wfile.getvalue(),(ROOT/'scripts/control-panel'/name).read_bytes())


if __name__=='__main__':unittest.main()
