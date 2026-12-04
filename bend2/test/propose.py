"""Exercise the structure proposal and its score through the Baton CLI."""
import itertools
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest

import fixture_teardown


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).absolute()
GIT_ENV = {'GIT_AUTHOR_NAME': 'propose test', 'GIT_AUTHOR_EMAIL': 'propose-test',
           'GIT_COMMITTER_NAME': 'propose test', 'GIT_COMMITTER_EMAIL': 'propose-test',
           'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull}

A1, A2, A3 = 'alpha/a1', 'alpha/a2', 'alpha/a3'
B1, B2, B3 = 'beta/b1', 'beta/b2', 'beta/b3'
C1, C2 = 'gamma/c1', 'gamma/c2'

# alpha and beta change together often; gamma changes with them once.
HISTORY = [
    [A1, A2, A3],
    [A1, A2],
    [B1, B2, B3],
    [B2, B3],
    [A1, B1],
    [A2, B2],
    [A3, B3],
    [A1, A2, B1, B2],
    [C1, C2],
    [C1, C2],
    [C1, C2],
    [C1, A1],
]
DIVISION = {'front': ['alpha/'], 'back': ['beta/'], 'tools': ['gamma/']}
FRACTIONS = [1 / 2, 1 / 3, 1 / 4, 1 / 5, 1 / 7, 1 / 10, 1 / 15, 1 / 25, 1 / 50, 1 / 100, 1 / 200]


def pair_weights(history):
    pairs = {}
    for files in history:
        n = len(files)
        for a, b in itertools.combinations(sorted(files), 2):
            pairs[(a, b)] = pairs.get((a, b), 0.0) + 2.0 / (n * (n - 1))
    return pairs


def owner(path):
    for name, prefixes in DIVISION.items():
        if any(path.startswith(prefix) for prefix in prefixes):
            return name
    return None


def chance(history):
    """Inside and crossing weight of DIVISION and the crossing weight 2 W a_i a_j a random graph gives."""
    inside = {name: 0.0 for name in DIVISION}
    cross = {}
    for (a, b), weight in pair_weights(history).items():
        x, y = owner(a), owner(b)
        if x == y:
            inside[x] += weight
        else:
            key = tuple(sorted((x, y), key=list(DIVISION).index))
            cross[key] = cross.get(key, 0.0) + weight
    total = sum(inside.values()) + sum(cross.values())
    share = {name: (2 * inside[name] + sum(w for key, w in cross.items() if name in key)) / (2 * total)
             for name in DIVISION}
    return cross, {key: 2 * total * share[key[0]] * share[key[1]] for key in cross}


def dodge_limit(clearance, fraction):
    """Maximum over p of p(1-f)q^i/(f+(1-f)q^i), by golden-section search."""
    def aoq(p):
        q = 1.0 - p
        return p * (1 - fraction) * q ** clearance / (fraction + (1 - fraction) * q ** clearance)
    low, high = 0.0, 1.0
    ratio = (5 ** 0.5 - 1) / 2
    while high - low > 1e-13:
        a = high - ratio * (high - low)
        b = low + ratio * (high - low)
        if aoq(a) < aoq(b):
            low = a
        else:
            high = b
    return aoq((low + high) / 2)


class Propose(unittest.TestCase):
    def setUp(self):
        work = ROOT / '.scratch/bend2'
        work.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='propose-')
        self.addCleanup(temp.cleanup)
        self.dir = Path(os.path.realpath(temp.name))
        self.db = self.dir / 'state.db'
        self.repo = self.dir / 'repo'
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith('BATON')}
        self.env.update(BATON_DATABASE=str(self.db), BATON_SESSION='lead')
        self.addCleanup(self.shutdown)
        for actor in ('operator', 'lead', 'worker', 'checker', 'outsider'):
            self.call('attach', actor, 'claude-code', '', '')
        self.call('role', 'operator', 'operator')
        self.call('role', 'lead', 'principal-conductor')
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        # structure reads commits with exactly one parent, so the history starts below a root commit.
        self.git('commit', '-q', '--allow-empty', '-m', 'root')
        for index, files in enumerate(HISTORY):
            for name in files:
                path = self.repo / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, 'a', encoding='utf-8') as handle:
                    handle.write('c%d\n' % index)
            self.git('add', '--', *files)
            self.git('commit', '-q', '-m', 'c%d' % index)
        self.sql('UPDATE sessions SET workspace=? WHERE id=?', (str(self.repo), 'lead'))
        self.sql("UPDATE sessions SET parent='lead', model='model-one' WHERE id='worker'")
        self.sql("UPDATE sessions SET parent='lead', model='model-two' WHERE id='checker'")

    def git(self, *args):
        result = subprocess.run(['git', *map(str, args)], cwd=self.repo,
                                env={**os.environ, **GIT_ENV}, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def run_coord(self, *args):
        return subprocess.run([str(EXE), *map(str, args)], env=self.env, text=True, capture_output=True)

    def call(self, *args):
        result = self.run_coord(self.db, *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def shutdown(self):
        fixture_teardown.shut_down(EXE, self.db, self.dir, self.env)

    def sql(self, statement, params=()):
        with sqlite3.connect(self.db) as db:
            return db.execute(statement, params).fetchall()

    def propose(self, *args):
        return self.call('as', 'lead', 'propose', *args)

    def stated(self, *extra):
        return self.propose(*extra, *('%s=%s' % (name, ','.join(paths)) for name, paths in DIVISION.items()))

    def verified(self, author, results, selected=None):
        """Record one verified claim of AUTHOR per result, each verified by the outsider."""
        for index, result in enumerate(results):
            finding = '%s-%d-%d' % (author, index, len(self.sql('SELECT 1 FROM finding_verifications')))
            self.sql('INSERT INTO finding_verifications(finding,author,verifier,result,evidence,own) VALUES(?,?,?,?,?,0)',
                     (finding, author, 'outsider', result, 'ran it again'))
            if selected is not None:
                self.sql('INSERT INTO inspection_draws(finding,player,plan,after_verification,phase,held,probability,draw,selected) '
                         'VALUES(?,?,1,0,?,NULL,0.5,0.7,?)', (finding, author, 'sampling', selected))

    def test_the_division_is_the_structure_partition_with_its_coupling(self):
        answer = self.stated()
        proposal = answer['proposal']
        partition = self.call('as', 'lead', 'structure', 'partition',
                              *('%s=%s' % (name, ','.join(paths)) for name, paths in DIVISION.items()))
        self.assertEqual(proposal['partition'], partition)
        cross, expected = chance(HISTORY)
        pairs = {(row['a'], row['b']): row for row in proposal['coupling']['pairs']}
        self.assertEqual(set(pairs), set(cross))
        for key in cross:
            self.assertAlmostEqual(pairs[key]['weight'], cross[key], places=5, msg=key)
            self.assertAlmostEqual(pairs[key]['expectedByChance'], expected[key], places=5, msg=key)
            self.assertEqual(pairs[key]['coupling'], 'tight' if cross[key] > expected[key] else 'loose', key)
        # front and back change together more than chance gives; tools does not.
        self.assertGreater(cross[('front', 'back')], expected[('front', 'back')])
        self.assertLess(cross[('front', 'tools')], expected[('front', 'tools')])
        self.assertEqual(proposal['coupling']['tight'], [['front', 'back']])
        self.assertEqual(proposal['coupling']['loose'], ['tools'])
        self.assertEqual(proposal['coupling']['review'], 'sealed')
        self.assertEqual(proposal['predictions']['sessions'], 4)

    def test_the_cluster_division_has_no_pair_above_chance(self):
        proposal = self.propose('--clusters')['proposal']
        clusters = self.call('as', 'lead', 'structure', 'partition', '--clusters')
        self.assertEqual(proposal['partition'], clusters)
        self.assertGreaterEqual(len(proposal['partition']['assignments']), 2)
        self.assertEqual(proposal['coupling']['tight'], [])
        self.assertEqual([row['coupling'] for row in proposal['coupling']['pairs']],
                         ['loose'] * len(proposal['coupling']['pairs']))
        self.assertEqual(sorted(proposal['coupling']['loose']),
                         sorted(row['name'] for row in proposal['partition']['assignments']))

    def test_each_plan_has_the_smallest_clearance_that_meets_the_target(self):
        for target in (0.1, 0.02):
            verification = self.stated('--target', target)['proposal']['verification']
            self.assertEqual(verification['target'], target)
            plans = verification['plans']
            self.assertEqual(len(plans), len(FRACTIONS))
            for plan, fraction in zip(plans, FRACTIONS):
                self.assertAlmostEqual(plan['fraction'], fraction, places=5)
                clearance = plan['clearance']
                self.assertLessEqual(dodge_limit(clearance, fraction), target + 1e-9, plan)
                if clearance > 1:
                    self.assertGreater(dodge_limit(clearance - 1, fraction), target, plan)
                self.assertAlmostEqual(plan['dodgeLimit'], dodge_limit(clearance, fraction), places=5)
                self.assertAlmostEqual(plan['liebermanLimit'], (1 / fraction - 1) / (clearance + 1 / fraction), places=5)
                self.assertIsNone(plan['expectedVerifiedShare'])
            # No claim is verified, so no route and no plan is named.
            self.assertIsNone(verification['plan'])
            self.assertIn('No claim has a verification', verification['planReason'])

    def test_without_a_target_no_plan_is_computed(self):
        proposal = self.stated()['proposal']
        self.assertIsNone(proposal['verification']['target'])
        self.assertEqual(proposal['verification']['plans'], [])
        self.assertIn('No target was given', proposal['verification']['planReason'])
        self.assertIsNone(proposal['predictions']['outgoingDefectBound'])

    def test_routes_and_the_plan_follow_the_verified_claims(self):
        self.propose()  # creates the tables
        self.verified('worker', ['holds', 'holds', 'holds', 'fails'])
        self.verified('checker', ['holds', 'fails'])
        proposal = self.stated('--target', 0.05)['proposal']
        routes = proposal['routes']
        history = {row['model']: row for row in routes['history']}
        self.assertEqual((history['model-one']['verifiedClaims'], history['model-one']['failedClaims']), (4, 1))
        self.assertEqual((history['model-two']['verifiedClaims'], history['model-two']['failedClaims']), (2, 1))
        self.assertEqual(routes['author']['model'], 'model-one')
        self.assertAlmostEqual(routes['author']['failedShare'], 0.25)
        self.assertIsNone(routes['authorReason'])
        self.assertEqual([row['model'] for row in routes['reviewers']], ['model-two'])
        verification = proposal['verification']
        self.assertAlmostEqual(verification['observedFailedShare'], 0.25)
        shares = []
        for plan in verification['plans']:
            f, i = plan['fraction'], plan['clearance']
            share = f / (f + (1 - f) * 0.75 ** i)
            self.assertAlmostEqual(plan['expectedVerifiedShare'], share, places=4)
            shares.append((share, -f, plan))
        best = min(shares, key=lambda item: item[:2])[2]
        self.assertEqual(verification['plan'], best)
        self.assertIsNone(verification['planReason'])
        self.assertEqual(proposal['predictions']['outgoingDefectBound'],
                         {'dodge': best['dodgeLimit'], 'lieberman': best['liebermanLimit']})

    def test_predictions_state_what_the_records_do_not_support(self):
        self.sql("INSERT INTO usage_windows(recorded_at,harness,account,window,resets_at,reset_source,used_fraction,receipt) "
                 "VALUES(1000,'claude-code','a','five_hour',9000,'provider',0.20,'r1'),"
                 "(2000,'claude-code','a','five_hour',9000,'provider',0.32,'r2')")
        predictions = self.stated()['proposal']['predictions']
        self.assertIsNone(predictions['acceptedPerHour'])
        self.assertIn('three distinct', predictions['acceptedPerHourReason'])
        self.assertFalse(predictions['scalability']['identified'])
        usage = predictions['usage']
        self.assertEqual(len(usage), 1)
        self.assertAlmostEqual(usage[0]['riseRecorded'], 0.12)
        self.assertEqual(usage[0]['acceptedRecorded'], 0)
        self.assertIsNone(usage[0]['risePerAccepted'])
        self.assertIsNone(usage[0]['predictedRise'])

    def test_a_proposal_is_stored_listed_and_scored(self):
        self.assertEqual(self.propose(), {'proposals': []})
        first = self.stated('--target', 0.05)
        second = self.propose('--clusters')
        listed = self.propose()['proposals']
        self.assertEqual([row['id'] for row in listed], [second['id'], first['id']])
        self.assertEqual(listed[1]['target'], 0.05)
        self.assertEqual(listed[1]['assignments'], 3)
        self.assertEqual(listed[1]['sessions'], 4)
        self.assertEqual(first['owner'], 'lead')
        # Records made after the proposal: three claims that no draw selected, one failed, and one selected claim.
        self.verified('worker', ['holds', 'fails', 'holds'], selected=0)
        self.verified('checker', ['fails'], selected=1)
        self.verified('outsider', ['fails'], selected=0)  # not under the owner
        score = self.propose('score', first['id'])
        self.assertEqual(score['id'], first['id'])
        self.assertEqual(score['sessions'], {'predicted': 4, 'ran': 0})
        defects = score['outgoingDefects']
        self.assertEqual(defects['target'], 0.05)
        self.assertEqual((defects['verifiedClaims'], defects['failedClaims']), (4, 2))
        self.assertEqual((defects['unselectedVerified'], defects['unselectedFailed']), (3, 1))
        self.assertAlmostEqual(defects['escapedShare'], 1 / 3, places=5)
        self.assertEqual(score['acceptedPerHour']['accepted'], 0)
        self.assertEqual(score['usage']['actual'], [])
        # Without an ID the latest proposal of the caller is scored.
        self.assertEqual(self.propose('score')['id'], second['id'])

    def test_refusals(self):
        for args in (['--clusters', 'front=alpha/'], [ '--target', '0.05'], ['front'], ['front=']):
            result = self.run_coord(self.db, 'as', 'lead', 'propose', *args)
            self.assertEqual(result.returncode, 2, (args, result.stdout, result.stderr))
        for target in ('0', '1', '1.5', 'x', '-0.1'):
            result = self.run_coord(self.db, 'as', 'lead', 'propose', '--target', target, 'front=alpha/')
            self.assertEqual(result.returncode, 2, (target, result.stdout, result.stderr))
            self.assertIn('decimal number above 0 and below 1', result.stderr)
        result = self.run_coord(self.db, 'as', 'lead', 'propose', 'score', 'missing')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('proposal-missing', result.stderr)
        self.assertEqual(self.sql('SELECT count(*) FROM proposals'), [(0,)])


if __name__ == '__main__':
    unittest.main()
