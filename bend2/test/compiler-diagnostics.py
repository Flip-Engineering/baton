import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import time
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
MAIN = pathlib.Path(os.environ.get(
    'BEND_COMPILER_MAIN', ROOT / 'bend2' / 'compiler' / 'upstream' / 'main.ts'))
TARGET = os.environ.get('BEND_COMPILER_TARGET', '671e3ee9b2d5ece49a09616b6960769c9e6730d2')
REJECTED = os.environ.get('BEND_COMPILER_REJECTED', '25e25c86d02df9a718e6c471c478004981ed3be2')
BUN = os.environ.get('BUN') or shutil.which('bun')
EVIDENCE_DIR = os.environ.get('BEND_COMPILER_EVIDENCE_DIR')


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_book_err(source):
    marker = 'function book_err(' if 'function book_err(' in source else 'export function book_err('
    start = source.index(marker)
    end = source.index('\n}\n\n// Load', start) + 2
    return source[start:end].replace(
        'export function book_err(', 'function book_err(').replace('e as Bend.Err', 'e')


def read_cli_say(source):
    start = source.index('function cli_say(')
    end = source.index('\n}\n\nfunction cli_fail', start) + 2
    return source[start:end]


class CompilerDiagnostics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not BUN:
            raise unittest.SkipTest('Bun is required to run the compiler diagnostic fixture')
        cls.sources = {
            'target': subprocess.run(
                ['git', 'show', f'{TARGET}:bend2/compiler/upstream/main.ts'],
                cwd=ROOT, capture_output=True, check=True).stdout.decode(),
            'rejected': subprocess.run(
                ['git', 'show', f'{REJECTED}:bend2/compiler/upstream/main.ts'],
                cwd=ROOT, capture_output=True, check=True).stdout.decode(),
            'candidate': MAIN.read_text(),
        }
        cls.source_hashes = {
            name: sha256(source.encode()) for name, source in cls.sources.items()
        }
        cls.source_commits = {
            'target': TARGET,
            'rejected': REJECTED,
            'candidate': subprocess.run(
                ['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True,
                check=True).stdout.decode().strip(),
        }

    def contract_outcome(self, case, output):
        if output.get('exitCode') != 1:
            return {'passed': False, 'reason': 'caller exitCode differs from 1'}
        if case == 'opt-in-type':
            expected = 'TypeError: raw type failure'
        else:
            expected = 'Error: the machine stack overflowed (a deep recursion, or a literal too large to expand)'
        if output.get('result') != expected:
            return {'passed': False, 'reason': 'user-facing error mapping changed'}
        if case in ('opt-in-range', 'opt-in-type'):
            writes = output.get('writes', [])
            if len(writes) != 1 or writes[0].get('fd') != 2:
                return {'passed': False, 'reason': 'expected one diagnostic write to stderr'}
            try:
                diagnostic = json.loads(writes[0]['text'].removeprefix(
                    'Compiler exception: ').strip())
            except (KeyError, TypeError, ValueError):
                return {'passed': False, 'reason': 'diagnostic is not valid JSON'}
            name, message = ('RangeError', 'raw range failure') if case == 'opt-in-range' else ('TypeError', 'raw type failure')
            if diagnostic.get('name') != name or diagnostic.get('message') != message:
                return {'passed': False, 'reason': 'diagnostic name or message differs'}
            if not isinstance(diagnostic.get('stack'), str) or f'{name}: {message}' not in diagnostic['stack']:
                return {'passed': False, 'reason': 'diagnostic stack omits the original error'}
        elif output.get('writes') != []:
            return {'passed': False, 'reason': 'diagnostic output was not suppressed'}
        return {'passed': True, 'reason': None}

    def evaluate(self, source_ref, case, error, diagnostics=None, write_error=None):
        source = self.sources[source_ref]
        mode = json.dumps(write_error)
        script = f'''import * as outputFs from "node:fs";
const writes = [];
const fs = {{ writeSync(fd, text) {{
  if ({mode} !== null) {{ const error = new Error({mode}); error.code = {mode}; throw error; }}
  writes.push({{ fd, text }}); return text.length;
}} }};
const Bend = {{ err_show: String }};
{read_cli_say(source)}
{read_book_err(source)}
process.env.BEND_COMPILER_DIAGNOSTICS = {json.dumps(diagnostics or '')};
const result = book_err({error});
process.exitCode = 1;
outputFs.writeSync(1, JSON.stringify({{ result, writes, exitCode: process.exitCode }}));
'''
        child_dir = None
        script_path = None
        if EVIDENCE_DIR:
            child_dir = pathlib.Path(EVIDENCE_DIR) / f'{case}-{source_ref}'
            child_dir.mkdir(parents=True, exist_ok=True)
            script_path = child_dir / 'fixture.ts'
            script_path.write_text(script)
        else:
            import tempfile
            temp_dir = tempfile.TemporaryDirectory(prefix='bend-book-err-')
            script_path = pathlib.Path(temp_dir.name) / 'fixture.ts'
            script_path.write_text(script)
        argv = [BUN, str(script_path)]
        started_ns = time.time_ns()
        process = subprocess.Popen(argv, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout, stderr = process.communicate()
        finished_ns = time.time_ns()
        result = subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)
        try:
            output = json.loads(result.stdout)
            outcome = self.contract_outcome(case, output)
        except (UnicodeDecodeError, ValueError):
            output = None
            reason = ('child exited 0 before returning the error mapping'
                      if result.returncode == 0
                      else 'child terminated before returning the error mapping')
            outcome = {'passed': False, 'reason': reason}
        if child_dir:
            (child_dir / 'stdout.log').write_bytes(result.stdout)
            (child_dir / 'stderr.log').write_bytes(result.stderr)
            execution = {
                'status': 'completed',
                'case': case,
                'source': source_ref,
                'source_commit': self.source_commits[source_ref],
                'source_sha256': self.source_hashes[source_ref],
                'bun': BUN,
                'bun_sha256': sha256(pathlib.Path(BUN).read_bytes()),
                'argv': argv,
                'cwd': str(ROOT),
                'environment': {'BEND_COMPILER_DIAGNOSTICS': diagnostics or ''},
                'pid': process.pid,
                'started_ns': started_ns,
                'finished_ns': finished_ns,
                'returncode': result.returncode,
                'stdout_sha256': sha256(result.stdout),
                'stderr_sha256': sha256(result.stderr),
                'script_sha256': sha256(script.encode()),
                'contract_outcome': outcome,
            }
            (child_dir / 'execution.json').write_text(json.dumps(execution, indent=2) + '\n')
        if 'temp_dir' in locals():
            temp_dir.cleanup()
        return result

    def pair(self, case, error, diagnostics=None, write_error=None):
        return {
            ref: self.evaluate(ref, case, error, diagnostics, write_error)
            for ref in ('target', 'rejected', 'candidate')
        }

    def output(self, child, returncode=1):
        self.assertEqual(child.returncode, returncode, child.stderr.decode(errors='replace'))
        return json.loads(child.stdout)

    def test_default_range_error_mapping_is_same_for_target_and_candidate(self):
        pair = self.pair('default-range', 'new RangeError("raw range failure")')
        for ref, child in pair.items():
            with self.subTest(source=ref):
                output = self.output(child)
                self.assertEqual(output['result'], 'Error: the machine stack overflowed (a deep recursion, or a literal too large to expand)')
                self.assertEqual(output['writes'], [])
                self.assertEqual(output['exitCode'], 1)

    def test_opt_in_range_error_detail_preserves_mapping_for_both_sources(self):
        pair = self.pair('opt-in-range', 'new RangeError("raw range failure")', '1')
        outputs = {ref: self.output(child) for ref, child in pair.items()}
        self.assertEqual(outputs['target']['result'], outputs['candidate']['result'])
        self.assertTrue(self.contract_outcome('opt-in-range', outputs['candidate'])['passed'])
        detail = outputs['candidate']['writes'][0]
        self.assertEqual(detail['fd'], 2)
        diagnostic = json.loads(detail['text'].removeprefix('Compiler exception: ').strip())
        self.assertEqual(diagnostic['name'], 'RangeError')
        self.assertEqual(diagnostic['message'], 'raw range failure')
        self.assertIn('RangeError: raw range failure', diagnostic['stack'])

    def test_opt_in_type_error_detail_preserves_mapping_for_both_sources(self):
        pair = self.pair('opt-in-type', 'new TypeError("raw type failure")', '1')
        outputs = {ref: self.output(child) for ref, child in pair.items()}
        self.assertEqual(outputs['target']['result'], 'TypeError: raw type failure')
        self.assertEqual(outputs['candidate']['result'], outputs['target']['result'])
        self.assertTrue(self.contract_outcome('opt-in-type', outputs['candidate'])['passed'])
        detail = outputs['candidate']['writes'][0]
        self.assertEqual(detail['fd'], 2)
        diagnostic = json.loads(detail['text'].removeprefix('Compiler exception: ').strip())
        self.assertEqual(diagnostic['name'], 'TypeError')
        self.assertEqual(diagnostic['message'], 'raw type failure')
        self.assertIn('TypeError: raw type failure', diagnostic['stack'])

    def test_stderr_failures_preserve_mapping_and_caller_exit_for_all_sources(self):
        expected = 'Error: the machine stack overflowed (a deep recursion, or a literal too large to expand)'
        for failure in ('EPIPE', 'EIO'):
            pair = self.pair(
                f'logger-{failure.lower()}',
                'new RangeError("raw range failure")', '1', failure)
            for ref, child in pair.items():
                with self.subTest(error=failure, source=ref):
                    if ref == 'rejected':
                        # The original cli_say implementation is retained as a
                        # control. Its EPIPE exit and EIO throw are recorded as
                        # contract outcomes by the same checker as other runs.
                        continue
                    output = self.output(child)
                    self.assertEqual(output['result'], expected)
                    self.assertEqual(output['exitCode'], 1)
                    self.assertTrue(self.contract_outcome(
                        f'logger-{failure.lower()}', output)['passed'])


if __name__ == '__main__':
    unittest.main()
