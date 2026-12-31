"""Exercise owner startup through the ordinary attach command on Linux."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).resolve()
TIMEOUT = 8
STARTUP_ERROR = 'fixture owner: focused receiver could not start'

SCOPE = r"""#!/bin/sh
while [ "$1" != -- ]; do shift; done
shift
case "$*" in
  *--instance-owner*) ;;
  *) exec "$@" ;;
esac
printf '%s\n' "$$" >> "$TEST_OWNER_LAUNCHES"
if [ "$TEST_OWNER_OUTCOME" = failed ]; then
  printf '%s\n' 'fixture owner: focused receiver could not start' >&2
  exit 78
fi
while [ ! -f "$TEST_OWNER_RELEASE" ]; do sleep 0.02; done
exec "$@"
"""


@unittest.skipUnless(sys.platform == 'linux', 'owner service placement is available on Linux')
class OwnerStartup(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='baton-owner-start-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.db = self.root / 'instance.db'
        self.launches = self.root / 'launches'
        self.release = self.root / 'release'
        scope = self.root / 'systemd-run'
        scope.write_text(SCOPE)
        scope.chmod(0o700)
        self.env = dict(os.environ, HOME=str(self.root), BATON_SERVICE_PLACEMENT='require',
                        BATON_SYSTEMD_RUN=str(scope), TEST_OWNER_LAUNCHES=str(self.launches),
                        TEST_OWNER_RELEASE=str(self.release))
        self.addCleanup(self.stop_owner)

    def owner_pids(self):
        if not self.launches.exists():
            return []
        return [int(pid) for pid in self.launches.read_text().splitlines()]

    def processes(self):
        """The processes of this test: each one inherits the test's folder as its HOME."""
        home = b'HOME=' + os.fsencode(self.root)
        found = []
        for environ in Path('/proc').glob('[0-9]*/environ'):
            try:
                if home in environ.read_bytes().split(b'\0'):
                    found.append(int(environ.parent.name))
            except (ProcessLookupError, FileNotFoundError, PermissionError):
                continue
        return found

    def stop_owner(self):
        env = dict(self.env, BATON_SERVICE_PLACEMENT='off')
        try:
            if self.db.exists():
                for action in ('--instance-shutdown', '--instance-wait'):
                    subprocess.run([EXE, action, self.db], env=env,
                                   capture_output=True, timeout=TIMEOUT)
        finally:
            for pid in self.owner_pids():
                try:
                    args = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
                    if os.fsencode(self.db) in args:
                        os.kill(pid, signal.SIGTERM)
                except (ProcessLookupError, FileNotFoundError):
                    continue
            # The folder is removed next. The owner, or a program it started, can still write into it.
            deadline = time.monotonic() + TIMEOUT
            while self.processes() and time.monotonic() < deadline:
                time.sleep(0.02)

    def attach(self, name, outcome):
        process = subprocess.Popen([EXE, self.db, 'attach', name, 'codex', f'native-{name}', ''],
                                   env=dict(self.env, TEST_OWNER_OUTCOME=outcome),
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.reap, process)
        return process

    def reap(self, process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=TIMEOUT)

    def result(self, process):
        try:
            stdout, stderr = process.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate(timeout=TIMEOUT)
            self.fail(f'attach pid={process.pid} waited {TIMEOUT}s; '
                      f'killed with exit={process.returncode} stdout={stdout!r} stderr={stderr!r}; '
                      f'owner pids={self.owner_pids()}')
        print(f'attach pid={process.pid} exit={process.returncode} stdout={stdout!r} stderr={stderr!r}',
              flush=True)
        return process.returncode, stdout, stderr

    def wait_for_launches(self, count):
        deadline = time.monotonic() + TIMEOUT
        while len(self.owner_pids()) < count and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(len(self.owner_pids()), count)

    def test_reports_owner_exit_and_stderr(self):
        process = self.attach('root', 'failed')
        status, stdout, stderr = self.result(process)
        self.assertEqual(status, 78, (stdout, stderr))
        self.assertIn(STARTUP_ERROR, stderr)
        self.assertIn('before its socket was ready', stderr)
        self.assertEqual(len(self.owner_pids()), 1)
        identity = self.db.stat()
        log = Path(f'/tmp/baton2-{os.geteuid()}/owner-{identity.st_dev:x}-{identity.st_ino:x}.log')
        self.assertIn(STARTUP_ERROR, log.read_text())

    def test_waits_for_delayed_owner_and_shares_it(self):
        first = self.attach('first', 'healthy')
        self.wait_for_launches(1)
        time.sleep(0.2)
        self.assertIsNone(first.poll())
        self.release.touch()
        status, stdout, stderr = self.result(first)
        self.assertEqual(status, 0, (stdout, stderr))
        status, stdout, stderr = self.result(self.attach('second', 'healthy'))
        self.assertEqual(status, 0, (stdout, stderr))
        self.assertEqual(len(self.owner_pids()), 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
