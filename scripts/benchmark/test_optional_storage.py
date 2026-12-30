"""Readable results, private input capabilities and unchanged chosen exports."""
import contextlib
import hashlib
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from software_fixtures import temporary_directory
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
import file_store
from file_store import FileStore
import queue_server as queue


class OptionalStorageTests(unittest.TestCase):
    def setUp(self):
        self.temporary=temporary_directory()
        self.base=Path(self.temporary.name);self.root=self.base/'engine';self.root.mkdir()
        self.personal=self.base/'Personal files';self.personal.mkdir()
        self.store=FileStore(self.root)
        self.legacy_contract=mock.patch('queue_contracts.is_legacy_workstation',return_value=True)
        self.legacy_contract.start()
        self.disk=mock.patch('file_store.shutil.disk_usage',return_value=mock.Mock(free=200*1024**3))
        self.disk.start()

    def tearDown(self):
        self.disk.stop();self.legacy_contract.stop();self.temporary.cleanup()

    def upload(self,selected,kind='search',slot='index',content=b'{"documents":[]}',name='index.json'):
        return self.store.receive(selected['id'],kind,slot,name,len(content),io.BytesIO(content))

    @contextlib.contextmanager
    def server(self):
        state=self.root/'state/queue';state.mkdir(parents=True,exist_ok=True)
        logs=self.root/'logs/queue';logs.mkdir(parents=True)
        with contextlib.ExitStack() as stack:
            for module,name,value in [(queue,'STATE',state),(queue,'LOGS',logs),(queue,'STORE',self.store),(file_store,'STORE',self.store)]:
                stack.enter_context(mock.patch.object(module,name,value))
            stack.enter_context(mock.patch.object(queue.Handler,'log_message'))
            stack.enter_context(mock.patch.object(queue,'owned_running',return_value=False))
            stack.enter_context(mock.patch.object(queue,'choose_folder',side_effect=AssertionError('No dialog may be opened')))
            with queue.database() as con:
                con.execute('CREATE TABLE jobs (id TEXT PRIMARY KEY,kind TEXT,input TEXT,status TEXT,created TEXT,started TEXT,finished TEXT,result TEXT,error TEXT,pid INTEGER,process_started REAL)')
            server=ThreadingHTTPServer(('127.0.0.1',0),queue.Handler)
            thread=threading.Thread(target=server.serve_forever);thread.start()
            http=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            base='http://127.0.0.1:'+str(server.server_port)
            def request(path,body=None,raw=None,headers=None):
                outgoing={'Host':'127.0.0.1:8002',**(headers or {})};data=raw
                if body is not None:data=json.dumps(body).encode('utf-8');outgoing['Content-Type']='application/json'
                try:
                    with http.open(urllib.request.Request(base+path,data=data,headers=outgoing),timeout=5) as response:
                        return response.status,json.load(response)
                except urllib.error.HTTPError as exc:
                    value=json.load(exc);status=exc.code;exc.close();return status,value
            try:yield request
            finally:server.shutdown();thread.join();server.server_close()

    def test_readable_http_tasks_submit_without_chooser_and_policy_is_explicit(self):
        with self.server() as request:
            status,models=request('/models');self.assertEqual(status,200)
            for kind in ('text','asr','search','decision','ncm'):
                policy=models['file_policy'][kind]
                self.assertEqual({key:policy[key] for key in ('save_required','save_supported','readable_result')},
                    {'save_required':False,'save_supported':False,'readable_result':True})
            self.assertFalse(models['file_policy']['music']['save_required'])
            self.assertTrue(models['file_policy']['music']['save_supported'])
            fixtures=[('text',{'prompt':'Keep My CAPITALS and GPU'}),('ncm',{'article':'A public library opened on Monday.'}),
                      ('decision',{'state':'The customer asks about an invoice.','question':'Choose a department.','options':'Billing\nSupport'})]
            for kind,payload in fixtures:
                status,job=request('/jobs',{'kind':kind,'input':payload});self.assertEqual(status,202,job)
                status,snapshot=request('/jobs/'+job['id']);self.assertEqual(status,200)
                self.assertNotIn('save_folder',snapshot['settings'])
                for key,value in payload.items():self.assertEqual(snapshot['settings']['values'][key],value)
            with self.store.database() as con:
                self.assertEqual(con.execute('SELECT COUNT(*) FROM destinations').fetchone()[0],0)

    def test_private_upload_binding_cancel_cleanup_and_readable_export_not_automatic(self):
        with self.server() as request:
            status,session=request('/files/prepare',{'kind':'asr'});self.assertEqual(status,201)
            query=urllib.parse.urlencode({'destination':session['id'],'kind':'asr','slot':'input','name':'voice.mp3'})
            status,upload=request('/files/upload?'+query,raw=b'my audio bytes',headers={'Content-Type':'application/octet-stream'})
            self.assertEqual(status,201,upload)
            source=Path(self.store.uploaded(upload['token'])['path'])
            staged=self.store.stage(upload['token']);self.assertTrue(source.is_relative_to(self.root/'cache/private-uploads'))
            status,job=request('/jobs',{'kind':'asr','input':{'input':upload['token']},'upload_session':session['id']})
            self.assertEqual(status,202,job);self.assertNotIn('save_folder',self.store.settings(job['id']))
            result={'text':'The transcript is read in the queue.','artifacts':[]}
            self.assertEqual(self.store.publish(job['id'],result),result)
            self.assertEqual(request('/files/release',{'upload_session':session['id']})[0],400)
            self.assertEqual(request('/jobs/'+job['id']+'/cancel',{})[0],200)
            self.assertFalse(source.exists());self.assertFalse(staged.exists())
            self.assertEqual(request('/jobs',{'kind':'asr','input':{},'upload_session':session['id']})[0],400)

    def test_private_sessions_reject_cross_task_and_cross_field_tokens(self):
        one=self.store.prepare_uploads('search');two=self.store.prepare_uploads('search')
        uploaded=self.upload(one);payload={'index':uploaded['token']}
        self.store.validate_inputs('search',payload,one['id'])
        with self.assertRaises(ValueError):self.store.validate_inputs('search',payload,two['id'])
        with self.assertRaises(ValueError):self.store.validate_inputs('search',{'query':uploaded['token']},one['id'])
        with self.assertRaises(ValueError):self.store.bind_uploads(one['id'],'text','a'*32,payload,{})
        with self.assertRaises(ValueError):self.store.prepare_uploads('music')
        self.store.bind_uploads(one['id'],'search','b'*32,payload,{'values':payload})
        with self.assertRaises(ValueError):self.upload(one)
        with self.assertRaises(ValueError):self.store.bind_uploads(one['id'],'search','c'*32,payload,{})
        with self.assertRaises(ValueError):self.store.release_uploads(one['id'])

    def test_release_removes_only_exact_private_and_working_copies(self):
        session=self.store.prepare_uploads('search');uploaded=self.upload(session)
        source=Path(self.store.uploaded(uploaded['token'])['path']);staged=self.store.stage(uploaded['token'])
        personal=self.personal/'index.json';personal.write_bytes(source.read_bytes())
        note=source.parent/'unregistered-note.txt';note.write_text('Preserve this file',encoding='utf-8')
        self.assertTrue(self.store.release_uploads(session['id'])['released'])
        self.assertFalse(source.exists());self.assertFalse(staged.exists())
        self.assertEqual(personal.read_bytes(),b'{"documents":[]}');self.assertTrue(note.exists())
        with self.assertRaises(ValueError):self.store.record('upload_sessions',session['id'])

    def test_changed_temporary_copy_is_retained_and_release_denies_arbitrary_path(self):
        session=self.store.prepare_uploads('search');uploaded=self.upload(session)
        source=Path(self.store.uploaded(uploaded['token'])['path']);source.write_bytes(b'changed')
        with self.assertRaises(ValueError):self.store.release_uploads(session['id'])
        self.assertEqual(source.read_bytes(),b'changed')
        with self.assertRaises(ValueError):self.store.release_uploads('../Personal files')

    def test_changed_private_directory_cannot_fail_cleanup_or_remove_user_data(self):
        session=self.store.prepare_uploads('search');uploaded=self.upload(session)
        source=Path(self.store.uploaded(uploaded['token'])['path']);original=source.read_bytes()
        personal=self.personal/'original.json';personal.write_bytes(original)
        staged=self.store.stage(uploaded['token'])
        with mock.patch.object(self.store,'private_directory',side_effect=ValueError('Temporary upload folder changed')):
            self.store.clean_staging({'index':uploaded['token']})
        self.assertFalse(staged.exists());self.assertEqual(source.read_bytes(),original)
        self.assertEqual(personal.read_bytes(),original)

    def test_replaced_cache_root_is_rejected_before_private_directory_use(self):
        session=self.store.prepare_uploads('search')
        personal=self.personal/'keep.json';personal.write_bytes(b'personal data')
        resolve=Path.resolve
        def redirected(path,*args,**kwargs):
            return self.personal if path==self.root/'cache' else resolve(path,*args,**kwargs)
        with mock.patch.object(Path,'resolve',redirected):
            with self.assertRaises(ValueError):self.store.private_directory(session['id'])
        self.assertEqual(personal.read_bytes(),b'personal data')

    def test_cleanup_suppresses_expected_storage_errors_per_token_and_session(self):
        one=self.store.prepare_uploads('search');two=self.store.prepare_uploads('search')
        first=self.upload(one);second=self.upload(two)
        source=Path(self.store.uploaded(first['token'])['path']);other=Path(self.store.uploaded(second['token'])['path'])
        original=self.store.clean_private_uploads
        def guarded(identifier):
            if identifier==one['id']:raise sqlite3.OperationalError('Database is busy')
            return original(identifier)
        with mock.patch.object(self.store,'clean_private_uploads',side_effect=guarded):
            self.store.clean_staging({'index':first['token'],'another':second['token']})
        self.assertTrue(source.exists());self.assertFalse(other.exists())
        for error in (OSError('File is locked'),ValueError('Changed directory'),sqlite3.OperationalError('Database is busy')):
            with self.subTest(error=type(error).__name__),mock.patch.object(self.store,'record',side_effect=error):
                self.store.clean_staging({'index':first['token']})
            self.assertTrue(source.exists())

    def test_chosen_destination_still_retains_inputs_and_exports_normally(self):
        selected=self.store.create_destination(self.personal,'search');uploaded=self.upload(selected)
        source=Path(self.store.uploaded(uploaded['token'])['path'])
        self.store.bind(selected['id'],'a'*32,{'values':{'query':'GPU'}})
        self.store.stage(uploaded['token']);self.store.clean_staging({'index':uploaded['token']})
        self.assertTrue(source.exists());self.assertEqual(self.store.settings('a'*32)['save_folder'],selected['location'])
        result_file=self.root/'outputs/result.json';result_file.parent.mkdir(exist_ok=True);result_file.write_bytes(b'{"answer":"GPU"}')
        result={'artifacts':[{'path':str(result_file),'bytes':result_file.stat().st_size,'sha256':hashlib.sha256(result_file.read_bytes()).hexdigest()}]}
        published=self.store.publish('a'*32,result)
        self.assertTrue(Path(published['artifacts'][0]['path']).is_relative_to(Path(selected['location'])/'Results'))
        self.assertEqual(published['artifacts'][0]['label'],'Search Results')

    def test_http_upload_session_fields_origin_ownership_and_expiry(self):
        with self.server() as request:
            self.assertEqual(request('/files/prepare',{'kind':'search','path':str(self.personal)})[0],400)
            self.assertEqual(request('/files/prepare',{'kind':'search'},headers={'Origin':'https://untrusted.example'})[0],400)
            status,session=request('/files/prepare',{'kind':'search'});self.assertEqual(status,201)
            with self.store.database() as con:con.execute('UPDATE upload_sessions SET created=0 WHERE id=?',(session['id'],))
            self.assertEqual(request('/jobs',{'kind':'search','input':{'query':'A topic'},'upload_session':session['id']})[0],400)
            self.assertEqual(request('/files/release',{'upload_session':session['id']})[0],200)
            self.assertEqual(request('/jobs',{'kind':'search','input':{'query':'A topic'},'upload_session':session['id']})[0],400)


if __name__=='__main__':unittest.main()
