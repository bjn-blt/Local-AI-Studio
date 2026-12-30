"""Bounded experiment requests, immutable artifacts and inherited GPU guards."""
import json
from pathlib import Path
import sys
import tempfile
from software_fixtures import temporary_directory
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
from queue_contracts import effective_settings,validate
from research_inputs import decision_question
from gpu_support import waiting_memory
import research_worker


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.legacy_contract=mock.patch('queue_contracts.is_legacy_workstation',return_value=True)
        self.legacy_contract.start();self.addCleanup(self.legacy_contract.stop)

    def test_choice_score_and_boolean_retain_user_wording(self):
        original={'state':'lowercase text — Қазақша','question':'which category?','options':'first option\nSecond Option','decision_type':'choice'}
        self.assertEqual(decision_question(original)['decision']['criteria'],{'first option':'first option','Second Option':'Second Option'})
        self.assertEqual(decision_question({**original,'decision_type':'score'})['decision']['criteria'],['first option','Second Option'])
        self.assertEqual(decision_question({**original,'options':'','decision_type':'noul'})['decision'],{'type':'noul','instructions':'which category?'})
        self.assertEqual(original['state'],'lowercase text — Қазақша')

    def test_ambiguous_or_oversized_options_and_hidden_boolean_options_rejected(self):
        base={'state':'x','question':'x'}
        for options in ('','only one','same\nSAME','x'*121+'\ny','\n'.join(map(str,range(13)))):
            with self.assertRaises(ValueError):validate('decision',{**base,'options':options})
        with self.assertRaises(ValueError):validate('decision',{**base,'decision_type':'noul','options':'hidden'})

    def test_old_generation_contract_and_new_snapshot_values_preserved(self):
        state={'state':'do NOT change This','question':'which team?','options':'billing\nsupport'}
        validate('decision',state);values,settings=effective_settings('decision',state)
        self.assertEqual(values['state'],state['state']);self.assertEqual(values['max_length'],1024)
        self.assertEqual(settings['presets']['Device'],'CUDA')
        self.assertEqual(effective_settings('image',{'prompt':'test'})[0]['width'],768)
        self.assertEqual(effective_settings('ncm',{'article':'my article'})[0],{'seed':42,'article':'my article'})

    def test_research_jobs_inherit_ram_gate_and_do_not_accept_arbitrary_models(self):
        for kind in ('decision','ncm'):
            self.assertIsNotNone(waiting_memory(kind,1*2**30));self.assertIsNone(waiting_memory(kind,3*2**30))
        with self.assertRaises(ValueError):validate('ncm',{'article':'text','checkpoint':'C:\\private.pt'})
        with self.assertRaises(ValueError):validate('decision',{'state':'x','question':'x','decision_type':'noul','device':'cpu'})

    def test_missing_research_source_refused_before_model_import(self):
        with temporary_directory() as directory:
            root=Path(directory);file=root/'models/research/ncm-xsum/generator.pt';file.parent.mkdir(parents=True);file.write_bytes(b'changed')
            with mock.patch.object(research_worker,'ROOT',root):
                with self.assertRaisesRegex(RuntimeError,'runtime source is missing'):research_worker.verify_files('ncm')
                expected=('apps/ncm/models/vqvae.py','apps/ncm/models/next_concept.py','apps/ncm/tokenization/hf_tokenizer.py')
                for relative in expected:
                    path=root/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('# reviewed fixture only',encoding='utf-8')
                self.assertIsNone(research_worker.verify_files('ncm'))
                self.assertFalse((root/'reports').exists(),'Private workstation receipts are not a portable runtime requirement')


if __name__=='__main__':unittest.main()
