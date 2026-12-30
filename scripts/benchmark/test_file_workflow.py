"""File capabilities, real uploads, persistent results and vocal conditioning."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from software_fixtures import rewrite_fixture, temporary_directory
import threading
import unittest
from unittest import mock
import urllib.request
import urllib.error

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
import file_store
from file_store import FileStore
from music_conditioning import conditioning
import queue_server as queue

# Generate our own valid tiny PNG, including real checksums.
import struct,zlib
def chunk(kind,data):return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
PNG=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b'\x00\xff\x00\x00'))+chunk(b'IEND',b'')


class FilesTests(unittest.TestCase):
    def setUp(self):
        self.temporary=temporary_directory()
        self.base=Path(self.temporary.name);self.root=self.base/'engine';self.root.mkdir()
        self.personal=self.base/'My Files - Қазақша';self.personal.mkdir();self.store=FileStore(self.root)
        # Run the real upload decoder with the test interpreter; a source
        # checkout has not installed its private runtime environments yet.
        self.inspection_python=mock.patch('platform_runtime.worker_python',return_value=Path(sys.executable))
        self.inspection_python.start();self.addCleanup(self.inspection_python.stop)
        self.legacy_contract=mock.patch('queue_contracts.is_legacy_workstation',return_value=True)
        self.legacy_contract.start();self.addCleanup(self.legacy_contract.stop)
        self.disk=mock.patch('file_store.shutil.disk_usage',return_value=mock.Mock(free=200*1024**3))
        self.disk.start();self.addCleanup(self.disk.stop)
    def tearDown(self):self.temporary.cleanup()
    def destination(self,kind='image'):return self.store.create_destination(self.personal,kind)
    def receive(self,destination,slot='image',data=PNG,name='sample.png',kind='image'):
        return self.store.receive(destination['id'],kind,slot,name,len(data),io.BytesIO(data))
    def result(self):
        path=self.root/'outputs/test.png';path.parent.mkdir(exist_ok=True);path.write_bytes(PNG)
        return {'artifacts':[{'path':str(path),'bytes':len(PNG),'sha256':hashlib.sha256(PNG).hexdigest(),'url':'/artifacts/test.png'}]}

    def test_upload_selected_folder_unicode_filename_and_staging(self):
        selected=self.destination();saved=self.receive(selected,name='../../Қазақша.png')
        item=self.store.uploaded(saved['token']);path=Path(item['path'])
        self.assertTrue(path.is_relative_to(Path(selected['location'])/'Inputs'))
        self.assertEqual(path.name,'Қазақша.png');self.assertEqual(path.read_bytes(),PNG)
        staged=self.store.stage(saved['token'],images=True);self.assertEqual(staged.read_bytes(),PNG)
        self.store.clean_staging({'image':saved['token']});self.assertFalse(staged.exists());self.assertTrue(path.exists())

    def test_invalid_image_bad_json_and_interrupted_upload_are_rejected(self):
        selected=self.destination()
        with self.assertRaises(ValueError):self.receive(selected,data=b'not an image')
        with self.assertRaises(ValueError):self.store.receive(selected['id'],'image','image','a.png',20,io.BytesIO(b'short'))
        selected=self.destination('search')
        with self.assertRaises(ValueError):self.receive(selected,slot='index',kind='search',name='index.json',data=b'{invalid')
        self.assertEqual(list((Path(selected['location'])/'Inputs').iterdir()),[])

    def test_cross_task_or_field_attachment_and_repeat_binding_rejected(self):
        one=self.destination();two=self.destination();saved=self.receive(one)
        with self.assertRaises(ValueError):self.store.validate_inputs('image',{'mask':saved['token']},one['id'])
        with self.assertRaises(ValueError):self.store.validate_inputs('image',{'image':saved['token']},two['id'])
        self.store.bind(one['id'],'a'*32,{'values':{'seed':42}})
        with self.assertRaises(ValueError):self.receive(one)
        with self.assertRaises(ValueError):self.store.bind(one['id'],'b'*32,{})

    def test_results_persist_and_saving_again_preserves_media_url_without_overwrite(self):
        first=self.destination();self.store.bind(first['id'],'a'*32,{'values':{'seed':42}})
        published=self.store.publish('a'*32,self.result());file=published['artifacts'][0]
        self.assertTrue(Path(file['path']).is_relative_to(Path(first['location'])/'Results'))
        restarted=FileStore(self.root);self.assertEqual(restarted.artifact_path(file['url'].split('/')[-1]).read_bytes(),PNG)
        second=self.destination();folder=Path(second['location'])/'Results';folder.mkdir();(folder/'Image.png').write_bytes(b'personal file')
        again=restarted.publish('a'*32,published,destination=second['id'])
        self.assertEqual(again['artifacts'][0]['url'],file['url']);self.assertEqual((folder/'Image.png').read_bytes(),b'personal file')
        self.assertEqual(Path(again['artifacts'][0]['path']).name,'Image 2.png')

    def test_unavailable_destination_preserves_result_and_recovers_without_regeneration(self):
        selected=self.destination();self.store.bind(selected['id'],'a'*32,{'values':{}})
        result=self.result();original=Path(result['artifacts'][0]['path'])
        with mock.patch.object(self.store,'check_space',side_effect=OSError('Drive disconnected')):
            retained=self.store.publish('a'*32,result)
        self.assertTrue(retained['storage_warning']);self.assertEqual(original.read_bytes(),PNG)
        self.assertEqual(self.store.artifact_path(retained['artifacts'][0]['url'].split('/')[-1]),original)
        second=self.destination();recovered=self.store.publish('a'*32,retained,destination=second['id'])
        self.assertFalse(recovered['storage_warning']);self.assertEqual(recovered['artifacts'][0]['url'],retained['artifacts'][0]['url'])

    def test_changed_user_result_falls_back_to_verified_working_copy(self):
        selected=self.destination();self.store.bind(selected['id'],'a'*32,{})
        result=self.result();published=self.store.publish('a'*32,result);item=published['artifacts'][0]
        identifier=item['url'].split('/')[-1];self.store.artifact_path(identifier)
        rewrite_fixture(Path(item['path']), b'x'*len(PNG))
        self.assertEqual(self.store.artifact_path(identifier),Path(result['artifacts'][0]['path']))

    def test_ungranted_outside_file_is_not_exported_and_bad_tokens_are_rejected(self):
        selected=self.destination();self.store.bind(selected['id'],'a'*32,{})
        outside=self.personal/'private.txt';outside.write_bytes(b'private')
        with self.assertRaises(ValueError):self.store.publish('a'*32,{'artifacts':[{'path':str(outside),'bytes':7,'sha256':hashlib.sha256(b'private').hexdigest()}]})
        with self.assertRaises(ValueError):self.store.artifact_path('../../private.txt')
        result=self.result();result['artifacts'][0]['label']='../../Outside'
        published=self.store.publish('a'*32,result)
        self.assertEqual(Path(published['artifacts'][0]['path']).name,'Image.png')

    def test_http_upload_queue_settings_origin_and_artifact_ranges(self):
        from http.server import ThreadingHTTPServer
        state=self.root/'state/queue';state.mkdir(parents=True);logs=self.root/'logs/queue';logs.mkdir(parents=True)
        with contextlib.ExitStack() as stack:
            for module,name,value in [(queue,'STATE',state),(queue,'LOGS',logs),(queue,'STORE',self.store),(file_store,'STORE',self.store)]:stack.enter_context(mock.patch.object(module,name,value))
            stack.enter_context(mock.patch.object(queue.Handler,'log_message'))
            picker=stack.enter_context(mock.patch.object(queue,'choose_folder',return_value=None))
            with queue.database() as con:con.execute('CREATE TABLE jobs (id TEXT PRIMARY KEY,kind TEXT,input TEXT,status TEXT,created TEXT,started TEXT,finished TEXT,result TEXT,error TEXT,pid INTEGER,process_started REAL)')
            server=ThreadingHTTPServer(('127.0.0.1',0),queue.Handler);thread=threading.Thread(target=server.serve_forever);thread.start()
            http=urllib.request.build_opener(urllib.request.ProxyHandler({}));base='http://127.0.0.1:'+str(server.server_port)
            def request(path,body=None,raw=None,headers=None):
                h={'Host':'127.0.0.1:8002',**(headers or {})};data=raw
                if body is not None:data=json.dumps(body).encode();h['Content-Type']='application/json'
                try:return http.open(urllib.request.Request(base+path,data=data,headers=h),timeout=5)
                except urllib.error.HTTPError as exc:exc.read();exc.close();raise
            try:
                with request('/storage/choose',{'kind':'image'}) as r:self.assertTrue(json.load(r)['cancelled'])
                picker.return_value=str(self.personal)
                with request('/storage/choose',{'kind':'image'}) as r:selected=json.load(r)
                with request('/files/upload?'+urllib.parse.urlencode({'destination':selected['id'],'kind':'image','slot':'image','name':'photo.png'}),raw=PNG,headers={'Content-Type':'application/octet-stream'}) as r:upload=json.load(r)
                with request('/jobs',{'kind':'image','input':{'prompt':'A red mug','image':upload['token']},'destination':selected['id']}) as r:job=json.load(r)
                with request('/jobs/'+job['id']) as r:snapshot=json.load(r)
                self.assertEqual(snapshot['settings']['values']['seed'],42);self.assertEqual(snapshot['settings']['presets']['Steps'],4)
                published=self.store.publish(job['id'],self.result());url=published['artifacts'][0]['url']
                with request(url,headers={'Range':'bytes=0-15'}) as r:self.assertEqual(r.status,206);self.assertEqual(r.read(),PNG[:16])
                with self.assertRaises(urllib.error.HTTPError):request('/storage/choose',{'kind':'image'},headers={'Origin':'https://untrusted.example'})
            finally:server.shutdown();thread.join();server.server_close()


class LyricsTests(unittest.TestCase):
    def test_lyrics_override_instrumental_caption_without_rewriting_words(self):
        value=conditioning('Ambient instrumental, soft synths, no vocals','Morning light\nWe rise together','en')
        self.assertEqual(value['mode'],'Vocals');self.assertNotIn('instrumental',value['effective_prompt'].lower());self.assertNotIn('no vocals',value['effective_prompt'])
        self.assertEqual(value['effective_lyrics'],'[Verse]\nMorning light\nWe rise together');self.assertEqual(value['vocal_language'],'en');self.assertTrue(value['adjustments'])
    def test_existing_structure_and_instrumental_requests_are_preserved(self):
        lyrics='[Verse]\nGood morning\n[Chorus]\nWe rise'
        self.assertEqual(conditioning('Pop vocals',lyrics,'ru')['effective_lyrics'],lyrics)
        value=conditioning('Ambient music',None);self.assertEqual(value['effective_lyrics'],'[Instrumental]');self.assertEqual(value['vocal_language'],'unknown')
    def test_installed_graph_uses_resolved_lyrics_language_and_planner(self):
        from generate_advanced import music_graph
        graph=music_graph('Instrumental, no vocals',42,10,True,'Morning light','ru');inputs=graph['4']['inputs']
        self.assertEqual(inputs['language'],'ru');self.assertEqual(inputs['lyrics'],'[Verse]\nMorning light');self.assertTrue(inputs['generate_audio_codes']);self.assertIn('Lead vocals',inputs['tags'])
        with self.assertRaises(ValueError):music_graph('Pop',42,10,False,'Sing these words')


if __name__=='__main__':unittest.main()
