"""Focused runtime telemetry checks; no model runs or system changes."""
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'automation'))
import runtime_context

Cpu = namedtuple('Cpu', 'user system idle interrupt dpc')


class RuntimeContextTests(unittest.TestCase):
    def setUp(self):
        runtime_context._cpu_at = None
        runtime_context._cpu_baseline = None
        runtime_context._cpu_value = None
        runtime_context._power_at = None
        runtime_context._power_value = None
        self.clock = mock.patch.object(runtime_context.time, 'monotonic', return_value=0).start()
        self.cpu = mock.patch.object(runtime_context.psutil, 'cpu_times', return_value=Cpu(10, 10, 80, 0, 0)).start()
        self.power = mock.patch.object(runtime_context.psutil, 'sensors_battery',
                                      return_value=SimpleNamespace(power_plugged=True, percent=84)).start()
        self.addCleanup(mock.patch.stopall)

    def sample(self, at, counters=None):
        self.clock.return_value = at
        if counters is not None:
            self.cpu.return_value = counters
        return runtime_context.snapshot()

    def test_first_sample_is_unknown_then_windows_accounting_matches_psutil(self):
        self.assertIsNone(self.sample(0)['cpu_percent'])
        # Windows interrupt/DPC deltas are included in the psutil total.
        reading = self.sample(4, Cpu(15, 15, 160, 5, 5))
        self.assertEqual(reading['cpu_percent'], 20.0)
        self.assertEqual(reading['power'], {'plugged_in': True, 'percent': 84.0})

    def test_nonblocking_cache_does_not_resample_too_quickly(self):
        self.sample(0)
        self.sample(.9)
        self.assertEqual(self.cpu.call_count, 1)
        self.assertEqual(self.power.call_count, 1)
        self.sample(1, Cpu(11, 11, 88, 0, 0))
        self.assertEqual(self.cpu.call_count, 2)
        self.assertEqual(self.power.call_count, 1)
        self.sample(10)
        self.assertEqual(self.power.call_count, 2)
        self.cpu.assert_called_with()
        self.power.assert_called_with()

    def test_different_request_threads_share_one_baseline(self):
        def request():
            return threading.get_ident(), runtime_context.snapshot()
        # Keep the first executor alive so its thread cannot be recycled.
        with ThreadPoolExecutor(max_workers=1) as first, ThreadPoolExecutor(max_workers=1) as second:
            first_id, initial = first.submit(request).result()
            self.assertIsNone(initial['cpu_percent'])
            self.clock.return_value = 4
            self.cpu.return_value = Cpu(20, 20, 160, 0, 0)
            second_id, next_reading = second.submit(request).result()
            self.assertNotEqual(first_id, second_id)
            self.assertEqual(next_reading['cpu_percent'], 20.0)

    def test_idle_zero_is_valid_but_unchanged_counters_are_unknown(self):
        self.sample(0)
        self.assertEqual(self.sample(2, Cpu(10, 10, 90, 0, 0))['cpu_percent'], 0.0)
        self.assertIsNone(self.sample(4)['cpu_percent'])

    def test_counter_decrease_resets_baseline_without_false_busy_result(self):
        self.sample(0)
        self.assertIsNone(self.sample(2, Cpu(1, 1, 8, 0, 0))['cpu_percent'])
        self.assertEqual(self.sample(4, Cpu(2, 2, 16, 0, 0))['cpu_percent'], 20.0)

    def test_clock_decrease_resamples_and_resets_cpu_baseline(self):
        self.sample(10)
        self.assertEqual(self.sample(12, Cpu(20, 20, 160, 0, 0))['cpu_percent'], 20.0)
        self.power.return_value = SimpleNamespace(power_plugged=False, percent=70)
        reading = self.sample(2, Cpu(30, 30, 240, 0, 0))
        self.assertIsNone(reading['cpu_percent'])
        self.assertEqual(reading['power']['plugged_in'], False)

    def test_read_failure_is_independent_and_does_not_keep_stale_success(self):
        self.sample(0)
        self.sample(2, Cpu(20, 20, 160, 0, 0))
        self.cpu.side_effect = OSError('Unavailable')
        reading = self.sample(4)
        self.assertIsNone(reading['cpu_percent'])
        self.assertIsNotNone(reading['power'])
        self.cpu.side_effect = None
        self.power.side_effect = OSError('Unavailable')
        self.assertIsNone(self.sample(10)['power'])
        reading = self.sample(12, Cpu(30, 30, 240, 0, 0))
        self.assertEqual(reading['cpu_percent'], 20.0)
        self.assertIsNone(reading['power'])

    def test_missing_battery_and_invalid_percent_stay_unknown(self):
        self.power.return_value = None
        self.assertIsNone(self.sample(0)['power'])
        for at, invalid in enumerate([None, float('nan'), float('inf'), -1, 101, True], start=1):
            self.power.return_value = SimpleNamespace(power_plugged=False, percent=invalid)
            self.assertEqual(self.sample(at * 10)['power'], {'plugged_in': False, 'percent': None})
        self.power.return_value = SimpleNamespace(power_plugged=None, percent=80)
        self.assertIsNone(self.sample(100)['power'])

    def test_cached_power_dictionary_cannot_be_changed_by_caller(self):
        first = self.sample(0)
        first['power']['plugged_in'] = False
        first['power']['percent'] = 0
        self.assertEqual(self.sample(.5)['power'], {'plugged_in': True, 'percent': 84.0})

    def test_invalid_counters_do_not_poison_future_readings(self):
        self.sample(0)
        self.assertIsNone(self.sample(2, Cpu(float('nan'), 10, 80, 0, 0))['cpu_percent'])
        self.assertIsNone(self.sample(4, Cpu(20, 20, 160, 0, 0))['cpu_percent'])
        self.assertEqual(self.sample(6, Cpu(30, 30, 240, 0, 0))['cpu_percent'], 20.0)


if __name__ == '__main__':
    unittest.main()
