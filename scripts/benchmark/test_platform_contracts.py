"""Capture/recovery invariants for the new model choices; no live model jobs."""
import copy
import contextlib
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from software_fixtures import temporary_directory
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts/automation'))
import queue_contracts as contracts
import studio_pipeline as pipeline
import task_estimates
import ollama_import
import model_registry


class PlatformContracts(unittest.TestCase):
    def setUp(self):
        # These cases check immutable selection/configuration contracts. Separate
        # registry and native-platform suites exercise actual file availability
        # and OS capability admission without installed workstation weights.
        self.stack=contextlib.ExitStack();self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch.object(model_registry.REGISTRY,'available',return_value=(True,None)))
        self.stack.enter_context(mock.patch('model_capabilities.require_supported',return_value={'supported':True}))
        self.stack.enter_context(mock.patch.object(contracts,'is_legacy_workstation',return_value=True))

    def test_captured_controls_and_model_specific_defaults_are_truthful(self):
        original={'article':'Original user text','model_id':'qwen35-summary','tuning':{'temperature':.35}}
        before=copy.deepcopy(original);values,snapshot=contracts.effective_settings('ncm',original)
        self.assertEqual(original,before)
        self.assertEqual(snapshot['model']['tuning']['temperature'],.35)
        self.assertNotIn('Concept levels',snapshot['presets'])
        values,snapshot=contracts.effective_settings('decision',{'state':'State','question':'Question','options':'A\nB','model_id':'laya-english'})
        self.assertEqual(values['max_length'],512)

    def test_pipeline_captures_all_six_models_and_rejects_unknown_stage_or_controls(self):
        _,snapshot=contracts.effective_settings('pipeline',{'topic':'Original user topic','stage_models':{'tts':'kitten-nano'}})
        self.assertEqual(set(snapshot['stage_models']),{'text','image','video','tts','asr','music'})
        self.assertEqual(snapshot['stage_models']['tts']['id'],'kitten-nano')
        with self.assertRaises(ValueError):contracts.stage_selections({'stage_models':{'command':'untrusted'}})
        with self.assertRaises(ValueError):contracts.stage_selections({'stage_tuning':{'image':{'arbitrary_node':'untrusted'}}})

    def test_changed_pipeline_model_or_controls_are_rejected_before_any_generation(self):
        selected={'image':{'id':'same-id','manifest_sha256':'current','tuning':{'steps':8}}}
        for old in ({}, {'image':{'id':'same-id','manifest_sha256':'old','tuning':{'steps':8}}},
                    {'image':{'id':'same-id','manifest_sha256':'current','tuning':{'steps':4}}}):
            with temporary_directory() as tmp:
                root=Path(tmp);prior=root/'prior.json';options={'topic':'Original topic','resume':str(prior)}
                prior.write_text(json.dumps({'topic':options['topic'],'options':{},'stage_models':old}),encoding='utf-8')
                original=prior.read_bytes()
                with mock.patch('model_registry.verify_selection',side_effect=lambda value:value),mock.patch('job_runtime.project_file',return_value=prior),mock.patch.object(pipeline,'chat') as inference:
                    with self.assertRaisesRegex(ValueError,'models and inference controls'):pipeline.make_story(options,root/'work',selected)
                    inference.assert_not_called()
                self.assertEqual(prior.read_bytes(),original)

    def test_estimates_scale_steps_and_never_mix_different_model_histories(self):
        self.assertGreater(task_estimates.estimate('music',{'model_id':'ace15-base','tuning':{'steps':32}})['high_seconds'],
                           task_estimates.estimate('music',{'model_id':'ace15-turbo','tuning':{'steps':8}})['high_seconds'])
        history=[{'kind':'image','status':'completed','input':{'model_id':'sdxl-lightning-4step'},'started':'2026-10-23T00:00:00+00:00','finished':'2026-10-23T00:00:45+00:00'}]
        self.assertEqual(task_estimates.estimate('image',{'model_id':'sdxl-lightning-8step'},history)['samples'],0)

    def test_gguf_registration_rejects_arbitrary_paths_without_connecting(self):
        with mock.patch.object(ollama_import,'api') as network:
            with self.assertRaises(ValueError):ollama_import.register_ollama(ROOT/'outputs/arbitrary.gguf',{}, {'id':'valid-model'})
            network.assert_not_called()

    def test_gguf_registration_never_replaces_an_existing_tag(self):
        with temporary_directory() as tmp:
            root=Path(tmp);source=root/'models/llm/imports/model.gguf';source.parent.mkdir(parents=True);source.write_bytes(b'fixture weights')
            inspection={'architecture':'llama','stored_parameters':100,'vision':False}
            tag='studio-import/test-model-aaaaaaaaaaaa:latest'
            with mock.patch.object(ollama_import,'ROOT',root),mock.patch.object(ollama_import,'inspect_gguf',return_value=inspection),mock.patch.object(ollama_import.shutil,'disk_usage',return_value=type('Disk',(),{'free':100*1024**3})()),mock.patch.object(ollama_import,'job_lock',side_effect=contextlib.nullcontext),mock.patch.object(ollama_import,'owned_running',return_value=True),mock.patch.object(ollama_import,'_owned_listener'),mock.patch.object(ollama_import.uuid,'uuid4',return_value=type('UUID',(),{'hex':'a'*32})()),mock.patch.object(ollama_import,'api',return_value={'models':[{'name':tag}]}),mock.patch.object(ollama_import,'_blob') as upload:
                with self.assertRaisesRegex(ValueError,'already exists'):ollama_import.register_ollama(source,inspection,{'id':'test-model','license':'MIT'})
                upload.assert_not_called()
            self.assertEqual(source.read_bytes(),b'fixture weights')


if __name__=='__main__':unittest.main()
