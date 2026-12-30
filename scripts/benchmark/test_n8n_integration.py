"""n8n connector safety fixtures; no existing n8n state or secrets are read."""
import contextlib
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import tempfile
from software_fixtures import temporary_directory
import threading
import unittest
from unittest.mock import patch
import urllib.error

SPEC=importlib.util.spec_from_file_location('n8n_integration',Path(__file__).resolve().parents[1]/'automation/n8n_integration.py')
module=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(module)


class N8nTests(unittest.TestCase):
    def test_workflow_is_new_inactive_and_keeps_selected_model_parameters(self):
        payload={'prompt':'User text','model_id':'user-selected','temperature':.3,'seed':17}
        before=deepcopy(payload);value=module.workflow(kind='text',payload=payload)
        self.assertFalse(value['active']);self.assertNotIn('id',value)
        settings=next(node for node in value['nodes'] if node['name']=='Studio settings')
        chosen=next(item for item in settings['parameters']['assignments']['assignments'] if item['name']=='input')
        self.assertEqual(json.loads(chosen['value']),payload);self.assertEqual(payload,before)
        self.assertFalse(any(node.get('credentials') for node in value['nodes']))
        self.assertEqual(value['settings']['executionTimeout'],3900)
        with self.assertRaises(ValueError):module.workflow(payload=[])

    def test_local_by_default_remote_requires_explicit_https(self):
        self.assertEqual(module.validate_base_url('http://127.0.0.1:5678/'),'http://127.0.0.1:5678')
        self.assertEqual(module.validate_base_url('https://example.com/n8n',allow_remote=True),'https://example.com/n8n')
        for value in ('http://example.com','https://example.com','http://user:password@127.0.0.1:5678','http://127.0.0.1/%2e%2e/private','http://127.0.0.1:99999','http://127.0.0.1?a=1',' http://127.0.0.1','http://127.0.0.1/\t','http://127.0.0.1/\\private'):
            with self.subTest(value=value),self.assertRaises(ValueError):module.validate_base_url(value)
        with self.assertRaises(ValueError):module.validate_base_url('http://example.com',allow_remote=True)

    def test_api_import_creates_only_new_workflow_and_never_activates(self):
        captured=[]
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                captured.append((self.path,self.headers.get('X-N8N-API-KEY'),body))
                self.send_response(201);self.end_headers();self.wfile.write(b'{"id":"new-id","name":"Studio","active":false}')
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever);thread.start()
        try:
            client=module.N8nClient('http://127.0.0.1:'+str(server.server_port),'test-only-secret')
            source=module.workflow();source['id']='must-not-update';source['active']=True
            imported=client.import_workflow(source)
            self.assertFalse(imported['active']);self.assertEqual(captured[0][0],'/api/v1/workflows')
            self.assertEqual(captured[0][1],'test-only-secret')
            self.assertEqual(set(captured[0][2]),{'name','nodes','connections','settings'})
            self.assertNotIn('test-only-secret',json.dumps(imported))
            source['nodes'][0]['credentials']={'private':'secret'}
            with self.assertRaises(ValueError):client.import_workflow(source)
        finally:server.shutdown();thread.join();server.server_close()

    def test_redirect_does_not_forward_api_credentials(self):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length','0')))
                self.send_response(302);self.send_header('Location','http://127.0.0.1:1/leak')
                self.send_header('Content-Length','0');self.end_headers()
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever);thread.start()
        try:
            client=module.N8nClient('http://127.0.0.1:'+str(server.server_port),'test-only-secret')
            with self.assertRaises(urllib.error.HTTPError) as error:client.import_workflow(module.workflow())
            self.assertEqual(error.exception.code,302)
            error.exception.close()
        finally:server.shutdown();thread.join();server.server_close()

    def test_lost_or_unverifiable_import_reply_never_recommends_a_blind_retry(self):
        client=module.N8nClient('http://127.0.0.1:1','fixture-secret')
        for failure in [urllib.error.URLError('SECRET'),TimeoutError('SECRET'),ValueError('SECRET'),
                        urllib.error.HTTPError('http://private',503,'SECRET',{},None)]:
            with self.subTest(type=type(failure)),patch.object(client,'request',side_effect=failure):
                with self.assertRaises(module.ImportOutcomeUnknown) as error:client.import_workflow(module.workflow())
                public=module.safe_error(error.exception)
                self.assertEqual(public['code'],'import_unknown')
                self.assertIn('before importing again',public['message'])
                self.assertNotIn('SECRET',json.dumps(public))
        for reply in [{},{'id':'../outside','name':'x','active':False},{'id':'ok','name':'x'},
                      {'id':'ok','name':'x','active':'false'}]:
            with self.subTest(reply=reply),patch.object(client,'request',return_value=reply):
                with self.assertRaises(module.ImportOutcomeUnknown):client.import_workflow(module.workflow())
        denied=urllib.error.HTTPError('http://private',403,'SECRET',{},None)
        with patch.object(client,'request',side_effect=denied):
            with self.assertRaises(urllib.error.HTTPError):client.import_workflow(module.workflow())

    def test_actual_http_response_bound_and_non_json_create_are_uncertain(self):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(201);self.end_headers();self.wfile.write(b'not-json SECRET')
            def do_GET(self):
                self.send_response(200);self.send_header('Content-Length',str(1024**2+1));self.end_headers()
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever);thread.start()
        try:
            client=module.N8nClient('http://127.0.0.1:'+str(server.server_port),'fixture-secret')
            with self.assertRaisesRegex(ValueError,'connector limit'):client.request('/healthz')
            with self.assertRaises(module.ImportOutcomeUnknown):client.import_workflow(module.workflow())
        finally:server.shutdown();thread.join();server.server_close()

    def test_health_and_key_checks_use_separate_explicit_requests(self):
        captured=[]
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                captured.append((self.path,self.headers.get('X-N8N-API-KEY')))
                self.send_response(200);self.end_headers()
                self.wfile.write(b'{"status":"ok"}' if self.path=='/healthz' else b'{"data":[]}')
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever);thread.start()
        try:
            base='http://127.0.0.1:'+str(server.server_port)
            self.assertFalse(module.connection_status(base)['api_authenticated'])
            self.assertEqual(captured,[('/healthz',None)])
            captured.clear()
            self.assertTrue(module.connection_status(base,'fixture-secret')['api_authenticated'])
            self.assertEqual(captured,[('/healthz',None),('/api/v1/workflows?limit=1','fixture-secret')])
        finally:server.shutdown();thread.join();server.server_close()

    def test_runtime_configuration_records_existing_bits_without_copying(self):
        with temporary_directory() as temporary:
            root=Path(temporary);package=root/'installed-n8n';(package/'bin').mkdir(parents=True)
            (package/'package.json').write_text('{"name":"n8n","version":"2.43.5"}',encoding='utf-8')
            (package/'bin/n8n').write_text('// fixture only',encoding='utf-8')
            (package/'LICENSE.md').write_text('Fixture license',encoding='utf-8');node=root/'node.exe';node.write_bytes(b'fixture-only')
            before={str(path):path.read_bytes() for path in [node,package/'package.json',package/'bin/n8n',package/'LICENSE.md']}
            record=module.configure_runtime(package,node,root=root)
            self.assertEqual(record['download_bytes'],0);self.assertFalse(record['n8n_redistributed'])
            self.assertEqual(len(record['files']),4)
            for name,data in before.items():self.assertEqual(Path(name).read_bytes(),data)
            self.assertTrue(module.capabilities(root=root)['owned']['supported'])

    def test_missing_runtime_reports_optional_mode_and_never_synthesizes_secrets(self):
        with temporary_directory() as temporary:
            capabilities=module.capabilities(root=Path(temporary))
            self.assertFalse(capabilities['owned']['supported']);self.assertTrue(capabilities['external']['supported'])
            self.assertIn('Commercial redistribution',capabilities['license_note'])
            with self.assertRaises(ValueError):module.N8nClient('http://127.0.0.1:1').import_workflow(module.workflow())


if __name__=='__main__':unittest.main()
