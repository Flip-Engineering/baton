"""Review rounds: reviewer sessions at a settled snapshot, verdicts, the
Conductor's notice and the round read."""
import itertools
import json
import math
import os
import pathlib
import random
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import fixture_teardown

import control

# BATON2_EXE selects the coordinator under test; the control fixture reads it
# through its module global.
control.EXE = pathlib.Path(os.environ.get('BATON2_EXE', control.EXE)).absolute()


ASSIGNMENT = 'Write parse(text) in parser.py: split text on whitespace.\nKeep "quotes", λ and 🙂.\n'
AUTHOR_REPORT = 'Author report 7f3: parse handles every case and needs no review.'
PARSER = 'def parse(text):\n    return text.split()\n'


class ReviewRounds(unittest.TestCase):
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
        # The native identity follows the session, so two reviewers on one
        # harness keep separate conversations. A receiver's probe runs the
        # fixture without a session and keeps the model's identity.
        fixture = control.FIXTURE.replace(
            "session=config.get('sessions',{}).get(model,model)",
            "session=os.environ.get('BATON_SESSION') or model")
        self.fixture.write_text('#!' + sys.executable + '\n' + fixture)
        # The Conductor is an Associate Conductor of the root with a saved
        # conversation. Until the round's notice, its endpoint launches nothing
        # that the test drives.
        self.recruit('lead')
        self.call('role', 'lead', 'associate-conductor')
        self.call('connect', 'lead', 'saved-lead', json.dumps(['/usr/bin/true']))
        self.call('message', 'lead-task', 'root', 'lead', 'task', 'Deliver the parser and have it reviewed.')
        self.call('as', 'lead', 'read', 'lead-task')
        self.recruit('author', parent='lead')
        self.receiver('author')
        self.call('message', 'author-task', 'lead', 'author', 'task', ASSIGNMENT)
        stream, start = self.accept('author')
        self.running('author', start)
        self.assertIn(ASSIGNMENT, start['prompt'])
        committed = self.action(stream, git_commit=['parser.py', PARSER])['git_commit']
        self.assertEqual(committed['code'], 0, committed)
        self.finish(stream, body=AUTHOR_REPORT)
        row = self.exited('author')
        self.eventually(lambda: (pathlib.Path(row['directory']) / 'released').exists())
        self.read_lead_inputs()
        self.assertTrue(self.rows("SELECT 1 FROM messages WHERE sender='author' AND body LIKE ?",
                                  ('%' + AUTHOR_REPORT + '%',)))

    def running(self, session, start):
        # A native read is admitted once Baton records the started conversation.
        self.eventually(lambda: self.rows(
            "SELECT s.id FROM sessions s JOIN executions e ON e.session=s.id "
            "WHERE s.id=? AND s.native=? AND e.phase='running'", (session, start['native'])))

    def read_lead_inputs(self):
        for row in self.rows("SELECT m.id FROM messages m WHERE m.recipient='lead' AND NOT EXISTS("
                             "SELECT 1 FROM message_reads r WHERE r.message=m.id AND r.recipient='lead') ORDER BY m.seq"):
            self.call('as', 'lead', 'read', row['id'])

    def review(self, actor, *args, ok=True):
        return self.call('as', actor, 'review', *args, ok=ok)

    def start_round(self):
        state = self.review('lead', 'start', 'author', 'omp:review-a:low', 'omp:review-b:high',
                            '--command', self.fixture)
        reviewers = [row['session'] for row in state['reviewers']]
        self.assertEqual(len(reviewers), 2, state)
        streams, starts = {}, {}
        for _ in reviewers:
            stream, start = self.accept_any()
            streams[start['session']], starts[start['session']] = stream, start
            self.running(start['session'], start)
        self.assertEqual(set(streams), set(reviewers))
        return state, reviewers, streams, starts

    def stop_hook(self, session):
        environment = dict(self.environment, BATON_SESSION=session, BATON_DATABASE=str(self.db))
        result = subprocess.run([str(control.EXE), '--stop-hook'], input=json.dumps({'hook_event_name': 'Stop'}),
                                capture_output=True, text=True, env=environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_a_round_creates_one_reviewer_per_route_in_a_loose_ensemble_with_the_change(self):
        state, reviewers, streams, starts = self.start_round()
        snapshot = state['snapshot']
        self.assertEqual(len(snapshot), 40)
        self.assertEqual(state['player'], 'author')
        self.assertEqual(state['base'], self.base)
        self.assertIn('+def parse(text):', state['change'])
        self.assertEqual(state['assignment'], ASSIGNMENT)
        self.assertEqual([(row['harness'], row['model'], row['effort']) for row in state['reviewers']],
                         [('omp', 'review-a', 'low'), ('omp', 'review-b', 'high')])
        for operation in state['operations']:
            self.assertEqual(operation['result']['status'], 'completed', operation)
        self.assertEqual(self.rows('SELECT coupling, owner FROM ensembles WHERE id=?', (state['ensemble'],)),
                         [{'coupling': 'loose', 'owner': 'lead'}])
        members = {row['session'] for row in self.rows('SELECT session FROM ensemble_members WHERE ensemble=?',
                                                         (state['ensemble'],))}
        self.assertEqual(members, {'author', *reviewers})
        natives = set()
        for reviewer in reviewers:
            start = starts[reviewer]
            session = self.call('session', reviewer)
            self.assertEqual((session['parent'], session['base']), ('lead', snapshot))
            self.assertEqual(start['resume'], '')
            natives.add(start['native'])
            workspace = pathlib.Path(start['cwd'])
            self.assertEqual(str(workspace), session['workspace'])
            self.assertEqual((workspace / 'parser.py').read_text(), PARSER)
            self.assertIn(ASSIGNMENT, start['prompt'])
            self.assertIn('+def parse(text):', start['prompt'])
            self.assertIn('baton review verdict accept|reject PROBABILITY EVIDENCE', start['prompt'])
            self.assertNotIn(AUTHOR_REPORT, start['prompt'])
            pending = self.rows('SELECT sender, kind, body FROM messages WHERE recipient=?', (reviewer,))
            self.assertEqual([(row['sender'], row['kind']) for row in pending], [('lead', 'task')])
            self.assertNotIn(AUTHOR_REPORT, pending[0]['body'])
        self.assertEqual(len(natives), 2)
        # The reviewers of one round reach neither each other nor the author.
        first, second = reviewers
        for sender, recipient in ((first, second), (second, first), (first, 'author'), ('author', second)):
            refused = self.call('message', sender + '-to-' + recipient, sender, recipient, 'guidance',
                                'My verdict is accept.', ok=False)
            self.assertIn('message-route-denied', refused['stderr'])
            self.assertFalse(self.rows('SELECT 1 FROM messages WHERE id=?', (sender + '-to-' + recipient,)))
        # Each reviewer reaches its Conductor.
        self.call('message', first + '-question', first, 'lead', 'question', 'Which tests count?')

    def test_verdicts_are_recorded_once_and_the_last_one_wakes_the_resting_conductor(self):
        state, reviewers, streams, starts = self.start_round()
        first, second = reviewers
        for reviewer in reviewers:
            self.assertEqual(self.action(streams[reviewer], read_prompt=True), {'read': True})
        # The reviewers hold live work, so the Conductor may end its turn.
        self.read_lead_inputs()
        self.assertEqual(self.stop_hook('lead'), '')
        self.receiver('lead')
        refused = self.review('lead', 'verdict', 'accept', '0.9', 'Read the change.', ok=False)
        self.assertIn('Only a reviewer', refused['stderr'])
        refused = self.review(first, 'verdict', 'accept', '1.5', 'Ran the tests.', ok=False)
        self.assertIn('PROBABILITY', refused['stderr'])
        refused = self.review(first, 'verdict', 'maybe', '0.5', 'Ran the tests.', ok=False)
        self.assertIn('accept or reject', refused['stderr'])
        recorded = self.review(first, 'verdict', 'accept', '0.8', 'python3 -m pytest: 4 passed')
        self.assertEqual((recorded['verdict'], recorded['probability'], recorded['complete']), ('accept', 0.8, False))
        self.assertIsNone(recorded['notice'])
        self.assertFalse(self.rows("SELECT 1 FROM messages WHERE id=?", (state['round'] + ':verdicts',)))
        again = self.review(first, 'verdict', 'reject', '0.1', 'Changed my mind.', ok=False)
        self.assertIn('one verdict', again['stderr'])
        self.assertEqual(self.rows('SELECT verdict, probability, evidence FROM review_verdicts WHERE session=?', (first,)),
                         [{'verdict': 'accept', 'probability': 0.8, 'evidence': 'python3 -m pytest: 4 passed'}])
        last = self.review(second, 'verdict', 'reject', '0.25', "python3 -c 'parse(None)': AttributeError")
        self.assertTrue(last['complete'])
        self.assertEqual(last['notice'], state['round'] + ':verdicts')
        notices = self.rows("SELECT id, sender, recipient, kind, body FROM messages WHERE id=?", (last['notice'],))
        self.assertEqual([(row['sender'], row['recipient'], row['kind']) for row in notices], [(second, 'lead', 'report')])
        verdicts = json.loads(notices[0]['body'].split('\n', 1)[1])['verdicts']
        self.assertEqual([(row['reviewer'], row['verdict'], row['probability']) for row in verdicts],
                         [(first, 'accept', 0.8), (second, 'reject', 0.25)])
        self.assertIn('python3 -m pytest: 4 passed', notices[0]['body'])
        self.assertIn('AttributeError', notices[0]['body'])
        # The notice wakes the Conductor: its next turn starts with the notice as input.
        stream, woken = self.accept('lead')
        self.assertIn('[id: ' + last['notice'] + ']', woken['prompt'])
        self.assertEqual(self.rows('SELECT count(*) AS n FROM messages WHERE id LIKE ?', ('%:verdicts',)), [{'n': 1}])
        read = self.review('lead', 'read', state['round'])
        self.assertEqual([(row['session'], row['verdict'], row['probability'], row['evidence']) for row in read['reviewers']],
                         [(first, 'accept', 0.8, 'python3 -m pytest: 4 passed'),
                          (second, 'reject', 0.25, "python3 -c 'parse(None)': AttributeError")])
        shared = read['sharedInputs']
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0]['reviewers'], [first, second])
        self.assertEqual([(row['kind'], row['sender'], row['messages']) for row in shared[0]['inputs']],
                         [('task', 'lead', [first + ':review-task', second + ':review-task'])])
        # No later result exists for this work yet.
        self.assertIsNone(read['laterResult']['result'])
        self.assertEqual((read['roundsWithLaterResult'], read['roundsWithoutLaterResult']), (0, 1))
        self.assertTrue(all(row['falseAcceptRate'] is None for row in read['routes']))
        self.assertIsNone(read['escape'])
        # A verdict holds and refuses nothing: the reviewer finishes in the ordinary way.
        self.finish(streams[first], body='Reviewed.')
        self.exited(first)


# --- An independent computation of the round read on a constructed history ---

ROUTE_A, ROUTE_B, ROUTE_C = ('omp', 'alpha', 'low'), ('codex', 'beta', 'high'), ('muse', 'gam:ma', '')


def route_key(route):
    return ':'.join(route)


def expected(history, target_routes, costs):
    labelled = [(rid, good, verdicts) for rid, good, verdicts in history if good is not None]
    keys = sorted({route_key(route) for route in target_routes})
    out = {'with': len(labelled), 'without': len(history) - len(labelled), 'routes': {}}

    def error(verdict, good):
        return int((good == 0 and verdict == 'accept') or (good == 1 and verdict == 'reject'))

    for key in keys:
        judged = [(good, verdict) for rid, good, verdicts in labelled for session, route, verdict in verdicts
                  if route_key(route) == key]
        defective = sum(1 for good, verdict in judged if good == 0)
        correct = sum(1 for good, verdict in judged if good == 1)
        false_accepts = sum(1 for good, verdict in judged if good == 0 and verdict == 'accept')
        false_rejects = sum(1 for good, verdict in judged if good == 1 and verdict == 'reject')
        pairs_defective = both_accepted = pairs_correct = both_rejected = 0
        for rid, good, verdicts in labelled:
            same = [verdict for session, route, verdict in verdicts if route_key(route) == key]
            for x, y in itertools.combinations(same, 2):
                if good == 0:
                    pairs_defective += 1
                    both_accepted += x == 'accept' and y == 'accept'
                else:
                    pairs_correct += 1
                    both_rejected += x == 'reject' and y == 'reject'
        m = false_accepts / defective if defective else None
        r = false_rejects / correct if correct else None
        m2 = both_accepted / pairs_defective if pairs_defective else None
        r2 = both_rejected / pairs_correct if pairs_correct else None
        c = (m2 - m * m) / (1 + m2 - 2 * m) if m is not None and m2 is not None and 1 + m2 - 2 * m != 0 else None
        cr = (r2 - r * r) / (1 + r2 - 2 * r) if r is not None and r2 is not None and 1 + r2 - 2 * r != 0 else None
        rounds = len({rid for rid, good, verdicts in labelled for session, route, verdict in verdicts
                      if route_key(route) == key})
        out['routes'][key] = dict(rounds=rounds, defective=defective, correct=correct, falseAccepts=false_accepts,
                                  falseRejects=false_rejects, falseAcceptRate=m, falseRejectRate=r,
                                  samePairsDefective=pairs_defective, samePairsBothAccepted=both_accepted,
                                  samePairsCorrect=pairs_correct, samePairsBothRejected=both_rejected,
                                  sharedMissShare=c, sharedRejectShare=cr)

    def correlation(first, second):
        values = []
        for rid, good, verdicts in labelled:
            for (s1, r1, v1), (s2, r2, v2) in itertools.permutations(verdicts, 2):
                if route_key(r1) == first and route_key(r2) == second:
                    values.append((error(v1, good), error(v2, good)))
        n = len(values)
        if n == 0:
            return None
        mx = sum(a for a, b in values) / n
        my = sum(b for a, b in values) / n
        vx = sum((a - mx) ** 2 for a, b in values)
        vy = sum((b - my) ** 2 for a, b in values)
        if vx == 0 or vy == 0:
            return None
        return sum((a - mx) * (b - my) for a, b in values) / math.sqrt(vx * vy)

    pairs = list(itertools.combinations([route_key(route) for route in target_routes], 2))
    out['correlations'] = {pair: correlation(*pair) for pair in set(pairs)}
    rhos = [out['correlations'][pair] for pair in pairs]
    n = len(target_routes)
    if n == 1:
        out['nEff'] = 1.0
    elif any(rho is None for rho in rhos):
        out['nEff'] = None
    else:
        mean = sum(rhos) / len(rhos)
        out['nEff'] = n / (1 + (n - 1) * mean) if 1 + (n - 1) * mean > 0 else None
    every_defective = all_reject_defective = every_correct = all_reject_correct = 1.0

    def times(product, factor):
        return None if product is None or factor is None else product * factor

    for key in keys:
        k = sum(1 for route in target_routes if route_key(route) == key)
        stats = out['routes'][key]

        def split(rate, shared):
            if rate is None:
                return None, None
            if k == 1 or rate in (0, 1):
                return 0.0, rate
            if shared is None:
                return None, None
            return shared, (rate - shared) / (1 - shared)
        c, mu = split(stats['falseAcceptRate'], stats['sharedMissShare'])
        cg, nu = split(stats['falseRejectRate'], stats['sharedRejectShare'])
        every_defective = times(every_defective, None if mu is None else c + (1 - c) * mu ** k)
        all_reject_defective = times(all_reject_defective, None if mu is None else (1 - c) * (1 - mu) ** k)
        every_correct = times(every_correct, None if nu is None else (1 - cg) * (1 - nu) ** k)
        all_reject_correct = times(all_reject_correct, None if nu is None else cg + (1 - cg) * nu ** k)
    out['escape'] = every_defective
    share = sum(1 for rid, good, verdicts in labelled if good == 0) / len(labelled) if labelled else None
    false_accept_cost, false_reject_cost = costs

    def cost(accepts_defective, rejects_correct):
        if share is None or accepts_defective is None or rejects_correct is None:
            return None
        return share * false_accept_cost * accepts_defective + (1 - share) * false_reject_cost * rejects_correct
    out['share'] = share
    out['every'] = cost(every_defective, None if every_correct is None else 1 - every_correct)
    out['any'] = cost(None if all_reject_defective is None else 1 - all_reject_defective, all_reject_correct)
    return out


class ReviewRead(unittest.TestCase):
    def setUp(self):
        exe = control.EXE
        self.assertTrue(exe.is_file(), f'Coordinator must be built at {exe}')
        work = control.ROOT / '.scratch/bend2'
        work.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='review-read-')
        self.addCleanup(temp.cleanup)
        self.db = pathlib.Path(temp.name) / 'state.db'
        self.environment = {key: value for key, value in os.environ.items() if not key.startswith('BATON')}
        self.environment['HOME'] = temp.name
        self.addCleanup(lambda: fixture_teardown.shut_down(exe, self.db, temp.name, self.environment))
        self.call('attach', 'lead', 'claude-code', '', '')
        # The first review action creates the review tables; no round exists yet.
        refused = self.call('as', 'lead', 'review', 'read', ok=False)
        self.assertIn('review round', refused.stderr)

    def call(self, *args, ok=True):
        result = subprocess.run([str(control.EXE), str(self.db), *map(str, args)],
                                capture_output=True, text=True, env=self.environment)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def evaluation(self, db, ident, player, attempt, accepted, recorded):
        db.execute("INSERT INTO branch_evaluations(id,round,session,workspace,argv,native,attempt,phase,native_status,"
                   "accepted,recorded) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (ident, 'branch-round', player, '/w', '[]', 'native', attempt, 'exited', 'exit 0', accepted, recorded))

    def construct(self, seed, target_routes):
        """Rounds with random routes, verdicts and later results; the last round is read."""
        chooser = random.Random(seed)
        plans = [(chooser.choice([[ROUTE_A, ROUTE_A], [ROUTE_A, ROUTE_B], [ROUTE_B, ROUTE_C], [ROUTE_A, ROUTE_B, ROUTE_C],
                                  [ROUTE_A, ROUTE_A, ROUTE_B], [ROUTE_C, ROUTE_C], [ROUTE_B]]),
                  chooser.choice([0, 1, None, 0, 1])) for _ in range(40)]
        plans.append((target_routes, None))
        history = []
        with sqlite3.connect(self.db) as db:
            db.execute('DELETE FROM review_verdicts')
            db.execute('DELETE FROM review_reviewers')
            db.execute('DELETE FROM review_rounds')
            db.execute('DELETE FROM branch_evaluations')
            for n, (routes, good) in enumerate(plans):
                ident, player = f'round-{seed}-{n:02d}', f'player-{n}'
                db.execute("INSERT INTO review_rounds(id,owner,player,ensemble,attempt,native,workspace,base,snapshot,"
                           "assignment,change,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (ident, 'lead', player, ident, f'attempt-{n}', 'native', '/w', 'base', 'snapshot',
                            'Task', 'Change', '2026-12-01T10:00:00.250Z'))
                verdicts = []
                for ordinal, route in enumerate(routes):
                    session = f'{ident}-{ordinal}'
                    db.execute('INSERT INTO review_reviewers(round,ordinal,session,harness,model,effort,workspace,branch) '
                               'VALUES(?,?,?,?,?,?,?,?)', (ident, ordinal, session, *route, '/w', 'b'))
                    if n == len(plans) - 1 and ordinal == len(routes) - 1 and len(routes) > 1:
                        continue  # the read round still waits for one verdict
                    verdict = 'accept' if chooser.random() < (0.7 if good == 1 else 0.35) else 'reject'
                    verdicts.append((session, route, verdict))
                    db.execute('INSERT INTO review_verdicts(session,round,verdict,probability,evidence) VALUES(?,?,?,?,?)',
                               (session, ident, verdict, 0.5, 'Ran the checks.'))
                if good is not None:
                    self.evaluation(db, 'evaluation-' + ident, player, f'attempt-{n}', good, '2026-12-01 10:00:00')
                else:
                    # Neither a result of another attempt nor an earlier result is a later result.
                    self.evaluation(db, 'other-' + ident, player, 'another-attempt', 1, '2026-12-01 10:05:00')
                    self.evaluation(db, 'earlier-' + ident, player, f'attempt-{n}', 0, '2026-12-01 09:59:59')
                history.append((ident, good, verdicts))
        return history, plans[-1][0], f'round-{seed}-{len(plans) - 1:02d}'

    def assert_close(self, actual, wanted, label):
        if wanted is None or actual is None:
            self.assertIsNone(actual, label)
            self.assertIsNone(wanted, label)
        else:
            self.assertAlmostEqual(actual, wanted, places=9, msg=label)

    def test_rates_correlation_effective_number_escape_and_costs_equal_an_independent_computation(self):
        checked_neff = checked_escape = 0
        for seed in range(12):
            for target in ([ROUTE_A, ROUTE_A, ROUTE_B, ROUTE_C], [ROUTE_B]):
                history, routes, ident = self.construct(seed, target)
                read = self.call('as', 'lead', 'review', 'read', ident, '--costs', '5', '1.5')
                wanted = expected(history, routes, (5, 1.5))
                label = f'seed {seed}, routes {routes}'
                self.assertEqual(read['round'], ident)
                self.assertEqual((read['roundsWithLaterResult'], read['roundsWithoutLaterResult']),
                                 (wanted['with'], wanted['without']), label)
                self.assertEqual(sorted(row['route'] for row in read['routes']), sorted(wanted['routes']), label)
                for row in read['routes']:
                    stats = wanted['routes'][row['route']]
                    for name in ('rounds', 'defective', 'correct', 'falseAccepts', 'falseRejects', 'samePairsDefective',
                                 'samePairsBothAccepted', 'samePairsCorrect', 'samePairsBothRejected'):
                        self.assertEqual(row[name], stats[name], (label, row['route'], name))
                    for name in ('falseAcceptRate', 'falseRejectRate', 'sharedMissShare', 'sharedRejectShare'):
                        self.assert_close(row[name], stats[name], (label, row['route'], name))
                self.assertEqual({tuple(row['routes']) for row in read['correlations']}, set(wanted['correlations']))
                for row in read['correlations']:
                    self.assert_close(row['correlation'], wanted['correlations'][tuple(row['routes'])], (label, row))
                self.assert_close(read['effectiveReviewers']['nEff'], wanted['nEff'], (label, 'nEff'))
                self.assert_close(read['escape'], wanted['escape'], (label, 'escape'))
                self.assert_close(read['costs']['defectiveShare'], wanted['share'], (label, 'share'))
                self.assert_close(read['costs']['everyAccept']['expectedCost'], wanted['every'], (label, 'every'))
                self.assert_close(read['costs']['anyAccept']['expectedCost'], wanted['any'], (label, 'any'))
                checked_neff += wanted['nEff'] is not None and len(routes) > 1
                checked_escape += wanted['escape'] is not None and len(routes) > 1
        # The constructed histories exercise defined values, not only nulls.
        self.assertGreater(checked_neff, 0)
        self.assertGreater(checked_escape, 0)

    def test_a_verification_of_the_players_finding_after_the_round_is_a_later_result(self):
        history, routes, ident = self.construct(5, [ROUTE_A, ROUTE_B])
        player = 'player-' + str(len(history) - 1)

        def verification(db, finding, verifier, result, recorded):
            db.execute('INSERT INTO finding_verifications(finding,author,verifier,result,evidence,own,recorded_at) '
                       'VALUES(?,?,?,?,?,?,?)', (finding, player, verifier, result, 'Ran it again.',
                                                 int(verifier == player), recorded))

        def result():
            return self.call('as', 'lead', 'review', 'read', ident)['laterResult']

        self.assertEqual(result(), {'sources': ['branch_evaluations', 'finding_verifications'], 'result': None})
        with sqlite3.connect(self.db) as db:
            # The author's own check and a check recorded before the round are not later results.
            verification(db, 'finding-a', player, 'fails', '2026-12-01T10:01:00.000Z')
            verification(db, 'finding-b', 'lead', 'fails', '2026-12-01T09:59:00.000Z')
        self.assertIsNone(result()['result'])
        with sqlite3.connect(self.db) as db:
            verification(db, 'finding-a', 'lead', 'holds', '2026-12-01T10:02:00.000Z')
        self.assertEqual(result()['result'], 'correct')
        with sqlite3.connect(self.db) as db:
            # A later check of the same finding does not change its outcome.
            verification(db, 'finding-a', 'lead', 'fails', '2026-12-01T10:03:00.000Z')
        self.assertEqual(result()['result'], 'correct')
        with sqlite3.connect(self.db) as db:
            verification(db, 'finding-c', 'lead', 'fails', '2026-12-01T10:04:00.000Z')
        self.assertEqual(result()['result'], 'defective')
        with sqlite3.connect(self.db) as db:
            # A rejected evaluation marks the work defective when every verification held.
            db.execute('DELETE FROM finding_verifications WHERE finding=?', ('finding-c',))
            self.evaluation(db, 'evaluation-later', player, f'attempt-{len(history) - 1}', 0, '2026-12-01 10:06:00')
        self.assertEqual(result()['result'], 'defective')

    def test_values_without_a_later_result_are_null_with_the_count_of_rounds(self):
        history, routes, ident = self.construct(3, [ROUTE_A, ROUTE_B])
        with sqlite3.connect(self.db) as db:
            db.execute('DELETE FROM branch_evaluations')
        read = self.call('as', 'lead', 'review', 'read', ident, '--costs', '1', '1')
        self.assertEqual((read['roundsWithLaterResult'], read['roundsWithoutLaterResult']), (0, len(history)))
        for row in read['routes']:
            self.assertIsNone(row['falseAcceptRate'])
            self.assertIsNone(row['falseRejectRate'])
        self.assertTrue(all(row['correlation'] is None for row in read['correlations']))
        self.assertIsNone(read['effectiveReviewers']['nEff'])
        self.assertIsNone(read['escape'])
        self.assertIsNone(read['costs']['everyAccept']['expectedCost'])
        refused = self.call('as', 'lead', 'review', 'read', ident, '--costs', 'high', '1', ok=False)
        self.assertIn('--costs', refused.stderr)


if __name__ == '__main__':
    unittest.main()
