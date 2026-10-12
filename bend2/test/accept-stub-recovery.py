"""Same-conversation stub-receiver recovery (issue #712).

Authored for remote admission against the built candidate binary. The
stub receiver is the recorded native queue: a Codex-harness session with
a recorded native identity and no spawned endpoint, so resume delivers
owed input into the same native conversation without invoking any
provider. No production state is touched.

The flow proves recovery continuity, not just preservation counts: owed
input reaches the recorded conversation through resume, an explicit stop
blocks that delivery until --lift-stop continues it, completion request
and confirmation move taskCompletion while native end alone does not,
and full stdout/stderr stay attributed to the original attempt. The
recorder-failure class covers the semantic-671 incident shape from
guidance196: a native that ended with full spools but no persisted
terminal receipt stays unknown with its task open.
"""

import unittest

from custody_fixture import CustodyFixture, ROOT

# The fixture native prints these literally: its source escapes the
# backslash, so the spool holds ASCII backslash-u sequences, not Ω/漢.
STDOUT_MARK = 'native stdout \\u03a9'
STDERR_MARK = 'native stderr \\u6f22'


class StubReceiverRecovery(CustodyFixture):
    """Owed input resumes through the recorded native queue."""

    def setUp(self):
        super().setUp()
        self.ensure_no_owner()
        self.cli('join', 'coder', 'parent', 'codex', 'fixture-model', 'high',
                 str(ROOT))
        self.cli('bind', 'coder', 'native-coder', 'codex', 'fixture-model',
                 'high')
        self.cli('message', 'task-1', 'parent', 'coder', 'task', 'do the work')
        self.cli('message', 'task-2', 'parent', 'coder', 'task', 'second job')
        self.row(session='coder', attempt='coder-attempt')

    def native_identity(self):
        with self.connect() as db:
            return db.execute("SELECT native FROM sessions WHERE id='coder'") \
                .fetchone()[0]

    def test_resume_delivers_oldest_owed_to_same_conversation(self):
        before = self.snapshot()
        resumed = self.cli('resume', 'coder')
        self.assertEqual(resumed['session'], 'coder')
        self.assertEqual(resumed['message'], 'task-1')
        self.assertEqual(resumed['delivery']['body'], 'do the work')
        self.assertEqual(resumed['delivery']['receipt'], None)
        # Queueing is not acknowledgement: the input stays owed and the
        # native conversation identity is unchanged.
        self.assertEqual(self.native_identity(), 'native-coder')
        inbox = self.cli('inbox', 'coder')
        self.assertEqual([item['id'] for item in inbox], ['task-1', 'task-2'])
        self.assertEqual(self.cli('input', 'task-1')['message']['body'],
                         'do the work')
        # Passive reads bracket the resume without touching the record.
        self.cli('attempt-custody', 'coder')
        self.assertEqual(self.snapshot(), before)

    def test_ack_then_resume_continues_with_next_owed(self):
        self.cli('ack', 'task-1', 'coder', 'handled-by-coder')
        resumed = self.cli('resume', 'coder')
        self.assertEqual(resumed['message'], 'task-2')
        self.assertEqual(self.cli('input', 'task-1')['message']['receipt'],
                         'handled-by-coder')
        self.assertEqual(self.native_identity(), 'native-coder')

    def test_stop_blocks_resume_until_lift_continues(self):
        self.cli('stop', 'coder', 'stop-1', 'fixture halt')
        refused = self.cli_raw('resume', 'coder')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('terminally stopped', refused.stderr)
        self.assertIn('--lift-stop', refused.stderr)
        # The refusal preserves the owed input for the same conversation.
        self.assertEqual([item['id'] for item in self.cli('inbox', 'coder')],
                         ['task-1', 'task-2'])
        lifted = self.cli('resume', 'coder', '--lift-stop')
        self.assertEqual(lifted['message'], 'task-1')
        self.assertEqual(lifted['delivery']['body'], 'do the work')
        with self.connect() as db:
            stops = db.execute('SELECT count(*) FROM session_stops WHERE '
                               'session=?', ('coder',)).fetchone()[0]
        self.assertEqual(stops, 0)
        self.assertEqual(self.native_identity(), 'native-coder')

    def test_completion_request_and_confirmation_move_task_state(self):
        self.cli('message', 'req-1', 'coder', 'parent', 'completion-request',
                 'req-1')
        requested = self.cli('attempt-custody', 'coder')['recordedExecution'][
            'taskCompletion']
        self.assertEqual(requested['requestId'], 'req-1')
        self.assertFalse(requested['confirmed'])
        self.assertTrue(requested['open'])
        self.cli('message', 'conf-1', 'parent', 'coder', 'completion-confirmed',
                 'req-1')
        confirmed = self.cli('attempt-custody', 'coder')['recordedExecution'][
            'taskCompletion']
        self.assertEqual(confirmed['requestId'], 'req-1')
        self.assertTrue(confirmed['confirmed'])
        self.assertFalse(confirmed['open'])
        self.assertEqual(confirmed['assignmentId'], 'task-2')


class LiveStreamAttribution(CustodyFixture):
    """Full stdout/stderr stay with the original attempt through its end."""

    def test_exit_attributes_complete_streams_and_keeps_task_open(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        child, directory = self.hold()
        self.wait_spool_text(STDOUT_MARK, directory)
        child.stdin.write('hello\n')
        child.stdin.flush()
        self.wait_spool_text('echo:hello', directory)
        before = (directory / 'stdout').read_bytes()
        self.assertIn(STDOUT_MARK.encode(), before)
        child.stdin.write('exit\n')
        child.stdin.flush()
        # The instance-test holder stays alive; only the native ends here.
        self.wait_native_dead(self.birth_pid(directory))
        settled = self.wait_settled_status(directory)
        self.assertGreater(settled.stat().st_size, 0)
        payload = self.envelope()
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        retained = payload['retainedStatus']
        self.assertTrue(retained['known'])
        self.assertEqual(retained['exitCode'], 0)
        self.assertIsNone(retained['signal'])
        spool = (directory / 'stdout').read_bytes()
        self.assertIn(b'echo:hello', spool)
        self.assertIn(STDERR_MARK.encode(),
                      (directory / 'stderr').read_bytes())
        # A bare exit writes the receipt but issues no owner release, so
        # drain stays unknown beside the witnessed pending release.
        self.assertEqual(payload['custody']['release'], 'pending')
        self.assertEqual(payload['custody']['drain'], 'unknown')
        task = payload['recordedExecution']['taskCompletion']
        self.assertTrue(task['open'])
        self.assertFalse(task['confirmed'])

    def test_explicit_stop_survives_beside_a_living_native(self):
        self.ensure_no_owner()
        child, directory = self.hold()
        self.wait_spool_text(STDOUT_MARK, directory)
        self.cli('stop', 'worker', 'stop-1', 'fixture halt')
        payload = self.envelope()
        self.assertEqual(payload['recordedExecution']['sessionState']['stop']
                         ['id'], 'stop-1')
        # Recording a stop is passive: the held native keeps running.
        self.assertIsNone(child.poll())
        self.assertEqual(payload['nativeGeneration']['state'], 'alive')


class RecorderFailureWithoutTerminalReceipt(CustodyFixture):
    """Guidance196 shape: ended native, full spools, no terminal receipt.

    The recorder persisted no status record (ENOSPC on the session-log
    flush path), so no wait value exists to decode. The envelope must keep
    the native end, the complete streams, the open task and the unchanged
    recording without guessing an exit or a completion.
    """

    def end_natively_without_receipt(self, session='worker'):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', session, 'task', 'do the work')
        child, directory = self.hold(session=session)
        self.wait_spool_text(STDOUT_MARK, directory)
        child.stdin.write('exit\n')
        child.stdin.flush()
        self.wait_native_dead(self.birth_pid(directory))
        self.wait_settled_status(directory)
        # The hold answers through an owner that retains the keeper wait
        # status in memory; stopping it leaves the lost file as the only
        # receipt source, which is the incident shape under test.
        self.ensure_no_owner()
        (directory / 'status').unlink()
        return directory

    def test_missing_terminal_receipt_stays_unknown_with_task_open(self):
        directory = self.end_natively_without_receipt()
        payload = self.envelope()
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        retained = payload['retainedStatus']
        self.assertFalse(retained['known'])
        self.assertIsNone(retained.get('exitCode'))
        self.assertIsNone(retained.get('signal'))
        task = payload['recordedExecution']['taskCompletion']
        self.assertTrue(task['open'])
        self.assertFalse(task['confirmed'])
        self.assertEqual(payload['recordedExecution']['phase'], 'running')
        spool = (directory / 'stdout').read_bytes()
        self.assertGreater(len(spool), 0)
        self.assertIn(STDOUT_MARK.encode(), spool)
        self.assertEqual(self.cli('input', 'task-1')['message']['body'],
                         'do the work')

    def test_empty_terminal_record_is_not_an_exit(self):
        directory = self.end_natively_without_receipt()
        (directory / 'status').write_bytes(b'')
        payload = self.envelope()
        self.assertFalse(payload['retainedStatus']['known'])
        self.assertIsNone(payload['retainedStatus'].get('exitCode'))
        self.assertTrue(payload['recordedExecution']['taskCompletion']['open'])


if __name__ == '__main__':
    unittest.main()
