"""Exercise management evidence through Baton CLI and MCP transport."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).absolute()
TASK = "Operator's exact wording.\nKeep the complete outcome. Ω"


class Management(unittest.TestCase):
    def setUp(self):
        work = ROOT / '.scratch/bend2'
        work.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='management-')
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / 'state.db'
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith('BATON')}
        self.env.update(BATON_DATABASE=str(self.db), BATON_SESSION='lead')
        self.addCleanup(self.shutdown)
        for actor in ('operator', 'lead', 'associate', 'worker', 'outsider'):
            self.call('attach', actor, 'claude-code', '', '')
        with sqlite3.connect(self.db) as db:
            db.executemany('UPDATE sessions SET parent=? WHERE id=?',
                           [('lead', 'associate'), ('associate', 'worker')])
        self.call('role', 'operator', 'operator')
        self.call('role', 'lead', 'principal-conductor')
        self.call('role', 'associate', 'associate-conductor')
        self.call('message', 'task', 'associate', 'worker', 'task', TASK)

    def run_coord(self, *args, **kwargs):
        return subprocess.run([str(EXE), *map(str, args)], env=self.env,
                              text=True, capture_output=True, **kwargs)

    def call(self, *args, **kwargs):
        result = self.run_coord(self.db, *args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def shutdown(self):
        if self.db.exists():
            self.run_coord('--instance-shutdown', self.db)

    def test_review_keeps_the_task_question_and_completion_evidence(self):
        self.call('message', 'guide', 'associate', 'worker', 'guidance', 'Use commit A.')
        self.call('as', 'worker', 'report', '--text', 'Artifact A and check B.')
        self.call('as', 'worker', 'ask', '--text', 'Which runner?')
        self.call('as', 'worker', 'finish', 'Candidate A passed check B.')

        view = self.call('agent-contextual-input', 'associate',
                         input=json.dumps(['management']))
        self.assertEqual(view, self.call('as', 'associate', 'management'))
        row, = view['assignments']
        self.assertEqual(row['task']['body'], TASK)
        self.assertEqual(row['assignment']['id'], 'guide')
        self.assertEqual(row['latestReport']['body'], 'Artifact A and check B.')
        self.assertEqual(row['completionRequest']['body'], 'Candidate A passed check B.')
        question, = view['unreadQuestions']
        self.assertEqual(question['body'], 'Which runner?')
        self.assertEqual(self.call('as', 'lead', 'management')['assignments'], [])
        self.assertEqual(self.call('as', 'outsider', 'management')['assignments'], [])

        self.call('as', 'associate', 'read', question['id'])
        self.assertEqual(self.call('as', 'associate', 'management')['unreadQuestions'], [])
        self.call('as', 'associate', 'confirm', 'worker')
        self.assertEqual(self.call('as', 'associate', 'management')['assignments'], [])

    def test_review_follows_the_current_owner_and_distinguishes_blockers(self):
        self.call('as', 'worker', 'blocked', '--text', 'Runner access is missing.')
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO session_stops(session,id,reason,outcome) "
                       "VALUES('associate','stop','fixture handoff','stopped')")

        view = self.call('management')
        row, = view['assignments']
        self.assertEqual(row['session'], 'worker')
        self.assertEqual(row['blockedReport']['body'], 'Runner access is missing.')
        self.assertIsNone(row['completionRequest'])
        self.assertIsNone(row['providerRefusal'])
        self.assertEqual(self.call('as', 'associate', 'management')['assignments'], [])

        self.call('message', 'handoff', 'lead', 'worker', 'guidance', 'Runner is ready.')
        row, = self.call('management')['assignments']
        self.assertEqual(row['task']['id'], 'task')
        self.assertIsNone(row['blockedReport'])

    def test_history_replays_a_prefix_and_counts_only_visible_confirmation_links(self):
        self.call('as', 'worker', 'finish', 'Run evidence.')
        prefix = self.call('as', 'associate', 'management', 'history')
        self.assertEqual(prefix['counts']['task'], 1)
        self.assertEqual(prefix['counts']['completion-request'], 1)
        self.assertEqual(prefix['linkedCompletionRequests'], 0)
        request, = [row for row in prefix['messages'] if row['kind'] == 'completion-request']
        self.assertEqual(request['body'], 'Run evidence.')
        self.call('as', 'associate', 'confirm', 'worker')
        self.call('message', 'private', 'lead', 'outsider', 'report', 'Other work.')

        self.assertEqual(
            self.call('as', 'associate', 'management', 'history', '--through', prefix['through']),
            prefix)
        history = self.call('as', 'associate', 'management', 'history')
        self.assertEqual(history['counts']['task'], 1)
        self.assertEqual(history['counts']['completion-request'], 1)
        self.assertEqual(history['counts']['completion-confirmed'], 1)
        self.assertEqual(history['linkedCompletionRequests'], 1)
        confirmation, = [row for row in history['messages'] if row['kind'] == 'completion-confirmed']
        self.assertEqual(confirmation['body'], request['id'])
        self.assertNotIn('private', [row['id'] for row in history['messages']])
        sequences = [row['sequence'] for row in history['messages']]
        self.assertEqual(sequences, sorted(sequences))
        self.assertEqual(self.call('as', 'associate', 'management', 'history', '--through', 0)['messages'], [])
        refusal = self.run_coord(self.db, 'as', 'associate', 'management', 'history',
                                 '--through', '9223372036854775808')
        self.assertEqual(refusal.returncode, 2)
        self.assertIn('sequence number', refusal.stderr)


if __name__ == '__main__':
    unittest.main()
