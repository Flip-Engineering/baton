"""Public attempt-custody envelope coverage (issue #712).

Authored for remote admission against the built candidate binary. The
contract under test is AttemptCustody.read over Instance.observe: one
baton.attempt-observation.v1 envelope with recordedExecution, binding
(including sessionGuard), nativeGeneration, custody, retainedStatus and
errors. Every case asserts the recorded execution row, pending input,
receipts, wake claims and stops stay unchanged after the read. No
production state is touched.

Same-conversation resume through a live receiver belongs to the
recovery-drivers lane, which owns receiver endpoints; these cases prove
the read leaves the conversation resumable (identity, input, receipts,
wake, stops and streams intact) without launching a native turn.
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from custody_fixture import CustodyFixture


class AttemptCustodyEnvelope(CustodyFixture):
    def test_missing_session_is_a_typed_null_envelope(self):
        done = self.cli_raw('attempt-custody', 'observer-seat')
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads(done.stdout)
        self.assertEqual(payload['schema'], 'baton.attempt-observation.v1')
        self.assertIsNone(payload['recordedExecution'])
        self.assertEqual(payload['errors'][0]['stage'], 'snapshot')
        self.assertEqual(payload['errors'][0]['code'], 2)
        self.assertIn('No recorded execution for this session.',
                      payload['errors'][0]['text'])

    def test_absent_directory_reports_uncertainty_beside_the_snapshot(self):
        gone = str(self.root / 'retained-gone')
        self.row(attempt='attempt-absent-dir')
        with self.connect() as db:
            db.execute('UPDATE executions SET directory=? WHERE session=?',
                       (gone, 'worker'))
        before = self.snapshot()
        payload = self.envelope()
        recorded = payload['recordedExecution']
        self.assertEqual(recorded['session'], 'worker')
        self.assertEqual(recorded['attempt'], 'attempt-absent-dir')
        self.assertEqual(recorded['directory'], gone)
        self.assertEqual(recorded['phase'], 'running')
        self.assertIn('taskCompletion', recorded)
        self.assertIn('inputs', recorded)
        self.assertEqual(payload['binding']['database']['comparison'], 'matched')
        self.assertEqual(payload['binding']['directory']['comparison'], 'unavailable')
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')
        self.assertFalse(payload['retainedStatus']['known'])
        self.assertIn('directory', self.error_stages(payload))
        # An answering owner never existed here; absence stays absence.
        self.assertEqual(payload['custody']['ownerQuery'], 'absent')
        self.assertEqual(payload['custody']['job'], 'unknown')
        self.assertEqual(self.snapshot(), before)

    def test_exited_recorded_row_keeps_recorded_values(self):
        settled = self.root / 'retained-settled'
        settled.mkdir()
        self.row(phase='exited', status='unknown after keeper loss',
                 directory=settled)
        payload = self.envelope()
        self.assertEqual(payload['recordedExecution']['phase'], 'exited')
        self.assertEqual(payload['recordedExecution']['status'],
                         'unknown after keeper loss')
        with self.connect() as db:
            row = db.execute('SELECT phase,status FROM executions WHERE '
                             'session=?', ('worker',)).fetchone()
        self.assertEqual(row, ('exited', 'unknown after keeper loss'))

    def test_repeat_read_is_stable(self):
        self.row()
        first = self.public()
        second = self.public()
        self.assertEqual(first, second)

    def test_session_surface_carries_the_same_observation(self):
        self.row()
        direct = self.envelope()
        item = self.cli('session', 'worker')
        self.assertEqual(item['execution']['recordedPhase'], 'running')
        self.assertEqual(item['execution']['recordedStatus'], '')
        self.assertEqual(item['execution']['observation'], direct)

    def test_identity_fields_are_lossless_decimal_strings(self):
        self.hold()
        payload = self.envelope()
        binding = payload['binding']
        for value in (binding['database']['device'], binding['database']['inode'],
                      binding['directory']['device'], binding['directory']['inode'],
                      binding['admission']['checksum'],
                      binding['sessionGuard']['inode'],
                      binding['sessionGuard']['recordedInode']):
            self.assertIsInstance(value, str)
            self.assertTrue(value.isdigit(), value)
        self.assertEqual(binding['sessionGuard']['comparison'], 'matched')
        birth = payload['nativeGeneration']['savedBirth']
        self.assertIsInstance(birth['pid'], str)
        self.assertTrue(birth['pid'].isdigit())
        for value in (birth['first'], birth['second']):
            self.assertIsInstance(value, str)
            self.assertTrue(value.isdigit(), value)
        custody = payload['custody']
        self.assertEqual(custody['ownerQuery'], 'answered')
        self.assertEqual(custody['job'], 'registered')
        self.assertTrue(custody['ownerToken'].isdigit())
        self.assertTrue(custody['ownerEpoch'].isdigit())
        self.assertTrue(custody['jobAttempt'].isdigit())
        self.assertTrue(custody['jobGeneration'].isdigit())


class SameConversationPreservation(CustodyFixture):
    """Reads must leave the recorded conversation resumable: task input,
    receipts, wake claims, stops, streams and identity survive unchanged."""

    def setUp(self):
        super().setUp()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.row()
        # The stop admission clears the session wake claim, so the claim is
        # recorded after the stop it must survive beside.
        self.cli('stop', 'worker', 'stop-1', 'fixture reason')
        with self.connect() as db:
            db.execute('INSERT INTO wake_claims(session,state,owner,generation) '
                       "VALUES('worker','claimed','parent',2)")

    def read_everywhere(self):
        self.public()
        for _, _execution in self.surfaces():
            pass

    def test_input_receipts_wake_stops_and_rows_survive_reads(self):
        before = self.snapshot()
        self.read_everywhere()
        self.read_everywhere()
        self.assertEqual(self.snapshot(), before)
        with self.connect() as db:
            pending = db.execute('SELECT count(*) FROM messages WHERE '
                                 'recipient=? AND receipt IS NULL',
                                 ('worker',)).fetchone()[0]
            claim = db.execute('SELECT state,owner,generation FROM wake_claims '
                               'WHERE session=?', ('worker',)).fetchone()
            stop = db.execute('SELECT id,reason FROM session_stops WHERE '
                              'session=?', ('worker',)).fetchone()
        self.assertEqual(pending, 1)
        self.assertEqual(claim, ('claimed', 'parent', 2))
        self.assertEqual(stop, ('stop-1', 'fixture reason'))

    def test_configure_same_identity_after_passive_reads(self):
        self.read_everywhere()
        log = str(self.root / 'receiver.log')
        # The harness command must resolve to a real executable; the running
        # interpreter always does. Only the effort changes, which the recorded
        # stop and the passive reads must all survive.
        done = self.cli_raw('configure', 'worker', 'omp', 'fixture-model', 'low',
                            sys.executable, log, 'omp', 'fixture-model', 'high')
        self.assertEqual(done.returncode, 0, done.stderr)
        with self.connect() as db:
            row = db.execute('SELECT phase FROM executions WHERE session=?',
                             ('worker',)).fetchone()
            pending = db.execute('SELECT count(*) FROM messages WHERE '
                                 'recipient=? AND receipt IS NULL',
                                 ('worker',)).fetchone()[0]
        self.assertEqual(row[0], 'running')
        self.assertEqual(pending, 1)

    def test_message_ack_round_trip_after_passive_reads(self):
        self.read_everywhere()
        self.cli('message', 'task-2', 'parent', 'worker', 'task', 'more work')
        self.cli('ack', 'task-1', 'worker', 'handled')
        with self.connect() as db:
            first = db.execute("SELECT receipt FROM messages WHERE id='task-1'").fetchone()[0]
            pending = db.execute('SELECT count(*) FROM messages WHERE '
                                 'recipient=? AND receipt IS NULL',
                                 ('worker',)).fetchone()[0]
        self.assertEqual(first, 'handled')
        self.assertEqual(pending, 1)
        self.read_everywhere()
        with self.connect() as db:
            kept = db.execute("SELECT receipt FROM messages WHERE id='task-1'").fetchone()[0]
        self.assertEqual(kept, 'handled')

    def test_retained_streams_survive_reads(self):
        _child, directory = self.hold()
        self.wait_spool_text('native stdout', directory)
        before_spool = (directory / 'stdout').stat().st_size
        self.assertGreater(before_spool, 0)
        self.read_everywhere()
        payload = self.envelope()
        self.assertEqual(payload['custody']['spoolBytes'],
                         str(before_spool))
        self.assertIn('native stdout', (directory / 'stdout').read_text())


class EnvelopeEncoding(CustodyFixture):
    def test_special_character_identities_round_trip_structurally(self):
        worker = "we'ird\"id;\\=\u03a9\u6f22\t"
        self.cli('join', worker, 'parent', 'omp', 'fixture-model', 'high', str(self.root))
        attempt = "att'empt\";\\\u03a9"
        sometime = str(self.root / 'retained-gone')
        self.row(session=worker, attempt=attempt, directory=sometime)
        payload = self.envelope(session=worker)
        self.assertEqual(payload['recordedExecution']['session'], worker)
        self.assertEqual(payload['recordedExecution']['attempt'], attempt)
        item = self.cli('player', worker)
        self.assertEqual(item['execution']['observation'], payload)

    def test_status_bytes_are_hexadecimal(self):
        gone = self.root / 'retained-hex'
        gone.mkdir()
        (gone / 'status').write_text('0\n')
        self.row(directory=gone)
        payload = self.envelope()
        self.assertEqual(payload['retainedStatus']['fileBytesHex'], '300a')
        self.assertEqual(payload['retainedStatus']['fileRawWait'], 0)
        # A valid status file with no validated generation stays unqualified:
        # the bytes are preserved, never promoted to an exit.
        self.assertEqual(payload['retainedStatus']['outcome'], 'unqualified')
        self.assertFalse(payload['retainedStatus']['known'])


if __name__ == '__main__':
    unittest.main()
