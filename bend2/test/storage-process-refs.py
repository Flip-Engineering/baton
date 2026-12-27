"""Process evidence for released worktrees and live consumers.

The proc-based cases run on Linux only: the production scan reads /proc and
answers unknown:non-linux elsewhere, preserving every candidate. No Darwin
validation is claimed by this file.
"""
import contextlib
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

BINARY = pathlib.Path(os.environ['BATON2_STORAGE_TEST']).resolve()
ROOT = pathlib.Path(__file__).resolve().parents[2]
LINUX = sys.platform == 'linux'


@contextlib.contextmanager
def peer(script, cwd, *args, registered=True):
    child = subprocess.Popen([sys.executable, '-u', '-c', script, *map(str, args)],
                             cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    entry = pathlib.Path(os.environ['BATON_STORAGE_TEST_PROC']) / str(child.pid)
    try:
        ready = child.stdout.readline().strip()
        if ready != 'ready':
            raise AssertionError(f'peer failed to start: {ready}: {child.stderr.read()}')
        if registered:
            entry.symlink_to(f'/proc/{child.pid}')
        yield child
    finally:
        child.stdin.close()
        child.wait()
        if registered and entry.is_symlink():
            entry.unlink()
        error = child.stderr.read()
        child.stdout.close()
        child.stderr.close()
        if child.returncode:
            raise AssertionError(f'peer exited {child.returncode}: {error}')


class StorageProcessRefs(unittest.TestCase):
    def setUp(self):
        (ROOT / '.scratch').mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='storage-refs-', dir=ROOT / '.scratch')
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.candidate = self.root / 'released'
        self.candidate.mkdir()
        self.proc = self.root / 'proc'
        # A complete process view always holds process 1.
        (self.proc / '1').mkdir(parents=True)
        self.previous_proc = os.environ.get('BATON_STORAGE_TEST_PROC')
        os.environ['BATON_STORAGE_TEST_PROC'] = str(self.proc)
        self.addCleanup(self.restore_proc)

    def restore_proc(self):
        if self.previous_proc is None:
            os.environ.pop('BATON_STORAGE_TEST_PROC', None)
        else:
            os.environ['BATON_STORAGE_TEST_PROC'] = self.previous_proc

    def scan(self, path=None):
        run = subprocess.run([str(BINARY), 'runtime-refs', str(path or self.candidate)],
                             text=True, capture_output=True, check=False)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return run

    def test_native_storage_policy_with_its_own_consumers(self):
        run = subprocess.run([str(BINARY)], cwd=ROOT, text=True, capture_output=True)
        print(run.stdout, end='', flush=True)
        print(run.stderr, end='', file=sys.stderr, flush=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn('storage checks: all green', run.stdout)

    @unittest.skipUnless(LINUX, 'proc registration is Linux only')
    def test_unregistered_unreadable_launcher_is_outside_the_fixture(self):
        script = "import ctypes,sys; assert ctypes.CDLL(None).prctl(4,0,0,0,0)==0; print('ready'); sys.stdin.read()"
        with peer(script, self.root, registered=False):
            run = self.scan()
            self.assertEqual(run.stdout.strip(), 'absent', run.stderr)

    @unittest.skipUnless(LINUX, 'proc scan is Linux only')
    def test_large_descriptor_list_has_a_definite_answer(self):
        script = """import os, resource, sys
soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
if soft != resource.RLIM_INFINITY and soft < 6016:
    target = 6016 if hard == resource.RLIM_INFINITY else min(6016, hard)
    resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
fds = [os.open(os.devnull, os.O_RDONLY) for _ in range(6000)]
print('ready')
sys.stdin.read()
"""
        with peer(script, self.root):
            run = self.scan()
            self.assertEqual(run.stdout.strip(), 'absent', run.stderr)

    @unittest.skipUnless(LINUX, 'proc scan is Linux only')
    def test_large_mapping_list_has_a_definite_answer(self):
        script = "import mmap,sys; maps=[mmap.mmap(-1,mmap.PAGESIZE) for _ in range(6000)]; print('ready'); sys.stdin.read()"
        with peer(script, self.root):
            run = self.scan()
            self.assertEqual(run.stdout.strip(), 'absent', run.stderr)

    @unittest.skipUnless(LINUX, 'unreadable proc evidence is Linux only')
    def test_unreadable_live_peer_keeps_unknown_and_names_the_read(self):
        child = subprocess.Popen([sys.executable, str(ROOT / 'bend2/tests/storage-peer.py'), '', '1'],
                                 cwd=self.root, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'ready')
            run = self.scan()
            self.assertTrue(run.stdout.startswith('unknown:'), run.stdout)
            self.assertIn(f'/proc/{child.pid}/', run.stderr)
            self.assertIn('error=13', run.stderr)
        finally:
            child.terminate()
            child.communicate()
        self.assertEqual(self.scan().stdout.strip(), 'absent')

    @unittest.skipUnless(LINUX, 'proc scan is Linux only')
    def test_view_that_hides_processes_keeps_unknown(self):
        (self.proc / '1').rmdir()
        run = self.scan()
        self.assertTrue(run.stdout.startswith('unknown:'), run.stdout + run.stderr)
        self.assertIn(f'path={self.proc}/1 error=2', run.stderr)
        with peer("import sys; print('ready'); sys.stdin.read()", self.candidate) as child:
            self.assertEqual(self.scan().stdout.strip(), f'present:{child.pid}')

    @unittest.skipIf(not LINUX or os.access('/proc/1/cwd', os.F_OK),
                     'this account can inspect every process')
    def test_host_view_is_unknown_to_an_account_that_cannot_inspect_every_process(self):
        # An ordinary /proc refuses the reads and one mounted with hidepid
        # leaves the processes out. Neither shows that the folder is free.
        os.environ['BATON_STORAGE_TEST_PROC'] = '/proc'
        run = self.scan()
        self.assertTrue(run.stdout.startswith('unknown:'), run.stdout + run.stderr[-2000:])

    @unittest.skipUnless(LINUX and os.geteuid() == 0,
                         'foreign uid process fixture requires Linux root')
    def test_foreign_uid_process_with_open_descendant_keeps_runtime_reference(self):
        tracked = self.candidate / 'tracked.txt'
        tracked.write_text('another uid has this file open\n')
        script = """import os,sys
fd=os.open(sys.argv[1], os.O_RDONLY)
os.setgid(int(sys.argv[3]))
os.setuid(int(sys.argv[2]))
print('ready', flush=True)
sys.stdin.read()
os.close(fd)
"""
        with peer(script, self.root, tracked, 65534, 65534) as child:
            run = self.scan()
            self.assertNotEqual(run.stdout.strip(), 'absent', run.stdout + run.stderr)
            if run.stdout.startswith('present:'):
                self.assertIn(str(child.pid), run.stdout.split(':', 1)[1].strip().split(','))
            else:
                self.assertTrue(run.stdout.startswith('unknown:'), run.stdout + run.stderr)

    @unittest.skipUnless(LINUX, 'proc scan is Linux only')
    def test_exiting_processes_release_their_references(self):
        script = """import subprocess,sys,pathlib,os
print('ready')
for _ in range(1000):
    child = subprocess.Popen(['/bin/true'])
    entry = pathlib.Path(os.environ['BATON_STORAGE_TEST_PROC']) / str(child.pid)
    entry.symlink_to(f'/proc/{child.pid}')
    child.wait()
    entry.unlink()
sys.stdin.read()
"""
        with peer(script, self.root):
            for _ in range(8):
                run = self.scan()
                # An unrelated same-uid process that disables inspection makes
                # the whole scan unknown; that evidence still never names an
                # exited fixture peer as present.
                self.assertFalse(run.stdout.strip().startswith('present:'), run.stdout + run.stderr)

    @unittest.skipUnless(LINUX, 'proc scan is Linux only')
    def test_twelve_released_worktrees_and_a_live_checkout(self):
        source = self.root / 'project'
        source.mkdir()
        def git(*args):
            return subprocess.run(['git', '-C', str(source), *map(str, args)],
                                  text=True, capture_output=True, check=True)
        git('init', '-q')
        git('config', 'user.name', 'Storage fixture')
        git('config', 'user.email', 'storage-fixture@example.invalid')
        (source / 'source.txt').write_text('source\n')
        git('add', 'source.txt')
        git('commit', '-qm', 'Fixture source')
        trees = [self.root / f'checkout-{i}' for i in range(12)]
        for path in trees:
            git('worktree', 'add', '--detach', path, 'HEAD')
        for path in trees:
            run = self.scan(path)
            self.assertEqual(run.stdout.strip(), 'absent', run.stderr)
        with peer("import sys; print('ready'); sys.stdin.read()", trees[5]) as child:
            run = self.scan(trees[5])
            self.assertTrue(run.stdout.startswith('present:'), run.stdout + run.stderr)
            self.assertIn(str(child.pid), run.stdout.split(':', 1)[1].strip().split(','))
        for path in trees:
            run = self.scan(path)
            self.assertEqual(run.stdout.strip(), 'absent', run.stderr)
            git('worktree', 'remove', path)


if __name__ == '__main__':
    unittest.main()
