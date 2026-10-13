"""Scratch actor and retained-process fixtures for remote #712 qualification.

The fixture builds an isolated orchestra database through the public parent
role/join/bind commands and admits real retained natives through the
instance-test hold entrypoint, so every observation reads genuine kernel
birth, admission, manifest, lifecycle, owner and status facts. Nothing here
touches production state. The candidate baton2 and instance-test binaries
come from BATON2_EXE and BATON2_INSTANCE_EXE; the suites skip when they are
absent so a missing build never reads as green.
"""
import json
import os
from pathlib import Path
import select
import signal
import socket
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

ECHO_NATIVE = ('import os,sys,time\n'
               'print("native stdout \\u03a9",flush=True)\n'
               'print("native stderr \\u6f22",file=sys.stderr,flush=True)\n'
               'for line in sys.stdin:\n'
               ' if line.strip()=="exit":break\n'
               ' print("echo:"+line.strip(),flush=True)\n')

EXIT_NATIVE = ('import sys\n'
               'line=sys.stdin.readline()\n'
               'print("first:"+line.strip(),flush=True)\n'
               'sys.exit(13)\n')

# A native that consumes one input line, reports complete streams, and exits
# cleanly on its own: settlement needs no later stdin write, which the
# instance-test holder never forwards to the native.
EXIT_ZERO_NATIVE = ('import sys\n'
                    'line=sys.stdin.readline()\n'
                    'print("first:"+line.strip(),flush=True)\n'
                    'print("native stdout \\u03a9",flush=True)\n'
                    'print("native stderr \\u6f22",file=sys.stderr,flush=True)\n'
                    'sys.exit(0)\n')


def fnv1a64(data):
    digest = 0xcbf29ce484222325
    for byte in data:
        digest ^= byte
        digest = (digest * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return digest


def require_binaries(test):
    # Qualification must establish the exact built executables first: a
    # missing binary fails loudly instead of skipping into a green exit.
    test.assertTrue(EXE.exists(), 'Coordinator not built at %s' % EXE)
    test.assertTrue(INSTANCE.exists(),
                    'instance-test not built at %s' % INSTANCE)


class CustodyFixture(unittest.TestCase):
    def setUp(self):
        require_binaries(self)
        self.temp = tempfile.TemporaryDirectory(prefix='b2-custody-712-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / 'orchestra.db'
        self.runtime = self.root / 'ipc'
        self.runtime.mkdir(mode=0o700)
        self.env = dict(os.environ, XDG_RUNTIME_DIR=str(self.runtime))
        self.children = []
        self.directories = []
        self.addCleanup(self.cleanup_owned_processes)
        self.cli('attach', 'parent', 'codex', 'parent-native', '')
        self.cli('role', 'parent', 'principal-conductor')
        self.cli('join', 'worker', 'parent', 'omp', 'fixture-model', 'high', str(ROOT))
        self.cli('bind', 'worker', 'original-native-uuid', 'omp', 'fixture-model', 'high')
        self.directory = self.root / 'retained'

    def cli(self, *args):
        done = subprocess.run([str(EXE), str(self.db), *map(str, args)],
                              capture_output=True, text=True, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout) if done.stdout.strip() else None

    def register(self, session, native_uuid=None, parent='parent'):
        # Join workspaces must be Git checkouts: Recruit resolves the branch
        # and HEAD inside the workspace, so the admitted checkout serves for
        # every additional session.
        self.cli('join', session, parent, 'omp', 'fixture-model', 'high',
                 str(ROOT))
        self.cli('bind', session, native_uuid or ('native-' + session),
                 'omp', 'fixture-model', 'high')

    def ensure_no_owner(self):
        """Stop any database owner and remove its record.

        Attachment and join publish through the store, which can elect an
        owner, so tests asserting a truly absent owner must clear it after
        setup writes and before observations. Returns the stopped pid, if
        any, so callers can distinguish the no-record from the stale-record
        shape by removing or keeping the record file.
        """
        record = self.owner_record_path()
        if not record.exists():
            return None
        raw = record.read_bytes()
        pid = struct.unpack_from('=i', raw, 32)[0] if len(raw) == 144 else None
        if pid:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        record.unlink()
        return pid

    def wait_socket_closed(self, timeout=20):
        for _ in range(int(timeout / 0.05)):
            try:
                raw = self.owner_record_path().read_bytes()
            except FileNotFoundError:
                return
            if len(raw) != 144:
                return
            path = raw[40:144].split(b'\x00')[0].decode()
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                refused = probe.connect_ex(path) != 0
            finally:
                probe.close()
            if refused:
                return
            time.sleep(0.05)
        self.fail('owner socket still answers')

    def cli_raw(self, *args):
        return subprocess.run([str(EXE), str(self.db), *map(str, args)],
                              capture_output=True, text=True, env=self.env)

    def connect(self):
        return sqlite3.connect(self.db)

    def row(self, session='worker', attempt='same-attempt', phase='running', status='',
            directory=None):
        with self.connect() as db:
            db.execute('INSERT INTO executions(session,id,mode,directory,phase,status) '
                       'VALUES(?,?,?,?,?,?) ON CONFLICT(session) DO UPDATE SET '
                       'id=excluded.id,mode=excluded.mode,directory=excluded.directory,'
                       'phase=excluded.phase,status=excluded.status',
                       (session, attempt, 'retained',
                        str(directory or self.directory), phase, status))

    def snapshot(self):
        with self.connect() as db:
            db.row_factory = sqlite3.Row
            return {table: [dict(row) for row in db.execute('SELECT * FROM ' + table + ' ORDER BY rowid')]
                    for table in ('sessions', 'executions', 'messages', 'turns',
                                  'session_stops', 'wake_claims')}

    def public(self, session='worker'):
        return self.cli('attempt-custody', session)

    def envelope(self, session='worker'):
        payload = self.public(session)
        self.assertEqual(payload['schema'], 'baton.attempt-observation.v1')
        for group in ('recordedExecution', 'binding', 'nativeGeneration',
                      'custody', 'retainedStatus', 'errors'):
            self.assertIn(group, payload, group)
        return payload

    def error_stages(self, payload):
        return [item['stage'] for item in payload['errors']]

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

    def hold(self, session='worker', attempt='same-attempt', source=None, name='retained',
             payload='hello\n'):
        """Admit a real retained native and return its instance-test child.

        The child prints admitted once custody exists, then holds its stdin
        gate open until the test closes or kills it. The native only ever
        receives the initial payload: later holder-stdin writes are not
        forwarded, so settlement must come from the payload, a signal, or
        the owner's death.
        """
        source = source or ECHO_NATIVE
        script = self.root / ('native-%s.py' % session)
        script.write_text(source)
        directory = self.root / name
        self.row(session=session, attempt=attempt, directory=directory)
        child = subprocess.Popen([str(INSTANCE), 'hold', str(self.db), session,
                                  str(directory), str(self.root), payload,
                                  sys.executable, str(script)], env=self.env,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
        self.children.append(child)
        self.directories.append(directory)
        ready, _, _ = select.select([child.stdout], [], [], 20)
        self.assertTrue(ready, 'retained admission did not answer')
        self.assertEqual(child.stdout.readline().strip(), 'admitted')
        self.assertTrue((directory / 'native.birth').exists())
        self.assertTrue((directory / 'admission').exists())
        return child, directory

    def real_native(self, source=None):
        child, directory = self.hold(source=source)
        self.directory = directory
        return child

    def birth_pid(self, directory=None):
        raw = (directory or self.directory) / 'native.birth'
        pid, _, _ = struct.unpack('=i4xQQ', raw.read_bytes())
        return pid

    def wait_file(self, name, directory=None):
        where = directory or self.directory
        for _ in range(400):
            path = where / name
            if path.exists():
                return path
            time.sleep(.025)
        self.fail('retained file did not appear: ' + name)

    def wait_spool_text(self, text, directory=None, timeout=20):
        """Wait until the retained stdout spool contains the given text.

        The admission answers before the native flushes its first bytes, so
        spool assertions must wait rather than read at admission time.
        """
        where = directory or self.directory
        for _ in range(int(timeout / 0.05)):
            try:
                if text in (where / 'stdout').read_text():
                    return
            except FileNotFoundError:
                pass
            time.sleep(0.05)
        self.fail('spool did not contain %r' % text)

    def wait_settled_status(self, directory=None, timeout=20):
        """Wait until the status record exists with stable bytes.

        The keeper writes the record after reaping the native; a single
        appearance can still race the write, so two identical reads win.
        """
        where = directory or self.directory
        last = None
        stable = 0
        for _ in range(int(timeout / 0.05)):
            try:
                content = (where / 'status').read_bytes()
            except FileNotFoundError:
                content = None
            if content and content == last:
                stable += 1
                if stable >= 2:
                    return where / 'status'
            else:
                stable = 0
            last = content
            time.sleep(0.05)
        self.fail('status record did not settle')

    def wait_native_dead(self, pid, timeout=20):
        for _ in range(int(timeout / 0.05)):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        self.fail('native %d still alive' % pid)

    def kill_native(self, pid, signum=signal.SIGTERM, directory=None):
        """Terminate the retained native and wait for its status record."""
        os.kill(pid, signum)
        self.wait_native_dead(pid)
        return self.wait_file('status', directory)

    def cli_db(self, db, *args):
        done = subprocess.run([str(EXE), str(db), *map(str, args)],
                              capture_output=True, text=True, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout) if done.stdout.strip() else None

    def zombie_native(self):
        """Spawn a real child that exits at once and stays unreaped.

        The child is owned by the test process, so it remains a zombie
        until cleanup reaps it. Birth stamps come from /proc, which is
        why this helper is Linux-only.
        """
        if sys.platform != 'linux':
            self.skipTest('unreaped-zombie birth needs /proc stat')
        child = subprocess.Popen([sys.executable, '-c', 'pass'])
        self.children.append(child)
        pid = child.pid
        with open('/proc/%d/stat' % pid) as handle:
            starttime = int(handle.read().split()[21])
        with open('/proc/stat') as handle:
            btime = next(int(line.split()[1]) for line in handle
                         if line.startswith('btime'))
        for _ in range(200):
            with open('/proc/%d/stat' % pid) as handle:
                if handle.read().split()[2] == 'Z':
                    break
            time.sleep(0.01)
        with open('/proc/%d/stat' % pid) as handle:
            self.assertEqual(handle.read().split()[2], 'Z')
        return child, pid, starttime, btime

    def sleeper_native(self, seconds=120):
        """Spawn a real long-lived child with known kernel birth stamps."""
        if sys.platform != 'linux':
            self.skipTest('kernel birth stamps need /proc stat')
        child = subprocess.Popen(
            [sys.executable, '-c',
             'import time;time.sleep(%d)' % seconds])
        self.addCleanup(self.reap_only, child)
        pid = child.pid
        with open('/proc/%d/stat' % pid) as handle:
            starttime = int(handle.read().split()[21])
        with open('/proc/stat') as handle:
            btime = next(int(line.split()[1]) for line in handle
                         if line.startswith('btime'))
        return child, pid, starttime, btime

    def reap_only(self, child):
        try:
            child.kill()
        except OSError:
            pass
        try:
            child.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def craft_retained_dir(self, session, pid, first, second, name='crafted',
                           latched=1, cancelled=0, manifest_kind='rp1',
                           artifact=None):
        """Build a fully valid retained directory without a keeper.

        Admission, manifest, lifecycle, birth and pid records are
        byte-valid, so observation binds them exactly like keeper-written
        state. The directory is intentionally NOT added to the fixture's
        process-group cleanup: its natives are owned by the test or already
        dead. Returns the directory path.
        """
        directory = self.root / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / 'native.pid').write_text('%d\n' % pid)
        (directory / 'native.birth').write_bytes(
            struct.pack('=i4xQQ', pid, first, second))
        canonical = os.path.realpath(str(directory)).encode()
        db_stat = self.db.stat()
        dir_stat = directory.stat()
        record = struct.pack('=8sIIQQQQQQQ', b'BATONAD1', 1, 0,
                             db_stat.st_dev, db_stat.st_ino, 0, 0,
                             dir_stat.st_dev, dir_stat.st_ino, len(canonical))
        record += struct.pack('=Q', fnv1a64(record + canonical))
        (directory / 'admission').write_bytes(record + canonical)
        fields = [b'/bin/crafted\x00', b'inputs\x00', b'outputs\x00',
                  b'\x00binary-ok\x00', b'argv0\x00', b'env0\x00']
        if manifest_kind == 'rp2':
            self.assertIsNotNone(artifact)
            name_bytes, digest = artifact
            # The name field carries no trailing NUL: the canonical grammar
            # requires strlen to equal the declared length exactly.
            fields += [name_bytes, digest]
        lengths = b''.join(struct.pack('=Q', len(field)) for field in fields)
        if manifest_kind == 'rp1':
            header = b'BATONRP1' + lengths[:48] + struct.pack('=II', 0, 0)
        else:
            header = b'BATONRP2' + lengths + struct.pack('=II', 0, 0)
            (directory / name_bytes.decode()).write_bytes(b'artifact bytes')
        (directory / 'manifest').write_bytes(header + b''.join(fields))
        life = struct.pack('=8sIIIIII32s32s32s', b'BATONLC1', 1, 0, latched,
                           cancelled, 1, 0, b'\x00' * 32, b'\x00' * 32,
                           b'\x00' * 32)
        (directory / 'lifecycle').write_bytes(
            life + struct.pack('=Q', fnv1a64(life)))
        return directory

    def owner_ipc_dir(self):
        # The fixture exports XDG_RUNTIME_DIR, which the binaries prefer, so
        # the owner namespace is deterministic without probing fallbacks.
        return self.runtime / 'baton2'

    def owner_record_path(self):
        info = self.db.stat()
        return (self.owner_ipc_dir() /
                ('owner-%x-%x.record' % (info.st_dev, info.st_ino)))

    def owner_guard_path(self, session='worker'):
        info = self.db.stat()
        return (self.owner_ipc_dir() /
                ('owner-%x-%x.lock-%s' % (info.st_dev, info.st_ino,
                                          session.encode().hex())))

    def owner_pid(self):
        raw = self.owner_record_path().read_bytes()
        self.assertEqual(len(raw), 144)
        return struct.unpack_from('=i', raw, 32)[0]

    def cleanup_owned_processes(self):
        # Every held directory binds its own native group; the default
        # retained directory joins the bound set even when no hold ran.
        for directory in [self.directory] + self.directories:
            pidfile = directory / 'native.pid'
            if pidfile.exists():
                try:
                    os.killpg(int(pidfile.read_text()), signal.SIGKILL)
                except (ProcessLookupError, ValueError, OSError):
                    pass
        for child in self.children:
            try:
                if child.poll() is None:
                    child.kill()
                child.communicate(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                pass
        try:
            record = self.owner_record_path()
            if not record.exists():
                return
            raw = record.read_bytes()
        except (AssertionError, OSError):
            return
        if len(raw) == 144:
            pid = struct.unpack_from('=i', raw, 32)[0]
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
