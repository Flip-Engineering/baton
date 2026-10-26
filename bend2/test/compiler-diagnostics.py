import json
import os
import pathlib
import shutil
import subprocess
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
MAIN = pathlib.Path(os.environ.get(
    'BEND_COMPILER_MAIN', ROOT / 'bend2' / 'compiler' / 'upstream' / 'main.ts'))
BUN = os.environ.get('BUN') or shutil.which('bun')


class CompilerDiagnostics(unittest.TestCase):
    def run_book_err(self, expression, diagnostics=None):
        if not BUN:
            self.skipTest('Bun is required to import the compiler source')
        module = MAIN.resolve().as_uri()
        script = (
            f'import {{ book_err }} from {json.dumps(module)};\n'
            f'process.stdout.write(book_err({expression}));\n'
        )
        env = os.environ.copy()
        env.pop('BEND_COMPILER_DIAGNOSTICS', None)
        if diagnostics is not None:
            env['BEND_COMPILER_DIAGNOSTICS'] = diagnostics
        return subprocess.run(
            [BUN, '--eval', script], capture_output=True, text=True, env=env,
            check=False)

    def test_default_range_error_keeps_user_message_and_is_silent(self):
        result = self.run_book_err('new RangeError("raw range failure")')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            'Error: the machine stack overflowed (a deep recursion, or a'
            ' literal too large to expand)')
        self.assertEqual(result.stderr, '')

    def test_diagnostics_include_raw_range_error_before_user_mapping(self):
        result = self.run_book_err(
            'new RangeError("raw range failure")', diagnostics='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            'Error: the machine stack overflowed (a deep recursion, or a'
            ' literal too large to expand)')
        diagnostic = json.loads(result.stderr.removeprefix(
            'Compiler exception: ').strip())
        self.assertEqual(diagnostic['name'], 'RangeError')
        self.assertEqual(diagnostic['message'], 'raw range failure')
        self.assertIn('RangeError: raw range failure', diagnostic['stack'])

    def test_diagnostics_preserve_non_range_error_and_user_mapping(self):
        result = self.run_book_err(
            'new TypeError("raw type failure")', diagnostics='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'TypeError: raw type failure')
        diagnostic = json.loads(result.stderr.removeprefix(
            'Compiler exception: ').strip())
        self.assertEqual(diagnostic['name'], 'TypeError')
        self.assertEqual(diagnostic['message'], 'raw type failure')
        self.assertIn('TypeError: raw type failure', diagnostic['stack'])


if __name__ == '__main__':
    unittest.main()
