#!/usr/bin/env python3
"""Check cleanup ownership for settled native-suite runs."""
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'bend2/scripts/check-native-parallel.py'
SPEC = importlib.util.spec_from_file_location('check_native_parallel', SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class NativeSuiteCleanupTest(unittest.TestCase):
    def test_process_group_probe_requires_an_empty_group(self):
        with patch.object(MODULE.os, 'killpg', side_effect=ProcessLookupError):
            self.assertFalse(MODULE.process_group_exists(123))
        with patch.object(MODULE.os, 'killpg', return_value=None):
            self.assertTrue(MODULE.process_group_exists(123))
        with patch.object(MODULE.os, 'killpg', side_effect=PermissionError):
            self.assertTrue(MODULE.process_group_exists(123))

    def test_a_suite_that_never_ends_is_stopped_and_names_its_wait(self):
        with tempfile.TemporaryDirectory() as name:
            stderr = Path(name) / 'stderr'
            waiting = 'import time\ndef eventually():\n    while True: time.sleep(.01)\neventually()\n'
            with stderr.open('wb') as output:
                child = subprocess.Popen([sys.executable, '-c', waiting], stderr=output, start_new_session=True,
                                         env=dict(os.environ, PYTHONFAULTHANDLER='1'))
                code, limit_reached = MODULE.wait_for_suite(child, 1)
            self.assertTrue(limit_reached)
            self.assertNotEqual(code, 0)
            self.assertFalse(MODULE.process_group_exists(child.pid))
            self.assertIn('in eventually', stderr.read_text())

    def test_a_suite_that_ends_keeps_its_own_exit_code(self):
        child = subprocess.Popen([sys.executable, '-c', 'raise SystemExit(3)'], start_new_session=True)
        self.assertEqual(MODULE.wait_for_suite(child, 60), (3, False))

    def test_success_removes_only_owned_scratch_and_keeps_results(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            work = root / 'native-suites-owned'
            ipc = root / 'b2-native-owned'
            output = root / 'durable-results'
            work.mkdir()
            (work / 'seed').mkdir()
            (work / '0').mkdir()
            ipc.mkdir()
            output.mkdir()
            (output / 'results.json').write_text('{"suite": "passed"}\n')
            (output / 'native-context.jsonl').write_text('{"event": "preserved"}\n')
            sibling = root / 'native-suites-unrelated'
            sibling.mkdir()
            (sibling / 'sentinel').write_text('keep')

            cleaned = MODULE.cleanup_successful_run(work, ipc, True)

            self.assertTrue(cleaned)
            self.assertFalse(work.exists())
            self.assertFalse(ipc.exists())
            self.assertEqual((output / 'results.json').read_text(), '{"suite": "passed"}\n')
            self.assertEqual((output / 'native-context.jsonl').read_text(),
                             '{"event": "preserved"}\n')
            self.assertEqual((sibling / 'sentinel').read_text(), 'keep')

    def test_failed_run_preserves_owned_scratch(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            work = root / 'native-suites-owned'
            ipc = root / 'b2-native-owned'
            work.mkdir()
            ipc.mkdir()
            (work / 'seed').mkdir()

            cleaned = MODULE.cleanup_successful_run(work, ipc, False)

            self.assertFalse(cleaned)
            self.assertTrue((work / 'seed').is_dir())
            self.assertTrue(ipc.is_dir())

    def make_repository(self, root, check_native=''):
        (root / 'bend2/test').mkdir(parents=True, exist_ok=True)
        (root / 'bend2/scripts').mkdir()
        (root / 'bend2/scripts/check-native.sh').write_text(check_native)
        (root / '.scratch/bend2').mkdir(parents=True)
        (root / '.gitignore').write_text('.scratch/\n')
        (root / 'bend2/test/one.py').write_text('print("fixture")\n')
        for name in MODULE.BUILT_ARTIFACTS:
            (root / '.scratch/bend2' / name).write_text(name)
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(root)], check=True)
        subprocess.run(['git', '-C', str(root), 'config', 'user.name', 'Fixture'], check=True)
        subprocess.run(['git', '-C', str(root), 'config', 'user.email',
                        'fixture@example.invalid'], check=True)
        subprocess.run(['git', '-C', str(root), 'add', '.gitignore', 'bend2'], check=True)
        subprocess.run(['git', '-C', str(root), 'commit', '-q', '-m', 'fixture'], check=True)

    def run_main_fixture(self, root, environment, return_code, remaining_process_group=False):
        real_popen = subprocess.Popen

        class FinishedProcess:
            pid = 2147483000

            def __init__(self, argv):
                self.argv = argv

            def wait(self, timeout=None):
                return return_code(self.argv) if callable(return_code) else return_code

        def fake_popen(argv, *args, **kwargs):
            if not kwargs.get('start_new_session'):
                return real_popen(argv, *args, **kwargs)
            env = kwargs['env']
            destination = Path(env['FINAL_NATIVE_CONTEXT_EVIDENCE'])
            (destination / 'fixture.json').write_text(json.dumps({'argv': argv}))
            return FinishedProcess(argv)

        stream = io.StringIO()
        with patch.object(MODULE, 'ROOT', root), \
                patch.object(MODULE, 'process_group_exists',
                             return_value=remaining_process_group), \
                patch.object(MODULE.subprocess, 'Popen', side_effect=fake_popen), \
                patch.object(sys, 'argv', ['check-native-parallel.py', sys.executable]), \
                patch.dict(os.environ, environment, clear=False), redirect_stdout(stream):
            for key in ('BATON2_LINUX_RUN',):
                if key not in environment:
                    os.environ.pop(key, None)
            result = MODULE.main()
        rows = [json.loads(line) for line in stream.getvalue().splitlines()]
        return result, rows[-1]

    def test_main_without_run_keeps_results_and_cleans_owned_trees(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / 'repository'
            root.mkdir()
            self.make_repository(root)
            result, summary = self.run_main_fixture(root, {}, 0)

            self.assertEqual(result, 0)
            self.assertEqual(summary['scratch_cleanup'], 'removed')
            self.assertFalse(Path(summary['work']).exists())
            self.assertTrue(Path(summary['results']).is_file())
            evidence_root = Path(summary['results']).parent
            rows = json.loads(Path(summary['results']).read_text())
            self.assertTrue(rows)
            for row in rows:
                native = Path(row['native_evidence'])
                self.assertTrue(native.is_dir())
                self.assertTrue((native / 'fixture.json').is_file())
                self.assertTrue(Path(row['stdout']).is_file())
            self.assertEqual(evidence_root.parent, root / '.scratch/bend2')

    def test_main_leaves_out_the_suites_that_check_native_runs_whole(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / 'repository'
            root.mkdir()
            (root / 'bend2/test').mkdir(parents=True)
            for suite in ('serial.py', 'argument.py', 'selected.py'):
                (root / 'bend2/test' / suite).write_text('print("fixture")\n')
            self.make_repository(root, """"$PYTHON3" bend2/test/serial.py
"$PYTHON3" bend2/test/argument.py "$root/.scratch/bend2/usage-read"
BATON2_EXE="$root/.scratch/bend2/baton2" "$PYTHON3" bend2/test/selected.py \\
  Stop.test_first \\
  Stop.test_second
""")
            result, summary = self.run_main_fixture(root, {}, 0)

            self.assertEqual(result, 0)
            labels = {row['label'] for row in json.loads(Path(summary['results']).read_text())
                      if row['label'].endswith('.py')}
            self.assertEqual(labels, {'one.py', 'selected.py'})

    def test_main_external_output_and_failed_suite_preserve_work(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / 'repository'
            run = Path(name) / 'run'
            (run / 'evidence').mkdir(parents=True)
            root.mkdir()
            self.make_repository(root)
            result, summary = self.run_main_fixture(root, {'BATON2_LINUX_RUN': str(run)}, 1)

            self.assertEqual(result, 1)
            self.assertEqual(summary['scratch_cleanup'], 'preserved')
            self.assertTrue(Path(summary['work']).is_dir())
            # Packaging in a test copy reads these two helpers from the copy's build directory.
            for helper in ('claude-credit-observe', 'api-key-exec'):
                self.assertTrue((Path(summary['work']) / 'seed/.scratch/bend2' / helper).is_file(), helper)
            self.assertTrue(Path(summary['results']).is_file())
            rows = json.loads(Path(summary['results']).read_text())
            self.assertTrue(rows)
            for row in rows:
                self.assertTrue(Path(row['native_evidence']).is_dir())
                self.assertTrue((Path(row['native_evidence']) / 'fixture.json').is_file())

    def test_main_with_a_failed_suite_keeps_only_that_suites_copy(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / 'repository'
            root.mkdir()
            (root / 'bend2/test').mkdir(parents=True)
            (root / 'bend2/test/fails.py').write_text('print("fixture")\n')
            self.make_repository(root)
            result, summary = self.run_main_fixture(
                root, {}, lambda argv: int(argv[-1].endswith('fails.py')))

            self.assertEqual(result, 1)
            self.assertEqual(summary['failures'], 1)
            self.assertEqual(summary['scratch_cleanup'], 'preserved')
            work = Path(summary['work'])
            rows = {row['label']: row for row in json.loads(Path(summary['results']).read_text())}
            self.assertTrue(Path(rows['fails.py']['cwd']).is_dir())
            self.assertFalse(Path(rows['one.py']['cwd']).exists())
            self.assertEqual({entry.name for entry in work.iterdir()},
                             {'seed', Path(rows['fails.py']['cwd']).parent.name})
            for row in rows.values():
                self.assertTrue((Path(row['native_evidence']) / 'fixture.json').is_file())

    def test_main_preserves_work_when_a_child_process_group_remains(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / 'repository'
            run = Path(name) / 'run'
            (run / 'evidence').mkdir(parents=True)
            root.mkdir()
            self.make_repository(root)
            result, summary = self.run_main_fixture(
                root, {'BATON2_LINUX_RUN': str(run)}, 0, remaining_process_group=True)

            self.assertEqual(result, 1)
            self.assertEqual(summary['scratch_cleanup'], 'preserved')
            self.assertTrue(Path(summary['work']).is_dir())
            rows = json.loads(Path(summary['results']).read_text())
            self.assertTrue(rows)
            self.assertTrue(all(row['process_group_empty'] is False for row in rows))
            self.assertTrue(all(row['child_exit_code'] == 0 for row in rows))


if __name__ == '__main__':
    unittest.main()
