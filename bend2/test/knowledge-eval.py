"""Exercise the knowledge evaluation workflow with separate native processes.

Recording a v1 node or edge opens one authored-availability evaluation
request addressed to its author; the first promotion of a v1 record opens
one handoff request addressed to the promotion destination. Requests commit
in the same transaction as their triggering write, carry deterministic ids,
and never reopen on byte-equal replay, redelivery, re-promotion or twin
hits. Refused writes open nothing. Eval notices are keyed by the framed
request id, verified before linked delivery, and suppressed with the request
when a same-coordinate raw (c516-era) request row retains the legacy
linkage. Every call below is its own process.
"""
import json
import pathlib
import sqlite3
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'


def context(**overrides):
    base = {'scope': 'test scope', 'subjects': [], 'conditions': [], 'assumptions': []}
    base.update(overrides)
    return base


DETAILS = {
    'question': {'topic': 'test topic', 'openQuestions': []},
    'claim': {'quantification': 'singular'},
    'argument': {'method': 'abduction', 'premises': [], 'derivation': 'test derivation'},
    'evidence': {'source': {'kind': 'artifact', 'uri': 'urn:test:source'},
                 'description': 'test description'},
}


def node(author, ident, kind, statement='test statement', **overrides):
    payload = {'id': ident, 'author': author, 'kind': kind, 'statement': statement,
               'context': context(), 'evidence': [], 'limits': 'test limits',
               'uncertainty': '', 'details': DETAILS[kind]}
    payload.update(overrides)
    return payload


def edge(author, ident, kind, source, target, **overrides):
    payload = {'id': ident, 'author': author, 'kind': kind,
               'source': {'id': source[0], 'kind': source[1]},
               'target': {'id': target[0], 'kind': target[1]},
               'context': context(), 'basis': [], 'rationale': 'test rationale',
               'limits': '', 'uncertainty': '', 'details': {'derivation': 'test derivation'}}
    payload.update(overrides)
    return payload


def req(record_id, destination, trigger='authored', kind='session'):
    # Mirrors eval_request_id: the two free-form coordinates are
    # length-prefixed so distinct tuples never share an identity.
    return (f'eval:v1:{len(record_id)}:{record_id}:{kind}:'
            f'{len(destination)}:{destination}:{trigger}')


def enotice(record_id, destination, trigger='authored', kind='session'):
    # Mirrors the framed-request-keyed eval notice identity: one notice per
    # evaluation event, disjoint across records, edges and promotions.
    return req(record_id, destination, trigger, kind) + ':eval-notice'


def raw_req(record_id, destination, trigger='authored', kind='session'):
    # The superseded c516 raw colon-joined identity. Seeded rows below use
    # it to simulate a c516-authored database at the SQL level; no c516
    # binary is involved.
    return f'eval:v1:{record_id}:{kind}:{destination}:{trigger}'


class KnowledgeEval(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.db = pathlib.Path(self.temp.name) / 'state.db'
        self.repo = pathlib.Path(self.temp.name) / 'repository'
        self.repo.mkdir()
        self.checkouts = pathlib.Path(self.temp.name) / 'checkouts'
        self.checkouts.mkdir()
        for argv in (['git', 'init', '-q', '-b', 'main', str(self.repo)],
                     ['git', '-C', str(self.repo), 'config', 'user.email', 'fixture@example.invalid'],
                     ['git', '-C', str(self.repo), 'config', 'user.name', 'Knowledge eval fixture']):
            subprocess.run(argv, check=True, capture_output=True)
        (self.repo / 'seed.txt').write_text('seed\n')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'seed.txt'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '-m', 'seed'],
                       check=True, capture_output=True)
        self.base = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'],
                                   check=True, capture_output=True, text=True).stdout.strip()
        self.call('attach', 'root', 'native-test', 'root-session', 'native-endpoint')
        self.call('role', 'root', 'principal-conductor')
        self.player('worker')
        self.player('grand', parent='worker')
        self.player('sibling')

    def tearDown(self):
        self.temp.cleanup()

    def call(self, *args, success=True):
        p = subprocess.run([str(EXE), str(self.db), *args], text=True, capture_output=True)
        if success:
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)
        self.assertNotEqual(p.returncode, 0, p.stdout)
        return p

    def player(self, name, parent='root'):
        return self.call('recruit', name, parent, 'requested-harness', 'requested-model', 'high',
                         str(self.repo), name + '-branch', str(self.checkouts / name), self.base)

    def call_rows(self, *args):
        p = subprocess.run([str(EXE), str(self.db), *args], text=True, capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return [json.loads(line) for line in p.stdout.splitlines() if line.strip()]

    def record(self, payload, success=True):
        return self.call('record-v1', json.dumps(payload), success=success)

    def relate(self, payload, success=True):
        return self.call('relate-v1', json.dumps(payload), success=success)

    def delivery_or_none(self, ident):
        # The delivery verb prints one row or nothing; a missing id is an
        # empty success, so absence checks read stdout directly.
        p = subprocess.run([str(EXE), str(self.db), 'delivery', ident],
                           text=True, capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = p.stdout.strip()
        return json.loads(out) if out else None

    def seed(self, table, columns, rows):
        # SQL-level seeding for c516-era states no current verb can author.
        # Column values are bound, never interpolated.
        placeholders = ', '.join(['?'] * len(columns))
        con = sqlite3.connect(str(self.db))
        try:
            con.executemany(
                f'INSERT INTO {table} ({", ".join(columns)})'
                f' VALUES ({placeholders})', rows)
            con.commit()
        finally:
            con.close()

    def detail(self, ident):
        rows = self.call('knowledge-scope', 'root', 'all', '', '--id', ident)
        self.assertEqual(len(rows), 1)
        return rows[0]

    def evaluations(self, ident):
        return self.detail(ident)['evaluations']

    def test_explicit_request_and_decision_preserve_complete_review(self):
        ident = "explicit:review's λ"
        self.record(node('grand', ident, 'question'))
        answer = self.call('request-evaluation', ident, 'session', 'sibling', 'worker')
        request_id = req(ident, 'sibling', 'explicit')
        self.assertEqual(answer, {
            'requestId': request_id, 'recordTable': 'knowledge_v1', 'recordId': ident,
            'destinationKind': 'session', 'destination': 'sibling', 'trigger': 'explicit',
            'requestedBy': 'worker', 'decision': None, 'rationale': None, 'decidedBy': None,
        })
        nid = request_id + ':eval-notice'
        notice = self.call('delivery', nid)
        self.assertEqual((notice['sender'], notice['recipient'], notice['kind']),
                         ('worker', 'sibling', 'question'))
        self.assertEqual(json.loads(notice['body']), {
            'evaluationRequest': request_id, 'recordId': ident,
            'destinationKind': 'session', 'destination': 'sibling',
            'requestedBy': 'worker', 'trigger': 'explicit',
        })
        self.call('ack', nid, 'sibling', 'First explicit review receipt.')
        before = self.call('delivery', nid)
        rationale = "Reviewer’s λ\n" + "Complete evidence and alternatives.\n" * 1000
        decision = 'retain alternatives pending further evidence'
        decided = self.call('decide-evaluation', request_id, 'sibling', decision, rationale)
        self.assertEqual(decided, {**answer, 'decision': decision,
                                  'rationale': rationale, 'decidedBy': 'sibling'})
        self.assertEqual(self.call('request-evaluation', ident, 'session', 'sibling', 'worker'),
                         decided)
        self.assertEqual(self.call('delivery', nid), before)
        self.assertEqual(self.evaluations(ident)[-1], {
            key: value for key, value in decided.items() if key not in ('recordTable', 'recordId')
        })
        revised = self.call('decide-evaluation', request_id, 'sibling', 'revised λ', '')
        self.assertEqual(revised, {**decided, 'decision': 'revised λ', 'rationale': ''})
        self.assertEqual(self.call('delivery', nid), before)
        # An authored disposition keeps the ordinary promotion available.
        promoted = self.call_rows('promote', 'explicit-review-share', 'sibling',
                                  'grand', 'sibling', ident)
        self.assertTrue(any(row.get('recordId') == ident for row in promoted))

    def test_explicit_edge_group_request_uses_destination_owner(self):
        self.record(node('grand', 'explicit-edge-source', 'evidence'))
        self.record(node('grand', 'explicit-edge-target', 'claim'))
        self.relate(edge('grand', 'explicit-edge', 'supports',
                         ('explicit-edge-source', 'evidence'),
                         ('explicit-edge-target', 'claim'),
                         details={'bearing': 'test bearing'}))
        self.call('ensemble', 'explicit-review-group', 'sibling', 'tight')
        answer = self.call('request-evaluation', 'explicit-edge', 'group',
                           'explicit-review-group', 'worker')
        self.assertEqual(answer['recordTable'], 'knowledge_edges_v1')
        self.assertEqual(answer['requestId'],
                         req('explicit-edge', 'explicit-review-group', 'explicit', 'group'))
        notice = self.call('delivery', answer['requestId'] + ':eval-notice')
        self.assertEqual(notice['recipient'], 'sibling')
        before = self.evaluations('explicit-edge')
        refused = self.call('decide-evaluation', answer['requestId'], 'grand',
                            'foreign disposition', 'Not the group owner.', success=False)
        self.assertEqual(refused.returncode, 1)
        self.assertEqual(self.evaluations('explicit-edge'), before)
        decided = self.call('decide-evaluation', answer['requestId'], 'sibling',
                            'reviewed', 'Group owner rationale.')
        self.assertEqual(decided['decidedBy'], 'sibling')
        self.assertEqual(decided['rationale'], 'Group owner rationale.')

    def test_explicit_request_refusals_keep_record_and_notices(self):
        self.record(node('grand', 'explicit-refusal', 'question'))
        before = self.evaluations('explicit-refusal')
        cases = (
            ('missing-record', 'session', 'sibling', 'worker', 'eval-unknown-record'),
            ('explicit-refusal', 'session', 'missing-destination', 'worker',
             'eval-unknown-destination'),
            ('explicit-refusal', 'unknown-kind', 'sibling', 'worker',
             'eval-unknown-destination'),
            ('explicit-refusal', 'session', 'sibling', 'missing-requester',
             'eval-unknown-requester'),
        )
        for record_id, kind, destination, requester, cause in cases:
            with self.subTest(cause=cause, kind=kind):
                refused = self.call('request-evaluation', record_id, kind,
                                    destination, requester, success=False)
                self.assertEqual(refused.returncode, 2)
                self.assertIn(cause, refused.stderr)
                self.assertEqual(self.evaluations('explicit-refusal'), before)
                self.assertIsNone(self.delivery_or_none(
                    enotice(record_id, destination, 'explicit', kind)))

    def test_explicit_occupied_notice_preserves_first_content_and_receipt(self):
        for variant, change in (('missing', None), ('null', {'evaluationRequest': None}),
                                ('plain', 'Retained plain notice.'),
                                ('content', {'requestedBy': 'grand'})):
            with self.subTest(variant=variant):
                ident = 'explicit-occupied-' + variant
                self.record(node('grand', ident, 'question'))
                request_id = req(ident, 'sibling', 'explicit')
                nid = request_id + ':eval-notice'
                body = {'evaluationRequest': request_id, 'recordId': ident,
                        'destinationKind': 'session', 'destination': 'sibling',
                        'requestedBy': 'worker', 'trigger': 'explicit'}
                if change is None:
                    del body['evaluationRequest']
                elif isinstance(change, str):
                    body = change
                else:
                    body.update(change)
                text = body if isinstance(body, str) else json.dumps(body, separators=(',', ':'))
                self.seed('messages', ['id', 'sender', 'recipient', 'kind', 'body', 'receipt'],
                          [(nid, 'worker', 'sibling', 'question', text, 'Original explicit receipt.')])
                before = self.call('delivery', nid)
                refused = self.call('request-evaluation', ident, 'session', 'sibling',
                                    'worker', success=False)
                self.assertEqual(refused.returncode, 2)
                self.assertIn('eval-notice-occupied', refused.stderr)
                self.assertNotIn('malformed JSON', refused.stderr)
                self.assertEqual(self.call('delivery', nid), before)

    def test_explicit_historical_request_keeps_original_identity_and_receipt(self):
        ident = 'explicit-historical'
        self.record(node('grand', ident, 'question'))
        raw = raw_req(ident, 'sibling', 'explicit')
        self.seed('knowledge_evaluations',
                  ['id', 'record_table', 'record_id', 'destination_kind', 'destination',
                   'trigger', 'requested_by', 'decision', 'rationale', 'decided_by'],
                  [(raw, 'knowledge_v1', ident, 'session', 'sibling', 'explicit',
                    'worker', 'reviewed', 'Retained historical rationale.', 'sibling')])
        body = json.dumps({'evaluationRequest': raw, 'recordId': ident,
                           'destinationKind': 'session', 'destination': 'sibling',
                           'requestedBy': 'worker', 'trigger': 'explicit'})
        self.seed('messages', ['id', 'sender', 'recipient', 'kind', 'body', 'receipt'],
                  [(raw + ':notice', 'worker', 'sibling', 'question', body,
                    'Original historical receipt.')])
        before = self.call('delivery', raw + ':notice')
        for _ in range(2):
            answer = self.call('request-evaluation', ident, 'session', 'sibling', 'worker')
            self.assertEqual(answer['requestId'], raw)
            self.assertEqual(answer['decision'], 'reviewed')
            self.assertEqual(answer['rationale'], 'Retained historical rationale.')
            self.assertEqual(self.call('delivery', raw + ':notice'), before)
            self.assertIsNone(self.delivery_or_none(enotice(ident, 'sibling', 'explicit')))
        self.assertEqual([row['requestId'] for row in self.evaluations(ident)
                          if row['trigger'] == 'explicit'], [raw])

    def test_evaluation_verbs_refuse_missing_arguments(self):
        for verb, args in (('request-evaluation', ['record', 'session', 'worker']),
                           ('decide-evaluation', ['request', 'worker', 'reviewed'])):
            with self.subTest(verb=verb):
                refused = self.call(verb, *args, success=False)
                self.assertEqual(refused.returncode, 2)
                self.assertIn('Legacy commands: baton2 DATABASE COMMAND ARGS', refused.stderr)
                self.assertIn('request-evaluation RECORD_ID session|group DESTINATION REQUESTER', refused.stderr)
                self.assertIn('decide-evaluation REQUEST_ID DECIDER DECISION RATIONALE', refused.stderr)

    def test_authored_request_opens_on_record_v1(self):
        answer = self.record(node('grand', 'ev-q1', 'question'))
        self.assertEqual(answer['evaluations'], [{
            'requestId': req('ev-q1', 'grand'),
            'trigger': 'authored',
            'destinationKind': 'session',
            'destination': 'grand',
            'requestedBy': 'grand',
            'decision': None,
            'rationale': None,
            'decidedBy': None,
        }])
        self.assertEqual(self.evaluations('ev-q1'), answer['evaluations'])
        owed = self.call('delivery', enotice('ev-q1', 'grand'))
        self.assertEqual(owed['recipient'], 'grand')
        self.assertEqual(json.loads(owed['body'])['evaluationRequest'],
                         req('ev-q1', 'grand'))
        self.assertIsNone(owed['receipt'])

    def test_colon_tuples_keep_distinct_identities(self):
        # Under plain colon joining these two legal tuples shared one id
        # (eval:v1:a:group:b:group:c:handoff); length-prefixing keeps them
        # distinct with exact envelope and notice linkage.
        self.call('ensemble', 'c', 'grand', 'tight')
        self.call('ensemble', 'b:group:c', 'grand', 'tight')
        self.record(node('grand', 'a:group:b', 'question'))
        self.record(node('grand', 'a', 'question'))
        first = req('a:group:b', 'c', 'handoff', 'group')
        second = req('a', 'b:group:c', 'handoff', 'group')
        self.assertNotEqual(first, second)
        self.call('promote-scoped', 'kg1a', 'grand', 'session', 'grand',
                  'group', 'c', 'a:group:b')
        self.call('promote-scoped', 'kg1b', 'grand', 'session', 'grand',
                  'group', 'b:group:c', 'a')
        self.assertEqual([row['requestId'] for row in self.evaluations('a:group:b')],
                         [req('a:group:b', 'grand'), first])
        self.assertEqual([row['requestId'] for row in self.evaluations('a')],
                         [req('a', 'grand'), second])
        for ident in (first, second):
            owed = self.call('delivery', ident + ':eval-notice')
            self.assertEqual(owed['recipient'], 'grand')
            self.assertEqual(json.loads(owed['body'])['evaluationRequest'], ident)
            self.assertIsNone(owed['receipt'])
        # A colon record id encodes exactly too.
        self.record(node('grand', 'x:y', 'question'))
        self.assertEqual([row['requestId'] for row in self.evaluations('x:y')],
                         [req('x:y', 'grand')])

    def test_legacy_first_twin_keeps_notice_and_opens_eval_event(self):
        self.call('record-typed', 'twin-1', 'grand', 'finding',
                  'Twin claim', 'run:twin', 'Twin limits')
        stored = self.call('delivery', 'twin-1:notice')
        self.assertEqual(json.loads(stored['body']),
                         {'finding': 'twin-1', 'author': 'grand'})
        self.record(node('grand', 'twin-1', 'question'))
        again = self.call('delivery', 'twin-1:notice')
        self.assertEqual((again['sender'], again['recipient'], again['kind'],
                          json.loads(again['body'])),
                         (stored['sender'], stored['recipient'], stored['kind'],
                          json.loads(stored['body'])))
        self.assertEqual(again['receipt'], stored['receipt'])
        owed = self.call('delivery', enotice('twin-1', 'grand'))
        self.assertEqual(owed['recipient'], 'grand')
        self.assertEqual(json.loads(owed['body'])['evaluationRequest'],
                         req('twin-1', 'grand'))
        self.assertIsNone(owed['receipt'])
        # Byte-equal replay opens nothing further.
        self.record(node('grand', 'twin-1', 'question'))
        self.assertEqual(len(self.evaluations('twin-1')), 1)

    def test_receipted_legacy_first_twin_still_owes_eval_event(self):
        self.call('record-typed', 'twin-2', 'grand', 'finding',
                  'Twin claim', 'run:twin', 'Twin limits')
        self.call('ack', 'twin-2:notice', 'worker', 'Reviewed legacy twin.')
        stored = self.call('delivery', 'twin-2:notice')
        self.assertEqual(stored['receipt'], 'Reviewed legacy twin.')
        self.record(node('grand', 'twin-2', 'question'))
        again = self.call('delivery', 'twin-2:notice')
        self.assertEqual(again['receipt'], 'Reviewed legacy twin.')
        self.assertEqual(json.loads(again['body']),
                         {'finding': 'twin-2', 'author': 'grand'})
        owed = self.call('delivery', enotice('twin-2', 'grand'))
        self.assertEqual(json.loads(owed['body'])['evaluationRequest'],
                         req('twin-2', 'grand'))
        self.assertIsNone(owed['receipt'])

    def test_changed_author_node_conflict_commits_no_eval_or_notice(self):
        self.record(node('grand', 'ev-clash', 'question'))
        before = self.evaluations('ev-clash')
        self.assertEqual(len(before), 1)
        clash = node('sibling', 'ev-clash', 'question')
        refused = self.call('record-v1', json.dumps(clash), success=False)
        self.assertIn('v1-node-id-conflict', refused.stderr)
        self.assertIn('grand', refused.stderr)
        self.assertEqual(self.evaluations('ev-clash'), before)
        self.assertEqual(self.detail('ev-clash')['author'], 'grand')
        kept = self.call('delivery', enotice('ev-clash', 'grand'))
        self.assertEqual(kept['recipient'], 'grand')
        self.assertEqual(json.loads(kept['body'])['evaluationRequest'],
                         req('ev-clash', 'grand'))
        self.assertEqual(json.loads(kept['body'])['requestedBy'], 'grand')

    def test_changed_author_edge_conflict_commits_no_eval_or_notice(self):
        self.record(node('grand', 'ev-cs', 'evidence'))
        self.record(node('grand', 'ev-cd', 'claim'))
        self.relate(edge('grand', 'ev-ce', 'supports',
                         ('ev-cs', 'evidence'), ('ev-cd', 'claim'),
                         details={'bearing': 'test bearing'}))
        before = self.evaluations('ev-ce')
        self.assertEqual(len(before), 1)
        clash = edge('sibling', 'ev-ce', 'supports',
                     ('ev-cs', 'evidence'), ('ev-cd', 'claim'),
                     details={'bearing': 'test bearing'})
        refused = self.call('relate-v1', json.dumps(clash), success=False)
        self.assertIn('v1-edge-id-conflict', refused.stderr)
        self.assertIn('grand', refused.stderr)
        self.assertEqual(self.evaluations('ev-ce'), before)
        kept = self.call('delivery', enotice('ev-ce', 'grand'))
        self.assertEqual(kept['recipient'], 'grand')
        self.assertEqual(json.loads(kept['body'])['evaluationRequest'],
                         req('ev-ce', 'grand'))
        self.assertEqual(json.loads(kept['body'])['requestedBy'], 'grand')

    def test_authored_request_opens_on_relate_v1(self):
        self.record(node('grand', 'ev-src', 'evidence'))
        self.record(node('grand', 'ev-dst', 'claim'))
        answer = self.relate(edge('grand', 'ev-e1', 'supports',
                                  ('ev-src', 'evidence'), ('ev-dst', 'claim'),
                                  details={'bearing': 'test bearing'}))
        self.assertEqual([row['requestId'] for row in answer['evaluations']],
                         [req('ev-e1', 'grand')])
        self.assertEqual(answer['evaluations'][0]['trigger'], 'authored')

    def test_handoff_request_opens_on_first_promotion(self):
        self.record(node('grand', 'ev-h1', 'question'))
        answers = self.call_rows('promote', 'ev-hp1', 'sibling', 'grand',
                                 'sibling', 'ev-h1')
        v1 = [row for row in answers if 'recordId' in row][0]
        self.assertEqual(v1['evaluationRequestId'],
                         req('ev-h1', 'sibling', 'handoff'))
        notice = self.call('delivery', 'ev-hp1:promotion-notice')
        self.assertEqual(notice['recipient'], 'sibling')
        self.assertEqual(json.loads(notice['body'])['evaluationRequestId'],
                         req('ev-h1', 'sibling', 'handoff'))
        owed = self.call('delivery', enotice('ev-h1', 'sibling', 'handoff'))
        self.assertEqual(owed['recipient'], 'sibling')
        self.assertEqual(json.loads(owed['body'])['evaluationRequest'],
                         req('ev-h1', 'sibling', 'handoff'))
        self.assertIsNone(owed['receipt'])
        held = self.evaluations('ev-h1')
        self.assertEqual([(row['trigger'], row['destination']) for row in held],
                         [('authored', 'grand'), ('handoff', 'sibling')])

    def test_replay_redelivery_and_repromotion_do_not_reopen(self):
        self.record(node('grand', 'ev-h2', 'question'))
        self.call_rows('promote', 'ev-hp2', 'sibling', 'grand', 'sibling', 'ev-h2')
        self.assertEqual(len(self.evaluations('ev-h2')), 2)
        # Byte-equal replay of the record reuses the authored request.
        self.record(node('grand', 'ev-h2', 'question'))
        self.assertEqual(len(self.evaluations('ev-h2')), 2)
        # Redelivery of the same promotion id reuses the handoff request.
        self.call_rows('promote', 'ev-hp2', 'sibling', 'grand', 'sibling', 'ev-h2')
        self.assertEqual(len(self.evaluations('ev-h2')), 2)
        # Re-promotion under a new id is not a new lifecycle event.
        self.call_rows('promote', 'ev-hp2b', 'sibling', 'grand', 'sibling', 'ev-h2')
        self.assertEqual(len(self.evaluations('ev-h2')), 2)

    def test_second_destination_opens_second_request(self):
        self.record(node('grand', 'ev-h3', 'question'))
        self.call_rows('promote', 'ev-hp3', 'sibling', 'grand', 'sibling', 'ev-h3')
        self.call_rows('promote', 'ev-hp3b', 'grand', 'grand', 'grand', 'ev-h3')
        held = self.evaluations('ev-h3')
        self.assertEqual(len(held), 3)
        self.assertEqual({(row['trigger'], row['destination']) for row in held},
                         {('authored', 'grand'), ('handoff', 'sibling'), ('handoff', 'grand')})

    def test_refused_write_opens_no_request(self):
        payload = edge('grand', 'ev-nope', 'supports',
                       ('ev-missing', 'evidence'), ('ev-missing', 'claim'),
                       details={'bearing': 'test bearing'})
        refused = self.call('relate-v1', json.dumps(payload), success=False)
        self.assertIn('v1-unresolved-endpoint', refused.stderr)
        rows = self.call('knowledge-scope', 'root', 'all', '', '--id', 'ev-nope')
        self.assertEqual(rows, [])

    def test_kindless_reference_names_shape(self):
        # The contract reference types require kind on every id reference,
        # so a kind-less basis entry is malformed shape, not a mismatch.
        argument = node('grand', 'ev-arg', 'argument', details={
            'method': 'deduction', 'premises': [], 'derivation': 'test derivation'})
        self.record(argument)
        self.record(node('grand', 'ev-claim', 'claim'))
        payload = edge('grand', 'ev-proof', 'proves',
                       ('ev-arg', 'argument'), ('ev-claim', 'claim'),
                       basis=[{'id': 'ev-claim'}],
                       details={'conclusion': 'test conclusion'})
        refused = self.call('relate-v1', json.dumps(payload), success=False)
        self.assertIn('v1-edge-shape', refused.stderr)

    def test_edge_notice_prompts_author_destination(self):
        self.record(node('grand', 'ev-ns', 'evidence'))
        self.record(node('grand', 'ev-nd', 'claim'))
        self.relate(edge('grand', 'ev-ne', 'supports',
                         ('ev-ns', 'evidence'), ('ev-nd', 'claim'),
                         details={'bearing': 'test bearing'}))
        notice = self.call('delivery', enotice('ev-ne', 'grand'))
        self.assertEqual(notice['recipient'], 'grand')
        body = json.loads(notice['body'])
        self.assertEqual(body['evaluationRequest'], req('ev-ne', 'grand'))
        self.assertEqual(body['destination'], 'grand')
        self.assertEqual(body['trigger'], 'authored')

    def test_proof_rule_fires_for_unqualified_arguments(self):
        # implies and disproves need no conclusion; with a non-deduction
        # source argument the proof predicate fails and names v1-proof-rule.
        self.record(node('grand', 'ev-weak-arg', 'argument'))
        self.record(node('grand', 'ev-src-claim', 'claim'))
        self.record(node('grand', 'ev-tgt-claim', 'claim'))
        implies = edge('grand', 'ev-imp', 'implies',
                       ('ev-src-claim', 'claim'), ('ev-tgt-claim', 'claim'),
                       details={'argument': {'id': 'ev-weak-arg', 'kind': 'argument'},
                                'inferenceRule': 'test rule'})
        refused = self.call('relate-v1', json.dumps(implies), success=False)
        self.assertIn('v1-proof-rule', refused.stderr)
        disproves = edge('grand', 'ev-dis', 'disproves',
                         ('ev-weak-arg', 'argument'), ('ev-tgt-claim', 'claim'),
                         details={'refutedProposition': 'test proposition',
                                  'scopeOverlap': 'test overlap'})
        refused = self.call('relate-v1', json.dumps(disproves), success=False)
        self.assertIn('v1-proof-rule', refused.stderr)

    def test_proves_without_conclusion_names_shape(self):
        argument = node('grand', 'ev-arg2', 'argument', details={
            'method': 'deduction', 'premises': [], 'derivation': 'test derivation'})
        self.record(argument)
        self.record(node('grand', 'ev-claim2', 'claim'))
        payload = edge('grand', 'ev-proof2', 'proves',
                       ('ev-arg2', 'argument'), ('ev-claim2', 'claim'),
                       details={})
        refused = self.call('relate-v1', json.dumps(payload), success=False)
        self.assertIn('v1-edge-shape', refused.stderr)

    def raw_evaluation_row(self, table, record_id, destination, requester,
                           trigger='authored'):
        return (raw_req(record_id, destination, trigger), table, record_id,
                'session', destination, trigger, requester, None, None, None)

    def test_upgrade_replay_reuses_raw_request_and_keeps_notice(self):
        # A c516-authored database holds a raw request id, a raw-body node
        # notice and no framed rows. Replay retains every historical id and
        # opens no duplicate request or notice.
        raw = raw_req('up-n1', 'grand')
        body = {'finding': 'up-n1', 'author': 'grand',
                'evaluationRequestId': raw,
                'evaluationDestinationKind': 'session',
                'evaluationDestination': 'grand'}
        self.seed('knowledge_evaluations',
                  ['id', 'record_table', 'record_id', 'destination_kind',
                   'destination', 'trigger', 'requested_by', 'decision',
                   'rationale', 'decided_by'],
                  [self.raw_evaluation_row('knowledge_v1', 'up-n1', 'grand', 'grand')])
        self.seed('messages', ['id', 'sender', 'recipient', 'kind', 'body'],
                  [('up-n1:notice', 'grand', 'worker', 'question',
                    json.dumps(body))])
        answer = self.record(node('grand', 'up-n1', 'question'))
        self.assertEqual([row['requestId'] for row in answer['evaluations']],
                         [raw])
        self.assertEqual(self.evaluations('up-n1'), answer['evaluations'])
        stored = self.call('delivery', 'up-n1:notice')
        self.assertEqual(json.loads(stored['body']), body)
        self.assertIsNone(self.delivery_or_none(enotice('up-n1', 'grand')))
        self.record(node('grand', 'up-n1', 'question'))
        self.assertEqual([row['requestId'] for row in self.evaluations('up-n1')],
                         [raw])

    def test_upgrade_edge_notice_is_retained(self):
        self.record(node('grand', 'up-es', 'evidence'))
        self.record(node('grand', 'up-ed', 'claim'))
        raw = raw_req('up-e1', 'grand')
        body = {'evaluationRequest': raw, 'recordId': 'up-e1',
                'destinationKind': 'session', 'destination': 'grand',
                'requestedBy': 'grand', 'trigger': 'authored'}
        self.seed('knowledge_evaluations',
                  ['id', 'record_table', 'record_id', 'destination_kind',
                   'destination', 'trigger', 'requested_by', 'decision',
                   'rationale', 'decided_by'],
                  [self.raw_evaluation_row('knowledge_edges_v1', 'up-e1',
                                            'grand', 'grand')])
        self.seed('messages', ['id', 'sender', 'recipient', 'kind', 'body'],
                  [(raw + ':notice', 'grand', 'grand', 'question',
                    json.dumps(body))])
        answer = self.relate(edge('grand', 'up-e1', 'supports',
                                  ('up-es', 'evidence'), ('up-ed', 'claim'),
                                  details={'bearing': 'test bearing'}))
        self.assertEqual([row['requestId'] for row in answer['evaluations']],
                         [raw])
        kept = self.call('delivery', raw + ':notice')
        self.assertEqual((kept['recipient'], json.loads(kept['body'])),
                         ('grand', body))
        self.assertIsNone(self.delivery_or_none(enotice('up-e1', 'grand')))

    def test_upgrade_promotion_body_is_retained(self):
        self.record(node('grand', 'up-p1', 'question'))
        raw = raw_req('up-p1', 'sibling', 'handoff')
        body = {'promotion': 'up-pp1', 'recordId': 'up-p1', 'author': 'grand',
                'source': 'grand', 'destination': 'sibling',
                'promotedBy': 'sibling', 'sourceKind': 'session',
                'destinationKind': 'session', 'evaluationRequestId': raw}
        self.seed('knowledge_promotions_v1',
                  ['id', 'record_id', 'author', 'source_kind', 'source',
                   'destination_kind', 'destination', 'promoted_by'],
                  [('up-pp1', 'up-p1', 'grand', 'session', 'grand',
                    'session', 'sibling', 'sibling')])
        self.seed('knowledge_evaluations',
                  ['id', 'record_table', 'record_id', 'destination_kind',
                   'destination', 'trigger', 'requested_by', 'decision',
                   'rationale', 'decided_by'],
                  [(raw, 'knowledge_v1', 'up-p1', 'session', 'sibling',
                    'handoff', 'sibling', None, None, None)])
        self.seed('messages', ['id', 'sender', 'recipient', 'kind', 'body'],
                  [('up-pp1:promotion-notice', 'sibling', 'sibling',
                    'question', json.dumps(body))])
        answers = self.call_rows('promote', 'up-pp1', 'sibling', 'grand',
                                 'sibling', 'up-p1')
        v1 = [row for row in answers if 'recordId' in row][0]
        self.assertEqual(v1['evaluationRequestId'], raw)
        notice = self.call('delivery', 'up-pp1:promotion-notice')
        self.assertEqual(json.loads(notice['body'])['evaluationRequestId'],
                         raw)
        held = [row for row in self.evaluations('up-p1')
                if row['trigger'] == 'handoff']
        self.assertEqual([row['requestId'] for row in held], [raw])
        self.assertIsNone(
            self.delivery_or_none(enotice('up-p1', 'sibling', 'handoff')))

    def test_record_promotion_id_collision_record_first(self):
        # A v1 record id and a v1 promotion id are independent table keys
        # that may share one raw value. The framed requests differ, so the
        # two events carry disjoint notices with exact linkage.
        self.record(node('sibling', 'clash-x', 'question'))
        self.call_rows('promote', 'clash-x', 'grand', 'sibling', 'grand',
                       'clash-x')
        first = req('clash-x', 'sibling')
        second = req('clash-x', 'grand', 'handoff')
        self.assertNotEqual(first, second)
        self.assertEqual([row['requestId']
                          for row in self.evaluations('clash-x')],
                         [first, second])
        owed = self.call('delivery', first + ':eval-notice')
        self.assertEqual(owed['recipient'], 'sibling')
        self.assertEqual(json.loads(owed['body'])['evaluationRequest'], first)
        handed = self.call('delivery', second + ':eval-notice')
        self.assertEqual(handed['recipient'], 'grand')
        self.assertEqual(json.loads(handed['body'])['evaluationRequest'],
                         second)

    def test_record_promotion_id_collision_promotion_first(self):
        self.record(node('grand', 'cf-base', 'question'))
        self.call_rows('promote', 'cf-p', 'sibling', 'grand', 'sibling',
                       'cf-base')
        self.record(node('grand', 'cf-p', 'question'))
        authored = req('cf-p', 'grand')
        handoff = req('cf-base', 'sibling', 'handoff')
        self.assertNotEqual(authored + ':eval-notice',
                            handoff + ':eval-notice')
        self.assertEqual([row['requestId']
                          for row in self.evaluations('cf-p')],
                         [authored])
        owed = self.call('delivery', authored + ':eval-notice')
        self.assertEqual(owed['recipient'], 'grand')
        self.assertEqual(json.loads(owed['body'])['evaluationRequest'],
                         authored)
        handed = self.call('delivery', handoff + ':eval-notice')
        self.assertEqual(handed['recipient'], 'sibling')
        self.assertEqual(json.loads(handed['body'])['evaluationRequest'],
                         handoff)

    def test_occupied_notice_id_refuses_after_commit(self):
        # An unrelated ordinary message already holds the framed notice id.
        # The call refuses truthfully with eval-notice-occupied while the
        # committed request row stands; the foreign row is untouched.
        nid = enotice('occ-1', 'grand')
        self.seed('messages', ['id', 'sender', 'recipient', 'kind', 'body'],
                  [(nid, 'sibling', 'sibling', 'question',
                    json.dumps({'foreign': True}))])
        refused = self.record(node('grand', 'occ-1', 'question'),
                              success=False)
        self.assertIn('eval-notice-occupied', refused.stderr)
        held = self.evaluations('occ-1')
        self.assertEqual([row['requestId'] for row in held],
                         [req('occ-1', 'grand')])
        foreign = self.call('delivery', nid)
        self.assertEqual((foreign['sender'], foreign['recipient'],
                          json.loads(foreign['body'])),
                         ('sibling', 'sibling', {'foreign': True}))
        self.assertIsNone(foreign['receipt'])

    def test_upgrade_receipt_survives_replay(self):
        raw = raw_req('up-r1', 'grand')
        body = {'finding': 'up-r1', 'author': 'grand',
                'evaluationRequestId': raw,
                'evaluationDestinationKind': 'session',
                'evaluationDestination': 'grand'}
        self.seed('knowledge_evaluations',
                  ['id', 'record_table', 'record_id', 'destination_kind',
                   'destination', 'trigger', 'requested_by', 'decision',
                   'rationale', 'decided_by'],
                  [self.raw_evaluation_row('knowledge_v1', 'up-r1',
                                            'grand', 'grand')])
        self.seed('messages', ['id', 'sender', 'recipient', 'kind', 'body'],
                  [('up-r1:notice', 'grand', 'worker', 'question',
                    json.dumps(body))])
        self.call('ack', 'up-r1:notice', 'worker', 'Reviewed receipt.')
        answer = self.record(node('grand', 'up-r1', 'question'))
        self.assertEqual([row['requestId'] for row in answer['evaluations']],
                         [raw])
        self.assertIsNone(answer['evaluations'][0]['decidedBy'])
        stored = self.call('delivery', 'up-r1:notice')
        self.assertEqual(stored['receipt'], 'Reviewed receipt.')
        self.assertEqual(json.loads(stored['body']), body)
        self.record(node('grand', 'up-r1', 'question'))
        again = self.call('delivery', 'up-r1:notice')
        self.assertEqual(again['receipt'], 'Reviewed receipt.')

    def occupied_eval_case(self, path, variant, change):
        ident = 'occupied-' + path + '-' + variant
        destination = 'sibling' if path == 'handoff' else 'grand'
        requester = destination
        trigger = 'handoff' if path == 'handoff' else 'authored'
        if path == 'edge':
            self.record(node('grand', ident + '-source', 'evidence'))
            self.record(node('grand', ident + '-target', 'claim'))
        elif path == 'handoff':
            self.record(node('grand', ident, 'question'))
        request_id = req(ident, destination, trigger)
        nid = enotice(ident, destination, trigger)
        body = {'evaluationRequest': request_id, 'recordId': ident,
                'destinationKind': 'session', 'destination': destination,
                'requestedBy': requester, 'trigger': trigger}
        if variant == 'missing':
            del body['evaluationRequest']
        elif variant == 'plain':
            body = 'Retained ordinary message text.'
        else:
            body.update(change)
        text = body if isinstance(body, str) else json.dumps(body, separators=(',', ':'))
        receipt = 'Original occupied receipt.'
        self.seed('messages', ['id', 'sender', 'recipient', 'kind', 'body', 'receipt'],
                  [(nid, requester, destination, 'question', text, receipt)])
        before = self.call('delivery', nid)
        if path == 'node':
            refused = self.record(node('grand', ident, 'question'), success=False)
        elif path == 'edge':
            refused = self.relate(edge('grand', ident, 'supports',
                                      (ident + '-source', 'evidence'),
                                      (ident + '-target', 'claim'),
                                      details={'bearing': 'test bearing'}), success=False)
        else:
            refused = self.call('promote', ident + '-promotion', 'sibling',
                                'grand', 'sibling', ident, success=False)
        self.assertIn('eval-notice-occupied', refused.stderr)
        self.assertNotIn('malformed JSON', refused.stderr)
        held = [row for row in self.evaluations(ident) if row['trigger'] == trigger]
        self.assertEqual([row['requestId'] for row in held], [request_id])
        self.assertEqual(self.call('delivery', nid), before)

    def test_matching_headers_missing_null_and_plain_bodies_refuse(self):
        for path in ('node', 'edge', 'handoff'):
            for variant, change in (('missing', {}),
                                    ('null', {'evaluationRequest': None}),
                                    ('plain', {})):
                with self.subTest(path=path, variant=variant):
                    self.occupied_eval_case(path, variant, change)

    def test_same_request_different_notice_content_refuses(self):
        for path in ('node', 'edge', 'handoff'):
            for field, value in (('recordId', 'foreign-record'),
                                 ('destinationKind', 'group'),
                                 ('destination', 'foreign-destination'),
                                 ('requestedBy', 'root'),
                                 ('trigger', 'explicit')):
                with self.subTest(path=path, field=field):
                    self.occupied_eval_case(path, field, {field: value})

    def test_exact_eval_notice_replay_preserves_first_receipt(self):
        payload = node('grand', 'exact-receipt', 'question')
        answer = self.record(payload)
        nid = enotice('exact-receipt', 'grand')
        self.call('ack', nid, 'grand', 'First review receipt.')
        before = self.call('delivery', nid)
        self.assertEqual(self.record(payload), answer)
        self.assertEqual(self.call('delivery', nid), before)

    def test_plain_legacy_notice_conflicts_preserve_committed_rows(self):
        nid = 'plain-record:notice'
        self.seed('messages', ['id', 'sender', 'recipient', 'kind', 'body', 'receipt'],
                  [(nid, 'grand', 'worker', 'question', 'Plain record notice.',
                    'Retained record receipt.')])
        before = self.call('delivery', nid)
        refused = self.record(node('grand', 'plain-record', 'question'), success=False)
        self.assertIn('knowledge-notice-conflict', refused.stderr)
        self.assertNotIn('malformed JSON', refused.stderr)
        self.assertEqual([row['requestId'] for row in self.evaluations('plain-record')],
                         [req('plain-record', 'grand')])
        self.assertEqual(self.call('delivery', nid), before)

        self.record(node('grand', 'plain-promotion-record', 'question'))
        nid = 'plain-promotion:promotion-notice'
        self.seed('messages', ['id', 'sender', 'recipient', 'kind', 'body', 'receipt'],
                  [(nid, 'sibling', 'sibling', 'question', 'Plain promotion notice.',
                    'Retained promotion receipt.')])
        before = self.call('delivery', nid)
        refused = self.call('promote', 'plain-promotion', 'sibling', 'grand',
                            'sibling', 'plain-promotion-record', success=False)
        self.assertIn('promotion-notice-conflict', refused.stderr)
        self.assertNotIn('malformed JSON', refused.stderr)
        held = [row for row in self.evaluations('plain-promotion-record')
                if row['trigger'] == 'handoff']
        self.assertEqual([row['requestId'] for row in held],
                         [req('plain-promotion-record', 'sibling', 'handoff')])
        self.assertEqual(self.call('delivery', nid), before)
