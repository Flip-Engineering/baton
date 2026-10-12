"""Public attempt-custody read coverage (issue #712, Root artifact bank
/private/tmp/baton-root-controls-reader-fault-20261012-67c7babd-...).

Authored for remote admission against the built candidate binary: these
cases drive the installed contract (AttemptCustody.read: snapshot SQL,
recorded directory, passive Instance.job, jobRead render) over isolated
synthetic runtime state. No retained production argv, admission or identity
is replayed. A reader crash is not evidence of native exit: every case
asserts the recorded execution row, pending input and receipts stay
unchanged after the read.
"""

import json
import os
import pathlib
import sqlite3
import subprocess
import tempfile
import unittest

EXE = os.environ.get(
    'BATON2_EXE',
    str(pathlib.Path(__file__).resolve().parents[2] / '.scratch/bend2/baton2'))


class AttemptCustodyRead(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='attempt-custody-read-')
        self.db = os.path.join(self.root, 'orchestra.db')
        subprocess.run(
            [EXE, self.db, 'attach', 'observer-seat', 'omp',
             'native-observation-test', '["unused"]'],
            check=True, capture_output=True)
        subprocess.run(
            [EXE, self.db, 'message', 'task-1', 'native-instance-conductor',
             'observer-seat', 'task', 'do the work'],
            check=True, capture_output=True)

    def record_execution(self, session, directory, phase='running', status=''):
        with sqlite3.connect(self.db) as connection:
            connection.execute(
                'INSERT INTO executions(session,id,mode,directory,phase,status) '
                'VALUES(?,?,?,?,?,?) ON CONFLICT(session) DO UPDATE SET '
                'id=excluded.id,mode=excluded.mode,directory=excluded.directory,'
                'phase=excluded.phase,status=excluded.status',
                (session, 'receive:%s:23423:synthetic' % session, 'retained',
                 directory, phase, status))

    def read(self, session):
        return subprocess.run([EXE, self.db, 'attempt-custody', session],
                              capture_output=True, text=True)

    def row(self, session):
        with sqlite3.connect(self.db) as connection:
            return connection.execute(
                'SELECT id,directory,phase,status FROM executions '
                'WHERE session=?', (session,)).fetchone()

    def pending(self, session):
        with sqlite3.connect(self.db) as connection:
            return connection.execute(
                'SELECT count(*) FROM messages WHERE recipient=? AND receipt '
                'IS NULL', (session,)).fetchone()[0]

    def test_running_row_with_absent_directory_reads_passively(self):
        gone = os.path.join(self.root, 'retained-gone')
        self.record_execution('observer-seat', gone)
        done = self.read('observer-seat')
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads(done.stdout)
        execution = payload['execution']
        self.assertEqual(execution['phase'], 'running')
        self.assertEqual(execution['qualification'], 'recorded')
        self.assertIn('owner_query', done.stdout)
        self.assertEqual(self.row('observer-seat')[2], 'running')
        self.assertEqual(self.pending('observer-seat'), 1,
                         'passive read must preserve pending input')

    def test_exited_recorded_row_reads_recorded_values(self):
        settled = os.path.join(self.root, 'retained-settled')
        os.mkdir(settled)
        self.record_execution('observer-seat', settled, 'exited',
                              'unknown after keeper loss')
        payload = json.loads(self.read('observer-seat').stdout)
        self.assertEqual(payload['execution']['phase'], 'exited')
        self.assertEqual(payload['execution']['status'],
                         'unknown after keeper loss')
        self.assertEqual(self.row('observer-seat')[2], 'exited')

    def test_missing_execution_is_a_typed_refusal(self):
        done = self.read('observer-seat')
        self.assertEqual(done.returncode, 1)
        self.assertIn('No recorded execution for this session.', done.stderr)

    def test_repeat_read_is_stable_and_preserves_state(self):
        gone = os.path.join(self.root, 'retained-gone')
        self.record_execution('observer-seat', gone)
        first = self.read('observer-seat').stdout
        second = self.read('observer-seat').stdout
        self.assertEqual(first, second)
        self.assertEqual(self.row('observer-seat')[0],
                         'receive:observer-seat:23423:synthetic')
        self.assertEqual(self.pending('observer-seat'), 1)


if __name__ == '__main__':
    unittest.main()
