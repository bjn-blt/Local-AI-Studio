"""Default output persistence and private engine staging, without inference."""
import hashlib
import io
from pathlib import Path
import unittest
from unittest import mock

from scripts.benchmark import test_optional_storage as fixtures
from input_storage import engine_directory,image_path


class StorageDefaultsTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.OptionalStorageTests();self.fixture.setUp()
        self.store=self.fixture.store;self.root=self.fixture.root

    def tearDown(self):self.fixture.tearDown()

    def test_default_output_roundtrip_persists_settings_artifact_and_nonoverwriting_export(self):
        with self.fixture.server() as request:
            status,selected=request('/storage/default',{'kind':'music'})
            self.assertEqual(status,201,selected)
            self.assertTrue(Path(selected['location']).is_relative_to(self.root/'outputs'))
            status,job=request('/jobs',{'kind':'music','input':{'prompt':'A test fixture'},'destination':selected['id']})
            self.assertEqual(status,202,job)
            self.assertEqual(self.store.settings(job['id'])['save_folder'],selected['location'])
            source=self.root/'outputs/fixture.flac';source.write_bytes(b'fixture bytes only')
            result={'artifacts':[{'path':str(source),'bytes':source.stat().st_size,'sha256':hashlib.sha256(source.read_bytes()).hexdigest()}]}
            first=self.store.publish(job['id'],result);second=self.store.publish(job['id'],first)
            self.assertEqual(first['artifacts'][0]['url'],second['artifacts'][0]['url'])
            self.assertEqual(self.store.artifact_path(first['artifacts'][0]['url'].split('/')[-1]).read_bytes(),source.read_bytes())
            self.assertTrue(Path(first['artifacts'][0]['path']).is_file())

    def test_default_endpoint_has_no_arbitrary_path_or_cross_origin_authority(self):
        with self.fixture.server() as request:
            for body in ({'kind':'music','path':str(self.fixture.personal)},{'kind':'text'},{'kind':'unknown'},{'kind':'service'}):
                self.assertEqual(request('/storage/default',body)[0],400)
            self.assertEqual(request('/storage/default',{'kind':'music'},headers={'Origin':'https://other.example'})[0],400)
        self.assertFalse((self.root/'outputs').exists())

    def test_changed_default_root_is_rejected_before_writing(self):
        resolve=Path.resolve
        def redirected(path,*args,**kwargs):
            return self.fixture.personal if path==self.root/'outputs' else resolve(path,*args,**kwargs)
        with mock.patch.object(Path,'resolve',redirected):
            with self.assertRaises(ValueError):self.store.default_destination('music')
        self.assertEqual(list(self.fixture.personal.iterdir()),[])

    def test_new_uploads_stage_only_in_cache_and_cleanup_preserves_originals(self):
        session=self.store.prepare_uploads('search');data=b'{"documents":[]}'
        upload=self.store.receive(session['id'],'search','index','selected.json',len(data),io.BytesIO(data))
        source=Path(self.store.uploaded(upload['token'])['path']);staged=self.store.stage(upload['token'])
        self.assertEqual(staged.parent,self.root/'cache/engine-inputs/indexes')
        self.assertEqual(staged.read_bytes(),data);self.assertFalse((self.root/'inputs').exists())
        self.store.clean_working_copy(self.store.uploaded(upload['token']))
        self.assertFalse(staged.exists());self.assertEqual(source.read_bytes(),data)

    def test_explicit_legacy_image_is_copied_without_moving_or_deleting_source(self):
        source=self.root/'inputs/images/old.png';source.parent.mkdir(parents=True);source.write_bytes(b'explicit legacy bytes')
        selected=image_path('old.png',self.root)
        self.assertEqual(selected.parent,self.root/'cache/engine-inputs/images')
        self.assertEqual(selected.read_bytes(),source.read_bytes());self.assertTrue(source.is_file())
        source.write_bytes(b'new legacy content')
        with self.assertRaisesRegex(ValueError,'changed'):image_path('old.png',self.root)
        self.assertEqual(selected.read_bytes(),b'explicit legacy bytes')
        for name in ('../old.png',r'..\old.png','C:old.png'):
            with self.assertRaises(ValueError):image_path(name,self.root)

    def test_stage_directory_replacement_cannot_write_or_cleanup_personal_files(self):
        resolve=Path.resolve
        def redirected(path,*args,**kwargs):
            return self.fixture.personal if path==self.root/'cache/engine-inputs/images' else resolve(path,*args,**kwargs)
        with mock.patch.object(Path,'resolve',redirected):
            with self.assertRaises(ValueError):engine_directory(self.root)
        self.assertEqual(list(self.fixture.personal.iterdir()),[])

    def test_replaced_selected_folder_never_writes_to_a_new_target(self):
        selected=self.store.create_destination(self.fixture.personal,'search')
        resolve=Path.resolve
        def redirected(path,*args,**kwargs):
            return self.fixture.personal if path==Path(selected['location']) else resolve(path,*args,**kwargs)
        with mock.patch.object(Path,'resolve',redirected):
            with self.assertRaises(ValueError):self.store.receive(selected['id'],'search','index','data.json',2,io.BytesIO(b'{}'))
        self.assertFalse((self.fixture.personal/'Inputs').exists())


if __name__=='__main__':unittest.main()
