"""Native core boundaries with disposable storage; no model or service launches."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock,patch
from software_fixtures import temporary_directory

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
import platform_runtime as runtime
import native_dialogs as dialogs
import native_provisioning as setup
import gpu_support as gpu
import queue_contracts as contracts
import job_runtime as jobs

class NativePlatformTests(unittest.TestCase):
    def test_private_interpreter_layout_on_all_three_systems(self):
        with temporary_directory() as temporary:
            root=Path(temporary)
            for system,suffix in [('windows','Scripts/python.exe'),('macos','bin/python'),('linux','bin/python')]:
                self.assertEqual(runtime.python_executable('studio',root,system=system),root/'environments/studio'/suffix)
            for unsafe in ('../other','shell.exe','studio/extra',''):
                with self.assertRaises(ValueError):runtime.python_executable(unsafe,root)

    def test_new_native_root_defaults_auto_and_explicit_cuda_retained(self):
        with temporary_directory() as temporary:
            root=Path(temporary);(root/'configs').mkdir()
            self.assertEqual(runtime.backend_policy(root),'auto')
            (root/'configs/native-runtime.json').write_text(json.dumps({'backend':'cuda'}),encoding='utf-8')
            self.assertEqual(runtime.backend_policy(root),'cuda')
            (root/'configs/native-runtime.json').write_text(json.dumps({'backend':'arbitrary'}),encoding='utf-8')
            with self.assertRaises(ValueError):runtime.backend_policy(root)

    def test_native_default_model_selection_is_captured(self):
        selected={'id':'example-model','name':'Example','architecture':'Example','adapter':'ollama','execution':{'vision':False},'tuning':{},'components':[]}
        with patch.object(contracts,'is_legacy_workstation',return_value=False),patch('model_registry.capture_selection',return_value=selected) as capture:
            values,settings=contracts.effective_settings('text',{'prompt':'User text'})
        capture.assert_called_once();self.assertEqual(values['model_id'],'example-model');self.assertEqual(settings['model'],selected)
        self.assertEqual(values['prompt'],'User text')

    def test_comfy_metal_is_allowed_only_on_mac_and_cpu_only_when_explicit(self):
        for system,backend,device,allowed in [('macos','auto','mps',True),('windows','cuda','cpu',False),('linux','auto','cpu',False),('linux','cpu','cpu',True),('linux','cuda','cuda',True)]:
            with self.subTest(system=system,backend=backend),patch.object(gpu,'system_name',return_value=system),patch.object(gpu,'backend_policy',return_value=backend):
                stats={'devices':[{'type':device}]}
                if allowed:self.assertEqual(gpu.require_comfy_cuda(stats),stats['devices'])
                else:
                    with self.assertRaises(RuntimeError):gpu.require_comfy_cuda(stats)

    def test_native_dialogs_fixed_argv_cancel_and_missing_linux_tools(self):
        with temporary_directory() as temporary:
            root=Path(temporary)
            with patch.object(dialogs,'system_name',return_value='macos'),patch.object(dialogs.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'/chosen folder\n','')) as run:
                self.assertEqual(dialogs.choose_folder(root),'/chosen folder');self.assertEqual(run.call_args.args[0][0],'/usr/bin/osascript');self.assertNotIn('shell',run.call_args.kwargs)
            with patch.object(dialogs,'system_name',return_value='linux'),patch.object(dialogs.shutil,'which',return_value='/usr/bin/zenity'),patch.object(dialogs.subprocess,'run',return_value=subprocess.CompletedProcess([],1,'','')):
                self.assertIsNone(dialogs.choose_folder(root))
            with patch.object(dialogs,'system_name',return_value='linux'),patch.object(dialogs.shutil,'which',return_value=None):
                with self.assertRaisesRegex(RuntimeError,'default output'):dialogs.choose_folder(root)

    def test_setup_get_only_plans_never_installs_or_starts(self):
        packs=Mock();packs.list_packs.return_value=[{'id':'model','files_present':False,'total_bytes':1,'capability':{'supported':True,'reason':None}}]
        models=Mock();models.plan_runtime.return_value={'id':'tts','existing':False}
        engines=Mock();engines.plan_runtime.return_value={'id':'ollama'}
        with temporary_directory() as temporary,patch.object(setup,'ROOT',Path(temporary)),patch.object(setup,'_modules',return_value=(packs,models,engines)),patch.object(setup,'operation',return_value=None):
            value=setup.setup();self.assertEqual(len(value['runtimes']),5);self.assertFalse(value['packs'][0]['installed'])
        packs.install_pack.assert_not_called();models.install_runtime.assert_not_called();engines.install_runtime.assert_not_called()

    def test_setup_requires_fresh_exact_plan_and_explicit_acceptance(self):
        value={'id':'example','type':'model','download_bytes':12,'license':'MIT','free_disk_bytes':100}
        with patch.object(setup,'_PLANS',{}),patch.object(setup,'_OPERATION',None),patch.object(setup,'_plan',return_value=value.copy()):
            planned=setup.plan('model','example')
            with self.assertRaises(ValueError):setup.install('model','example',False,planned['plan_sha256'])
            with self.assertRaises(ValueError):setup.install('model','other',True,planned['plan_sha256'])
            self.assertEqual(setup._fingerprint(value),setup._fingerprint({**value,'free_disk_bytes':1}))
            with patch.object(setup,'_plan',return_value={**value,'download_bytes':13}):
                with self.assertRaisesRegex(ValueError,'changed'):setup.install('model','example',True,planned['plan_sha256'])

    def test_interrupted_setup_is_read_only_and_does_not_claim_success(self):
        with temporary_directory() as temporary,patch.object(setup,'ROOT',Path(temporary)),patch.object(setup,'_OPERATION',None):
            path=Path(temporary)/'state/native-setup/operation.json';path.parent.mkdir(parents=True);path.write_text('{"status":"running"}',encoding='utf-8')
            self.assertEqual(setup.operation()['status'],'interrupted');self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['status'],'running')

    def test_native_media_requires_enrolled_content_hashes(self):
        import hashlib
        with temporary_directory() as temporary,patch.object(jobs,'ROOT',Path(temporary)),patch.object(jobs,'is_legacy_workstation',return_value=False):
            root=Path(temporary);(root/'configs').mkdir()
            with self.assertRaisesRegex(RuntimeError,'Enroll'):jobs.ffmpeg_bins()
            executables={};checksums={}
            for name in ('ffmpeg','ffprobe'):
                path=root/name;path.write_bytes(b'enrolled test binary');executables[name]=str(path);checksums[name]=hashlib.sha256(path.read_bytes()).hexdigest()
            (root/'configs/native-runtime.json').write_text(json.dumps({'executables':executables,'binary_sha256':checksums}),encoding='utf-8')
            self.assertEqual(jobs.ffmpeg_bins(),executables)
            (root/'ffmpeg').write_bytes(b'changed')
            with self.assertRaisesRegex(RuntimeError,'changed'):jobs.ffmpeg_bins()

if __name__=='__main__':unittest.main()
