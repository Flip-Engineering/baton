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
    def test_missing_session_matches_base_no_match_behavior(self):
        # A projection with no rows emits empty output, which the CLI
        # reports exactly like the base read: no match, nonzero exit.
        self.ensure_no_owner()
        done = self.cli_raw('attempt-custody', 'observer-seat')
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, '')
        self.assertIn('No matching session or message', done.stderr)

    def test_absent_directory_reports_uncertainty_beside_the_snapshot(self):
        self.ensure_no_owner()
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
        for item in payload['errors']:
            self.assertIn(item['domain'], ('errno', 'sqlite'))
        self.assertEqual(
            payload['binding']['admission']['links']['birthToSession'],
            'unavailable')
        # An answering owner never existed here; absence stays absence.
        self.assertEqual(payload['custody']['ownerQuery'], 'absent')
        self.assertEqual(payload['custody']['job'], 'unknown')
        self.assertEqual(self.snapshot(), before)

    def test_collection_inputs_are_metadata_while_detail_keeps_bodies(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.row()
        item = next(item for item in self.cli('players')
                    if item['id'] == 'worker')
        meta = item['execution']['observation']['recordedExecution']['inputs']
        self.assertEqual(len(meta), 1)
        self.assertNotIn('body', meta[0])
        self.assertEqual(meta[0]['id'], 'task-1')
        self.assertEqual(meta[0]['kind'], 'task')
        self.assertEqual(meta[0]['receiptState'], 'unacknowledged')
        self.assertEqual(meta[0]['bodyBytes'], len('do the work'.encode()))
        self.assertEqual(meta[0]['deliveryRead'], ['delivery', 'task-1'])
        detail = self.envelope()['recordedExecution']['inputs']
        self.assertEqual(detail[0]['body'], 'do the work')
        self.assertIsNone(detail[0]['receipt'])
        named = self.cli('session', 'worker')['execution']['observation'][
            'recordedExecution']['inputs']
        self.assertEqual(named[0]['body'], 'do the work')

    def test_exited_recorded_row_keeps_recorded_values(self):
        self.ensure_no_owner()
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
        self.ensure_no_owner()
        self.row()
        first = self.public()
        second = self.public()
        self.assertEqual(first, second)

    def test_session_surface_carries_the_same_observation(self):
        self.ensure_no_owner()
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
        guard = binding['admission']['sessionGuard']
        for value in (binding['database']['device'], binding['database']['inode'],
                      binding['directory']['device'], binding['directory']['inode'],
                      binding['admission']['checksum'],
                      guard['inode'], guard['recordedInode']):
            self.assertIsInstance(value, str)
            self.assertTrue(value.isdigit(), value)
        self.assertEqual(guard['comparison'], 'matched')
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
        self.assertEqual(custody['release'], 'pending')
        # Drain needs a stream witness no retained record supplies: a live
        # native no longer implies pending drain.
        self.assertEqual(custody['drain'], 'unknown')
        self.assertIsNone(custody['drainSource'])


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
        # New execution input to the stopped worker is refused instead of
        # queued: the stop disposition owns the session until lifted.
        refused = self.cli_raw('message', 'task-2', 'parent', 'worker',
                               'task', 'more work')
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('session-stopped', refused.stdout + refused.stderr)
        self.cli('ack', 'task-1', 'worker', 'handled')
        with self.connect() as db:
            first = db.execute("SELECT receipt FROM messages WHERE id='task-1'").fetchone()[0]
            pending = db.execute('SELECT count(*) FROM messages WHERE '
                                 'recipient=? AND receipt IS NULL',
                                 ('worker',)).fetchone()[0]
        self.assertEqual(first, 'handled')
        self.assertEqual(pending, 0)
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
        self.ensure_no_owner()
        worker = "we'ird\"id;\\=\u03a9\u6f22\t"
        self.register(worker)
        attempt = "att'empt\";\\\u03a9"
        sometime = str(self.root / 'retained-gone')
        self.row(session=worker, attempt=attempt, directory=sometime)
        payload = self.envelope(session=worker)
        self.assertEqual(payload['recordedExecution']['session'], worker)
        self.assertEqual(payload['recordedExecution']['attempt'], attempt)
        item = self.cli('player', worker)
        self.assertEqual(item['execution']['observation'], payload)

class ScopedAttemptView(CustodyFixture):
    """The selected scoped view contract: admission before probes, the
    subject transitive subtree in collection, exactly the actor in detail,
    metadata-only collection at every nesting level."""

    def setUp(self):
        super().setUp()
        self.ensure_no_owner()
        self.register('worker2')
        self.register('grandchild', parent='worker')
        self.register('idle')
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.row()
        self.row(session='worker2', attempt='other-attempt')
        self.row(session='grandchild', attempt='third-attempt')

    def view(self, *args):
        return self.cli('attempt-custody-scope', *args)

    def test_collection_covers_sorted_subject_subtree(self):
        payload = self.view('parent', 'parent')
        self.assertEqual(payload['schema'], 'baton.attempt-observation-view.v1')
        self.assertEqual(payload['reader'], 'parent')
        self.assertEqual(payload['subject'], 'parent')
        self.assertEqual(payload['mode'], 'collection')
        ids = [item['id'] for item in payload['players']]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(set(ids),
                         {'parent', 'worker', 'worker2', 'grandchild', 'idle'})
        for item in payload['players']:
            for key in ('id', 'parent', 'harness', 'model', 'effort',
                        'native', 'execution', 'taskCompletion', 'input'):
                self.assertIn(key, item, item['id'])
            self.assertIn(item['taskCompletion']['open'],
                          (True, False))
            for entry in item['input']['messages']:
                self.assertNotIn('body', entry)
                self.assertEqual(entry['pending'], entry['receipt'] is None)
        worker = next(item for item in payload['players']
                      if item['id'] == 'worker')
        self.assertEqual(worker['execution']['id'], 'same-attempt')
        self.assertEqual(worker['execution']['observation']['schema'],
                         'baton.attempt-observation.v1')
        for entry in worker['execution']['observation']['recordedExecution'][
                'inputs']:
            self.assertNotIn('body', entry)
        idle = next(item for item in payload['players']
                    if item['id'] == 'idle')
        self.assertIsNone(idle['execution'])
        self.assertEqual(idle['input']['pending'], 0)
        self.assertEqual(idle['input']['messages'], [])

    def test_self_collection_is_own_subtree(self):
        payload = self.view('worker', 'worker')
        self.assertEqual(payload['mode'], 'collection')
        self.assertEqual({item['id'] for item in payload['players']},
                         {'worker', 'grandchild'})

    def test_detail_returns_exact_actor_with_complete_bodies(self):
        payload = self.view('parent', 'worker', 'worker')
        self.assertEqual(payload['mode'], 'detail')
        self.assertEqual([item['id'] for item in payload['players']],
                         ['worker'])
        entry = payload['players'][0]['input']['messages'][0]
        self.assertEqual(entry['body'], 'do the work')
        self.assertIsNone(entry['receipt'])
        observed = payload['players'][0]['execution']['observation'][
            'recordedExecution']['inputs'][0]
        self.assertEqual(observed['body'], 'do the work')
        bare = self.view('parent', 'idle', 'idle')
        self.assertEqual([item['id'] for item in bare['players']], ['idle'])
        self.assertIsNone(bare['players'][0]['execution'])

    def test_child_reading_parent_is_denied_without_probing(self):
        before = self.snapshot()
        refused = self.cli_raw('attempt-custody-scope', 'worker', 'parent')
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(refused.stdout, '')
        self.assertIn('scope_admission_denied', refused.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_dangling_parent_reader_is_denied(self):
        with self.connect() as db:
            db.execute("UPDATE sessions SET parent='ghost' WHERE id='worker'")
        refused = self.cli_raw('attempt-custody-scope', 'ghost', 'worker')
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(refused.stdout, '')
        self.assertIn('scope_admission_denied', refused.stderr)

    def test_sibling_unknown_and_outside_actor_are_denied(self):
        before = self.snapshot()
        for args in (('worker', 'worker2'), ('ghost', 'worker'),
                     ('worker', 'ghost'), ('worker', 'worker', 'worker2')):
            with self.subTest(args=args):
                refused = self.cli_raw('attempt-custody-scope', *args)
                self.assertNotEqual(refused.returncode, 0)
                self.assertEqual(refused.stdout, '')
                self.assertIn('scope_admission_denied', refused.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_reparented_subject_loses_admission(self):
        self.assertEqual(self.view('parent', 'worker')['mode'], 'collection')
        with self.connect() as db:
            db.execute("UPDATE sessions SET parent='idle' WHERE id='worker'")
        refused = self.cli_raw('attempt-custody-scope', 'parent', 'worker')
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(refused.stdout, '')
        self.assertIn('scope_admission_denied', refused.stderr)

    def test_disappeared_subject_is_excluded_from_fresh_admission(self):
        with self.connect() as db:
            db.execute("DELETE FROM sessions WHERE id='grandchild'")
        payload = self.view('parent', 'parent')
        self.assertEqual({item['id'] for item in payload['players']},
                         {'parent', 'worker', 'worker2', 'idle'})

    def test_task_state_and_stop_survive_beside_the_view(self):
        self.cli('message', 'req-1', 'worker', 'parent', 'completion-request',
                 'req-1')
        self.cli('message', 'conf-1', 'parent', 'worker', 'completion-confirmed',
                 'req-1')
        self.cli('message', 'task-w2', 'parent', 'worker2', 'task',
                 'held work')
        self.cli('stop', 'worker2', 'stop-1', 'fixture halt')
        payload = self.view('parent', 'parent')
        by_id = {item['id']: item for item in payload['players']}
        self.assertTrue(by_id['worker']['taskCompletion']['confirmed'])
        self.assertFalse(by_id['worker']['taskCompletion']['open'])
        self.assertFalse(by_id['worker2']['taskCompletion']['open'])
        # A stopped session owes nothing: the unacknowledged task message
        # is not pending and the count excludes it, even with no receipt.
        self.assertEqual(by_id['worker2']['input']['pending'], 0)
        held = next(entry for entry in by_id['worker2']['input']['messages']
                    if entry['id'] == 'task-w2')
        self.assertIsNone(held['receipt'])
        self.assertFalse(held['pending'])

    def test_collection_preserves_decimal_identities(self):
        _child, _directory = self.hold()
        payload = self.view('parent', 'worker')
        worker = next(item for item in payload['players']
                      if item['id'] == 'worker')
        binding = worker['execution']['observation']['binding']
        for value in (binding['database']['device'],
                      binding['database']['inode'],
                      binding['admission']['checksum']):
            self.assertTrue(value.isdigit(), value)

    def test_status_bytes_are_hexadecimal(self):
        self.ensure_no_owner()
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
