"""Read-only status/handoff fixtures. No actual n8n profile or model jobs."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
import n8n_integration as module


class DashboardTests(unittest.TestCase):
    def dashboard(self,observed=None,supported=True):
        capabilities={'owned':{'supported':supported,'runtime_version':'2.43.5'},'license_note':'Separate runtime'}
        with patch.object(module,'capabilities',return_value=capabilities),patch.object(module,'owned_status',return_value=observed or {}) as status:
            value=module.dashboard_state()
            if supported:status.assert_called_once_with(root=module.ROOT,health_timeout=1,control_timeout=1)
            else:status.assert_not_called()
            return value
    def test_owned_states_are_distinct_and_stop_requires_known_idle_control(self):
        self.assertEqual(self.dashboard(supported=False)['owned']['state'],'unconfigured')
        self.assertEqual(self.dashboard()['owned']['state'],'stopped')
        self.assertTrue(self.dashboard()['owned']['can_start'])
        self.assertEqual(self.dashboard({'running':True})['owned']['state'],'starting')
        ready={'running':True,'ready':True,'control_ready':True,'active_executions':0}
        self.assertTrue(self.dashboard(ready)['owned']['can_stop'])
        for active in [1,None,False,-1]:
            self.assertFalse(self.dashboard({**ready,'active_executions':active})['owned']['can_stop'])
    def test_raw_secrets_paths_process_details_never_reach_dashboard(self):
        value=self.dashboard({'running':True,'ready':True,'error':'C:/private TOKEN','pid':123,'token':'TOKEN'})
        self.assertEqual(value['owned']['state'],'error')
        self.assertNotIn('TOKEN',json.dumps(value));self.assertNotIn('private',json.dumps(value))
        self.assertEqual(value['external']['state'],'not_checked')
    def test_safe_errors_do_not_echo_remote_content_or_keys(self):
        for error in [urllib.error.HTTPError('https://private?key=SECRET',401,'SECRET',{},None),RuntimeError('SECRET C:/private'),ValueError('SECRET')]:
            value=module.safe_error(error);self.assertNotIn('SECRET',json.dumps(value));self.assertNotIn('private',json.dumps(value))
            self.assertIn('message',value)
    def test_reachability_is_retained_when_api_key_is_rejected(self):
        error=urllib.error.HTTPError('http://127.0.0.1:5678/api',403,'SECRET',{},None)
        with patch.object(module.N8nClient,'request',side_effect=[{'status':'ok'},error]) as request:
            value=module.connection_status('http://127.0.0.1:5678','SECRET')
            self.assertTrue(value['reachable']);self.assertFalse(value['api_authenticated']);self.assertEqual(value['state'],'key_error')
            self.assertNotIn('SECRET',json.dumps(value));self.assertEqual(request.call_count,2)
    def test_health_only_does_not_request_any_workflow_or_key(self):
        with patch.object(module.N8nClient,'request',return_value={'status':'ok'}) as request:
            value=module.connection_status('http://127.0.0.1:5678')
            self.assertTrue(value['reachable']);self.assertFalse(value['api_authenticated'])
            request.assert_called_once_with('/healthz',timeout=5)
        for key in ['bad\nkey',42]:
            with self.assertRaises(ValueError):module.N8nClient('http://127.0.0.1:5678',key)
    def test_unreachable_status_is_sanitized_and_not_a_false_authentication_failure(self):
        with patch.object(module.N8nClient,'request',side_effect=urllib.error.URLError('SECRET')):
            value=module.connection_status('http://127.0.0.1:5678')
            self.assertEqual(value['state'],'unreachable');self.assertFalse(value['reachable']);self.assertNotIn('SECRET',json.dumps(value))
    def test_current_task_preserves_fields_without_files_and_blank_is_explicit(self):
        payload={'prompt':'My exact text','context':2048,'max_tokens':32,'json':False}
        before=json.dumps(payload);value=module.studio_workflow('text',payload,'current')
        settings=next(node for node in value['nodes'] if node['name']=='Studio settings')
        captured=next(item['value'] for item in settings['parameters']['assignments']['assignments'] if item['name']=='input')
        self.assertEqual(json.loads(captured),payload);self.assertEqual(json.dumps(payload),before);self.assertFalse(value['active'])
        self.assertFalse(module.studio_workflow('text',{},'blank')['active'])
        for kind,payload,source in [('text',{'prompt':'secret'},'blank'),('service',{},'current'),('text',{},'current')]:
            with self.assertRaises(ValueError):module.studio_workflow(kind,payload,source)
    def test_files_cannot_be_silently_dropped_or_read_by_the_ui_handoff(self):
        with patch('queue_contracts.project_file',side_effect=AssertionError('Must not read files')):
            for kind,payload in [('text',{'prompt':'caption','image':'upload:private'}),('asr',{}),('upscale',{}),('pipeline',{'topic':'x','resume':'private.json'})]:
                with self.assertRaisesRegex(ValueError,'file inputs'):module.studio_workflow(kind,payload,'current')


if __name__=='__main__':unittest.main()
