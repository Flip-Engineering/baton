"""Browser qualification for the Orchestra live view (#682).

Drives the real `view` command, a fixture Orchestra built through the native
binary, and headless Chromium over CDP. Skips when Chromium or Node 22 is
unavailable so the general suite passes on hosts without a browser.
"""
import os
import pathlib
import re
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'
DRIVER = ROOT / 'bend2/test/ui-orchestra-browser.mjs'


def answers(browser, profile):
    """Whether this browser serves its DevTools port. A snap-packaged Chromium starts on the
    homelab, but its confinement refuses the sockets, so the driver cannot reach it."""
    with subprocess.Popen(
            [browser, '--headless=new', '--no-sandbox', '--remote-debugging-port=0',
             f'--user-data-dir={profile}', 'about:blank'],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True) as child:
        try:
            for line in child.stderr:
                listener = re.search(r'DevTools listening on ws://([^/]+)/', line)
                if listener:
                    with urllib.request.urlopen(f'http://{listener[1]}/json/version'):
                        return True
        except OSError:
            pass
        finally:
            child.terminate()
    return False


def find_chromium(profiles):
    for name in ('chromium', 'chromium-browser', 'google-chrome'):
        path = shutil.which(name)
        if path and answers(path, pathlib.Path(profiles) / f'probe-{name}'):
            return path
    return None


@unittest.skipUnless(EXE.is_file(), 'the native binary is not built')
class OrchestraBrowser(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.db = pathlib.Path(self.temp.name) / 'orchestra.db'
        self.addCleanup(self.cleanup_fixture)

    def instance_owner_pids(self):
        expected = f'{EXE.resolve()} --instance-owner {self.db.resolve()}'
        processes = subprocess.run(['ps', '-axo', 'pid=,ppid=,stat=,command='],
                                   check=True, capture_output=True, text=True)
        owners = set()
        for line in processes.stdout.splitlines():
            fields = line.strip().split(None, 3)
            if len(fields) == 4 and fields[3] == expected and not fields[2].startswith('Z'):
                owners.add(int(fields[0]))
        return owners

    def cleanup_fixture(self):
        try:
            if self.db.exists():
                owners = self.instance_owner_pids()
                stopped = subprocess.run([str(EXE), '--instance-shutdown', str(self.db)],
                                         capture_output=True, text=True)
                self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
                while owners & self.instance_owner_pids():
                    time.sleep(.01)
        except Exception:
            self.temp._finalizer.detach()
            raise
        result = self._outcome.result
        if any(test is self and error for test, error in result.errors + result.failures):
            self.temp._finalizer.detach()
            print('Retained failed browser fixture: ' + self.temp.name, file=sys.stderr)
        else:
            self.temp.cleanup()

    def test_live_view_browser_qualification(self):
        chromium = find_chromium(self.temp.name)
        node = shutil.which('node')
        if not chromium or not node:
            self.skipTest('no Chromium that serves DevTools, or no node')
        work = self.temp.name
        evidence = os.environ.get('FINAL_NATIVE_CONTEXT_EVIDENCE')
        out = (pathlib.Path(evidence) / 'ui-browser' if evidence
               else pathlib.Path(work) / 'evidence')
        out.mkdir(parents=True, exist_ok=True)
        with subprocess.Popen(
            [node, str(DRIVER), str(EXE), work, str(out), chromium],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            stdout = bytearray()
            stderr = bytearray()
            with selectors.DefaultSelector() as streams:
                streams.register(child.stdout, selectors.EVENT_READ,
                                 (sys.stdout.buffer, stdout))
                streams.register(child.stderr, selectors.EVENT_READ,
                                 (sys.stderr.buffer, stderr))
                while streams.get_map():
                    for key, _ in streams.select():
                        chunk = key.fileobj.read1()
                        if not chunk:
                            streams.unregister(key.fileobj)
                            continue
                        destination, retained = key.data
                        retained.extend(chunk)
                        destination.write(chunk)
                        destination.flush()
            status = child.wait()
        output = stdout.decode()
        errors = stderr.decode()
        self.assertEqual(status, 0, output + errors)
        marker = ('BROWSER_CAPTURE_OK'
                  if os.environ.get('FINAL_NATIVE_CONTEXT_BROWSER_CAPTURE_ONLY') == 'true'
                  else 'BROWSER_QA_OK')
        self.assertIn(marker, output)


if __name__ == '__main__':
    unittest.main()
