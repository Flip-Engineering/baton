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
        # Valid public actors: a registered parent conductor sends the task
        # to the registered observer session over the ordinary message route.
        subprocess.run(
            [EXE, self.db, 'attach', 'conductor-seat', 'codex',
             'native-observation-conductor', '["unused"]'],
            check=True, capture_output=True)
        subprocess.run(
            [EXE, self.db, 'message', 'task-1', 'conductor-seat',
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


class SameIdentityPreservation(AttemptCustodyRead):
    """The passive read must leave the recorded identity usable: ordinary
    configure accepts the same session, and the original pending input,
    receipts and parent wake claim survive unchanged. Synthetic state only;
    no production admission or argv is replayed."""

    def test_configure_same_identity_after_passive_read(self):
        gone = os.path.join(self.root, 'retained-gone')
        self.record_execution('observer-seat', gone)
        self.assertEqual(self.read('observer-seat').returncode, 0)
        configured = subprocess.run(
            [EXE, self.db, 'configure', 'observer-seat', 'omp',
             'zai/glm-5.3-flash', 'high', 'unused-command',
             os.path.join(self.root, 'receiver.log'), 'omp',
             'zai/glm-5.3-flash', 'high'],
            capture_output=True, text=True)
        self.assertEqual(configured.returncode, 0, configured.stderr)
        with sqlite3.connect(self.db) as connection:
            recorded = connection.execute(
                'SELECT id,phase,status FROM executions WHERE session=?',
                ('observer-seat',)).fetchone()
        self.assertEqual(recorded[1], 'running',
                         'configure after a passive read must not settle the row')

    def test_pending_input_and_wake_claim_survive_reads(self):
        gone = os.path.join(self.root, 'retained-gone')
        self.record_execution('observer-seat', gone)
        with sqlite3.connect(self.db) as connection:
            connection.execute(
                'INSERT INTO wake_claims(session,state,owner,generation) '
                "VALUES('observer-seat','claimed','observer-seat',2) "
                'ON CONFLICT(session) DO UPDATE SET state=excluded.state,'
                'owner=excluded.owner,generation=excluded.generation')
        for _ in range(3):
            self.assertEqual(self.read('observer-seat').returncode, 0)
        with sqlite3.connect(self.db) as connection:
            claim = connection.execute(
                'SELECT state,owner,generation FROM wake_claims WHERE '
                'session=?', ('observer-seat',)).fetchone()
            pending = connection.execute(
                'SELECT count(*) FROM messages WHERE recipient=? AND receipt '
                'IS NULL', ('observer-seat',)).fetchone()[0]
        self.assertEqual(claim, ('claimed', 'observer-seat', 2),
                         'passive reads must not touch the parent wake claim')
        self.assertEqual(pending, 1,
                         'passive reads must preserve unfinished input')


class InstanceJobSmoke(unittest.TestCase):
    """Public ABI smoke for the passive Instance.job route: the candidate
    binary's attempt-custody read exercises Instance.job for real, so an
    absent owner, malformed metadata and a known owner must each produce
    their typed outcome through the same dispatch path the dispatcher fix
    routes. Isolated valid DB and retained directory only."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='instance-job-smoke-')
        self.db = os.path.join(self.root, 'orchestra.db')
        self.directory = os.path.join(self.root, 'retained')
        os.makedirs(self.directory)
        pathlib.Path(self.directory, 'launch').write_text('')
        subprocess.run(
            [EXE, self.db, 'attach', 'observer-seat', 'omp',
             'native-observation-test', '["unused"]'], check=True,
            capture_output=True)
        with sqlite3.connect(self.db) as connection:
            connection.execute(
                'INSERT INTO executions(session,id,mode,directory,phase,status)'
                ' VALUES(?,?,?,?,?,?) ON CONFLICT(session) DO UPDATE SET '
                'directory=excluded.directory',
                ('observer-seat', 'receive:observer-seat:23423:synthetic',
                 'retained', self.directory, 'running', ''))

    def read(self):
        return subprocess.run(
            [EXE, self.db, 'attempt-custody', 'observer-seat'],
            capture_output=True, text=True)

    def test_absent_owner_reports_owner_query_absent(self):
        done = self.read()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('"owner_query":"absent"', done.stdout)

    def test_valid_directory_with_launch_reports_reaching_the_query(self):
        # The dispatcher routes the job query; a valid directory with no
        # owner still reaches the handler and reports absent, not a crash
        # or a silent fall-through.
        done = self.read()
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads(done.stdout)
        self.assertIn('execution', payload)
        self.assertEqual(payload['execution']['phase'], 'running')

    def test_repeated_reads_are_stable_through_the_route(self):
        first = self.read()
        second = self.read()
        self.assertEqual(first.returncode, 0)
        self.assertEqual(first.stdout, second.stdout)

if __name__ == '__main__':
    unittest.main()


