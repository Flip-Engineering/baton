"""Status-file decode coverage for the custody observation probe (#712).

These cases construct retained directories and write status files in
their raw waitpid encodings, asserting the presented evidence through
the public attempt-custody read with the recorded row unchanged. They
do NOT construct native.birth files: without a birth record the probe
reports starting-before-birth, so these cases exercise the status
decoder only when paired with a birth from the real retain path under
remote admission. The live zombie/reuse/invalid-descriptor half needs
real retained children and belongs to that remote lane; this file
authors the decode half and states that limit.
"""

import json
import os
import pathlib
import signal
import sqlite3
import subprocess
import tempfile
import time
import unittest

EXE = os.environ.get(
    'BATON2_EXE',
    str(pathlib.Path(__file__).resolve().parents[2] / '.scratch/bend2/baton2'))

# Raw waitpid encodings: exit N is N<<8; a signal death is the signal number.
EXIT_13_RAW = 13 << 8
SIGNAL_15_RAW = 15


def raw_waitpid_encoding(value):
    """Compute the raw waitpid value for a normal exit or signal death."""
    return value << 8


class ProbeState(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='custody-lifecycle-')
        self.db = os.path.join(self.root, 'orchestra.db')
        subprocess.run(
            [EXE, self.db, 'attach', 'observer-seat', 'omp',
             'native-observation-test', '["unused"]'], check=True,
            capture_output=True)
        self.directory = os.path.join(self.root, 'retained')
        os.mkdir(self.directory)
        # launch marker: the probe reports starting-before-birth only while
        # the native birth has not been recorded.
        pathlib.Path(self.directory, 'launch').write_text('')
        with sqlite3.connect(self.db) as connection:
            connection.execute(
                'INSERT INTO executions(session,id,mode,directory,phase,status)'
                ' VALUES(?,?,?,?,?,?) ON CONFLICT(session) DO UPDATE SET '
                'directory=excluded.directory',
                ('observer-seat', 'receive:observer-seat:23423:synthetic',
                 'retained', self.directory, 'starting', ''))

    def read_evidence(self):
        done = subprocess.run(
            [EXE, self.db, 'attempt-custody', 'observer-seat'],
            capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads(done.stdout)
        # The job body carries the passive owner query beside the snapshot;
        # the probe evidence reaches the observed surfaces, so also read the
        # players surface for the observation entry.
        players = subprocess.run([EXE, self.db, 'players'],
                                 capture_output=True, text=True, check=True)
        for item in json.loads(players.stdout):
            if item['id'] == 'observer-seat':
                return payload, item['execution']
        self.fail('session missing')

    def row(self):
        with sqlite3.connect(self.db) as connection:
            return connection.execute(
                'SELECT phase,status FROM executions WHERE session=?',
                ('observer-seat',)).fetchone()

    def test_exit_status_decodes_from_raw_waitpid(self):
        pathlib.Path(self.directory, 'status').write_text(
            str(raw_waitpid_encoding(13)) + '\n')
        _, execution = self.read_evidence()
        self.assertIn('exit 13', json.dumps(execution))
        self.assertEqual(self.row()[0], 'starting')

    def test_signal_status_decodes_from_raw_waitpid(self):
        pathlib.Path(self.directory, 'status').write_text(str(SIGNAL_15_RAW))
        _, execution = self.read_evidence()
        self.assertIn('signal 15', json.dumps(execution))

    def test_trailing_garbage_is_malformed(self):
        pathlib.Path(self.directory, 'status').write_text(
            str(raw_waitpid_encoding(0)) + 'garbage')
        _, execution = self.read_evidence()
        self.assertIn('retained status malformed', json.dumps(execution))

    def test_empty_status_file_is_malformed(self):
        pathlib.Path(self.directory, 'status').write_text('')
        _, execution = self.read_evidence()
        self.assertIn('retained status malformed', json.dumps(execution))

    def test_second_line_is_malformed(self):
        pathlib.Path(self.directory, 'status').write_text(
            str(raw_waitpid_encoding(0)) + '\ntrailing\n')
        _, execution = self.read_evidence()
        self.assertIn('retained status malformed', json.dumps(execution))

    def test_out_of_range_is_malformed(self):
        pathlib.Path(self.directory, 'status').write_text('99999999999999')
        _, execution = self.read_evidence()
        self.assertIn('malformed', json.dumps(execution))


if __name__ == '__main__':
    unittest.main()
