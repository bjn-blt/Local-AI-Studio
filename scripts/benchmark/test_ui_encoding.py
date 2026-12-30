"""Real HTTP charset headers and optional blank style, without browser use."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
import threading
import unittest
from unittest import mock
import urllib.request

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
import queue_server
from queue_contracts import validate,effective_settings


class UiTextTests(unittest.TestCase):
    def setUp(self):
        self.legacy_contract=mock.patch('queue_contracts.is_legacy_workstation',return_value=True)
        self.legacy_contract.start();self.addCleanup(self.legacy_contract.stop)

    def test_explicit_blank_style_is_preserved_without_changing_legacy_default(self):
        self.assertEqual(validate('pipeline',{'topic':'A new story','style':''})['style'],'')
        values,_=effective_settings('pipeline',{'topic':'A new story','style':''})
        self.assertEqual(values['style'],'')
        legacy,_=effective_settings('pipeline',{'topic':'A new story'})
        self.assertEqual(legacy['style'],'warm cinematic storybook illustration')
        for invalid in [None,False,123,'x'*301]:
            with self.assertRaises(ValueError):validate('pipeline',{'topic':'Story','style':invalid})

    def test_required_prompt_fields_still_reject_empty_submissions(self):
        for kind,key in [('pipeline','topic'),('text','prompt'),('image','prompt'),('video','prompt'),('music','prompt'),('tts','text'),('search','query')]:
            with self.assertRaises(ValueError):validate(kind,{key:''})

    def test_real_http_text_utf8_and_binary_ranges_unchanged(self):
        with mock.patch.object(queue_server.Handler,'log_message'):
            server=ThreadingHTTPServer(('127.0.0.1',0),queue_server.Handler)
            thread=threading.Thread(target=server.serve_forever);thread.start()
            http=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                for route in ['/','/app.js','/dashboard-data.js','/style.css','/favicon.svg']:
                    request=urllib.request.Request(f'http://127.0.0.1:{server.server_port}'+route,headers={'Host':'127.0.0.1:8002'})
                    with http.open(request,timeout=5) as response:
                        self.assertEqual(response.headers.get_content_charset(),'utf-8')
                        response.read().decode('utf-8',errors='strict')
                request=urllib.request.Request(f'http://127.0.0.1:{server.server_port}/favicon.ico',headers={'Host':'127.0.0.1:8002','Range':'bytes=0-31'})
                with http.open(request,timeout=5) as response:
                    self.assertEqual(response.status,206);self.assertIsNone(response.headers.get_content_charset())
                    self.assertEqual(response.read(),(queue_server.ROOT/'scripts/control-panel/favicon.ico').read_bytes()[:32])
            finally:server.shutdown();thread.join();server.server_close()


if __name__=='__main__':unittest.main()
