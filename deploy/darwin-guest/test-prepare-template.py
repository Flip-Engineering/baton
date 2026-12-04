#!/usr/bin/env python3
"""Exercise Darwin template cancellation with a real downloader child."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest


def wait_for_path(path):
    deadline = time.monotonic() + 5
    while not path.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError(f"fixture did not reach {path.name}")
        time.sleep(0.01)


class PrepareTemplateTest(unittest.TestCase):
    def test_terminate_downloader_in_helper_session(self):
        self.check_downloader(detached=False)

    def test_terminate_downloader_in_separate_session(self):
        self.check_downloader(detached=True)

    def test_terminal_hangup_terminates_detached_fetch_and_downloader(self):
        self.check_downloader(detached=True, stop_signal=signal.SIGHUP)

    def check_downloader(self, detached, stop_signal=signal.SIGTERM):
        with tempfile.TemporaryDirectory(prefix="darwin-downloader-test-", dir=self.volume) as directory:
            root = Path(directory)
            manifest = root / "manifest.json"
            manifest.write_bytes(b"{}\n")
            digest = "sha256:" + hashlib.sha256(manifest.read_bytes()).hexdigest()
            downloader = root / "downloader.py"
            downloader.write_text("""from pathlib import Path
import fcntl
import os
import signal
import time

signal.signal(signal.SIGTERM, signal.SIG_IGN)
run = Path.cwd().parent
with Path("layers/0.partial").open("wb") as layer, (run / "download.lock").open("wb") as lock:
    layer.write(b"fixture layer" * 8192)
    layer.flush()
    fcntl.flock(lock, fcntl.LOCK_EX)
    (run / "downloader.pid.tmp").write_text(str(os.getpid()))
    (run / "downloader.pid.tmp").rename(run / "downloader.pid")
    time.sleep(60)
""")
            fetch = root / "fetch.py"
            fetch.write_text(f"""import os
from pathlib import Path
import subprocess
import sys

run = Path.cwd().parent
(run / "fetch.pid").write_text(str(os.getpid()))
process = subprocess.Popen([sys.executable, {str(downloader)!r}], start_new_session={detached!r})
sys.exit(process.wait())
""")
            assemble = root / "assemble.py"
            assemble.write_text("raise SystemExit('assembly should never run')\n")
            command = [
                sys.executable, str(self.program),
                "--work-volume", str(root),
                "--manifest", str(manifest),
                "--manifest-sha256", digest,
                "--fetch", str(fetch),
                "--assemble", str(assemble),
            ]

            with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, start_new_session=True) as wrapper:
                processes = {}
                try:
                    self.assertTrue(select.select([wrapper.stdout], [], [], 5)[0])
                    run = Path(wrapper.stdout.readline().strip())
                    self.assertEqual(run.parent, root)
                    marker = run / "downloader.pid"
                    wait_for_path(marker)
                    pid = int(marker.read_text())
                    processes["downloader"] = os.pidfd_open(pid)
                    processes["fetch helper"] = os.pidfd_open(int((run / "fetch.pid").read_text()))
                    files = Path(f"/proc/{pid}/fd")
                    self.assertTrue(any(os.readlink(fd).endswith("/layers/0.partial")
                                        for fd in files.iterdir()))
                    os.killpg(wrapper.pid, stop_signal)
                    exit_code = wrapper.wait(timeout=10)
                    for name, pidfd in processes.items():
                        self.assertTrue(select.select([pidfd], [], [], 0)[0], f"{name} is still live")
                    self.assertEqual(exit_code, 128 + stop_signal)
                    with (run / "download.lock").open("rb") as lock:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.assertFalse(list(run.glob(".prepare-*")))
                    self.assertEqual(json.loads((run / "preparation.json").read_text()), {
                        "manifest": digest, "phase": "fetch", "exit_code": 128 + stop_signal,
                    })
                    self.assertEqual((run / "oci-manifest.json").read_bytes(), manifest.read_bytes())
                    self.assertFalse((run / "assemble.log").exists())
                finally:
                    for pidfd in processes.values():
                        try:
                            signal.pidfd_send_signal(pidfd, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        os.close(pidfd)
                    if wrapper.poll() is None:
                        wrapper.kill()
                        wrapper.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-volume", required=True, type=Path)
    parser.add_argument("--program", type=Path, default=Path(__file__).with_name("prepare-template.py"))
    args = parser.parse_args()
    PrepareTemplateTest.volume = args.work_volume.resolve(strict=True)
    PrepareTemplateTest.program = args.program.resolve(strict=True)
    if PrepareTemplateTest.volume.stat().st_dev == Path("/").stat().st_dev:
        parser.error("--work-volume must be on a non-root filesystem")
    unittest.main(argv=[sys.argv[0]], verbosity=2)
