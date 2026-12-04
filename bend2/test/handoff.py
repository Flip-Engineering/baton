"""The hand-off read and the Players' state in the orchestra read, through the Baton CLI."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest

import fixture_teardown


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).absolute()


class Handoff(unittest.TestCase):
    def setUp(self):
        work = ROOT / '.scratch/bend2'
        work.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='handoff-')
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / 'state.db'
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith('BATON')}
        self.env.update(BATON_DATABASE=str(self.db), BATON_SESSION='lead')
        self.addCleanup(self.shutdown)
        for actor in ('operator', 'lead', 'reporter', 'whole', 'part', 'none'):
            self.call('attach', actor, 'claude-code', '', '')
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE sessions SET parent='lead' WHERE id NOT IN ('operator','lead')")
        self.call('role', 'operator', 'operator')
        self.call('role', 'lead', 'principal-conductor')
        # The lead's source: its assignment and the report it reads before dispatching.
        self.call('message', 'lead-task', 'operator', 'lead', 'task',
                  'Line A\n  Line B  \n\nLine C\n')
        self.call('as', 'lead', 'read', 'lead-task')
        self.call('message', 'heard', 'reporter', 'lead', 'report', 'Line D')
        self.call('as', 'lead', 'read', 'heard')
        # Delivered to the lead but not read before the dispatches.
        self.call('message', 'unread', 'reporter', 'lead', 'report', 'Line E')
        self.call('message', 'to-whole', 'lead', 'whole', 'task', 'Line A\nLine B\nLine C\nLine D\n')
        self.call('message', 'to-part', 'lead', 'part', 'task', 'Do this:\nLine A\n> Line D\n')
        self.call('message', 'to-none', 'lead', 'none', 'task', 'Rewritten in other words.')
        self.call('as', 'lead', 'read', 'unread')

    def run_coord(self, *args, **kwargs):
        return subprocess.run([str(EXE), *map(str, args)], env=self.env,
                              text=True, capture_output=True, **kwargs)

    def call(self, *args, **kwargs):
        result = self.run_coord(self.db, *args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def shutdown(self):
        fixture_teardown.shut_down(EXE, self.db, self.db.parent, self.env)

    def test_the_share_counts_source_lines_carried_whole_in_part_and_not_at_all(self):
        whole = self.call('as', 'lead', 'handoff', 'whole')
        self.assertEqual(whole['assignment'], {'id': 'to-whole', 'kind': 'task',
                                               'body': 'Line A\nLine B\nLine C\nLine D\n'})
        self.assertEqual(whole['dispatcher'], 'lead')
        self.assertEqual([(row['id'], row['part']) for row in whole['source']],
                         [('lead-task', 'assignment'), ('heard', 'read')])
        self.assertEqual((whole['sourceLines'], whole['carriedLines'], whole['verbatimShare']), (4, 4, 1))
        self.assertEqual(whole['missingLines'], [])

        part = self.call('as', 'lead', 'handoff', 'part')
        self.assertEqual((part['sourceLines'], part['carriedLines'], part['verbatimShare']), (4, 2, 0.5))
        self.assertEqual(part['missingLines'], ['Line B', 'Line C'])

        none = self.call('as', 'lead', 'handoff', 'none')
        self.assertEqual((none['sourceLines'], none['carriedLines'], none['verbatimShare']), (4, 0, 0))
        self.assertEqual(none['missingLines'], ['Line A', 'Line B', 'Line C', 'Line D'])

    def test_the_first_report_after_the_dispatch_stands_beside_the_source(self):
        # Baton reports in part's name that to-part has no route; part has not read it.
        with sqlite3.connect(self.db) as db:
            notices = db.execute("SELECT id FROM messages WHERE sender='part' AND recipient='lead'").fetchall()
        self.assertTrue(notices)
        self.assertIsNone(self.call('as', 'lead', 'handoff', 'part')['firstReport'])
        self.call('as', 'part', 'read', 'to-part')
        self.call('message', 'restated', 'part', 'lead', 'report', 'I will carry Line A and Line D.')
        self.call('message', 'later', 'part', 'lead', 'report', 'A later report.')
        read = self.call('as', 'lead', 'handoff', 'part')
        self.assertEqual(read['firstReport'], {'id': 'restated', 'kind': 'report',
                                               'body': 'I will carry Line A and Line D.'})

    def test_without_a_player_each_visible_assignment_has_one_row_with_its_share(self):
        rows = {row['player']: row for row in self.call('as', 'lead', 'handoff')}
        self.assertEqual(sorted(rows), ['lead', 'none', 'part', 'whole'])
        self.assertEqual({name: rows[name]['verbatimShare'] for name in ('whole', 'part', 'none')},
                         {'whole': 1, 'part': 0.5, 'none': 0})
        self.assertEqual(rows['part']['assignmentId'], 'to-part')
        # The operator holds no assignment and read nothing before it dispatched the lead.
        self.assertEqual((rows['lead']['sourceLines'], rows['lead']['verbatimShare']), (0, None))

    def test_a_player_without_an_assignment_is_refused(self):
        result = self.run_coord(self.db, 'as', 'lead', 'handoff', 'reporter')
        self.assertEqual(result.returncode, 1)
        self.assertIn('No current assignment is visible for reporter.', result.stderr)

    def test_the_worker_reads_its_assignment_and_report_with_its_own_source_scope(self):
        self.call('as', 'part', 'read', 'to-part')
        self.call('message', 'first-report', 'part', 'lead', 'report', 'Part underway.')
        worker = self.call('as', 'part', 'handoff', 'part')
        self.assertEqual(worker['assignment']['id'], 'to-part')
        self.assertEqual(worker['firstReport']['id'], 'first-report')
        self.assertEqual(worker['source'], [])
        self.assertEqual(worker['missingLines'], [])
        self.assertEqual((worker['sourceLines'], worker['carriedLines'], worker['verbatimShare']),
                         (0, 0, None))
        operator = self.call('as', 'operator', 'handoff', 'part')
        self.assertEqual([row['id'] for row in operator['source']], ['lead-task', 'heard'])
        self.assertEqual(operator['firstReport'], worker['firstReport'])

    def test_the_successor_reads_the_active_assignment_with_its_own_document_scope(self):
        self.call('attach', 'successor', 'claude-code', '', '')
        self.call('role', 'successor', 'principal-conductor')
        self.call('as', 'part', 'read', 'to-part')
        self.call('message', 'first-report', 'part', 'lead', 'report', 'Part underway.')
        self.call('stop', 'lead', 'lead-stopped', 'The successor owns the assignment.')
        self.call('succeed', 'successor', 'lead')
        successor = self.call('as', 'successor', 'handoff', 'part')
        self.assertEqual(successor['assignment']['id'], 'to-part')
        self.assertEqual(successor['source'], [])
        self.assertIsNone(successor['firstReport'])

    def test_sealed_peers_keep_their_assignments_and_reports_in_coordinator_custody(self):
        self.call('ensemble', 'reviewers', 'lead', 'sealed')
        for member in ('part', 'whole'):
            self.call('ensemble-member', 'reviewers', 'lead', member, 'add')
        self.call('as', 'part', 'read', 'to-part')
        self.call('message', 'first-report', 'part', 'lead', 'report', 'Review underway.')
        self.assertEqual(self.call('as', 'lead', 'handoff', 'part')['firstReport']['id'],
                         'first-report')
        summary = self.call('as', 'whole', 'handoff')
        self.assertEqual([row['assignmentId'] for row in summary], ['to-whole'])
        detail = self.run_coord(self.db, 'as', 'whole', 'handoff', 'part')
        self.assertEqual(detail.returncode, 1)
        self.assertEqual(detail.stdout, '')

    def test_the_orchestra_state_holds_assignment_requests_results_and_ages(self):
        self.call('as', 'part', 'ask', '--text', 'Which branch?')
        self.call('message', 'stuck', 'none', 'lead', 'blocked', 'The runner refuses the login.')
        self.call('as', 'whole', 'finish', 'Lines carried.')
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE native_changes SET recorded_at=strftime('%Y-%m-%dT%H:%M:%fZ','now','-120 seconds') "
                       "WHERE entity='message' AND operation='insert' AND entity_id='stuck'")
            db.execute("INSERT INTO executions(session,id,mode,directory,phase,status) "
                       "VALUES('none','attempt-1','native','/nonexistent','running','')")
        before = self.call('orchestra')
        with sqlite3.connect(self.db) as db:
            db.execute("DELETE FROM executions WHERE session='none'")
        state = {row['id']: row for row in before['state']}
        self.assertEqual(sorted(state), ['lead', 'none', 'part', 'reporter', 'whole'])
        self.assertEqual(state['part']['assignment'], {'id': 'to-part', 'sender': 'lead', 'firstLine': 'Do this:'})
        self.assertEqual(state['part']['coordinator'], 'lead')
        self.assertIsNone(state['reporter']['assignment'])
        self.assertEqual((state['none']['running'], state['part']['running']), (True, False))

        question, = state['part']['openRequests']
        self.assertEqual((question['kind'], question['recipient'], question['body']),
                         ('question', 'lead', 'Which branch?'))
        self.assertGreaterEqual(question['ageSeconds'], 0)
        self.assertLess(question['ageSeconds'], 120)
        blocked, = state['none']['openRequests']
        self.assertEqual((blocked['id'], blocked['kind']), ('stuck', 'blocked'))
        self.assertGreaterEqual(blocked['ageSeconds'], 120)

        request = state['whole']['completionRequest']
        self.assertGreaterEqual(request['ageSeconds'], 0)
        self.assertIsNone(state['whole']['confirmedResult'])
        self.assertIsNone(state['part']['completionRequest'])

        self.call('as', 'lead', 'confirm', 'whole')
        self.call('message', 'answer', 'lead', 'part', 'guidance', 'Use main.')
        after = {row['id']: row for row in self.call('orchestra')['state']}
        self.assertEqual(after['whole']['confirmedResult']['id'], request['id'])
        self.assertEqual(after['whole']['confirmedResult']['body'], 'Lines carried.')
        self.assertEqual(after['part']['openRequests'], [])
        self.assertEqual(len(after['none']['openRequests']), 1)
        # The existing fields remain: the players array is the players read.
        self.assertEqual(self.call('orchestra')['players'], self.call('players'))


if __name__ == '__main__':
    unittest.main()
