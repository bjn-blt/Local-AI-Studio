"""CPU-only contract/graph checks for captured fixed-adapter model choices."""
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
from software_fixtures import temporary_directory
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts/automation'))
import generate_image
import generate_advanced
import job_runtime
import model_registry

SPEC = importlib.util.spec_from_file_location('generate_extra_adapter', ROOT/'scripts/automation/generate-extra.py')
EXTRA = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EXTRA)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.legacy_graph=mock.patch.object(generate_image,'is_legacy_workstation',return_value=True)
        self.legacy_graph.start();self.addCleanup(self.legacy_graph.stop)

    def test_selected_image_checkpoint_and_tuning_preserve_legacy_defaults(self):
        legacy = generate_image.workflow('Original words', 768, 768, 42, 'fixture')
        self.assertEqual(legacy['1']['inputs']['ckpt_name'], 'sdxl_lightning_4step.safetensors')
        self.assertEqual({key: legacy['5']['inputs'][key] for key in ('steps', 'cfg', 'sampler_name', 'scheduler')},
                         {'steps': 4, 'cfg': 1.0, 'sampler_name': 'euler', 'scheduler': 'sgm_uniform'})
        selection = {'execution': {'checkpoint': 'selected.safetensors'},
                     'tuning': {'steps': 20, 'cfg': 5.5, 'sampler': 'dpmpp_2m', 'scheduler': 'karras', 'negative_prompt': 'No text, no watermark'}}
        saved = copy.deepcopy(selection)
        graph = generate_image.workflow('Original words', 768, 768, 194, 'fixture', selection=selection)
        self.assertEqual(graph['1']['inputs']['ckpt_name'], 'selected.safetensors')
        self.assertEqual(graph['2']['inputs']['text'], 'Original words')
        self.assertEqual(graph['3']['inputs']['text'], 'No text, no watermark')
        self.assertEqual({key: graph['5']['inputs'][key] for key in ('steps', 'cfg', 'sampler_name', 'scheduler', 'seed')},
                         {'steps': 20, 'cfg': 5.5, 'sampler_name': 'dpmpp_2m', 'scheduler': 'karras', 'seed': 194})
        self.assertEqual(selection, saved, 'graph construction must not rewrite the captured choice')

    def test_video_choice_selects_components_and_preserves_native_default_sigmas(self):
        legacy = generate_advanced.video_graph('Motion', 42, 512, 320, 49)
        self.assertEqual(legacy['8']['class_type'], 'ManualSigmas')
        self.assertEqual(legacy['1']['inputs']['ckpt_name'], 'ltxv-2b-0.9.8-distilled-fp8.safetensors')
        graph = generate_advanced.video_graph('Motion', 77, 512, 320, 49, selection={
            'execution': {'checkpoint': 'video-alt.safetensors', 'text_encoder': 'encoder-alt.safetensors'},
            'tuning': {'steps': 12, 'cfg': 2.0, 'sampler': 'heun', 'scheduler': 'simple'}})
        self.assertEqual(graph['1']['inputs']['ckpt_name'], 'video-alt.safetensors')
        self.assertEqual(graph['2']['inputs']['clip_name'], 'encoder-alt.safetensors')
        self.assertEqual(graph['8']['class_type'], 'BasicScheduler')
        self.assertEqual(graph['8']['inputs']['steps'], 12)
        self.assertEqual(graph['7']['inputs']['sampler_name'], 'heun')
        self.assertEqual(graph['9']['inputs']['cfg'], 2.0)
        self.assertEqual(graph['9']['inputs']['noise_seed'], 77)

    def test_music_choice_routes_encoder_planner_vae_and_effective_tuning(self):
        graph = generate_advanced.music_graph('A vocal song', 81, 20, planner=True, lyrics='My exact words', selection={
            'execution': {'checkpoint': 'music-alt.safetensors', 'text_encoder': 'text-alt.safetensors',
                          'planner': 'planner-alt.safetensors', 'vae': 'vae-alt.safetensors'},
            'tuning': {'steps': 10, 'cfg': 1.5, 'sampler': 'heun', 'scheduler': 'normal', 'bpm': 120}})
        self.assertEqual(graph['1']['inputs']['unet_name'], 'music-alt.safetensors')
        self.assertEqual(graph['2']['inputs']['clip_name1'], 'text-alt.safetensors')
        self.assertEqual(graph['2']['inputs']['clip_name2'], 'planner-alt.safetensors')
        self.assertEqual(graph['3']['inputs']['vae_name'], 'vae-alt.safetensors')
        self.assertEqual(graph['4']['inputs']['bpm'], 120)
        self.assertTrue(graph['4']['inputs']['generate_audio_codes'])
        self.assertIn('My exact words', graph['4']['inputs']['lyrics'])
        self.assertEqual({key: graph['8']['inputs'][key] for key in ('steps', 'cfg', 'sampler_name', 'scheduler')},
                         {'steps': 10, 'cfg': 1.5, 'sampler_name': 'heun', 'scheduler': 'normal'})
        legacy = generate_advanced.music_graph('Instrumental', 42, 10)
        self.assertEqual(legacy['2']['class_type'], 'CLIPLoader')
        self.assertEqual(legacy['8']['inputs']['steps'], 8)

    def test_geometry_and_upscale_choices_only_change_their_fixed_adapter_fields(self):
        graph = EXTRA.graph_for('3d', 'attached.png', 78, 128, algorithm='basic', selection={
            'execution': {'checkpoint': 'shape-alt.safetensors'}, 'tuning': {'steps': 12, 'cfg': 1.5, 'guidance': 5}})
        self.assertEqual(graph['1']['inputs']['ckpt_name'], 'shape-alt.safetensors')
        self.assertEqual(graph['7']['inputs']['steps'], 12)
        self.assertEqual(graph['7']['inputs']['cfg'], 1.5)
        self.assertEqual(graph['7']['inputs']['seed'], 78)
        self.assertEqual(graph['5']['inputs']['guidance'], 5)
        self.assertEqual(graph['8']['inputs']['octree_resolution'], 128)
        self.assertEqual(graph['9']['inputs']['algorithm'], 'basic')
        upscaled = EXTRA.graph_for('upscaler', 'attached.png', 42, 128,
                                  selection={'execution': {'checkpoint': 'upscale-alt.pth'}})
        self.assertEqual(upscaled['2']['inputs']['model_name'], 'upscale-alt.pth')
        self.assertEqual(upscaled['3']['class_type'], 'ImageUpscaleWithModel')

    def chat_context(self, root, canonical):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(job_runtime, 'ROOT', root))
        stack.enter_context(mock.patch.object(job_runtime, 'stop_comfy'))
        stack.enter_context(mock.patch.object(job_runtime, 'control'))
        stack.enter_context(mock.patch.object(job_runtime, 'job_lock', contextlib.nullcontext))
        stack.enter_context(mock.patch.object(job_runtime, 'prepare_memory'))
        verify = stack.enter_context(mock.patch.object(model_registry, 'verify_selection', return_value=canonical))
        api = stack.enter_context(mock.patch.object(job_runtime, 'api', return_value={'models': [{'name': 'canonical:small', 'digest': 'canonical-digest'}]}))
        gpu = stack.enter_context(mock.patch.object(job_runtime, 'load_ollama_gpu', return_value={'device': 'CUDA'}))
        network = stack.enter_context(mock.patch.object(job_runtime.HTTP, 'open', return_value=io.BytesIO(b'{"message":{"content":"fixture"}}')))
        return stack, verify, api, gpu, network

    def test_chat_uses_verified_catalog_execution_and_captured_tuning(self):
        with temporary_directory() as directory:
            root = Path(directory);(root/'configs').mkdir()
            (root/'configs/llm-baseline.json').write_text(json.dumps({'model': 'legacy', 'expected_digest': 'legacy-digest',
                'options': {'num_ctx': 2048, 'num_predict': 256, 'temperature': 0}}), encoding='utf-8')
            canonical = {'execution': {'model': 'canonical:small', 'digest': 'canonical-digest', 'vision': False},
                         'tuning': {'temperature': .45, 'top_p': .8}}
            supplied = {'id': 'captured-model', 'execution': {'model': 'forged:untrusted', 'digest': 'forged'}}
            stack, verify, api, gpu, network = self.chat_context(root, canonical)
            with stack:
                result = job_runtime.chat('User content Unchanged', context=4096, limit=321, schema={'type': 'object'}, selection=supplied)
            verify.assert_called_once_with(supplied)
            request = network.call_args.args[0]
            body = json.loads(request.data)
            self.assertEqual(body['model'], 'canonical:small')
            self.assertEqual(body['messages'], [{'role': 'user', 'content': 'User content Unchanged'}])
            self.assertEqual(body['options'], {'num_ctx': 4096, 'num_predict': 321, 'temperature': .45, 'top_p': .8})
            self.assertEqual(body['keep_alive'], 0)
            self.assertEqual(body['format'], {'type': 'object'})
            self.assertEqual(result['execution'], {'device': 'CUDA'})
            self.assertEqual(gpu.call_args.args[0], 'canonical:small')
            self.assertEqual(request.full_url, 'http://127.0.0.1:11434/api/chat')

    def test_chat_rejects_nonvision_images_before_input_access_or_inference(self):
        with temporary_directory() as directory:
            root = Path(directory);(root/'configs').mkdir()
            (root/'configs/llm-baseline.json').write_text(json.dumps({'model': 'legacy', 'options': {}}), encoding='utf-8')
            canonical = {'execution': {'model': 'canonical:small', 'digest': 'canonical-digest', 'vision': False}}
            stack, verify, api, gpu, network = self.chat_context(root, canonical)
            with stack, mock.patch.object(job_runtime, 'project_file') as files:
                with self.assertRaisesRegex(ValueError, 'does not support image'):
                    job_runtime.chat('Describe', images=['upload:opaque'], selection={'id': 'text-only'})
            files.assert_not_called();api.assert_not_called();gpu.assert_not_called();network.assert_not_called()


if __name__ == '__main__':
    unittest.main()
