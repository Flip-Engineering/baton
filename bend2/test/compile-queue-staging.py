#!/usr/bin/env python3
"""Check artifact staging retirement through the public queue interface."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest


BINARY = Path(os.environ['BATON2_COMPILE_QUEUE_BIN']).resolve()


class StagingRetirement(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='compile-queue-staging-'))
        self.state = self.root / 'queue'
        self.state.mkdir(mode=0o2770)
        self.state.chmod(0o2770)
        self.source = self.root / 'source'
        self.source.mkdir()
        self.input = self.source / 'input.c'
        self.input.write_text('int main(void) { return 0; }\n')
        self.output = self.root / 'delivered'
        self.receipt = self.root / 'receipt'
        self.compiler = self.source / 'compiler'
        self.compiler.write_text('''#!/usr/bin/env python3
import os,pathlib,sys,time
if sys.argv[1:] in (['--version'], ['version']):
 print('staging-fixture');sys.exit(0)
if sys.argv[1:] == ['-print-prog-name=ld']:
 print(sys.argv[0]);sys.exit(0)
output=pathlib.Path(sys.argv[sys.argv.index('-o')+1])
output.mkdir()
(output/'program').write_bytes(b'completed native artifact\\x00\\xff')
(output/'program').chmod(0o755)
(output/'nested').mkdir()
(output/'nested'/'object').write_bytes(b'object evidence')
(output/'selected').symlink_to('program')
print('compiler stdout evidence',flush=True)
print('compiler stderr evidence',file=sys.stderr,flush=True)
if '--hold' in sys.argv:
 ready=pathlib.Path(sys.argv[sys.argv.index('--hold')+1])
 with (output/'program').open('rb') as opened:
  ready.touch()
  while not ready.with_suffix('.release').exists():time.sleep(0.02)
if '--fail' in sys.argv:sys.exit(3)
''')
        self.compiler.chmod(0o755)
        self.env = dict(os.environ, BATON_COMPILE_QUEUE_ROOT=str(self.state))
        print('evidence=' + str(self.root), flush=True)

    def request(self, action='run', extra=()):
        return [str(BINARY), '--', action, '--kind', 'cc',
                '--state-root', str(self.state), '--source-root', str(self.source),
                '--cwd', str(self.source), '--compiler', str(self.compiler),
                '--linker', str(self.compiler), '--version', 'staging-fixture',
                '--input', str(self.input), '--artifact', 'native=' + str(self.output),
                '--receipt', str(self.receipt), '--option', 'fixture=staging',
                '--', str(self.compiler), '-o', str(self.output), str(self.input), *extra]

    def run_request(self, extra=(), expected=0):
        completed = subprocess.run(self.request(extra=extra), env=self.env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        (self.root / 'request.stdout').write_bytes(completed.stdout)
        (self.root / 'request.stderr').write_bytes(completed.stderr)
        self.assertEqual(completed.returncode, expected, completed.stderr.decode(errors='replace'))
        return completed

    def attempt(self):
        attempts = list(self.state.glob('keys/*/runs/*'))
        self.assertEqual(len(attempts), 1)
        return attempts[0]

    def assert_artifact(self, path):
        self.assertEqual((path / 'program').read_bytes(), b'completed native artifact\x00\xff')
        self.assertEqual((path / 'program').stat().st_mode & 0o777, 0o755)
        self.assertEqual((path / 'nested/object').read_bytes(), b'object evidence')
        self.assertEqual(os.readlink(path / 'selected'), 'program')

    def test_completed_directory_retires_staging_and_keeps_evidence(self):
        self.run_request()
        attempt = self.attempt()
        retained = attempt.parent.parent / 'completed'
        self.assert_artifact(retained / 'artifacts/native')
        self.assert_artifact(self.output)
        for name in ('result', 'meta', 'argv', 'command'):
            self.assertTrue((attempt / name).is_file(), name)
        self.assertIn(b'compiler stdout evidence', (attempt / 'stdout').read_bytes())
        self.assertIn(b'compiler stderr evidence', (attempt / 'stderr').read_bytes())
        inputs = list((attempt / 'work/inputs').rglob('*'))
        self.assertTrue(any(p.is_file() and p.read_bytes() == self.input.read_bytes()
                            for p in inputs), 'staged source input')
        self.assertTrue(self.receipt.is_file(), 'actual requester receipt')
        staging = attempt / 'work/native'
        self.assertTrue(staging.is_symlink(), 'completed directory staging remains')
        self.assertEqual(staging.resolve(), (retained / 'artifacts/native').resolve())
        self.assert_artifact(staging)
        evidence = {p: p.read_bytes() for p in (attempt / 'result', retained / 'result',
                                               retained / 'stdout', retained / 'stderr')}
        shutil.rmtree(self.output)
        self.run_request()
        self.assert_artifact(self.output)
        self.assertEqual(len(list(self.state.glob('keys/*/runs/*'))), 1,
                         'cache reuse started another execution')
        for path, content in evidence.items():
            self.assertEqual(path.read_bytes(), content, str(path))

    def test_failed_directory_keeps_staging(self):
        self.run_request(extra=('--fail',), expected=3)
        attempt = self.attempt()
        self.assert_artifact(attempt / 'work/native')
        self.assertFalse((attempt.parent.parent / 'completed').exists())
        self.assertIn('status=failed', (attempt / 'result').read_text())

    def test_running_directory_keeps_open_staging(self):
        ready = self.root / 'ready'
        with (self.root / 'active.stdout').open('wb') as out, (self.root / 'active.stderr').open('wb') as err:
            process = subprocess.Popen(self.request(extra=('--hold', str(ready))),
                                       env=self.env, stdout=out, stderr=err)
        try:
            while not ready.exists():
                self.assertIsNone(process.poll(), 'request ended before compiler opened output')
                time.sleep(0.02)
            attempt = self.attempt()
            self.assert_artifact(attempt / 'work/native')
            self.assertFalse((attempt.parent.parent / 'completed').exists())
        finally:
            ready.with_suffix('.release').touch()
            code = process.wait()
        self.assertEqual(code, 0)


if __name__ == '__main__':
    unittest.main()
