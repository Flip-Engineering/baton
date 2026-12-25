#!/usr/bin/env python3
"""Record completed unittest outcomes during the native suite and compare trees.

A test that gives no result within BATON2_TEST_SECONDS is interrupted and recorded with the
failure type "timeout"; the tests after it run. A class or module fixture has
BATON2_FIXTURE_SECONDS. Target jobs of runs 47483073212, 47483867743 and 47481358870 each held
a Linux runner for 8 to 16 hours in one root-wake.py test that waits for a process that never
exits. The longest test without a timeout in 146 recorded runs of the selected files on the
Linux runner host took under 45 seconds, so the test limit defaults to 300 seconds. A class
fixture may build a native fixture through the shared compile queue; one such build took 65
minutes on that host, so the fixture limit defaults to 7200 seconds.
"""
import hashlib
import json
import os
import pathlib
import runpy
import shlex
import signal
import sys
import traceback
import unittest
import unittest.suite

SELECTED = (
    'root-wake.py', 'coordinator.py', 'receive.py', 'turn.py',
    'receive-output.py', 'fixed-coordinator.py',
    'agent-actions.py', 'agent-input.py', 'measure.py', 'urgent.py', 'range.py', 'handoff.py',
    'claims.py', 'review.py', 'sealed.py', 'conductor-rest.py', 'structure.py', 'experiment.py', 'propose.py',
    'task-start.py', 'mcp-command.py',
    'mcp-contract.py', 'mcp-root.py', 'stop-hook-entry.py', 'completion-identity.py',
    'control.py', 'control-identity.py', 'configure.py', 'account-credits.py',
    'account-provider-reference.py',
    'omp-completion-extension.py', 'package-licenses.py', 'stop.py', 'stop-dsh.py',
    'root-channel.py', 'root-inbox-delivery.py', 'launch-store-retained.py', 'pending-guidance-replay.py',
    'receive-notice-memory.py',
    'test_compile_queue_history_group.py', 'test_compile_queue_history_fallback.py',
)


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + '\n')


def shim(directory, output):
    directory.mkdir(parents=True, exist_ok=False)
    argv = [sys.executable, str(pathlib.Path(__file__).resolve()), 'observe', str(output.resolve()), '--']
    executable = directory / 'python3'
    executable.write_text('#!/bin/sh\nexec ' + ' '.join(shlex.quote(value) for value in argv) + ' "$@"\n')
    executable.chmod(0o755)


class TestTimeout(Exception):
    """The test gave no result within the time the recorder allows one test."""


def failure_type(text, default):
    return 'timeout' if 'TestTimeout: no result within' in text else default


def limit_tests():
    """Interrupt a test or fixture that gives no result within its limit. Returns the undo."""
    if not hasattr(signal, 'SIGALRM'):
        return lambda: None
    seconds = int(os.environ.get('BATON2_TEST_SECONDS', '300'))
    fixture_seconds = int(os.environ.get('BATON2_FIXTURE_SECONDS', '7200'))
    current = [seconds]

    def on_alarm(signum, frame):
        # Cleanup after the interrupted test gets the same time again.
        signal.alarm(current[0])
        raise TestTimeout('no result within %d seconds' % current[0])

    def limited(original, allowed):
        def run(*args, **kwargs):
            before = current[0]
            current[0] = allowed
            # A test that runs another test inside its body keeps the time it had left.
            remaining = signal.alarm(allowed)
            try:
                return original(*args, **kwargs)
            finally:
                signal.alarm(remaining)
                current[0] = before
        return run

    fixtures = ('_handleClassSetUp', '_tearDownPreviousClass', '_handleModuleFixture', '_handleModuleTearDown')
    originals = [(unittest.TestCase, 'run', unittest.TestCase.run)]
    originals.extend((unittest.suite.TestSuite, name, getattr(unittest.suite.TestSuite, name)) for name in fixtures)
    handler = signal.signal(signal.SIGALRM, on_alarm)
    unittest.TestCase.run = limited(unittest.TestCase.run, seconds)
    for name in fixtures:
        setattr(unittest.suite.TestSuite, name, limited(getattr(unittest.suite.TestSuite, name), fixture_seconds))

    def undo():
        signal.alarm(0)
        for owner, name, original in originals:
            setattr(owner, name, original)
        signal.signal(signal.SIGALRM, handler)
    return undo


def run_row(result, expected):
    failures = [(test.id(), failure_type(text, 'assertion')) for test, text in result.failures]
    failures.extend((test.id(), failure_type(text, 'error')) for test, text in result.errors)
    failures.extend((test.id(), 'unexpected-success') for test in result.unexpectedSuccesses)
    return {'expected_tests': expected, 'tests_run': result.testsRun, 'failures': failures,
            'skipped': [test.id() for test, _ in result.skipped],
            'expected_failures': [test.id() for test, _ in result.expectedFailures]}


def observe(output, argv):
    if argv[:1] == ['--']:
        argv = argv[1:]
    selected = {str(pathlib.Path('bend2/test', name).resolve()): name for name in SELECTED}
    path = pathlib.Path(argv[0]).resolve() if argv and argv[0].endswith('.py') else None
    if path is None or str(path) not in selected or not path.is_file():
        os.execv(sys.executable, [sys.executable, *argv])
    name = selected[str(path)]
    document = {'file': 'bend2/test/' + name, 'argv': argv,
                'test_contract_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'runs': []}
    original = unittest.TextTestRunner.run

    def record(runner, suite):
        expected = suite.countTestCases()
        result = original(runner, suite)
        document['runs'].append(run_row(result, expected))
        return result

    unittest.TextTestRunner.run = record
    unlimited = limit_tests()
    sys.path[0] = str(path.parent)
    sys.argv = argv
    status = 0
    try:
        runpy.run_path(str(path), run_name='__main__')
    except SystemExit as error:
        status = error.code if isinstance(error.code, int) else int(error.code is not None)
    except BaseException:
        traceback.print_exc()
        status = 1
    finally:
        unlimited()
        unittest.TextTestRunner.run = original
        failures = [failure for row in document['runs'] for failure in row['failures']]
        document['exit_code'] = status
        document['judged'] = bool(document['runs']) and all(
            row['expected_tests'] > 0 and row['tests_run'] == row['expected_tests'] and not row['skipped']
            for row in document['runs'])
        document['judged'] = document['judged'] and (
            (status == 0 and not failures) or (status == 1 and bool(failures)))
        write(output / (name + '.json'), document)
    raise SystemExit(status)


def compare(candidate, target, output):
    rows = []
    accepted = True
    for name in SELECTED:
        row = {'file': 'bend2/test/' + name, 'judged': False}
        try:
            current = json.loads((candidate / (name + '.json')).read_text())
            before = json.loads((target / (name + '.json')).read_text())
            assert current['file'] == before['file'] == row['file']
            assert current['test_contract_sha256'] == before['test_contract_sha256']
            assert current['judged'] and before['judged']
            assert [run['expected_tests'] for run in current['runs']] == [run['expected_tests'] for run in before['runs']]
            current_failures = {(row['file'], test, kind) for run in current['runs'] for test, kind in run['failures']}
            target_failures = {(row['file'], test, kind) for run in before['runs'] for test, kind in run['failures']}
            row.update(judged=True, new_failures=sorted(current_failures - target_failures),
                       inherited_failures=sorted(current_failures & target_failures),
                       repaired_failures=sorted(target_failures - current_failures),
                       candidate=current, target=before)
            accepted = accepted and not row['new_failures']
        except (OSError, ValueError, KeyError, AssertionError) as error:
            row['cause'] = repr(error)
            accepted = False
        rows.append(row)
    write(output, {'status': 'accepted' if accepted else 'refused', 'files': rows})
    raise SystemExit(0 if accepted else 1)


def main():
    mode, *argv = sys.argv[1:]
    if mode == 'shim' and len(argv) == 2:
        shim(pathlib.Path(argv[0]), pathlib.Path(argv[1]))
    elif mode == 'observe':
        output, *arguments = argv
        observe(pathlib.Path(output), arguments)
    elif mode == 'compare' and len(argv) == 3:
        compare(*(pathlib.Path(value) for value in argv))
    else:
        raise SystemExit('usage: record-native-checks.py shim DIR RESULTS | observe RESULTS -- ARGS | compare CANDIDATE TARGET RESULT')


if __name__ == '__main__':
    main()
