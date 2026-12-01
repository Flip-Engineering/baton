"""Verify the queue watcher releases its lock after its compiler is collected."""
import fcntl
import os
from pathlib import Path
import select
import signal
import subprocess
import tempfile
import unittest


class QueueCollectedReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        candidate = os.environ.get("BATON2_COMPILE_QUEUE_BIN")
        if not candidate:
            raise unittest.SkipTest("BATON2_COMPILE_QUEUE_BIN is required")
        cls.queue = str(Path(candidate).resolve())

    def process(self, argv, **kwargs):
        child = subprocess.Popen(argv, **kwargs)
        self.addCleanup(self.close_process, child)
        return child

    @staticmethod
    def close_process(child):
        if child.poll() is None:
            child.kill()
        child.wait()
        for stream in (child.stdin, child.stdout, child.stderr):
            if stream is not None and not stream.closed:
                stream.close()

    def ready(self, child, expected):
        readable, _, _ = select.select([child.stdout], [], [], 15)
        self.assertTrue(readable, "fixture never reached its control boundary")
        self.assertEqual(child.stdout.readline(), expected)

    @staticmethod
    def identity(child):
        return Path(f"/proc/{child.pid}/stat").read_text().rsplit(") ", 1)[1].split()

    def fixture(self):
        directory = tempfile.TemporaryDirectory(prefix="queue-watch-heavy-")
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        for path in ("admission/running", "admission/usage", "attempt", "key"):
            (root / path).mkdir(parents=True)
        attempt = root / "attempt"
        (attempt / "meta").write_text(f"state_root={root}\nkeydir={root / 'key'}\nkind=cgen\nkey=fixture\n")
        lock = root / "heavy.lock"
        # Each helper blocks on its own stdin. Only the fixture owns these PIDs.
        command = ["sh", "-c", "echo ready; read -r gate; test \"$gate\" = collect"]
        supervisor = self.process(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        compiler = self.process(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.ready(supervisor, b"ready\n")
        self.ready(compiler, b"ready\n")
        supervisor_start = self.identity(supervisor)[19]
        compiler_start = self.identity(compiler)[19]
        watcher = self.process(
            ["bash", "-c", 'exec 8>"$1"; flock -x 8; echo locked; shift; exec "$@"',
             "watcher", str(lock), self.queue, "--", "__watch-heavy", str(attempt),
             str(compiler.pid), compiler_start, str(supervisor.pid), supervisor_start],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.ready(watcher, b"locked\n")

        # Observe the OS's stopped event before allowing the compiler to finish.
        supervisor.send_signal(signal.SIGSTOP)
        self.assertTrue(os.WIFSTOPPED(os.waitpid(supervisor.pid, os.WUNTRACED)[1]))
        return attempt, lock, watcher, supervisor, compiler, compiler_start

    def assert_locked(self, lock):
        with lock.open("r+") as fd:
            with self.assertRaises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_stopped_supervisor_retains_the_lock_while_compiler_runs(self):
        _, lock, watcher, supervisor, compiler, _ = self.fixture()
        self.assertIsNone(compiler.poll())
        self.assertIsNone(watcher.poll())
        self.assertEqual(self.identity(supervisor)[0], "T")
        self.assert_locked(lock)

    def test_collected_compiler_releases_the_lock_while_supervisor_stays_stopped(self):
        attempt, lock, watcher, supervisor, compiler, start = self.fixture()
        self.assert_locked(lock)
        compiler.stdin.write(b"collect\n")
        compiler.stdin.flush()
        status = compiler.wait(timeout=15)
        self.assertEqual(status, 0)

        # The normal wait-owner fixture separately proves this marker is written
        # by the native queue. Here the test is the wait owner so it controls
        # exactly when the watcher sees the collected status.
        self.assert_locked(lock)
        marker = attempt / "exit-status.tmp"
        marker.write_text(f"pid={compiler.pid}\nstarttime={start}\nexit={status}\nsignal=0\n")
        marker.replace(attempt / "exit_status")

        _, error = watcher.communicate(timeout=15)
        self.assertEqual(watcher.returncode, 0, error.decode())
        self.assertEqual(self.identity(supervisor)[0], "T")
        with lock.open("r+") as fd:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


if __name__ == "__main__":
    unittest.main()
