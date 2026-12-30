"""Manual retries keep old evidence and require the original verified bytes."""
import hashlib
import io
import json
from pathlib import Path
import unittest
from unittest import mock

from scripts.benchmark import test_optional_storage as fixtures
import queue_server as queue


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.OptionalStorageTests();self.fixture.setUp()
        self.store=self.fixture.store;self.root=self.fixture.root;self.personal=self.fixture.personal

    def tearDown(self):self.fixture.tearDown()

    def original(self,kind='text',payload=None,status='failed',settings=None,scope=None):
        payload=payload or {'prompt':'Keep My Original Words','context':4096,'max_tokens':64,'json':True}
        identifier='a'*32
        with queue.database() as con:
            con.execute('INSERT INTO jobs (id,kind,input,status,created,error) VALUES (?,?,?,?,?,?)',
                (identifier,kind,json.dumps(payload),status,'2026-10-21T12:00:00+08:00','Original error retained'))
        settings=settings or {'values':payload,'presets':{'Model':'Original pinned model','Steps':7},'captured':True}
        if scope:
            table='destinations' if 'location' in scope else 'upload_sessions'
            if table=='destinations':self.store.bind(scope['id'],identifier,settings)
            else:self.store.bind_uploads(scope['id'],kind,identifier,payload,settings)
        else:self.store.capture(identifier,settings)
        return identifier

    def snapshot(self):
        with queue.database() as con:jobs=[dict(row) for row in con.execute('SELECT * FROM jobs ORDER BY id')]
        with self.store.database() as con:
            files={table:[tuple(row) for row in con.execute('SELECT * FROM '+table+' ORDER BY 1')]
                   for table in ('destinations','uploads','upload_sessions','settings')}
        return jobs,files

    def audio(self,scope):
        value=b'Original registered audio bytes'
        return self.store.receive(scope['id'],'asr','input','voice.wav',len(value),io.BytesIO(value))

    def test_scalar_retry_creates_new_fifo_row_and_preserves_exact_old_settings(self):
        with self.fixture.server() as request:
            identifier=self.original();before=self.snapshot();old_settings=self.store.settings(identifier)
            status,reply=request('/jobs/'+identifier+'/requeue',{})
            self.assertEqual(status,202,reply);self.assertEqual(reply['retried_from'],identifier)
            self.assertNotEqual(reply['id'],identifier)
            status,new=request('/jobs/'+reply['id']);self.assertEqual(status,200)
            self.assertEqual(new['input'],json.loads(before[0][0]['input']))
            self.assertEqual(new['settings'],{**old_settings,'retried_from':identifier});self.assertNotIn('save_folder',new['settings'])
            self.assertEqual(new['status'],'queued')
            after=self.snapshot();self.assertIn(before[0][0],after[0])
            self.assertEqual(self.store.settings(identifier),old_settings)

    def test_captured_effective_defaults_are_preserved_when_old_input_omitted_them(self):
        with self.fixture.server() as request:
            captured={'values':{'prompt':'Original request','context':4096,'max_tokens':89,'json':True},
                      'presets':{'Model':'Original pinned model','Thinking':'Off'},'captured':True}
            identifier=self.original(payload={'prompt':'Original request'},settings=captured)
            status,reply=request('/jobs/'+identifier+'/requeue',{});self.assertEqual(status,202,reply)
            new=queue.find(reply['id'])
            self.assertEqual(new['input'],captured['values'])
            self.assertEqual(new['settings'],{**captured,'retried_from':identifier})
            self.assertEqual(self.store.settings(identifier),captured)

    def test_running_completed_and_full_queue_cannot_be_requeued(self):
        with self.fixture.server() as request:
            identifier=self.original(status='running');before=self.snapshot()
            self.assertEqual(request('/jobs/'+identifier+'/requeue',{})[0],409)
            self.assertEqual(self.snapshot(),before)
            queue.update(identifier,status='completed');before=self.snapshot()
            self.assertEqual(request('/jobs/'+identifier+'/requeue',{})[0],409)
            self.assertEqual(self.snapshot(),before)
            queue.update(identifier,status='failed')
            with queue.database() as con:
                for index in range(16):
                    con.execute('INSERT INTO jobs (id,kind,input,status,created) VALUES (?,?,?,?,?)',
                        (f'{index:032x}','text','{"prompt":"Queued"}','queued',queue.now()))
            before=self.snapshot();self.assertEqual(request('/jobs/'+identifier+'/requeue',{})[0],429)
            self.assertEqual(self.snapshot(),before)

    def test_chosen_folder_scope_reused_without_overwrites_and_attachment_is_fresh(self):
        with self.fixture.server() as request:
            scope=self.store.create_destination(self.personal,'asr');uploaded=self.audio(scope)
            original_file=Path(self.store.uploaded(uploaded['token'])['path'])
            identifier=self.original('asr',{'input':uploaded['token'],'language':'ru','model':'small','device':'cuda','task':'transcribe'},scope=scope)
            old_settings=self.store.settings(identifier);before=self.snapshot()
            status,reply=request('/jobs/'+identifier+'/requeue',{});self.assertEqual(status,202,reply)
            new=queue.find(reply['id']);self.assertNotEqual(new['input']['input'],uploaded['token'])
            copied=Path(self.store.uploaded(new['input']['input'])['path'])
            self.assertEqual(copied.read_bytes(),original_file.read_bytes());self.assertNotEqual(copied,original_file)
            self.assertEqual(new['settings']['save_folder'],scope['location'])
            self.assertEqual(new['settings']['presets'],old_settings['presets'])
            self.assertEqual(self.store.settings(identifier),old_settings);self.assertIn(before[0][0],self.snapshot()[0])
            folder=Path(scope['location'])/'Results';folder.mkdir();(folder/'Transcript.txt').write_text('Keep the old result',encoding='utf-8')
            result=self.root/'outputs/transcript.txt';result.parent.mkdir();result.write_text('New transcript',encoding='utf-8')
            artifact={'path':str(result),'bytes':result.stat().st_size,'sha256':hashlib.sha256(result.read_bytes()).hexdigest()}
            published=self.store.publish(reply['id'],{'artifacts':[artifact]})
            self.assertEqual((folder/'Transcript.txt').read_text(encoding='utf-8'),'Keep the old result')
            self.assertEqual(Path(published['artifacts'][0]['path']).name,'Transcript 2.txt')
            self.store.clean_staging(new['input']);self.assertTrue(original_file.exists());self.assertFalse(copied.exists())
            queue.update(reply['id'],status='failed')
            status,again=request('/jobs/'+reply['id']+'/requeue',{})
            self.assertEqual(status,202,again)
            next_input=queue.find(again['id'])['input']['input']
            self.assertEqual(Path(self.store.uploaded(next_input)['path']).read_bytes(),original_file.read_bytes())

    def test_cleaned_private_attachment_returns_restore_fields_without_new_rows(self):
        with self.fixture.server() as request:
            session=self.store.prepare_uploads('asr');uploaded=self.audio(session)
            payload={'input':uploaded['token'],'language':'ru','model':'small','device':'cuda','task':'transcribe'}
            identifier=self.original('asr',payload,status='cancelled',scope=session)
            self.store.clean_staging(payload);before=self.snapshot()
            status,reply=request('/jobs/'+identifier+'/requeue',{})
            self.assertEqual(status,409,reply);self.assertEqual(reply['missing_inputs'],['input'])
            self.assertEqual(reply['retry_input'],{key:value for key,value in payload.items() if key!='input'})
            self.assertFalse(reply['save_folder_required']);self.assertEqual(self.snapshot(),before)

    def test_exact_old_working_copy_recovers_a_changed_registered_source(self):
        with self.fixture.server() as request:
            scope=self.store.create_destination(self.personal,'asr');uploaded=self.audio(scope)
            old_source=Path(self.store.uploaded(uploaded['token'])['path']);staged=self.store.stage(uploaded['token'])
            original=staged.read_bytes();old_source.write_bytes(b'Changed source must remain untouched')
            identifier=self.original('asr',{'input':uploaded['token']},scope=scope)
            status,reply=request('/jobs/'+identifier+'/requeue',{});self.assertEqual(status,202,reply)
            new=queue.find(reply['id']);copied=Path(self.store.uploaded(new['input']['input'])['path'])
            self.assertEqual(copied.read_bytes(),original)
            self.assertEqual(old_source.read_bytes(),b'Changed source must remain untouched')

    def test_missing_folder_and_unhashed_legacy_path_restore_without_grants(self):
        with self.fixture.server() as request:
            scope=self.store.create_destination(self.personal,'asr')
            identifier=self.original('asr',{'input':'inputs/audio.wav','language':'ru'},scope=scope)
            Path(scope['location']).rmdir();before=self.snapshot()
            status,reply=request('/jobs/'+identifier+'/requeue',{});self.assertEqual(status,409)
            self.assertEqual(reply['missing_inputs'],['input']);self.assertTrue(reply['save_folder_required'])
            self.assertEqual(reply['retry_input'],{'language':'ru'});self.assertEqual(self.snapshot(),before)

    def test_failed_final_validation_rolls_back_new_capabilities_only(self):
        with self.fixture.server() as request:
            scope=self.store.create_destination(self.personal,'asr');uploaded=self.audio(scope)
            identifier=self.original('asr',{'input':uploaded['token']},scope=scope);before=self.snapshot()
            with mock.patch.object(queue,'validate',side_effect=ValueError('Rejected original contract')):
                self.assertEqual(request('/jobs/'+identifier+'/requeue',{})[0],400)
            self.assertEqual(self.snapshot(),before)
            self.assertEqual(list((self.root/'cache/private-uploads').glob('*/*')),[])

    def test_requeue_rejects_changed_body_and_cross_origin_requests(self):
        with self.fixture.server() as request:
            identifier=self.original();before=self.snapshot()
            self.assertEqual(request('/jobs/'+identifier+'/requeue',{'input':{'prompt':'Changed'}})[0],400)
            self.assertEqual(request('/jobs/'+identifier+'/requeue',{},headers={'Origin':'https://untrusted.example'})[0],400)
            self.assertEqual(self.snapshot(),before)

    def test_estimate_accepts_partial_drafts_without_reading_files_or_writing_state(self):
        with self.fixture.server() as request:
            self.assertFalse(self.store.state.exists())
            with mock.patch.object(self.store,'uploaded',side_effect=AssertionError('Do not inspect attachments')):
                for kind,payload in [('text',{'prompt':''}),('asr',{'input':'upload:'+'f'*32}),
                                     ('decision',{'state':'','question':'','options':''}),('image',{'width':768,'height':768})]:
                    status,value=request('/estimate',{'kind':kind,'input':payload})
                    self.assertEqual(status,200,value)
                    self.assertGreaterEqual(value['high_seconds'],value['low_seconds'])
                    self.assertIn('excludes queue and RAM waits',value['note'])
                for kind,slot in [('text','image'),('pipeline','resume')]:
                    status,value=request('/estimate',{'kind':kind,'input':{},'attachments':[slot]})
                    self.assertEqual(status,200,value)
                    self.assertTrue(queue.estimate_input(kind,{},[slot])[slot])
            self.assertFalse(self.store.state.exists())
            with queue.database() as con:self.assertEqual(con.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],0)
            for body in [{'kind':'image','input':{'width':777}}, {'kind':'music','input':{'seconds':1000}},
                         {'kind':'text','input':{'unknown':'field'}}, {'kind':'tts','input':{'speed':float('nan')}},
                         {'kind':'image','input':{'width':True}}, {'kind':'text','input':{'prompt':['bad']}},
                         {'kind':'text','attachments':['mask']},{'kind':'text','attachments':['image','image']},
                         {'kind':'text','attachments':[['image']]}]:
                self.assertEqual(request('/estimate',body)[0],400)

    def test_estimates_cache_bounded_completed_history_and_exclude_known_ram_waits(self):
        with self.fixture.server() as request:
            with queue.database() as con:
                for number in range(2):
                    con.execute('INSERT INTO jobs (id,kind,input,status,created,started,finished) VALUES (?,?,?,?,?,?,?)',
                        (f'{number:032x}','text','{"prompt":"Example","context":2048,"max_tokens":256}','completed',
                         '2026-10-21T12:00:00+08:00','2026-10-21T12:00:00+08:00','2026-10-21T12:01:00+08:00'))
            (queue.LOGS/('0'*32+'.memory.json')).write_text('{"state":"resumed","paused_seconds":3}',encoding='utf-8')
            status,value=request('/estimate',{'kind':'text','input':{}})
            self.assertEqual(status,200,value);self.assertEqual(value['samples'],1)
            self.assertLessEqual(len(queue.estimate_history()),128)
            with mock.patch.object(queue,'database',side_effect=AssertionError('History should remain cached')):
                self.assertEqual(request('/estimate',{'kind':'text','input':{}})[0],200)
            status,jobs=request('/jobs');self.assertEqual(status,200)
            self.assertTrue(all('estimate' in job for job in jobs['jobs']))


if __name__=='__main__':unittest.main()
