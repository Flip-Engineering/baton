"""Experiments: replay of a recorded branch round under one changed rule, noise audits,
recorded random choices, and the read written as a finding."""
import json
import math
import os
import pathlib
import sqlite3
import sys
import unittest

import control

control.EXE = pathlib.Path(os.environ.get('BATON2_EXE', control.EXE)).absolute()

# Park-Miller minimal standard generator, as the coordinator documents it for
# seeded choices: x' = 16807 x mod (2^31 - 1), first state 1 + seed mod (2^31 - 2),
# uniform value x - 1, rejected at or above the largest multiple of n.
MODULUS = 2147483647


def seeded_picks(seed, options, count):
    n = len(options)
    state = 1 + seed % (MODULUS - 1)
    picks = []
    for _ in range(count):
        while True:
            state = 16807 * state % MODULUS
            if state - 1 < ((MODULUS - 1) // n) * n:
                picks.append(options[(state - 1) % n])
                break
    return picks


class Experiment(unittest.TestCase):
    setUp_control = control.Control.setUp
    git = control.Control.git
    call = control.Control.call
    root = control.Control.root
    recruit = control.Control.recruit
    receiver = control.Control.receiver
    accept_any = control.Control.accept_any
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
        # Each native conversation identity follows its generated session.
        fixture = control.FIXTURE.replace(
            "session=config.get('sessions',{}).get(model,model)",
            "session=os.environ['BATON_SESSION']")
        self.fixture.write_text('#!' + sys.executable + '\n' + fixture)
        self.task_body = 'Build the parser of the shared format.\nKeep "quotes", λ and 🙂.\n'
        (self.source / 'notes.txt').write_text('untracked task input\n')
        self.finding_claim = 'The format puts the date first. λ'
        self.call('record', 'source-finding', 'source', self.finding_claim,
                  'Read from the examples.', 'Scoped to the examples.')
        self.store = self.directory / 'judge store'
        self.store.mkdir()
        settings = self.repo / '.git' / 'baton2' / 'settings.json'
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(json.dumps({
            'schema': 'baton2-project-settings-v1',
            'routes': [
                {'name': 'judge', 'harness': 'omp', 'model': 'judge-model', 'effort': 'high',
                 'profile': 'judges'},
                {'name': 'unbound', 'harness': 'omp', 'model': 'judge-model', 'effort': 'high',
                 'profile': 'absent'}],
            'context': {'disabled': [], 'preferred': []},
            'subscriptions': [{'harness': 'omp', 'label': 'judges', 'store': str(self.store)}]}))
        executables = self.directory / 'route executables'
        executables.mkdir()
        (executables / 'omp').symlink_to(self.fixture)
        self.environment.pop('BATON_EXPERIMENT_SEED', None)
        # Routes name a harness; the experiment command finds its executable in PATH.
        self.route_environment = dict(self.environment, PATH=str(executables) + os.pathsep + os.environ.get('PATH', ''))

    def experiment(self, *args, ok=True, env=None):
        return self.call('as', 'root', 'experiment', *args, ok=ok,
                         env=self.route_environment if env is None else env)

    def started(self, players):
        streams, starts = {}, {}
        for _ in players:
            stream, observed = self.accept_any()
            player = observed['session']
            self.assertNotIn(player, streams)
            streams[player], starts[player] = stream, observed
            self.eventually(lambda: self.rows(
                "SELECT s.id FROM sessions s JOIN executions e ON e.session=s.id "
                "WHERE s.id=? AND s.native=? AND e.phase='running'", (player, observed['native'])))
        self.assertEqual(set(streams), set(players))
        return streams, starts

    def settle(self, player, stream, body='Completed the assigned part.'):
        self.finish(stream, body=body)
        row = self.exited(player)
        self.eventually(lambda: (pathlib.Path(row['directory']) / 'released').exists())

    def recorded_round(self, count):
        state = self.call('as', 'root', 'branch', 'start', '--ensemble', 'search', '--from', 'source',
                          '--count', str(count), '--text', self.task_body,
                          '--evaluator', json.dumps([sys.executable, '-c', 'print(1)']),
                          '--knowledge', json.dumps(['source-finding']), env=self.route_environment)
        players = [row['state']['player'] for row in state['candidates']]
        streams, starts = self.started(players)
        return state, players, streams, starts

    def result_message(self, ident):
        return self.rows('SELECT * FROM messages WHERE id=?', ('experiment-result:' + ident,))

    def coupling(self, ensemble):
        return self.rows('SELECT coupling FROM ensembles WHERE id=?', (ensemble,))[0]['coupling']

    def round_row(self, ident):
        return self.rows('SELECT * FROM branch_rounds WHERE id=?', (ident,))[0]

    def tasks(self, players):
        return [self.rows('SELECT body FROM messages WHERE id=?', (player + ':branch-task',))[0]['body']
                for player in players]

    def test_replay_changes_only_the_coupling_and_reads_both_sides(self):
        state, recorded, streams, _ = self.recorded_round(2)
        first, second = recorded
        self.call('message', 'recorded-up', first, 'root', 'guidance', 'Parser ready.')
        self.call('message', 'recorded-peer', first, second, 'guidance', 'Use the shared token list.')
        self.assertIn('Use the shared token list.', self.action(streams[second], read_steer=True)['steer']['message'])
        self.assertEqual(self.action(streams[second], read_message='recorded-peer'), {'read': 'recorded-peer'})
        for player in recorded:
            self.settle(player, streams[player])

        started = self.experiment('replay', state['round'], '--coupling', 'loose')
        ident = started['id']
        self.assertEqual((started['kind'], started['rule'], started['value'], started['recordedValue']),
                         ('replay', 'coupling', 'loose', 'tight'))
        self.assertTrue(all(row['status'] == 'completed' for row in started['operations']), started)
        replayed = started['replay']['players']
        self.assertEqual(len(replayed), 2)
        self.assertFalse(set(replayed) & set(recorded))
        before, after = self.round_row(state['round']), self.round_row(started['round'])
        for column in ('source', 'workspace', 'branch_count', 'snapshot', 'task', 'inputs', 'knowledge',
                       'includes', 'evaluator', 'direction', 'harness', 'model', 'effort', 'command'):
            self.assertEqual(before[column], after[column], column)
        self.assertEqual((before['ensemble'], after['ensemble']), ('search', ident))
        self.assertEqual(self.coupling(ident), 'loose')
        self.assertEqual(set(self.tasks(replayed)), set(self.tasks(recorded)))
        self.assertEqual(len(set(self.tasks(recorded))), 1)

        streams, starts = self.started(replayed)
        for player, observed in starts.items():
            self.assertIn(self.task_body, observed['prompt'])
            self.assertIn(json.dumps(self.finding_claim, ensure_ascii=False)[1:-1], observed['prompt'])
            workspace = pathlib.Path(observed['cwd'])
            self.assertEqual((workspace / 'notes.txt').read_text(), 'untracked task input\n')
            self.assertEqual(self.rows('SELECT base FROM sessions WHERE id=?', (player,))[0]['base'],
                             state['snapshot'])
        third, fourth = replayed
        self.call('message', 'replay-up', third, 'root', 'guidance', 'Parser ready, replay run.')
        denied = self.call('message', 'replay-peer', third, fourth, 'guidance', 'Use the shared token list.', ok=False)
        self.assertIn('message-route-denied', denied['stderr'])
        self.settle(third, streams[third])
        self.assertEqual(self.result_message(ident), [])
        self.settle(fourth, streams[fourth])

        message, = self.result_message(ident)
        self.assertEqual((message['sender'], message['recipient'], message['kind']), (fourth, 'root', 'report'))
        carried = json.loads(message['body'].split('\n', 1)[1])
        self.assertEqual(carried['id'], ident)
        self.assertEqual(carried['replay']['completionRequests'], 2)

        read = self.experiment('read', ident)
        sides = read['recorded'], read['replay']
        self.assertEqual([side['round'] for side in sides], [state['round'], started['round']])
        self.assertEqual([side['players'] for side in sides], [recorded, replayed])
        self.assertEqual([side['coupling'] for side in sides], ['tight', 'loose'])
        self.assertEqual([side['toConductor'] for side in sides],
                         [{'messages': 1, 'characters': len('Parser ready.')},
                          {'messages': 1, 'characters': len('Parser ready, replay run.')}])
        self.assertEqual([side['betweenPlayers'] for side in sides],
                         [{'messages': 1, 'characters': len('Use the shared token list.')},
                          {'messages': 0, 'characters': 0}])
        self.assertEqual([side['fromConductor'] for side in sides], [{'messages': 0, 'characters': 0}] * 2)
        self.assertEqual([side['completionRequests'] for side in sides], [2, 2])
        self.assertEqual([side['abnormalEnds'] for side in sides], [0, 0])
        for side in sides:
            self.assertGreaterEqual(side['playersDoneSeconds'], 0)
            self.assertIsNone(side['conductorDoneSeconds'])
            self.assertEqual(side['usage'], [])
            self.assertEqual(side['conductor'], 'root')
        listed = self.experiment('read')
        self.assertEqual([row['id'] for row in listed['experiments']], [ident])

        self.experiment('record', ident)
        finding, = self.rows("SELECT * FROM knowledge WHERE author='root' AND id LIKE 'experiment-finding-%'")
        self.assertIn('Replay ' + ident, finding['claim'])
        self.assertIn('changed the coupling from tight to loose', finding['claim'])
        self.assertIn('Players sent each other 0 messages with 0 characters (recorded run: 1 with 26)',
                      finding['claim'])
        for identity in [state['round'], started['round'], *recorded, *replayed]:
            self.assertIn(identity, finding['evidence'])
        self.assertIn('single run', finding['limits'])

    def test_replay_under_the_sealed_policy_seals_its_players_until_every_one_has_answered(self):
        state, recorded, streams, _ = self.recorded_round(2)
        for player in recorded:
            self.settle(player, streams[player])
        started = self.experiment('replay', state['round'], '--coupling', 'sealed')
        ident = started['id']
        self.assertEqual((started['rule'], started['value'], started['recordedValue']),
                         ('coupling', 'sealed', 'tight'))
        self.assertEqual(self.coupling(ident), 'sealed')
        replayed = started['replay']['players']
        streams, _ = self.started(replayed)
        first, second = replayed
        denied = self.call('message', 'sealed-peer', first, second, 'guidance', 'My answer is ready.', ok=False)
        self.assertIn('message-route-denied', denied['stderr'])
        self.call('message', 'sealed-up', first, 'root', 'guidance', 'My answer is ready.')
        self.settle(first, streams[first], body='First judgment.')
        self.assertEqual(self.result_message(ident), [])
        self.settle(second, streams[second], body='Second judgment.')
        message, = self.result_message(ident)
        self.assertEqual((message['sender'], message['recipient']), (second, 'root'))
        # The last completion request ends the sealed phase: each Player receives
        # the other's record from the Ensemble owner and is woken to read it.
        records = self.rows("SELECT recipient FROM messages WHERE kind='sealed-records' AND sender='root'")
        self.assertEqual(sorted(row['recipient'] for row in records), sorted(replayed))
        for _ in replayed:
            stream, woken = self.accept_any()
            self.assertIn(woken['session'], replayed)
            self.assertEqual(self.action(stream, read_prompt=True), {'read': True})
            self.settle(woken['session'], stream, body='Read the other judgment.')
        read = self.experiment('read', ident)
        self.assertEqual([read['recorded']['coupling'], read['replay']['coupling']], ['tight', 'sealed'])
        self.assertEqual(read['replay']['betweenPlayers'], {'messages': 0, 'characters': 0})
        self.assertEqual(read['replay']['toConductor'], {'messages': 1, 'characters': len('My answer is ready.')})
        self.assertEqual(len(self.result_message(ident)), 1)

    def test_replay_on_a_route_binds_its_profile_and_refusals_create_nothing(self):
        state, recorded, streams, _ = self.recorded_round(1)
        self.settle(recorded[0], streams[recorded[0]])
        for args, cause in (([], 'one rule'),
                            (['--coupling', 'loose', '--route', 'judge'], 'one rule'),
                            (['--coupling', 'scattered'], 'not accepted'),
                            (['--route', 'missing'], 'no route missing'),
                            (['--route', 'unbound'], 'names profile absent'),
                            (['--text', 'Unused.'], '--coupling POLICY or --route ROUTE')):
            refused = self.experiment('replay', state['round'], *args, ok=False)
            self.assertIn(cause, refused['stderr'])
        refused = self.experiment('replay', 'branch-unrecorded', '--coupling', 'loose', ok=False)
        self.assertIn('recorded branch round', refused['stderr'])
        self.assertEqual(self.rows('SELECT * FROM experiments'), [])
        self.assertEqual([row['id'] for row in self.rows('SELECT id FROM ensembles')], ['search'])

        started = self.experiment('replay', state['round'], '--route', 'judge')
        self.assertEqual((started['rule'], started['value'], started['recordedValue']),
                         ('route', 'judge', 'omp source low'))
        self.assertEqual((started['replay']['harness'], started['replay']['model'], started['replay']['effort']),
                         ('omp', 'judge-model', 'high'))
        self.assertEqual(started['replay']['coupling'], 'tight')
        operations = [row['operation'] for row in started['operations']]
        self.assertLess(operations.index('profile-bind'), operations.index('dispatch'))
        self.assertTrue(all(row['status'] == 'completed' for row in started['operations']), started)
        player, = started['replay']['players']
        self.assertEqual(self.round_row(started['round'])['command'], str(self.fixture.resolve()))
        streams, starts = self.started([player])
        args = starts[player]['args']
        self.assertEqual(args[args.index('--model') + 1], 'judge-model')
        self.settle(player, streams[player])
        self.assertEqual(len(self.result_message(started['id'])), 1)

    def test_noise_audit_reads_answers_disagreement_and_spread(self):
        self.experiment('noise', 'judge', '0', '--text', 'Score it.', ok=False)
        self.experiment('noise', 'judge', '3', ok=False)
        refused = self.experiment('noise', 'judge', '3', '--text', 'Score it.', ok=False)
        self.assertIn('caller\'s recorded Git workspace', refused['stderr'])
        with sqlite3.connect(self.db) as database:
            database.execute("UPDATE sessions SET workspace=? WHERE id='root'", (str(self.repo),))
        question = 'Score the parser from 1 to 9. Answer with the number only.\nλ'
        started = self.experiment('noise', 'judge', '3', '--text', question)
        ident = started['id']
        audit = started['audit']
        self.assertEqual((started['kind'], started['rule'], started['value']), ('noise', 'route', 'judge'))
        self.assertEqual((audit['harness'], audit['model'], audit['effort'], audit['input'], audit['sessions']),
                         ('omp', 'judge-model', 'high', question, 3))
        judges = [row['player'] for row in audit['players']]
        self.assertEqual(self.coupling(ident), 'loose')
        self.assertEqual(sorted(row['session'] for row in self.rows(
            'SELECT session FROM ensemble_members WHERE ensemble=?', (ident,))), sorted(judges))
        streams, starts = self.started(judges)
        self.assertEqual(len({observed['cwd'] for observed in starts.values()}), 3)
        self.assertEqual(len({observed['native'] for observed in starts.values()}), 3)
        for observed in starts.values():
            self.assertIn(question, observed['prompt'])
            self.assertEqual(observed['args'][observed['args'].index('--model') + 1], 'judge-model')
        self.assertEqual(len(set(self.tasks(judges))), 1)
        denied = self.call('message', 'judge-peer', judges[0], judges[1], 'guidance', 'I chose 4.', ok=False)
        self.assertIn('message-route-denied', denied['stderr'])
        for player, answer in zip(judges, ['4', ' 4\n', '7']):
            self.assertEqual(self.result_message(ident), [])
            self.settle(player, streams[player], body=answer)
        message, = self.result_message(ident)
        self.assertEqual((message['sender'], message['recipient']), (judges[-1], 'root'))

        audit = self.experiment('read', ident)['audit']
        self.assertEqual((audit['sessions'], audit['answered']), (3, 3))
        self.assertEqual(audit['answers'], [{'answer': '4', 'count': 2}, {'answer': '7', 'count': 1}])
        self.assertEqual(audit['disagreeingPairShare'], round(1 - 2 / 6, 4))
        self.assertTrue(audit['numeric'])
        self.assertAlmostEqual(audit['mean'], 5.0)
        self.assertAlmostEqual(audit['standardDeviation'], math.sqrt(3), places=9)

        self.experiment('record', ident)
        finding, = self.rows("SELECT * FROM knowledge WHERE author='root' AND id LIKE 'experiment-finding-%'")
        self.assertIn('Noise audit ' + ident + ' gave one input to 3 sessions on route judge', finding['claim'])
        self.assertIn('2 distinct answers', finding['claim'])
        for judge in judges:
            self.assertIn(judge, finding['evidence'])
        self.assertIn('3 of 3 sessions', finding['limits'])

    def test_choices_record_their_probability_and_a_fixed_seed_covers_every_option(self):
        options = ['claude', 'codex', 'omp']
        seeded = dict(self.route_environment, BATON_EXPERIMENT_SEED='20261204')
        made = [self.experiment('choose', 'reviewer', *options, env=seeded) for _ in range(24)]
        self.assertEqual([row['pick'] for row in made], seeded_picks(20261204, options, 24))
        self.assertEqual({row['pick'] for row in made}, set(options))
        for row in made:
            self.assertEqual((row['name'], row['options'], row['seeded']), ('reviewer', options, True))
            self.assertAlmostEqual(row['probability'], 1 / 3)
        free = self.experiment('choose', 'route', 'mid-claude', 'mid-gpt')
        self.assertIn(free['pick'], ['mid-claude', 'mid-gpt'])
        self.assertEqual((free['probability'], free['seeded']), (0.5, False))
        self.assertEqual(self.experiment('read', free['id']), free)
        for args in (['reviewer', 'claude'], ['reviewer', 'claude', 'claude'], ['reviewer']):
            refused = self.experiment('choose', *args, ok=False)
            self.assertIn('two or more distinct options', refused['stderr'])
        refused = self.experiment('choose', 'reviewer', 'a', 'b', ok=False,
                                  env=dict(self.route_environment, BATON_EXPERIMENT_SEED='seven'))
        self.assertIn('nonnegative integer', refused['stderr'])
        listed = self.experiment('read')
        self.assertEqual(listed['experiments'], [])
        self.assertEqual([row['id'] for row in listed['choices']], [row['id'] for row in [*made, free]])


if __name__ == '__main__':
    unittest.main()
