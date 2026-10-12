"""Passive custody observation across public read surfaces (issue #712).

Authored for remote admission against the built candidate binary. Named
reads (session, player) and visibility-admitted collections (players,
orchestra, status, including --pretty) carry execution.observation with
the same baton.attempt-observation.v1 envelope attempt-custody returns.
Each case asserts what the reader sees and that the recorded execution
row stays untouched. Live-native and generation-reuse boundaries live in
custody-lifecycle-observation.py; the directory shapes here need no live
process. No production state is touched.
"""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from custody_fixture import CustodyFixture


class CustodyObservation(CustodyFixture):
    def surface(self, command, session='worker'):
        payload = self.cli(*command)
        if command[0] == 'orchestra':
            payload = payload['players']
        if isinstance(payload, list):
            payload = next(item for item in payload if item['id'] == session)
        return payload['execution']

    def test_absent_directory_presents_uncertainty_without_terminalizing(self):
        self.ensure_no_owner()
        gone = str(self.root / 'retained-gone')
        self.row(directory=gone)
        for command in (('players',), ('orchestra',), ('session', 'worker'),
                        ('player', 'worker')):
            with self.subTest(command=command):
                execution = self.surface(command)
                self.assertEqual(execution['recordedPhase'], 'running')
                self.assertEqual(execution['recordedStatus'], '')
                observation = execution['observation']
                self.assertEqual(observation['schema'],
                                 'baton.attempt-observation.v1')
                self.assertEqual(observation['recordedExecution']['directory'],
                                 gone)
                self.assertEqual(observation['binding']['directory']['comparison'],
                                 'unavailable')
                self.assertEqual(observation['nativeGeneration']['state'],
                                 'unknown')
                self.assertEqual(observation['custody']['ownerQuery'], 'absent')
                self.assertFalse(observation['retainedStatus']['known'])
        with self.connect() as db:
            recorded = db.execute('SELECT phase,status FROM executions WHERE '
                                  'session=?', ('worker',)).fetchone()
        self.assertEqual(recorded, ('running', ''))

    def test_empty_directory_before_birth_stays_uncertain(self):
        self.ensure_no_owner()
        starting = self.root / 'retained-starting'
        starting.mkdir()
        self.row(directory=starting)
        execution = self.surface(('players',))
        observation = execution['observation']
        self.assertEqual(observation['nativeGeneration']['state'], 'unknown')
        stages = [item['stage'] for item in observation['errors']]
        for stage in ('admission', 'manifest', 'lifecycle', 'birth'):
            self.assertIn(stage, stages)
        with self.connect() as db:
            recorded = db.execute('SELECT phase FROM executions WHERE '
                                  'session=?', ('worker',)).fetchone()
        self.assertEqual(recorded[0], 'running')

    def test_exited_row_reads_recorded_values_untouched(self):
        self.ensure_no_owner()
        settled = self.root / 'retained-settled'
        settled.mkdir()
        self.row(phase='exited', status='unknown after keeper loss',
                 directory=settled)
        execution = self.surface(('players',))
        self.assertEqual(execution['recordedPhase'], 'exited')
        self.assertEqual(execution['recordedStatus'],
                         'unknown after keeper loss')
        self.assertEqual(execution['phase'], 'exited')
        self.assertEqual(execution['status'], 'unknown after keeper loss')

    def test_repeat_observation_is_stable(self):
        self.ensure_no_owner()
        self.row()
        first = self.surface(('players',))
        second = self.surface(('players',))
        self.assertEqual(first, second)

    def test_shared_attempt_id_across_sessions_stays_separate(self):
        self.ensure_no_owner()
        self.register('worker2')
        first = self.root / 'retained-first'
        second = self.root / 'retained-second'
        first.mkdir()
        second.mkdir()
        self.row(session='worker', attempt='shared-attempt', directory=first)
        self.row(session='worker2', attempt='shared-attempt', directory=second)
        payload = self.cli('orchestra')
        by_id = {item['id']: item for item in payload['players']}
        self.assertEqual(
            by_id['worker']['execution']['observation']['recordedExecution']['session'],
            'worker')
        self.assertEqual(
            by_id['worker2']['execution']['observation']['recordedExecution']['session'],
            'worker2')
        self.assertEqual(
            by_id['worker']['execution']['observation']['recordedExecution']['directory'],
            str(first))
        self.assertEqual(
            by_id['worker2']['execution']['observation']['recordedExecution']['directory'],
            str(second))

    def test_operators_are_excluded_from_players_but_observed_in_orchestra(self):
        self.ensure_no_owner()
        self.cli('attach', 'op-seat', 'omp', 'native-op', '')
        self.cli('role', 'op-seat', 'operator')
        op_dir = self.root / 'retained-op'
        self.row(session='op-seat', attempt='op-attempt', directory=op_dir)
        players = self.cli('players')
        self.assertNotIn('op-seat', [item['id'] for item in players])
        orchestra = self.cli('orchestra')
        operators = {item['id']: item for item in orchestra['operators']}
        self.assertIn('op-seat', operators)
        observation = operators['op-seat']['execution']['observation']
        self.assertEqual(observation['schema'], 'baton.attempt-observation.v1')
        self.assertEqual(observation['recordedExecution']['session'], 'op-seat')
        # A named player read of an operator admits no rows: the typed null
        # envelope reports the refusal instead of another session's facts.
        done = self.cli_raw('player', 'op-seat')
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads(done.stdout)
        self.assertIsNone(payload['recordedExecution'])

    def test_quoted_attempt_id_round_trips_on_surfaces(self):
        self.ensure_no_owner()
        attempt = "att'empt\"\u03a9"
        self.row(attempt=attempt)
        for command in (('players',), ('session', 'worker')):
            with self.subTest(command=command):
                execution = self.surface(command)
                self.assertEqual(execution['attempt'], attempt)
                self.assertEqual(
                    execution['observation']['recordedExecution']['attempt'],
                    attempt)

    def test_ordinary_reads_regress_unchanged_around_observations(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.row()
        before = {
            'pending': self.cli('pending'),
            'inbox': self.cli('inbox', 'worker'),
            'delivery': self.cli('delivery', 'task-1'),
            'input': self.cli('input', 'task-1'),
            'status': self.cli('status'),
        }
        for _ in range(3):
            self.public()
            for _, _execution in self.surfaces():
                pass
        after = {
            'pending': self.cli('pending'),
            'inbox': self.cli('inbox', 'worker'),
            'delivery': self.cli('delivery', 'task-1'),
            'input': self.cli('input', 'task-1'),
            'status': self.cli('status'),
        }
        self.assertEqual(before, after)
        self.assertEqual(after['delivery']['body'], 'do the work')
        self.assertEqual(after['input']['message']['body'], 'do the work')

    def test_pretty_surfaces_parse(self):
        self.ensure_no_owner()
        self.row()
        for command in (('status', '--pretty'), ('players', '--pretty'),
                        ('orchestra', '--pretty'), ('session', 'worker', '--pretty'),
                        ('player', 'worker', '--pretty'),
                        ('pending', '--pretty'), ('inbox', 'worker', '--pretty'),
                        ('attempt-custody', 'worker', '--pretty')):
            with self.subTest(command=command):
                done = self.cli_raw(*command)
                self.assertEqual(done.returncode, 0, done.stderr)
                json.loads(done.stdout)


class BaseComparison(CustodyFixture):
    """Target-versus-candidate compatibility for non-observed surfaces.

    pending, inbox, delivery and input carry no observation envelope; their
    JSON must be byte-identical between the base binary and the candidate.
    Observed surfaces intentionally differ (envelope added, inputs carried
    as metadata) and are pinned by the contract tests, not by identity.
    """

    def base_cli(self, *args):
        base = os.environ.get('BATON2_BASE_EXE', '')
        if not base or not Path(base).exists():
            self.skipTest('base binary not built (BATON2_BASE_EXE unset)')
        done = subprocess.run([base, str(self.db), *map(str, args)],
                              capture_output=True, text=True, env=self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout) if done.stdout.strip() else None

    def test_non_observed_reads_match_base(self):
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        for command in (('pending',), ('inbox', 'worker'),
                        ('delivery', 'task-1'), ('input', 'task-1')):
            with self.subTest(command=command):
                self.assertEqual(self.cli(*command), self.base_cli(*command))

    def test_observed_surfaces_differ_only_by_contract(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.row()
        candidate = self.cli('session', 'worker')
        base = self.base_cli('session', 'worker')
        self.assertIn('observation', candidate['execution'])
        self.assertNotIn('observation', base['execution'])
        for key in ('attempt', 'mode', 'phase', 'status', 'directory',
                    'recordedPhase', 'recordedStatus'):
            self.assertEqual(candidate['execution'][key],
                             base['execution'][key], key)
        named_inputs = candidate['execution']['observation'][
            'recordedExecution']['inputs']
        self.assertEqual(named_inputs[0]['body'], 'do the work')
        collection = next(item for item in self.cli('players')
                          if item['id'] == 'worker')
        collection_inputs = collection['execution']['observation'][
            'recordedExecution']['inputs']
        self.assertTrue(collection_inputs)
        for entry in collection_inputs:
            self.assertNotIn('body', entry)


class AdversarialBinding(CustodyFixture):
    def test_nul_recorded_text_is_a_typed_snapshot_error(self):
        self.ensure_no_owner()
        self.row()
        with self.connect() as db:
            db.execute('UPDATE executions SET directory=? WHERE session=?',
                       ('bad\0dir', 'worker'))
        done = self.cli_raw('attempt-custody', 'worker')
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads(done.stdout)
        self.assertIsNone(payload['recordedExecution'])
        self.assertEqual(payload['errors'][0]['stage'], 'snapshot')
        self.assertEqual(payload['errors'][0]['domain'], 'sqlite')
        self.assertIn('NUL', payload['errors'][0]['text'])

    def test_invalid_utf8_recorded_text_is_refused(self):
        self.ensure_no_owner()
        self.row()
        with self.connect() as db:
            db.execute('UPDATE executions SET directory=? WHERE session=?',
                       (b'bad\xff\xfedir'.decode('utf-8', 'surrogateescape')
                        .encode('utf-8', 'surrogateescape'), 'worker'))
        done = self.cli_raw('attempt-custody', 'worker')
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads(done.stdout)
        self.assertIsNone(payload['recordedExecution'])
        self.assertIn('UTF-8', payload['errors'][0]['text'])

    def test_replaced_database_reads_current_rows(self):
        self.ensure_no_owner()
        self.row()
        first = self.envelope()
        self.assertEqual(first['recordedExecution']['phase'], 'running')
        with self.connect() as db:
            db.execute("UPDATE executions SET phase='exited' WHERE session=?",
                       ('worker',))
        second = self.envelope()
        self.assertEqual(second['recordedExecution']['phase'], 'exited')
        self.assertEqual(second['nativeGeneration']['state'], 'unknown')

    def test_removed_guard_unbinds_without_mismatch(self):
        _child, directory = self.hold()
        before = self.envelope()
        self.assertEqual(before['binding']['sessionGuard']['comparison'],
                         'matched')
        guard = self.owner_ipc_dir() / ('.lock-' + 'worker'.encode().hex())
        guard.unlink()
        payload = self.envelope()
        self.assertEqual(payload['binding']['sessionGuard']['comparison'],
                         'unavailable')
        self.assertEqual(payload['binding']['admission']['comparison'],
                         'mismatched')
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')

    def test_corrupted_lifecycle_withholds_acceptance(self):
        _child, directory = self.hold()
        self.assertEqual(self.envelope()['nativeGeneration']['state'], 'alive')
        path = directory / 'lifecycle'
        raw = bytearray(path.read_bytes())
        raw[8] ^= 1
        path.write_bytes(bytes(raw))
        payload = self.envelope()
        self.assertIn('lifecycle', self.error_stages(payload))
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')

    def test_truncated_manifest_withholds_acceptance(self):
        _child, directory = self.hold()
        self.assertEqual(self.envelope()['nativeGeneration']['state'], 'alive')
        path = directory / 'manifest'
        path.write_bytes(path.read_bytes()[:16])
        payload = self.envelope()
        self.assertIn('manifest', self.error_stages(payload))
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')


if __name__ == '__main__':
    unittest.main()
