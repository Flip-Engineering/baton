"""Same-conversation scratch recovery without a provider (issue #712).

A stub provider adapter cannot pass receiver admission: the endpoint must
resolve through the configured model series registry, so no fixture script
can stand in for a provider and resume through a fake native identity
would invoke the real Codex wake path. These tests instead exercise the
real provider-free recovery surface: a retained native that consumes its
initial payload, coordinator input and receipt preservation, same-identity
configure, parent wake claims, completion request and confirmation,
explicit stops with lift, stream attribution through settlement, the
provider-failure recovery message gate, and the honest endpoint refusal
when no receiver endpoint is recorded. No provider is invoked anywhere in
this file.
"""

import unittest

from custody_fixture import CustodyFixture, EXIT_NATIVE, EXIT_ZERO_NATIVE


class InputConsumptionAndPreservation(CustodyFixture):
    def setUp(self):
        super().setUp()
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.cli('message', 'task-2', 'parent', 'worker', 'task', 'second job')
        self.row()

    def test_pending_inputs_survive_passive_reads_unchanged(self):
        before = self.snapshot()
        self.cli('attempt-custody', 'worker')
        self.cli('session', 'worker')
        self.cli('players')
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.cli('input', 'task-1')['message']['body'],
                         'do the work')
        self.assertEqual(self.cli('delivery', 'task-2')['body'], 'second job')

    def test_ack_round_trip_keeps_bodies_and_receipts(self):
        self.cli('ack', 'task-1', 'worker', 'handled-by-worker')
        self.assertEqual(self.cli('input', 'task-1')['message']['receipt'],
                         'handled-by-worker')
        self.assertEqual(self.cli('input', 'task-1')['message']['body'],
                         'do the work')
        inbox = self.cli('inbox', 'worker')
        self.assertEqual([item['id'] for item in inbox], ['task-2'])


class SameIdentityConfigure(CustodyFixture):
    def test_configure_keeps_native_route_and_pending(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.row()
        before_native = self.native_of('worker')
        self.cli('configure', 'worker', 'omp', 'fixture-model', 'high',
                 'configured-cmd', 'configured-log', 'omp', 'fixture-model',
                 'high')
        self.assertEqual(self.native_of('worker'), before_native)
        self.assertEqual(self.native_of('worker'), 'original-native-uuid')
        self.assertEqual(self.cli('input', 'task-1')['message']['body'],
                         'do the work')
        claims = self.wake_claims()
        self.assertTrue(any(owner == 'parent' for _, owner, _ in claims))

    def native_of(self, session):
        with self.connect() as db:
            return db.execute('SELECT native FROM sessions WHERE id=?',
                              (session,)).fetchone()[0]

    def wake_claims(self):
        with self.connect() as db:
            return db.execute(
                'SELECT session, owner, generation FROM wake_claims').fetchall()


class CompletionAndStop(CustodyFixture):
    def setUp(self):
        super().setUp()
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.row()

    def test_completion_request_and_confirmation_move_task_state(self):
        self.cli('message', 'req-1', 'worker', 'parent', 'completion-request',
                 'req-1')
        requested = self.cli('attempt-custody', 'worker')['recordedExecution'][
            'taskCompletion']
        self.assertEqual(requested['requestId'], 'req-1')
        self.assertFalse(requested['confirmed'])
        self.assertTrue(requested['open'])
        self.cli('message', 'conf-1', 'parent', 'worker', 'completion-confirmed',
                 'req-1')
        confirmed = self.cli('attempt-custody', 'worker')['recordedExecution'][
            'taskCompletion']
        self.assertEqual(confirmed['requestId'], 'req-1')
        self.assertTrue(confirmed['confirmed'])
        self.assertFalse(confirmed['open'])
        self.assertEqual(confirmed['assignmentId'], 'task-1')

    def test_stop_blocks_resume_until_lift_then_attempts_delivery(self):
        self.cli('stop', 'worker', 'stop-1', 'fixture halt')
        stopped = self.cli('session', 'worker')['execution']
        self.assertEqual(stopped['recordedExecution']['sessionState']['stop']
                         ['id'], 'stop-1')
        refused = self.cli_raw('resume', 'worker')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('terminally stopped', refused.stderr)
        self.assertEqual([item['id'] for item in self.cli('inbox', 'worker')],
                         ['task-1'])
        # Lifting the stop continues the same conversation: the resume now
        # reaches delivery, which refuses honestly because no receiver
        # endpoint is recorded. The refusal changes, the stop clears, and
        # the owed input is still there.
        lifted = self.cli_raw('resume', 'worker', '--lift-stop')
        self.assertEqual(lifted.returncode, 2)
        self.assertNotIn('terminally stopped', lifted.stderr)
        with self.connect() as db:
            stops = db.execute('SELECT count(*) FROM session_stops WHERE '
                               'session=?', ('worker',)).fetchone()[0]
        self.assertEqual(stops, 0)
        self.assertEqual([item['id'] for item in self.cli('inbox', 'worker')],
                         ['task-1'])

    def test_stop_clears_the_wake_claim(self):
        self.cli('configure', 'worker', 'omp', 'fixture-model', 'high',
                 'configured-cmd', 'configured-log', 'omp', 'fixture-model',
                 'high')
        with self.connect() as db:
            claimed = db.execute('SELECT count(*) FROM wake_claims WHERE '
                                 'session=?', ('worker',)).fetchone()[0]
        self.assertGreater(claimed, 0)
        self.cli('stop', 'worker', 'stop-1', 'fixture halt')
        with self.connect() as db:
            cleared = db.execute('SELECT count(*) FROM wake_claims WHERE '
                                 'session=?', ('worker',)).fetchone()[0]
        self.assertEqual(cleared, 0)


class EndpointRefusal(CustodyFixture):
    def test_owed_input_without_endpoint_refuses_instead_of_inventing(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.row()
        refused = self.cli_raw('resume', 'worker')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('endpoint', refused.stderr)
        self.assertEqual([item['id'] for item in self.cli('inbox', 'worker')],
                         ['task-1'])


class RecoveryMessageGate(CustodyFixture):
    def test_provider_failure_queues_a_recovery_message(self):
        # A settled record with a failed provider attempt and no owed input
        # engages the real recovery gate: the next resume inserts the
        # recovery message first, then refuses delivery for the endpointless
        # session instead of launching anything.
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.cli('ack', 'task-1', 'worker', 'handled')
        child, directory = self.hold(source=EXIT_NATIVE)
        self.wait_settled_status(directory)
        with self.connect() as db:
            db.execute("UPDATE executions SET phase='exited', status='exit 13' "
                       'WHERE session=?', ('worker',))
        refused = self.cli_raw('resume', 'worker')
        self.assertEqual(refused.returncode, 2)
        with self.connect() as db:
            recovery = db.execute(
                "SELECT id, body FROM messages WHERE recipient=? AND kind=? "
                'ORDER BY seq DESC LIMIT 1', ('worker', 'recovery')).fetchone()
        self.assertIsNotNone(recovery)
        self.assertIn('task-1', recovery[1])
        self.assertIn('handled', recovery[1])
        self.assertEqual(self.cli('input', 'task-1')['message']['receipt'],
                         'handled')


class LiveStreamAttribution(CustodyFixture):
    def test_clean_exit_attributes_complete_streams_and_keeps_task_open(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        _child, directory = self.hold(source=EXIT_ZERO_NATIVE)
        self.wait_spool_text('native stdout \u03a9', directory)
        self.wait_settled_status(directory)
        payload = self.envelope()
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        retained = payload['retainedStatus']
        self.assertTrue(retained['known'])
        self.assertEqual(retained['exitCode'], 0)
        self.assertIsNone(retained['signal'])
        spool = (directory / 'stdout').read_bytes()
        self.assertIn('first:hello'.encode(), spool)
        self.assertIn('native stdout \u03a9'.encode(), spool)
        self.assertIn('native stderr \u6f22'.encode(),
                      (directory / 'native.stderr').read_bytes())
        self.assertEqual(payload['custody']['release'], 'pending')
        self.assertEqual(payload['custody']['drain'], 'unknown')
        task = payload['recordedExecution']['taskCompletion']
        self.assertTrue(task['open'])
        self.assertFalse(task['confirmed'])

    def test_signal_death_keeps_spool_and_task_open(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        _child, directory = self.hold()
        self.wait_spool_text('native stdout \u03a9', directory)
        pid = self.birth_pid(directory)
        self.kill_native(pid, directory=directory)
        payload = self.envelope()
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        retained = payload['retainedStatus']
        self.assertTrue(retained['known'])
        self.assertEqual(retained['signal'], 15)
        spool = (directory / 'stdout').read_bytes()
        self.assertIn('echo:hello'.encode(), spool)
        self.assertIn('native stdout \u03a9'.encode(), spool)
        task = payload['recordedExecution']['taskCompletion']
        self.assertTrue(task['open'])

    def test_explicit_stop_survives_beside_a_living_native(self):
        self.ensure_no_owner()
        child, directory = self.hold()
        self.wait_spool_text('native stdout \u03a9', directory)
        # A plain stop records the stop with its attempt and directory but
        # submits no signal, so the held native keeps running untouched.
        stopped = self.cli('stop', 'worker', 'stop-1', 'fixture halt')
        self.assertEqual(stopped['stopId'], 'stop-1')
        self.assertEqual(stopped['attempt'], 'same-attempt')
        self.assertEqual(stopped['stoppedInputs'], 1)
        payload = self.envelope()
        self.assertEqual(payload['recordedExecution']['sessionState']['stop']
                         ['id'], 'stop-1')
        self.assertIsNone(child.poll())
        self.assertEqual(payload['nativeGeneration']['state'], 'alive')


class RecorderShapes(CustodyFixture):
    """Receipt loss after persistence versus a receipt never persisted.

    Deleting a persisted status file tests receipt loss. Killing the owner
    (and its in-process keeper) before the native settles tests the
    recorder-never-persisted shape: nothing can ever write the receipt, so
    the envelope must stay unknown with the task open. The two setups are
    different cases with different names, not one incident claim.
    """

    def end_alone_without_keeper(self, session='worker'):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', session, 'task', 'do the work')
        child, directory = self.hold(session=session)
        self.wait_spool_text('native stdout \u03a9', directory)
        # Stopping the owner also stops its in-process keeper: from here no
        # receipt can ever be persisted for this attempt.
        self.ensure_no_owner()
        # The orphaned native sees EOF on the keeper-held stdin and exits
        # on its own; init reaps it without recording anything.
        self.wait_native_dead(self.birth_pid(directory))
        return directory

    def test_missing_receipt_with_dead_keeper_stays_unknown(self):
        directory = self.end_alone_without_keeper()
        self.assertFalse((directory / 'status').exists())
        payload = self.envelope()
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        retained = payload['retainedStatus']
        self.assertFalse(retained['known'])
        self.assertIsNone(retained.get('exitCode'))
        self.assertIsNone(retained.get('signal'))
        self.assertEqual(retained['outcome'], 'absent')
        task = payload['recordedExecution']['taskCompletion']
        self.assertTrue(task['open'])
        self.assertFalse(task['confirmed'])
        self.assertEqual(payload['recordedExecution']['phase'], 'running')
        spool = (directory / 'stdout').read_bytes()
        self.assertGreater(len(spool), 0)
        self.assertIn('native stdout \u03a9'.encode(), spool)
        self.assertEqual(self.cli('input', 'task-1')['message']['body'],
                         'do the work')

    def test_receipt_loss_after_persist_is_not_a_completion(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        _child, directory = self.hold(source=EXIT_ZERO_NATIVE)
        self.wait_settled_status(directory)
        self.assertTrue(self.envelope()['retainedStatus']['known'])
        self.ensure_no_owner()
        (directory / 'status').unlink()
        payload = self.envelope()
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        self.assertFalse(payload['retainedStatus']['known'])
        self.assertTrue(payload['recordedExecution']['taskCompletion']['open'])
        self.assertEqual(payload['recordedExecution']['phase'], 'running')

    def test_empty_terminal_record_is_not_an_exit(self):
        directory = self.end_alone_without_keeper()
        (directory / 'status').write_bytes(b'')
        payload = self.envelope()
        self.assertFalse(payload['retainedStatus']['known'])
        self.assertIsNone(payload['retainedStatus'].get('exitCode'))
        self.assertTrue(payload['recordedExecution']['taskCompletion']['open'])


if __name__ == '__main__':
    unittest.main()
