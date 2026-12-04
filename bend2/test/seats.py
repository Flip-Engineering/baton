"""One command reads every seat database under a seat home.

baton seats --root SEAT_HOME finds each checkout's project database the way
dispatch does and prints the status rows of all of them, each with its
database, as one JSON array or as a short table.
"""
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import receive as receive_fixture
from fixture_database import wait_for_fixture_database_writers


ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = pathlib.Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2'))


class Seats(unittest.TestCase):
    def setUp(self):
        if not EXE.is_file():
            self.fail(f'Coordinator not built at {EXE}')
        (ROOT / '.scratch/bend2').mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.addCleanup(self.temp.cleanup)
        self.directory = pathlib.Path(self.temp.name)
        self.home = self.directory / 'worktrees'
        self.home.mkdir()
        self.environment = {key: value for key, value in os.environ.items()
                            if key not in ('BATON_DATABASE', 'BATON_SESSION', 'BATON2_GIT_REGISTRY')}
        self.environment['HOME'] = str(self.directory / 'home')
        (self.directory / 'home').mkdir()
        self.databases = []
        self.addCleanup(self.shutdown)

    def shutdown(self):
        for database in self.databases:
            if database.exists():
                owner = self.call('--instance-shutdown', database)
                if owner['state'] != 'absent':
                    self.assertEqual(self.call('--instance-wait', database)['state'], 'absent')
                wait_for_fixture_database_writers(EXE, database)
        names = {EXE.resolve().name[:15], 'baton-focused'}
        receive_fixture.Receive.eventually(self, lambda: not any(
            str(self.directory) in process['command'] and not process['status'].startswith('Z')
            for process in receive_fixture.process_table(names=names)),
            'The database owner and its drain sweep did not exit.')

    def run_baton(self, *args):
        return subprocess.run([str(EXE), *map(str, args)], capture_output=True, text=True,
                              env=self.environment)

    def call(self, database, *args):
        result = self.run_baton(database, *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def seat_project(self, name, seat, harness='fixture', endpoint=''):
        checkout = self.home / name
        subprocess.run(['git', 'init', '-q', str(checkout)], check=True, capture_output=True)
        database = checkout / '.git/baton2/orchestra.db'
        database.parent.mkdir(parents=True)
        self.databases.append(database)
        self.call(database, 'project', checkout)
        self.call(database, 'attach', 'operator', 'fixture', '', '')
        self.call(database, 'role', 'operator', 'operator')
        self.call(database, 'attach', seat, harness, '', endpoint)
        self.call(database, 'role', seat, 'principal-conductor')
        self.call(database, 'message', seat + '-task', 'operator', seat, 'task', 'Do the work.')
        return database.resolve()

    def test_every_seat_under_a_seat_home_in_one_call(self):
        first = self.seat_project('alpha', 'seat-a')
        second = self.seat_project('beta', 'seat-b')
        (self.home / 'not-a-checkout').mkdir()
        result = self.run_baton('seats', '--root', self.home)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rows = json.loads(result.stdout)
        self.assertEqual([row['id'] for row in rows], ['seat-a', 'seat-b'])
        for row, expected in zip(rows, (first, second)):
            database = pathlib.Path(row['database'])
            self.assertTrue(database.is_absolute(), database)
            self.assertTrue(database.samefile(expected), f'{database} is not {expected}')
            self.assertEqual((row['state'], row['blockedCause']), ('blocked', 'harness-unsupported'))
            self.assertIsNotNone(row['operatorWaitingSince'])
        table = self.run_baton('seats', '--root', self.home, '--table')
        self.assertEqual(table.returncode, 0, table.stderr)
        lines = table.stdout.splitlines()
        self.assertEqual(len(lines), 2)
        for line, row in zip(lines, rows):
            prefix = f"{row['database']}  {row['id']}  blocked  harness-unsupported  "
            self.assertTrue(line.startswith(prefix), line)
        self.assertTrue(lines[0].endswith(rows[0]['operatorWaitingSince']), lines[0])

    def test_retained_exit_takes_precedence_over_stale_working_state(self):
        database = self.seat_project('stale', 'seat', 'claude-code', json.dumps(['/bin/true']))
        attempt = self.directory / 'attempt'
        attempt.mkdir()
        with sqlite3.connect(database) as db:
            db.execute("INSERT INTO executions(session,id,mode,directory,phase) VALUES(?,?,?,?,?)",
                       ('seat', 'attempt', 'retained', str(attempt), 'running'))
        self.assertEqual(self.call('seats', '--database', database)[0]['state'], 'working')
        (attempt / 'status').write_text('0\n')
        self.assertEqual(self.call('seats', '--database', database)[0]['state'], 'ended')
        self.assertEqual(self.call(database, 'session', 'seat')['taskCompletion']['open'], True)

    def test_retained_exit_corrects_a_stale_attempt_in_blocked_and_review_states(self):
        database = self.seat_project('stale-blocked', 'blocked', 'claude-code', json.dumps(['/bin/true']))
        self.call(database, 'as', 'blocked', 'read', 'blocked-task')
        self.call(database, 'as', 'blocked', 'blocked', '--text', 'Waiting for the remote.')
        self.call(database, 'attach', 'review', 'claude-code', '', json.dumps(['/bin/true']))
        self.call(database, 'role', 'review', 'principal-conductor')
        self.call(database, 'message', 'review-task', 'operator', 'review', 'task', 'Review the changes.')
        self.call(database, 'as', 'review', 'read', 'review-task')
        request = self.call(database, 'as', 'review', 'completion-request', '--text', 'Review ready.')[0]['id']
        for seat in ('blocked', 'review'):
            attempt = self.directory / seat
            attempt.mkdir()
            (attempt / 'status').write_text('0\n')
            with sqlite3.connect(database) as db:
                db.execute('INSERT INTO executions(session,id,mode,directory,phase,status) VALUES(?,?,?,?,?,?)',
                           (seat, seat + '-attempt', 'retained', str(attempt), 'exited', 'exit 0'))
        self.assertEqual([row['state'] for row in self.call('seats', '--database', database)],
                         ['blocked', 'asks-to-end'])
        with sqlite3.connect(database) as db:
            db.execute("UPDATE executions SET phase='running',status=''")
        rows = self.call('seats', '--database', database)
        self.assertEqual([row['state'] for row in rows], ['ended', 'ended'])
        self.assertEqual(rows[0]['blockedReport']['body'], 'Waiting for the remote.')
        self.assertEqual(rows[1]['taskCompletion']['requestId'], request)

    def test_retirement_preserves_input_and_drains_the_database_owner(self):
        database = self.seat_project('retiring', 'seat', 'claude-code', json.dumps(['/bin/true']))
        self.call(database, 'as', 'seat', 'read', 'seat-task')
        self.call(database, 'as', 'seat', 'blocked', '--text', 'Waiting for the remote.')
        self.call(database, 'attach', 'review', 'claude-code', '', json.dumps(['/bin/true']))
        self.call(database, 'role', 'review', 'principal-conductor')
        self.call(database, 'message', 'review-task', 'operator', 'review', 'task', 'Review the changes.')
        self.call(database, 'as', 'review', 'read', 'review-task')
        request = self.call(database, 'as', 'review', 'completion-request', '--text', 'Review ready.')[0]['id']
        self.assertEqual([row['state'] for row in self.call('seats', '--database', database)],
                         ['asks-to-end', 'blocked'])
        for _ in range(2):
            self.assertEqual(self.call('seats', 'retire', '--database', database),
                             {'database': str(database), 'state': 'retired'})
        self.assertEqual(self.call('--instance-status', database)['state'], 'absent')
        self.assertEqual([row['state'] for row in self.call('seats', '--database', database)], ['ended', 'ended'])
        self.assertEqual(self.call(database, 'delivery', 'seat-task')['body'], 'Do the work.')
        self.assertEqual(self.call(database, 'delivery', request)['body'], 'Review ready.')


if __name__ == '__main__':
    unittest.main()
