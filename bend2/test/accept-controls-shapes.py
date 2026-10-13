"""Stuck-keeper custody distinctions for the Controls incident (issue #712).

Addendum235 requires one fixture to distinguish five shapes that look
alike from the recorded row alone: a busy legacy keeper lock beside a
zombie with no status, a genuinely absent owner, an answering owner with
no registered job, a known keeper wait after its file is lost, and a
recorder that never persisted a terminal receipt. No production state is
touched; every shape is built from scratch holds, fixture-owned
processes, or explicit owner control.
"""

import fcntl
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

from custody_fixture import (ROOT, CustodyFixture, EXIT_ZERO_NATIVE,
                             RUNAWAY_NATIVE, STUCK_NATIVE)


class ControlsShapes(CustodyFixture):
    def setUp(self):
        super().setUp()
        self.ensure_no_owner()
        self.register('zombie')
        self.cli('message', 'task-1', 'parent', 'zombie', 'task', 'do the work')

    def craft_zombie_dir(self, name='zombie-dir'):
        _child, pid, first, second = self.zombie_native()
        directory = self.craft_retained_dir('zombie', pid, first, second,
                                            name=name)
        self.row(session='zombie', attempt='zombie-attempt',
                 directory=directory)
        return directory

    def test_zombie_without_owner_is_ended_unknown_with_open_task(self):
        # Registration publishes through the store and can elect an owner,
        # so absence is established after setup writes, immediately before
        # the read-only observation below.
        self.ensure_no_owner()
        self.craft_zombie_dir()
        payload = self.envelope('zombie')
        native = payload['nativeGeneration']
        self.assertEqual(native['state'], 'ended')
        self.assertEqual(native['readiness'], 'exit-event')
        self.assertEqual(native['comparison'], 'matched')
        self.assertEqual(payload['custody']['ownerQuery'], 'absent')
        self.assertEqual(payload['custody']['job'], 'unknown')
        retained = payload['retainedStatus']
        self.assertFalse(retained['known'])
        self.assertEqual(retained['outcome'], 'absent')
        task = payload['recordedExecution']['taskCompletion']
        self.assertTrue(task['open'])
        self.assertEqual(self.cli('input', 'task-1')['message']['body'],
                         'do the work')

    def test_zombie_with_answering_unregistered_owner_stays_unknown(self):
        self.craft_zombie_dir()
        # Elect an owner through an unrelated hold: it answers for the
        # database but has no job for the zombie directory.
        _child, _directory = self.hold(session='worker')
        payload = self.envelope('zombie')
        self.assertEqual(payload['custody']['ownerQuery'], 'answered')
        self.assertEqual(payload['custody']['job'], 'missing')
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        self.assertFalse(payload['retainedStatus']['known'])
        self.assertTrue(payload['recordedExecution']['taskCompletion']['open'])

    def test_keeper_wait_after_file_loss_is_known_from_memory(self):
        _child, directory = self.hold(source=EXIT_ZERO_NATIVE)
        self.wait_settled_status(directory)
        self.assertTrue(self.envelope()['retainedStatus']['known'])
        (directory / 'status').unlink()
        payload = self.envelope()
        retained = payload['retainedStatus']
        self.assertTrue(retained['known'])
        self.assertEqual(retained['source'], 'owner')
        self.assertEqual(retained['exitCode'], 0)

    def test_recorder_never_persisted_is_unknown_with_open_task(self):
        self.ensure_no_owner()
        _child, directory = self.hold()
        self.wait_spool_text('native stdout \u03a9', directory)
        # Stopping the owner stops its in-process keeper first: the native
        # then exits alone and nothing can ever persist its receipt.
        self.ensure_no_owner()
        self.wait_native_dead(self.birth_pid(directory))
        self.assertFalse((directory / 'status').exists())
        payload = self.envelope()
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        self.assertFalse(payload['retainedStatus']['known'])
        self.assertEqual(payload['retainedStatus']['outcome'], 'absent')
        task = payload['recordedExecution']['taskCompletion']
        self.assertTrue(task['open'])
        self.assertFalse(task['confirmed'])
        self.assertEqual(payload['recordedExecution']['phase'], 'running')

    def test_observation_is_passive_beside_the_session_lock(self):
        _child, directory = self.hold()
        self.wait_spool_text('native stdout \u03a9', directory)
        guard = self.owner_guard_path()
        self.assertTrue(guard.exists())
        with open(guard, 'rb') as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                pass
            payload = self.envelope()
        self.assertEqual(payload['nativeGeneration']['state'], 'alive')
        self.assertEqual(
            payload['binding']['admission']['sessionGuard']['comparison'],
            'matched')
        self.assertTrue(payload['recordedExecution']['taskCompletion']['open'])


class StuckKeeperRecovery(CustodyFixture):
    """The supported stuck-keeper gate (Addendum235).

    recover-stuck adopts an attempt whose keeper cannot finish it. When
    the keeper is gone and the native is an observably ended,
    birth-verified zombie with no terminal record, adoption records the
    unknown ending and keeps every owed input. When the keeper still
    serves, it reaps its own recorded child under the retained birth and
    a genuine status adopts with no marker. A running native, a settled
    attempt, or a session with no retained attempt all refuse with the
    attempt retained. Nothing is invented: no terminal status, receipt,
    or completion is fabricated, no keeper is killed by the gate, and no
    lock is unlinked.
    """

    def setUp(self):
        super().setUp()
        self.register('stuck')
        self.cli('message', 'task-1', 'parent', 'stuck', 'task', 'do the work')

    def sacrificial_observer(self):
        # Adoption retires the selected observer pid, so it must name a
        # test-owned sleeper, never the test itself: retiring the test
        # would terminate the suite mid-case.
        sleeper = subprocess.Popen(
            [sys.executable, '-c', 'import time;time.sleep(120)'])
        self.children.append(sleeper)
        return sleeper

    def receive_turn(self, source, name):
        # Launch source as the stuck session's native through direct
        # receive and return the background box, thread and retained
        # directory once the birth record exists. The CLI blocks for the
        # whole turn, so callers join the thread when the turn should end.
        path = self.root / ('stuck-%s.py' % name)
        path.write_text(source)
        log = self.root / ('stuck-%s.log' % name)
        box, thread = self.run_cli_async(
            'receive', 'stuck', str(path), 'fixture-model', 'high',
            str(ROOT), str(log), '')
        directory = None
        for _ in range(400):
            with self.connect() as db:
                row = db.execute(
                    "SELECT directory FROM executions WHERE session=? "
                    "AND mode='retained'", ('stuck',)).fetchone()
            if row and row[0] and (Path(row[0]) / 'native.birth').exists():
                directory = Path(row[0])
                break
            time.sleep(0.05)
        self.assertIsNotNone(directory, 'receive never admitted a native')
        self.directories.append(directory)
        return box, thread, directory

    def wait_owner(self, timeout=30):
        for _ in range(int(timeout / 0.05)):
            try:
                pid = self.owner_pid()
            except (OSError, AssertionError):
                time.sleep(0.05)
                continue
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                time.sleep(0.05)
                continue
            except PermissionError:
                pass
            return pid
        self.fail('no live owner appeared')

    def test_recover_stuck_refuses_a_running_native(self):
        box, thread, directory = self.receive_turn(RUNAWAY_NATIVE, 'runaway')
        try:
            sleeper = self.sacrificial_observer()
            refused = self.cli_raw('recover-stuck', 'stuck',
                                   str(sleeper.pid))
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn('still running', refused.stderr)
            self.assertFalse((directory / 'status').exists())
            self.assertFalse((directory / 'unknown-ending').exists())
        finally:
            self.kill_group_qualified(directory)
            thread.join(timeout=120)
        self.assertNotIn('error', box, str(box.get('error')))

    def test_recover_stuck_refuses_a_settled_attempt(self):
        box, thread, directory = self.receive_turn(EXIT_ZERO_NATIVE,
                                                   'settled')
        thread.join(timeout=120)
        self.assertNotIn('error', box, str(box.get('error')))
        self.assertEqual(box['done'].returncode, 0, box['done'].stderr)
        self.wait_settled_status(directory)
        sleeper = self.sacrificial_observer()
        refused = self.cli_raw('recover-stuck', 'stuck', str(sleeper.pid))
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('recover-observer', refused.stderr)
        self.assertFalse((directory / 'unknown-ending').exists())

    def test_recover_stuck_refuses_without_a_retained_attempt(self):
        sleeper = self.sacrificial_observer()
        refused = self.cli_raw('recover-stuck', 'stuck', str(sleeper.pid))
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('no unfinished retained receive attempt', refused.stderr)

    def test_keeper_gone_adopts_with_unknown_ending(self):
        # Genuine Controls shape: the keeper dies mid-turn, the native is
        # left as an unreaped zombie child of the subreaper test, and no
        # terminal record exists. recover-stuck adopts it, records the
        # unknown ending, and keeps the owed input. Linux-only: only a
        # subreaper keeps the orphan unreaped deterministically.
        self.subreaper()
        box, thread, directory = self.receive_turn(STUCK_NATIVE, 'stuck')
        keeper = self.wait_owner()
        os.kill(keeper, signal.SIGKILL)
        self.wait_socket_closed()
        thread.join(timeout=120)
        native = self.birth_pid(directory)
        self.wait_pid_dead(native)
        self.assertFalse((directory / 'status').exists())
        self.assertFalse((directory / 'result').exists())
        self.addCleanup(self.reap_pid, native)
        before = [item['id'] for item in self.cli('inbox', 'stuck')]
        self.assertEqual(before, ['task-1'])
        sleeper = self.sacrificial_observer()
        done = self.cli_raw('recover-stuck', 'stuck', str(sleeper.pid),
                            timeout=180)
        self.assertEqual(done.returncode, 0, done.stderr)
        # The stuck attempt keeps its unknown ending explicitly: the
        # marker is recorded and no terminal record was invented for it.
        self.assertEqual((directory / 'unknown-ending').read_bytes(),
                         b'unknown\n')
        self.assertFalse((directory / 'status').exists())
        # The owed input survives adoption with body and receipt intact.
        self.assertEqual([item['id'] for item in self.cli('inbox', 'stuck')],
                         ['task-1'])
        self.assertEqual(self.cli('input', 'task-1')['message']['body'],
                         'do the work')
        self.assertIsNone(self.cli('input', 'task-1')['message']['receipt'])
        task = self.cli('attempt-custody', 'stuck')['recordedExecution'][
            'taskCompletion']
        self.assertEqual(task['assignmentId'], 'task-1')
        self.assertTrue(task['open'])
        self.assertFalse(task['confirmed'])


if __name__ == '__main__':
    unittest.main()
