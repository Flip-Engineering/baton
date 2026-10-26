#!/usr/bin/env python3
"""Fast contract tests for admission of Bend check-only requests."""
import importlib.util
import json
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
DRIVER_PATH = ROOT / '.github/scripts/queue-native-checks.py'
SPEC = importlib.util.spec_from_file_location('queue_native_checks', DRIVER_PATH)
DRIVER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DRIVER)


class QueueNativeCheckPhaseTests(unittest.TestCase):
    def test_check_only_uses_check_phase_without_artifacts_and_keeps_argv(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            run = root / 'run'
            run.mkdir()
            compiler = root / 'bend'
            compiler.write_text('#!/bin/sh\nexit 0\n')
            compiler.chmod(0o755)
            entry = root / 'bend2/src/coordinator/laws.bend'
            entry.parent.mkdir(parents=True)
            entry.write_text('def laws(): 0\n')
            config = {'run': str(run), 'bend': str(compiler), 'state': str(root / 'state')}
            (run / 'queue-config.json').write_text(json.dumps(config))
            command = [str(compiler), str(entry), '--check-only']
            captured = {}

            def submit(config_value, directory, options, argv, key_only):
                captured.update(config=config_value, directory=directory, options=options,
                                argv=argv, key_only=key_only)
                return 23

            previous_cwd = Path.cwd()
            os.chdir(root)
            try:
                with patch.dict(os.environ, {'BATON2_NATIVE_QUEUE': str(run / 'queue-config.json')}), \
                     patch.object(DRIVER, 'submit', side_effect=submit):
                    result = DRIVER.compiler('bend', command)
            finally:
                os.chdir(previous_cwd)

            self.assertEqual(result, 23)
            self.assertEqual(captured['argv'], command)
            self.assertFalse(captured['key_only'])
            self.assertIn('--kind', captured['options'])
            self.assertEqual(captured['options'][captured['options'].index('--kind') + 1], 'check')
            self.assertEqual(captured['options'][captured['options'].index('--source-root') + 1], str(root))
            self.assertEqual(captured['options'][captured['options'].index('--entry') + 1],
                             'bend2/src/coordinator/laws.bend')
            self.assertEqual(captured['options'][captured['options'].index('--compiler') + 1], str(compiler))
            self.assertNotIn('--artifact', captured['options'])

    def test_submit_preserves_environment_and_compiler_failure_result(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            run = root / 'run'
            run.mkdir()
            client = root / 'fake-client'
            client.write_text(
                '#!/usr/bin/env python3\n'
                'import os, sys\n'
                'if "key" in sys.argv:\n'
                '    print("a" * 64)\n'
                'else:\n'
                '    open(os.environ["QUEUE_CLIENT_ENV"], "w").write(os.environ.get("BEND_NO_TELEMETRY", ""))\n'
                '    print("check compiler failed", file=sys.stderr)\n'
                '    raise SystemExit(29)\n')
            client.chmod(0o755)
            environment_file = root / 'child-environment'
            config = {'run': str(run), 'client': str(client), 'state': str(root / 'state')}
            command = [str(root / 'bend'), '--check-only', str(root / 'laws.bend')]
            error_output = io.StringIO()
            with patch.dict(os.environ, {'BEND_NO_TELEMETRY': '1',
                                         'QUEUE_CLIENT_ENV': str(environment_file)}), \
                 patch('sys.stderr', error_output):
                result = DRIVER.submit(config, run, ['--kind', 'check'], command)

            request = json.loads((run / 'request.json').read_text())
            self.assertEqual(result, 29)
            self.assertEqual(request['command'], command)
            self.assertEqual(request['exit_code'], 29)
            self.assertEqual(environment_file.read_text(), '1')
            self.assertIn('check compiler failed', error_output.getvalue())


if __name__ == '__main__':
    unittest.main()
