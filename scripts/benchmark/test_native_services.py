"""Native service contract fixtures: no live Studio or model processes."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from software_fixtures import temporary_directory
import unittest
from unittest.mock import Mock, patch

AUTOMATION = Path(__file__).resolve().parents[1]/'automation'
sys.path.insert(0, str(AUTOMATION))
import native_services as services
import n8n_integration as n8n

SPEC=importlib.util.spec_from_file_location('native_bootstrap',AUTOMATION/'native_service_bootstrap.py')
bootstrap=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(bootstrap)


class NativeServicesTests(unittest.TestCase):
    def test_environment_preserves_native_desktop_and_nvml_variables_not_secrets(self):
        with patch.dict(os.environ, {'HOME':'/home/example','ProgramFiles':'C:/Program Files',
                                    'N8N_ENCRYPTION_KEY':'secret','NODE_OPTIONS':'--require unsafe',
                                    'PYTHONPATH':'unsafe','LOCAL_AI_STUDIO_HOME':'old'}, clear=True):
            value=services.environment(Path('/studio'))
        self.assertEqual(value['HOME'],'/home/example')
        self.assertEqual(value['ProgramFiles'],'C:/Program Files')
        self.assertEqual(value['LOCAL_AI_STUDIO_HOME'],str(Path('/studio')))
        self.assertEqual(value['OLLAMA_HOST'],'127.0.0.1:11434')
        self.assertEqual(value['HF_HUB_OFFLINE'],'1')
        for name in ('N8N_ENCRYPTION_KEY','NODE_OPTIONS','PYTHONPATH'):self.assertNotIn(name,value)

    def test_unknown_commands_and_arbitrary_flags_are_rejected(self):
        with temporary_directory() as temporary:
            root=Path(temporary)
            for name,args in [('delete-all.ps1',()),('start-dashboard.ps1',('--listen','0.0.0.0')),
                              ('../shell.ps1',()),('start-unregistered.ps1',())]:
                with self.subTest(name=name),self.assertRaises(ValueError):services.control(name,args,root=root)
            with self.assertRaises(ValueError):services.command(root,'shell')
            with self.assertRaises(ValueError):services.command(root,'dashboard',{'command':'unsafe'})

    def test_core_commands_use_installed_native_interpreters(self):
        with temporary_directory() as temporary:
            root=Path(temporary)
            executable=root/'environments/studio'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
            executable.parent.mkdir(parents=True);executable.write_bytes(b'fixture')
            argv,cwd=services.command(root,'dashboard')
            self.assertEqual(argv,[str(executable),str(root/'scripts/automation/queue_server.py')])
            self.assertEqual(cwd,root)

    def test_comfy_backend_flags_are_truthful_and_loopback_only(self):
        with temporary_directory() as temporary:
            root=Path(temporary);(root/'apps/comfyui').mkdir(parents=True)
            (root/'apps/comfyui/main.py').write_text('# fixture',encoding='utf-8')
            with patch.object(services,'python_executable',return_value=Path(sys.executable)):
                for device in ('cuda','mps','cpu'):
                    with self.subTest(device=device),patch.object(services,'_torch_backend',return_value=device):
                        argv,_=services.command(root,'comfyui',{'preset':'advanced'})
                        self.assertEqual(argv[argv.index('--listen')+1],'127.0.0.1')
                        self.assertIn('--offline',argv);self.assertIn('--disable-all-custom-nodes',argv)
                        self.assertEqual('--cuda-device' in argv,device=='cuda')
                        self.assertEqual('--cpu' in argv,device=='cpu')
                        self.assertEqual('--bf16-vae' in argv,device=='cuda')
                        config=Path(argv[argv.index('--extra-model-paths-config')+1])
                        self.assertEqual(config,root/'state/comfyui/extra-model-paths.yaml')
                        self.assertEqual(json.loads(config.read_text(encoding='utf-8'))['local_music']['base_path'],str(root/'models/music'))
                        self.assertFalse((root/'configs/advanced-model-paths.yaml').exists())
                with patch.object(services,'_torch_backend',return_value='mps'),self.assertRaises(RuntimeError):
                    services.command(root,'comfyui',{'bf16_text_encoder':True})

    def test_posix_launch_detaches_without_shell_or_inherited_standard_input(self):
        with temporary_directory() as temporary:
            root=Path(temporary)
            with patch.object(services.subprocess,'Popen') as spawn:
                services._spawn_posix(['python','safe.py'],root,{'X':'y'},root/'out',root/'err')
            self.assertTrue(spawn.call_args.kwargs['start_new_session'])
            self.assertEqual(spawn.call_args.kwargs['stdin'],subprocess.DEVNULL)
            self.assertNotIn('shell',spawn.call_args.kwargs)

    def test_windows_bootstrap_accepts_only_fixed_native_commands(self):
        with temporary_directory() as temporary:
            root=Path(temporary);executable=root/'environments/studio/Scripts/python.exe'
            executable.parent.mkdir(parents=True);executable.write_bytes(b'fixture')
            (root/'logs').mkdir()
            request={'service':'dashboard','argv':[str(executable),str(root/'scripts/automation/queue_server.py')],
                     'cwd':str(root),'stdout':str(root/'logs/out'),'stderr':str(root/'logs/err')}
            self.assertEqual(bootstrap.validate(request,root)[1],root)
            for argv in [[str(executable),'-c','print(1)'],[str(executable),str(root/'scripts/automation/queue_server.py'),'--listen','0.0.0.0']]:
                with self.assertRaises(ValueError):bootstrap.validate({**request,'argv':argv},root)
            with self.assertRaises(ValueError):bootstrap.validate({**request,'stdout':str(root/'outside')},root)

    def test_pid_reuse_and_executable_changes_are_never_stopped(self):
        with temporary_directory() as temporary:
            root=Path(temporary);(root/'logs').mkdir()
            (root/'logs/queue-process.json').write_text(json.dumps({'pid':123,'executable':sys.executable,'create_time':10}),encoding='utf-8')
            process=Mock();process.exe.return_value=sys.executable;process.create_time.return_value=11
            with patch.object(services.psutil,'Process',return_value=process),self.assertRaisesRegex(RuntimeError,'identity changed'):
                services.recorded_process(root,'dashboard')
            process.terminate.assert_not_called()

    def test_unrecorded_occupied_port_is_never_adopted(self):
        with temporary_directory() as temporary:
            root=Path(temporary)
            with patch.object(services,'_port_available',return_value=False),patch.object(services,'command') as command:
                with self.assertRaisesRegex(RuntimeError,'unrecorded'):services._start('dashboard',root=root)
                command.assert_not_called()

    def test_busy_engine_is_not_terminated(self):
        with temporary_directory() as temporary:
            root=Path(temporary);process=Mock()
            with patch.object(services,'recorded_process',return_value=(process,{})),patch.object(services,'_verified_listener',return_value=process),patch.object(services,'_queue_idle'),patch.object(services,'_json',return_value={'queue_running':[1]}):
                with self.assertRaisesRegex(RuntimeError,'running or queued'):services._stop('comfyui',root=root)
            process.terminate.assert_not_called()

    def test_macos_owned_socket_fallback_checks_exact_pid_and_loopback(self):
        process=Mock();process.pid=123;process.children.return_value=[]
        process.net_connections.side_effect=services.psutil.AccessDenied(123)
        process.cmdline.return_value=['python','safe.py']
        reply=subprocess.CompletedProcess([],0,'p123\nn127.0.0.1:8002\n','')
        with patch.object(services.sys,'platform','darwin'),patch.object(Path,'is_file',return_value=True),patch.object(services.subprocess,'run',return_value=reply) as command:
            self.assertIs(services._verified_listener(process,8002,'safe.py'),process)
            self.assertIn('123',command.call_args.args[0]);self.assertIn('-iTCP:8002',command.call_args.args[0])
            command.return_value=subprocess.CompletedProcess([],0,'p123\nn*:8002\n','')
            with self.assertRaisesRegex(RuntimeError,'non-loopback'):services._verified_listener(process,8002)

    def test_n8n_posix_enrollment_rechecks_files_without_profile_access(self):
        with temporary_directory() as temporary:
            root=Path(temporary);package=root/'n8n';(package/'bin').mkdir(parents=True)
            (package/'package.json').write_text('{"name":"n8n","version":"2.0.0"}',encoding='utf-8')
            (package/'bin/n8n').write_text('// fixture',encoding='utf-8')
            (package/'LICENSE.md').write_text('Fixture license',encoding='utf-8')
            node=root/'node';node.write_bytes(b'fixture')
            n8n.configure_runtime(package,node,root=root)
            self.assertEqual(n8n.verify_runtime(root=root)['node'],str(node.resolve()))
            self.assertFalse((root/'state').exists())
            node.write_bytes(b'changed')
            with self.assertRaisesRegex(RuntimeError,'changed'):n8n.verify_runtime(root=root)


if __name__=='__main__':unittest.main()
