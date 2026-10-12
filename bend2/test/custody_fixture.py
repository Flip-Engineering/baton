"""Scratch actor and retained-process fixtures for remote #712 qualification."""
import json
import os
from pathlib import Path
import select
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2'))
INSTANCE = Path(os.environ.get('BATON2_INSTANCE_EXE', ROOT / '.scratch/bend2/instance-test'))


class CustodyFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='b2-custody-712-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / 'orchestra.db'
        self.runtime = self.root / 'ipc'
        self.runtime.mkdir(mode=0o700)
        self.env = dict(os.environ, XDG_RUNTIME_DIR=str(self.runtime))
        self.children = []
        self.addCleanup(self.cleanup_owned_processes)
        self.cli('attach', 'parent', 'codex', 'parent-native', '')
        self.cli('role', 'parent', 'principal-conductor')
        self.cli('join', 'worker', 'parent', 'omp', 'fixture-model', 'high', ROOT)
        self.cli('bind', 'worker', 'original-native-uuid', 'omp', 'fixture-model', 'high')
        self.directory = self.root / 'retained'

    def cli(self, *args):
        done = subprocess.run([str(EXE), str(self.db), *map(str, args)],
                              capture_output=True, text=True, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout) if done.stdout.strip() else None

    def connect(self):
        return sqlite3.connect(self.db)

    def row(self, session='worker', attempt='same-attempt', phase='running', status=''):
        with self.connect() as db:
            db.execute('INSERT INTO executions(session,id,mode,directory,phase,status) '
                       'VALUES(?,?,?,?,?,?) ON CONFLICT(session) DO UPDATE SET '
                       'id=excluded.id,mode=excluded.mode,directory=excluded.directory,'
                       'phase=excluded.phase,status=excluded.status',
                       (session, attempt, 'retained', str(self.directory), phase, status))

    def snapshot(self):
        with self.connect() as db:
            db.row_factory = sqlite3.Row
            return {table: [dict(row) for row in db.execute('SELECT * FROM '+table+' ORDER BY rowid')]
                    for table in ('sessions', 'executions', 'messages', 'turns',
                                  'session_stops', 'wake_conditions')}

    def public(self):
        return self.cli('attempt-custody', 'worker')

    def surfaces(self):
        for command in (('session', 'worker'), ('player', 'worker'),
                        ('players',), ('orchestra',), ('status',),
                        ('session', 'worker', '--pretty'), ('players', '--pretty'),
                        ('orchestra', '--pretty'), ('status', '--pretty')):
            payload = self.cli(*command)
            if command[0] == 'orchestra':
                payload = payload['players']
            if isinstance(payload, list):
                payload = next(item for item in payload if item['id'] == 'worker')
            yield command, payload['execution']

    def real_native(self, source=None):
        source = source or ('import os,sys,time\n'
                            'print("native stdout Ω",flush=True)\n'
                            'print("native stderr 漢",file=sys.stderr,flush=True)\n'
                            'for line in sys.stdin:\n'
                            ' if line.strip()=="exit":break\n'
                            ' print("echo:"+line.strip(),flush=True)\n')
        script = self.root / 'native.py'
        script.write_text(source)
        self.row()
        child = subprocess.Popen([str(INSTANCE), 'hold', str(self.db), 'worker',
                                  str(self.directory), str(self.root), 'hello\n',
                                  sys.executable, str(script)], env=self.env,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
        self.children.append(child)
        ready, _, _ = select.select([child.stdout], [], [], 20)
        self.assertTrue(ready, 'retained admission did not answer')
        self.assertEqual(child.stdout.readline().strip(), 'admitted')
        self.assertTrue((self.directory / 'native.birth').exists())
        self.assertTrue((self.directory / 'admission').exists())
        return child

    def wait_file(self, name):
        for _ in range(400):
            path = self.directory / name
            if path.exists():
                return path
            time.sleep(.025)
        self.fail('retained file did not appear: '+name)

    def cleanup_owned_processes(self):
        pidfile = self.directory / 'native.pid'
        if pidfile.exists():
            try:
                os.killpg(int(pidfile.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass
        for child in self.children:
            if child.poll() is None:
                child.kill()
            child.communicate()
        info = self.db.stat()
        record = self.runtime / 'baton2' / ('owner-%x-%x.record' % (info.st_dev, info.st_ino))
        if record.exists():
            raw = record.read_bytes()
            if len(raw) == 144:
                pid = struct.unpack_from('=i', raw, 32)[0]
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
