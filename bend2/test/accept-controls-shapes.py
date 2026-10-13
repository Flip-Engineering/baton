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
import unittest

from custody_fixture import CustodyFixture, EXIT_ZERO_NATIVE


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


if __name__ == '__main__':
    unittest.main()
