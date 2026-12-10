"""Branching Ensemble snapshots, native identities, evaluator evidence and continuation."""
import json
import os
import pathlib
import random
import sqlite3
import subprocess
import sys
import unittest
from fractions import Fraction

import control


def reference_bound(pairs):
    """The recurrence of branching-bound.bend in exact arithmetic.

    pairs lists (selected outcome, rejected outcome) per paired evaluation
    round, oldest first. Returns the value after each round."""
    count, total, spread, value, values = 0, Fraction(0), Fraction(0), Fraction(1), []
    half = Fraction(1, 2)
    for selected, rejected in pairs:
        centred = (1 + Fraction(selected) - Fraction(rejected)) / 2
        mean = (half + total) / (count + 1)
        variance = (Fraction(1, 4) + spread) / (count + 1)
        bet = Fraction(0) if mean <= half else min(Fraction(1), (mean - half) / (variance + (mean - half) ** 2))
        value *= 1 + bet * (centred - half)
        values.append(value)
        count += 1
        total += centred
        spread += (centred - (half + total) / (count + 1)) ** 2
    return values


class Branching(unittest.TestCase):
    setUp_control = control.Control.setUp
    git = control.Control.git
    call = control.Control.call
    root = control.Control.root
    recruit = control.Control.recruit
    receiver = control.Control.receiver
    owned_processes = control.Control.owned_processes
    process_names = control.Control.process_names
    producers = control.Control.producers
    accept_any = control.Control.accept_any
    accept = control.Control.accept
    action = control.Control.action
    finish = control.Control.finish
    rows = control.Control.rows
    eventually = control.Control.eventually
    process_rows = control.Control.process_rows
    exited = control.Control.exited
    close_fixtures = control.Control.close_fixtures

    def setUp(self):
        self.setUp_control()
        self.root()
        self.call('connect', 'root', 'saved-root', json.dumps(['/usr/bin/true']))
        source = self.recruit('source')
        self.source = pathlib.Path(source['workspace'])
        self.receiver('source')
        self.call('ensemble', 'search', 'root', 'tight')
        # Native conversation identity follows the generated Player, even when
        # branches deliberately share one model and effort configuration.
        # Receiver registration runs the command for its ready frame without a
        # session, so that run keeps the fixture's model-derived identity.
        fixture = control.FIXTURE.replace(
            "session=config.get('sessions',{}).get(model,model)",
            "session=os.environ.get('BATON_SESSION') or config.get('sessions',{}).get(model,model)")
        fixture = fixture.replace("    if action.get('output'):", """    if 'write_branch' in action:
        pathlib.Path('result.json').write_text(json.dumps(action['write_branch']))
        reply({'written':True})
        continue
    if action.get('output'):""")
        self.fixture.write_text('#!' + sys.executable + '\n' + fixture)
        self.task_body = 'Complete the isolated task.\nPreserve "quotes", λ and 🙂.\n' * 100
        (self.source / 'seed.txt').write_text('changed tracked input\n')
        (self.source / 'untracked.txt').write_text('untracked task input\n')
        (self.source / '.gitignore').write_text('required.secret\n')
        (self.source / 'required.secret').write_text('selected ignored task input\n')
        (self.source / 'evaluate.py').write_text('''import json,pathlib,sys
value=json.loads(pathlib.Path('result.json').read_text())
print('retained evaluator diagnostic',file=sys.stderr)
print(json.dumps(value))
sys.exit(value.get('exit',0))
''')
        self.original_index = self.source_git('ls-files', '--stage').stdout
        self.finding_claim = 'Retain the selected source finding. λ\n' * 100
        self.call('record', 'source-finding', 'source', self.finding_claim,
                  'Evidence contains the complete observed source result.', 'Scoped to this source workspace.')

    def source_git(self, *args):
        return subprocess.run(['git', '-C', str(self.source), *args], env=self.environment,
                              check=True, capture_output=True, text=True)

    def branch(self, verb, *args, ok=True):
        return self.call('as', 'root', 'branch', verb, '--ensemble', 'search', *args, ok=ok)

    def start(self, count=2, *options, evaluator=('evaluate.py',)):
        state = self.branch('start', '--from', 'source', '--count', str(count),
                            '--text', self.task_body,
                            '--evaluator', json.dumps([sys.executable, *evaluator]),
                            '--include', json.dumps(['required.secret']),
                            '--knowledge', json.dumps(['source-finding']), *options)
        self.assertEqual(len(state['candidates']), count, state)
        for operation in state['operations']:
            self.assertEqual(operation['result']['status'], 'completed', operation)
        streams = {}
        starts = {}
        for _ in state['candidates']:
            stream, observed = self.accept_any()
            player = observed['session']
            self.assertNotIn(player, streams)
            streams[player], starts[player] = stream, observed
            with (self.directory / 'native-starts.jsonl').open('a') as output:
                output.write(json.dumps(observed) + '\n')
            self.eventually(lambda: self.rows(
                "SELECT s.id FROM sessions s JOIN executions e ON e.session=s.id "
                "WHERE s.id=? AND s.native=? AND e.phase='running'",
                (player, observed['native'])))
        self.assertEqual(set(streams), {candidate['state']['player'] for candidate in state['candidates']})
        return state, streams, starts

    def result(self, stream, score, accepted=True, exit_code=0):
        self.assertEqual(self.action(stream, write_branch={
            'accepted': accepted, 'score': score, 'exit': exit_code}), {'written': True})

    def settle(self, player, stream):
        self.finish(stream, body='Completed isolated branch work.')
        row = self.exited(player)
        self.eventually(lambda: (pathlib.Path(row['directory']) / 'released').exists())
        return row

    def test_snapshots_fresh_context_selection_and_same_conversation_continuation(self):
        state, streams, starts = self.start()
        players = list(streams)
        self.assertNotEqual(starts[players[0]]['native'], starts[players[1]]['native'])
        self.assertNotEqual(starts[players[0]]['cwd'], starts[players[1]]['cwd'])
        for player, started in starts.items():
            self.assertEqual(started['resume'], '')
            self.assertIn(self.task_body, started['prompt'])
            self.assertIn(json.dumps(self.finding_claim, ensure_ascii=False)[1:-1], started['prompt'])
            recorded = next(row['state']['session'] for row in state['candidates']
                            if row['state']['player'] == player)
            self.assertEqual((recorded['parent'], recorded['harness'], recorded['model'], recorded['effort']),
                             ('root', 'omp', 'source', 'low'))
            self.assertEqual(recorded['base'], state['snapshot'])
            workspace = pathlib.Path(started['cwd'])
            self.assertEqual(recorded['workspace'], str(workspace))
            self.assertEqual((workspace / 'seed.txt').read_text(), 'changed tracked input\n')
            self.assertEqual((workspace / 'untracked.txt').read_text(), 'untracked task input\n')
            self.assertEqual((workspace / 'required.secret').read_text(), 'selected ignored task input\n')
            self.assertFalse((workspace / 'result.json').exists())
        self.assertEqual(state['knowledge'][0]['claim'], self.finding_claim)
        self.assertEqual(self.source_git('ls-files', '--stage').stdout, self.original_index)
        self.assertEqual(self.source_git('rev-parse', 'HEAD').stdout.strip(), self.base)
        for score, player in enumerate(players):
            self.result(streams[player], score)
            self.settle(player, streams[player])
        evaluated = self.branch('evaluate')
        self.assertEqual(len(evaluated['evaluations']), 2, evaluated)
        seeds = self.rows('SELECT session,seed,instruction,guidance FROM native_initial_inputs WHERE session IN (?,?)', players)
        self.assertEqual(len({row['seed'] for row in seeds}), 2, seeds)
        for row in seeds:
            self.assertIn(self.task_body, row['guidance'])
            self.assertIn(row['seed'], starts[row['session']]['prompt'])
            self.assertIn(row['instruction'], starts[row['session']]['prompt'])
        for result in evaluated['evaluations']:
            self.assertTrue(result['accepted'], result)
            self.assertEqual(result['argv'], [sys.executable, 'evaluate.py'])
            self.assertEqual(result['native'], starts[result['player']]['native'])
            self.assertEqual((result['phase'], result['nativeStatus']), ('exited', 'exit 0'))
            self.assertEqual(len(result['snapshot']), 40)
            self.assertEqual(result['result']['waitStatus'], 'exit 0')
            self.assertIn('retained evaluator diagnostic', result['result']['stderr'])
            self.assertTrue(pathlib.Path(result['workspace']).is_dir())
            self.assertNotEqual(result['workspace'], starts[result['player']]['cwd'])
        selected = self.branch('select')
        winner = players[-1]
        self.assertEqual(selected['selection']['player'], winner)
        original_native = starts[winner]['native']
        self.branch('continue')
        stream, resumed = self.accept(winner)
        self.assertEqual(resumed['native'], original_native)
        self.assertTrue(resumed['resume'])
        self.assertEqual(resumed['cwd'], starts[winner]['cwd'])
        self.assertIn(self.task_body, resumed['prompt'])
        self.settle(winner, stream)
        retained = self.branch('status')
        self.assertEqual(len(retained['candidates']), 2)
        self.assertTrue(pathlib.Path(starts[players[0]]['cwd']).is_dir())
        # A second explicit intervention forks the selected workspace and keeps
        # the prior round, evaluations and nonselected workspaces intact.
        followup = self.branch('start', '--count', '1', '--text', 'Review the selected result.',
                               '--evaluator', json.dumps([sys.executable, 'evaluate.py']))
        self.assertEqual(followup['ancestor'], state['round'])
        self.assertEqual(followup['source'], winner)
        new_player = followup['candidates'][0]['state']['player']
        stream, new_native = self.accept(new_player)
        self.assertNotEqual(new_native['native'], original_native)
        self.assertEqual(new_native['resume'], '')
        self.settle(new_player, stream)

    def test_partial_evaluation_explicit_selection_and_stop_survive_recovery(self):
        state, streams, starts = self.start()
        first, second = list(streams)
        self.result(streams[first], 3)
        self.settle(first, streams[first])
        evaluated = self.branch('evaluate')
        self.assertEqual([row['player'] for row in evaluated['evaluations']], [first])
        self.assertTrue(any(row['operation'] == 'evaluate' and row['session'] == second
                            for row in self.rows('SELECT * FROM branch_operations WHERE round=?', (state['round'],))))
        refused = self.branch('select', ok=False)
        self.assertIn('partial', refused['stderr'])
        chosen = self.branch('select', '--player', first, '--reason', 'The other branch remains active; continue the reviewed result.')
        self.assertEqual(chosen['selection']['player'], first)
        self.assertIsNone(starts[second].get('resume') or None)
        stopped = self.branch('stop', '--player', second, '--reason', 'Conductor ends this branch explicitly.')
        stop = next(row for row in stopped['candidates'] if row['state']['player'] == second)['state']['stop']
        self.assertEqual(stop['reason'], 'Conductor ends this branch explicitly.')
        self.eventually(lambda: self.rows("SELECT session FROM executions WHERE session=? AND phase='exited'", (second,)))
        before = self.rows('SELECT native FROM sessions WHERE id=?', (second,))[0]['native']
        recovered = self.branch('recover')
        self.assertEqual(next(row for row in recovered['candidates'] if row['state']['player'] == second)['state']['stop']['id'], stop['id'])
        self.assertEqual(self.rows('SELECT native FROM sessions WHERE id=?', (second,))[0]['native'], before)
        self.assertTrue(pathlib.Path(starts[second]['cwd']).is_dir())
        self.assertEqual(self.rows('SELECT count(*) AS n FROM messages WHERE id=?', (second + ':branch-task',))[0]['n'], 1)
        pending = self.call('delivery', second + ':branch-task')
        self.assertIsNone(pending['receipt'])
        self.assertIn(self.task_body, pending['body'])

    def test_ties_and_failed_evaluators_remain_explicit(self):
        state, streams, starts = self.start()
        for player, stream in streams.items():
            self.result(stream, 5)
            self.settle(player, stream)
        tied = self.branch('evaluate')
        self.assertEqual([row['score'] for row in tied['evaluations']], [5, 5])
        self.branch('select', ok=False)
        winner = list(streams)[0]
        self.branch('select', '--player', winner, ok=False)
        self.branch('select', '--player', winner, '--reason', 'Equal scores; choose the reviewed implementation.')
        # A later evaluation retains the previous result and records the real
        # evaluator failure with both streams and its ordinary wait status.
        failing = pathlib.Path(starts[winner]['cwd']) / 'result.json'
        failing.write_text(json.dumps({'accepted': True, 'score': 10, 'exit': 3}))
        failed = self.branch('evaluate')
        current = [row for row in failed['evaluations'] if row['player'] == winner][-1]
        self.assertEqual(current['result']['waitStatus'], 'exit 3')
        self.assertIsNone(current['accepted'])
        self.assertIn('retained evaluator diagnostic', current['result']['stderr'])
        self.assertGreater(len(failed['evaluations']), len(tied['evaluations']))

    def test_managed_transport_requires_an_explicit_native_command(self):
        self.call('connect', 'source', 'native-source', json.dumps(['/usr/bin/true']))
        refused = self.branch('start', '--from', 'source', '--count', '1', '--text', self.task_body,
                              '--evaluator', json.dumps([sys.executable, 'evaluate.py']), ok=False)
        self.assertIn('configured executable', refused['stderr'])
        state, streams, starts = self.start(1, '--command', str(self.fixture))
        player = next(iter(streams))
        self.assertEqual(starts[player]['resume'], '')
        self.result(streams[player], 1)
        self.settle(player, streams[player])
        self.assertEqual(self.branch('evaluate')['evaluations'][0]['result']['waitStatus'], 'exit 0')

    def test_failed_receiver_setup_retains_task_for_recovery(self):
        delayed = self.directory / 'late-native'
        failed = self.branch('start', '--from', 'source', '--count', '1', '--text', self.task_body,
                             '--evaluator', json.dumps([sys.executable, 'evaluate.py']),
                             '--command', str(delayed))
        player = failed['candidates'][0]['state']['player']
        configuration = [row for row in failed['operations'] if row['operation'] == 'receiver']
        self.assertEqual(len(configuration), 1, failed)
        self.assertEqual(configuration[0]['result']['status'], 'failed')
        self.assertTrue(configuration[0]['result']['stderr'], configuration)
        self.assertEqual(failed['task'], self.task_body)
        self.assertFalse(any(row['operation'] == 'dispatch' for row in failed['operations']))
        self.assertFalse(self.rows('SELECT * FROM messages WHERE id=?', (player + ':branch-task',)))
        delayed.write_bytes(self.fixture.read_bytes())
        delayed.chmod(0o755)
        recovered = self.branch('recover')
        self.assertEqual(recovered['round'], failed['round'])
        self.assertEqual(recovered['candidates'][0]['state']['player'], player)
        self.assertEqual(len([row for row in recovered['operations'] if row['operation'] == 'recruit']), 1)
        self.assertEqual([row for row in recovered['operations'] if row['operation'] == 'receiver'][-1]['result']['status'], 'completed')
        stream, start = self.accept(player)
        self.assertEqual(start['resume'], '')
        self.assertIn(self.task_body, start['prompt'])
        self.settle(player, stream)

    def test_repeated_evaluation_rounds_name_inputs_and_report_the_bound(self):
        # The evaluator takes the evaluation round's input and prints the
        # branch's recorded result for that input.
        (self.source / 'evaluate-round.py').write_text('''import json,pathlib,sys
print(json.dumps(json.loads(pathlib.Path('result.json').read_text())[sys.argv[1]]))
''')
        state, streams, starts = self.start(evaluator=('evaluate-round.py',))
        better, worse = list(streams)
        rounds = {'better': {}, 'worse': {}}
        # Score-based selection needs an accepted evaluation from every branch,
        # so the outcome comes from the score within its stated range.
        for sample in ('s1', 's2', 's3'):
            rounds['better'][sample] = {'accepted': True, 'score': 1, 'range': [0, 1]}
            rounds['worse'][sample] = {'accepted': True, 'score': 0, 'range': [0, 1]}
        for player, name in ((better, 'better'), (worse, 'worse')):
            self.assertEqual(self.action(streams[player], write_branch=rounds[name]), {'written': True})
            self.settle(player, streams[player])
        evaluator = [sys.executable, 'evaluate-round.py']
        refused = self.branch('evaluate', '--inputs', '"s1"', ok=False)
        self.assertIn('--inputs', refused['stderr'])
        first = self.branch('evaluate', '--inputs', json.dumps(['s1']))
        self.assertEqual([row['inputs'] for row in first['bound']['evaluationRounds']], [['s1']])
        self.assertIsNone(first['bound']['selected'])
        self.assertEqual(first['bound']['reason'], 'No branch is selected.')
        leader = next(row for row in first['bound']['candidates'] if row['player'] == better)
        self.assertIsNone(leader['value'])
        self.assertIn('One evaluation per branch gives no bound', leader['reason'])
        for sample in ('s2', 's3'):
            evaluated = self.branch('evaluate', '--inputs', json.dumps([sample]))
        recorded = evaluated['bound']['evaluationRounds']
        self.assertEqual([row['inputs'] for row in recorded], [['s1'], ['s2'], ['s3']])
        for row in evaluated['evaluations']:
            sample = next(item['inputs'][0] for item in recorded if item['id'] == row['evaluationRound'])
            self.assertEqual(row['argv'], evaluator + [sample])
            self.assertEqual(row['outcome'], 1.0 if row['player'] == better else 0.0)
        selected = self.branch('select')
        self.assertEqual(selected['selection']['player'], better)
        bound = selected['bound']
        self.assertEqual((bound['selected'], bound['pairedRounds'], bound['reason']), (better, 3, None))
        values = reference_bound([(1, 0)] * 3)
        pair = next(row for row in bound['candidates'] if row['player'] == better)['pairs'][0]
        self.assertEqual(pair['rejected'], worse)
        self.assertAlmostEqual(pair['value'], float(values[-1]), places=12)
        self.assertEqual([row['bet'] for row in pair['rounds']], [0.0, 1.0, 1.0])
        self.assertAlmostEqual(bound['value'], min(1.0, 2 / float(values[-1])), places=12)
        self.assertEqual(self.branch('status')['bound'], bound)

    def test_scope_path_and_evaluator_refusals_preserve_source(self):
        for path in ('../outside', 'child/..', '.git/config', 'child/.git'):
            refused = self.branch('start', '--from', 'source', '--count', '1', '--text', 'Task',
                                  '--evaluator', json.dumps([sys.executable, 'evaluate.py']),
                                  '--include', json.dumps([path]), ok=False)
            self.assertIn('--include', refused['stderr'])
        self.branch('start', '--from', 'source', '--count', '1', '--text', 'Task',
                    '--evaluator', 'python3 evaluate.py', ok=False)
        self.assertEqual(self.source_git('ls-files', '--stage').stdout, self.original_index)
        self.branch('status', '--text', 'Unused input must refuse.', ok=False)
        self.call('attach', 'outsider', 'omp', '', '')
        refused = self.call('as', 'outsider', 'branch', 'status', '--ensemble', 'search', ok=False)
        self.assertIn('Conductor', refused['stderr'])


class BranchBound(unittest.TestCase):
    """The selection bound over recorded evaluation rounds, read through branch status."""
    setUp_control = control.Control.setUp
    call = control.Control.call
    root = control.Control.root
    rows = control.Control.rows
    eventually = control.Control.eventually
    process_rows = control.Control.process_rows
    close_fixtures = control.Control.close_fixtures
    git = control.Control.git

    def setUp(self):
        self.setUp_control()
        self.root()
        self.call('ensemble', 'search', 'root', 'tight')
        refused = self.call('as', 'root', 'branch', 'status', '--ensemble', 'search', ok=False)
        self.assertIn('no selected branching round', refused['stderr'])
        self.round_number = 0

    def write(self, sql, parameters=()):
        with sqlite3.connect(self.db) as database:
            database.execute(sql, parameters)

    def branch_round(self, players, direction='max'):
        self.round_number += 1
        identity = f'round-{self.round_number}'
        self.write("INSERT INTO branch_rounds(id,ensemble,owner,source,workspace,branch_count,task,inputs,knowledge,includes,evaluator,direction,harness,model,effort,command) "
                   "VALUES(?,'search','root','root','/unused',?,'Task','[]','[]','[]','[\"evaluate\"]',?,'omp','model','low','native')",
                   (identity, len(players), direction))
        for ordinal, player in enumerate(players):
            self.write('INSERT INTO branch_candidates(round,ordinal,session,workspace,branch) VALUES(?,?,?,?,?)',
                       (identity, ordinal, f'{identity}-{player}', '/unused', 'unused'))
        return identity

    def evaluation(self, identity, player, stdout, sample=None, wait='exit 0'):
        evaluation = f'{identity}-{player}-{len(self.rows("SELECT id FROM branch_evaluations"))}'
        result = {'argv': ['evaluate'], 'stdout': json.dumps(stdout), 'stderr': '', 'waitStatus': wait, 'cause': ''}
        self.write("INSERT INTO branch_evaluations(id,round,session,workspace,argv,native,attempt,phase,native_status,result) "
                   "VALUES(?,?,?,'/unused','[\"evaluate\"]','native','attempt','exited','exit 0',?)",
                   (evaluation, identity, f'{identity}-{player}', json.dumps(result)))
        if sample is not None:
            self.write('INSERT INTO branch_evaluation_round_members(evaluation,evaluation_round) VALUES(?,?)', (evaluation, sample))

    def evaluation_round(self, identity, outcomes, wait=None):
        sample = f'{identity}-sample-{len(self.rows("SELECT id FROM branch_evaluation_rounds"))}'
        self.write('INSERT INTO branch_evaluation_rounds(id,round,inputs) VALUES(?,?,?)', (sample, identity, json.dumps([sample])))
        for player, stdout in outcomes.items():
            if isinstance(stdout, bool):
                stdout = {'accepted': stdout, 'score': int(stdout)}
            self.evaluation(identity, player, stdout, sample, (wait or {}).get(player, 'exit 0'))
        return sample

    def select(self, identity, player):
        self.write("INSERT INTO branch_selections(round,session,reason,actor) VALUES(?,?,'Fixture selection.','root')",
                   (identity, f'{identity}-{player}'))

    def bound(self, identity):
        return self.call('as', 'root', 'branch', 'status', '--ensemble', 'search', '--round', identity)['bound']

    def entry(self, bound, identity, player):
        return next(row for row in bound['candidates'] if row['player'] == f'{identity}-{player}')

    def test_one_evaluation_per_branch_states_that_no_bound_exists(self):
        identity = self.branch_round(['a', 'b'])
        self.assertEqual(self.bound(identity)['evaluationRounds'], [])
        self.assertIn('has no evaluation round', self.entry(self.bound(identity), identity, 'a')['reason'])
        # Evaluations recorded before evaluation rounds existed count as one round.
        self.evaluation(identity, 'a', {'accepted': True, 'score': 2})
        self.evaluation(identity, 'b', {'accepted': False, 'score': 1})
        bound = self.bound(identity)
        self.assertEqual(bound['evaluationRounds'], [{'id': None, 'inputs': []}])
        self.assertEqual((bound['selected'], bound['value'], bound['reason']), (None, None, 'No branch is selected.'))
        self.select(identity, 'a')
        bound = self.bound(identity)
        self.assertIsNone(bound['value'])
        self.assertEqual(bound['pairedRounds'], 1)
        self.assertIn('One evaluation per branch gives no bound', bound['reason'])
        pair = self.entry(bound, identity, 'a')['pairs'][0]
        self.assertEqual((pair['pairedRounds'], pair['value'], pair['bound']), (1, 1.0, 1.0))
        self.assertEqual(pair['rounds'][0]['evaluationRound'], None)
        # Later evaluation rounds pair with the earlier single evaluations.
        for _ in range(2):
            self.evaluation_round(identity, {'a': True, 'b': False})
        bound = self.bound(identity)
        self.assertEqual((bound['pairedRounds'], bound['reason']), (3, None))
        values = reference_bound([(1, 0)] * 3)
        self.assertAlmostEqual(bound['value'], min(1.0, 2 / float(values[-1])), places=12)
        single = self.branch_round(['only'])
        self.evaluation_round(single, {'only': True})
        self.select(single, 'only')
        self.assertEqual(self.bound(single)['reason'], 'The round has one branch, so no branch is rejected.')

    def test_pairs_use_rounds_where_both_branches_have_an_outcome(self):
        identity = self.branch_round(['a', 'b', 'c'], direction='min')
        expected = {'a': [], 'b': [], 'c': []}
        for k in range(6):
            outcomes = {'a': {'accepted': True, 'score': 2, 'range': [0, 10]},
                        'b': {'accepted': True, 'score': 7.5, 'range': [0, 10]},
                        'c': {'accepted': k % 2 == 0, 'score': 3}}
            wait = {}
            if k == 1:
                del outcomes['c']
            if k == 3:
                wait['b'] = 'exit 3'
            if k == 4:
                outcomes['b']['score'] = 11
            self.evaluation_round(identity, outcomes, wait)
            expected['a'].append(0.8)
            expected['b'].append(None if k in (3, 4) else 0.25)
            expected['c'].append(None if k == 1 else float(k % 2 == 0))
        status = self.call('as', 'root', 'branch', 'status', '--ensemble', 'search', '--round', identity)
        outcomes = {(row['player'], row['evaluationRound']): row['outcome'] for row in status['evaluations']}
        samples = [row['id'] for row in status['bound']['evaluationRounds']]
        self.assertEqual(len(samples), 6)
        for k, sample in enumerate(samples):
            for player in 'abc':
                if (f'{identity}-{player}', sample) in outcomes:
                    got = outcomes[(f'{identity}-{player}', sample)]
                    self.assertEqual(None if got is None else round(got, 12), expected[player][k], (player, k))
        self.select(identity, 'a')
        bound = self.bound(identity)
        entry = self.entry(bound, identity, 'a')
        total = 0.0
        for pair in entry['pairs']:
            rejected = pair['rejected'][len(identity) + 1:]
            both = [(x, y) for x, y in zip(expected['a'], expected[rejected]) if x is not None and y is not None]
            self.assertEqual(pair['pairedRounds'], len(both))
            values = reference_bound(both)
            self.assertAlmostEqual(pair['value'], float(values[-1]), places=12)
            for row, value in zip(pair['rounds'], values):
                self.assertAlmostEqual(row['value'], float(value), places=12)
            total += 1 / float(values[-1])
        self.assertEqual([pair['pairedRounds'] for pair in entry['pairs']], [4, 5])
        self.assertEqual(bound['pairedRounds'], 4)
        self.assertAlmostEqual(bound['value'], min(1.0, 3 * total), places=12)

    def test_bound_values_match_the_exact_law_examples(self):
        for outcomes, value in (([(1, 0), (1, 0)], Fraction(3, 2)),
                                ([(1, 0), (0, 1), (1, 0), (1, 0)], Fraction(65, 98))):
            identity = self.branch_round(['s', 'r'])
            for selected, rejected in outcomes:
                self.evaluation_round(identity, {'s': bool(selected), 'r': bool(rejected)})
            self.select(identity, 's')
            pair = self.entry(self.bound(identity), identity, 's')['pairs'][0]
            self.assertEqual(reference_bound(outcomes)[-1], value)
            self.assertAlmostEqual(pair['value'], float(value), places=12)
            self.assertAlmostEqual(pair['bound'], min(1.0, float(1 / value)), places=12)

    def simulate(self, rates, rounds, generator):
        identity = self.branch_round(['s', 'r'])
        # One transaction records every round of the simulation.
        samples, evaluations, members = [], [], []
        for k in range(rounds):
            sample = f'{identity}-sample-{k}'
            samples.append((sample, identity, json.dumps([sample])))
            for name, rate in zip('sr', rates):
                accepted = generator.random() < rate
                evaluation = f'{sample}-{name}'
                result = {'argv': ['evaluate'], 'stdout': json.dumps({'accepted': accepted, 'score': int(accepted)}),
                          'stderr': '', 'waitStatus': 'exit 0', 'cause': ''}
                evaluations.append((evaluation, identity, f'{identity}-{name}', json.dumps(result)))
                members.append((evaluation, sample))
        with sqlite3.connect(self.db) as database:
            database.executemany('INSERT INTO branch_evaluation_rounds(id,round,inputs) VALUES(?,?,?)', samples)
            database.executemany("INSERT INTO branch_evaluations(id,round,session,workspace,argv,native,attempt,phase,native_status,result) "
                                 "VALUES(?,?,?,'/unused','[\"evaluate\"]','native','attempt','exited','exit 0',?)", evaluations)
            database.executemany('INSERT INTO branch_evaluation_round_members(evaluation,evaluation_round) VALUES(?,?)', members)
        bound = self.bound(identity)
        paths = {}
        for player in 's', 'r':
            entry = self.entry(bound, identity, player)
            pair, = entry['pairs']
            self.assertEqual(pair['pairedRounds'], rounds)
            path = [min(1.0, 2 / row['value']) for row in pair['rounds']]
            self.assertAlmostEqual(entry['value'], path[-1], places=12)
            paths[player] = path
        return paths

    def test_equal_rates_rarely_reach_alpha_and_unequal_rates_lower_the_bound(self):
        alpha = 0.05
        generator = random.Random(20261204)
        simulations, rounds = 200, 30
        crossed = 0
        for _ in range(simulations):
            paths = self.simulate((0.5, 0.5), rounds, generator)
            # The bound holds for any selection made at any look, so a
            # simulation counts when either branch's bound reaches alpha at any round.
            crossed += any(value <= alpha for path in paths.values() for value in path)
        self.assertLessEqual(crossed / simulations, alpha, crossed)
        finals = {5: [], 10: [], 20: [], 30: []}
        for _ in range(20):
            path = self.simulate((0.8, 0.3), rounds, generator)['s']
            for look in finals:
                finals[look].append(path[look - 1])
        medians = [sorted(values)[len(values) // 2] for _, values in sorted(finals.items())]
        self.assertEqual(medians, sorted(medians, reverse=True), medians)
        self.assertLess(medians[-1], medians[0], medians)
        self.assertLess(medians[-1], alpha, medians)


if __name__ == '__main__':
    unittest.main()
