"""Duration hints: parameter sensitivity, honest calibration and exclusions."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location('task_estimates', Path(__file__).resolve().parents[1] / 'automation/task_estimates.py')
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
estimate = module.estimate


def job(kind='image', payload=None, seconds=50, **extra):
    start = datetime(2026, 10, 21, tzinfo=timezone.utc)
    return {'kind': kind, 'status': 'completed', 'input': payload or {}, 'started': start.isoformat(),
            'finished': (start + timedelta(seconds=seconds)).isoformat(), 'result': {}, **extra}


class DurationTests(unittest.TestCase):
    def test_ranges_are_broad_serializable_and_cover_every_current_kind(self):
        import json
        for kind in module.BASELINES:
            value = estimate(kind, {})
            self.assertGreaterEqual(value['low_seconds'], 1)
            self.assertGreater(value['high_seconds'], value['low_seconds'])
            self.assertEqual(value['samples'], 0)
            self.assertIn('heuristic', value['basis'])
            self.assertIn('excludes queue and RAM waits', value['note'])
            json.dumps(value, allow_nan=False)

    def test_requested_work_changes_estimates_without_making_startup_vanish(self):
        pairs = [
            ('image', {'width': 512, 'height': 512}, {'width': 1024, 'height': 1024}),
            ('video', {'frames': 17}, {'frames': 49}),
            ('music', {'seconds': 10}, {'seconds': 30}),
            ('text', {'max_tokens': 64, 'context': 2048, 'prompt': 'hi'}, {'max_tokens': 512, 'context': 4096, 'prompt': 'x' * 3000}),
            ('tts', {'text': 'Hello'}, {'text': 'Hello ' * 100}),
            ('asr', {'audio_seconds': 5}, {'audio_seconds': 120}),
            ('3d', {'octree': 128}, {'octree': 256}),
            ('pipeline', {'scenes': 1, 'preset': 'fast', 'animate': False, 'music': False}, {'scenes': 4, 'preset': 'balanced', 'animate': True, 'music': True}),
        ]
        for kind, small, large in pairs:
            with self.subTest(kind=kind):
                self.assertGreater(estimate(kind, large)['high_seconds'], estimate(kind, small)['high_seconds'])
                self.assertGreaterEqual(estimate(kind, small)['low_seconds'], 1)
        self.assertEqual(estimate('pipeline', {'preset': 'balanced'}), estimate('pipeline', {'preset': 'quality'}))

    def test_only_successful_unpaused_valid_durations_calibrate(self):
        invalid = [job(status=status) for status in ('failed', 'cancelled', 'interrupted', 'running', 'queued')]
        invalid += [job(error='failed'), job(result={'error': 'failed'}), job(result={'passed': False}),
                    job(seconds=-1), job(seconds=4000), job(started='bad'),
                    job(memory={'paused_seconds': 3}), job(progress={'stage': 'waiting_memory'}),
                    job(result={'execution': {'memory_wait_seconds': 2}}), job(paused_seconds=3)]
        self.assertEqual(estimate('image', {}, invalid)['samples'], 0)
        value = estimate('image', {}, invalid + [job()])
        self.assertEqual(value['samples'], 1)
        self.assertIn('low confidence', value['basis'])
        self.assertLess(value['low_seconds'], 50)
        self.assertGreater(value['high_seconds'], 50)

    def test_captured_settings_and_compatible_modes_are_used_without_mutation(self):
        history = [job('tts', {}, settings={'values': {'device': 'cpu'}}, seconds=500),
                   job('tts', {'text': 'hello world'}, settings={'values': {'device': 'cuda'}}, seconds=12)]
        before = deepcopy(history)
        self.assertEqual(estimate('tts', {'text': 'hello world'}, history)['samples'], 1)
        self.assertEqual(history, before)
        image_history = [job('image', {}, settings={'values': {'width': 1024, 'height': 1024}})]
        self.assertEqual(estimate('image', {'width': 1024, 'height': 1024}, image_history)['samples'], 1)
        self.assertEqual(estimate('text', {'prompt': 'hi'}, [job('text', {'image': 'upload:any'})])['samples'], 0)

    def test_calibration_is_bounded_and_ignores_disparate_workloads(self):
        history = [job(seconds=40 + index) for index in range(200)]
        value = estimate('image', {}, history)
        self.assertEqual(value['samples'], module.MAX_SAMPLES)
        self.assertIn('moderate confidence', value['basis'])
        self.assertEqual(estimate('music', {'seconds': 120}, [job('music', {'seconds': 10})])['samples'], 0)
        consumed = []
        def bounded_history():
            for index in range(1000):
                consumed.append(index)
                yield job(status='failed')
        estimate('image', {}, bounded_history())
        self.assertEqual(len(consumed), module.MAX_HISTORY)

    def test_resumed_pipeline_never_calibrates_new_generation(self):
        cached = job('pipeline', {'resume': 'upload:checkpoint'}, seconds=1)
        self.assertEqual(estimate('pipeline', {}, [cached])['samples'], 0)
        resumed = estimate('pipeline', {'resume': 'upload:checkpoint'}, [cached])
        self.assertEqual(resumed['low_seconds'], 1)
        self.assertIn('Checkpoint reuse is unknown', resumed['note'])
        self.assertGreater(resumed['high_seconds'], 100)

    def test_unknown_metadata_is_stated_and_bad_numbers_stay_finite(self):
        self.assertIn('Audio length is unknown', estimate('asr', {})['note'])
        self.assertNotIn('Audio length is unknown', estimate('asr', {'audio_seconds': 5})['note'])
        self.assertIn('dimensions are unknown', estimate('upscale', {})['note'])
        value = estimate('image', {'width': float('nan'), 'height': 'bad'})
        self.assertGreater(value['high_seconds'], value['low_seconds'])
        self.assertGreater(estimate('upscale', {'width': 'bad', 'height': float('inf')})['high_seconds'], 0)
        self.assertEqual(estimate('unrecognized', {})['samples'], 0)


if __name__ == '__main__':
    unittest.main()
