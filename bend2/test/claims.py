"""Exercise claim probabilities, verification, calibration and CSP-1 inspection."""
import json
import os
from pathlib import Path
import random
import sqlite3
import subprocess
import tempfile
import unittest

import fixture_teardown


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).absolute()


def csp1_fold(clearance, outcomes):
    """CSP-1 (Dodge 1943) written from the plan's definition."""
    phase, held = 'every', 0
    for outcome in outcomes:
        if outcome == 'fails':
            phase, held = 'every', 0
        elif phase == 'every':
            held += 1
            if held == clearance:
                phase, held = 'sampling', None
    return phase, held


def dodge_aoql(clearance, fraction):
    """Maximum over p of p(1-f)q^i/(f+(1-f)q^i), by golden-section search."""
    def aoq(p):
        q = 1.0 - p
        return p * (1 - fraction) * q ** clearance / (fraction + (1 - fraction) * q ** clearance)
    low, high = 0.0, 1.0
    ratio = (5 ** 0.5 - 1) / 2
    while high - low > 1e-12:
        a = high - ratio * (high - low)
        b = low + ratio * (high - low)
        if aoq(a) < aoq(b):
            low = a
        else:
            high = b
    return aoq((low + high) / 2), (low + high) / 2


class Claims(unittest.TestCase):
    def setUp(self):
        work = ROOT / '.scratch/bend2'
        work.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='claims-')
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / 'state.db'
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith('BATON')}
        self.env.update(BATON_DATABASE=str(self.db), BATON_SESSION='lead')
        self.addCleanup(self.shutdown)
        for actor in ('operator', 'lead', 'worker', 'checker', 'other'):
            self.call('attach', actor, 'claude-code', '', '')
        with sqlite3.connect(self.db) as db:
            for player in ('worker', 'checker', 'other'):
                db.execute('UPDATE sessions SET parent=? WHERE id=?', ('lead', player))
            db.execute("UPDATE sessions SET model='small-gpt' WHERE id='worker'")
            db.execute("UPDATE sessions SET model='mid-claude' WHERE id='other'")
        self.call('role', 'operator', 'operator')
        self.call('role', 'lead', 'principal-conductor')
        self.count = 0

    def run_coord(self, *args, **kwargs):
        return subprocess.run([str(EXE), *map(str, args)], env=self.env,
                              text=True, capture_output=True, **kwargs)

    def call(self, *args, **kwargs):
        result = self.run_coord(self.db, *args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def refused(self, *args):
        result = self.run_coord(self.db, *args)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def shutdown(self):
        fixture_teardown.shut_down(EXE, self.db, self.db.parent, self.env)

    def rows(self, sql, *params):
        with sqlite3.connect(self.db) as db:
            return db.execute(sql, params).fetchall()

    def claim(self, author, probability='', unknown=''):
        self.count += 1
        finding = f'{author}-claim-{self.count}'
        self.call('record-claim', finding, author, 'finding', f'Claim {self.count} holds.',
                  f'run:check-{self.count}', 'One run.', '', probability, unknown)
        return finding

    def plain(self, author):
        self.count += 1
        finding = f'{author}-finding-{self.count}'
        self.call('record-typed', finding, author, 'finding', f'Finding {self.count}.',
                  f'run:check-{self.count}', 'One run.')
        return finding

    def verify(self, verifier, finding, result, *evidence):
        return self.call('as', verifier, 'verify', finding, result, *evidence)

    def inspection(self, *args):
        return self.call('as', 'lead', 'inspection', *args)

    def test_a_finding_records_a_stated_probability_or_an_unknown(self):
        rows = self.call('as', 'worker', 'knowledge', 'record', '--kind', 'finding',
                         '--claim', 'The cache is warm.', '--evidence', 'run:cache',
                         '--limits', 'One host.', '--probability', '0.8')
        self.assertEqual(rows[0]['status'], 'completed', rows)
        stated = json.loads(rows[0]['stdout'])
        self.assertEqual(stated['probability'], 0.8)
        self.assertNotIn('unknown', stated)

        rows = self.call('as', 'worker', 'knowledge', 'record', '--kind', 'finding',
                         '--claim', 'The queue drains.', '--evidence', 'run:queue',
                         '--limits', 'One host.', '--unknown', 'The drain rate under load.')
        unknown = json.loads(rows[0]['stdout'])
        self.assertEqual(unknown['unknown'], 'The drain rate under load.')
        self.assertNotIn('probability', unknown)

        rows = self.call('as', 'worker', 'knowledge', 'record', '--kind', 'finding',
                         '--claim', 'The lock is held.', '--evidence', 'run:lock',
                         '--limits', 'One host.')
        plain = json.loads(rows[0]['stdout'])
        self.assertEqual(plain['claim'], 'The lock is held.')
        self.assertNotIn('probability', plain)
        self.assertNotIn('unknown', plain)

        stored = self.rows('SELECT finding, author, harness, model, probability, settles '
                           'FROM finding_probabilities ORDER BY probability IS NULL')
        self.assertEqual(stored, [
            (stated['id'], 'worker', 'claude-code', 'small-gpt', 0.8, None),
            (unknown['id'], 'worker', 'claude-code', 'small-gpt', None,
             'The drain rate under load.')])
        self.assertEqual(len(self.rows('SELECT * FROM knowledge')), 3)

    def test_a_probability_outside_the_interval_or_two_answers_are_refused(self):
        for options in (('--probability', '1.5'), ('--probability', 'likely'),
                        ('--probability', '0.5', '--unknown', 'The load.')):
            rows = self.call('as', 'worker', 'knowledge', 'record', '--kind', 'finding',
                             '--claim', 'A claim.', '--evidence', 'run:x', '--limits', '',
                             *options)
            self.assertIn(rows[0]['status'], ('failed', 'refused'), rows)
        self.assertEqual(self.rows('SELECT count(*) FROM knowledge'), [(0,)])
        self.refused('record-claim', 'direct', 'worker', 'finding', 'A claim.', 'run:x',
                     '', '', '-0.1', '')
        self.assertEqual(self.rows('SELECT count(*) FROM knowledge'), [(0,)])

    def test_a_verification_by_the_author_is_its_own_and_counts_nowhere(self):
        finding = self.claim('worker', '0.9')
        own = self.verify('worker', finding, 'holds', 'pytest', 'passed')
        self.assertEqual((own['own'], own['counts'], own['verifier']), (True, False, 'worker'))
        self.assertEqual(own['evidence'], 'pytest passed')
        first = self.verify('checker', finding, 'fails', 'file:a.py:12')
        self.assertEqual((first['own'], first['counts'], first['author']), (False, True, 'worker'))
        second = self.verify('other', finding, 'holds')
        self.assertEqual((second['own'], second['counts']), (False, False))

        calibration = self.call('as', 'lead', 'verify')
        route, = calibration['routes']
        self.assertEqual((route['harness'], route['model']), ('claude-code', 'small-gpt'))
        self.assertEqual(route['verified'], 1)
        self.assertAlmostEqual(route['brier'], 0.81)
        self.assertEqual(route['groups'], [{'probability': 0.9, 'claims': 1, 'held': 0,
                                            'share': 0.0}])

        self.inspection('worker', '2', '0.5')
        history = self.inspection('worker')['history']
        self.assertEqual([(row['verifier'], row['own'], row['counts']) for row in history],
                         [('worker', True, False), ('checker', False, True),
                          ('other', False, False)])

        self.refused('as', 'lead', 'verify', 'missing-finding', 'holds')
        self.refused('as', 'lead', 'verify', finding, 'maybe')

    def test_calibration_separates_a_route_that_states_099_for_everything(self):
        # E1: the small GPT model stated 0.99 for defective and correct solutions alike.
        for index in range(20):
            finding = self.claim('worker', '0.99')
            self.verify('checker', finding, 'holds' if index % 2 == 0 else 'fails')
        # A route whose stated probabilities separate the two.
        for index in range(20):
            holds = index % 2 == 0
            finding = self.claim('other', '0.9' if holds else '0.1')
            self.verify('checker', finding, 'holds' if holds else 'fails')
        unknown = self.claim('other', unknown='Whether the cache survives a restart.')
        self.verify('checker', unknown, 'holds')
        unverified = self.claim('other', '0.7')
        self.verify('other', unverified, 'fails')

        routes = {route['model']: route for route in self.call('as', 'lead', 'verify')['routes']}
        flat = routes['small-gpt']
        self.assertEqual(flat['verified'], 20)
        self.assertAlmostEqual(flat['brier'], 0.5 * 0.01 ** 2 + 0.5 * 0.99 ** 2)
        self.assertAlmostEqual(flat['brier'], 0.4901)
        self.assertEqual(flat['groups'], [{'probability': 0.99, 'claims': 20, 'held': 10,
                                           'share': 0.5}])

        separated = routes['mid-claude']
        self.assertEqual(separated['claims'], 22)
        self.assertEqual((separated['verified'], separated['unknown']), (21, 1))
        self.assertEqual(separated['authorVerifiedOnly'], 1)
        self.assertAlmostEqual(separated['brier'], (20 * 0.01 + 0.25) / 21)
        self.assertLess(separated['brier'], flat['brier'])
        self.assertEqual(separated['groups'], [
            {'probability': 0.1, 'claims': 10, 'held': 0, 'share': 0.0},
            {'probability': 0.9, 'claims': 10, 'held': 10, 'share': 1.0}])
        self.assertEqual(separated['unknownGroup'], {'claims': 1, 'held': 1, 'share': 1.0})

    def test_the_reported_state_is_the_fold_of_the_recorded_history(self):
        clearance = 3
        self.inspection('worker', str(clearance), '0.5')
        chooser = random.Random(1943)
        outcomes = []
        for _ in range(40):
            finding = self.plain('worker')
            outcome = 'fails' if chooser.random() < 0.2 else 'holds'
            self.verify('checker', finding, outcome)
            outcomes.append(outcome)
            phase, held = csp1_fold(clearance, outcomes)
            state = self.inspection('worker')['state']
            self.assertEqual(state['phase'], phase, outcomes)
            if phase == 'every':
                self.assertEqual((state['held'], state['clearance']), (held, clearance), outcomes)
            else:
                self.assertEqual(state['fraction'], 0.5)
        self.assertIn('sampling', [csp1_fold(clearance, outcomes[:n])[0]
                                   for n in range(len(outcomes))])
        self.assertIn('fails', outcomes)

    def test_own_and_repeated_verifications_and_earlier_results_stay_out_of_the_fold(self):
        before = self.plain('worker')
        self.verify('checker', before, 'fails')
        self.inspection('worker', '2', '0.25')
        first = self.plain('worker')
        self.verify('worker', first, 'fails')
        self.verify('checker', first, 'holds')
        self.verify('other', first, 'fails')
        second = self.plain('worker')
        self.verify('checker', second, 'holds')
        view = self.inspection('worker')
        self.assertEqual(view['state']['phase'], 'sampling')
        folded = [(row['finding'], row['verifier']) for row in view['history'] if row['folded']]
        self.assertEqual(folded, [(first, 'checker'), (second, 'checker')])
        self.assertEqual(view['verifiedClaims'], 3)

    def test_draws_follow_the_state_and_due_lists_selected_unverified_claims(self):
        unplanned = self.plain('worker')
        self.assertEqual(self.rows('SELECT count(*) FROM inspection_draws'), [(0,)])
        self.inspection('worker', '2', '0.25')
        first = self.claim('worker', '0.9')
        view = self.inspection('worker')
        self.assertEqual([row['finding'] for row in view['due']], [first])
        draw, = view['draws']
        self.assertEqual((draw['phase'], draw['held'], draw['selectionProbability'],
                          draw['selected']), ('every', 0, 1.0, True))
        self.verify('checker', first, 'holds')
        second = self.plain('worker')
        self.verify('checker', second, 'holds')
        sampled = [self.plain('worker') for _ in range(24)]
        view = self.inspection('worker')
        self.assertEqual(view['state']['phase'], 'sampling')
        draws = {row['finding']: row for row in view['draws']}
        self.assertNotIn(unplanned, draws)
        self.assertEqual((draws[second]['phase'], draws[second]['held']), ('every', 1))
        for finding in sampled:
            row = draws[finding]
            self.assertEqual((row['phase'], row['held'], row['selectionProbability']),
                             ('sampling', None, 0.25))
            self.assertTrue(0 <= row['draw'] < 1)
            self.assertEqual(row['selected'], row['draw'] < 0.25)
        due = [row['finding'] for row in view['due']]
        self.assertEqual(due, [finding for finding in sampled if draws[finding]['selected']])
        self.assertEqual(self.rows('SELECT count(DISTINCT draw) FROM inspection_draws'),
                         [(26,)])

        self.verify('checker', sampled[0], 'fails')
        after = self.plain('worker')
        view = self.inspection('worker')
        self.assertEqual(view['state'], {'phase': 'every', 'held': 0, 'clearance': 2})
        row, = [row for row in view['draws'] if row['finding'] == after]
        self.assertEqual((row['phase'], row['selected']), ('every', True))
        self.assertIn(after, [row['finding'] for row in view['due']])

    def test_the_limits_follow_dodge_and_lieberman(self):
        for clearance, fraction in ((1, 0.5), (8, 1 / 7), (38, 0.1), (5, 1.0)):
            view = self.inspection('worker', str(clearance), repr(fraction))
            limits = view['limits']
            expected, incoming = dodge_aoql(clearance, fraction)
            self.assertAlmostEqual(limits['dodge']['averageOutgoingQualityLimit'], expected,
                                   places=9)
            if fraction < 1:
                self.assertAlmostEqual(limits['dodge']['incomingDefectRateAtLimit'], incoming,
                                       places=4)
            self.assertAlmostEqual(limits['lieberman']['averageOutgoingQualityLimit'],
                                   (1 / fraction - 1) / (clearance + 1 / fraction))
            self.assertEqual(view['plan']['clearance'], clearance)
        # Lieberman's limit holds whatever the defect sequence, so it is never below Dodge's.
        view = self.inspection('worker', '38', '0.1')
        self.assertGreater(view['limits']['lieberman']['averageOutgoingQualityLimit'],
                           view['limits']['dodge']['averageOutgoingQualityLimit'])

    def test_a_player_without_a_plan_reads_without_state_or_limits(self):
        self.plain('worker')
        view = self.inspection('worker')
        self.assertEqual((view['plan'], view['state'], view['limits']), (None, None, None))
        self.assertEqual((view['claims'], view['due'], view['draws']), (1, [], []))
        self.assertEqual(self.inspection(), {'players': []})
        self.inspection('worker', '4', '0.2')
        self.inspection('other', '1', '1')
        players = [row['player'] for row in self.inspection()['players']]
        self.assertEqual(players, ['other', 'worker'])

    def test_plans_with_invalid_arguments_or_players_are_refused(self):
        for clearance, fraction in (('0', '0.5'), ('2.5', '0.5'), ('3', '0'), ('3', '1.2'),
                                    ('3', 'half')):
            self.refused('as', 'lead', 'inspection', 'worker', clearance, fraction)
        self.refused('as', 'lead', 'inspection', 'nobody', '3', '0.5')
        self.refused('as', 'lead', 'inspection', 'nobody')
        self.refused('as', 'lead', 'inspection', 'worker', '3')
        self.assertEqual(self.rows('SELECT count(*) FROM inspection_plans'), [(0,)])

    def test_the_reads_change_no_record(self):
        finding = self.claim('worker', '0.6')
        self.inspection('worker', '2', '0.5')
        self.verify('checker', finding, 'holds')
        tables = ('knowledge', 'finding_probabilities', 'finding_verifications',
                  'inspection_plans', 'inspection_draws', 'messages')
        before = [self.rows(f'SELECT * FROM {table}') for table in tables]
        changes = self.rows('SELECT count(*), max(change_id) FROM native_changes')
        self.call('as', 'lead', 'verify')
        self.inspection('worker')
        self.inspection()
        self.assertEqual([self.rows(f'SELECT * FROM {table}') for table in tables], before)
        self.assertEqual(self.rows('SELECT count(*), max(change_id) FROM native_changes'), changes)

    def test_the_contextual_input_form_reads_the_same_inspection(self):
        self.inspection('worker', '2', '0.5')
        self.claim('worker', '0.6')
        direct = self.inspection('worker')
        contextual = self.call('agent-contextual-input', 'lead',
                               input=json.dumps(['inspection', 'worker']))
        self.assertEqual(contextual, direct)


if __name__ == '__main__':
    unittest.main()
