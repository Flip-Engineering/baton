import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
MAIN = pathlib.Path(os.environ.get(
    'BEND_COMPILER_MAIN', ROOT / 'bend2' / 'compiler' / 'upstream' / 'main.ts'))
TARGET = os.environ.get('BEND_COMPILER_TARGET', '671e3ee9b2d5ece49a09616b6960769c9e6730d2')
BUN = os.environ.get('BUN') or shutil.which('bun')


def read_book_err(source):
    start = source.index('function book_err(') if 'function book_err(' in source else source.index('export function book_err(')
    end = source.index('\n}\n\n// Load', start) + 2
    return source[start:end].replace('export function book_err(', 'function book_err(').replace('e as Bend.Err', 'e')


class CompilerDiagnostics(unittest.TestCase):
    def evaluate(self, source, error, diagnostics=None, write_error=None):
        if not BUN:
            self.skipTest('Bun is required to run the compiler diagnostic fixture')
        mode = json.dumps(write_error)
        body = read_book_err(source)
        script = f'''import * as outputFs from "node:fs";
const writes = [];
const fs = {{ writeSync(fd, text) {{
  if ({mode} !== null) {{ const error = new Error({mode}); error.code = {mode}; throw error; }}
  writes.push({{ fd, text }}); return text.length;
}} }};
const Bend = {{ err_show: String }};
{body}
process.env.BEND_COMPILER_DIAGNOSTICS = {json.dumps(diagnostics or '')};
const result = book_err({error});
process.exitCode = 1;
outputFs.writeSync(1, JSON.stringify({{ result, writes, exitCode: process.exitCode }}));
'''
        with tempfile.TemporaryDirectory(prefix='bend-book-err-') as tmp:
            script_path = pathlib.Path(tmp) / 'fixture.ts'
            script_path.write_text(script)
            return subprocess.run(
                [BUN, str(script_path)], capture_output=True, text=True, check=False)

    def source_for(self, ref):
        if ref == 'candidate':
            return MAIN.read_text()
        result = subprocess.run(
            ['git', 'show', f'{TARGET}:bend2/compiler/upstream/main.ts'],
            cwd=ROOT, capture_output=True, text=True, check=True)
        return result.stdout

    def test_default_range_error_mapping_is_unchanged_on_target_and_candidate(self):
        expected = 'Error: the machine stack overflowed (a deep recursion, or a literal too large to expand)'
        for ref in ('target', 'candidate'):
            with self.subTest(ref=ref):
                result = self.evaluate(self.source_for(ref), 'new RangeError("raw range failure")')
                self.assertEqual(result.returncode, 1, result.stderr)
                output = json.loads(result.stdout)
                self.assertEqual(output['result'], expected)
                self.assertEqual(output['writes'], [])
                self.assertEqual(output['exitCode'], 1)

    def test_opt_in_diagnostic_adds_raw_range_error_without_changing_mapping(self):
        target = self.evaluate(self.source_for('target'), 'new RangeError("raw range failure")', '1')
        candidate = self.evaluate(self.source_for('candidate'), 'new RangeError("raw range failure")', '1')
        self.assertEqual(target.returncode, 1, target.stderr)
        self.assertEqual(candidate.returncode, 1, candidate.stderr)
        target_output = json.loads(target.stdout)
        candidate_output = json.loads(candidate.stdout)
        self.assertEqual(target_output['result'], candidate_output['result'])
        self.assertEqual(target_output['writes'], [])
        self.assertEqual(candidate_output['writes'][0]['fd'], 2)
        diagnostic = json.loads(candidate_output['writes'][0]['text'].removeprefix(
            'Compiler exception: ').strip())
        self.assertEqual(diagnostic['name'], 'RangeError')
        self.assertEqual(diagnostic['message'], 'raw range failure')
        self.assertIn('RangeError: raw range failure', diagnostic['stack'])

    def test_non_range_error_mapping_and_diagnostic_are_preserved(self):
        result = self.evaluate(
            self.source_for('candidate'), 'new TypeError("raw type failure")', '1')
        self.assertEqual(result.returncode, 1, result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(output['result'], 'TypeError: raw type failure')
        diagnostic = json.loads(output['writes'][0]['text'].removeprefix(
            'Compiler exception: ').strip())
        self.assertEqual(diagnostic['name'], 'TypeError')
        self.assertEqual(diagnostic['message'], 'raw type failure')
        self.assertIn('TypeError: raw type failure', diagnostic['stack'])

    def test_broken_stderr_does_not_change_mapping_or_caller_failure(self):
        for error_code in ('EPIPE', 'EIO'):
            with self.subTest(error_code=error_code):
                result = self.evaluate(
                    self.source_for('candidate'), 'new RangeError("raw range failure")',
                    '1', error_code)
                self.assertEqual(result.returncode, 1, result.stderr)
                output = json.loads(result.stdout)
                self.assertEqual(
                    output['result'],
                    'Error: the machine stack overflowed (a deep recursion, or a literal too large to expand)')
                self.assertEqual(output['exitCode'], 1)
                self.assertEqual(output['writes'], [])


if __name__ == '__main__':
    unittest.main()
