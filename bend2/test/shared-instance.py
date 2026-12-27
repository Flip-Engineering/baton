"""One shared custody owner serves concurrent attempts on one physical database.

The owner holds every attempt's stdin writer, wait authority and stdout spool,
and it is elected by the database's physical identity in one stable per-user IPC
directory. These tests exercise concurrent attempts, alias election, observer
loss, the bound observation checkpoint, admission identity and owner shutdown.
"""
import concurrent.futures
import errno
import fcntl
import hashlib
import json
import os
import pathlib
import queue
import select
import signal
import socket
import shlex
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from fixture_database import wait_for_fixture_database_writers

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = pathlib.Path(os.environ.get('BATON2_INSTANCE_TEST', ROOT / '.scratch/bend2/instance-test')).resolve()

FIXTURE = r'''import json,os,sys
print(json.dumps({"role":"native","pid":os.getpid(),"ppid":os.getppid()}),flush=True)
for line in sys.stdin:
    if line.strip()=="exit": break
    print("echo:"+line.strip(),flush=True)
print("native-done",flush=True)
'''


MUSE_FIXTURE = r'''import hashlib,json,os,sys
args=sys.argv[1:]
path=args[args.index("--prompt-file")+1]
data=open(path,"rb").read()
mode=oct(os.stat(path).st_mode & 0o777)
print(json.dumps({"role":"native","pid":os.getpid(),"ppid":os.getppid(),
                  "prompt_bytes":len(data),"prompt_sha256":hashlib.sha256(data).hexdigest(),
                  "prompt_mode":mode,"session_id":args[args.index("--session-id")+1]}),flush=True)
first=sys.stdin.read(1)
print("stdin_state:"+("eof" if first=="" else "open"),flush=True)
for index in range(1,4):
    print("progress:%d"%index,flush=True)
print("terminal",flush=True)
'''


SURVIVOR = r'''import json,os,sys,threading,time
print(json.dumps({"role":"native","pid":os.getpid(),"ppid":os.getppid()}),flush=True)
def drain():
    try:
        for line in sys.stdin:
            print("echo:"+line.rstrip("\n"),flush=True)
    except Exception:
        pass
threading.Thread(target=drain,daemon=True).start()
count=0
while True:
    print("tick:%d"%count,flush=True)
    count+=1
    time.sleep(1)
'''

GATED_EXIT = r'''import pathlib,sys,time
print('native-started', flush=True)
while pathlib.Path(sys.argv[1]).exists():
    time.sleep(.02)
print('native-finished', flush=True)
sys.exit(int(sys.argv[2]))
'''


class SharedInstance(unittest.TestCase):
    CHECKPOINT_HEADER = struct.Struct('=8sIIQQQQQQQQi4xQQ')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="b2 shared instance's ")
        self.addCleanup(self.temp.cleanup)
        self.home = pathlib.Path(self.temp.name).resolve()
        self.db = self.home / 'instance.db'
        self.db.touch()
        self.fixture = self.home / 'native.py'
        self.fixture.write_text(FIXTURE)
        self.muse_fixture = self.home / 'muse.py'
        self.muse_fixture.write_text(MUSE_FIXTURE)
        self.survivor = self.home / 'survivor.py'
        self.survivor.write_text(SURVIVOR)
        self.children = []
        self.addCleanup(self.cleanup)

    # -- harness ----------------------------------------------------------

    def ipc_directory(self):
        path = pathlib.Path(f'/tmp/baton2-{os.geteuid()}')
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.is_symlink() or not path.is_dir() or path.stat().st_uid != os.geteuid():
            self.fail('no validated per-user IPC directory')
        path.chmod(0o700)
        return path

    def election_paths(self, database=None):
        info = os.stat(database or self.db)
        key = f'owner-{info.st_dev:x}-{info.st_ino:x}'
        directory = self.ipc_directory()
        return directory, key, directory / f'{key}.lock', directory / f'{key}.record', directory / f'{key}.sock'

    def election_held(self, database=None):
        _, _, lock, _, _ = self.election_paths(database)
        if not lock.exists():
            return False
        handle = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(handle, fcntl.LOCK_UN)
            return False
        except BlockingIOError:
            return True
        finally:
            os.close(handle)

    def cleanup(self):
        subprocess.run([str(EXE), 'shutdown', str(self.db)], capture_output=True,
                       text=True)
        # Every owner this test started must be gone and the election free before
        # the next test runs, so one test's custody cannot answer for another's
        # database when the filesystem reuses an inode.
        while True:
            for line in self.owner_processes():
                try:
                    os.kill(int(line.split()[0]), signal.SIGKILL)
                except ProcessLookupError:
                    pass
            _, _, _, record, _ = self.election_paths()
            if self.election_held() and record.exists():
                raw = record.read_bytes()
                if len(raw) == 144:
                    incumbent = struct.unpack_from('=i', raw, 32)[0]
                    try:
                        os.kill(incumbent, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            if not self.election_held():
                break
            time.sleep(.05)
        self.assertFalse(self.election_held(), 'the election lock stayed held after cleanup')
        _, key, _, record, socket_path = self.election_paths()
        for path in (record, socket_path, self.ipc_directory() / f'{key}.log',
                     *self.ipc_directory().glob(f'{key}.drain-*')):
            if path.is_dir():
                path.rmdir()
            elif path.exists():
                path.unlink()
        for child in self.children:
            if child.poll() is None:
                child.kill()
            if child.stdin and not child.stdin.closed:
                child.stdin.close()
            child.wait()
            child.stdout.close()
            child.stderr.close()

    def spawn(self, *args, env=None):
        child = subprocess.Popen([str(EXE), *map(str, args)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 env=dict(os.environ, **env) if env else None)
        self.children.append(child)
        child.lines = queue.Queue()
        child.output = []

        def read():
            for line in child.stdout:
                child.output.append(line)
                child.lines.put(line.rstrip('\n'))
            child.lines.put(None)

        child.stdout_reader = threading.Thread(target=read, daemon=True)
        child.stdout_reader.start()
        return child

    def line(self, child, expected):
        while True:
            value = child.lines.get()
            if value is None:
                self.fail(self.child_failure(child, f'expected first line {expected!r}, got EOF'))
            if value == expected:
                return

    def next_line(self, child):
        value = child.lines.get()
        if value is None:
            self.fail(self.child_failure(child, 'expected a line, got EOF'))
        return value

    def child_failure(self, child, reason):
        stderr = bytearray()
        descriptor = child.stderr.fileno()
        while select.select([descriptor], [], [], 0)[0]:
            try:
                chunk = os.read(descriptor, 65536)
            except OSError:
                break
            if not chunk:
                break
            stderr.extend(chunk)
        attempts = sorted(self.home.glob(self.db.name + '.attempt-*'))
        attempt_state = []
        for directory in attempts:
            files = []
            if directory.is_dir():
                for path in sorted(directory.rglob('*')):
                    if path.is_file():
                        stat = path.stat()
                        files.append(f'{path.relative_to(directory)}:{stat.st_mode & 0o777:o}:{stat.st_size}')
            attempt_state.append(f'{directory} files={files}')
        saved = ROOT / '.scratch' / 'shared-instance-failures' / f'startup-{os.getpid()}-{child.pid}'
        saved.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self.home, saved, dirs_exist_ok=True)
        return (f'{reason}; child_pid={child.pid}; '
                f'child_returncode={child.returncode}; child_args={child.args!r}; '
                f'child_stderr={stderr.decode(errors="replace")!r}; '
                f'attempts={attempt_state}; owner={self.owner_state()}; preserved={saved}; '
                f'output={"".join(child.output)!r}')

    def owner_state(self):
        lines = ['owner processes: ' + ' | '.join(self.owner_processes())]
        directory, key, lock, record, socket_path = self.election_paths()
        lines.append(f'election {key} lock={lock.exists()} record={record.exists()} '
                     f'socket={socket_path.exists()} held={self.election_held()}')
        log = directory / f'{key}.log'
        if log.exists():
            lines.append('owner log: ' + log.read_text(errors='replace'))
        return '\n'.join(lines)

    def wait_run(self, child):
        child.stdin.close()
        child.wait()
        child.stdout_reader.join()
        if child.returncode != 0:
            self.fail(self.child_failure(child,
                f'expected exit status 0, got {child.returncode}'))
        return ''.join(child.output)

    def command(self, *args):
        return subprocess.run([str(EXE), *map(str, args)], capture_output=True, text=True)

    def begin(self, label, session=None, mode='admit', payload='hello\n', cwd=None,
              program=None):
        directory = pathlib.Path(f'{self.db}.attempt-{label}')
        child = self.spawn(mode, self.db, session or label, directory, cwd or self.home,
                           payload, *(program or [sys.executable, self.fixture]))
        return directory, child

    def native(self, output):
        for line in output.splitlines():
            if line.startswith('{'):
                return json.loads(line)
        self.fail('no native summary in ' + output)

    def owner_processes(self):
        result = subprocess.run(['ps', '-axo', 'pid=,ppid=,command='], capture_output=True,
                                text=True)
        return [line for line in result.stdout.splitlines()
                if '--instance-owner' in line and str(self.home) in line]

    def owner_pid(self):
        owners = self.owner_processes()
        self.assertEqual(len(owners), 1, owners)
        return int(owners[0].split()[0])

    def inotify_instances(self, pid):
        """Returns the process's open inotify instance descriptors."""
        descriptors = []
        try:
            entries = list(pathlib.Path(f'/proc/{pid}/fd').iterdir())
        except (FileNotFoundError, ProcessLookupError):
            return None
        for entry in entries:
            try:
                if os.readlink(entry) == 'anon_inode:inotify':
                    descriptors.append(entry.name)
            except OSError:
                pass
        return descriptors

    def inotify_watches(self, pid):
        count = 0
        for descriptor in self.inotify_instances(pid) or []:
            try:
                info = pathlib.Path(f'/proc/{pid}/fdinfo/{descriptor}').read_text()
            except FileNotFoundError:
                continue
            count += sum(1 for line in info.splitlines() if line.startswith('inotify wd:'))
        return count

    def eventually(self, predicate, reason, timeout=10):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return
            time.sleep(.05)
        self.fail(reason + '; ' + self.owner_state())

    def compile_inotify_failure_shim(self):
        directory = pathlib.Path(tempfile.mkdtemp(prefix='b2-inotify-shim-'))
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        source = directory / 'fail-inotify-init.c'
        library = directory / 'fail-inotify-init.so'
        source.write_text('#include <errno.h>\n'
                          'int inotify_init1(int flags) { (void)flags; errno = EMFILE; return -1; }\n')
        compiled = subprocess.run([os.environ.get('CC', 'cc'), '-shared', '-fPIC', '-O1',
                                   str(source), '-o', str(library)],
                                  capture_output=True, text=True)
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        return library

    def write(self, directory, text):
        path = self.home / 'control.payload'
        path.write_text(text)
        result = self.command('control-write', directory, path)
        self.assertIn('control-write-complete', result.stdout, result.stderr)

    def hold(self, path, expected, child=None):
        while True:
            if path.exists() and expected in path.read_text(errors='replace'):
                return path.read_text(errors='replace')
            if child is not None and child.poll() is not None:
                self.fail(self.child_failure(child, f'{expected!r} never reached {path}'))
            time.sleep(.05)

    # -- checkpoint fixtures ----------------------------------------------

    def patch_checkpoint(self, directory, recompute=True, state=None, **overrides):
        """Takes the record the host wrote and changes exactly one binding, so a
        test presents a record whose only defect is the one under test."""
        path = directory / 'checkpoint'
        raw = path.read_bytes()
        header = self.CHECKPOINT_HEADER
        (magic, schema, reserved, incarnation, attempt, manifest, spool_device,
         spool_inode, offset, length, check, pid, first, second) = header.unpack_from(raw, 0)
        body = raw[header.size:]
        values = dict(schema=schema, attempt=attempt, incarnation=incarnation,
                      manifest=manifest, spool=(spool_device, spool_inode), offset=offset,
                      birth=(pid, first, second))
        for key, value in overrides.items():
            values[key] = value
        schema, attempt, incarnation = values['schema'], values['attempt'], values['incarnation']
        manifest, offset = values['manifest'], values['offset']
        spool_device, spool_inode = values['spool']
        pid, first, second = values['birth']
        if state is not None:
            body = state.encode()
            length = len(body)
        head = header.pack(magic, schema, reserved, incarnation, attempt, manifest,
                           spool_device, spool_inode, offset, length, 0, pid, first, second)
        digest = check
        if recompute:
            digest = 0xcbf29ce484222325
            for byte in head[:72] + head[80:] + body:
                digest ^= byte
                digest = (digest * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
        path.write_bytes(head[:72] + struct.pack('=Q', digest) + head[80:] + body)

    def replays_from_the_beginning(self, directory, child):
        """Kills the observer and asserts the recovery observer replays every frame."""
        child.kill()
        child.wait()
        marker = self.hold(directory / 'checkpoint-error',
                           'unusable observation checkpoint; replaying from the beginning')
        log = directory / 'observer.log'
        text = self.hold(log, 'echo:one')
        self.assertIn('"role": "native"', text,
                      'an unusable checkpoint must replay the stream rather than skip it')
        return marker.strip(), text

    # -- tests ------------------------------------------------------------

    def test_concurrent_attempts_share_one_owner_process(self):
        runs = [self.begin(f'a{index}', session=f's{index}', payload=f'hello-{index}\n')
                for index in range(3)]
        outputs = [self.wait_run(child) for _, child in runs]
        for index, output in enumerate(outputs):
            self.assertIn('admitted', output)
            self.assertIn(f'echo:hello-{index}', output)
            self.assertIn('native-done', output)
            self.assertIn('native-exit 0', output)
            self.assertIn('release-ok', output)
            self.assertIn('acknowledge-ok', output)
            self.assertIn('attempt-complete', output)
            for other in range(3):
                if other != index:
                    self.assertNotIn(f'echo:hello-{other}', output)
        summaries = [self.native(output) for output in outputs]
        parents = {summary['ppid'] for summary in summaries}
        self.assertEqual(len(parents), 1, summaries)
        self.assertNotIn(os.getpid(), parents)
        owners = self.owner_processes()
        self.assertEqual(len(owners), 1, owners)
        owner_pid = int(owners[0].split()[0])
        self.assertEqual(parents, {owner_pid}, (owners, summaries))
        print('evidence owner', owners[0].strip())
        print('evidence natives', [summary['pid'] for summary in summaries])

    @unittest.skipUnless(sys.platform.startswith('linux'), 'inotify accounting requires /proc')
    def test_concurrent_sessions_share_one_inotify_instance(self):
        runs = [self.begin(f'watch{index}', session=f'watch{index}', payload='\n',
                           program=[sys.executable, str(self.survivor)])
                for index in range(4)]
        for directory, child in runs:
            self.line(child, 'admitted')
            self.hold(directory / 'stdout', 'tick:', child=child)
        owner = self.owner_pid()
        self.eventually(lambda: len(self.inotify_instances(owner) or []) == 1,
                        'the owner did not retain one shared inotify instance')
        watches = self.inotify_watches(owner)
        self.assertGreaterEqual(watches, len(runs),
                                'each live attempt must add its own watch')
        for directory, _ in runs:
            result = self.command('control-signal', directory, str(signal.SIGTERM))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for _, child in runs:
            self.assertIn('attempt-complete', self.wait_run(child))
        self.eventually(lambda: self.inotify_instances(owner) == [],
                        'the shared inotify instance stayed open after every attempt retired')
        print('evidence shared-inotify', len(runs), 'sessions', watches, 'watches')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'inotify accounting requires /proc')
    def test_inotify_instance_closes_and_is_reused_after_cleanup(self):
        _, first = self.begin('watch-once', payload='exit\n')
        self.assertIn('attempt-complete', self.wait_run(first))
        owner = self.owner_pid()
        self.eventually(lambda: self.inotify_instances(owner) == [],
                        'the owner kept its inotify instance after the attempt retired')
        directory, second = self.begin('watch-twice', payload='\n',
                                       program=[sys.executable, str(self.survivor)])
        self.line(second, 'admitted')
        self.hold(directory / 'stdout', 'tick:', child=second)
        self.eventually(lambda: len(self.inotify_instances(owner) or []) == 1,
                        'the replacement attempt did not create one inotify instance')
        self.assertEqual(self.inotify_watches(owner), 1)
        result = self.command('control-signal', directory, str(signal.SIGTERM))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('attempt-complete', self.wait_run(second))
        self.eventually(lambda: self.inotify_instances(owner) == [],
                        'the reused inotify instance stayed open after cleanup')
        print('evidence inotify reuse', 'closed-then-reopened')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'inotify interposition requires Linux')
    def test_keeper_refuses_startup_when_no_inotify_instance_is_available(self):
        shim = self.compile_inotify_failure_shim()
        preload = str(shim)
        if os.environ.get('LD_PRELOAD'):
            preload += ':' + os.environ['LD_PRELOAD']
        directory = pathlib.Path(f'{self.db}.attempt-watch-failure')
        child = self.spawn('admit', self.db, 'watch-failure', directory, self.home,
                           'one\n', sys.executable, self.fixture,
                           env={'LD_PRELOAD': preload})
        child.stdin.close()
        child.wait()
        stderr = child.stderr.read()
        self.assertNotEqual(child.returncode, 0, ''.join(child.output) + stderr)
        self.assertRegex(stderr.lower(), r'too many open files|emfile|error 24', stderr)
        self.assertFalse((directory / 'native.pid').exists(),
                         'a failed watch instance must not start a native child')
        self.assertEqual((directory / 'stdout').stat().st_size, 0)
        print('evidence inotify-failure refusal', stderr.strip().replace('\n', '|'))

    @unittest.skipUnless(sys.platform.startswith('linux'), 'inotify accounting requires /proc')
    def test_shared_watcher_closes_after_recovered_output(self):
        directory, child = self.begin('recovered-watch', mode='hold', payload='one\n')
        self.line(child, 'admitted')
        spool = directory / 'stdout'
        self.hold(spool, 'echo:one', child=child)
        native = self.native(spool.read_text(errors='replace'))
        child.kill()
        child.wait()
        log = directory / 'observer.log'
        self.hold(log, 'echo:one')
        self.write(directory, 'two\n')
        self.hold(log, 'echo:two')
        owner = self.owner_pid()
        self.assertGreaterEqual(len(self.inotify_instances(owner) or []), 1)
        self.write(directory, 'exit\n')
        self.hold(log, 'native-exit 0')
        completed = None

        def attach():
            nonlocal completed
            completed = self.command('attach-complete', self.db, directory)
            return completed.returncode == 0

        self.eventually(attach, 'the recovery observer did not release the attempt')
        self.assertIn('attempt-complete', completed.stdout)
        self.eventually(lambda: self.inotify_instances(owner) == [],
                        'the shared watcher stayed open after the recovered attempt retired')
        print('evidence recovered-watch native', native['pid'], 'later-output', 'echo:two',
              'retired', 'instance-closed')

    def test_second_owner_for_one_database_is_refused(self):
        directory, child = self.begin('a0')
        self.line(child, 'admitted')
        result = self.command('owner-try', self.db)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('owner-refused:', result.stdout)
        self.assertIn('busy', result.stdout.lower())
        self.assertEqual(len(self.owner_processes()), 1)
        print('evidence second-owner', result.stdout.strip())

    def test_ensure_owner_witness_starts_or_joins_the_same_owner(self):
        first = self.command('ensure-owner-witness', self.db)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertRegex(first.stdout.strip(), r'^[1-9][0-9]*:[1-9][0-9]*$')
        first_witness = first.stdout.strip()
        owners = self.owner_processes()
        self.assertEqual(len(owners), 1, owners)

        second = self.command('ensure-owner-witness', self.db)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout.strip(), first_witness)
        self.assertEqual(self.owner_processes(), owners)
        print('evidence ensure-owner-witness no-owner/existing-owner', first_witness)

    def test_owner_refuses_attempt_directory_outside_database_parent(self):
        outside_parent = self.home / 'outside'
        outside_parent.mkdir()
        directory = outside_parent / 'attempt'
        child = self.spawn('admit', self.db, 'outside-parent', directory, self.home,
                           'must-not-start\n', sys.executable, self.fixture)
        child.stdin.close()
        child.wait()
        stderr = child.stderr.read()
        self.assertNotEqual(child.returncode, 0, stderr)
        self.assertNotIn('tick:', ''.join(child.output))
        self.assertNotIn('echo:must-not-start', ''.join(child.output))
        print('evidence owner refused noncanonical attempt parent', stderr.strip())

    def test_owner_accept_keeps_ready_control_mapping_stable(self):
        directory, attempt = self.begin('owner-control-race', payload='exit\n')
        self.line(attempt, 'admitted')
        self.wait_run(attempt)
        self.assertEqual(len(self.owner_processes()), 1)
        count = 16
        barrier = threading.Barrier(count)

        def publish():
            barrier.wait()
            return self.spawn('publish', self.db, '0')

        with concurrent.futures.ThreadPoolExecutor(max_workers=count) as pool:
            controls = list(pool.map(lambda _: publish(), range(count)))
        for child in controls:
            self.line(child, 'published')
            self.wait_run(child)
        owners = self.owner_processes()
        self.assertEqual(len(owners), 1, owners)
        print('evidence owner-control-concurrency', count, 'requests', owners[0].strip())

    def test_hard_link_alias_converges_on_one_owner(self):
        directory, child = self.begin('base', payload='base\n')
        self.assertIn('echo:base', self.wait_run(child))
        owners = self.owner_processes()
        self.assertEqual(len(owners), 1, owners)
        link = self.home / 'alias.db'
        os.link(self.db, link)
        result = self.command('owner-try', link)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('owner-refused:', result.stdout)
        self.assertIn('busy', result.stdout.lower())
        aliased = pathlib.Path(f'{link}.attempt-alias')
        second = self.spawn('admit', link, 'alias-session', aliased, self.home,
                            'alias\n', sys.executable, self.fixture)
        alias_output = self.wait_run(second)
        self.assertIn('echo:alias', alias_output)
        summary = self.native(alias_output)
        self.assertEqual(summary['ppid'], int(owners[0].split()[0]), (summary, owners))
        print('evidence alias-election', result.stdout.strip())
        print('evidence alias-native', summary['pid'], 'owner', summary['ppid'])

    def test_election_directory_binds_the_physical_database(self):
        directory, child = self.begin('layout', payload='layout\n')
        self.assertIn('echo:layout', self.wait_run(child))
        ipc, key, lock, record, socket_path = self.election_paths()
        self.assertTrue(lock.exists())
        self.assertTrue(socket_path.exists())
        self.assertTrue(record.exists())
        mode = ipc.stat().st_mode & 0o777
        self.assertEqual(mode, 0o700, oct(mode))
        self.assertEqual(ipc.stat().st_uid, os.geteuid())
        token, epoch, device, inode, pid, _ = struct.unpack_from('=QQQQii', record.read_bytes(), 0)
        info = os.stat(self.db)
        self.assertEqual(device, info.st_dev)
        self.assertEqual(inode, info.st_ino)
        self.assertGreaterEqual(epoch, 1)
        self.assertGreater(token, 0)
        self.assertEqual(record.read_bytes()[40:].split(b'\0')[0].decode(), str(socket_path))
        print('evidence election', str(ipc), key, 'epoch', epoch, 'pid', pid)

    def test_observer_loss_keeps_native_work_and_retained_output(self):
        directory, child = self.begin('held', mode='hold', payload='one\n')
        self.line(child, 'admitted')
        spool = directory / 'stdout'
        self.hold(spool, 'echo:one', child=child)
        summary = self.native(spool.read_text(errors='replace'))
        child.kill()
        child.wait()
        alive = os.kill(summary['pid'], 0) is None
        self.assertTrue(alive, 'the native child ended with its observer')
        log = directory / 'observer.log'
        text = self.hold(log, 'echo:one')
        self.assertIn('"role": "native"', text)
        self.write(directory, 'two\n')
        self.hold(log, 'echo:two')
        self.write(directory, 'exit\n')
        self.hold(log, 'native-exit 0')
        print('evidence native-pid', summary['pid'], 'survived-observer-kill', alive)
        print('evidence recovery-log', text.replace('\n', '|'))

    def test_acknowledged_attempt_waits_for_recovery_child(self):
        directory = pathlib.Path(f'{self.db}.attempt-recovery-child')
        recovery = self.home / 'delayed-recovery.sh'
        started = self.home / 'recovery-started'
        first_ready = self.home / 'recovery-first-ready'
        second_ready = self.home / 'recovery-second-ready'
        release_first = self.home / 'recovery-release-first'
        release_second = self.home / 'recovery-release-second'
        finished = self.home / 'recovery-finished'
        recovery.write_text(
            '#!/bin/sh\n'
            f'echo started >> {shlex.quote(str(started))}\n'
            f'count=$(wc -l < {shlex.quote(str(started))})\n'
            f'if [ "$count" -eq 1 ]; then touch {shlex.quote(str(first_ready))}; while [ ! -e {shlex.quote(str(release_first))} ]; do sleep .05; done; '
            f'else touch {shlex.quote(str(second_ready))}; while [ ! -e {shlex.quote(str(release_second))} ]; do sleep .05; done; fi\n'
            f'{shlex.quote(str(EXE))} recover-retained {shlex.quote(str(self.db))} {shlex.quote(str(directory))}\n'
            'status=$?\n'
            f'echo "$status" >> {shlex.quote(str(finished))}\n'
            'exit "$status"\n')
        recovery.chmod(0o700)
        child = self.spawn('admit-recovery', self.db, 'recovery-child', directory,
                           self.home, 'hello\n', recovery, sys.executable, self.fixture)
        self.line(child, 'admitted')
        child.kill()
        child.wait()
        self.hold(started, '')
        observer = self.spawn('attach', self.db, directory)
        self.line(observer, 'attached')
        observer.kill()
        observer.wait()
        self.hold(started, 'started\nstarted')
        self.hold(first_ready, '')
        self.hold(second_ready, '')
        self.write(directory, 'exit\n')
        self.hold(directory / 'stdout', 'native-done')
        completed = self.command('attach-complete', self.db, directory)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn('acknowledge-ok', completed.stdout)
        self.assertFalse(finished.exists(), 'the delayed recovery child should still be running')
        raw_manifest = (directory / 'manifest').read_bytes()
        manifest_count = 8 if raw_manifest[:8] == b'BATONRP2' else 6
        manifest_format = '=8s' + str(manifest_count) + 'QII'
        manifest_lengths = struct.unpack_from(manifest_format, raw_manifest)[1:1 + manifest_count]
        cursor = struct.calcsize(manifest_format)
        fields = []
        for length in manifest_lengths[:6]:
            fields.append(raw_manifest[cursor:cursor + length])
            cursor += length
        recovery_socket = pathlib.Path(fields[5].decode())
        if not recovery_socket.exists():
            saved = ROOT / '.scratch' / 'shared-instance-failures' / f'recovery-child-{os.getpid()}'
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(self.home, saved, dirs_exist_ok=True)
            trace = (directory / 'recovery-pending.log').read_text(errors='replace') if (directory / 'recovery-pending.log').exists() else ''
            self.fail(f'acknowledgment removed the control socket while recovery children ran; '
                      f'trace={trace!r}; owner={self.owner_state()}; preserved={saved}')
        release_first.touch()
        while not finished.exists() or len(finished.read_text().splitlines()) < 1:
            time.sleep(.05)
        first_status = finished.read_text().splitlines()[:1]
        self.assertTrue(recovery_socket.exists(),
                        'the second recovery child must keep the acknowledged attempt retained')
        release_second.touch()
        while len(finished.read_text().splitlines()) < 2:
            time.sleep(.05)
        statuses = finished.read_text().splitlines()
        while recovery_socket.exists():
            time.sleep(.05)
        observer_log = (directory / 'observer.log').read_text(errors='replace') if (directory / 'observer.log').exists() else ''
        print('evidence recovery-child-retained', completed.stdout.replace('\n', '|'),
              'recovery-exits', statuses, 'observer-log', observer_log.replace('\n', '|'))

    def test_retired_capability_refuses_the_old_generation(self):
        directory, child = self.begin('cycle')
        output = self.wait_run(child)
        self.assertIn('retire-ok', output)
        self.assertIn('stale-write-failed:', output)
        self.assertNotIn('stale-write-ok', output)
        print('evidence retirement', output.replace('\n', '|'))

    def test_recovery_resumes_at_the_committed_checkpoint(self):
        directory, child = self.begin('partial', mode='partial', payload='one\n')
        self.line(child, 'admitted')
        self.line(child, 'echo:one')
        self.line(child, 'commit-ok')
        checkpoint = directory / 'checkpoint'
        self.hold(checkpoint, '', child=child)
        record = checkpoint.read_bytes()
        self.assertEqual(record[:8], b'BATONC03')
        self.assertIn(b'seen two frames', record)
        self.write(directory, 'two\n')
        self.hold(directory / 'stdout', 'echo:two', child=child)
        child.kill()
        child.wait()
        log = directory / 'observer.log'
        text = self.hold(log, 'restored:{"reducer":"seen two frames"}')
        self.assertNotIn('echo:one', text,
                         'the recovery observer replayed output the checkpoint already covered')
        self.write(directory, 'exit\n')
        self.hold(log, 'native-exit 0')
        print('evidence committed-checkpoint-bytes', len(record))
        print('evidence committed-recovery-log', text.replace('\n', '|'))

    def test_checkpoint_accepted_across_an_owner_restart(self):
        directory, child = self.begin('restart', mode='partial', payload='one\n')
        self.line(child, 'admitted')
        self.line(child, 'echo:one')
        self.line(child, 'commit-ok')
        _, _, _, record, _ = self.election_paths()
        token = struct.unpack_from('=Q', record.read_bytes(), 0)[0]
        self.patch_checkpoint(directory, incarnation=token ^ 0xFFFFFFFFFFFFFFFF)
        child.kill()
        child.wait()
        log = directory / 'observer.log'
        text = self.hold(log, 'restored:{"reducer":"seen two frames"}')
        self.assertNotIn('echo:one', text,
                         'a checkpoint from the same custody must survive an owner restart')
        print('evidence restart-resume', text.replace('\n', '|'))

    def test_checkpoint_bindings_are_enforced(self):
        cases = [('schema', dict(schema=2)),
                 ('attempt', dict(attempt=12345)),
                 ('birth', dict(birth=(999999, 1, 2))),
                 ('manifest', dict(manifest=1)),
                 ('spool', dict(spool=(12345, 67890))),
                 ('offset', dict(offset=1 << 40))]
        for label, mutation in cases:
            directory, child = self.begin(f'bind-{label}', mode='partial', payload='one\n')
            self.line(child, 'admitted')
            self.line(child, 'echo:one')
            self.line(child, 'commit-ok')
            self.patch_checkpoint(directory, **mutation)
            marker, _ = self.replays_from_the_beginning(directory, child)
            print('evidence binding', label, 'refused:', marker)
        # A same-length corruption of the state bytes, with the record's own
        # checksum left as written, must also be refused.
        directory, child = self.begin('bind-state', mode='partial', payload='one\n')
        self.line(child, 'admitted')
        self.line(child, 'echo:one')
        self.line(child, 'commit-ok')
        record = (directory / 'checkpoint').read_bytes()
        inverted = bytes(byte ^ 0x01 for byte in record[self.CHECKPOINT_HEADER.size:])
        self.patch_checkpoint(directory, recompute=False, state=inverted.decode())
        marker, _ = self.replays_from_the_beginning(directory, child)
        print('evidence binding', 'state-corruption', 'refused:', marker)

    def test_crash_between_read_and_commit_reports_the_frame_again(self):
        directory, child = self.begin('uncommitted', mode='partial-uncommitted',
                                      payload='one\n')
        self.line(child, 'admitted')
        self.line(child, 'echo:one')
        self.line(child, 'commit-skipped')
        self.assertFalse((directory / 'checkpoint').exists(),
                         'a bare read must not create a durable checkpoint')
        child.kill()
        child.wait()
        log = directory / 'observer.log'
        text = self.hold(log, 'echo:one')
        self.assertIn('restored:', text)
        self.assertIn('"role": "native"', text,
                      'recovery must replay from the beginning when nothing was committed')
        print('evidence uncommitted-recovery-log', text.replace('\n', '|'))

    def test_torn_checkpoint_recovers_and_preserves_output(self):
        directory, child = self.begin('torn', mode='partial', payload='one\n')
        self.line(child, 'admitted')
        self.line(child, 'echo:one')
        self.line(child, 'commit-ok')
        (directory / 'checkpoint').write_bytes(b'\x00torn-checkpoint')
        marker, text = self.replays_from_the_beginning(directory, child)
        print('evidence torn-checkpoint', marker)
        print('evidence torn-recovery-log', text.replace('\n', '|'))

    def test_repeated_admission_starts_no_second_native(self):
        directory, first = self.begin('repeat', mode='hold', payload='one\n')
        self.line(first, 'admitted')
        spool = directory / 'stdout'
        self.hold(spool, 'echo:one')
        repeated, second = self.begin('repeat', mode='hold', payload='one\n')
        second.stdin.close()
        second.wait()
        self.assertNotEqual(second.returncode, 0,
                            'a repeated admission while an observer holds the attempt is refused')
        self.assertEqual(spool.read_text(errors='replace').count('"role": "native"'), 1,
                         'a repeated admission must not start a second native child')
        first.kill()
        first.wait()
        log = directory / 'observer.log'
        text = self.hold(log, 'echo:one')
        self.assertIn('"role": "native"', text,
                      'the admitted attempt kept its custody and its stream across the repeat')
        self.assertEqual(spool.read_text(errors='replace').count('"role": "native"'), 1,
                         'the recovery observer must join the one existing native child')
        print('evidence repeated-admission second-exit', second.returncode)
        print('evidence repeated-admission recovery', text.replace('\n', '|'))

    def test_conflicting_reuse_of_one_attempt_is_refused(self):
        other = self.home / 'other-cwd'
        other.mkdir()
        directory, child = self.begin('conflict', mode='hold', payload='one\n')
        self.line(child, 'admitted')
        self.hold(directory / 'stdout', 'echo:one')
        repeated, second = self.begin('conflict', mode='hold', payload='one\n', cwd=other)
        second.stdin.close()
        second.wait()
        self.assertNotEqual(second.returncode, 0,
                            'different work in the same attempt directory must be refused')
        self.assertIn('File exists', second.stderr.read())
        # A refusal must never remove the custody that already exists.
        for name in ('manifest', 'stdout', 'native.birth', 'native.pid'):
            self.assertTrue((directory / name).exists(),
                            f'the refusal removed {name} from the existing attempt')
        self.assertEqual((directory / 'stdout').read_text(errors='replace').count('"role": "native"'), 1)
        print('evidence conflicting-reuse refused with custody preserved')
        child.kill()
        child.wait()

    def begin_file(self, label, artifact, session=None, name='prompt.txt', program=None):
        directory = pathlib.Path(f'{self.db}.attempt-{label}')
        args = program or [sys.executable, str(self.muse_fixture),
                           '--prompt-file', str(directory / name), '--session-id', label]
        child = self.spawn('admit-file', self.db, session or label, directory, self.home,
                           artifact, *args)
        return directory, child

    def test_prepared_file_admission_delivers_exact_bytes(self):
        artifact = 'the admitted prompt bytes\nwith a second line\n'
        directory, child = self.begin_file('muse', artifact)
        output = self.wait_run(child)
        summary = self.native(output)
        self.assertEqual(summary['prompt_bytes'], len(artifact))
        self.assertEqual(summary['prompt_sha256'], hashlib.sha256(artifact.encode()).hexdigest())
        self.assertEqual(summary['prompt_mode'], '0o400')
        self.assertIn('stdin_state:eof', output)
        self.assertEqual(output.count('terminal'), 1)
        self.assertEqual(output.count('progress:'), 3)
        record = (directory / 'manifest').read_bytes()
        self.assertEqual(record[:8], b'BATONRP2')
        self.assertIn(b'prompt.txt', record)
        print('evidence prepared-file', summary['prompt_sha256'], summary['prompt_mode'])

    def test_prepared_file_name_is_safely_refused(self):
        for name in ('../escape', '/absolute', '.', 'a/b', '..'):
            directory = pathlib.Path(f'{self.db}.attempt-{abs(hash(name))}')
            child = self.spawn('admit-file', self.db, 'bad', directory, self.home,
                               'bytes\n', name, sys.executable, str(self.muse_fixture),
                               '--prompt-file', str(directory / 'x'))
            child.stdin.close()
            child.wait()
            self.assertNotEqual(child.returncode, 0, name)
            self.assertTrue(str(child.stderr.read()).strip(), name)
            self.assertFalse((self.home / 'escape').exists(), name)
            print('evidence artifact-name refused', name)

    def test_prepared_file_identity_is_the_bytes(self):
        artifact = 'same bytes\n'
        directory, first = self.begin_file('same', artifact)
        self.line(first, 'admitted')
        repeated, second = self.begin_file('same', artifact)
        second.stdin.close()
        second.wait()
        self.assertNotEqual(second.returncode, 0,
                            'a repeat while an observer holds the attempt is refused, not duplicated')
        self.hold(directory / 'stdout', '"role": "native"')
        self.assertEqual((directory / 'stdout').read_text(errors='replace').count('"role": "native"'), 1)
        first.kill()
        first.wait()
        differing, third = self.begin_file('same', 'different bytes\n')
        third.stdin.close()
        third.wait()
        self.assertNotEqual(third.returncode, 0,
                            'different artifact bytes in the same attempt are conflicting reuse')
        self.assertIn('File exists', third.stderr.read())
        print('evidence prepared-file identity enforced')

    # -- committed-change subscription -------------------------------------

    def subscription_line(self, child, prefix):
        """Reads one subscription line and returns its JSON payload."""
        value = child.lines.get()
        self.assertIsNotNone(value, ''.join(child.output))
        self.assertTrue(value.startswith(prefix), value)
        return json.loads(value[len(prefix):])

    def test_committed_change_cursor_rejects_a_previous_database_incarnation(self):
        first = self.spawn('subscribe', self.db, '0', '0')
        original = self.subscription_line(first, 'ready:')
        self.command('publish', self.db, '22')
        self.assertEqual(self.subscription_line(first, 'notice:')['cursor'], 22)
        directory, key, _, _, _ = self.election_paths()
        retained = (directory / f'{key}.cursor').read_bytes()
        stopped = self.command('shutdown', self.db)
        self.assertIn('shutdown-ok', stopped.stdout, stopped.stderr)
        first.wait()
        self.assertEqual(first.returncode, errno.EPIPE, ''.join(first.output))

        # Retain both database files so their inodes cannot alias. Moving the
        # earlier cursor record under the new key reproduces the retained state
        # that an allocator's inode reuse leaves behind.
        self.db = self.home / 'replacement.db'
        self.db.touch()
        directory, key, _, _, _ = self.election_paths()
        (directory / f'{key}.cursor').write_bytes(retained)
        second = self.spawn('subscribe', self.db, '0', '0')
        replacement = self.subscription_line(second, 'ready:')
        self.assertTrue(replacement['gap'], replacement)
        self.assertEqual(replacement['cursor'], 0, replacement)
        self.command('publish', self.db, '1')
        self.assertEqual(self.subscription_line(second, 'notice:')['cursor'], 1)
        print('evidence database-incarnation cursor', original, replacement)

    def test_committed_change_cursor_recovers_from_unqualified_records(self):
        for retained in ('22\n', 'BATONCUR1 0 22\n'):
            with self.subTest(retained=retained):
                directory, key, _, _, _ = self.election_paths()
                (directory / f'{key}.cursor').write_text(retained)
                child = self.spawn('subscribe', self.db, '0', '0')
                ready = self.subscription_line(child, 'ready:')
                self.assertTrue(ready['gap'], ready)
                self.assertEqual(ready['cursor'], 0, ready)
                self.command('publish', self.db, '1')
                self.assertEqual(self.subscription_line(child, 'notice:')['cursor'], 1)
                stopped = self.command('shutdown', self.db)
                self.assertIn('shutdown-ok', stopped.stdout, stopped.stderr)
                child.wait()
                self.assertEqual(child.returncode, errno.EPIPE, ''.join(child.output))
                print('evidence unqualified cursor recovery', retained.strip(), ready)

    def test_committed_change_subscription_fans_out_and_survives_owner_loss(self):
        first = self.spawn('subscribe', self.db, '0', '0')
        ready = self.subscription_line(first, 'ready:')
        # An unknown incarnation cannot be served continuously, so the first
        # subscription takes a snapshot at the cursor the owner recorded. The
        # Instance protocol accepts application-supplied committed cursors.
        self.assertTrue(ready['gap'], ready)
        baseline = ready['cursor']
        self.command('publish', self.db, str(baseline + 1))
        notice = self.subscription_line(first, 'notice:')
        self.assertEqual((notice['kind'], notice['cursor']), ('commit', baseline + 1), notice)
        self.command('publish', self.db, str(baseline + 2))
        self.assertEqual(self.subscription_line(first, 'notice:')['cursor'], baseline + 2)
        # A repeated cursor changes nothing.
        self.command('publish', self.db, str(baseline + 2))
        # A subscription of the incumbent incarnation with a consumed cursor
        # resumes without a snapshot.
        second = self.spawn('subscribe', self.db, str(baseline + 2), str(ready['generation']))
        resuming = self.subscription_line(second, 'ready:')
        self.assertFalse(resuming['gap'], resuming)
        self.assertEqual(resuming['cursor'], baseline + 2, resuming)
        self.command('publish', self.db, str(baseline + 3))
        self.assertEqual(self.subscription_line(second, 'notice:')['cursor'], baseline + 3)
        # The next ordered notice is the barrier for the repeated-cursor publication.
        self.assertEqual(self.subscription_line(first, 'notice:')['cursor'], baseline + 3)
        # A delayed publication from an earlier writer preserves the high-water.
        self.command('publish', self.db, str(baseline + 1))
        current = self.spawn('subscribe', self.db, str(baseline + 3), str(ready['generation']))
        unchanged = self.subscription_line(current, 'ready:')
        self.assertFalse(unchanged['gap'], unchanged)
        self.assertEqual(unchanged['cursor'], baseline + 3, unchanged)
        self.command('publish', self.db, str(baseline + 4))
        for subscriber in (first, second, current):
            notice = self.subscription_line(subscriber, 'notice:')
            self.assertEqual((notice['kind'], notice['cursor']), ('commit', baseline + 4), notice)
        # A qualified database birth preserves the cursor across owner loss.
        # An unknown birth uses the replacement generation's snapshot gap.
        directory, key, _, _, _ = self.election_paths()
        retained = (directory / f'{key}.cursor').read_text().split()
        qualified_birth = len(retained) == 1 or int(retained[1]) != 0
        owners = self.owner_processes()
        self.assertEqual(len(owners), 1, owners)
        os.kill(int(owners[0].split()[0]), signal.SIGKILL)
        third = self.spawn('subscribe', self.db, str(baseline + 4), str(ready['generation']))
        replaced = self.subscription_line(third, 'ready:')
        self.assertTrue(replaced['gap'], replaced)
        self.assertEqual(replaced['cursor'], baseline + 4 if qualified_birth else 0, replaced)
        self.command('publish', self.db, str(baseline + 5))
        self.assertEqual(self.subscription_line(third, 'notice:')['cursor'], baseline + 5)
        print('evidence subscription ready', ready, 'resuming', resuming,
              'delayed publication', unchanged, 'replaced', replaced)

    def waiting_at_a_dying_owner(self, *args):
        """Runs a command whose connection the owner accepts and never answers."""
        socket_path = str(self.election_paths()[4])

        def connections():
            return sum(line.endswith(' ' + socket_path)
                       for line in pathlib.Path('/proc/net/unix').read_text().splitlines())

        owner = self.owner_pid()
        os.kill(owner, signal.SIGSTOP)
        served = connections()
        waiting = self.spawn(*args)
        while connections() == served:
            self.assertIsNone(waiting.poll(), ''.join(waiting.output))
            time.sleep(.02)
        os.kill(owner, signal.SIGKILL)
        return owner, waiting

    @unittest.skipUnless(sys.platform.startswith('linux'), 'the waiting connection is read from /proc')
    def test_a_subscription_at_an_owner_that_dies_is_served_by_its_successor(self):
        first = self.spawn('subscribe', self.db, '0', '0')
        self.subscription_line(first, 'ready:')
        owner, waiting = self.waiting_at_a_dying_owner('subscribe', self.db, '0', '0')
        self.assertTrue(self.subscription_line(waiting, 'ready:')['gap'])
        self.assertNotEqual(self.owner_pid(), owner)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'the waiting connection is read from /proc')
    def test_a_shutdown_request_at_an_owner_that_dies_finds_it_gone(self):
        first = self.spawn('subscribe', self.db, '0', '0')
        self.subscription_line(first, 'ready:')
        _, waiting = self.waiting_at_a_dying_owner('drain', self.db)
        waiting.wait()
        self.assertEqual(waiting.returncode, 0, waiting.stderr.read())

    def test_legacy_keeper_replies_ready_before_initial_output_and_exit(self):
        probe = self.home / 'legacy-ready'
        compiled = subprocess.run([
            os.environ.get('CC', 'clang'), '-O1', '-pthread',
            '-I' + str(ROOT / 'bend2/src/host'),
            '-DBATON2_PROCESS_SOURCE=' + json.dumps(str(ROOT / '.scratch/bend2/process-test.c')),
            str(ROOT / 'bend2/test/legacy-ready.c'),
            '-lsqlite3', '-lm', '-o', str(probe),
        ], capture_output=True, text=True)
        self.assertEqual(compiled.returncode, 0, compiled.stderr)
        attempt = self.home / 'legacy-ready-attempt'
        result = subprocess.run([str(probe), str(attempt)], capture_output=True, text=True)
        print('evidence legacy-ready', result.stdout.strip())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        observed = json.loads(result.stdout)
        self.assertEqual((observed['firstFrame'], observed['firstSerial']), (4, 1))
        self.assertEqual((observed['nativeExit'], observed['keeperExit']), (0, 0))
        self.assertTrue(observed['released'])
        self.assertTrue(observed['acknowledged'])

    def test_owned_adoption_controls_the_surviving_legacy_keeper(self):
        directory = pathlib.Path(f'{self.db}.attempt-legacy')
        original = self.spawn('legacy-hold', self.db, directory, self.home,
                              'before adoption\n', sys.executable, self.fixture)
        self.line(original, 'admitted')
        spool = directory / 'stdout'
        retained = self.hold(spool, 'echo:before adoption', child=original)
        native = self.native(retained)
        manifest = (directory / 'manifest').read_bytes()
        original.kill()
        original.wait()
        self.hold(directory / 'observer.log', '')
        self.assertIsNone(os.kill(native['pid'], 0))

        adopted = self.spawn('attach-owned-close', self.db, directory)
        self.line(adopted, 'attached')
        output = self.wait_run(adopted)
        self.assertEqual(self.native(output), native)
        self.assertIn('echo:before adoption', output)
        self.assertIn('echo:continued', output)
        self.assertIn('native-done', output)
        self.assertIn('native-exit 0', output)
        self.assertIn('release-ok', output)
        self.assertIn('acknowledge-ok', output)
        self.assertIn('retire-ok', output)
        self.assertEqual((directory / 'manifest').read_bytes(), manifest)
        self.assertFalse(spool.exists())
        self.assertTrue((directory / 'acknowledged').exists())
        owners = self.owner_processes()
        self.assertEqual(len(owners), 1, owners)
        self.assertNotEqual(native['ppid'], int(owners[0].split()[0]))

        _, continued = self.begin('after-legacy', payload='later work\n')
        self.assertIn('echo:later work', self.wait_run(continued))
        print('evidence legacy-adoption', native, output.replace('\n', '|'))

    def test_adoption_refuses_a_directory_without_custody(self):
        """The request-level ENOENT adoption path adopts real custody only: a
        directory that holds no attempt gets no child and no new custody."""
        directory = self.home / 'no-attempt'
        directory.mkdir()
        result = self.command('attach-owned', self.db, directory)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(list(directory.iterdir()), [],
                         'adoption wrote custody into a directory that holds no attempt')
        self.assertIn('instance_attach_owned', result.stderr + result.stdout)
        print('evidence adoption-refusal', (result.stderr + result.stdout).strip().replace('\n', '|'))

    def test_recovery_after_owner_death_restores_the_committed_state(self):
        """Owner death with a surviving native child: a replacement owner is
        elected, the guard-holding caller adopts the same child through its own
        custody, and the reducer state the previous observer committed is
        restored at its offset, so the adopted reader resumes after the frames
        that checkpoint covered and reports no duplicate child."""
        directory = pathlib.Path(f'{self.db}.attempt-death')
        child = self.spawn('partial', self.db, 'death', directory, self.home, 'one\n',
                           sys.executable, self.survivor)
        self.line(child, 'admitted')
        self.line(child, 'commit-ok')
        summary = self.native(''.join(child.output))
        owners = self.owner_processes()
        self.assertEqual(len(owners), 1, owners)
        os.kill(int(owners[0].split()[0]), signal.SIGKILL)
        child.kill()
        child.wait()
        adopter = self.spawn('attach-owned', self.db, directory)
        self.line(adopter, 'attached')
        restored = self.subscription_line(adopter, 'restored:')
        self.assertEqual(restored, {'reducer': 'seen two frames'}, restored)
        # The restored offset stops after the frames the checkpoint covered, so
        # the adopted reader reports the next tick and not the covered rows.
        self.line(adopter, 'tick:1')
        self.assertNotIn('"role": "native"', ''.join(adopter.output),
                         'the adopted reader replayed the frame the checkpoint covered')
        os.kill(summary['pid'], 0)
        spool = (directory / 'stdout').read_text(errors='replace')
        self.assertEqual(spool.count('"role": "native"'), 1, 'adoption duplicated the native child')
        print('evidence owner-death restore', restored, 'native', summary['pid'])

    def test_managed_recovery_attaches_live_child_after_owner_restart(self):
        directory = self.home / 'managed-owner-recovery'
        old_witness = self.command('ensure-owner-witness', self.db).stdout.strip()
        self.assertRegex(old_witness, r'^\d+:\d+$')
        bootstrap = json.dumps({
            'schema': 'baton2-managed-context-bootstrap-v1',
            'ownerWitness': old_witness,
            'query': 'managed-owner-recovery-fixture',
        }, sort_keys=True, separators=(',', ':'))
        decision = json.dumps({
            'schema': 'baton2-start-granted-fixture-v1',
            'query': 'managed-owner-recovery-fixture',
        }, sort_keys=True, separators=(',', ':'))
        original = self.spawn('prepare', self.db, 'managed-owner-recovery', directory,
                              self.home, '', sys.executable, self.survivor,
                              bootstrap, decision, 'hold-recovery', old_witness)
        ready_line = self.next_line(original)
        self.assertTrue(ready_line.startswith('prepare-ready:'), ready_line)
        ready = json.loads(ready_line[len('prepare-ready:'):])
        self.assertEqual(ready['state'], 'ready', ready)
        self.line(original, 'prepare-bootstrap:true')
        self.line(original, 'recovery-started')
        pid = int(self.hold(directory / 'native.pid', '', child=original).strip())
        old_birth = (directory / 'native.birth').read_bytes()
        owners = self.owner_processes()
        self.assertEqual(len(owners), 1, owners)
        old_owner = int(owners[0].split()[0])
        if sys.platform.startswith('linux'):
            self.assertEqual(len(self.inotify_instances(old_owner) or []), 1)
        ticks_before = (directory / 'stdout').read_text(errors='replace').count('tick:')

        original.send_signal(signal.SIGTERM)
        original.wait()
        old_owner_pid = owners[0].split()[0]
        os.kill(int(old_owner_pid), signal.SIGKILL)
        while any(row.split()[0] == old_owner_pid for row in self.owner_processes()):
            time.sleep(.05)
        self.assertNotIn(old_owner_pid, [row.split()[0] for row in self.owner_processes()])

        current_witness = self.command('ensure-owner-witness', self.db).stdout.strip()
        self.assertRegex(current_witness, r'^\d+:\d+$')
        self.assertNotEqual(current_witness, old_witness)
        nested = self.home / 'wrong-parent'
        nested.mkdir()
        misplaced = nested / 'managed-owner-recovery'
        shutil.copytree(directory, misplaced)
        refusal = self.command('recover-observation', self.db, misplaced,
                               bootstrap, old_witness, 'terminal')
        self.assertNotEqual(refusal.returncode, 0, refusal.stdout + refusal.stderr)
        self.assertIn('recovery-attach-failed:', refusal.stderr + refusal.stdout)
        self.assertEqual((directory / 'native.birth').read_bytes(), old_birth)
        recovered = self.spawn('recover-observation', self.db, directory,
                               bootstrap, old_witness, 'owner-loss')
        transition_line = self.next_line(recovered)
        self.assertTrue(transition_line.startswith('recovery-transition:'), transition_line)
        transition = json.loads(transition_line[len('recovery-transition:'):])
        self.assertEqual(transition['schema'], 'baton2-custody-transition-v1', transition)
        self.assertEqual(transition['oldOwnerWitness'], old_witness, transition)
        self.assertEqual(transition['currentOwnerWitness'], current_witness, transition)
        self.assertEqual(transition['custodyMode'], 'owner-rebound-monitor', transition)
        self.assertEqual(transition['observation'], 'live', transition)
        self.assertEqual(transition['historicalGuard'], 'not-carried', transition)
        state_line = self.next_line(recovered)
        self.assertTrue(state_line.startswith('recovery-host-state:'), state_line)
        state = json.loads(state_line[len('recovery-host-state:'):])
        self.assertEqual(state['state'], 'running', state)
        self.assertFalse(state['status_known'], state)
        self.assertEqual(state['native_pid'], pid, state)
        self.assertEqual(transition['nativePid'], pid, transition)
        self.assertEqual((directory / 'native.birth').read_bytes(), old_birth)
        replacement_owner = self.owner_pid()
        self.assertNotEqual(replacement_owner, int(old_owner_pid))
        self.eventually(lambda: len(self.inotify_instances(replacement_owner) or []) == 1,
                        'the recovered attempt did not reopen the replacement owner watcher')
        self.assertGreater(self.inotify_watches(replacement_owner), 0,
                           'the replacement owner watcher has no recovered spool watch')
        write_line = self.next_line(recovered)
        self.assertTrue(write_line.startswith('recovery-write-failed:'), write_line)
        self.assertRegex(write_line, r'^recovery-write-failed:1:')
        native_line = self.next_line(recovered)
        self.assertTrue(native_line.startswith('recovery-line:{'), native_line)
        self.assertEqual(json.loads(native_line[len('recovery-line:'):])['pid'], pid)
        self.assertEqual((directory / 'stdout').read_text(errors='replace').count('"role": "native"'),
                         1, 'recovery launched a second native process')
        self.eventually(
            lambda: (directory / 'stdout').read_text(errors='replace').count('tick:') > ticks_before,
            'the recovered attempt did not emit later output')

        rebound_owners = self.owner_processes()
        self.assertEqual(len(rebound_owners), 1, rebound_owners)
        os.kill(int(rebound_owners[0].split()[0]), signal.SIGKILL)
        while self.owner_processes():
            time.sleep(.05)
        self.assertEqual(self.owner_processes(), [])
        recovered.stdin.write('\n')
        recovered.stdin.flush()
        recovered.stdin.close()
        for operation_name in ('write', 'close', 'signal', 'release', 'acknowledge'):
            mutation_line = self.next_line(recovered)
            self.assertRegex(mutation_line,
                             rf'^recovery-{operation_name}-failed:1:', mutation_line)
        self.assertFalse((directory / 'released').exists())
        self.assertFalse((directory / 'acknowledged').exists())
        self.assertFalse((directory / 'status').exists())
        self.assertEqual((directory / 'native.birth').read_bytes(), old_birth)
        self.assertEqual((directory / 'stdout').read_text(errors='replace').count('"role": "native"'),
                         1, 'owner loss changed the native process or output identity')
        os.kill(pid, 0)
        recovered.wait()

        final_witness = self.command('ensure-owner-witness', self.db).stdout.strip()
        self.assertRegex(final_witness, r'^\d+:\d+$')
        self.assertNotEqual(final_witness, current_witness)
        terminal = self.spawn('recover-observation', self.db, directory,
                              bootstrap, old_witness, 'terminal')
        terminal_transition_line = self.next_line(terminal)
        self.assertTrue(terminal_transition_line.startswith('recovery-transition:'),
                        terminal_transition_line)
        terminal_state_line = self.next_line(terminal)
        self.assertTrue(terminal_state_line.startswith('recovery-host-state:'),
                        terminal_state_line)
        terminal_state = json.loads(terminal_state_line[len('recovery-host-state:'):])
        self.assertEqual(terminal_state['state'], 'running', terminal_state)
        self.assertEqual(terminal_state['native_pid'], pid, terminal_state)
        self.assertRegex(self.next_line(terminal), r'^recovery-write-failed:1:')
        terminal_native_line = self.next_line(terminal)
        self.assertTrue(terminal_native_line.startswith('recovery-line:{'), terminal_native_line)
        self.assertEqual(json.loads(terminal_native_line[len('recovery-line:'):])['pid'], pid)
        os.kill(pid, signal.SIGTERM)
        terminal.stdin.write('\n')
        terminal.stdin.flush()
        terminal.stdin.close()
        status_line = self.next_line(terminal)
        self.assertEqual(status_line,
                         'native-final-observation:unavailable: native exit status was not retained')
        unavailable_line = self.next_line(terminal)
        self.assertTrue(unavailable_line.startswith('recovery-host-state:'), unavailable_line)
        unavailable = json.loads(unavailable_line[len('recovery-host-state:'):])
        self.assertEqual(unavailable['state'], 'unavailable', unavailable)
        self.assertFalse(unavailable['status_known'], unavailable)
        terminal.wait()
        print('evidence managed owner recovery', old_witness, current_witness,
              final_witness, 'same-native-pid', pid,
              'mutation-refusals-after-owner-loss', 'live-to-unavailable')

    def test_shutdown_releases_the_database_for_a_new_owner(self):
        self.assertEqual(self.owner_processes(), [])
        absent = self.command('shutdown', self.db)
        self.assertEqual(absent.returncode, 0, absent.stderr)
        self.assertIn('shutdown-ok', absent.stdout)
        self.assertEqual(self.owner_processes(), [])
        directory, child = self.begin('a0')
        self.wait_run(child)
        self.assertEqual(len(self.owner_processes()), 1)
        result = self.command('shutdown', self.db)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('shutdown-ok', result.stdout)
        while self.owner_processes():
            time.sleep(.05)
        self.assertEqual(self.owner_processes(), [])
        absent = self.command('shutdown', self.db)
        self.assertEqual(absent.returncode, 0, absent.stderr)
        self.assertIn('shutdown-ok', absent.stdout)
        self.assertEqual(self.owner_processes(), [])
        directory, second = self.begin('b0', payload='again\n')
        output = self.wait_run(second)
        self.assertIn('echo:again', output)
        self.assertEqual(len(self.owner_processes()), 1)
        print('evidence after-shutdown', self.owner_processes()[0].strip())
        print('evidence new-attempt', output.replace('\n', '|'))

    def test_dormant_prepare_ready_start_and_cancel_are_bound(self):
        bootstrap = json.dumps({
            'schema': 'baton2-managed-context-bootstrap-v1',
            'query': 'query-lifecycle-fixture',
            'owner': 'owner-lifecycle-fixture',
            'cwd': str(self.home),
            'originAttempt': 'attempt-lifecycle-fixture',
        }, sort_keys=True, separators=(',', ':'))
        decision = json.dumps({
            'schema': 'baton2-start-granted-fixture-v1',
            'query': 'query-lifecycle-fixture',
            'owner': 'owner-lifecycle-fixture',
        }, sort_keys=True, separators=(',', ':'))
        directory = pathlib.Path(f'{self.db}.attempt-dormant')

        def prepare(action, binding=bootstrap, target=directory, database=None, session='dormant-session'):
            return self.spawn('prepare', database or self.db, session, target, self.home,
                              'seed\n', sys.executable, self.fixture, binding,
                              decision, action)

        first = prepare('only')
        output = self.wait_run(first)
        ready = self.subscription_line(first, 'prepare-ready:')
        self.assertEqual(ready['schema'], 'baton2-host-ready-v1', ready)
        self.assertEqual(ready['state'], 'ready', ready)
        self.assertTrue(ready['observer_ready'], ready)
        self.assertFalse(ready['spawn_latched'], ready)
        self.assertEqual(ready['native_pid'], 0, ready)
        self.assertEqual(ready['expectedBinding'], hashlib.sha256(bootstrap.encode()).hexdigest(), ready)
        self.assertGreater(ready['ownerIncarnation'], 0, ready)
        self.assertGreater(ready['ownerAttempt'], 0, ready)
        self.assertGreater(ready['guardInode'], 0, ready)
        self.assertIn('prepare-bootstrap:true', output)
        self.assertFalse((directory / 'launch').exists())
        self.assertFalse((directory / 'native.pid').exists())
        self.assertEqual((directory / 'stdout').stat().st_size, 0)
        print('evidence dormant-ready', ready['ownerIncarnation'], ready['ownerAttempt'],
              ready['expectedBinding'], 'native_pid=0')

        self.assertFalse((directory / 'launch').exists())

        start_db = self.home / 'start.db'
        start_db.touch()
        started_dir = pathlib.Path(f'{start_db}.attempt-dormant-start')
        started = prepare('double-start', target=started_dir, database=start_db, session='start-session')
        start_output = self.wait_run(started)
        self.assertIn('start-wrong-failed:', start_output)
        self.assertIn('start-first-ok', start_output)
        self.assertIn('start-second-ok', start_output)
        self.assertIn('start-changed-failed:', start_output)
        self.assertEqual(start_output.count('echo:seed'), 1, start_output)
        self.assertEqual((started_dir / 'stdout').read_text(errors='replace').count('"role": "native"'), 1)
        summary = self.native(start_output)
        owners = [line for line in self.owner_processes() if str(start_db) in line]
        self.assertEqual(len(owners), 1, owners)
        self.assertEqual(summary['ppid'], int(owners[0].split()[0]), (summary, owners))
        print('evidence dormant-start', summary['pid'], 'duplicate-retained', 'changed-refused')

        cancel_db = self.home / 'cancel.db'
        cancel_db.touch()
        cancelled_dir = pathlib.Path(f'{cancel_db}.attempt-dormant-cancel')
        cancelled = prepare('cancel', target=cancelled_dir, database=cancel_db, session='cancel-session')
        cancelled_ready = self.subscription_line(cancelled, 'prepare-ready:')
        self.subscription_line(cancelled, 'prepare-bootstrap:')
        cancelled_output = self.wait_run(cancelled)
        self.assertIn('cancel-ok', cancelled_output)
        self.assertIn('cancel-repeat-ok', cancelled_output)
        self.assertIn('cancel-changed-failed:', cancelled_output)
        self.assertIn('start-after-cancel-failed:', cancelled_output)
        self.assertFalse((cancelled_dir / 'launch').exists())
        self.assertFalse((cancelled_dir / 'native.pid').exists())
        print('evidence dormant-cancel', 'matching-repeat', 'changed-refused', 'start-refused')

    # -- owner drain (#1399) ------------------------------------------------

    def owner_status(self, database=None):
        result = self.command('owner-status', database or self.db)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_status_reports_absent_when_the_owner_exits_before_its_reply(self):
        # Account target v9 and the receive memory target v4 both observed an
        # idle owner's status connection reset after its drain acknowledgement.
        _, _, _, record, address = self.election_paths()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(address))
            listener.listen()
            info = self.db.stat()
            record.write_bytes(struct.pack('=QQQQii104s', 1, 1, info.st_dev,
                                           info.st_ino, os.getpid(), 0,
                                           str(address).encode()))
            child = self.spawn('owner-status', self.db)
            connection, _ = listener.accept()
            with connection:
                address.unlink()
                record.unlink()
            listener.close()
        output = self.wait_run(child)
        self.assertEqual(json.loads(output), {'state': 'absent'})

    def owner_incarnation(self):
        _, _, _, record, _ = self.election_paths()
        return struct.unpack_from('=QQ', record.read_bytes(), 0)

    def drain_marker(self, token=None, epoch=None):
        """The marker of one owner incarnation: owner-KEY.drain-TOKEN-EPOCH."""
        if token is None:
            token, epoch = self.owner_incarnation()
        info = os.stat(self.db)
        return self.ipc_directory() / f'owner-{info.st_dev:x}-{info.st_ino:x}.drain-{token}-{epoch}'

    def resume_owner(self, token=None, epoch=None, payload=b''):
        if token is None:
            token, epoch = self.owner_incarnation()
        _, _, _, record, _ = self.election_paths()
        address = record.read_bytes()[40:].split(b'\0')[0].decode()
        frame = struct.Struct('=IiQQQQQII')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.connect(address)
            connection.sendall(frame.pack(17, 0, token, epoch, 0, 0, len(payload), 0, 0)
                               + payload)
            received = bytearray()
            while len(received) < frame.size:
                part = connection.recv(frame.size - len(received))
                self.assertTrue(part, 'owner closed the resume reply')
                received.extend(part)
        return frame.unpack(received)

    def test_resume_reopens_admission_and_preserves_the_live_attempt(self):
        directory, first = self.begin('resume-held', mode='hold', payload='before\n')
        self.line(first, 'admitted')
        self.hold(directory / 'stdout', 'echo:before', child=first)
        owner = self.owner_status()
        birth = (directory / 'native.birth').read_bytes()
        token, epoch = self.owner_incarnation()
        foreign = self.drain_marker(token + 1, epoch)
        foreign.touch()
        drained = self.command('drain', self.db)
        self.assertEqual(drained.returncode, 0, drained.stderr)
        refused_directory, refused = self.begin('resume-refused')
        refused.wait()
        self.assertIn('ESHUTDOWN', refused.stderr.read())
        self.assertFalse(refused_directory.exists())

        reply = self.resume_owner()
        self.assertEqual((reply[0], reply[1]), (7, 0), reply)
        resumed = self.owner_status()
        self.assertEqual(resumed['state'], 'running', resumed)
        self.assertEqual((resumed['pid'], resumed['owner'], resumed['epoch']),
                         (owner['pid'], owner['owner'], owner['epoch']))
        self.assertFalse(self.drain_marker().exists())
        self.assertTrue(foreign.exists())
        self.assertEqual((directory / 'native.birth').read_bytes(), birth)
        self.write(directory, 'after-resume\n')
        self.hold(directory / 'stdout', 'echo:after-resume', child=first)

        _, second = self.begin('resume-new', payload='new\nexit\n')
        self.assertIn('echo:new', self.wait_run(second))
        self.assertEqual(self.owner_pid(), owner['pid'])
        self.write(directory, 'exit\n')
        self.hold(directory / 'stdout', 'native-done', child=first)
        self.assertIn('hold-released', self.wait_run(first))

    def test_resume_uses_the_current_owner_witness(self):
        directory, first = self.begin('resume-stale', mode='hold', payload='before\n')
        self.line(first, 'admitted')
        self.hold(directory / 'stdout', 'echo:before', child=first)
        self.assertEqual(self.command('drain', self.db).returncode, 0)
        token, epoch = self.owner_incarnation()
        reply = self.resume_owner(token + 1, epoch)
        self.assertEqual(reply[1], errno.ESTALE, reply)
        self.assertEqual(self.owner_status()['state'], 'draining')
        self.assertTrue(self.drain_marker().exists())
        self.write(directory, 'exit\n')
        self.hold(directory / 'stdout', 'native-done', child=first)
        self.assertIn('hold-released', self.wait_run(first))

    def test_resume_drives_the_deferred_input_sweep(self):
        directory, first = self.begin('resume-sweep', mode='hold', payload='before\n')
        self.line(first, 'admitted')
        self.hold(directory / 'stdout', 'echo:before', child=first)
        self.eventually(lambda: self.sweep_count() > 0, 'initial owner sweep did not run')
        before = self.sweep_count()
        self.assertEqual(self.command('drain', self.db).returncode, 0)
        reply = self.resume_owner()
        self.assertEqual(reply[1], 0, reply)
        self.eventually(lambda: self.sweep_count() > before, 'resume did not drive the sweep')
        self.write(directory, 'exit\n')
        self.hold(directory / 'stdout', 'native-done', child=first)
        self.assertIn('hold-released', self.wait_run(first))

    def executable_sha256(self):
        return hashlib.sha256(EXE.read_bytes()).hexdigest()

    def start_survivor(self, label, database=None):
        database = database or self.db
        directory = pathlib.Path(f'{database}.attempt-{label}')
        child = self.spawn('admit', database, label, directory, self.home, '\n',
                           sys.executable, self.survivor)
        self.line(child, 'admitted')
        self.hold(directory / 'stdout', 'tick:', child=child)
        return directory, child

    def end_attempt(self, directory, child):
        result = self.command('control-signal', directory, str(signal.SIGTERM))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('attempt-complete', self.wait_run(child))

    def test_owner_status_names_the_loaded_executable(self):
        self.assertEqual(self.owner_status(), {'state': 'absent'})
        directory, child = self.start_survivor('s0')
        status = self.owner_status()
        self.assertEqual(status['state'], 'running')
        self.assertEqual(status['pid'], self.owner_pid())
        self.assertEqual(status['attempts'], 1)
        self.assertTrue(status['drainGated'])
        self.assertEqual(os.path.realpath(status['executable']), os.path.realpath(EXE))
        self.assertEqual(status['sha256'], self.executable_sha256())
        self.end_attempt(directory, child)

    def test_drain_refuses_new_attempts_until_the_owner_exits(self):
        first_directory, first = self.start_survivor('g0')
        owner = self.owner_pid()
        other_root = pathlib.Path(tempfile.mkdtemp(prefix='b2-drain-other-')).resolve()
        self.addCleanup(shutil.rmtree, other_root, ignore_errors=True)
        other_db = other_root / 'other.db'
        other_db.touch()
        other_directory, other = self.start_survivor('o0', other_db)
        self.addCleanup(lambda: subprocess.run([str(EXE), 'shutdown', str(other_db)],
                                               capture_output=True, text=True))

        drained = self.command('drain', self.db)
        self.assertEqual(drained.returncode, 0, drained.stderr)
        report = json.loads(drained.stdout)
        self.assertEqual((report['state'], report['attempts'], report['pid']),
                         ('draining', 1, owner), report)
        self.assertEqual(self.owner_status()['state'], 'draining')
        # The request returned while the owner still lives.
        self.assertEqual(self.owner_pid(), owner)
        waiter = self.spawn('owner-wait', self.db)
        time.sleep(.5)
        self.assertIsNone(waiter.poll(), 'wait returned before the owner exited')

        refused_directory, refused = self.begin('g1')
        refused.wait()
        stderr = refused.stderr.read()
        self.assertNotEqual(refused.returncode, 0, stderr)
        self.assertIn('ESHUTDOWN', stderr)
        self.assertIn(f'owner pid {owner}', stderr)
        self.assertIn(os.path.realpath(EXE), stderr)
        self.assertFalse(refused_directory.exists(), 'the refused admission left its directory')
        self.assertEqual(self.owner_pid(), owner)
        self.assertEqual(self.owner_status()['attempts'], 1)
        # An attempt the owner already holds is not new custody: the client marker
        # does not stop its admission from reaching the owner, which answers for
        # itself (here another observer holds the attempt).
        reused = self.spawn('admit', self.db, 'g0', first_directory, self.home, '\n',
                            sys.executable, self.survivor)
        reused.wait()
        self.assertNotIn('ESHUTDOWN', reused.stderr.read())
        self.assertEqual(self.owner_status()['attempts'], 1)
        # Without the client marker the draining owner itself refuses.
        self.drain_marker().unlink()
        gated_directory, gated = self.begin('g3')
        gated.wait()
        gated_error = gated.stderr.read()
        self.assertNotEqual(gated.returncode, 0, gated_error)
        self.assertIn('ESHUTDOWN', gated_error)
        self.assertFalse(gated_directory.exists())
        self.assertEqual(self.owner_status()['attempts'], 1)

        # The attempt the owner already holds keeps running, and an independent
        # database keeps its own owner.
        before = (first_directory / 'stdout').read_text()
        self.eventually(lambda: (first_directory / 'stdout').read_text() != before,
                        'the held attempt stopped producing output during the drain')
        self.assertEqual(self.owner_status(other_db)['state'], 'running')

        self.end_attempt(first_directory, first)
        waiter.wait(timeout=20)
        waiter.stdout_reader.join()
        self.assertEqual(waiter.returncode, 0, ''.join(waiter.output))
        self.assertEqual(json.loads(''.join(waiter.output)), {'state': 'absent'})
        self.assertEqual(self.owner_status(), {'state': 'absent'})

        successor_directory, successor = self.start_survivor('g2')
        status = self.owner_status()
        self.assertEqual(status['state'], 'running')
        self.assertNotEqual(status['pid'], owner)
        self.assertEqual(os.path.realpath(status['executable']), os.path.realpath(EXE))
        self.assertEqual(status['sha256'], self.executable_sha256())
        self.end_attempt(successor_directory, successor)
        self.end_attempt(other_directory, other)

    def test_drain_of_an_idle_owner_exits_and_clears_the_marker(self):
        directory, child = self.begin('i0', payload='exit\n')
        self.assertIn('attempt-complete', self.wait_run(child))
        owner = self.owner_pid()
        marker = self.drain_marker()
        drained = self.command('drain', self.db)
        self.assertEqual(drained.returncode, 0, drained.stderr)
        waiter = self.command('owner-wait', self.db)
        self.assertEqual(waiter.returncode, 0, waiter.stderr)
        self.assertEqual(json.loads(waiter.stdout), {'state': 'absent'})
        self.eventually(lambda: not self.owner_processes(), 'the idle owner did not exit')
        self.assertFalse(marker.exists(), 'the owner left its drain marker')
        directory, again = self.begin('i1', payload='again\n')
        self.assertIn('echo:again', self.wait_run(again))
        self.assertNotEqual(self.owner_pid(), owner)

    def test_a_marker_names_one_incarnation_and_never_touches_another(self):
        directory, child = self.start_survivor('m0')
        token, epoch = self.owner_incarnation()
        marker = self.drain_marker(token, epoch)
        # An owner of an older release does not gate admissions; the marker a
        # client of this release finds for the answering owner refuses a new
        # attempt before it reaches that owner.
        marker.write_text('')
        refused_directory, refused = self.begin('m1')
        refused.wait()
        self.assertIn('ESHUTDOWN', refused.stderr.read())
        self.assertFalse(refused_directory.exists())
        self.assertTrue(marker.exists())
        # The marker of another incarnation neither blocks nor is removed.
        foreign = self.drain_marker(token + 1, epoch)
        foreign.write_text('')
        marker.unlink()
        allowed_directory, allowed = self.begin('m2', payload='exit\n')
        self.assertIn('attempt-complete', self.wait_run(allowed))
        self.assertTrue(foreign.exists(), 'a marker of another incarnation was removed')
        foreign.unlink()
        self.end_attempt(directory, child)

    def sweep_count(self, database=None):
        try:
            with sqlite3.connect(database or self.db) as connection:
                return connection.execute('SELECT count(*) FROM sweeps').fetchone()[0]
        except sqlite3.OperationalError:
            return 0

    def start_fixture_owner(self, database):
        owner = self.spawn('--instance-owner', database)
        self.eventually(lambda: self.owner_status(database).get('pid') == owner.pid,
                        f'owner {owner.pid} did not publish its socket')
        self.eventually(lambda: self.sweep_count(database) == 1,
                        'the startup sweep did not finish')
        return owner

    def test_idle_owner_retires_when_its_database_directory_is_deleted(self):
        root = self.home / 'removed-root'
        root.mkdir()
        database = root / 'state.db'
        database.touch()
        owner = self.start_fixture_owner(database)
        _, _, _, record, address = self.election_paths(database)

        shutil.rmtree(root)

        self.assertEqual(owner.wait(timeout=10), 0)
        self.assertFalse(record.exists())
        self.assertFalse(address.exists())
        self.assertFalse(root.exists())

    def test_replacement_keeps_its_owner_and_the_old_attempt_finishes(self):
        original = self.start_fixture_owner(self.db)
        _, _, _, original_record, _ = self.election_paths()
        gate = self.home / 'native-gate'
        gate.touch()
        directory, attempt = self.begin('retiring', program=[sys.executable, '-c', GATED_EXIT, gate, 0])
        self.hold(directory / 'stdout', 'native-started', child=attempt)

        # The old file's log leaves with it. The first sweep can still have the
        # database open after it has counted itself, and can leave the log behind.
        wait_for_fixture_database_writers(self.db, operations=('--drain-sweep',))
        for suffix in ('-wal', '-shm'):
            pathlib.Path(f'{self.db}{suffix}').unlink(missing_ok=True)
        replacement = self.home / 'replacement.db'
        replacement.touch()
        replacement.replace(self.db)
        successor = self.start_fixture_owner(self.db)
        _, _, _, successor_record, _ = self.election_paths()
        self.assertNotEqual(successor_record, original_record)
        self.assertIsNone(original.poll())
        self.assertIsNone(attempt.poll())

        gate.unlink()
        output = self.wait_run(attempt)
        self.assertIn('native-finished', output)
        self.assertIn('native-exit 0', output)
        self.assertEqual(original.wait(timeout=10), 0)
        self.assertFalse(original_record.exists())
        self.assertEqual(self.owner_status()['pid'], successor.pid)
        self.assertEqual(self.sweep_count(), 1)

    def test_deleted_database_retires_after_an_interrupted_observers_native_exits(self):
        database = self.home / 'interrupted.db'
        database.touch()
        owner = self.start_fixture_owner(database)
        directory = pathlib.Path(f'{database}.attempt-interrupted')
        gate = self.home / 'native-gate'
        gate.touch()
        observer = self.spawn('admit', database, 'interrupted', directory, self.home,
                              '\n', sys.executable, '-c', GATED_EXIT, gate, 7)
        self.hold(directory / 'stdout', 'native-started', child=observer)
        database.unlink()
        observer.terminate()
        self.assertEqual(observer.wait(timeout=10), -signal.SIGTERM)
        self.assertIsNone(owner.poll())

        gate.unlink()
        self.assertEqual(owner.wait(timeout=10), 0)
        status = int((directory / 'status').read_text())
        self.assertEqual(os.waitstatus_to_exitcode(status), 7)
        self.assertFalse(database.exists())

    def test_the_owner_launches_the_drain_sweep_when_it_starts_and_after_its_drain(self):
        self.assertEqual(self.sweep_count(), 0)
        directory, child = self.start_survivor('s1')
        self.eventually(lambda: self.sweep_count() == 1,
                        'the owner did not launch the sweep when it started')
        drained = self.command('drain', self.db)
        self.assertEqual(drained.returncode, 0, drained.stderr)
        self.end_attempt(directory, child)
        waited = subprocess.run([str(EXE), 'owner-wait', str(self.db)], capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(json.loads(waited.stdout), {'state': 'absent'})
        self.eventually(lambda: self.sweep_count() == 2,
                        'the drained owner did not launch the sweep after it exited')
        # The successor owner repeats the sweep when it starts.
        directory, child = self.start_survivor('s2')
        self.eventually(lambda: self.sweep_count() == 3,
                        'the successor owner did not launch the sweep when it started')
        self.end_attempt(directory, child)

    def test_a_drain_that_cannot_write_its_gate_fails_and_can_be_repeated(self):
        directory, child = self.start_survivor('w0')
        marker = self.drain_marker()
        marker.mkdir()
        self.addCleanup(lambda: marker.rmdir() if marker.is_dir() else None)
        failed = self.command('drain', self.db)
        self.assertNotEqual(failed.returncode, 0, failed.stdout)
        self.assertNotIn('draining', failed.stdout)
        self.assertEqual(self.owner_status()['state'], 'running')
        marker.rmdir()
        drained = self.command('drain', self.db)
        self.assertEqual(drained.returncode, 0, drained.stderr)
        self.assertEqual(json.loads(drained.stdout)['state'], 'draining')
        self.assertTrue(marker.exists())
        self.end_attempt(directory, child)

    def test_owner_wait_returns_when_the_owner_died_and_left_its_record(self):
        directory, child = self.start_survivor('k0')
        owner = self.owner_pid()
        native = json.loads((directory / 'stdout').read_text().splitlines()[0])['pid']
        os.kill(owner, signal.SIGKILL)
        self.eventually(lambda: not self.owner_processes(), 'the killed owner stayed')
        _, _, _, record, _ = self.election_paths()
        self.assertTrue(record.exists(), 'the killed owner removed its record')
        waited = subprocess.run([str(EXE), 'owner-wait', str(self.db)], capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(waited.returncode, 0, waited.stderr)
        self.assertEqual(json.loads(waited.stdout), {'state': 'absent'})
        status = subprocess.run([str(EXE), 'owner-status', str(self.db)], capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(json.loads(status.stdout), {'state': 'absent'})
        os.kill(native, signal.SIGKILL)
        child.kill()


if __name__ == '__main__':
    unittest.main()
