"""Passive custody observation across public read surfaces (issue #712).

Authored for remote admission: these cases drive the installed CLI against a
scratch orchestra database, so they need the built tree and are not run
locally. Each case asserts what the reader sees and that the recorded
execution row stays untouched. The live-native and generation-reuse
boundaries extend recovery-drivers.py under the same remote admission; the
directory shapes here need no live process.
"""

import json
import os
import pathlib
import sqlite3
import subprocess
import tempfile
import unittest


class CustodyObservation(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='custody-observation-')
        self.db = os.path.join(self.root, 'orchestra.db')
        exe = os.environ.get('BATON2_EXE', str(pathlib.Path(__file__).resolve().parents[2] / '.scratch/bend2/baton2'))
        self.exe = [exe, self.db]
        subprocess.run(self.exe + ['attach', 'observer-seat', 'omp',
                                   'native-observation-test', '["unused"]'],
                       check=True, capture_output=True)

    def record_execution(self, session, directory, phase='running', status=''):
        with sqlite3.connect(self.db) as connection:
            connection.execute(
                'INSERT INTO executions(session,id,mode,directory,phase,status) '
                'VALUES(?,?,?,?,?,?) '
                'ON CONFLICT(session) DO UPDATE SET id=excluded.id,mode=excluded.mode,'
                'directory=excluded.directory,phase=excluded.phase,status=excluded.status',
                (session, 'receive:%s:14974:attempt' % session, 'retained',
                 directory, phase, status))

    def row(self, session):
        with sqlite3.connect(self.db) as connection:
            return connection.execute(
                'SELECT id,directory,phase,status FROM executions WHERE session=?',
                (session,)).fetchone()

    def surface(self, command, session):
        out = subprocess.run(self.exe + command, check=True,
                             capture_output=True, text=True)
        payload = json.loads(out.stdout)
        if command[0] == 'orchestra':
            items = payload['players']
        elif command[0] in ('session', 'player'):
            items = [payload]
        else:
            items = payload
        for item in items:
            if item['id'] == session:
                return item['execution']
        self.fail('session missing from surface')

    def test_absent_directory_presents_uncertain_without_terminalizing(self):
        gone = os.path.join(self.root, 'retained-gone')
        self.record_execution('observer-seat', gone)
        for command in (['players'], ['orchestra'], ['session', 'observer-seat'],
                        ['player', 'observer-seat']):
            execution = self.surface(command, 'observer-seat')
            self.assertEqual(execution['qualification'], 'observed', command)
            self.assertEqual(
                execution['status'],
                'custody uncertain: retained directory absent, '
                'native generation unobserved', command)
            self.assertEqual(execution['phase'], 'running', command)
            # The composed evidence carries the passive owner query bound to
            # this database beside the directory probe: no owner exists for a
            # scratch database, so the query reports absent.
            evidence = execution['evidence']
            self.assertIn('owner', evidence, command)
            self.assertIn('"owner_query":"absent"', evidence, command)
        recorded = self.row('observer-seat')
        self.assertEqual(recorded[2], 'running')
        self.assertEqual(recorded[3], '')

    def test_empty_directory_before_birth_stays_uncertain(self):
        starting = os.path.join(self.root, 'retained-starting')
        os.mkdir(starting)
        pathlib.Path(starting, 'launch').write_text('')
        self.record_execution('observer-seat', starting)
        execution = self.surface(['players'], 'observer-seat')
        self.assertEqual(execution['qualification'], 'observed')
        self.assertEqual(execution['status'],
                         'custody uncertain: starting before birth')
        self.assertEqual(self.row('observer-seat')[2], 'running')

    def test_unreadable_directory_is_explicitly_uncertain(self):
        locked = os.path.join(self.root, 'retained-locked')
        os.mkdir(locked)
        pathlib.Path(locked, 'launch').write_text('')
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o755)
        self.record_execution('observer-seat', locked)
        execution = self.surface(['players'], 'observer-seat')
        self.assertEqual(execution['qualification'], 'observed')
        self.assertIn('custody uncertain:', execution['status'])
        self.assertEqual(self.row('observer-seat')[2], 'running')

    def test_exited_row_reads_recorded_values_untouched(self):
        settled = os.path.join(self.root, 'retained-settled')
        os.mkdir(settled)
        self.record_execution('observer-seat', settled, 'exited',
                              'unknown after keeper loss')
        execution = self.surface(['players'], 'observer-seat')
        self.assertEqual(execution['qualification'], 'recorded')
        self.assertEqual(execution['phase'], 'exited')
        self.assertEqual(execution['status'], 'unknown after keeper loss')

    def test_repeat_observation_is_stable(self):
        gone = os.path.join(self.root, 'retained-gone')
        self.record_execution('observer-seat', gone)
        first = self.surface(['players'], 'observer-seat')
        second = self.surface(['players'], 'observer-seat')
        self.assertEqual(first, second)
        self.assertEqual(self.row('observer-seat')[0],
                         'receive:observer-seat:14974:attempt')


if __name__ == '__main__':
    unittest.main()
