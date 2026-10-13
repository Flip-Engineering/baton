"""Scratch actor and retained-process fixtures for remote #712 qualification.

The fixture builds an isolated orchestra database through the public parent
role/join/bind commands and admits real retained natives through the
instance-test hold entrypoint, so every observation reads genuine kernel
birth, admission, manifest, lifecycle, owner and status facts. Nothing here
touches production state. The candidate baton2 and instance-test binaries
come from BATON2_EXE and BATON2_INSTANCE_EXE; the suites skip when they are
absent so a missing build never reads as green.
"""
import ctypes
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
import threading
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

# A living native that closes its own stdout/stderr early and keeps
# running: drain evidence must stay unknown (never inferred pending or
# complete from the leader being alive), while the native stays observed
# alive with its sampled facts intact.
CLOSES_STREAMS_NATIVE = ('import sys,time\n'
                         'print("before close",flush=True)\n'
                         'sys.stdout.close()\n'
                         'sys.stderr.close()\n'
                         'time.sleep(120)\n')

# A leader that exits while a forked descendant keeps the inherited
# stdout open: the keeper reaps the leader and persists a genuine wait
# receipt, but drain must stay unknown (never complete) until real EOF
# evidence exists. The descendant writes a trailer after a short sleep
# so the test can barrier on bytes provably written after leader death;
# the delay fits well inside the reader's bounded heir linger (200ms
# rounds, 150 rounds), so a live collection path observes the trailer
# instead of declaring end-of-output at leader exit.
DESCENDANT_STREAM_NATIVE = ('import os,sys,time\n'
                            'print("leader out",flush=True)\n'
                            'sys.stdout.flush()\n'
                            'child=os.fork()\n'
                            'if child==0:\n'
                            ' time.sleep(3)\n'
                            ' print("descendant trailer",flush=True)\n'
                            ' os._exit(0)\n'
                            'sys.exit(0)\n')

# A native that consumes one input line, reports complete streams, and exits
# cleanly on its own: settlement needs no later stdin write, which the
# instance-test holder never forwards to the native.
EXIT_ZERO_NATIVE = ('import sys\n'
                    'line=sys.stdin.readline()\n'
                    'print("first:"+line.strip(),flush=True)\n'
                    'print("native stdout \\u03a9",flush=True)\n'
                    'print("native stderr \\u6f22",file=sys.stderr,flush=True)\n'
                    'sys.exit(0)\n')

# A native that settles on its own after a delay, so the fixture can freeze
# the owner first and observe a genuinely unreaped ending with no terminal
# receipt. The delay is fixed and short; settlement still needs no holder
# input beyond the initial payload.
EXIT_SLOW_NATIVE = ('import sys,time\n'
                    'line=sys.stdin.readline()\n'
                    'print("first:"+line.strip(),flush=True)\n'
                    'print("native stdout \\u03a9",flush=True)\n'
                    'time.sleep(3)\n'
                    'sys.exit(13)\n')

# A native for the stuck-keeper gate: it runs long enough for the test to
# remove its keeper mid-turn, then exits with a genuine status nobody
# persists. It never touches stdin: the pending body stays buffered.
STUCK_NATIVE = ('import sys,time\n'
                'time.sleep(12)\n'
                'print("stuck native done",flush=True)\n'
                'sys.exit(13)\n')

# A native that never settles on its own, for refusal gates.
RUNAWAY_NATIVE = ('import time\n'
                  'time.sleep(120)\n')

# A provider-free scratch receiver: the coordinator spawns this script
# through the recorded receiver endpoint. Delivery appends the message id
# to the endpoint argv, so the script parses its real invocation arguments
# (database before the receive marker, its session after it, the delivered
# message id last) instead of trusting recorded strings: the originating
# session, database and message are bound by the actual spawn. The script
# consumes owed task/guidance/recovery messages through the public
# inbox/delivery/ack surface, sends one completion request to its recorded
# parent (skipped when one is already open, so repeat deliveries stay
# idempotent), appends every run to a persistent conversation log beside
# its sidecar, and exits cleanly. No provider, network, or fake wake path
# is involved: input consumption, receipts, streams and settlement are
# all real. The sidecar carries only the coordinator binary path, which
# cannot be derived from argv.
RECEIVER_NATIVE = (                   'import json,os,subprocess,sys\n'
                   'argv=list(sys.argv)\n'
                   'side=os.path.splitext(os.path.abspath(argv[0]))[0]+\".json\"\n'
                   'config=json.load(open(side))\n'
                   'exe=config[\"exe\"]\n'
                   'parent=config[\"parent\"]\n'
                   'marker=argv.index(\"receive\") if \"receive\" in argv else -1\n'
                   'db=argv[marker-1] if marker>0 else config[\"db\"]\n'
                   'me=argv[marker+1] if marker>0 and len(argv)>marker+1 else config[\"session\"]\n'
                   'mid=argv[marker+7] if marker>0 and len(argv)>marker+7 else \"\"\n'
                   'clog=os.path.splitext(os.path.abspath(argv[0]))[0]+\".conversation.jsonl\"\n'
                   'def run(*args):\n'
                   ' completed=subprocess.run([exe,db]+list(args),capture_output=True,text=True,timeout=60)\n'
                   ' completed.check_returncode()\n'
                   ' return completed.stdout\n'
                   'def note(record):\n'
                   ' handle=open(clog,\"a\")\n'
                   ' handle.write(json.dumps(record)+\"\\n\")\n'
                   ' handle.close()\n'
                   'delay=config.get(\"settle_delay\",0)\n'
                   'if delay:__import__(\"time\").sleep(delay)\n'
                   'note({\"mode\":\"delivery\" if mid else \"initial\",\"session\":me,\"message\":mid,\"argv\":argv})\n'
                   'consumed=[]\n'
                   'if mid:\n'
                   ' body=json.loads(run(\"delivery\",mid))[\"body\"]\n'
                   ' run(\"ack\",mid,me,\"handled-by-\"+me)\n'
                   ' print(\"consumed:\"+mid+\":\"+body,flush=True)\n'
                   ' consumed.append(mid)\n'
                   'inbox=json.loads(run(\"inbox\",me))\n'
                   'for item in inbox:\n'
                   ' if item[\"receipt\"] is not None:continue\n'
                   ' if item[\"kind\"] not in (\"task\",\"guidance\",\"recovery\"):continue\n'
                   ' body=json.loads(run(\"delivery\",item[\"id\"]))[\"body\"]\n'
                   ' run(\"ack\",item[\"id\"],me,\"handled-by-\"+me)\n'
                   ' print(\"consumed:\"+item[\"id\"]+\":\"+body,flush=True)\n'
                   ' consumed.append(item[\"id\"])\n'
                   'outbox=json.loads(run(\"outbox\",me))\n'
                   'open_request=[item for item in outbox if item[\"kind\"]==\"completion-request\" and item[\"recipient\"]==parent and item[\"receipt\"] is None]\n'
                   'requested=False\n'
                   'if not open_request:\n'
                   ' run(\"message\",\"req-\"+me,me,parent,\"completion-request\",\"work done\")\n'
                   ' requested=True\n'
                   'note({\"mode\":\"settled\",\"session\":me,\"consumed\":consumed,\"requested\":requested})\n'
                   'print(\"receiver done:\"+str(len(consumed)),flush=True)\n')

# A physical scratch parent handler: the coordinator spawns this script
# through the parent's recorded receiver endpoint when the worker's
# completion request arrives. The script reads the complete delivered
# body (never a filtered projection), acknowledges it with a decision
# receipt, and appends the decision to the parent log, so the test
# observes a real parent read/ACK/decision instead of the provider App
# admission path. No provider or network call is involved.
PARENT_NATIVE = (                 'import json,os,subprocess,sys\n'
                 'argv=list(sys.argv)\n'
                 'side=os.path.splitext(os.path.abspath(argv[0]))[0]+\".json\"\n'
                 'config=json.load(open(side))\n'
                 'exe=config[\"exe\"]\n'
                 'marker=argv.index(\"receive\") if \"receive\" in argv else -1\n'
                 'db=argv[marker-1] if marker>0 else config[\"db\"]\n'
                 'me=argv[marker+1] if marker>0 and len(argv)>marker+1 else config[\"session\"]\n'
                 'mid=argv[marker+7] if marker>0 and len(argv)>marker+7 else \"\"\n'
                 'plog=os.path.splitext(os.path.abspath(argv[0]))[0]+\".decisions.jsonl\"\n'
                 'def run(*args):\n'
                 ' completed=subprocess.run([exe,db]+list(args),capture_output=True,text=True,timeout=60)\n'
                 ' completed.check_returncode()\n'
                 ' return completed.stdout\n'
                 'if not mid:raise SystemExit(\"parent handler needs a delivered message id\")\n'
                 'detail=json.loads(run(\"delivery\",mid))\n'
                 'run(\"ack\",mid,me,\"decided-by-\"+me)\n'
                 'handle=open(plog,\"a\")\n'
                 'handle.write(json.dumps({\"session\":me,\"message\":mid,\"kind\":detail[\"kind\"],\"body\":detail[\"body\"],\"receipt\":\"decided-by-\"+me})+\"\\n\")\n'
                 'handle.close()\n'
                 'print(\"parent decided:\"+mid+\":\"+detail[\"body\"],flush=True)\n')

RECEIVER_TIMEOUT = 120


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

    def cli(self, *args, timeout=None):
        done = subprocess.run([str(EXE), str(self.db), *map(str, args)],
                              capture_output=True, text=True, env=self.env,
                              timeout=timeout)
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
        # The record is mutable shared state: the pid is signalled only
        # when it is provably test-owned (a currently live tracked child,
        # whose pid cannot have been reused, or a live pid whose command
        # line still names a coordinator binary), never on assumption
        # that the bytes name test-owned work.
        if pid and (self.live_child_pid(pid)
                    or self.owned_coordinator_pid(pid)):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            # Wait for the socket to refuse before unlinking, so a later
            # probe cannot observe a half-dead owner through this record.
            self.wait_socket_closed()
        if record.exists():
            record.unlink()
        return pid

    def live_child_pid(self, pid):
        # A currently live tracked child is provably ours: the open
        # handle pins the process, so its pid cannot name anyone else.
        for child in self.children:
            try:
                if child.pid == pid and child.poll() is None:
                    return True
            except (OSError, ValueError):
                continue
        return False

    @staticmethod
    def owned_coordinator_pid(pid):
        # True only for a live pid whose command line names a coordinator
        # binary. Without /proc the pid is not provably ours, so it is
        # left alone rather than signalled on assumption.
        try:
            with open('/proc/%d/cmdline' % pid, 'rb') as handle:
                cmdline = handle.read().decode('utf-8', 'replace')
        except OSError:
            return False
        return bool(cmdline) and ('baton2' in cmdline
                                  or 'instance-test' in cmdline)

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

    def cli_raw(self, *args, timeout=None):
        return subprocess.run([str(EXE), str(self.db), *map(str, args)],
                              capture_output=True, text=True, env=self.env,
                              timeout=timeout)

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

    def install_receiver(self, session='worker', parent='parent',
                         settle_delay=0):
        # Register a provider-free scratch receiver: the coordinator spawns
        # the script as the session native through the recorded endpoint,
        # so resume/receive exercise real input consumption, receipts,
        # streams and settlement with no provider or network call. The
        # script reads its sidecar through its own path, so delivery needs
        # no inherited environment. HOME points at the scratch root so the
        # receiver endpoint resolves with no series registry: delivery
        # spawns the script directly instead of entering a provider helper.
        script = self.root / ('receiver-%s.py' % session)
        script.write_text('#!/usr/bin/env python3\n' + RECEIVER_NATIVE)
        script.chmod(0o755)
        (self.root / ('receiver-%s.json' % session)).write_text(
            json.dumps({'db': str(self.db), 'exe': str(EXE),
                        'session': session, 'parent': parent,
                        'settle_delay': settle_delay}))
        self.env['HOME'] = str(self.root)
        log = self.root / ('receiver-%s.log' % session)
        self.cli('receiver', session, str(script), str(log))
        return script, log

    def install_parent_receiver(self, session='parent'):
        # A physical parent handler behind the parent's recorded endpoint:
        # completion requests (and any other owed parent input) run the
        # handler through normal endpoint delivery, so the test observes a
        # real full-body read, recipient ACK and recorded decision instead
        # of the provider App admission path.
        script = self.root / ('parent-%s.py' % session)
        script.write_text('#!/usr/bin/env python3\n' + PARENT_NATIVE)
        script.chmod(0o755)
        (self.root / ('parent-%s.json' % session)).write_text(
            json.dumps({'db': str(self.db), 'exe': str(EXE),
                        'session': session}))
        self.env['HOME'] = str(self.root)
        log = self.root / ('parent-%s.log' % session)
        self.cli('receiver', session, str(script), str(log))
        return script, log

    def conversation_log(self, session='worker'):
        path = self.root / ('receiver-%s.conversation.jsonl' % session)
        return [json.loads(line) for line in
                path.read_text().splitlines() if line.strip()]

    def parent_decisions(self, session='parent'):
        path = self.root / ('parent-%s.decisions.jsonl' % session)
        return [json.loads(line) for line in
                path.read_text().splitlines() if line.strip()]

    def run_cli_async(self, *args, timeout=180):
        # Run a CLI command in a background thread and return its box plus
        # the thread. SQLite connections stay in the main thread: only
        # subprocess boundaries cross threads, so no handle ever migrates.
        box = {}

        def target():
            try:
                box['done'] = subprocess.run(
                    [str(EXE), str(self.db), *map(str, args)],
                    capture_output=True, text=True, env=self.env,
                    timeout=timeout)
            except Exception as error:  # noqa: BLE001 - record, do not raise
                box['error'] = error

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        return box, thread

    def birth_pid(self, directory=None):
        raw = (directory or self.directory) / 'native.birth'
        pid, _, _ = struct.unpack('=i4xQQ', raw.read_bytes())
        return pid

    def assert_zombie(self, pid, timeout=20):
        # A zombie is dead but unreaped: kill(pid, 0) succeeds while ps
        # reports the Z state. Reaped absence must not pass as zombie.
        for _ in range(int(timeout / 0.1)):
            try:
                done = subprocess.run(['ps', '-p', str(pid), '-o', 'state='],
                                      capture_output=True, text=True,
                                      timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                done = None
            if done is not None and done.returncode == 0:
                if 'Z' in done.stdout:
                    return
                time.sleep(0.1)
                continue
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                self.fail('pid %d reaped before zombie state observed' % pid)
            except PermissionError:
                pass
            time.sleep(0.1)
        self.fail('pid %d never reached zombie state' % pid)

    def wait_native_live(self, pid, timeout=20):
        # A living native is signalable and not a zombie: kill(pid, 0)
        # also succeeds for zombies, so the ps state must exclude Z, and
        # absence fails instead of passing as live. This proves liveness
        # of the sampled pid within seconds of the hold; full PID-reuse
        # discrimination (same pid, different birth) belongs to the
        # lifecycle PID-reuse case, not this barrier.
        for _ in range(int(timeout / 0.1)):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                self.fail('pid %d absent before liveness observed' % pid)
            except PermissionError:
                pass
            try:
                done = subprocess.run(['ps', '-p', str(pid), '-o', 'state='],
                                      capture_output=True, text=True,
                                      timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                done = None
            if done is not None and done.returncode == 0 \
                    and done.stdout.strip():
                if 'Z' not in done.stdout:
                    return
                time.sleep(0.1)
                continue
            time.sleep(0.1)
        self.fail('pid %d never observed living' % pid)

    def wait_receipt(self, message, recipient, timeout=30):
        for _ in range(int(timeout / 0.1)):
            with self.connect() as db:
                row = db.execute('SELECT receipt FROM messages WHERE id=? AND '
                                 'recipient=?', (message, recipient)).fetchone()
            if row is not None and row[0]:
                return row[0]
            time.sleep(0.1)
        self.fail('message %s to %s never acknowledged' % (message, recipient))

    def wait_no_process(self, pid, timeout=20):
        for _ in range(int(timeout / 0.1)):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            except PermissionError:
                pass
            time.sleep(0.1)
        self.fail('pid %d still present' % pid)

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

    def subreaper(self):
        # Adopt orphaned grandchildren: with the test process marked as a
        # subreaper, a keeper killed mid-turn leaves its native as our
        # unreaped zombie instead of init's. Linux-only; the flag is unset
        # again by cleanup so later tests keep default reparenting.
        if sys.platform != 'linux':
            self.skipTest('subreaper adoption needs Linux prctl')
        try:
            libc = ctypes.CDLL(None)
            if libc.prctl(36, 1, 0, 0, 0) != 0:
                raise OSError('prctl refused')
        except (OSError, AttributeError):
            self.skipTest('subreaper adoption needs Linux prctl')
        self.addCleanup(self.unsubreaper)

    def unsubreaper(self):
        try:
            ctypes.CDLL(None).prctl(36, 0, 0, 0, 0)
        except (OSError, AttributeError):
            pass

    def reap_pid(self, pid, timeout=20):
        # Reap one known zombie child of this process. The child must
        # already be dead: waitpid on a live pid would block, so callers
        # prove death first (assert_zombie or wait_native_dead).
        for _ in range(int(timeout / 0.05)):
            try:
                done, _ = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                return
            if done == pid:
                return
            time.sleep(0.05)
        self.fail('pid %d never reaped' % pid)

    def wait_pid_dead(self, pid, timeout=30):
        # A zombie still answers kill(pid, 0): poll ps until the Z state
        # proves the process ended without reaping it.
        for _ in range(int(timeout / 0.1)):
            done = subprocess.run(['ps', '-p', str(pid), '-o', 'state='],
                                  capture_output=True, text=True, timeout=10)
            if done.returncode == 0 and 'Z' in done.stdout:
                return
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                self.fail('pid %d reaped before zombie state observed' % pid)
            except PermissionError:
                pass
            time.sleep(0.1)
        self.fail('pid %d never reached zombie state' % pid)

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
        # Canonical packed grammar: fields 0 and 4 are NUL-separated
        # blocks that start nonzero and end with NUL; text fields 1,
        # 2 and 5 carry no trailing NUL (strlen equals declared length).
        fields = [b'/bin/crafted\x00crafted-arg\x00', b'inputs', b'outputs',
                  b'\x00binary-ok\x00', b'argv0\x00argv1\x00', b'env0']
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

    def proc_start(self, pid):
        # Linux /proc start time plus boot time: the (first, second) birth
        # components the observer samples. None where /proc is unavailable.
        try:
            with open('/proc/%d/stat' % pid, 'rb') as handle:
                data = handle.read()
            after = data[data.rindex(b')') + 2:].split()
            start = int(after[19])
            with open('/proc/stat', 'rb') as handle:
                for line in handle:
                    if line.startswith(b'btime '):
                        return start, int(line.split()[1])
        except (OSError, ValueError, IndexError):
            pass
        return None

    def kill_group_qualified(self, directory):
        # Kill a native process group only when its pid still names the
        # recorded birth. A reused pid must never be signalled. Without
        # /proc (macOS) only a live tracked child is signalled; any other
        # unprovable ownership is retained, never killed on a name match.
        pidfile = directory / 'native.pid'
        birthfile = directory / 'native.birth'
        if not pidfile.exists():
            return
        try:
            pgid = int(pidfile.read_text().strip().split()[0])
        except (ValueError, OSError):
            return
        # A group kill is allowed only for a provably test-owned process:
        # a live tracked child (open handle pins the pid) or a birth
        # triple matching the kernel start stamp. Name-based fallbacks
        # never authorize a signal; unknown ownership is retained, not
        # killed.
        if self.live_child_pid(pgid):
            pass
        elif not birthfile.exists():
            return
        else:
            try:
                pid, first, second = struct.unpack('=i4xQQ',
                                                   birthfile.read_bytes())
            except (struct.error, OSError):
                return
            if pid != pgid:
                return
            stamp = self.proc_start(pid)
            if stamp is None or (first, second) != (stamp[0], stamp[1]):
                return
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, ValueError, OSError):
            pass

    def cleanup_owned_processes(self):
        # Every held directory binds its own native group; the default
        # retained directory joins the bound set even when no hold ran.
        for directory in [self.directory] + self.directories:
            self.kill_group_qualified(directory)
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
            # The record is mutable scratch state: signal the pid only
            # when its command line still names a coordinator binary.
            if self.owned_coordinator_pid(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
