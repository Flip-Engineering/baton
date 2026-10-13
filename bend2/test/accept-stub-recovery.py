"""Same-conversation scratch recovery without a provider (issue #712).

A stub provider adapter cannot pass receiver admission: the endpoint must
resolve through the configured model series registry, so no fixture script
can stand in for a provider. These tests instead register a real
provider-free scratch receiver (a plain script recorded through the
`receiver` command with a scratch HOME, so no series registry is
involved) and exercise the genuine recovery surface: resume inserts the
provider-failure recovery message, delivers it through the recorded
endpoint, the coordinator spawns the script with the real delivery argv
(database, receive marker, session, delivered message id), the script
consumes the owed input through the public inbox/delivery/ack surface,
sends a completion request to the recorded parent, records every run in a
persistent conversation log, and settles with full streams. A physical
scratch parent handler behind its own recorded endpoint reads the
complete request body, acknowledges it with a decision receipt, and
records the decision, so parent handling never enters the provider App
admission path. Coordinator input and receipt preservation, same-identity
configure, parent wake, completion request and confirmation, explicit
stops with lift, stream attribution through settlement, and the honest
endpoint refusal when no receiver endpoint is recorded are all covered.
No provider is invoked anywhere in this file.
"""

import os
import sys
import unittest
from pathlib import Path

from custody_fixture import (CustodyFixture, EXIT_NATIVE, EXIT_ZERO_NATIVE,
                             CLOSES_STREAMS_NATIVE,
                             DESCENDANT_STREAM_NATIVE, RECEIVER_TIMEOUT)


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
        stopped = self.cli('session', 'worker')['execution']['observation']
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


class ScratchReceiverRecovery(CustodyFixture):
    """Real same-conversation recovery through a recorded scratch receiver.

    The worker owns a provider-free script receiver. After the first
    native settles with a failed provider signature, resume inserts the
    recovery message and delivers it through the recorded endpoint: the
    coordinator spawns the script as the session native, the script
    consumes every owed message through the public inbox/delivery/ack
    surface, sends a completion request to the recorded parent, and
    settles with full streams. Every assertion below names a real row,
    receipt, stream or wake fact; no fake native identity is involved.
    """

    def setUp(self):
        super().setUp()
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.cli('ack', 'task-1', 'worker', 'handled-by-worker')
        self.install_receiver('worker', 'parent')
        _child, self.first = self.hold(source=EXIT_NATIVE)
        self.wait_settled_status(self.first)
        with self.connect() as db:
            db.execute("UPDATE executions SET phase='exited' "
                       'WHERE session=?', ('worker',))

    def test_resume_recovers_through_the_recorded_receiver(self):
        before = self.cli('attempt-custody', 'worker')['recordedExecution'][
            'attempt']
        done = self.cli('resume', 'worker', timeout=RECEIVER_TIMEOUT)
        self.assertEqual(done['session'], 'worker')
        # The recovery message reached the same conversation and was
        # consumed there: the inbox is empty and the receipt is recorded.
        self.assertEqual(self.cli('inbox', 'worker'), [])
        with self.connect() as db:
            recovery = db.execute(
                "SELECT id, body, receipt FROM messages WHERE recipient=? "
                "AND kind=? ORDER BY seq DESC LIMIT 1",
                ('worker', 'recovery')).fetchone()
        self.assertIsNotNone(recovery)
        self.assertTrue(recovery[0].startswith('resume:'))
        self.assertIn('task-1', recovery[1])
        self.assertEqual(recovery[2], 'handled-by-worker')
        # The receiver asked the recorded parent for completion, exactly
        # once, with the complete body preserved.
        self.assertEqual(
            self.cli('input', 'req-worker')['message']['body'], 'work done')
        self.assertEqual([item['id'] for item in self.cli('inbox', 'parent')],
                         ['req-worker'])
        # The original accepted input is unchanged by the recovery turn.
        self.assertEqual(self.cli('input', 'task-1')['message']['body'],
                         'do the work')
        self.assertEqual(self.cli('input', 'task-1')['message']['receipt'],
                         'handled-by-worker')
        # The recovery turn settled as a real native: its streams carry the
        # consumed recovery id and the receiver's own completion line, and
        # the retained status is a known clean exit while the original task
        # stays open and unconfirmed.
        payload = self.cli('attempt-custody', 'worker')
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        retained = payload['retainedStatus']
        self.assertTrue(retained['known'])
        self.assertEqual(retained['exitCode'], 0)
        spool = (self.attempt_directory(payload) / 'stdout').read_bytes()
        self.assertIn(('consumed:' + recovery[0]).encode(), spool)
        self.assertIn(b'receiver done:1', spool)
        task = payload['recordedExecution']['taskCompletion']
        self.assertEqual(task['assignmentId'], 'task-1')
        self.assertEqual(task['requestId'], 'req-worker')
        self.assertFalse(task['confirmed'])
        self.assertTrue(task['open'])
        self.assertNotEqual(payload['recordedExecution']['attempt'], before)
        # The recovered attempt is a different retained directory from the
        # failed first native: same conversation, new invocation.
        self.assertNotEqual(str(self.attempt_directory(payload)),
                            str(self.first))
        # The receiver ran in the original scratch conversation: its
        # persistent log binds the actual spawn argv (database, session and
        # delivered message) to the consumed recovery id.
        runs = self.conversation_log('worker')
        deliveries = [run for run in runs
                      if run.get('mode') == 'delivery'
                      and run.get('session') == 'worker'
                      and run.get('message') == recovery[0]]
        self.assertTrue(deliveries, runs)
        settled = [run for run in runs
                   if run.get('mode') == 'settled'
                   and recovery[0] in run.get('consumed', [])]
        self.assertTrue(settled, runs)

    def test_completion_confirmation_closes_the_recovered_task(self):
        self.cli('resume', 'worker', timeout=RECEIVER_TIMEOUT)
        self.cli('message', 'conf-1', 'parent', 'worker',
                 'completion-confirmed', 'req-worker')
        task = self.cli('attempt-custody', 'worker')['recordedExecution'][
            'taskCompletion']
        self.assertEqual(task['requestId'], 'req-worker')
        self.assertTrue(task['confirmed'])
        self.assertFalse(task['open'])
        self.assertEqual(task['assignmentId'], 'task-1')

    def test_stop_after_recovery_blocks_until_lift(self):
        self.cli('resume', 'worker', timeout=RECEIVER_TIMEOUT)
        self.cli('stop', 'worker', 'stop-1', 'fixture halt')
        refused = self.cli_raw('resume', 'worker')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('terminally stopped', refused.stderr)
        lifted = self.cli_raw('resume', 'worker', '--lift-stop')
        self.assertEqual(lifted.returncode, 2)
        self.assertNotIn('terminally stopped', lifted.stderr)
        self.assertEqual(self.cli('inbox', 'worker'), [])

    def attempt_directory(self, payload):
        return Path(payload['recordedExecution']['directory'])


class ParentDecision(CustodyFixture):
    """A physical scratch parent behind a recorded receiver endpoint.

    The aide's completion request is delivered to the boss through the
    boss's own endpoint: the handler reads the complete delivered body,
    acknowledges it with a decision receipt, and records the decision.
    Every assertion names a real row, receipt or log fact; the provider
    App admission path is never entered because both sessions carry real
    endpoints.
    """

    def setUp(self):
        super().setUp()
        self.ensure_no_owner()
        self.register('boss')
        self.register('aide', parent='boss')
        self.install_receiver('aide', 'boss')
        self.install_parent_receiver('boss')
        self.cli('message', 'task-9', 'boss', 'aide', 'task', 'aide work')

    def test_completion_request_reaches_a_real_parent_handler(self):
        done = self.cli('resume', 'aide', timeout=RECEIVER_TIMEOUT)
        self.assertEqual(done['session'], 'aide')
        # The aide consumed its owed task through the public surface and
        # asked the recorded boss for completion.
        self.assertEqual(self.wait_receipt('task-9', 'aide'), 'handled-by-aide')
        self.assertEqual(self.cli('input', 'req-aide')['message']['body'],
                         'work done')
        runs = self.conversation_log('aide')
        self.assertTrue(
            [run for run in runs
             if run.get('mode') == 'delivery'
             and run.get('session') == 'aide'
             and run.get('message') == 'task-9'], runs)
        # The boss handler read the complete request body, acknowledged
        # it with a decision receipt, and recorded the decision.
        boss_done = self.cli('resume', 'boss', timeout=RECEIVER_TIMEOUT)
        self.assertEqual(boss_done['session'], 'boss')
        self.assertEqual(self.wait_receipt('req-aide', 'boss'),
                         'decided-by-boss')
        decisions = self.parent_decisions('boss')
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0]['message'], 'req-aide')
        self.assertEqual(decisions[0]['kind'], 'completion-request')
        self.assertEqual(decisions[0]['body'], 'work done')
        self.assertEqual(decisions[0]['receipt'], 'decided-by-boss')
        self.assertEqual(self.cli('inbox', 'boss'), [])


class RecoveryMessageGate(CustodyFixture):
    def test_provider_failure_inserts_a_consumable_recovery_message(self):
        # A settled record with a failed provider attempt and no owed input
        # engages the real recovery gate: resume inserts the recovery
        # message naming the latest accepted task, then delivers it through
        # the recorded receiver instead of refusing for a missing endpoint.
        # The original accepted receipt is preserved untouched.
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.cli('ack', 'task-1', 'worker', 'handled-by-worker')
        self.install_receiver('worker', 'parent')
        child, directory = self.hold(source=EXIT_NATIVE)
        self.wait_settled_status(directory)
        with self.connect() as db:
            db.execute("UPDATE executions SET phase='exited', status='exit 13' "
                       'WHERE session=?', ('worker',))
        done = self.cli('resume', 'worker', timeout=RECEIVER_TIMEOUT)
        self.assertEqual(done['session'], 'worker')
        with self.connect() as db:
            recovery = db.execute(
                "SELECT id, body, receipt FROM messages WHERE recipient=? "
                "AND kind=? ORDER BY seq DESC LIMIT 1",
                ('worker', 'recovery')).fetchone()
        self.assertIsNotNone(recovery)
        self.assertTrue(recovery[0].startswith('resume:'))
        self.assertIn('task-1', recovery[1])
        self.assertEqual(recovery[2], 'handled-by-worker')
        self.assertEqual(self.cli('input', 'task-1')['message']['receipt'],
                         'handled-by-worker')
        self.assertEqual(self.cli('inbox', 'worker'), [])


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

    def test_living_native_that_closes_streams_keeps_drain_unknown(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        _child, directory = self.hold(source=CLOSES_STREAMS_NATIVE)
        self.wait_spool_text('before close', directory)
        pid = self.birth_pid(directory)
        self.wait_native_live(pid)
        if sys.platform.startswith('linux'):
            # Physical closure evidence, not the script's word for it:
            # fds 1 and 2 are gone from the living native's table.
            for fd in ('1', '2'):
                with self.assertRaises(FileNotFoundError):
                    os.readlink('/proc/%d/fd/%s' % (pid, fd))
        payload = self.envelope()
        self.assertEqual(payload['nativeGeneration']['state'], 'alive')
        # The leader closed its own streams while staying alive: no EOF
        # witness exists, so drain stays unknown instead of inferring
        # pending from aliveness.
        self.assertEqual(payload['custody']['drain'], 'unknown')
        spool = (directory / 'stdout').read_bytes()
        self.assertIn(b'before close', spool)

    def test_descendant_held_stream_keeps_drain_unknown_after_exit(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        _child, directory = self.hold(source=DESCENDANT_STREAM_NATIVE)
        self.wait_settled_status(directory)
        payload = self.envelope()
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        retained = payload['retainedStatus']
        self.assertTrue(retained['known'])
        self.assertEqual(retained['exitCode'], 0)
        # The leader exited and the keeper persisted its genuine wait,
        # but a forked descendant still holds the inherited stdout: drain
        # must not report complete without EOF evidence.
        self.assertEqual(payload['custody']['drain'], 'unknown')
        spool = (directory / 'stdout').read_bytes()
        self.assertIn(b'leader out', spool)
        # Trailer barrier: the descendant writes after the proven leader
        # death above, so these bytes prove post-exit collection through
        # the heir linger instead of end-of-output at leader exit.
        self.wait_spool_text('descendant trailer', directory, timeout=25)
        payload = self.envelope()
        self.assertEqual(payload['custody']['drain'], 'unknown')
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')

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

    def test_explicit_stop_terminates_native_and_retains_owed_input(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        child, directory = self.hold()
        self.wait_spool_text('native stdout \u03a9', directory)
        # A plain stop records signal 15 and reconciles it through the
        # keeper: the native dies with a genuine persisted wait receipt
        # while the holder process itself survives, and the owed input
        # stays retained under the stop.
        pid = self.birth_pid(directory)
        stopped = self.cli('stop', 'worker', 'stop-1', 'fixture halt')
        self.assertEqual(stopped['stopId'], 'stop-1')
        self.assertEqual(stopped['attempt'], 'same-attempt')
        self.assertEqual(stopped['stoppedInputs'], 1)
        self.wait_native_dead(pid)
        self.wait_settled_status(directory)
        payload = self.envelope()
        self.assertEqual(payload['recordedExecution']['sessionState']['stop']
                         ['id'], 'stop-1')
        self.assertIsNone(child.poll())
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        retained = payload['retainedStatus']
        self.assertTrue(retained['known'])
        self.assertEqual(retained['signal'], 15)
        self.assertEqual([item['id'] for item in self.cli('inbox', 'worker')],
                         ['task-1'])
        self.assertTrue(payload['recordedExecution']['taskCompletion']['open'])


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
        # No owner survives to witness the invocation, so the accepted
        # generation stays unknown while the sampled kernel facts still
        # report the ended native beside explicit unavailable links.
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')
        self.assertEqual(payload['nativeGeneration']['sampledState'], 'ended')
        self.assertEqual(payload['retainedStatus']['generationBinding'],
                         'unavailable')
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
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')
        self.assertEqual(payload['nativeGeneration']['sampledState'], 'ended')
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
