"""Exercise persistence and message delivery using separate native processes."""
import concurrent.futures
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import receive as receive_fixture
import wake_wait
from fixture_database import shutdown_fixture_database

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'

OPERATOR_CHANNEL = '''
import json, pathlib, socket, sys
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
    server.bind(sys.argv[1])
    server.listen()
    print('listening', flush=True)
    while True:
        client, _ = server.accept()
        with client, client.makefile('r', encoding='utf-8') as request:
            payload = request.read()
            if payload:
                with pathlib.Path(sys.argv[2]).open('a') as log:
                    log.write(json.dumps(json.loads(payload)) + '\\n')
                client.sendall(b'ok\\n')
'''


class Coordinator(unittest.TestCase):
    owned_processes = receive_fixture.Receive.owned_processes
    process_names = receive_fixture.Receive.process_names

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.addCleanup(self.temp.cleanup)
        self.directory = pathlib.Path(self.temp.name)
        home = self.directory / 'isolated-home'
        home.mkdir()
        self.environment = dict(os.environ, HOME=str(home))
        self.environment.pop('BATON2_GIT_REGISTRY', None)
        self.db = self.directory / 'state.db'
        self.repo = self.directory / 'repository'
        self.repo.mkdir()
        self.checkouts = self.directory / 'checkouts'
        self.checkouts.mkdir()
        for argv in (['git', 'init', '-q', '-b', 'main', str(self.repo)],
                     ['git', '-C', str(self.repo), 'config', 'user.email', 'fixture@example.invalid'],
                     ['git', '-C', str(self.repo), 'config', 'user.name', 'Coordinator fixture']):
            subprocess.run(argv, check=True, capture_output=True, env=self.environment)
        (self.repo / 'seed.txt').write_text('seed\n')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'seed.txt'], check=True,
                       capture_output=True, env=self.environment)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '-m', 'seed'],
                       check=True, capture_output=True, env=self.environment)
        self.base = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'],
                                   check=True, capture_output=True, text=True,
                                   env=self.environment).stdout.strip()
        self.call('attach', 'root', 'native-test', 'root-session', 'native-endpoint')
        self.call('role', 'root', 'principal-conductor')
        self.player('worker')

    def tearDown(self):
        self.settle_delivery()
        shutdown_fixture_database(EXE, self.db, env=self.environment)

    def call(self, *args, success=True):
        p = subprocess.run([str(EXE), str(self.db), *args], text=True, capture_output=True,
                           env=self.environment)
        if success:
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)
        self.assertNotEqual(p.returncode, 0)
        return p

    def read_count(self, ident, recipient=None):
        return len(receive_fixture.message_reads(self.db, ident, recipient))

    def rows(self, sql, parameters=()):
        with sqlite3.connect(self.db.as_uri() + '?mode=ro', uri=True) as database:
            database.row_factory = sqlite3.Row
            return [dict(row) for row in database.execute(sql, parameters)]

    def stored_message(self, ident):
        [message] = self.rows('SELECT id,sender,recipient,kind,body,receipt FROM messages WHERE id=?',
                              (ident,))
        return message

    def owed_messages(self, recipient):
        # Observer assertions use the same recipient read relation as the public index.
        return self.rows('SELECT id,sender,recipient,kind,body,receipt FROM messages m '
                         'WHERE recipient=? AND NOT EXISTS (SELECT 1 FROM message_reads r '
                         'WHERE r.message=m.id AND r.recipient=m.recipient) ORDER BY seq', (recipient,))

    def settle_delivery(self):
        wake_wait.wait_for(lambda: wake_wait.stalled(self.owned_processes(), self.db),
                           'The coordinator fixture did not finish its detached delivery.',
                           self.owned_processes, self.db,
                           lambda: wake_wait.evidence(self.directory, self.db, self.owned_processes(), self.rows))

    def connect_recorder(self, session):
        endpoint = self.directory / 'record-notification.py'
        endpoint.write_text('import json, pathlib, sys\n'
                            'with pathlib.Path(sys.argv[1]).open("a") as log:\n'
                            '    log.write(json.dumps(sys.argv[2]) + "\\n")\n')
        native = self.call('session', session)['native']
        self.call('connect', session, native, json.dumps([
            sys.executable, str(endpoint), str(self.directory / (session + '-notifications.jsonl'))]))

    def notifications(self, session):
        self.settle_delivery()
        path = self.directory / (session + '-notifications.jsonl')
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def player(self, name, parent='root', harness='requested-harness',
               model='requested-model', effort='high', workspace=None, branch=None, base=None):
        """Recruit a session into the fixture repository's own checkout."""
        return self.call('recruit', name, parent, harness, model, effort, str(self.repo),
                         name + '-branch', str(self.checkouts / name), self.base)

    def observe(self, ident, player, event, success=True):
        # One native event, written where the coordinator reads it.
        path = pathlib.Path(self.temp.name) / (ident + '-event.json')
        path.write_text(event)
        return self.call('observe-file', ident, player, str(path), success=success)

    def test_report_survives_process_exit_and_waits_for_native_acceptance(self):
        text = "Question: what's next?\nUnicode λ🙂 and full multiline report.\n" * 100
        report = self.call('report', 'turn-1', 'worker', text)
        self.assertEqual(report['recipient'], 'root')
        self.assertEqual(report['body'], text)
        self.assertIsNone(report['receipt'])
        [owed] = self.owed_messages('root')
        self.assertEqual((owed['id'], owed['body']), ('turn-1', text))
        self.call('attach', 'root', 'native-test', 'resumed-session', 'new-endpoint')
        self.assertEqual(self.owed_messages('root'), [owed])
        self.assertEqual([row['id'] for row in self.call('inbox', 'root', '--index')], ['turn-1'])
        self.assertEqual(self.read_count('turn-1'), 0)
        self.call('as', 'root', 'read', 'turn-1')
        self.assertEqual(self.call('inbox', 'root'), [])
        retry = self.call('report', 'turn-1', 'worker', text)
        self.assertIsNone(retry['receipt'])
        self.assertEqual(retry['body'], text)
        self.assertEqual(self.read_count('turn-1', 'root'), 1)
        self.assertEqual(self.call('inbox', 'root'), [])

    def test_attach_reports_parented_session_conflict_and_preserves_original_state(self):
        self.call('message', 'owed-worker-task', 'root', 'worker', 'task',
                  'Keep working on the original assignment.')
        self.call('report', 'owed-worker-report', 'worker', 'Original report remains owed.')
        self.call('connect', 'worker', 'original-native', '["original-receiver"]')
        before = self.call('session', 'worker')
        worker_input = self.owed_messages('worker')
        parent_input = self.owed_messages('root')
        self.assertEqual(worker_input, [self.stored_message('owed-worker-task')])
        self.assertIn(self.stored_message('owed-worker-report'), parent_input)
        for harness, native, endpoint in [('codex', 'replacement-native', '["replacement"]'),
                                          ('requested-harness', 'original-native',
                                           '["original-receiver"]')]:
            with self.subTest(harness=harness):
                failed = self.call('attach', 'worker', harness, native, endpoint, success=False)
                self.assertEqual(failed.returncode, 2)
                error = json.loads(failed.stderr)
                self.assertEqual((error['error'], error['session'], error['parent']),
                                 ('attach-parent-conflict', 'worker', 'root'))
                self.assertIn('connect or receiver', error['next'])
                self.assertNotIn('NOT NULL', failed.stderr)
                self.assertEqual(self.call('session', 'worker'), before)
                self.assertEqual(self.owed_messages('worker'), worker_input)
                self.assertEqual(self.owed_messages('root'), parent_input)
        self.call('connect', 'worker', 'updated-native', '["updated-receiver"]')
        updated = self.call('session', 'worker')
        self.assertEqual((updated['parent'], updated['harness'], updated['native'],
                          updated['endpoint']),
                         ('root', before['harness'], 'updated-native', '["updated-receiver"]'))
        self.assertEqual(self.owed_messages('worker'), worker_input)
        self.assertEqual(self.owed_messages('root'), parent_input)

    def test_guidance_and_question_route_to_the_named_session(self):
        self.connect_recorder('root')
        self.call('message', 'guide-1', 'root', 'worker', 'guide', 'Continue the task.')
        [guidance] = self.owed_messages('worker')
        self.assertEqual((guidance['id'], guidance['sender'], guidance['recipient'], guidance['kind'],
                          guidance['body']), ('guide-1', 'root', 'worker', 'guide', 'Continue the task.'))
        self.call('message', 'ask-1', 'worker', 'root', 'ask', 'Which branch?')
        [blocked, question] = self.owed_messages('root')
        self.assertEqual((blocked['sender'], blocked['recipient'], blocked['kind']), ('worker', 'root', 'report'))
        self.assertTrue(blocked['id'].startswith('endpointless:worker:'))
        self.assertIn('Input guide-1 for worker was committed and cannot be delivered', blocked['body'])
        self.assertIn('its harness is not supported', blocked['body'])
        self.assertIn('baton resume --session worker', blocked['body'])
        self.assertEqual((question['id'], question['sender'], question['recipient'], question['kind'],
                          question['body']), ('ask-1', 'worker', 'root', 'ask', 'Which branch?'))
        self.assertCountEqual(self.notifications('root'), [blocked['id'], question['id']])
        self.call('as', 'worker', 'read', 'guide-1')
        self.assertEqual(self.call('inbox', 'worker'), [])
        self.assertEqual(self.owed_messages('root'), [blocked, question])

    def test_ask_records_full_question_to_parent_and_retry_does_not_duplicate(self):
        text = "Question with apostrophe ' and unicode λ🙂.\n" * 40
        asked = self.call('ask', 'askq-1', 'worker', text)
        self.assertEqual(asked['sender'], 'worker')
        self.assertEqual(asked['recipient'], 'root')
        self.assertEqual(asked['kind'], 'question')
        self.assertEqual(asked['body'], text)
        self.assertEqual(self.call('ask', 'askq-1', 'worker', text)['body'], text)
        self.call('ask', 'askq-1', 'worker', text + 'changed', success=False)
        inbox = self.call('inbox', 'root')
        self.assertEqual(len(inbox), 1)
        self.assertEqual(inbox[0]['id'], 'askq-1')
        self.assertEqual(inbox[0]['kind'], 'question')
        self.assertEqual(inbox[0]['body'], text)
        progress = {'type': 'system', 'subtype': 'init', 'session_id': 'native-question'}
        self.assertIsNone(self.observe('askq-1', 'worker', json.dumps(progress))['reportId'])
        conflict = self.observe('askq-1', 'worker', json.dumps({'type': 'result', 'result': 'Different output.'}), success=False)
        self.assertIn('message-id-conflict', conflict.stderr)
        self.assertNotIn(text, conflict.stderr)
        self.assertEqual(self.call('turns', 'worker'), [])
        self.assertEqual(self.call('delivery', 'askq-1')['body'], text)

    def test_ask_file_reads_file_and_stdin_into_complete_questions(self):
        text = "Piped question with apostrophe ' and unicode λ🙂.\n" * 6000
        question = pathlib.Path(self.temp.name) / 'question.txt'
        question.write_text(text)
        self.assertEqual(self.call('ask-file', 'askq-file', 'worker', str(question))['body'], text)
        p = subprocess.run([str(EXE), str(self.db), 'ask-file', 'askq-stdin', 'worker', '-'],
                           input=text, text=True, capture_output=True, env=self.environment)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)['body'], text)
        self.assertEqual(len(self.call('inbox', 'root')), 2)

    def test_delivery_uses_current_native_attachment(self):
        self.call('report', 'turn-1', 'worker', 'work available')
        self.call('attach', 'root', 'native-test', 'new-native-session', 'new-endpoint')
        [pending] = self.call('pending')
        self.assertEqual(self.read_count('turn-1'), 0)
        delivery = self.call('delivery', 'turn-1')
        self.assertEqual(delivery['native'], 'new-native-session')
        self.assertEqual(delivery['endpoint'], 'new-endpoint')
        self.assertEqual(delivery['body'], 'work available')
        self.assertEqual(self.call('player', 'root')['native'], 'new-native-session')
        self.assertEqual(pending, delivery)
        self.call('as', 'root', 'read', 'turn-1')
        self.assertEqual(self.call('pending'), [])
        self.assertIsNone(self.call('delivery', 'turn-1')['receipt'])
        self.assertEqual(self.read_count('turn-1', 'root'), 1)

    def test_message_index_keeps_owed_messages_and_complete_body_retrieval(self):
        body = "Retained report with apostrophe ' and unicode λ🙂.\n" * 4000
        report = pathlib.Path(self.temp.name) / 'large-report.txt'
        report.write_text(body)
        self.call('report-file', 'large-report', 'worker', str(report))
        self.call('report', 'handled-report', 'worker', 'Already handled.')
        self.call('as', 'root', 'read', 'handled-report')
        self.player('stopped-worker', harness='omp')
        self.call('message', 'stopped-task', 'root', 'stopped-worker', 'task',
                  'This input remains owed after the explicit stop.')
        self.call('stop', 'stopped-worker', 'operator-stop', 'Stopped by operator.')
        self.call('report', 'later-report', 'worker', 'Later report.')
        with sqlite3.connect(self.db) as db:
            db.execute('INSERT INTO messages(id,sender,recipient,kind,body) VALUES(?,?,?,?,?)',
                       ('historical-orphan', 'worker', 'retired-recipient', 'report',
                        'Retained historical message without a session row.'))

        index = self.call('inbox', 'root', '--index')
        self.assertEqual([row['id'] for row in index], ['large-report', 'later-report'])
        self.assertEqual([row['seq'] for row in index], sorted(row['seq'] for row in index))
        for row in index:
            self.assertNotIn('body', row)
            self.assertNotIn('endpoint', row)
            self.assertIsNone(row['receipt'])
            self.assertEqual((row['sender'], row['recipient'], row['kind']),
                             ('worker', 'root', 'report'))
        for flags in (('--index', '--pretty'), ('--pretty', '--index')):
            self.assertEqual(self.call('inbox', 'root', *flags), index)
        self.assertEqual(self.call('inbox', 'missing-recipient', '--index'), [])

        pending = self.call('pending', '--index')
        self.assertEqual([row['id'] for row in pending],
                         [row['id'] for row in self.call('pending')])
        self.assertNotIn('historical-orphan', [row['id'] for row in pending])
        orphan = self.call('inbox', 'retired-recipient', '--index')
        [archived] = self.call('inbox', 'retired-recipient')
        self.assertEqual([row['id'] for row in orphan], ['historical-orphan'])
        self.assertEqual((archived['id'], archived['sender'], archived['recipient'], archived['kind'],
                          archived['body']), ('historical-orphan', 'worker', 'retired-recipient',
                                              'report', 'Retained historical message without a session row.'))
        self.assertEqual(self.read_count('historical-orphan'), 0)
        self.assertEqual(self.call('inbox', 'retired-recipient', '--index'), orphan)
        for flags in (('--index', '--pretty'), ('--pretty', '--index')):
            self.assertEqual(self.call('pending', *flags), pending)
        stopped = next(row for row in pending if row['id'] == 'stopped-task')
        self.assertEqual(stopped['executionDisposition'], 'stopped')
        self.assertEqual(stopped['stopId'], 'operator-stop')
        self.assertEqual(self.call('inbox', 'stopped-worker', '--index'), [stopped])
        self.assertEqual(self.read_count('large-report'), 0)
        self.assertEqual(self.read_count('later-report'), 0)
        self.assertEqual(self.read_count('stopped-task'), 0)

        full = self.call('inbox', 'root')
        self.assertEqual([row['id'] for row in full], [row['id'] for row in index])
        self.assertEqual([row['body'] for row in full], [body, 'Later report.'])
        self.assertEqual(self.call('delivery', 'large-report')['body'], body)
        self.assertIsNone(self.call('delivery', 'large-report')['receipt'])
        self.assertIsNone(self.call('delivery', 'handled-report')['receipt'])
        self.assertEqual(self.read_count('large-report', 'root'), 1)
        self.assertEqual(self.read_count('handled-report', 'root'), 1)
        self.assertEqual(self.call('inbox', 'root', '--index'), [])
        self.assertEqual(self.call('inbox', 'stopped-worker', '--index'), [stopped])

    def test_message_index_filters_read_state_routes_and_exact_sequence_ranges(self):
        wide = 9007199254740993
        rows = [
            ('first-report', 'worker', 'root', 'report', 'First retained body.', None),
            ('handled-report', 'worker', 'root', 'report', 'Handled body.', None),
            ('worker-guidance', 'root', 'worker', 'guidance', 'Worker guidance.', None),
            ('literal-options', '--index', 'root', '--pretty', 'Literal option names.', None),
            ('empty-fields', '', 'root', '', 'Literal empty fields.', None),
            ('quoted-sender', "sender's λ", 'root', 'report', 'Quoted sender.', None),
            ('orphan-report', 'worker', 'retired-recipient', 'report', 'Historical body.', None),
        ]
        with sqlite3.connect(self.db) as db:
            db.executemany('INSERT INTO messages(id,sender,recipient,kind,body,receipt) VALUES(?,?,?,?,?,?)', rows)
            for offset in range(3):
                db.execute('INSERT INTO messages(seq,id,sender,recipient,kind,body) VALUES(?,?,?,?,?,?)',
                           (wide + offset, 'wide-' + str(offset), 'worker', 'root', 'report',
                            'Wide sequence body ' + str(offset)))
            before = db.execute('SELECT * FROM messages ORDER BY seq').fetchall()

        self.call('as', 'root', 'read', 'handled-report')
        index = self.call('inbox', 'root', '--index', '--state', 'all')
        self.assertEqual([row['seq'] for row in index], sorted(row['seq'] for row in index))
        self.assertTrue(all('body' not in row for row in index))
        handled = self.call('inbox', 'root', '--index', '--state', 'read')
        self.assertEqual([row['id'] for row in handled], ['handled-report'])
        self.assertGreater(self.read_count('handled-report', 'root'), 0)
        reports = self.call('pending', '--pretty', '--recipient', 'root', '--index',
                            '--sender', 'worker', '--kind', 'report', '--state', 'all')
        self.assertEqual([row['id'] for row in reports],
                         ['first-report', 'handled-report', 'wide-0', 'wide-1', 'wide-2'])
        self.assertEqual(self.call('pending', '--index', '--recipient', 'retired-recipient'), [])
        self.assertEqual([row['id'] for row in self.call('inbox', 'retired-recipient', '--index')],
                         ['orphan-report'])

        bounded = self.call('inbox', 'root', '--index', '--after-seq', str(wide),
                            '--through-seq', str(wide + 1))
        self.assertEqual([(row['id'], row['seq']) for row in bounded], [('wide-1', wide + 1)])
        self.assertEqual(self.call('inbox', 'root', '--index', '--after-seq', str(wide + 1),
                                   '--through-seq', str(wide)), [])
        self.assertEqual(self.call('inbox', 'root', '--index', '--after-seq', '+000' + str(wide),
                                   '--through-seq', str(wide + 1), '--after-seq', str(wide)), bounded)
        for sender, kind, expected in (
                ('--index', '--pretty', 'literal-options'),
                ('', '', 'empty-fields'),
                ("sender's λ", 'report', 'quoted-sender')):
            with self.subTest(sender=sender, kind=kind):
                selected = self.call('inbox', 'root', '--sender', sender, '--kind', kind, '--index')
                self.assertEqual([row['id'] for row in selected], [expected])
        owed = self.owed_messages('root')
        fields = ('id', 'sender', 'recipient', 'kind', 'body')
        full = self.call('inbox', 'root', '--pretty')
        self.assertEqual([{field: row[field] for field in fields} for row in full],
                         [{field: row[field] for field in fields} for row in owed])
        self.assertEqual(self.call('inbox', 'root'), [])
        self.assertEqual([self.read_count(row['id'], 'root') for row in owed], [1] * len(owed))
        self.assertEqual(self.call('delivery', 'wide-1')['body'], 'Wide sequence body 1')
        for flags in (('--after-seq', 'not-an-integer'), ('--through-seq',), ('--state', 'unknown')):
            with self.subTest(flags=flags):
                self.call('pending', '--index', *flags, success=False)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT * FROM messages ORDER BY seq').fetchall(), before)

    def test_codex_thread_event_records_resume_identity_before_report(self):
        self.player('codex', 'root', 'codex', 'gpt-6-astra', 'low',
                  '/retained/codex', 'codex-branch', 'base')
        event = {'type': 'thread.started',
                 'thread_id': '01a0e0cd-18e6-72a1-a46f-88790278891a'}
        observed = self.observe('codex-turn', 'codex', json.dumps(event))
        self.assertIsNone(observed['reportId'])
        session = self.call('player', 'codex')
        self.assertEqual(session['native'], event['thread_id'])
        self.assertEqual(session['model'], 'gpt-6-astra')
        self.assertEqual(session['observedModel'], '')
        self.assertEqual(self.call('inbox', 'root'), [])

    def test_omp_rpc_state_records_native_session_and_observed_route(self):
        self.player('omp', 'root', 'omp', 'requested-model', 'low',
                  '/retained/omp', 'omp-branch', 'base')
        event = {'type': 'response', 'command': 'get_state', 'success': True,
                 'id': 'baton:session', 'data': {'sessionId': 'omp-rpc-native',
                 'model': {'provider': 'deepseek', 'id': 'deepseek-flash'}}}
        self.assertIsNone(self.observe('omp-turn', 'omp', json.dumps(event))['reportId'])
        session = self.call('player', 'omp')
        self.assertEqual(session['native'], 'omp-rpc-native')
        self.assertEqual(session['model'], 'requested-model')
        self.assertEqual(session['observedModel'], 'deepseek/deepseek-flash')
        self.assertEqual(self.call('inbox', 'root'), [])

    def test_muse_session_envelope_supplies_native_resume_identity(self):
        # Live muse-review-2 emitted this envelope before any terminal result.
        event = {
            'schema_version': 1,
            'stream': {'kind': 'session', 'id': '01a0df98-f209-76e0-b110-8c178a29e221'},
            'payload_type': 'run.model.configured',
            'payload': {'kind': 'run_model_configured', 'provider_id': 'meta',
                        'model_id': 'muse-spark-1.3-contributor'},
        }
        self.player('muse', 'root', 'muse', 'requested-muse', 'low',
                  '/retained/muse', 'muse-branch', 'base')
        self.assertIsNone(self.observe('muse-turn', 'muse', json.dumps(event))['reportId'])
        session = self.call('player', 'muse')
        self.assertEqual(session['native'], event['stream']['id'])
        self.assertEqual(session['model'], 'requested-muse')
        self.assertEqual(session['observedModel'], 'muse-spark-1.3-contributor')
        player = next(w for w in self.call('players') if w['id'] == 'muse')
        self.assertEqual(player['native'], event['stream']['id'])
        self.assertIsNone(player['lastTurnId'])
        self.assertEqual(self.call('inbox', 'root'), [])

    def test_muse_terminal_envelope_reports_text_and_retains_source(self):
        event = {
            'schema_version': 1,
            'stream': {'kind': 'session', 'id': 'muse-native'},
            'payload_type': 'run.terminal.completed',
            'payload': {'kind': 'run_terminal', 'terminal': 'completed',
                        'text': 'Resumed Muse receives no task.\nFull report λ', 'reason': None},
        }
        observed = self.observe('muse-turn', 'worker', json.dumps(event))
        self.assertEqual(observed['reportId'], 'muse-turn')
        self.assertEqual(observed['eventType'], 'run.terminal.completed')
        [report] = self.owed_messages('root')
        self.assertEqual((report['id'], report['body']), ('muse-turn', event['payload']['text']))
        with sqlite3.connect(self.db) as db:
            source = db.execute('SELECT event FROM turns WHERE id=?', ('muse-turn',)).fetchone()[0]
        self.assertEqual(json.loads(source), event)
        player = next(row for row in self.call('players') if row['id'] == 'worker')
        self.assertEqual(player['native'], 'muse-native')
        self.assertEqual(player['lastTurnId'], 'muse-turn')
        self.assertEqual(player['lastTurnEvent'], 'run.terminal.completed')
        self.assertEqual(self.call('turns', 'worker')[0]['eventType'], 'run.terminal.completed')
        self.observe('muse-turn', 'worker', json.dumps(event))
        self.assertEqual(self.owed_messages('root'), [report])
        self.assertEqual(self.read_count('muse-turn'), 0)

    def test_native_result_automatically_reports_with_full_source(self):
        init = {'type': 'system', 'subtype': 'init', 'session_id': 'native-1', 'model': 'actual-model'}
        self.assertIsNone(self.observe('turn-1', 'worker', json.dumps(init))['reportId'])
        self.assertEqual(self.call('player', 'worker')['observedModel'], 'actual-model')
        misleading = {'type': 'assistant', 'message': {'content': '{"type":"result","result":"not done"}'}}
        self.observe('turn-1', 'worker', json.dumps(misleading))
        self.assertEqual(self.call('inbox', 'root'), [])
        result = {'type': 'result', 'session_id': 'native-1', 'result': "Full answer.\nIt's complete. 🙂", 'is_error': False}
        raw = json.dumps(result)
        seen = self.observe('turn-1', 'worker', raw)
        self.assertEqual(seen['reportId'], 'turn-1')
        self.assertEqual(self.call('inbox', 'root')[0]['body'], result['result'])
        self.call('as', 'root', 'read', 'turn-1')
        self.observe('turn-1', 'worker', raw)
        self.assertEqual(self.call('pending'), [])
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT event FROM turns WHERE id=?', ('turn-1',)).fetchone()[0], raw)
        changed = dict(result, session_id='different-session')
        self.observe('turn-1', 'worker', json.dumps(changed))
        self.assertEqual(self.call('player', 'worker')['native'], 'different-session')
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT event FROM turns WHERE id=?', ('turn-1',)).fetchone()[0], raw)

    def test_native_failure_is_reported_and_malformed_input_does_not_commit(self):
        raw = json.dumps({'type': 'result', 'is_error': True, 'errors': ['provider unavailable']})
        self.observe('failed-turn', 'worker', raw)
        self.assertEqual(self.call('inbox', 'root')[0]['body'], raw)
        session = self.call('session', 'worker')
        inbox = self.call('inbox', 'root')
        turns = self.call('turns', 'worker')
        skipped = self.observe('bad-input', 'worker', '{"type":"result"')
        self.assertIsNone(skipped['eventType'])
        self.assertIsNone(skipped['reportId'])
        self.assertEqual(self.call('session', 'worker'), session)
        self.assertEqual(self.call('inbox', 'root'), inbox)
        self.assertEqual(self.call('turns', 'worker'), turns)

    def test_worker_completion_requires_an_authorized_coordinator_and_current_assignment(self):
        self.player('leaf', parent='worker', harness='omp')
        self.call('message', 'leaf-task', 'worker', 'leaf', 'task', 'Complete the assigned work.')
        self.call('as', 'leaf', 'read', 'leaf-task')
        self.assertTrue(self.call('session', 'leaf')['taskCompletion']['open'])
        first = self.call('continue-task', 'leaf', 'leaf-native-one')
        self.assertEqual(first['continuationId'], 'leaf-native-one:task-continuation')
        self.call('continue-task', 'leaf', 'leaf-native-one')
        self.assertEqual([row['id'] for row in self.call('inbox', 'leaf', '--index')],
                         ['leaf-native-one:task-continuation'])
        self.assertEqual(self.call('inbox', 'worker'), [])
        self.call('as', 'leaf', 'read', first['continuationId'])

        self.call('message', 'leaf-ready', 'leaf', 'worker', 'completion-request',
                  'The assigned result is ready for the immediate coordinator.')
        self.call('as', 'worker', 'read', 'leaf-ready')
        self.player('peer')
        self.call('ensemble', 'leaf-review-peers', 'root', 'tight')
        for member in ('leaf', 'peer'):
            self.call('ensemble-member', 'leaf-review-peers', 'root', member, 'add')
        self.call('message', 'peer-progress', 'peer', 'leaf', 'guidance', 'An ordinary peer message.')
        self.settle_delivery()
        before = self.rows('SELECT * FROM messages ORDER BY seq')
        [refused] = self.call('as', 'peer', 'completion-confirmed', '--request', 'leaf-ready')
        self.assertEqual(refused['status'], 'refused')
        self.assertEqual(refused['admission']['cause'],
                         'The completion-request is addressed to another coordinator.')
        self.assertEqual(self.rows('SELECT * FROM messages ORDER BY seq'), before)
        self.assertFalse(self.call('session', 'leaf')['taskCompletion']['confirmed'])
        self.call('report', 'ordinary-progress', 'leaf', 'An intermediate native report.')
        self.assertEqual(self.call('session', 'leaf')['taskCompletion']['assignmentId'], 'leaf-task')

        self.call('message', 'leaf-confirmed', 'worker', 'leaf', 'completion-confirmed', 'leaf-ready')
        self.assertEqual(self.call('session', 'worker')['role'], 'player')
        state = self.call('session', 'leaf')['taskCompletion']
        self.assertEqual((state['assignmentId'], state['requestId'], state['coordinator']),
                         ('leaf-task', 'leaf-ready', 'worker'))
        self.assertTrue(state['confirmed'])
        self.assertFalse(state['open'])
        self.call('as', 'leaf', 'read', 'leaf-confirmed')
        self.assertIsNone(self.call('continue-task', 'leaf', 'leaf-native-two')['continuationId'])

        self.call('message', 'leaf-next', 'worker', 'leaf', 'guidance', 'Complete the next work.')
        state = self.call('session', 'leaf')['taskCompletion']
        self.assertTrue(state['open'])
        self.assertFalse(state['confirmed'])
        self.assertIsNone(state['requestId'])
        self.call('message', 'leaf-next-ready', 'leaf', 'worker', 'completion-request',
                  'The next assignment is ready for review.')
        [ancestor] = self.call('as', 'root', 'completion-confirmed', '--request', 'leaf-next-ready')
        self.assertEqual(ancestor['status'], 'admitted')
        self.assertEqual((ancestor['delivery']['sender'], ancestor['delivery']['body']),
                         ('root', 'leaf-next-ready'))
        self.assertTrue(self.call('session', 'leaf')['taskCompletion']['confirmed'])
        self.call('message', 'leaf-final', 'worker', 'leaf', 'guidance', 'Pending at the explicit stop.')
        self.call('stop', 'leaf', 'operator-stop', 'The operator stopped this worker.')
        self.assertIsNone(self.call('continue-task', 'leaf', 'after-stop')['continuationId'])
        self.assertEqual(self.stored_message('leaf-final')['body'], 'Pending at the explicit stop.')
        self.assertIsNone(self.stored_message('leaf-final')['receipt'])
        self.assertEqual(self.read_count('leaf-final'), 0)

        self.operator()
        self.call('attach', 'principal', 'native-test', 'principal-session', '')
        self.call('role', 'principal', 'principal-conductor')
        self.connect_recorder('principal')
        self.call('message', 'principal-task', 'operator', 'principal', 'task', 'Continue the operator task.')
        self.assertEqual(self.notifications('principal'), ['principal-task'])
        principal = self.call('session', 'principal')['taskCompletion']
        self.assertEqual(principal['coordinator'], 'operator')
        self.assertTrue(principal['open'])
        self.assertIsNone(self.call('continue-task', 'principal', 'principal-native')['continuationId'])
        self.call('as', 'principal', 'read', 'principal-task')
        self.assertEqual(self.call('continue-task', 'principal', 'principal-native')['continuationId'],
                         'principal-native:task-continuation')
        self.assertEqual(self.read_count('principal-task', 'principal'), 1)

    def test_ready_request_wakes_coordinator_and_preserves_open_assignment_without_self_input(self):
        self.connect_recorder('worker')
        self.connect_recorder('root')
        self.call('message', 'ready-task', 'root', 'worker', 'task', 'Complete the assigned work.')
        self.assertEqual(self.notifications('worker'), ['ready-task'])
        self.call('as', 'worker', 'read', 'ready-task')
        self.call('message', 'ready-request', 'worker', 'root', 'completion-request',
                  'The complete result is ready for review.')
        [pending] = self.owed_messages('root')
        self.assertEqual((pending['id'], pending['body']),
                         ('ready-request', 'The complete result is ready for review.'))
        self.assertEqual(self.notifications('root'), ['ready-request'])
        state = self.call('session', 'worker')['taskCompletion']
        self.assertEqual(state['requestId'], 'ready-request')
        self.assertTrue(state['open'])
        self.assertFalse(state['confirmed'])

        for turn in ('ready-native-one', 'ready-native-two'):
            continued = self.call('continue-task', 'worker', turn)
            self.assertIsNone(continued['continuationId'])
            self.assertEqual(self.call('inbox', 'worker'), [])
            self.assertEqual(self.owed_messages('root'), [pending])
            self.assertEqual(continued['taskCompletion'], state)

        self.call('as', 'root', 'read', 'ready-request')
        self.assertEqual(self.owed_messages('root'), [])
        continued = self.call('continue-task', 'worker', 'ready-reviewed')
        self.assertIsNone(continued['continuationId'])
        self.assertEqual(continued['taskCompletion'], state)
        self.assertGreater(self.read_count('ready-request', 'root'), 0)

        self.call('message', 'ready-next', 'root', 'worker', 'guidance', 'Complete the new work.')
        self.call('as', 'worker', 'read', 'ready-next')
        self.call('message', 'ready-old-confirmation', 'root', 'worker',
                  'completion-confirmed', 'ready-request')
        self.call('as', 'worker', 'read', 'ready-old-confirmation')
        current = self.call('session', 'worker')['taskCompletion']
        self.assertEqual(current['assignmentId'], 'ready-next')
        self.assertIsNone(current['requestId'])
        self.assertTrue(current['open'])
        self.assertFalse(current['confirmed'])
        resumed = self.call('continue-task', 'worker', 'ready-next-native')
        self.assertEqual(resumed['continuationId'], 'ready-next-native:task-continuation')
        self.assertEqual([row['id'] for row in self.call('inbox', 'worker')],
                         ['ready-next-native:task-continuation'])
        self.assertGreater(self.read_count('ready-request', 'root'), 0)

    def test_parented_assignment_authority_uses_parent_and_keeps_peer_messages_pending(self):
        self.call('configure', 'worker', 'omp', 'requested-model', 'high', sys.executable,
                  str(pathlib.Path(self.temp.name) / 'worker.jsonl'),
                  'requested-harness', 'requested-model', 'high')
        self.call('connect', 'worker', '', '')
        self.player('peer', parent='root')
        self.call('ensemble', 'completion-peers', 'root', 'tight')
        for member in ('worker', 'peer'):
            self.call('ensemble-member', 'completion-peers', 'root', member, 'add')

        parent_assignments = (
            ('parent-task', 'task'),
            ('parent-guidance', 'guidance'),
            ('parent-recovery', 'recovery'),
            ('parent-task-assignment', 'task-assignment'),
        )
        for ident, kind in parent_assignments:
            self.call('message', ident, 'root', 'worker', kind,
                      'Parent-owned assignment input: ' + kind)
            state = self.call('session', 'worker')['taskCompletion']
            self.assertEqual(state['assignmentId'], ident)
            self.assertEqual(state['coordinator'], 'root')
            self.assertTrue(state['open'])
            self.call('as', 'worker', 'read', ident)

        # A retained direct turn records a self-authored task input whose ID
        # carries the exact public request ID suffix.
        with sqlite3.connect(self.db) as database:
            direct_body = 'A retained direct child task.'
            database.execute('INSERT INTO messages(id,sender,recipient,kind,body) '
                             'VALUES(?,?,?,?,?)',
                             ('worker-direct:task-input', 'worker', 'worker',
                              'task-assignment', direct_body))
            database.execute('INSERT INTO messages(id,sender,recipient,kind,body) '
                             'VALUES(?,?,?,?,?)',
                             ('worker-self-assignment', 'worker', 'worker',
                              'task-assignment', 'This unlinked self row is not a direct task input.'))
            # Receive and project recovery paths also create self-authored rows.
            database.execute('INSERT INTO messages(id,sender,recipient,kind,body) '
                             'VALUES(?,?,?,?,?)',
                             ('worker-self-recovery', 'worker', 'worker', 'recovery',
                              'A self recovery notice does not replace the parent assignment.'))
        state = self.call('session', 'worker')['taskCompletion']
        self.assertEqual(state['assignmentId'], 'worker-direct:task-input')
        self.call('as', 'worker', 'read', 'worker-self-recovery')
        self.call('as', 'worker', 'read', 'worker-self-assignment')

        request = 'worker-completion-request'
        self.call('message', request, 'worker', 'root', 'completion-request',
                  'The parent-owned assignment is complete.')
        peer_inputs = []
        for kind in ('task', 'guidance', 'recovery', 'task-assignment'):
            ident = 'peer-' + kind
            peer_inputs.append(ident)
            self.call('message', ident, 'peer', 'worker', kind,
                      'Peer message remains ordinary pending input: ' + kind)
            state = self.call('session', 'worker')['taskCompletion']
            self.assertEqual((state['assignmentId'], state['requestId'],
                              state['coordinator'], state['confirmed'], state['open']),
                             ('worker-direct:task-input', request, 'root', False, True))
            delivery = self.stored_message(ident)
            self.assertEqual((delivery['sender'], delivery['recipient'], delivery['kind']),
                             ('peer', 'worker', kind))
            self.assertIsNone(delivery['receipt'])
            self.assertEqual(delivery['body'], 'Peer message remains ordinary pending input: ' + kind)

        self.call('as', 'root', 'read', request)
        self.call('message', 'worker-completion-confirmed', 'root', 'worker',
                  'completion-confirmed', request)
        state = self.call('session', 'worker')['taskCompletion']
        self.assertEqual((state['assignmentId'], state['requestId'], state['coordinator'],
                          state['confirmed'], state['open']),
                         ('worker-direct:task-input', request, 'root', True, False))

        self.call('message', 'parent-next-guidance', 'root', 'worker', 'guidance',
                  'The immediate parent assigned the next task.')
        state = self.call('session', 'worker')['taskCompletion']
        self.assertEqual((state['assignmentId'], state['requestId'], state['coordinator'],
                          state['confirmed'], state['open']),
                         ('parent-next-guidance', None, 'root', False, True))
        self.call('stop', 'worker', 'parent-authority-stop', 'Stop the child session.')
        stopped = self.call('session', 'worker')['taskCompletion']
        self.assertEqual((stopped['assignmentId'], stopped['open']),
                         ('parent-next-guidance', False))
        self.assertEqual([self.read_count(ident, 'worker') for ident in peer_inputs],
                         [0] * len(peer_inputs))

        self.operator()
        for kind in ('task', 'guidance', 'recovery', 'task-assignment'):
            ident = 'operator-parentless-' + kind
            self.call('message', ident, 'operator', 'root', kind,
                      'Parentless operator assignment input: ' + kind)
            state = self.call('session', 'root')['taskCompletion']
            self.assertEqual((state['assignmentId'], state['coordinator'],
                              state['requestId'], state['open']),
                             (ident, 'operator', None, True))

    def operator(self, role=True, notify=False):
        self.call('attach', 'operator', 'operator', '', '')
        if role:
            self.call('role', 'operator', 'operator')
        if notify:
            self.operator_channel()

    def operator_channel(self):
        # Use the production one-shot conductor client and a fixture socket peer.
        socket_name = 'operator.sock'
        log = self.directory / 'operator-notifications.jsonl'
        listener = subprocess.Popen([sys.executable, '-c', OPERATOR_CHANNEL, socket_name, str(log)],
                                    cwd=self.directory, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, env=self.environment)
        self.addCleanup(self.stop_listener, listener)
        self.assertEqual(listener.stdout.readline().strip(), 'listening')
        node = shutil.which('node')
        self.assertIsNotNone(node)
        endpoint = [node, str(ROOT / 'bend2/scripts/mcp-conductor.mjs'), str(self.db), str(EXE),
                    '--session', 'operator', '--deliver', socket_name]
        self.call('connect', 'operator', '', json.dumps(endpoint))

    @staticmethod
    def stop_listener(listener):
        if listener.poll() is None:
            listener.terminate()
        listener.communicate()

    def test_principal_terminal_and_public_report_reach_registered_operator(self):
        self.operator(notify=True)
        text = "Principal result with apostrophe ' and Unicode λ🙂.\n" * 6000
        event = {'type': 'result', 'session_id': 'principal-native', 'result': text, 'is_error': False}
        raw = json.dumps(event)
        observed = self.observe('principal-result', 'root', raw)
        self.assertEqual(observed['reportId'], 'principal-result')
        self.assertEqual(self.call('turns', 'root')[0]['reportBody'], text)
        self.assertEqual(self.notifications('operator'), ['principal-result'])
        [delivered] = self.owed_messages('operator')
        self.assertEqual((delivered['sender'], delivered['recipient'], delivered['kind'], delivered['body']),
                         ('root', 'operator', 'report', text))
        self.assertIsNone(delivered['receipt'])
        self.call('as', 'operator', 'read', 'principal-result')
        self.observe('principal-result', 'root', raw)
        self.assertEqual(self.call('inbox', 'operator'), [])
        self.assertEqual(self.read_count('principal-result', 'operator'), 1)
        changed = dict(event, result=text + 'changed')
        self.observe('principal-result', 'root', json.dumps(changed), success=False)
        self.assertEqual(self.call('turns', 'root')[0]['reportBody'], text)
        manual = self.call('report', 'principal-manual', 'root', 'Reviewed report.')
        self.assertEqual((manual['recipient'], manual['body']), ('operator', 'Reviewed report.'))
        self.assertEqual(manual['noticeDelivery']['status'], 'notified')
        self.assertEqual(self.notifications('operator'), ['principal-result', 'principal-manual'])
        self.assertIsNone(self.call('session', 'root')['parent'])

    def test_subordinate_reports_keep_immediate_parent_with_registered_operator(self):
        self.operator(notify=True)
        self.connect_recorder('root')
        for role in ('player', 'associate-conductor'):
            with self.subTest(role=role):
                self.call('role', 'worker', role)
                ident = 'subordinate-' + role
                event = {'type': 'result', 'result': 'Subordinate full result λ.', 'is_error': False}
                self.observe(ident, 'worker', json.dumps(event))
                report = self.stored_message(ident)
                self.assertEqual((report['sender'], report['recipient'], report['body']),
                                 ('worker', 'root', event['result']))
        expected = ['subordinate-player', 'subordinate-associate-conductor']
        self.assertEqual([row['id'] for row in self.owed_messages('root')], expected)
        self.assertCountEqual(self.notifications('root'), expected)
        self.assertEqual(self.owed_messages('operator'), [])
        self.assertEqual(self.notifications('operator'), [])

    def test_parentless_player_keeps_identity_without_operator_report(self):
        self.operator()
        self.call('attach', 'bare', 'codex', '', '')
        event = {'type': 'result', 'session_id': 'bare-native', 'result': 'Bare result.', 'is_error': False}
        self.assertIsNone(self.observe('bare-result', 'bare', json.dumps(event))['reportId'])
        self.assertEqual(self.call('session', 'bare')['native'], 'bare-native')
        self.assertEqual(self.call('turns', 'bare'), [])
        self.assertEqual(self.call('inbox', 'operator'), [])
        self.call('report', 'bare-manual', 'bare', 'No upstream recipient.', success=False)
        self.assertEqual(self.call('inbox', 'operator'), [])

    def test_principal_reporting_requires_explicit_registered_operator_role(self):
        event = json.dumps({'type': 'result', 'result': 'Principal result.', 'is_error': False})
        self.assertIsNone(self.observe('without-operator', 'root', event)['reportId'])
        self.operator(role=False)
        self.assertIsNone(self.observe('without-operator-role', 'root', event)['reportId'])
        self.assertEqual(self.call('turns', 'root'), [])
        self.assertEqual(self.call('inbox', 'operator'), [])
        self.call('role', 'operator', 'operator')
        self.assertEqual(self.observe('with-operator-role', 'root', event)['reportId'], 'with-operator-role')
        self.assertEqual(self.stored_message('with-operator-role')['recipient'], 'operator')
        report = self.call('report', 'operator-without-channel', 'root', 'Retain this operator report.')
        self.assertTrue(report['committed'])
        self.assertEqual(report['noticeDelivery']['status'], 'undelivered')
        self.assertIn('no channel endpoint is registered', report['noticeDelivery']['cause'])
        self.assertEqual([row['id'] for row in self.owed_messages('operator')],
                         ['with-operator-role', 'operator-without-channel'])

    def test_empty_parent_identity_keeps_priority_over_operator(self):
        self.operator()
        self.call('attach', '', 'native-test', '', '')
        self.call('role', '', 'principal-conductor')
        self.player('empty-child', parent='')
        event = json.dumps({'type': 'result', 'result': 'Result for empty parent λ.', 'is_error': False})
        self.observe('empty-parent-result', 'empty-child', event)
        parent_inbox = self.call('inbox', '', '--index')
        self.assertEqual([(row['id'], row['recipient']) for row in parent_inbox], [('empty-parent-result', '')])
        self.assertEqual(self.read_count('empty-parent-result'), 0)
        [report] = self.call('inbox', '')
        self.assertEqual((report['recipient'], report['body']), ('', 'Result for empty parent λ.'))
        self.assertEqual(self.read_count('empty-parent-result', ''), 1)
        self.assertEqual(self.call('inbox', 'operator'), [])

    def test_stopped_principal_handoff_retains_child_input_and_notifies_operator(self):
        self.operator()
        self.call('attach', 'stopped-principal', 'codex', 'principal-native', '')
        self.call('role', 'stopped-principal', 'principal-conductor')
        self.player('stopped-child', parent='stopped-principal')
        stopped = self.call('stop', 'stopped-principal', 'stop-principal', 'Review ended.')
        self.assertIsNone(stopped['requestedSignal'])
        ident = 'child-retained-report'
        text = 'Full child result λ.\nKeep both lines.'
        args = ('message', ident, 'stopped-child', 'stopped-principal', 'report', text)
        unavailable = self.call(*args, success=False)
        self.assertIn('Higher-parent delivery is unavailable', unavailable.stderr)
        original = self.stored_message(ident)
        self.assertEqual((original['recipient'], original['body'], original['receipt']),
                         ('stopped-principal', text, None))
        notice_id = 'stopped-input:' + ident.encode().hex()
        notice = self.stored_message(notice_id)
        self.assertEqual((notice['sender'], notice['recipient'], notice['kind']),
                         ('stopped-principal', 'operator', 'report'))
        body = json.loads(notice['body'])
        self.assertEqual((body['type'], body['stopId'], body['originalMessage'],
                          body['originalBody'], body['originalSender']),
                         ('stopped-recipient-input', 'stop-principal', ident, text, 'stopped-child'))
        self.operator_channel()
        self.call(*args)
        self.assertEqual(self.notifications('operator'), [notice_id])
        self.assertEqual(self.stored_message(ident), original)
        self.assertEqual(self.stored_message(notice_id), notice)
        self.assertEqual(self.read_count(ident), 0)
        self.assertEqual(self.read_count(notice_id), 0)

        routed = self.call('report', 'child-current-report', 'stopped-child', 'Fresh result.')
        self.assertEqual((routed['recipient'], routed['body']), ('operator', 'Fresh result.'))
        self.assertEqual(routed['noticeDelivery']['status'], 'notified')
        self.assertEqual(self.notifications('operator'), [notice_id, 'child-current-report'])
        self.assertEqual([row['id'] for row in self.owed_messages('operator')],
                         ['ended:stop-principal', notice_id, 'child-current-report'])

    def test_player_connection_retains_parentage_and_requested_route(self):
        self.call('message', 'guide-1', 'root', 'worker', 'guide', 'Continue.')
        endpoint = json.dumps(['/usr/bin/true', 'worker-supervisor-endpoint'])
        self.call('connect', 'worker', 'worker-native-session', endpoint)
        binding = self.call('player', 'worker')
        self.assertEqual(binding['parent'], 'root')
        self.assertEqual(binding['harness'], 'requested-harness')
        self.assertEqual(self.call('delivery', 'guide-1')['endpoint'], endpoint)
        self.call('report', 'worker-turn', 'worker', 'ready')
        self.assertEqual(self.call('delivery', 'worker-turn')['recipient'], 'root')

    def test_retry_id_preserves_original_input(self):
        self.call('report', 'turn-1', 'worker', 'first')
        conflict = self.call('report', 'turn-1', 'worker', 'different', success=False)
        self.assertIn('message-id-conflict', conflict.stderr)
        [original] = self.owed_messages('root')
        self.assertEqual((original['id'], original['body']), ('turn-1', 'first'))
        self.call('as', 'worker', 'read', 'turn-1')
        self.assertEqual(self.owed_messages('root'), [original])
        self.assertEqual(self.read_count('turn-1', 'worker'), 0)
        [read] = self.call('inbox', 'root')
        self.assertEqual((read['id'], read['body']), ('turn-1', 'first'))
        self.assertEqual(self.read_count('turn-1', 'root'), 1)
        self.assertEqual(self.call('inbox', 'root', '--index'), [])

    def test_route_observation_preserves_requested_route_and_workspace(self):
        self.call('bind', 'worker', 'real-session', 'observed-harness', 'observed-model', 'low')
        player = self.player('worker')
        self.assertEqual(player['harness'], 'requested-harness')
        self.assertEqual(player['model'], 'requested-model')
        self.assertEqual(player['effort'], 'high')
        self.assertEqual(player['observedHarness'], 'observed-harness')
        self.assertEqual(player['observedModel'], 'observed-model')
        self.assertEqual(player['native'], 'real-session')
        workspace = pathlib.Path(player['workspace'])
        expected = self.checkouts / 'worker'
        self.assertTrue(workspace.samefile(expected), f'Expected checkout {expected}, got {workspace}')
        head = subprocess.run(['git', '-C', str(workspace), 'rev-parse', 'HEAD'],
                              check=True, capture_output=True, text=True,
                              env=self.environment).stdout.strip()
        self.assertEqual(head, self.base)

    def test_failed_routing_keeps_database_usable(self):
        self.call('report', 'missing-parent', 'missing-worker', 'report', success=False)
        self.call('bind', 'missing-worker', 's', 'h', 'm', 'e', success=False)
        self.assertEqual(self.call('inbox', 'root'), [])
        self.call('report', 'good', 'worker', 'available')
        self.assertEqual(self.call('inbox', 'root')[0]['id'], 'good')

    def test_sql_text_is_data(self):
        text = "'quoted'\n\\tab\t\rJSON {\"a\":1} 🙂"
        self.call('report', "id'--", 'worker', text)
        self.assertEqual(self.call('inbox', 'root')[0]['body'], text)
        self.call('message', "m'--", 'root', 'worker', 'guidance', text)
        self.assertEqual(self.call('inbox', 'worker')[0]['body'], text)
        self.assertEqual(len(self.call('status')), 2)

    def test_status_classifies_each_session_route_and_codex_app_root(self):
        self.call('attach', 'root', 'codex', 'codex-thread', '')
        omp_endpoint = json.dumps(['/usr/bin/true'])
        self.call('attach', 'configured-omp', 'omp', 'omp-thread', omp_endpoint)
        muse_endpoint = json.dumps(['/usr/bin/true'])
        self.call('attach', 'configured-muse', 'muse', 'muse-thread', muse_endpoint)

        status = {row['id']: row for row in self.call('status')}

        self.assertEqual(status['root']['harness'], 'codex')
        self.assertEqual(status['root']['native'], 'codex-thread')
        self.assertEqual(status['root']['endpoint'], '')
        self.assertEqual(status['root']['blockedCause'], '')
        self.assertEqual(status['configured-omp']['harness'], 'omp')
        self.assertEqual(status['configured-omp']['endpoint'], omp_endpoint)
        self.assertEqual(status['configured-omp']['blockedCause'], '')
        self.assertEqual(status['configured-muse']['harness'], 'muse')
        self.assertEqual(status['configured-muse']['endpoint'], muse_endpoint)
        self.assertEqual(status['configured-muse']['blockedCause'], '')

    def test_players_lists_players_with_latest_report(self):
        self.player('other', 'root', 'omp', 'model', 'high', '/wt2', 'br2', 'base2')
        self.call('report', 'r1', 'worker', 'Task completed successfully.')

        players = self.call('players')

        reported = next(w for w in players if w['id'] == 'worker')
        self.assertEqual(reported['parent'], 'root')
        self.assertEqual(reported['latestReport'], 'Task completed successfully.')
        self.assertEqual(reported['latestReportId'], 'r1')

        idle = next(w for w in players if w['id'] == 'other')
        self.assertIsNone(idle['latestReport'])
        self.assertIsNone(idle['latestReportId'])

    def test_turns_lists_turn_history_for_a_player(self):
        self.assertEqual(self.call('turns', 'worker'), [])
        result1 = json.dumps({'type': 'result', 'result': 'first answer'})
        self.observe('turn-1', 'worker', result1)
        result2 = json.dumps({'type': 'result', 'result': 'second answer'})
        self.observe('turn-2', 'worker', result2)

        turns = self.call('turns', 'worker')

        self.assertEqual(len(turns), 2)
        self.assertEqual(turns[0]['id'], 'turn-1')
        self.assertEqual(turns[0]['player'], 'worker')
        self.assertEqual(turns[0]['eventType'], 'result')
        self.assertEqual(turns[0]['reportBody'], 'first answer')
        self.assertIsNone(turns[0]['receipt'])
        self.assertEqual(turns[1]['id'], 'turn-2')
        self.assertEqual(turns[1]['reportBody'], 'second answer')

        self.call('as', 'root', 'read', 'turn-1')
        turns_after = self.call('turns', 'worker')
        self.assertIsNone(turns_after[0]['receipt'])
        self.assertGreater(self.read_count('turn-1', 'root'), 0)
        self.assertIsNone(turns_after[1]['receipt'])

    def test_parallel_reports_have_one_durable_record_per_id(self):
        def report(i):
            return self.call('report', f'turn-{i % 4}', 'worker', f'body-{i % 4}')
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(report, range(12)))
        rows = self.call('inbox', 'root')
        self.assertEqual({r['id'] for r in rows}, {f'turn-{i}' for i in range(4)})
        self.assertEqual(len(rows), 4)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')


if __name__ == '__main__':
    unittest.main()
