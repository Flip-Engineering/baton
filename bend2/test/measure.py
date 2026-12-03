"""Exercise the coordination measurement read through the Baton CLI."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).absolute()


class Measure(unittest.TestCase):
    def setUp(self):
        work = ROOT / '.scratch/bend2'
        work.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='measure-')
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / 'state.db'
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith('BATON')}
        self.env.update(BATON_DATABASE=str(self.db), BATON_SESSION='lead')
        self.addCleanup(self.shutdown)
        for actor in ('operator', 'lead', 'worker'):
            self.call('attach', actor, 'claude-code', '', '')
        with sqlite3.connect(self.db) as db:
            db.execute('UPDATE sessions SET parent=? WHERE id=?', ('lead', 'worker'))
        self.call('role', 'operator', 'operator')
        self.call('role', 'lead', 'principal-conductor')
        self.call('message', 'task', 'lead', 'worker', 'task', 'Build the selected change.')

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

    def rows(self, sql):
        with sqlite3.connect(self.db) as db:
            return db.execute(sql).fetchall()

    def test_answered_and_open_requests_follow_the_retained_messages(self):
        self.call('as', 'worker', 'ask', '--text', 'Which runner?')
        self.call('message', 'guide', 'lead', 'worker', 'guidance', 'Use the Linux runner.')
        self.call('message', 'stuck', 'worker', 'lead', 'blocked', 'The runner refuses the login.')
        self.call('as', 'worker', 'finish', 'Candidate A passed check B.')

        view = self.call('as', 'lead', 'measure')
        total, = self.rows('SELECT count(*) FROM messages')[0]
        self.assertEqual(view['messages'], total)

        answers = {(row['recipient'], row['kind']): row for row in view['answers']}
        question = answers[('lead', 'question')]
        self.assertEqual((question['asked'], question['answered'], question['open']), (1, 1, 0))
        self.assertGreaterEqual(question['answerSecondsMedian'], 0)
        for kind in ('blocked', 'completion-request'):
            row = answers[('lead', kind)]
            self.assertEqual((row['asked'], row['answered'], row['open']), (1, 0, 1))
            self.assertIsNone(row['answerSecondsMedian'])

        open_kinds = [(row['sender'], row['recipient'], row['kind']) for row in view['open']]
        self.assertEqual(open_kinds, [('worker', 'lead', 'blocked'),
                                      ('worker', 'lead', 'completion-request')])
        for row in view['open']:
            self.assertGreaterEqual(row['ageSeconds'], 0)
        self.assertEqual(view['open'][0]['id'], 'stuck')

        recipients = {row['id']: row for row in view['recipients']}
        self.assertEqual(recipients['lead']['received'], 3)
        self.assertEqual(recipients['lead']['senders'], 1)
        self.assertEqual(recipients['worker']['received'], 2)
        self.assertEqual(view['largestRecipientShare'], round(3 / total, 4))

    def test_a_later_message_from_the_recipient_answers_an_open_request(self):
        self.call('message', 'stuck', 'worker', 'lead', 'blocked', 'The runner refuses the login.')
        before = self.call('as', 'lead', 'measure')
        self.assertEqual([row['id'] for row in before['open']], ['stuck'])
        self.call('message', 'reply', 'lead', 'worker', 'guidance', 'Use the second account.')
        after = self.call('as', 'lead', 'measure')
        self.assertEqual(after['open'], [])
        row, = [r for r in after['answers'] if r['kind'] == 'blocked']
        self.assertEqual((row['answered'], row['open']), (1, 0))

    def test_read_seconds_are_present_exactly_when_a_read_is_recorded(self):
        self.call('as', 'worker', 'read', 'task')
        view = self.call('as', 'lead', 'measure')
        reads, = self.rows("SELECT count(*) FROM native_changes WHERE entity='message' "
                           "AND operation='update' AND kind='read'")[0]
        worker, = [row for row in view['recipients'] if row['id'] == 'worker']
        self.assertEqual(worker['readSecondsMedian'] is not None, reads > 0)

    def test_runs_are_empty_without_recorded_executions(self):
        view = self.call('as', 'lead', 'measure')
        self.assertEqual(view['runs']['count'], 0)
        self.assertEqual(view['runs']['abnormalEnds'], 0)
        self.assertEqual(view['ends'], {})

    def test_the_contextual_input_form_reads_the_same_measurements(self):
        self.call('as', 'worker', 'ask', '--text', 'Which runner?')
        direct = self.call('as', 'lead', 'measure')
        contextual = self.call('agent-contextual-input', 'lead', input=json.dumps(['measure']))
        for view in (direct, contextual):
            for row in view['open']:
                row.pop('ageSeconds')
        self.assertEqual(contextual, direct)

    def test_the_read_changes_no_record(self):
        self.call('as', 'worker', 'ask', '--text', 'Which runner?')
        before = self.rows('SELECT count(*), max(change_id) FROM native_changes')
        self.call('as', 'lead', 'measure')
        self.assertEqual(self.rows('SELECT count(*), max(change_id) FROM native_changes'), before)

    def test_arguments_are_refused(self):
        result = self.run_coord(self.db, 'as', 'lead', 'measure', 'extra')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
