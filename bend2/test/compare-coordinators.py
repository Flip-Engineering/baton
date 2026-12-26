"""Check native status, comparison assertions and helper completion.

Historical production integration runs explicitly through
external/compare-original.py with --old-repo, --old-ref and --output.
"""
import copy
import hashlib
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import harness_commands

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'
SPEC = importlib.util.spec_from_file_location('comparison_driver',
                                            ROOT / 'bend2/scripts/compare-coordinators.py')
DRIVER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DRIVER)


class NativeStatus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.path = pathlib.Path(cls.temp.name)
        cls.db = cls.path / 'state.db'
        cls.repo = cls.path / 'repo'
        for args in (['git', 'init', '-q', '-b', 'main', str(cls.repo)],
                     ['git', '-C', str(cls.repo), 'config', 'user.email', 'fixture@example.invalid'],
                     ['git', '-C', str(cls.repo), 'config', 'user.name', 'Comparison fixture']):
            subprocess.run(args, check=True, capture_output=True)
        (cls.repo / 'seed.txt').write_text('seed\n')
        subprocess.run(['git', '-C', str(cls.repo), 'add', 'seed.txt'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(cls.repo), 'commit', '-qm', 'Create status fixture'],
                       check=True, capture_output=True)
        commands = mock.patch.dict(os.environ, PATH=harness_commands.path(cls.path))
        commands.start()
        cls.addClassCleanup(commands.stop)
        base = subprocess.check_output(['git', '-C', str(cls.repo), 'rev-parse', 'HEAD'],
                                       text=True).strip()
        cls.call('attach', 'root', 'fixture-root', 'root-login', '')
        cls.call('role', 'root', 'principal-conductor')
        cls.expected = {'root': {
            'id': 'root', 'parent': None, 'harness': 'fixture-root', 'model': '', 'effort': '',
            'native': 'root-login', 'observedHarness': '', 'observedModel': '', 'observedEffort': '',
            'endpoint': '', 'endpointArgv': None, 'workspace': '', 'branch': '', 'base': '', 'kind': 'player', 'role': 'principal-conductor',
        }}
        for ident, parent, harness, model, effort in (
                ('alpha', 'root', 'omp', 'requested-alpha', 'high'),
                ('beta', 'alpha', 'fixture-beta', 'requested-beta', 'low')):
            workspace = str(cls.path / ident)
            branch = ident + '-branch'
            cls.call('recruit', ident, parent, harness, model, effort,
                     str(cls.repo), branch, workspace, base)
            cls.call('connect', ident, '', json.dumps(['/usr/bin/true', ident]))
            observed = {'native': ident + '-login', 'observedHarness': 'observed-' + harness,
                        'observedModel': 'observed-' + model, 'observedEffort': 'medium'}
            cls.call('bind', ident, observed['native'], observed['observedHarness'],
                     observed['observedModel'], observed['observedEffort'])
            cls.expected[ident] = {
                'id': ident, 'parent': parent, 'harness': harness, 'model': model, 'effort': effort,
                **observed, 'endpoint': '', 'endpointArgv': None, 'workspace': workspace, 'branch': branch, 'base': base, 'kind': 'player', 'role': 'associate-conductor' if ident == 'alpha' else 'player',
            }
        cls.call('role', 'alpha', 'associate-conductor')
        cls.call('report', 'alpha-report-1', 'alpha', 'Full Unicode λ report\n')
        cls.call('report', 'alpha-report-2', 'alpha', 'Second root report')
        cls.call('report', 'beta-report', 'beta', 'Report to the immediate parent')
        for sender, messages in (
                ('root', [('alpha-guide', 'alpha', 'Review the task')]),
                ('alpha', [('beta-guide-1', 'beta', 'Continue'),
                           ('beta-guide-2', 'beta', 'Check the result')])):
            result = subprocess.run([str(EXE), str(cls.db), 'message-batch-file', sender, '-'],
                                    input=json.dumps([{'id': ident, 'recipient': recipient,
                                                       'kind': 'guidance', 'body': body}
                                                      for ident, recipient, body in messages]),
                                    capture_output=True, text=True)
            if result.returncode:
                raise AssertionError(result.stdout + result.stderr)
            admitted = json.loads(result.stdout)
            if len(admitted) != len(messages):
                raise AssertionError(admitted)
            for admission, (ident, recipient, body) in zip(admitted, messages):
                if admission['admission']['status'] != 'admitted':
                    raise AssertionError(admission)
                stored = cls.call('delivery', ident)
                expected = (ident, sender, recipient, 'guidance', body, None)
                actual = tuple(stored[key] for key in ('id', 'sender', 'recipient', 'kind', 'body', 'receipt'))
                if actual != expected:
                    raise AssertionError((actual, expected))
        cls.before_metadata = copy.deepcopy(cls.expected)
        for ident in ('alpha', 'beta'):
            argv = ['/usr/bin/true', ident]
            cls.before_metadata[ident].update(endpoint=json.dumps(argv), endpointArgv=argv)
        cls.before_read = cls.call('status')
        cls.call('as', 'root', 'read', 'alpha-report-1')
        cls.call('as', 'alpha', 'read', 'alpha-guide')
        for ident in cls.expected:
            endpoint = json.dumps(['/usr/bin/true', ident])
            cls.call('connect', ident, cls.expected[ident]['native'], endpoint)
            cls.expected[ident]['endpoint'] = endpoint
            cls.expected[ident]['endpointArgv'] = json.loads(endpoint)
        cls.pending = {'root': 1, 'alpha': 1, 'beta': 2}
        cls.valid = cls.call('status')

    @classmethod
    def call(cls, *args):
        result = subprocess.run([str(EXE), str(cls.db), *map(str, args)],
                                capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stderr)
        return json.loads(result.stdout)

    def test_production_status_keeps_metadata_and_counts_only_unaccepted_input(self):
        DRIVER.assert_bend_status(self.before_read, self.before_metadata,
                                  {'root': 2, 'alpha': 2, 'beta': 2})
        DRIVER.assert_bend_status(self.valid, self.expected, self.pending)
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        again = self.call('status')
        DRIVER.assert_bend_status(again, self.expected, self.pending)
        self.assertEqual(again, self.valid)
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), before)
        players = self.call('players')
        self.assertEqual({row['id'] for row in players}, {'root', 'alpha', 'beta'})
        self.assertEqual({row['latestReportId'] for row in players},
                         {None, 'alpha-report-2', 'beta-report'})

    def test_missing_extra_and_duplicate_sessions_are_refused(self):
        responses = [self.valid[1:], self.valid + [copy.deepcopy(self.valid[0])]]
        extra = copy.deepcopy(self.valid)
        extra[0]['id'] = 'unknown-session'
        responses.append(extra)
        for response in responses:
            with self.subTest(identities=[row['id'] for row in response]):
                with self.assertRaises(AssertionError):
                    DRIVER.assert_bend_status(response, self.expected, self.pending)

    def test_missing_nullable_field_and_incorrect_metadata_are_refused(self):
        response = copy.deepcopy(self.valid)
        del next(row for row in response if row['id'] == 'root')['parent']
        with self.assertRaises(AssertionError):
            DRIVER.assert_bend_status(response, self.expected, self.pending)
        changes = {'parent': 'root', 'harness': 'wrong-harness', 'model': 'wrong-model',
                   'effort': 'high', 'native': 'wrong-login', 'observedHarness': 'wrong-observation',
                   'observedModel': 'wrong-observation', 'observedEffort': 'low',
                   'endpoint': '', 'endpointArgv': ['wrong-argv'], 'workspace': str(self.path / 'alpha'),
                   'branch': 'alpha-branch', 'base': 'wrong-base'}
        for field, value in changes.items():
            with self.subTest(field=field):
                response = copy.deepcopy(self.valid)
                next(row for row in response if row['id'] == 'beta')[field] = value
                with self.assertRaises(AssertionError):
                    DRIVER.assert_bend_status(response, self.expected, self.pending)

    def test_incorrect_pending_counts_are_refused_per_recipient(self):
        for value in (0, '1', True):
            with self.subTest(value=value):
                response = copy.deepcopy(self.valid)
                next(row for row in response if row['id'] == 'root')['pending'] = value
                with self.assertRaises(AssertionError):
                    DRIVER.assert_bend_status(response, self.expected, self.pending)
        response = copy.deepcopy(self.valid)
        next(row for row in response if row['id'] == 'alpha')['pending'] = 2
        next(row for row in response if row['id'] == 'beta')['pending'] = 1
        with self.assertRaises(AssertionError):
            DRIVER.assert_bend_status(response, self.expected, self.pending)


class OriginalStatusContract(unittest.TestCase):
    def test_participant_identity_and_parked_guidance_corruptions_are_refused(self):
        players = {'worker-0', 'worker-1'}
        guides = {'guide-0': ('worker-0', 'First guidance'),
                  'guide-1': ('worker-1', 'Second guidance')}
        answer = {'projection': 'participants', 'participants': [
            {'participantId': ident, 'parentId': None, 'route': None,
             'guidance': [{'messageId': 'guide-' + ident[-1],
                           'delivery': {'state': 'parked'}}]}
            for ident in sorted(players)
        ]}
        DRIVER.assert_original_status(answer, players, guides)
        changes = []
        wrong = copy.deepcopy(answer)
        wrong['projection'] = 'contributions'
        changes.append(wrong)
        wrong = copy.deepcopy(answer)
        wrong['participants'].append(copy.deepcopy(wrong['participants'][0]))
        changes.append(wrong)
        wrong = copy.deepcopy(answer)
        wrong['participants'].pop()
        changes.append(wrong)
        wrong = copy.deepcopy(answer)
        wrong['participants'][0]['guidance'][0]['delivery']['state'] = 'delivered'
        changes.append(wrong)
        wrong = copy.deepcopy(answer)
        left, right = wrong['participants']
        left['guidance'], right['guidance'] = right['guidance'], left['guidance']
        changes.append(wrong)
        for response in changes:
            with self.subTest(response=response), self.assertRaises(AssertionError):
                DRIVER.assert_original_status(response, players, guides)


class HelperCompletion(unittest.TestCase):
    def test_failed_launch_closes_the_owned_stderr_handle(self):
        with tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2') as temp:
            path = pathlib.Path(temp)
            handles = []
            launch = subprocess.Popen

            def capture_stderr(*args, **kwargs):
                handles.append(kwargs['stderr'])
                return launch(*args, **kwargs)

            try:
                with mock.patch.object(DRIVER.subprocess, 'Popen', capture_stderr):
                    with self.assertRaises(FileNotFoundError):
                        DRIVER.Old(str(path / 'missing-executable'), ROOT, path / 'store',
                                   1, path, os.environ.copy())
                self.assertTrue(handles)
                self.assertTrue(all(handle.closed for handle in handles))
            finally:
                for handle in handles:
                    handle.close()

    def test_subprocess_completion_preserves_success_and_complete_error_output(self):
        result = DRIVER.execute([sys.executable, '-c', "print('Completed Unicode λ')"])
        self.assertEqual(result.stdout.decode().strip(), 'Completed Unicode λ')
        stderr = 'Failure starts here\n' + 'x' * 6000 + '\nFailure ends here\n'
        with self.assertRaises(RuntimeError) as caught:
            DRIVER.execute([sys.executable, '-c',
                            'import sys; sys.stderr.write(' + repr(stderr) + '); sys.exit(7)'])
        self.assertIn('exited 7', str(caught.exception))
        self.assertIn(stderr, str(caught.exception))

    def test_startup_eof_and_invalid_greeting_close_owned_processes_and_handles(self):
        fixtures = {
            'eof': ("import sys\nsys.stderr.write('Startup fixture failed\\n')\nsys.exit(9)\n",
                    'stdout reached EOF', 9),
            'invalid-greeting': ("import sys\nprint('{\"ready\": false}', flush=True)\nsys.stdin.read()\n",
                                 'did not become ready', 0),
        }
        for name, (source, error, exit_code) in fixtures.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2') as temp:
                path = pathlib.Path(temp)
                helper = path / 'helper.py'
                helper.write_text(source)
                processes = []
                launch = subprocess.Popen

                def capture_process(*args, **kwargs):
                    process = launch(*args, **kwargs)
                    processes.append((process, kwargs['stderr']))
                    return process

                try:
                    with mock.patch.object(DRIVER, 'HELPER', helper), \
                            mock.patch.object(DRIVER.subprocess, 'Popen', capture_process):
                        with self.assertRaisesRegex(RuntimeError, error) as caught:
                            DRIVER.Old(sys.executable, ROOT, path / 'store', 1, path, os.environ.copy())
                    process, stderr = processes[0]
                    self.assertEqual(process.returncode, exit_code)
                    self.assertTrue(process.stdin.closed)
                    self.assertTrue(process.stdout.closed)
                    self.assertTrue(stderr.closed)
                    if name == 'eof':
                        self.assertIn(str(stderr.name), str(caught.exception))
                        self.assertEqual(pathlib.Path(stderr.name).read_text(), 'Startup fixture failed\n')
                finally:
                    for process, stderr in processes:
                        if not process.stdin.closed:
                            process.stdin.close()
                        process.wait()
                        process.stdout.close()
                        stderr.close()


if __name__ == '__main__':
    unittest.main()
