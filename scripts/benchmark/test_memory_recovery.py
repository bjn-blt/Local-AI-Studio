"""Bounded recovery, cancellation and emergency fallback without exhausting RAM."""
import json
from pathlib import Path
import sys
import tempfile
from software_fixtures import temporary_directory
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
import memory_recovery as recovery


class Clock:
    def __init__(self):self.now=0
    def __call__(self):return self.now
    def sleep(self,seconds):self.now+=seconds


class MemoryRecoveryTests(unittest.TestCase):
    def run_gate(self,values,**kwargs):
        clock=Clock();remaining=iter(values);last=values[-1]
        def available():return next(remaining,last)*recovery.GIB
        gate=recovery.MemoryGate()
        with mock.patch.object(gate,'state') as state:
            duration=gate.wait(available=available,sleep=clock.sleep,clock=clock,epoch=lambda:1000,**kwargs)
        return gate,duration,state

    def test_healthy_memory_does_not_pause(self):
        gate,duration,state=self.run_gate([2.1])
        self.assertEqual(duration,0);state.assert_not_called()

    def test_low_memory_resumes_only_after_three_stable_headroom_checks(self):
        gate,duration,state=self.run_gate([1.9,2.3,1.8,2.3,2.3,2.3])
        self.assertEqual(duration,5)
        self.assertEqual(gate.paused_seconds,5)
        self.assertEqual(state.call_args.args[0],'resumed')

    def test_two_gib_is_not_enough_to_resume_an_existing_pause(self):
        with mock.patch.object(recovery,'WAIT_LIMIT',4):
            with self.assertRaisesRegex(TimeoutError,'30 minutes'):
                self.run_gate([1.9,2.1])

    def test_critical_memory_still_has_a_bounded_safety_stop(self):
        with self.assertRaisesRegex(MemoryError,'256 MiB'):
            self.run_gate([.1])

    def test_cancel_is_checked_while_waiting(self):
        calls=0
        def cancelled():
            nonlocal calls
            calls+=1
            if calls==4:raise InterruptedError('cancelled')
        with self.assertRaisesRegex(InterruptedError,'cancelled'):
            self.run_gate([1.5],check_cancel=cancelled)

    def test_pause_budget_and_emergency_fallback_are_prompt_scoped(self):
        with temporary_directory() as directory:
            path=Path(directory)/'state.json'
            recovery.publish(path,{'state':'waiting','prompt_id':'own','paused_seconds':3,'pause_started_epoch':90})
            with mock.patch.object(recovery,'queue_memory_path',return_value=path),mock.patch.object(recovery.time,'time',return_value=100):
                self.assertEqual(recovery.paused_seconds('own'),13)
                self.assertEqual(recovery.paused_seconds('other'),0)
                self.assertEqual(recovery.check_running_memory(.5*recovery.GIB,'own',2),0)
                with self.assertRaisesRegex(MemoryError,'without a cooperative checkpoint'):
                    recovery.check_running_memory(.5*recovery.GIB,'other',2)

    def test_queue_path_rejects_arbitrary_client_ids(self):
        with mock.patch.dict(recovery.os.environ,{'C_AI_QUEUE_JOB_ID':''}):
            self.assertIsNone(recovery.queue_memory_path('../elsewhere'))
            self.assertIsNone(recovery.queue_memory_path('not-a-job'))


if __name__=='__main__':unittest.main()
