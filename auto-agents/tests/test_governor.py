"""Tests for the host governor, which admits agent and gate jobs by memory and slot limits."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import durable  # noqa: E402
import execution  # noqa: E402
import governor  # noqa: E402

GB = 1024


class Clock:
    """Fake clock whose sleep advances time instantly."""
    def __init__(self, start=1000.0):
        """Start the clock at the given time in seconds."""
        self.now = start

    def __call__(self):
        """Return the current fake time."""
        return self.now

    def sleep(self, seconds):
        """Advance the fake time by seconds without waiting."""
        self.now += seconds


class GovernorTests(unittest.TestCase):
    """Admission decisions, waits and host settings of the governor."""
    def setUp(self):
        """Point the governor at a temporary host folder and clear the kill switch."""
        self.tmp = tempfile.TemporaryDirectory()
        self.host = Path(self.tmp.name) / 'host'
        self.repo = Path(self.tmp.name) / 'repo'
        self.repo.mkdir()
        patcher = mock.patch.dict(os.environ, {'JIDOKA_HOST_DIR': str(self.host)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop('JIDOKA_GOVERNOR', None)
        self.grants, self.leases = [], []

    def tearDown(self):
        """Release held grants and leases, then remove the temporary folders."""
        for grant in self.grants:
            grant.close()
        for lease in self.leases:
            lease.__exit__(None, None, None)
        self.tmp.cleanup()

    def cfg(self, **memory):
        """Return a configuration with instant settling plus the given memory settings."""
        return {'memory': {'settle_seconds': 0, 'poll_seconds': 1, **memory}}

    def hold(self, kind, cfg):
        """Admit a job of the given kind with plenty of memory and keep its grant."""
        grant = governor.admit(kind, cfg, self.repo, reader=lambda: (16 * GB, 16 * GB))
        self.grants.append(grant)
        return grant

    def test_defaults_scale_with_the_machine(self):
        """Default reserve, slot counts and limits scale with memory and CPU count."""
        m = governor.policy({}, total_mb=16 * GB, cpus=12)
        self.assertEqual(m['reserve_mb'], 1638)
        self.assertEqual((m['max_agents'], m['max_gates']), (6, 3))
        self.assertEqual(m['gate_limit_mb'], 8192)
        self.assertEqual(m['agent_limit_mb'], 0)
        small = governor.policy({}, total_mb=4 * GB, cpus=2)
        self.assertEqual((small['max_agents'], small['max_gates']), (3, 1))

    def test_invalid_memory_configuration_is_rejected(self):
        """Invalid memory settings are rejected and valid ones accepted."""
        for bad in ({'unknown': 1}, {'priority': 'high'}, {'reserve_mb': 0}, {'gate_limit_mb': -1},
                    {'enabled': 'yes'}, {'poll_seconds': 0}, []):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                governor.validate(bad)
        governor.validate({'gate_limit_mb': 0, 'priority': 'idle', 'max_gates': 2})

    def test_memory_verdict(self):
        """The memory verdict admits or holds back a job and explains why."""
        m = governor.policy({'memory': {'reserve_mb': 1000, 'settle_seconds': 20}}, total_mb=8 * GB)
        self.assertTrue(governor.memory_verdict(m, 3000, 0, 0, 100, 10)[0])  # alone: progress guaranteed
        ok, why = governor.memory_verdict(m, 3000, 1, 90, 100, 9000)
        self.assertFalse(ok); self.assertIn('started 10s ago', why)
        self.assertTrue(governor.memory_verdict(m, 3000, 1, 0, 100, 4000)[0])
        ok, why = governor.memory_verdict(m, 3000, 2, 0, 100, 3500)
        self.assertFalse(ok); self.assertIn('3500 MB available', why); self.assertIn('2 other JAD job(s)', why)

    def test_lone_job_is_admitted_even_when_memory_is_low(self):
        """A job with nothing else running is admitted even when memory is low."""
        grant = governor.admit('gate', self.cfg(), self.repo, reader=lambda: (8 * GB, 100))
        self.grants.append(grant)
        self.assertIsNotNone(grant.lease)
        self.assertTrue(grant.override)
        self.assertEqual({k: grant.limits[k] for k in ('memory_mb', 'priority')}, {'memory_mb': 8192, 'priority': 'below_normal'})
        self.assertTrue(grant.limits['host_marker'].endswith('.worker.mutex'))
        self.assertIn('gate', governor.snapshot(host=self.host))

    def test_second_job_waits_for_memory_and_stops_cleanly(self):
        """A second job waits for memory and leaves no queue ticket when stopped."""
        self.hold('agent', self.cfg())
        clock, reasons = Clock(), []
        stops = iter([False, True])
        grant = governor.admit('gate', self.cfg(reserve_mb=1000), self.repo, on_wait=reasons.append,
                               should_stop=lambda: next(stops), reader=lambda: (8 * GB, 2000),
                               sleep=clock.sleep, now=clock)
        self.assertIsNone(grant)
        self.assertEqual(len(reasons), 1)
        self.assertIn('2000 MB available', reasons[0])
        self.assertEqual(list((self.host / 'gates' / 'queue').glob('*.ticket')), [])

    def test_job_is_admitted_once_memory_frees(self):
        """A waiting job is admitted once enough memory becomes free."""
        self.hold('agent', self.cfg())
        free = iter([2000, 2000, 9000])
        clock = Clock()
        grant = governor.admit('agent', self.cfg(reserve_mb=1000), self.repo,
                               reader=lambda: (16 * GB, next(free)), sleep=clock.sleep, now=clock)
        self.grants.append(grant)
        self.assertIsNotNone(grant.lease)
        self.assertGreaterEqual(grant.waited, 2)

    def test_slot_cap_holds_back_jobs_even_with_free_memory(self):
        """The slot cap holds jobs back even when memory is free."""
        cfg = self.cfg(max_gates=1)
        first = self.hold('gate', cfg)
        clock = Clock()
        stops = iter([False, False, True])
        reasons = []
        self.assertIsNone(governor.admit('gate', cfg, self.repo, on_wait=reasons.append, should_stop=lambda: next(stops),
                                         reader=lambda: (64 * GB, 60 * GB), sleep=clock.sleep, now=clock))
        self.assertIn('all 1 host gate slots are busy', reasons[0])
        first.close()
        self.assertIsNotNone(self.hold('gate', cfg).lease)

    def test_settle_time_spaces_out_launches(self):
        """The settle time spaces out launches so each job can reach its working size."""
        cfg = self.cfg(settle_seconds=20)
        self.hold('agent', cfg)
        clock = Clock(start=float((self.host / 'last-admission').read_text()) + 1)
        reasons = []
        grant = governor.admit('agent', cfg, self.repo, on_wait=reasons.append, reader=lambda: (64 * GB, 60 * GB),
                               sleep=clock.sleep, now=clock)
        self.grants.append(grant)
        self.assertIn('still reaching its working size', reasons[0])
        self.assertGreaterEqual(grant.waited, 19)

    def test_recorded_peaks_drive_the_estimate(self):
        """Recorded memory peaks drive the estimate, within a floor."""
        m = governor.policy(self.cfg(), total_mb=16 * GB)
        self.assertEqual(governor.estimate(self.repo, 'gate', m), 2560)
        for peak in (120, 180, 150):
            governor.record_peak(self.repo, 'gate', peak)
        self.assertEqual(governor.estimate(self.repo, 'gate', m), 256)  # floor
        governor.record_peak(self.repo, 'gate', 3000)
        self.assertEqual(governor.estimate(self.repo, 'gate', m), 3600)
        self.assertEqual(governor.limits(m, 'gate', self.repo)['memory_mb'], 8192)
        governor.record_peak(self.repo, 'gate', 6000)
        self.assertEqual(governor.limits(m, 'gate', self.repo)['memory_mb'], 12000)  # the cap follows real peaks
        self.assertEqual(governor.estimate(self.repo, 'gate', m), 7200)
        fixed = governor.policy(self.cfg(gate_limit_mb=5000), total_mb=16 * GB)
        self.assertEqual(governor.estimate(self.repo, 'gate', fixed), 5000)  # a configured cap is never exceeded
        self.assertEqual(governor.estimate(self.repo, 'agent', m), 1024)
        for _ in range(governor.PEAKS_KEPT):
            governor.record_peak(self.repo, 'gate', 500)
        self.assertEqual(governor.estimate(self.repo, 'gate', m), 600)  # old peaks age out

    def test_agents_give_way_to_a_gate_waiting_for_memory(self):
        """Agent jobs give way to a gate that is queued for memory."""
        self.hold('agent', self.cfg())
        queue = self.host / 'gates' / 'queue'
        queue.mkdir(parents=True)
        waiting_gate = durable.Lease(queue / ('%020d-x.ticket' % 1)).__enter__()
        self.leases.append(waiting_gate)
        reasons, stops = [], iter([False, True])
        clock = Clock()
        self.assertIsNone(governor.admit('agent', self.cfg(), self.repo, on_wait=reasons.append,
                                         should_stop=lambda: next(stops), reader=lambda: (64 * GB, 60 * GB),
                                         sleep=clock.sleep, now=clock))
        self.assertIn('agent sessions give way', reasons[0])

    def test_long_wait_is_bounded_when_no_job_of_its_kind_runs(self):
        """A long memory wait is bounded when no job of the same kind is running."""
        self.hold('agent', self.cfg())  # a long agent session keeps memory low
        clock, reasons = Clock(), []
        grant = governor.admit('gate', self.cfg(reserve_mb=1000, max_wait_seconds=60, poll_seconds=15), self.repo,
                               on_wait=reasons.append, reader=lambda: (8 * GB, 1500), sleep=clock.sleep, now=clock)
        self.grants.append(grant)
        self.assertIsNotNone(grant.lease)
        self.assertGreaterEqual(grant.waited, 60)
        self.assertTrue(grant.override)
        self.assertIn('1500 MB available', reasons[0])

    def test_a_running_job_stays_counted_after_its_runner_lets_go(self):
        """A running job still counts against the slots after its runner lets go."""
        cfg = self.cfg(max_gates=1)
        grant = self.hold('gate', cfg)
        worker = durable.Lease(grant.limits['host_marker']).__enter__()  # what the job supervisor holds
        self.leases.append(worker)
        grant.close()  # the runner exits; the job keeps running
        self.assertEqual(len(governor.running(self.host)['gate']), 1)
        clock, stops = Clock(), iter([False, True])
        self.assertIsNone(governor.admit('gate', cfg, self.repo, should_stop=lambda: next(stops),
                                         reader=lambda: (64 * GB, 60 * GB), sleep=clock.sleep, now=clock))
        worker.__exit__(None, None, None)
        self.assertEqual(governor.running(self.host)['gate'], set())

    def test_host_settings_override_repository_settings(self):
        """Host settings override the repository's memory settings."""
        self.host.mkdir(parents=True, exist_ok=True)
        (self.host / 'settings.json').write_text(json.dumps({'max_gates': 1, 'reserve_mb': 2048, 'gate_mb': 1}))
        m = governor.policy({'memory': {'max_gates': 4, 'gate_mb': 3000}}, total_mb=16 * GB, host=self.host)
        self.assertEqual((m['max_gates'], m['reserve_mb'], m['gate_mb']), (1, 2048, 3000))  # gate_mb is per repository
        (self.host / 'settings.json').write_text('{"max_gates": "many"}')
        self.assertEqual(governor.policy({}, total_mb=16 * GB, cpus=12, host=self.host)['max_gates'], 3)

    def test_memory_settings_stay_out_of_the_configuration_digest(self):
        """Memory settings do not change the configuration digest."""
        base = {'runner': 'codex', 'verify': [['python', '-V']]}
        self.assertEqual(execution.config_digest(base),
                         execution.config_digest({**base, 'memory': {'max_gates': 1}}))

    def test_kill_switch_disables_admission(self):
        """JIDOKA_GOVERNOR=off disables admission control."""
        with mock.patch.dict(os.environ, {'JIDOKA_GOVERNOR': 'off'}):
            cfg = self.cfg(max_agents=1)
            grants = [governor.admit('agent', cfg, self.repo, reader=lambda: (8 * GB, 0)) for _ in range(3)]
        self.assertTrue(all(grant.lease is None for grant in grants))
        self.assertFalse((self.host / 'agents' / 'jobs').exists())

    def test_execution_withholds_launch_when_stopped_during_memory_wait(self):
        """A run stopped during a memory wait does not launch the job."""
        run = object.__new__(execution.Execution)
        run.cfg, run.base = self.cfg(), Path(self.tmp.name) / 'state'
        run.base.mkdir()
        run.a = mock.Mock(ROOT=self.repo)
        run.state = {'run_id': 'r1', 'deadline': 1e12}
        saved = []
        run.save = lambda state=None, reason=None, **fields: saved.append((state, reason, fields))
        self.hold('gate', self.cfg())
        (run.base / 'STOP').touch()
        with mock.patch.object(governor, 'memory', return_value=(8 * GB, 10)):
            with self.assertRaises(execution.Halted):
                run.admit('verifying', {'id': 'job1'}, run.base / 'jobs' / 'job1')
        events = [json.loads(line) for line in (run.base / 'events.jsonl').read_text().splitlines()]
        self.assertEqual(events[-1]['event'], 'launch_withheld')
        self.assertEqual(saved[-1][2].get('operation', 'missing'), None)
        self.assertIsNone(run.admit('publishing', {'id': 'p'}, run.base))


class ExecutionAdmissionTests(unittest.TestCase):
    """How memory waits interact with an execution's budget and job timeouts."""
    def setUp(self):
        """Build a minimal Execution with a temporary host folder and a 100-second budget."""
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        patcher = mock.patch.dict(os.environ, {'JIDOKA_HOST_DIR': str(root / 'host')})
        patcher.start()
        self.addCleanup(patcher.stop)
        run = object.__new__(execution.Execution)
        run.cfg, run.base, run.work = {'memory': {'settle_seconds': 0}}, root / 'state', root
        run.base.mkdir()
        run.a = mock.Mock(ROOT=root)
        run.state = {'run_id': 'r1', 'deadline': __import__('time').time() + 100}
        run.journal = run.base / 'run.json'
        run.owner_intent = lambda: None
        run.head = lambda: 'abc'
        run.job_timeout = float('inf')
        self.run = run

    def tearDown(self):
        """Remove the temporary folder."""
        self.tmp.cleanup()

    def test_memory_wait_comes_out_of_the_budget_not_the_job_timeout(self):
        """Time spent waiting for memory comes out of the run budget, not the job timeout."""
        real = governor.admit
        def slow_admit(*args, **kwargs):
            """Admit as normal but report that the job waited for memory."""
            grant = real(*args, **kwargs)
            grant.waited = 60.0
            return grant
        with mock.patch.object(governor, 'admit', side_effect=slow_admit):
            result, _, op = self.run.job('verifying', [sys.executable, '-c', 'print(1)'], 5400)
        self.assertEqual(result['state'], 'passed')
        spec = durable.read_spec(self.run.base / 'jobs' / op['id'])
        self.assertLessEqual(spec['timeout'], 100)
        self.assertEqual(self.run.job_timeout, spec['timeout'])
        self.assertTrue(json.loads((self.run.base / 'jobs' / op['id'] / 'limits.json').read_text())['host_marker'])
        self.assertEqual(governor.running()['gate'], set())  # released after the job

    def test_job_without_a_wait_keeps_its_timeout(self):
        """A job admitted without waiting keeps its full timeout."""
        result, _, op = self.run.job('verifying', [sys.executable, '-c', 'print(1)'], 50)
        self.assertEqual(durable.read_spec(self.run.base / 'jobs' / op['id'])['timeout'], 50)


@unittest.skipUnless(os.name == 'nt', 'Windows job objects')
class JobObjectLimitTests(unittest.TestCase):
    """Windows job-object limits applied to durable jobs (Windows only)."""
    def setUp(self):
        """Create a temporary root for job folders."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        """Remove the temporary root."""
        self.tmp.cleanup()

    def run_job(self, code, limits):
        """Run code as a durable job with the given limits; return its result and output."""
        job = self.root / ('job%d' % len(list(self.root.iterdir())))
        durable.prepare(job, [sys.executable, '-c', code], self.root, 60)
        durable.write_json(job / 'limits.json', limits)
        return durable.wait(job), (job / 'output.log').read_text(encoding='utf-8', errors='replace')

    def test_priority_and_peak_are_applied_and_recorded(self):
        """The priority limit is applied and the memory peak is recorded."""
        code = ('import ctypes; from ctypes import wintypes as w; k=ctypes.WinDLL("kernel32"); '
                'k.GetCurrentProcess.restype=w.HANDLE; k.GetPriorityClass.argtypes=[w.HANDLE]; '
                'b=bytearray(200*1024*1024); print(hex(k.GetPriorityClass(k.GetCurrentProcess())))')
        result, output = self.run_job(code, {'memory_mb': 0, 'priority': 'below_normal'})
        self.assertEqual(result['state'], 'passed')
        self.assertIn('0x4000', output)
        self.assertGreaterEqual(result['peak_memory_mb'], 200)

    def test_memory_cap_stops_a_runaway_job_and_explains_it(self):
        """The memory cap stops a runaway job and the output explains why."""
        result, output = self.run_job('b=bytearray(800*1024*1024)', {'memory_mb': 300, 'priority': 'normal'})
        self.assertEqual(result['state'], 'failed')
        self.assertEqual(result['memory_cap_hit'], 300)
        self.assertIn('MemoryError', output)
        self.assertIn('memory cap of 300 MB', output)

    def test_job_without_limits_file_runs_as_before(self):
        """A job without a limits file runs as it did before."""
        job = self.root / 'plain'
        durable.prepare(job, [sys.executable, '-c', 'print("ok")'], self.root, 60)
        result = durable.wait(job)
        self.assertEqual(result['state'], 'passed')
        self.assertNotIn('memory_cap_hit', result)


if __name__ == '__main__':
    unittest.main()
