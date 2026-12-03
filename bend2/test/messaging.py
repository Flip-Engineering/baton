"""Exercise message admission and retained delivery through the native CLI."""
import json
from contextlib import closing
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import coordinator as coordinator_fixture
import receive as receive_fixture
from fixture_database import shutdown_fixture_database

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'


class Messaging(unittest.TestCase):
    owned_processes = receive_fixture.Receive.owned_processes
    eventually = receive_fixture.Receive.eventually

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.addCleanup(self.temp.cleanup)
        self.directory = pathlib.Path(self.temp.name)
        receive_fixture.install_public_queue_codex(self, self.directory)
        self.db = self.directory / 'state.db'
        home = self.directory / 'isolated-home'
        home.mkdir()
        self.environment = dict(os.environ, HOME=str(home))
        self.environment.pop('BATON2_GIT_REGISTRY', None)
        self.addCleanup(shutdown_fixture_database, EXE, self.db, env=self.environment)
        self.repo = self.directory / 'repo'
        self.repo.mkdir()
        for args in [('init', '-q'), ('config', 'user.name', 'Messaging fixture'),
                     ('config', 'user.email', 'fixture@example.invalid'),
                     ('commit', '-qm', 'Initial tree', '--allow-empty')]:
            subprocess.run(['git', '-C', str(self.repo), *args], check=True,
                           text=True, capture_output=True, env=self.environment)
        self.deliveries = self.directory / 'deliveries.jsonl'
        endpoint = self.directory / 'endpoint.py'
        endpoint.write_text('import pathlib,sys\n'
                            f'with pathlib.Path({str(self.deliveries)!r}).open("a") as f:\n'
                            ' f.write(sys.argv[-1]+"\\n")\n')
        self.endpoint = json.dumps([sys.executable, str(endpoint)])
        for name, role in [('root', 'principal-conductor'), ('other-root', 'principal-conductor'),
                           ('operator', 'operator')]:
            self.call('attach', name, 'fixture', '', self.endpoint)
            self.call('role', name, role)
        for name, parent, role in [('lead-a', 'root', 'associate-conductor'),
                                   ('lead-b', 'root', 'associate-conductor'),
                                   ('leaf-a', 'lead-a', 'player'),
                                   ('leaf-b', 'lead-b', 'player'),
                                   ('deep-lead', 'lead-a', 'associate-conductor'),
                                   ('deep-leaf', 'deep-lead', 'player')]:
            # The public stop used for succession requires a supported harness.
            harness = 'codex' if name == 'deep-lead' else 'fixture'
            self.call('recruit', name, parent, harness, 'model', 'low', str(self.repo),
                      name + '-branch', str(self.directory / name), 'HEAD')
            if role == 'associate-conductor':
                self.call('role', name, role)
            self.call('connect', name, '', self.endpoint)

    def read_count(self, ident, recipient=None):
        with closing(sqlite3.connect(self.db)) as database:
            if recipient is None:
                return database.execute(
                    'SELECT count(*) FROM message_reads WHERE message=?', (ident,)).fetchone()[0]
            return database.execute(
                'SELECT count(*) FROM message_reads WHERE message=? AND recipient=?',
                (ident, recipient)).fetchone()[0]

    def call(self, *args, success=True, stdin=None):
        result = subprocess.run([str(EXE), str(self.db), *args], input=stdin,
                                text=True, capture_output=True, env=self.environment)
        self.wait_endpoint_completion()
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def process_names(self):
        interpreter = pathlib.Path(sys.executable)
        return receive_fixture.Receive.process_names(self) | {
            interpreter.name[:15], interpreter.resolve().name[:15],
        }

    def wait_endpoint_completion(self):
        def database_owner(process):
            program, separator, database = process['command'].rpartition(' --instance-owner ')
            if not separator or database != str(self.db.resolve()):
                return False
            if program == str(EXE.resolve()):
                return True
            if not re.fullmatch(r'/proc/(?:self|[0-9]+)/exe', program):
                return False
            try:
                return pathlib.Path(f"/proc/{process['pid']}/exe").samefile(EXE)
            except (FileNotFoundError, ProcessLookupError):
                return False

        self.eventually(lambda: all(database_owner(process) for process in self.owned_processes()),
                        'The fixture endpoint did not finish its detached delivery.')

    def state(self):
        with closing(sqlite3.connect(self.db)) as db:
            return {name: db.execute('SELECT * FROM ' + name).fetchall()
                    for name in ['messages', 'turns', 'executions']}

    def endpoint_output(self):
        return self.deliveries.read_bytes() if self.deliveries.exists() else b''

    def send(self, ident, sender, recipient, kind='guidance', body='Task information.'):
        row = self.call('message', ident, sender, recipient, kind, body)
        self.assertEqual((row['sender'], row['recipient'], row['kind'], row['body']),
                         (sender, recipient, kind, body))
        return row

    def refused(self, ident, sender, recipient, kind='guidance', body='Task information.'):
        before, delivered = self.state(), self.endpoint_output()
        result = self.call('message', ident, sender, recipient, kind, body, success=False)
        self.assertIn('message-route-denied', result.stderr)
        self.assertIn('immediate conductor', result.stderr)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.endpoint_output(), delivered)
        return result

    def ensemble(self, name, *members, owner='root', coupling='tight'):
        self.call('ensemble', name, owner, coupling)
        for member in members:
            self.call('ensemble-member', name, owner, member, 'add')

    def test_conductors_reach_all_descendants_and_players_reach_immediate_parent(self):
        for i, pair in enumerate([('root', 'deep-leaf'), ('lead-a', 'deep-leaf'),
                                  ('deep-leaf', 'deep-lead'), ('deep-lead', 'lead-a'),
                                  ('lead-a', 'root')]):
            self.send('permitted-' + str(i), *pair)
        for i, pair in enumerate([('deep-leaf', 'lead-a'), ('deep-leaf', 'root'),
                                  ('deep-lead', 'root'), ('leaf-a', 'lead-b')]):
            self.refused('denied-' + str(i), *pair)

    def test_sessions_of_one_coordinator_exchange_messages_by_default(self):
        for i, pair in enumerate([('lead-a', 'lead-b'), ('lead-b', 'lead-a'),
                                  ('leaf-a', 'deep-lead'), ('deep-lead', 'leaf-a'),
                                  ('root', 'other-root'), ('other-root', 'root')]):
            self.send('tier-' + str(i), *pair)
        for i, pair in enumerate([('leaf-a', 'leaf-b'), ('leaf-a', 'lead-b'),
                                  ('deep-leaf', 'leaf-a'), ('operator', 'lead-a')]):
            self.refused('other-tier-' + str(i), *pair)

    def test_succession_preserves_peer_and_ancestor_routes(self):
        self.call('stop', 'deep-lead', 'handoff-stop', 'The root is taking over.')
        self.call('succeed', 'root', 'deep-lead')

        self.send('reach-successor', 'deep-leaf', 'root')
        self.send('reach-new-peer', 'deep-leaf', 'lead-b')
        self.send('conductor-to-descendant', 'lead-a', 'deep-leaf')
        self.refused('distant-ancestor', 'deep-leaf', 'lead-a')

        delivered = self.endpoint_output().decode().splitlines()
        for message in ('reach-successor', 'reach-new-peer', 'conductor-to-descendant'):
            self.assertEqual(delivered.count(message), 1)

    def test_a_loose_ensemble_removes_the_route_between_sessions_of_one_coordinator(self):
        self.ensemble('reviewers', 'lead-a', 'lead-b', coupling='loose')
        self.refused('separated-a', 'lead-a', 'lead-b')
        self.refused('separated-b', 'lead-b', 'lead-a')
        self.send('parent-route-remains', 'lead-a', 'root')
        self.send('conductor-route-remains', 'root', 'lead-b')
        self.call('ensemble-member', 'reviewers', 'root', 'lead-b', 'remove')
        self.send('rejoined', 'lead-a', 'lead-b')
        self.call('ensemble-member', 'reviewers', 'root', 'lead-b', 'add')
        self.refused('separated-again', 'lead-a', 'lead-b')
        self.call('ensemble', 'reviewers', 'root', 'tight')
        self.send('tight-restores', 'lead-b', 'lead-a')

    def test_tight_is_the_creation_default_and_tight_players_can_cross_parents(self):
        created = self.call('ensemble', 'players', 'root')
        self.assertEqual(created['coupling'], 'tight')
        for name in ['leaf-a', 'leaf-b']:
            self.call('ensemble-member', 'players', 'root', name, 'add')
        self.send('default-tight', 'leaf-a', 'leaf-b')
        self.call('ensemble', 'players', 'root', 'loose')
        self.refused('loose', 'leaf-a', 'leaf-b')
        self.assertEqual(self.call('ensemble', 'players', 'root')['coupling'], 'loose')
        self.call('ensemble', 'players', 'root', 'tight')
        self.send('tight-a', 'leaf-a', 'leaf-b')
        self.send('tight-b', 'leaf-b', 'leaf-a')
        retained = self.call('ensemble', 'players', 'root')
        self.assertEqual(retained['coupling'], 'tight')
        self.assertEqual(retained['members'], ['leaf-a', 'leaf-b'])
        self.send('tight-after-omission', 'leaf-a', 'leaf-b')
        self.call('ensemble', 'players', 'root', 'loose')
        self.refused('explicit-loose', 'leaf-a', 'leaf-b')
        self.call('ensemble', 'players', 'root', 'tight')
        self.send('explicit-tight', 'leaf-a', 'leaf-b')
        self.refused('nonmember', 'leaf-a', 'deep-leaf')
        self.call('ensemble-member', 'players', 'root', 'leaf-b', 'remove')
        self.refused('removed', 'leaf-a', 'leaf-b')

    def test_tight_ensemble_owner_can_message_without_a_membership_row(self):
        self.ensemble('top', 'other-root')
        self.assertEqual(self.call('ensemble', 'top')['members'], ['other-root'])
        self.send('top-a', 'root', 'other-root')
        self.send('top-b', 'other-root', 'root')
        self.ensemble('leads', 'lead-a', 'lead-b')
        self.send('lead-peer', 'lead-a', 'lead-b')
        self.call('recruit', 'other-lead', 'other-root', 'fixture', 'model', 'low',
                  str(self.repo), 'other-lead-branch', str(self.directory / 'other-lead'), 'HEAD')
        self.call('role', 'other-lead', 'associate-conductor')
        self.call('ensemble-member', 'leads', 'root', 'other-lead', 'add')
        self.send('cross-parent-conductors', 'lead-a', 'other-lead')
        self.refused('outside-tight-ensemble', 'deep-lead', 'lead-b')
        self.call('ensemble-member', 'leads', 'root', 'deep-lead', 'add')
        self.send('different-depth-conductors', 'deep-lead', 'lead-b')
        self.send('different-depth-conductors-reply', 'lead-b', 'deep-lead')
        self.call('ensemble', 'top', 'root', 'loose')
        self.refused('top-loose', 'root', 'other-root')

    def test_tight_membership_cannot_bypass_upward_ancestry(self):
        self.ensemble('mixed', 'root', 'lead-a', 'deep-leaf')
        self.refused('grandparent', 'deep-leaf', 'lead-a')
        self.refused('principal', 'deep-leaf', 'root')
        self.send('ordinary-downward', 'lead-a', 'deep-leaf')
        self.call('role', 'lead-a', 'player')
        self.refused('player-ancestor-downward', 'lead-a', 'deep-leaf')

    def test_childless_roles_and_operator_routes_are_explicit(self):
        self.call('attach', 'unassigned', 'fixture', '', self.endpoint)
        self.assertEqual(self.call('role', 'unassigned')['role'], 'player')
        self.refused('null-is-not-operator', 'unassigned', 'root')
        self.send('operator-task', 'operator', 'root', 'task')
        self.send('operator-report', 'root', 'operator', 'report')
        self.refused('operator-to-subordinate', 'operator', 'leaf-a')
        self.refused('subordinate-to-operator', 'leaf-a', 'operator')
        self.call('role', 'leaf-a', 'operator', success=False)
        self.assertEqual(self.call('role', 'leaf-a')['role'], 'player')
        self.ensemble('null-peers', 'root', 'unassigned')
        self.call('role', 'unassigned', 'principal-conductor')
        self.send('childless-conductor', 'root', 'unassigned')
        self.call('ensemble-member', 'null-peers', 'root', 'operator', 'add', success=False)

    def test_operator_guidance_reaches_its_recorded_associate_conductor_child(self):
        self.call('recruit', 'operator-child', 'operator', 'codex', 'model', 'low',
                  str(self.repo), 'operator-child-branch',
                  str(self.directory / 'operator-child'), 'HEAD')
        self.call('role', 'operator-child', 'associate-conductor')
        self.call('connect', 'operator-child', '', self.endpoint)
        self.send('operator-recorded-child', 'operator', 'operator-child')
        self.refused('operator-non-child-conductor', 'operator', 'lead-a')
        self.refused('ancestry-grandparent', 'deep-leaf', 'root')
        self.call('stop', 'operator-child', 'operator-child-stop', 'Route regression stop.')
        stopped = self.call('message', 'operator-recorded-child-stopped', 'operator',
                            'operator-child', 'guidance', 'Task information.', success=False)
        self.assertIn('terminally stopped', stopped.stderr)
        self.assertNotIn('message-route-denied', stopped.stderr)

    def test_closed_declarations_and_ownership_preserve_existing_policy(self):
        self.call('role', 'root', 'unknown', success=False)
        self.call('role', 'missing', 'principal-conductor', success=False)
        self.assertEqual(self.call('role', 'root')['role'], 'principal-conductor')
        self.assertEqual(self.call('ensemble', 'player-owned', 'leaf-a', 'tight')['owner'],
                         'leaf-a')
        self.call('ensemble', 'bad', 'missing', 'tight', success=False)
        self.call('ensemble', 'bad', 'root', 'unknown', success=False)
        self.ensemble('owned', 'leaf-a', 'leaf-b')
        before = self.call('ensemble', 'owned')
        self.call('ensemble', 'owned', 'other-root', success=False)
        self.call('ensemble', 'owned', 'other-root', 'loose', success=False)
        state, delivered = self.state(), self.endpoint_output()
        for ensemble, owner, member, action in [
                ('owned', 'other-root', 'leaf-b', 'remove'),
                ('owned', 'root', 'missing', 'add'),
                ('owned', 'root', 'operator', 'add'),
                ('owned', 'root', 'leaf-b', 'unknown'),
                ('missing', 'root', 'leaf-b', 'add')]:
            with self.subTest(ensemble=ensemble, member=member, action=action):
                refused = self.call('ensemble-member', ensemble, owner, member, action,
                                    success=False)
                self.assertEqual(refused.returncode, 2)
                error = json.loads(refused.stderr)
                self.assertEqual((error['error'], error['ensemble'], error['owner'],
                                  error['session'], error['action']),
                                 ('ensemble-member-refused', ensemble, owner, member, action))
                self.assertEqual(error['existingOwner'], 'root' if ensemble == 'owned' else None)
                self.assertTrue(error['condition'])
                self.assertTrue(error['next'])
                self.assertEqual(self.call('ensemble', 'owned'), before)
                self.assertEqual(self.state(), state)
                self.assertEqual(self.endpoint_output(), delivered)
        self.assertEqual(self.call('ensemble', 'owned'), before)
        first = self.call('ensemble-member', 'owned', 'root', 'leaf-b', 'remove')
        self.assertEqual(self.call('ensemble-member', 'owned', 'root', 'leaf-b', 'remove'), first)
        self.call('ensemble-member', 'owned', 'root', 'missing', 'remove')
        added = self.call('ensemble-member', 'owned', 'root', 'leaf-b', 'add')
        self.assertEqual(self.call('ensemble-member', 'owned', 'root', 'leaf-b', 'add'), added)
        self.assertEqual(self.call('ensemble', 'owned'), before)

    def test_reports_and_questions_explain_missing_parent_or_operator_without_delivery(self):
        body = "Unfinished upstream input λ🙂.\n"
        self.call('attach', 'unassigned', 'fixture', '', self.endpoint)
        self.call('role', 'operator', 'player')
        before, delivered = self.state(), self.endpoint_output()
        for sender in ['unassigned', 'missing', 'root']:
            for verb, kind in [('report', 'report'), ('ask', 'question')]:
                with self.subTest(sender=sender, command=verb):
                    ident = sender + '-' + verb
                    refused = self.call(verb, ident, sender, body, success=False)
                    self.assertEqual(refused.returncode, 2)
                    error = json.loads(refused.stderr)
                    self.assertEqual((error['error'], error['sender'], error['kind']),
                                     ('report-recipient-missing', sender, kind))
                    self.assertTrue(error['condition'])
                    self.assertTrue(error['next'])
                    self.assertEqual(self.state(), before)
                    self.assertEqual(self.endpoint_output(), delivered)
        upstream = self.directory / 'upstream.txt'
        upstream.write_text(body, encoding='utf-8')
        for verb in ['report-file', 'ask-file']:
            refused = self.call(verb, 'file-' + verb, 'unassigned', str(upstream), success=False)
            self.assertEqual(json.loads(refused.stderr)['error'], 'report-recipient-missing')
            self.assertEqual(self.state(), before)
            self.assertEqual(self.endpoint_output(), delivered)
        self.call('role', 'operator', 'operator')
        for verb, kind in [('report', 'report'), ('ask', 'question')]:
            row = self.call(verb, 'root-' + verb, 'root', body)
            self.assertEqual((row['recipient'], row['kind'], row['body']),
                             ('operator', kind, body))
            self.assertIsNone(row['receipt'])

    def test_all_message_kinds_and_file_or_stdin_share_admission(self):
        for kind in ['task', 'guidance', 'recovery', 'report', 'question', 'custom']:
            self.refused('self-' + kind, 'root', 'root', kind)
            self.refused('peer-' + kind, 'leaf-a', 'leaf-b', kind)
        body = "Complete text with apostrophe ' and unicode λ🙂.\n"
        file = self.directory / 'message.txt'
        file.write_text(body)
        before, delivered = self.state(), self.endpoint_output()
        for path in [str(file), '-']:
            denied = self.call('message-file', 'denied-file', 'leaf-a', 'root',
                               'guidance', path, stdin=body, success=False)
            self.assertIn('message-route-denied', denied.stderr)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.endpoint_output(), delivered)
        row = self.call('message-file', 'accepted-file', 'root', 'deep-leaf',
                        'task', '-', stdin=body)
        self.assertEqual(row['body'], body)

    def test_exact_accepted_retry_and_pending_delivery_survive_policy_changes(self):
        self.ensemble('players', 'leaf-a', 'leaf-b')
        self.send('retained', 'leaf-a', 'leaf-b')
        self.call('ensemble', 'players', 'root', 'loose')
        self.call('ensemble-member', 'players', 'root', 'leaf-b', 'remove')
        row = self.send('retained', 'leaf-a', 'leaf-b')
        self.assertIsNone(row['receipt'])
        self.assertEqual(self.endpoint_output(), b'retained\nretained\n')
        self.assertEqual(self.call('inbox', 'leaf-b')[0]['id'], 'retained')
        self.refused('new-message', 'leaf-a', 'leaf-b')
        self.call('as', 'leaf-b', 'read', 'retained')
        delivered = self.endpoint_output()
        self.assertIsNone(self.send('retained', 'leaf-a', 'leaf-b')['receipt'])
        self.assertGreater(self.read_count('retained', 'leaf-b'), 0)
        self.assertEqual(self.endpoint_output(), delivered)

    def test_batch_send_and_selected_reads_keep_item_results_and_complete_records(self):
        first_body = "First batch body with unicode λ🙂.\nSecond line.\n"
        failing_endpoint = json.dumps([sys.executable, '-c', 'import sys;sys.exit(7)'])
        self.call('connect', 'leaf-b', '', failing_endpoint)
        self.ensemble('apart', 'other-root', coupling='loose')
        messages = [
            {'id': 'batch-first', 'recipient': 'leaf-a', 'kind': 'guidance',
             'body': first_body},
            {'id': 'batch-refused', 'recipient': 'other-root', 'kind': 'guidance',
             'body': 'This route is refused.'},
            {'id': 'batch-second', 'recipient': 'leaf-b', 'kind': 'custom',
             'body': "Second recipient's body."},
            7,
        ]
        result = self.call('message-batch', 'root',
                           json.dumps(messages, ensure_ascii=False, separators=(',', ':')))
        self.assertEqual([row['status'] for row in result],
                         ['admitted', 'refused', 'admitted', 'refused'])
        self.assertEqual(result[0]['admission']['status'], 'admitted')
        self.assertEqual(result[0]['wake']['status'], 'accepted')
        self.assertEqual(result[0]['receiptStatus'], 'pending')
        self.assertEqual(result[0]['delivery']['body'], first_body)
        self.assertEqual(result[0]['detailRead'], ['delivery', 'batch-first'])
        self.assertIn('message-route-denied', result[1]['admission']['cause'])
        self.assertEqual(result[2]['admission']['status'], 'admitted')
        self.assertEqual(result[2]['wake']['status'], 'accepted')
        failure = pathlib.Path(str(self.db) + '.dispatch-' + 'batch-second'.encode().hex() + '.stderr')
        self.assertIn('session delivery failed', failure.read_text())
        self.assertIn('exit 7', failure.read_text())
        self.assertIsNone(result[2]['delivery']['receipt'])
        self.assertEqual(result[2]['delivery']['body'], "Second recipient's body.")
        self.assertEqual(result[3]['admission']['cause'], 'batchItem:itemNotObject')
        notice = 'batch-second:undelivered'
        self.assertEqual(self.endpoint_output().splitlines(), [b'batch-first', notice.encode()])
        batch_rows = ("SELECT id,sender,recipient,kind,body FROM messages "
                      "WHERE id LIKE 'batch-%' ORDER BY seq")
        with closing(sqlite3.connect(self.db)) as db:
            before = db.execute(batch_rows).fetchall()
        self.assertEqual([row[0] for row in before], ['batch-first', 'batch-second', notice])
        self.assertEqual(before[2][1:4], ('leaf-b', 'lead-b', 'report'))
        self.assertIn('Input batch-second for leaf-b could not be delivered', before[2][4])
        self.assertIn('session delivery failed (exit 7)', before[2][4])
        replay = self.call('message-batch', 'root',
                           json.dumps(messages, ensure_ascii=False, separators=(',', ':')))
        self.assertEqual([row['status'] for row in replay],
                         ['admitted', 'refused', 'admitted', 'refused'])
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute(batch_rows).fetchall(), before)
        outbox = self.call('outbox', 'root')
        self.assertEqual([row['id'] for row in outbox], ['batch-first', 'batch-second'])
        self.assertEqual(outbox[0]['body'], first_body)
        self.assertEqual(outbox[0]['detailRead'], ['delivery', 'batch-first'])
        self.assertTrue(all(row['sender'] == 'root' for row in outbox))
        self.call('as', 'leaf-a', 'read', 'batch-first')
        ids = ['batch-second', 'batch-first', 'missing-batch', 'batch-first']
        selected = self.call('delivery-batch-file', '-',
                             stdin=json.dumps(ids, separators=(',', ':')))
        self.assertEqual([row['id'] for row in selected], ids)
        self.assertEqual([row['status'] for row in selected],
                         ['found', 'found', 'absent', 'found'])
        self.assertEqual([row.get('receiptStatus') for row in selected],
                         ['pending', 'read', None, 'read'])
        self.assertIsNone(selected[0]['delivery']['receipt'])
        self.assertIsNone(selected[1]['delivery']['receipt'])
        self.assertEqual(selected[1]['delivery']['body'], first_body)
        self.assertEqual(selected[2]['detailRead'], ['delivery', 'missing-batch'])

    def test_input_detail_keeps_message_settlement_and_current_recipient_state_distinct(self):
        body = "Input detail body λ🙂.\nSecond line.\n"
        self.send('input-detail', 'lead-a', 'leaf-a', body=body)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO executions(session,id,mode,directory,phase,status) "
                       "VALUES(?,?,?,?,?,?)",
                       ('leaf-a', 'current-attempt', 'retained', '/attempt/current',
                        'observing', 'provider-running'))
            db.commit()

        detail = self.call('input', 'input-detail')
        delivery = self.call('delivery', 'input-detail')
        self.assertEqual(detail['message']['body'], body)
        self.assertEqual(detail['message']['body'], delivery['body'])
        self.assertEqual(detail['message']['seq'], detail['admission']['sequence'])
        self.assertEqual(detail['admission']['status'], 'admitted')
        self.assertEqual(detail['handling'], {
            'status': 'pending', 'owner': 'leaf-a', 'receipt': None,
        })
        self.assertEqual(detail['wake']['historicalStatus'], 'unrecorded')
        self.assertEqual(detail['wake']['current']['pending'], 1)
        self.assertEqual(detail['recipientCurrent']['scope'], 'current')
        self.assertEqual(detail['recipientCurrent']['id'], 'leaf-a')
        self.assertEqual(detail['recipientCurrent']['execution'], {
            'attempt': 'current-attempt', 'mode': 'retained',
            'directory': '/attempt/current', 'phase': 'observing',
            'status': 'provider-running', 'qualification': 'recorded',
        })
        self.assertEqual(detail['recipientCurrent']['taskCompletion']['assignmentId'],
                         'input-detail')
        self.assertEqual(detail['attemptRelation']['status'], 'unrecorded')
        self.assertEqual(detail['reads'], {
            'message': ['delivery', 'input-detail'],
            'recipient': ['player', 'leaf-a'],
            'roster': ['players'],
            'turns': ['turns', 'leaf-a'],
            'inbox': ['inbox', 'leaf-a', '--index', '--state', 'all'],
        })

        self.call('as', 'leaf-a', 'read', 'input-detail')
        settled = self.call('input', 'input-detail')
        self.assertEqual(settled['handling'], {
            'status': 'read', 'owner': 'leaf-a', 'receipt': None,
        })
        self.assertEqual(settled['wake']['current']['pending'], 0)
        self.assertEqual(settled['recipientCurrent']['execution'],
                         detail['recipientCurrent']['execution'])
        self.assertEqual(settled['attemptRelation'], {
            'status': 'recorded',
            'attempts': [{'id': 'cli', 'recipient': 'leaf-a', 'native': '', 'identity': 'cli'}],
        })
        self.assertEqual(self.read_count('input-detail', 'leaf-a'), 1)

    def test_changed_coordinates_cannot_reuse_an_accepted_message_identity(self):
        self.send('accepted', 'root', 'leaf-a')
        for sender, recipient, kind, body in [
                ('leaf-b', 'leaf-a', 'guidance', 'Task information.'),
                ('leaf-a', 'leaf-b', 'guidance', 'Task information.'),
                ('leaf-a', 'leaf-a', 'recovery', 'Task information.'),
                ('leaf-b', 'leaf-a', 'guidance', 'Changed body.')]:
            refused = self.refused('accepted', sender, recipient, kind, body)
            self.assertNotIn('"body":"Task information."', refused.stderr)
        before, delivered = self.state(), self.endpoint_output()
        self.call('message', 'accepted', 'root', 'leaf-a', 'task', 'Changed body.', success=False)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.endpoint_output(), delivered)

    def test_role_changes_preserve_accepted_inputs_without_granting_new_routes(self):
        self.send('retained-role', 'root', 'leaf-a')
        self.call('role', 'root', 'player')
        self.refused('new-role-input', 'root', 'leaf-a')
        self.assertIsNone(self.send('retained-role', 'root', 'leaf-a')['receipt'])
        self.assertEqual(self.call('inbox', 'leaf-a')[0]['id'], 'retained-role')
        self.assertEqual(self.endpoint_output(), b'retained-role\nretained-role\n')

    def test_parent_reports_questions_native_outcomes_and_promotion_self_notice_continue(self):
        socket_name = 'operator.sock'
        operator_log = self.directory / 'operator-notifications.jsonl'
        listener = subprocess.Popen([sys.executable, '-c', coordinator_fixture.OPERATOR_CHANNEL,
                                     socket_name, operator_log.name],
                                    cwd=self.directory, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, env=self.environment)
        self.addCleanup(coordinator_fixture.Coordinator.stop_listener, listener)
        self.assertEqual(listener.stdout.readline().strip(), 'listening')
        node = shutil.which('node')
        self.assertIsNotNone(node)
        self.call('connect', 'operator', '', json.dumps([
            node, str(ROOT / 'bend2/scripts/mcp-conductor.mjs'), str(self.db), str(EXE),
            '--session', 'operator', '--deliver', socket_name,
        ]))
        self.call('report', 'evidence', 'deep-leaf', 'Completed useful work.')
        body = "Review this result with apostrophe ' and unicode λ🙂.\nComplete question.\n"
        question = self.directory / 'question.txt'
        question.write_text(body, encoding='utf-8')
        questions = [
                ('ask', 'question', 'deep-leaf', 'deep-lead'),
                ('ask-file', 'child-question-file', 'deep-leaf', 'deep-lead'),
                ('ask', 'principal-question', 'root', 'operator'),
                ('ask-file', 'principal-question-file', 'root', 'operator'),
        ]
        for verb, ident, sender, recipient in questions:
            with self.subTest(command=verb, sender=sender):
                row = self.call(verb, ident, sender, str(question) if verb == 'ask-file' else body)
                self.assertEqual((row['sender'], row['recipient'], row['kind'], row['body']),
                                 (sender, recipient, 'question', body))
                self.assertIsNone(row['receipt'])
                if recipient == 'operator':
                    self.assertEqual(row['noticeDelivery']['status'], 'notified')
        self.assertEqual({row['id'] for row in self.call('inbox', 'operator', '--index')},
                         {'principal-question', 'principal-question-file'})
        self.assertEqual({row['id'] for row in self.call('inbox', 'deep-lead', '--index')},
                         {'evidence', 'question', 'child-question-file'})
        self.assertEqual(self.read_count('evidence'), 0)
        evidence = self.call('delivery', 'evidence')
        self.assertEqual((evidence['recipient'], evidence['body']),
                         ('deep-lead', 'Completed useful work.'))
        for _, ident, _, recipient in questions:
            self.assertEqual(self.read_count(ident), 0)
            delivery = self.call('delivery', ident)
            self.assertEqual((delivery['recipient'], delivery['body']), (recipient, body))
            self.assertEqual(self.read_count(ident, recipient), 1)
        self.assertEqual(self.endpoint_output().splitlines(),
                         [b'evidence', b'question', b'child-question-file'])
        self.assertEqual([json.loads(line) for line in operator_log.read_text().splitlines()],
                         ['principal-question', 'principal-question-file'])
        event = self.directory / 'terminal.json'
        event.write_text(json.dumps({'type': 'result', 'result': 'Native completed.'}))
        self.call('observe-file', 'native-result', 'deep-leaf', str(event))
        self.assertEqual(self.call('delivery', 'native-result')['recipient'], 'deep-lead')
        self.call('record', 'finding', 'deep-leaf', 'Useful claim.', 'message:evidence', 'Fixture only.')
        notice = self.call('delivery', 'finding:notice')
        self.assertEqual(notice['recipient'], 'deep-lead')
        self.call('promote', 'shared', 'deep-lead', 'deep-leaf', 'deep-lead', 'finding')
        promotion = self.call('delivery', 'shared:promotion-notice')
        self.assertEqual((promotion['sender'], promotion['recipient']), ('deep-lead', 'deep-lead'))
        self.assertIsNone(promotion['receipt'])


if __name__ == '__main__':
    unittest.main()
