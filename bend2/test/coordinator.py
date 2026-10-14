"""Exercise persistence and message delivery using separate native processes."""
import concurrent.futures
import fcntl
import json
import pathlib
import os
import queue
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'


class Coordinator(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.addCleanup(self.temp.cleanup)
        self.db = pathlib.Path(self.temp.name) / 'state.db'
        self.repo = pathlib.Path(self.temp.name) / 'repository'
        self.repo.mkdir()
        self.checkouts = pathlib.Path(self.temp.name) / 'checkouts'
        self.checkouts.mkdir()
        for argv in (['git', 'init', '-q', '-b', 'main', str(self.repo)],
                     ['git', '-C', str(self.repo), 'config', 'user.email', 'fixture@example.invalid'],
                     ['git', '-C', str(self.repo), 'config', 'user.name', 'Coordinator fixture']):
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

    def ipc_directory(self):
        runtime = os.environ.get('XDG_RUNTIME_DIR')
        candidates = ([pathlib.Path(runtime) / 'baton2'] if runtime else [])
        candidates.extend((pathlib.Path(f'/tmp/baton2-{os.geteuid()}'),
                           pathlib.Path(os.environ['HOME']) / '.local/state/baton2'))
        for path in candidates:
            try:
                path.mkdir(parents=True, exist_ok=True, mode=0o700)
                info = path.lstat()
                if path.is_symlink() or not path.is_dir() or info.st_uid != os.geteuid():
                    continue
                if info.st_mode & 0o077:
                    path.chmod(0o700)
                return path
            except OSError:
                continue
        self.fail('no per-user Baton2 IPC directory')

    def call(self, *args, success=True):
        p = subprocess.run([str(EXE), str(self.db), *args], text=True, capture_output=True)
        if success:
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)
        self.assertNotEqual(p.returncode, 0)
        return p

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
        self.assertEqual(self.call('inbox', 'root')[0]['body'], text)
        self.call('attach', 'root', 'native-test', 'resumed-session', 'new-endpoint')
        self.assertEqual(self.call('inbox', 'root')[0]['id'], 'turn-1')
        self.call('ack', 'turn-1', 'root', 'native-accepted-42')
        self.assertEqual(self.call('inbox', 'root'), [])
        retry = self.call('report', 'turn-1', 'worker', text)
        self.assertEqual(retry['receipt'], 'native-accepted-42')
        self.assertEqual(self.call('inbox', 'root'), [])

    def test_attach_reports_parented_session_conflict_and_preserves_original_state(self):
        self.call('message', 'owed-worker-task', 'root', 'worker', 'task',
                  'Keep working on the original assignment.')
        self.call('report', 'owed-worker-report', 'worker', 'Original report remains owed.')
        self.call('connect', 'worker', 'original-native', '["original-receiver"]')
        before = self.call('session', 'worker')
        worker_input = self.call('inbox', 'worker')
        parent_input = self.call('inbox', 'root')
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
                self.assertEqual(self.call('inbox', 'worker'), worker_input)
                self.assertEqual(self.call('inbox', 'root'), parent_input)
        self.call('connect', 'worker', 'updated-native', '["updated-receiver"]')
        updated = self.call('session', 'worker')
        self.assertEqual((updated['parent'], updated['harness'], updated['native'],
                          updated['endpoint']),
                         ('root', before['harness'], 'updated-native', '["updated-receiver"]'))
        self.assertEqual(self.call('inbox', 'worker'), worker_input)
        self.assertEqual(self.call('inbox', 'root'), parent_input)

    def test_guidance_and_question_route_to_the_named_session(self):
        self.call('message', 'guide-1', 'root', 'worker', 'guide', 'Continue the task.')
        self.assertEqual(self.call('inbox', 'worker')[0]['kind'], 'guide')
        self.call('message', 'ask-1', 'worker', 'root', 'ask', 'Which branch?')
        self.assertEqual(self.call('inbox', 'root')[0]['body'], 'Which branch?')
        self.call('ack', 'guide-1', 'worker', 'accepted')
        self.assertEqual(self.call('inbox', 'worker'), [])
        self.assertEqual(len(self.call('inbox', 'root')), 1)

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
        self.assertIn('turn-boundary-conflict', conflict.stderr)
        self.assertNotIn(text, conflict.stderr)
        self.assertEqual(self.call('turns', 'worker'), [])
        self.assertEqual(self.call('delivery', 'askq-1')['body'], text)

    def test_ask_file_reads_file_and_stdin_into_complete_questions(self):
        text = "Piped question with apostrophe ' and unicode λ🙂.\n" * 6000
        question = pathlib.Path(self.temp.name) / 'question.txt'
        question.write_text(text)
        self.assertEqual(self.call('ask-file', 'askq-file', 'worker', str(question))['body'], text)
        p = subprocess.run([str(EXE), str(self.db), 'ask-file', 'askq-stdin', 'worker', '-'],
                           input=text, text=True, capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)['body'], text)
        self.assertEqual(len(self.call('inbox', 'root')), 2)

    def test_delivery_uses_current_native_attachment(self):
        self.call('report', 'turn-1', 'worker', 'work available')
        self.call('attach', 'root', 'native-test', 'new-native-session', 'new-endpoint')
        delivery = self.call('delivery', 'turn-1')
        self.assertEqual(delivery['native'], 'new-native-session')
        self.assertEqual(delivery['endpoint'], 'new-endpoint')
        self.assertEqual(delivery['body'], 'work available')
        self.assertEqual(self.call('player', 'root')['native'], 'new-native-session')
        self.assertEqual(self.call('pending'), [delivery])
        self.call('ack', 'turn-1', 'root', 'accepted')
        self.assertEqual(self.call('pending'), [])
        self.assertEqual(self.call('delivery', 'turn-1')['receipt'], 'accepted')

    def test_message_index_keeps_owed_messages_and_complete_body_retrieval(self):
        body = "Retained report with apostrophe ' and unicode λ🙂.\n" * 4000
        report = pathlib.Path(self.temp.name) / 'large-report.txt'
        report.write_text(body)
        self.call('report-file', 'large-report', 'worker', str(report))
        self.call('report', 'handled-report', 'worker', 'Already handled.')
        self.call('ack', 'handled-report', 'root', '')
        self.player('stopped-worker', harness='omp')
        self.call('message', 'stopped-task', 'root', 'stopped-worker', 'task',
                  'This input remains owed after the explicit stop.')
        self.call('stop', 'stopped-worker', 'operator-stop', 'Stopped by operator.')
        self.call('report', 'later-report', 'worker', 'Later report.')
        with sqlite3.connect(self.db) as db:
            db.execute('INSERT INTO messages(id,sender,recipient,kind,body) VALUES(?,?,?,?,?)',
                       ('historical-orphan', 'worker', 'retired-recipient', 'report',
                        'Retained historical message without a session row.'))

        full = self.call('inbox', 'root')
        index = self.call('inbox', 'root', '--index')
        self.assertEqual([row['id'] for row in index], [row['id'] for row in full])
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
        self.assertEqual([row['id'] for row in orphan],
                         [row['id'] for row in self.call('inbox', 'retired-recipient')])
        self.assertEqual(orphan[0]['id'], 'historical-orphan')
        for flags in (('--index', '--pretty'), ('--pretty', '--index')):
            self.assertEqual(self.call('pending', *flags), pending)
        stopped = next(row for row in pending if row['id'] == 'stopped-task')
        self.assertEqual(stopped['executionDisposition'], 'stopped')
        self.assertEqual(stopped['stopId'], 'operator-stop')
        self.assertEqual(self.call('inbox', 'stopped-worker', '--index'), [stopped])
        self.assertEqual(self.call('delivery', 'large-report')['body'], body)
        self.assertIsNone(self.call('delivery', 'large-report')['receipt'])
        self.assertEqual(self.call('delivery', 'handled-report')['receipt'], '')
        self.assertEqual(self.call('inbox', 'root'), full)

    def test_message_index_filters_receipts_routes_and_exact_sequence_ranges(self):
        wide = 9007199254740993
        rows = [
            ('first-report', 'worker', 'root', 'report', 'First retained body.', None),
            ('handled-report', 'worker', 'root', 'report', 'Handled body.', ''),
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

        index = self.call('inbox', 'root', '--index', '--state', 'all')
        self.assertEqual([row['seq'] for row in index], sorted(row['seq'] for row in index))
        self.assertTrue(all('body' not in row for row in index))
        handled = self.call('inbox', 'root', '--index', '--state', 'acknowledged')
        self.assertEqual([row['id'] for row in handled], ['handled-report'])
        self.assertEqual(handled[0]['receipt'], '')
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
        self.assertEqual(self.call('inbox', 'root', '--pretty'), self.call('inbox', 'root'))
        self.assertEqual(self.call('delivery', 'wide-1')['body'], 'Wide sequence body 1')
        for flags in (('--after-seq', 'not-an-integer'), ('--through-seq',), ('--state', 'unknown')):
            with self.subTest(flags=flags):
                self.call('pending', '--index', *flags, success=False)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT * FROM messages ORDER BY seq').fetchall(), before)

    def test_message_index_consumes_literal_values_and_keeps_repeated_filters(self):
        rows = [
            ('literal-filter', '--state', 'root', '--pretty', 'Literal values.', None),
            ('pending-filter', 'worker', 'root', 'report', 'Pending body.', None),
            ('handled-filter', 'worker', 'root', 'report', 'Handled body.', ''),
            ('option-recipient', 'worker', '--index', 'report', 'Literal inbox ID.', None),
        ]
        with sqlite3.connect(self.db) as db:
            db.executemany('INSERT INTO messages(id,sender,recipient,kind,body,receipt) '
                           'VALUES(?,?,?,?,?,?)', rows)
            before = db.execute('SELECT * FROM messages ORDER BY seq').fetchall()
        literal = self.call('pending', '--sender', '--state', '--kind', '--pretty',
                            '--recipient', 'root', '--index')
        self.assertEqual([row['id'] for row in literal], ['literal-filter'])
        full = self.call('inbox', '--index')
        self.assertEqual([(row['id'], row['body']) for row in full],
                         [('option-recipient', 'Literal inbox ID.')])
        literal_recipient = self.call('inbox', '--index', '--recipient', '--index',
                                      '--index', '--pretty')
        self.assertEqual([row['id'] for row in literal_recipient], ['option-recipient'])
        repeated = self.call('pending', '--pretty', '--sender', 'worker', '--index',
                             '--sender', 'worker', '--kind', 'report', '--recipient', 'root',
                             '--state', 'pending', '--state', 'acknowledged', '--state', 'all',
                             '--index', '--pretty')
        self.assertEqual([row['id'] for row in repeated], ['pending-filter', 'handled-filter'])
        for option, first, second in (('--sender', 'worker', 'root'),
                                      ('--recipient', 'root', 'worker'),
                                      ('--kind', 'report', 'guidance')):
            with self.subTest(option=option):
                self.assertEqual(self.call('pending', '--index', option, first,
                                           option, second, '--state', 'all'), [])
        handled = self.call('pending', '--index', '--sender', 'worker', '--recipient', 'root',
                            '--state', 'all', '--state', 'acknowledged')
        self.assertEqual([row['id'] for row in handled], ['handled-filter'])
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT * FROM messages ORDER BY seq').fetchall(), before)

    def test_message_index_rejects_incomplete_unknown_and_surplus_options(self):
        with sqlite3.connect(self.db) as db:
            before = db.execute('SELECT * FROM messages ORDER BY seq').fetchall()
        invalid = [('--index', option) for option in
                   ('--sender', '--recipient', '--kind', '--state',
                    '--after-seq', '--through-seq')]
        invalid += [('--sender', '--index'), ('--pretty', '--kind', '--index'),
                    ('--index', 'surplus'), ('--pretty', 'surplus'),
                    ('--index', '--unknown', 'value'), ('--Index',),
                    ('--index', '--state', 'ALL'),
                    ('--index', '--state', '--index'),
                    ('--index', '--state', 'unknown', '--state', 'all')]
        for value in ('', '+', '-', '1.0', '１２', '--index'):
            invalid += [('--index', option, value) for option in
                        ('--after-seq', '--through-seq')]
        for prefix in (('pending',), ('inbox', 'root')):
            for options in invalid:
                with self.subTest(prefix=prefix, options=options):
                    self.call(*prefix, *options, success=False)
        self.call('inbox', success=False)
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
        self.assertEqual(self.call('inbox', 'root')[0]['body'], event['payload']['text'])
        with sqlite3.connect(self.db) as db:
            source = db.execute('SELECT event FROM turns WHERE id=?', ('muse-turn',)).fetchone()[0]
        self.assertEqual(json.loads(source), event)
        player = next(row for row in self.call('players') if row['id'] == 'worker')
        self.assertEqual(player['native'], 'muse-native')
        self.assertEqual(player['lastTurnId'], 'muse-turn')
        self.assertEqual(player['lastTurnEvent'], 'run.terminal.completed')
        self.assertEqual(self.call('turns', 'worker')[0]['eventType'], 'run.terminal.completed')
        self.observe('muse-turn', 'worker', json.dumps(event))
        self.assertEqual(len(self.call('inbox', 'root')), 1)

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
        self.call('ack', 'turn-1', 'root', 'native-acceptance')
        self.observe('turn-1', 'worker', raw)
        self.assertEqual(self.call('pending'), [])
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT event FROM turns WHERE id=?', ('turn-1',)).fetchone()[0], raw)
        changed = dict(result, session_id='different-session')
        rejected = self.observe('turn-1', 'worker', json.dumps(changed), success=False)
        self.assertIn('turn-boundary-conflict', rejected.stderr)
        self.assertEqual(self.call('player', 'worker')['native'], 'native-1')
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT event FROM turns WHERE id=?', ('turn-1',)).fetchone()[0], raw)

    def test_native_failure_is_reported_and_malformed_input_does_not_commit(self):
        raw = json.dumps({'type': 'result', 'is_error': True, 'errors': ['provider unavailable']})
        self.observe('failed-turn', 'worker', raw)
        self.assertEqual(self.call('inbox', 'root')[0]['body'], raw)
        self.observe('bad-input', 'worker', '{"type":"result"', success=False)
        self.assertEqual(len(self.call('inbox', 'root')), 1)

    def test_historical_reads_keep_complete_reports_before_upgrade(self):
        event = json.dumps({'type': 'result', 'result': 'Retained old report.'})
        self.observe('historical-open', 'worker', event)
        self.observe('historical-handled', 'worker', event)
        self.call('ack', 'historical-handled', 'root', 'Original coordinator receipt.')
        with sqlite3.connect(self.db) as db:
            for table in ('turn_boundaries', 'turn_outcomes', 'turn_notification_attempts',
                          'historical_turns', 'coordinator_upgrade'):
                db.execute('DROP TABLE ' + table)
        self.assertEqual(self.call('delivery', 'historical-open')['body'], 'Retained old report.')
        self.assertEqual(self.call('inbox', 'root')[0]['id'], 'historical-open')
        self.assertEqual({row['id'] for row in self.call('turns', 'worker')},
                         {'historical-open', 'historical-handled'})
        with sqlite3.connect(self.db) as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='turn_boundaries'").fetchone())
        handled = self.call('notify-turn', 'historical-handled')
        self.assertEqual(handled['receipt'], 'Original coordinator receipt.')
        self.assertEqual(handled['body'], 'Retained old report.')
        self.assertEqual(self.call('delivery', 'historical-open')['receipt'], None)
        with sqlite3.connect(self.db) as db:
            history = db.execute('SELECT report_id,worker,event,body,recipient FROM historical_turns ORDER BY report_id').fetchall()
        self.assertEqual([row[0] for row in history], ['historical-handled', 'historical-open'])

    def test_intermediate_outcome_and_notification_schema_preserves_retained_rows(self):
        event = json.dumps({'type': 'result', 'result': 'Existing complete report.'})
        self.observe('migration-report', 'worker', event)
        with sqlite3.connect(self.db) as db:
            db.execute('DROP TABLE turn_outcomes')
            db.execute('CREATE TABLE turn_outcomes (id INTEGER PRIMARY KEY AUTOINCREMENT, '
                       'report_id TEXT NOT NULL, player TEXT NOT NULL, invocation TEXT NOT NULL, '
                       'status TEXT NOT NULL, error TEXT NOT NULL, incomplete INTEGER NOT NULL, '
                       'output TEXT NOT NULL, stderr TEXT NOT NULL, UNIQUE(report_id,invocation))')
            db.execute('INSERT INTO turn_outcomes VALUES (?,?,?,?,?,?,?,?,?)',
                       (41, 'migration-report', 'worker', 'attempt#handle:2', 'exit 7',
                        'Original provider failure.', 1, 'original-output', 'original-stderr'))
            db.execute('DELETE FROM coordinator_upgrade WHERE version=3')
            db.execute('DROP TABLE turn_notification_attempts')
            db.execute('CREATE TABLE turn_notification_attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, '
                       'report_id TEXT NOT NULL REFERENCES messages(id), recipient TEXT NOT NULL, '
                       'stage TEXT NOT NULL, code INTEGER NOT NULL, cause TEXT NOT NULL)')
            db.execute('INSERT INTO turn_notification_attempts VALUES (?,?,?,?,?,?)',
                       (23, 'migration-report', 'root', 'endpoint-refused', 7,
                        'Original endpoint failure.'))
        self.call('message', 'migration-trigger', 'root', 'worker', 'guidance',
                  'Retain the earlier outcome and notification evidence.')
        with sqlite3.connect(self.db) as db:
            outcome = db.execute('SELECT id,report_id,player,invocation,status,error,incomplete,output,stderr '
                                 'FROM turn_outcomes WHERE id=41').fetchone()
            attempt = db.execute('SELECT id,report_id,recipient,stage,code,cause,route,log,host_result '
                                 'FROM turn_notification_attempts WHERE id=23').fetchone()
            versions = {row[0] for row in db.execute('SELECT version FROM coordinator_upgrade')}
        self.assertEqual(outcome, (41, 'migration-report', 'worker', 'attempt#handle:2',
                                   'exit 7', 'Original provider failure.', 1,
                                   'original-output', 'original-stderr'))
        self.assertEqual(attempt, (23, 'migration-report', 'root', 'endpoint-refused', 7,
                                   'Original endpoint failure.', '', '', ''))
        self.assertIn(2, versions)
        self.assertIn(3, versions)
        with sqlite3.connect(self.db) as db:
            db.execute('INSERT INTO turn_outcomes(report_id,player,invocation,invocation_cause,'
                       'status,error,incomplete,output,stderr) VALUES (?,?,?,?,?,?,?,?,?)',
                       ('migration-report', 'worker', 'attempt#handle:2', '', 'exit 7',
                        'Later complete physical observation.', 0, 'later-output', 'later-stderr'))
        boundary = self.call('turn-boundary', 'migration-report')
        self.assertEqual(boundary['outcomes'][0]['invocation'], 'attempt#handle:2')
        self.assertEqual(boundary['outcomes'][0]['invocationQualification'], 'unavailable')
        self.assertEqual(boundary['outcomes'][1]['error'], 'Later complete physical observation.')
        self.assertEqual(boundary['notificationAttempts'][0]['cause'], 'Original endpoint failure.')

    def test_public_terminal_refuses_another_players_retained_direct_request(self):
        self.player('other')
        with sqlite3.connect(self.db) as db:
            db.execute('INSERT INTO direct_turn_requests VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                       ('shared-direct', 'worker', 'codex', 'codex', 'model', 'high',
                        str(self.repo), 'task.txt', 'The original request.', 'output.jsonl',
                        'native-worker', 'attempt-worker'))
        event = json.dumps({'type': 'result', 'result': 'Different player result.',
                            'session_id': 'native-other'})
        refused = self.observe('shared-direct', 'other', event, success=False)
        self.assertIn('request-conflict', refused.stderr)
        with sqlite3.connect(self.db) as db:
            self.assertIsNone(db.execute('SELECT id FROM turns WHERE id=?', ('shared-direct',)).fetchone())
        self.assertEqual(self.call('inbox', 'root'), [])

    def test_exact_direct_terminal_replay_uses_its_sealed_request_after_harness_change(self):
        with sqlite3.connect(self.db) as db:
            db.execute('INSERT INTO direct_turn_requests VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                       ('replayed-direct', 'worker', 'requested-harness', 'fixture-command',
                        'requested-model', 'high', str(self.repo), 'task.txt',
                        'The original direct request.', 'output.jsonl', 'native-worker',
                        'attempt-worker'))
        event = json.dumps({'type': 'result', 'result': 'The original direct result.',
                            'session_id': 'native-worker'})
        self.observe('replayed-direct', 'worker', event)
        sealed = self.call('turn-boundary', 'replayed-direct')
        self.assertEqual(sealed['snapshot']['directRequest']['harness'], 'requested-harness')
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE sessions SET harness='omp' WHERE id='worker'")
        replayed = self.observe('replayed-direct', 'worker', event)
        self.assertEqual(replayed['reportId'], 'replayed-direct')
        self.assertEqual(self.call('turn-boundary', 'replayed-direct')['snapshot'], sealed['snapshot'])
        self.assertEqual(self.call('turn-boundary', 'replayed-direct')['event'], sealed['event'])

    def test_worker_completion_requires_its_immediate_coordinator_and_current_assignment(self):
        self.player('leaf', parent='worker', harness='omp')
        self.call('message', 'leaf-task', 'worker', 'leaf', 'task', 'Complete the assigned work.')
        self.call('ack', 'leaf-task', 'leaf', 'The task was read and handled.')
        self.assertTrue(self.call('session', 'leaf')['taskCompletion']['open'])
        retired = self.call('continue-task', 'leaf', 'leaf-native-one', success=False)
        self.assertEqual(retired.returncode, 2)
        self.assertIn('task-continuation-retired', retired.stderr)
        self.assertIn('ordinary task or guidance', retired.stderr)
        self.assertEqual(self.call('continue-task', 'leaf', 'leaf-native-one', success=False).returncode, 2)
        self.assertEqual(self.call('inbox', 'leaf'), [])
        self.assertEqual(self.call('inbox', 'worker'), [])

        self.call('message', 'leaf-ready', 'leaf', 'worker', 'completion-request',
                  'The assigned result is ready for the immediate coordinator.')
        self.call('ack', 'leaf-ready', 'worker', 'Reviewed the result.')
        self.call('message', 'wrong-coordinator', 'root', 'leaf', 'completion-confirmed', 'leaf-ready')
        self.call('ack', 'wrong-coordinator', 'leaf', 'The immediate coordinator must decide.')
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
        self.call('ack', 'leaf-confirmed', 'leaf', 'The coordinator confirmed completion.')
        self.assertEqual(self.call('continue-task', 'leaf', 'leaf-native-two', success=False).returncode, 2)

        self.call('message', 'leaf-next', 'worker', 'leaf', 'guidance', 'Complete the next work.')
        state = self.call('session', 'leaf')['taskCompletion']
        self.assertTrue(state['open'])
        self.assertFalse(state['confirmed'])
        self.assertIsNone(state['requestId'])
        self.call('stop', 'leaf', 'operator-stop', 'The operator stopped this worker.')
        self.assertEqual(self.call('continue-task', 'leaf', 'after-stop', success=False).returncode, 2)
        self.assertIsNone(self.call('delivery', 'leaf-next')['receipt'])

        self.operator()
        self.call('message', 'principal-task', 'operator', 'root', 'task', 'Continue the operator task.')
        principal = self.call('session', 'root')['taskCompletion']
        self.assertIsNone(principal['coordinator'])
        self.assertFalse(principal['open'])
        self.assertEqual(self.call('continue-task', 'root', 'principal-native', success=False).returncode, 2)

    def test_parented_assignment_authority_uses_parent_and_keeps_peer_messages_pending(self):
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
            self.call('ack', ident, 'worker', 'Parent assignment input was reviewed.')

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
        self.call('ack', 'worker-self-recovery', 'worker', 'Self recovery notice was reviewed.')
        self.call('ack', 'worker-self-assignment', 'worker', 'Unlinked self task input was reviewed.')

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
            delivery = self.call('delivery', ident)
            self.assertEqual((delivery['sender'], delivery['recipient'], delivery['kind']),
                             ('peer', 'worker', kind))
            self.assertIsNone(delivery['receipt'])

        self.call('ack', request, 'root', 'The parent reviewed the completion request.')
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
        self.assertEqual([self.call('delivery', ident)['receipt'] for ident in peer_inputs],
                         [None] * len(peer_inputs))

        self.operator()
        for kind in ('task', 'guidance', 'recovery', 'task-assignment'):
            ident = 'operator-parentless-' + kind
            self.call('message', ident, 'operator', 'root', kind,
                      'Parentless operator assignment input: ' + kind)
            state = self.call('session', 'root')['taskCompletion']
            self.assertEqual((state['assignmentId'], state['coordinator'],
                              state['requestId'], state['open']),
                             (ident, None, None, False))

    def operator(self, role=True):
        self.call('attach', 'operator', 'operator', '', '')
        if role:
            self.call('role', 'operator', 'operator')

    def test_principal_terminal_and_public_report_reach_registered_operator(self):
        self.operator()
        text = "Principal result with apostrophe ' and Unicode λ🙂.\n" * 6000
        event = {'type': 'result', 'session_id': 'principal-native', 'result': text, 'is_error': False}
        raw = json.dumps(event)
        observed = self.observe('principal-result', 'root', raw)
        self.assertEqual(observed['reportId'], 'principal-result')
        self.assertEqual(self.call('turns', 'root')[0]['reportBody'], text)
        delivered = self.call('delivery', 'principal-result')
        self.assertEqual((delivered['sender'], delivered['recipient'], delivered['kind'], delivered['body']),
                         ('root', 'operator', 'report', text))
        self.assertIsNone(delivered['receipt'])
        self.assertEqual(self.call('inbox', 'operator')[0]['body'], text)
        self.call('ack', 'principal-result', 'operator', 'operator-reviewed')
        self.observe('principal-result', 'root', raw)
        self.assertEqual(self.call('inbox', 'operator'), [])
        self.assertEqual(self.call('delivery', 'principal-result')['receipt'], 'operator-reviewed')
        changed = dict(event, result=text + 'changed')
        self.observe('principal-result', 'root', json.dumps(changed), success=False)
        self.assertEqual(self.call('turns', 'root')[0]['reportBody'], text)
        manual = self.call('report', 'principal-manual', 'root', 'Reviewed report.')
        self.assertEqual((manual['recipient'], manual['body']), ('operator', 'Reviewed report.'))
        self.assertIsNone(self.call('session', 'root')['parent'])

    def test_subordinate_reports_keep_immediate_parent_with_registered_operator(self):
        self.operator()
        for role in ('player', 'associate-conductor'):
            with self.subTest(role=role):
                self.call('role', 'worker', role)
                ident = 'subordinate-' + role
                event = {'type': 'result', 'result': 'Subordinate full result λ.', 'is_error': False}
                self.observe(ident, 'worker', json.dumps(event))
                self.assertEqual(self.call('delivery', ident)['recipient'], 'root')
                self.assertEqual(self.call('delivery', ident)['body'], event['result'])
        self.assertEqual(self.call('inbox', 'operator'), [])

    def test_parentless_player_retains_an_unrouted_boundary(self):
        self.operator()
        self.call('attach', 'bare', 'codex', '', '')
        event = {'type': 'result', 'session_id': 'bare-native', 'result': 'Bare result.', 'is_error': False}
        self.assertEqual(self.observe('bare-result', 'bare', json.dumps(event))['reportId'], 'bare-result')
        self.assertEqual(self.call('session', 'bare')['native'], 'bare-native')
        boundary = self.call('turn-boundary', 'bare-result')
        self.assertIsNone(boundary['snapshot']['recipient'])
        self.assertEqual(boundary['snapshot']['routeStatus'], 'missing-recipient')
        self.assertEqual(boundary['event'], event)
        self.assertEqual(self.call('inbox', 'bare'), [])
        self.assertFalse(any(row['id'] == 'bare-result' for row in self.call('pending')))
        self.assertIn('turn-boundary-conflict', self.call('ack', 'bare-result', 'bare', 'not handled', success=False).stderr)
        self.assertEqual(self.call('notify-turn', 'bare-result', success=False).returncode, 2)
        self.assertEqual(self.call('turn-boundary', 'bare-result')['notificationAttempts'][-1]['stage'],
                         'missing-recipient:refused')
        self.assertEqual(self.call('inbox', 'operator'), [])
        self.call('report', 'bare-manual', 'bare', 'No upstream recipient.', success=False)
        self.assertEqual(self.call('inbox', 'operator'), [])

    def test_principal_unrouted_boundary_keeps_its_original_route_state(self):
        event = json.dumps({'type': 'result', 'result': 'Principal result.', 'is_error': False})
        self.assertEqual(self.observe('without-operator', 'root', event)['reportId'], 'without-operator')
        self.operator(role=False)
        self.assertEqual(self.observe('without-operator-role', 'root', event)['reportId'], 'without-operator-role')
        sealed = self.call('turn-boundary', 'without-operator')
        self.assertEqual(sealed['snapshot']['routeStatus'], 'missing-recipient')
        self.assertEqual(self.call('inbox', 'operator'), [])
        self.call('role', 'operator', 'operator')
        self.assertEqual(self.observe('without-operator', 'root', event)['reportId'], 'without-operator')
        self.assertEqual(self.call('turn-boundary', 'without-operator')['snapshot'], sealed['snapshot'])
        self.assertEqual(self.observe('with-operator-role', 'root', event)['reportId'], 'with-operator-role')
        self.assertEqual(self.call('delivery', 'with-operator-role')['recipient'], 'operator')

    def test_empty_parent_identity_keeps_priority_over_operator(self):
        self.operator()
        self.call('attach', '', 'native-test', '', '')
        self.call('role', '', 'principal-conductor')
        self.player('empty-child', parent='')
        event = json.dumps({'type': 'result', 'result': 'Result for empty parent λ.', 'is_error': False})
        self.observe('empty-parent-result', 'empty-child', event)
        self.assertEqual(self.call('delivery', 'empty-parent-result')['recipient'], '')
        self.assertEqual(self.call('inbox', '')[0]['body'], 'Result for empty parent λ.')
        self.assertEqual(self.call('inbox', 'operator'), [])

    def test_stopped_principal_handoff_retains_child_input_and_notifies_operator(self):
        self.operator()
        self.call('attach', 'stopped-principal', 'codex', 'principal-native', '')
        self.call('role', 'stopped-principal', 'principal-conductor')
        self.player('stopped-child', parent='stopped-principal')
        stopped = self.call('stop', 'stopped-principal', 'stop-principal', 'Review ended.')
        self.assertIsNone(stopped['requestedSignal'])
        self.call('report', 'child-retained-report', 'stopped-child', 'Full child result λ.', success=False)
        original = self.call('delivery', 'child-retained-report')
        self.assertEqual((original['recipient'], original['body'], original['receipt']),
                         ('stopped-principal', 'Full child result λ.', None))
        notice = self.call('inbox', 'operator')[0]
        self.assertEqual((notice['sender'], notice['recipient'], notice['kind']),
                         ('stopped-principal', 'operator', 'report'))
        body = json.loads(notice['body'])
        self.assertEqual((body['originalMessage'], body['originalBody'], body['originalSender']),
                         ('child-retained-report', 'Full child result λ.', 'stopped-child'))
        self.assertEqual(self.call('delivery', notice['id'])['receipt'], None)

    def test_two_stopped_ancestors_retain_a_bound_notification_refusal(self):
        self.operator()
        self.player('principal', parent='root')
        self.call('role', 'principal', 'associate-conductor')
        self.player('child', parent='principal')
        self.call('stop', 'principal', 'stop-associate', 'Preserve its owed work.')
        self.call('stop', 'root', 'stop-root', 'Preserve the root decision.')
        event = json.dumps({'type': 'result', 'result': 'The child result is retained.', 'is_error': False})
        self.observe('child-boundary', 'child', event, success=False)
        refused = self.call('notify-turn', 'child-boundary', success=False)
        self.assertIn('Stopped-parent notification is blocked', refused.stderr)
        boundary = self.call('turn-boundary', 'child-boundary')
        self.assertEqual(boundary['snapshot']['recipient'], 'principal')
        self.assertIsNone(boundary['receipt'])
        self.assertEqual(boundary['notificationAttempts'][-1]['stage'], 'blocked-stopped-ancestor')
        cause = boundary['notificationAttempts'][-1]['cause']
        self.assertIn('stop-associate', cause)
        self.assertIn('stop-root', cause)
        self.assertIn('operator', cause)
        self.assertEqual(self.call('delivery', 'child-boundary')['receipt'], None)

    def test_equal_report_text_from_a_different_native_keeps_the_first_boundary(self):
        first = json.dumps({'type': 'result', 'session_id': 'native-A',
                            'result': 'Equal authored result.', 'is_error': False})
        second = json.dumps({'type': 'result', 'session_id': 'native-B',
                             'result': 'Equal authored result.', 'is_error': False})
        self.observe('bound-report', 'worker', first)
        sealed = self.call('turn-boundary', 'bound-report')
        self.assertEqual(sealed['snapshot']['native'], 'native-A')
        conflict = self.observe('bound-report', 'worker', second, success=False)
        self.assertIn('turn-boundary-conflict', conflict.stderr + conflict.stdout)
        retained = self.call('turn-boundary', 'bound-report')
        self.assertEqual(retained['snapshot'], sealed['snapshot'])
        self.assertEqual(retained['event'], sealed['event'])
        self.assertIsNone(retained['receipt'])

    def test_handled_report_replay_uses_its_original_receipt_after_route_loss(self):
        event = json.dumps({'type': 'result', 'result': 'Reviewed result.', 'is_error': False})
        self.observe('handled-report', 'worker', event)
        self.call('ack', 'handled-report', 'root', 'root-reviewed')
        self.call('connect', 'root', '', '')
        replayed = self.call('notify-turn', 'handled-report')
        self.assertEqual(replayed['receipt'], 'root-reviewed')
        self.assertEqual(replayed['notificationAttempts'][-1]['stage'], 'recipient-handled')
        self.assertEqual(replayed['snapshot']['recipient'], 'root')

    def test_principal_report_keeps_its_sealed_operator_recipient_after_role_change(self):
        self.operator()
        event = json.dumps({'type': 'result', 'result': 'Principal result.', 'is_error': False})
        self.observe('principal-bound-report', 'root', event)
        self.assertEqual(self.call('turn-boundary', 'principal-bound-report')['snapshot']['recipient'], 'operator')
        self.call('connect', 'operator', '', '["/usr/bin/true"]')
        self.call('role', 'operator', 'player')
        notified = self.call('notify-turn', 'principal-bound-report')
        self.assertEqual(notified['snapshot']['recipient'], 'operator')
        self.assertEqual(notified['notificationAttempts'][-1]['stage'], 'delivery-returned')
        launched = [attempt for attempt in notified['notificationAttempts']
                    if attempt['stage'] == 'endpoint-returned']
        self.assertEqual(len(launched), 1)
        self.assertTrue(launched[0]['route'])
        self.assertTrue(launched[0]['logPath'].endswith('.log'))
        self.assertEqual(launched[0]['hostResult'], 'returned')
        self.assertIsNone(notified['receipt'])

    def test_authored_operation_evidence_is_captured_without_claiming_its_result(self):
        operation = {'owner': 'remote-build-owner', 'handle': 'ssh-session-17',
                     'gate': 'fullcheck', 'result': 'unknown', 'output': '/retained/build.log'}
        event = json.dumps({'type': 'result', 'result': 'Build remains owned and active.',
                            'ownedOperation': operation, 'is_error': False})
        self.observe('held-operation-report', 'worker', event)
        boundary = self.call('turn-boundary', 'held-operation-report')
        self.assertEqual(boundary['snapshot']['authoredOperation'], operation)
        self.assertEqual(boundary['body'], 'Build remains owned and active.')
        self.assertIsNone(boundary['receipt'])

    def test_spawned_codex_failure_retains_the_original_attempt(self):
        from receive import install_public_queue_codex
        calls = install_public_queue_codex(self, self.temp.name, fail_after_steer=True)
        self.call('attach', 'root', 'codex', 'root-native', '')
        event = json.dumps({'type': 'result', 'result': 'One retained result.', 'is_error': False})
        self.observe('retry-report', 'worker', event, success=False)
        first = self.call('notify-turn', 'retry-report', success=False)
        self.assertTrue(first.stderr.strip())
        sealed = self.call('turn-boundary', 'retry-report')
        self.assertEqual(sealed['notificationAttempts'][-1]['stage'], 'delivery-returned:refused')
        selected = [attempt for attempt in sealed['notificationAttempts']
                    if attempt['stage'] == 'endpoint-started']
        self.assertTrue(selected)
        self.assertIn('codex-inbox:root:root-native:', selected[-1]['route'])
        self.assertEqual(selected[-1]['hostResult'], 'codex-inbox-poststart')
        first = [json.loads(line) for line in calls.read_text().splitlines() if line]
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]['method'], 'turn/steer')
        self.observe('other-report', 'worker', json.dumps({'type': 'result', 'result': 'Separate result.'}), success=False)
        self.call('notify-turn', 'other-report', success=False)
        install_public_queue_codex(self, self.temp.name)
        self.call('notify-turn', 'retry-report', success=False)
        replayed = self.call('turn-boundary', 'retry-report')
        self.assertEqual(replayed['snapshot'], sealed['snapshot'])
        self.assertEqual(replayed['event'], sealed['event'])
        self.assertIsNone(replayed['receipt'])
        self.assertEqual(replayed['notificationAttempts'][-1]['stage'], 'delivery-returned:refused')
        self.assertEqual([attempt['route'] for attempt in replayed['notificationAttempts']
                          if attempt['stage'] == 'endpoint-started'],
                         [selected[-1]['route']])
        self.assertEqual([json.loads(line) for line in calls.read_text().splitlines() if line], first)

    def test_proven_prestart_codex_refusal_can_retry_the_same_report(self):
        from receive import install_public_queue_codex
        previous = os.environ.get('PATH', '')
        self.addCleanup(os.environ.__setitem__, 'PATH', previous)
        os.environ['PATH'] = self.temp.name
        self.call('attach', 'root', 'codex', 'root-native', '')
        event = json.dumps({'type': 'result', 'result': 'One retained result.', 'is_error': False})
        self.observe('prestart-report', 'worker', event, success=False)
        sealed = self.call('turn-boundary', 'prestart-report')
        selected = [attempt for attempt in sealed['notificationAttempts']
                    if attempt['stage'] == 'endpoint-refused']
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]['hostResult'], 'codex-inbox-prestart')
        self.assertIsNone(sealed['receipt'])
        calls = install_public_queue_codex(self, self.temp.name)
        os.environ['PATH'] = self.temp.name + os.pathsep + previous
        self.call('notify-turn', 'prestart-report')
        replayed = self.call('turn-boundary', 'prestart-report')
        self.assertEqual(replayed['snapshot'], sealed['snapshot'])
        self.assertEqual(replayed['event'], sealed['event'])
        self.assertIsNone(replayed['receipt'])
        self.assertEqual(replayed['notificationAttempts'][-1]['stage'], 'delivery-returned')
        self.assertIn('prestart-report', calls.read_text())

    def test_unclassified_codex_refusal_keeps_its_original_claim(self):
        from receive import install_public_queue_codex
        previous = os.environ.get('PATH', '')
        self.addCleanup(os.environ.__setitem__, 'PATH', previous)
        os.environ['PATH'] = self.temp.name
        self.call('attach', 'root', 'codex', 'root-native', '')
        event = json.dumps({'type': 'result', 'result': 'Retained legacy result.'})
        self.observe('legacy-refusal', 'worker', event, success=False)
        original = self.call('queue-attempt', 'legacy-refusal')
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE turn_notification_attempts SET host_result='' "
                       "WHERE report_id='legacy-refusal' AND route LIKE 'codex-inbox:%'")
        calls = install_public_queue_codex(self, self.temp.name)
        os.environ['PATH'] = self.temp.name + os.pathsep + previous
        self.call('notify-turn', 'legacy-refusal', success=False)
        retained = self.call('queue-attempt', 'legacy-refusal')
        self.assertEqual(retained['claim']['token'], original['claim']['token'])
        self.assertEqual(retained['message']['body'], original['message']['body'])
        self.assertEqual(len([row for row in retained['attempts']
                              if (row['route'] or '').startswith('codex-inbox:')]), 1)
        self.assertFalse(calls.exists())

    def test_missing_codex_attempt_rows_do_not_authorize_retry(self):
        from receive import install_public_queue_codex
        previous = os.environ.get('PATH', '')
        self.addCleanup(os.environ.__setitem__, 'PATH', previous)
        os.environ['PATH'] = self.temp.name
        self.call('attach', 'root', 'codex', 'root-native', '')
        self.observe('claim-without-attempt', 'worker',
                     json.dumps({'type': 'result', 'result': 'Retain unknown admission.'}),
                     success=False)
        with sqlite3.connect(self.db) as db:
            db.execute("DELETE FROM turn_notification_attempts WHERE report_id='claim-without-attempt'")
        calls = install_public_queue_codex(self, self.temp.name)
        os.environ['PATH'] = self.temp.name + os.pathsep + previous
        self.call('notify-turn', 'claim-without-attempt', success=False)
        retained = self.call('queue-attempt', 'claim-without-attempt')
        self.assertEqual(retained['claim']['status'], 'selected')
        self.assertEqual(retained['claim']['sourceMessage'], 'claim-without-attempt')
        self.assertEqual(retained['attempts'], [])
        self.assertFalse(calls.exists())

    def test_generic_endpoint_log_failure_keeps_host_result_and_fences_replay(self):
        self.call('connect', 'root', 'root-native', '["/usr/bin/true"]')
        pathlib.Path(str(self.db) + '.notification-1.log').mkdir()
        event = json.dumps({'type': 'result', 'result': 'Generic endpoint result.'})
        self.observe('generic-log-failure', 'worker', event, success=False)
        boundary = self.call('turn-boundary', 'generic-log-failure')
        attempts = [row for row in boundary['notificationAttempts'] if row['route']]
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]['hostResult'], 'returned')
        self.assertEqual(attempts[0]['stage'], 'endpoint-started')
        self.observe('generic-log-failure', 'worker', event, success=False)
        replay = self.call('turn-boundary', 'generic-log-failure')
        replay_attempts = [row for row in replay['notificationAttempts'] if row['route']]
        self.assertEqual(len(replay_attempts), 1)
        self.assertEqual(replay_attempts[0]['hostResult'], 'returned')

    def test_historical_generic_report_replay_stops_after_host_attempt(self):
        self.call('connect', 'root', 'root-native', '["/usr/bin/true"]')
        body = 'Historical report has a retained endpoint attempt.'
        self.call('message', 'generic-historical-report', 'worker', 'root', 'report', body)
        with sqlite3.connect(self.db) as db:
            before = db.execute("SELECT count(*) FROM turn_notification_attempts "
                                "WHERE report_id='generic-historical-report' AND route<>''").fetchone()[0]
        self.assertEqual(before, 1)
        self.call('message', 'generic-historical-report', 'worker', 'root', 'report', body,
                  success=False)
        with sqlite3.connect(self.db) as db:
            after = db.execute("SELECT count(*) FROM turn_notification_attempts "
                               "WHERE report_id='generic-historical-report' AND route<>''").fetchone()[0]
        self.assertEqual(after, 1)

    def test_generic_attempt_zero_change_error_retains_host_and_log_context(self):
        self.call('connect', 'root', 'root-native', '["/usr/bin/true"]')
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TRIGGER retain_generic_attempt BEFORE UPDATE ON "
                       "turn_notification_attempts WHEN OLD.route<>'' "
                       "BEGIN SELECT RAISE(IGNORE); END")
        result = self.observe('generic-zero-change', 'worker',
                              json.dumps({'type': 'result', 'result': 'Host returned.'}),
                              success=False)
        response = result.stderr + result.stdout
        log = str(self.db) + '.notification-1.log'
        self.assertIn('Selected endpoint disposition: returned', response)
        self.assertIn(log, response)
        self.assertTrue(pathlib.Path(log).is_file())
        boundary = self.call('turn-boundary', 'generic-zero-change')
        selected = [row for row in boundary['notificationAttempts'] if row['route']]
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]['stage'], 'endpoint-started')
        self.assertIsNone(selected[0]['hostResult'])

    def test_generic_attempt_persistence_error_retains_host_and_log_context(self):
        self.call('connect', 'root', 'root-native', '["/usr/bin/true"]')
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TRIGGER refuse_generic_attempt_update BEFORE UPDATE ON "
                       "turn_notification_attempts WHEN OLD.route<>'' "
                       "BEGIN SELECT RAISE(ABORT,'generic-attempt-persistence-refused'); END")
        result = self.observe('generic-persistence-failure', 'worker',
                              json.dumps({'type': 'result', 'result': 'Host returned.'}),
                              success=False)
        response = result.stderr + result.stdout
        self.assertIn('generic-attempt-persistence-refused', response)
        self.assertIn('Selected endpoint disposition: returned', response)
        self.assertIn('.notification-1.log', response)

    def test_inspection_replay_returns_first_report_after_attempt_facts_change(self):
        from receive import install_public_queue_codex
        install_public_queue_codex(self, self.temp.name)
        self.operator()
        self.call('attach', 'root', 'codex', 'root-native', '')
        source_body = 'Original inspected report.'
        self.observe('changed-inspection', 'worker',
                     json.dumps({'type': 'result', 'result': source_body}),
                     success=False)
        selected = self.call('queue-attempt', 'changed-inspection')
        token = selected['claim']['token']
        first = self.call('queue-transfer', 'changed-inspection', token)
        self.assertEqual(first['recipient'], 'operator')
        original_recipient = first['recipient']
        self.call('ack', first['id'], original_recipient, 'First inspection received.')
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE turn_notification_attempts SET cause='Later retained host detail' "
                       "WHERE report_id='changed-inspection' AND route LIKE 'codex-inbox:%'")
            db.execute("UPDATE messages SET recipient='worker' WHERE id=?", (first['id'],))
        wrong_recipient = self.call('queue-transfer', 'changed-inspection', token, success=False)
        self.assertIn('queue-transfer-refused', wrong_recipient.stderr)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE messages SET recipient=? WHERE id=?", (original_recipient, first['id']))
            db.execute("UPDATE messages SET body='Replaced inspection source body.' "
                       "WHERE id='changed-inspection'")
        wrong_source = self.call('queue-transfer', 'changed-inspection', token, success=False)
        self.assertIn('queue-transfer-refused', wrong_source.stderr)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE messages SET body=? WHERE id='changed-inspection'", (source_body,))
        replay = self.call('queue-transfer', 'changed-inspection', token)
        self.assertEqual(replay['id'], first['id'])
        self.assertEqual(replay['body'], first['body'])
        self.assertEqual(replay['receipt'], 'First inspection received.')
        self.assertEqual(replay['inspectionReplay'],
                         'retained-original-current-facts-changed')

    def test_malformed_observation_keeps_raw_frame_and_invalid_classification(self):
        result = self.observe('malformed-observation', 'worker', '{broken', success=False)
        response = result.stderr + result.stdout
        self.assertNotIn('NOT NULL', response)
        self.assertIn('invalid-frame', response)
        self.assertIn('{broken', response)

    def test_queue_attempt_reads_when_both_optional_tables_are_absent(self):
        self.call('message', 'absent-attempt-tables', 'root', 'worker', 'task',
                  'The original input remains readable.')
        with sqlite3.connect(self.db) as db:
            db.execute('DROP TABLE codex_inbox_wakes')
            db.execute('DROP TABLE turn_notification_attempts')
        inspected = self.call('queue-attempt', 'absent-attempt-tables')
        self.assertEqual(inspected['message']['body'], 'The original input remains readable.')
        self.assertEqual(inspected['claim']['status'], 'unrecorded')
        self.assertEqual(inspected['attempts'], [])

    def test_uncertain_codex_attempt_record_refuses_replay_without_a_second_admission(self):
        from receive import install_public_queue_codex
        calls = install_public_queue_codex(self, self.temp.name)
        self.call('attach', 'root', 'codex', 'root-native', '')
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TRIGGER refuse_codex_attempt_update BEFORE UPDATE ON "
                       "turn_notification_attempts WHEN OLD.route LIKE 'codex-inbox:%' "
                       "BEGIN SELECT RAISE(FAIL,'fixture-attempt-update-refused'); END")
        event = json.dumps({'type': 'result', 'result': 'A retained result with uncertain admission.'})
        failed = self.observe('uncertain-codex-report', 'worker', event, success=False)
        self.assertIn('fixture-attempt-update-refused', failed.stderr + failed.stdout)
        first = [json.loads(line) for line in calls.read_text().splitlines() if line]
        self.assertEqual(len(first), 1)
        boundary = self.call('turn-boundary', 'uncertain-codex-report')
        attempted = [row for row in boundary['notificationAttempts']
                     if (row['route'] or '').startswith('codex-inbox:')]
        self.assertEqual(attempted[-1]['stage'], 'endpoint-started')
        self.assertIsNone(boundary['receipt'])
        inspected = self.call('queue-attempt', 'uncertain-codex-report')
        self.assertEqual(inspected['message']['body'], 'A retained result with uncertain admission.')
        self.assertEqual(inspected['claim']['sourceMessage'], 'uncertain-codex-report')
        self.assertEqual(inspected['claim']['native'], 'root-native')
        self.assertEqual(inspected['attempts'][-1]['stage'], 'endpoint-started')
        self.assertEqual(inspected['attempts'][-1]['route'], attempted[-1]['route'])
        refused = self.call('notify-turn', 'uncertain-codex-report', success=False)
        self.assertIn('fixture-attempt-update-refused', refused.stderr + refused.stdout)
        self.assertEqual(len([line for line in calls.read_text().splitlines() if line]), 1)
        self.assertEqual(self.call('turn-boundary', 'uncertain-codex-report')['event'], boundary['event'])

        # Simulate a route change after the host effect while the old attempt remains uncertain.
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE sessions SET native='replacement-native' WHERE id='root'")
        changed = self.call('notify-turn', 'uncertain-codex-report', success=False)
        self.assertIn('retains wake claim', changed.stderr + changed.stdout)
        selected = self.call('queue-attempt', 'uncertain-codex-report')
        self.assertEqual(selected['claim']['native'], 'root-native')
        self.assertEqual(selected['claim']['token'], inspected['claim']['token'])
        self.assertTrue(any(row['route'] == attempted[-1]['route'] and
                            row['stage'] == 'endpoint-started'
                            for row in selected['attempts']))
        self.assertIsNone(self.call('delivery', 'uncertain-codex-report')['receipt'])
        self.assertEqual(len([line for line in calls.read_text().splitlines() if line]), 1)

        no_owner = self.call('queue-transfer', 'uncertain-codex-report',
                             inspected['claim']['token'], success=False)
        self.assertIn('queue-transfer-refused', no_owner.stderr)
        self.operator()
        transferred = self.call('queue-transfer', 'uncertain-codex-report',
                                inspected['claim']['token'])
        self.assertEqual((transferred['sender'], transferred['recipient'], transferred['kind']),
                         ('root', 'operator', 'report'))
        inspection = json.loads(transferred['body'])
        self.assertEqual(inspection['type'], 'codex-admission-inspection')
        self.assertEqual(inspection['selected']['message']['body'],
                         'A retained result with uncertain admission.')
        self.assertEqual(inspection['selected']['claim']['native'], 'root-native')
        self.assertEqual(inspection['selected']['claim']['token'], inspected['claim']['token'])
        self.assertEqual(self.call('inbox', 'operator')[0]['id'], transferred['id'])
        self.assertEqual(self.call('queue-transfer', 'uncertain-codex-report',
                                   inspected['claim']['token'])['id'], transferred['id'])
        self.call('ack', transferred['id'], 'operator', 'Inspection received; host effect is unresolved.')
        self.assertEqual(self.call('delivery', transferred['id'])['receipt'],
                         'Inspection received; host effect is unresolved.')
        refused_transfer = self.call('queue-transfer', 'uncertain-codex-report',
                                     'different-token', success=False)
        self.assertIn('queue-transfer-refused', refused_transfer.stderr)
        self.assertIsNone(self.call('delivery', 'uncertain-codex-report')['receipt'])
        self.assertEqual(len([line for line in calls.read_text().splitlines() if line]), 1)

    def test_one_codex_admission_covers_later_messages_in_the_same_unhandled_inbox(self):
        from receive import install_public_queue_codex
        calls = install_public_queue_codex(self, self.temp.name)
        self.call('attach', 'root', 'codex', 'root-native', '')
        self.observe('first-inbox-report', 'worker',
                     json.dumps({'type': 'result', 'result': 'First complete report.'}))
        first = self.call('turn-boundary', 'first-inbox-report')
        self.assertIsNone(first['receipt'])
        self.assertEqual(len([line for line in calls.read_text().splitlines() if line]), 1)
        self.observe('second-inbox-report', 'worker',
                     json.dumps({'type': 'result', 'result': 'Second complete report.'}))
        second = self.call('turn-boundary', 'second-inbox-report')
        self.assertIsNone(second['receipt'])
        self.assertEqual(len([line for line in calls.read_text().splitlines() if line]), 1)
        inspected = self.call('queue-attempt', 'second-inbox-report')
        self.assertEqual(inspected['message']['body'], 'Second complete report.')
        self.assertEqual(inspected['claim']['sourceMessage'], 'first-inbox-report')
        self.assertEqual(inspected['claim']['sourceBody'], 'First complete report.')
        self.assertEqual(len([row for row in inspected['attempts']
                              if row['stage'] == 'endpoint-returned']), 1)
        self.call('ack', 'first-inbox-report', 'root', 'First report reviewed.')
        remaining = self.call('queue-attempt', 'second-inbox-report')
        self.assertEqual(remaining['claim']['sourceMessage'], 'first-inbox-report')
        self.assertIsNone(remaining['message']['receipt'])
        self.assertEqual(len([row for row in remaining['attempts']
                              if row['stage'] == 'endpoint-returned']), 1)
        self.assertEqual(self.call('delivery', 'first-inbox-report')['body'], 'First complete report.')
        self.assertEqual(self.call('delivery', 'second-inbox-report')['body'], 'Second complete report.')

    def test_queue_attempt_read_preserves_a_message_before_any_codex_claim(self):
        text = 'Original owed input with Unicode λ🙂.\n' * 20
        self.call('message', 'unclaimed-input', 'root', 'worker', 'task', text)
        inspected = self.call('queue-attempt', 'unclaimed-input')
        self.assertEqual(inspected['message']['body'], text)
        self.assertEqual(inspected['claim']['status'], 'unrecorded')
        self.assertEqual(inspected['attempts'], [])
        self.assertIsNone(self.call('delivery', 'unclaimed-input')['receipt'])

    def test_occupied_stopped_handoff_id_cannot_suppress_the_original_report(self):
        self.operator()
        self.player('associate', parent='root', harness='codex')
        self.call('role', 'associate', 'associate-conductor')
        self.player('child', parent='associate')
        self.call('stop', 'associate', 'associate-stop', 'Preserve the child result.')
        report_id = 'occupied-child-report'
        occupied_id = 'stopped-input:' + report_id.encode().hex()
        self.call('message', occupied_id, 'associate', 'root', 'report', 'Unrelated retained message.')
        self.observe(report_id, 'child', json.dumps({'type': 'result', 'result': 'Actual child result.'}), success=False)
        refused = self.call('notify-turn', report_id, success=False)
        self.assertIn('Stopped handoff ID conflicts', refused.stderr)
        boundary = self.call('turn-boundary', report_id)
        self.assertEqual(boundary['notificationAttempts'][-1]['stage'], 'handoff-id-conflict')
        self.assertIsNone(boundary['receipt'])
        self.assertEqual(self.call('delivery', occupied_id)['body'], 'Unrelated retained message.')

    def test_structured_wrong_upstream_handoff_cannot_suppress_the_report(self):
        self.operator()
        self.player('associate', parent='root')
        self.call('role', 'associate', 'associate-conductor')
        self.player('child', parent='associate')
        report_id = 'structured-child-report'
        occupied_id = 'stopped-input:' + report_id.encode().hex()
        report_body = 'The original child result.'
        document = {'type': 'stopped-recipient-input', 'recipient': 'associate',
                    'upstream': 'child', 'stopId': 'associate-stop',
                    'originalMessage': report_id, 'originalSender': 'child',
                    'originalKind': 'report', 'originalBody': report_body,
                    'retainedWorkSession': 'child'}
        self.call('message', occupied_id, 'associate', 'child', 'report', json.dumps(document))
        self.call('ack', occupied_id, 'child', 'The child handled the unrelated row.')
        self.call('stop', 'associate', 'associate-stop', 'Retain the actual child report.')
        self.observe(report_id, 'child', json.dumps({'type': 'result', 'result': report_body}), success=False)
        refused = self.call('notify-turn', report_id, success=False)
        self.assertIn('Stopped handoff ID conflicts', refused.stderr)
        boundary = self.call('turn-boundary', report_id)
        self.assertEqual(boundary['snapshot']['recipient'], 'associate')
        self.assertIsNone(boundary['receipt'])
        self.assertEqual(boundary['notificationAttempts'][-1]['stage'], 'handoff-id-conflict')

    def test_handled_historical_handoff_uses_the_retained_stop_report_route(self):
        self.player('associate', parent='root', harness='codex')
        self.player('child', parent='associate')
        report_id = 'historical-child-report'
        body = 'The original child report remains complete.'
        stopped_id = 'stopped-input:' + report_id.encode().hex()
        old_handoff = {'type': 'stopped-recipient-input', 'recipient': 'associate',
                       'stopId': 'historical-stop', 'originalMessage': report_id,
                       'originalSender': 'child', 'originalKind': 'report',
                       'originalBody': body, 'retainedWorkSession': 'child'}
        self.call('message', stopped_id, 'associate', 'root', 'report', json.dumps(old_handoff))
        self.call('ack', stopped_id, 'root', 'The original coordinator handled the stop handoff.')
        stop_report = {'type': 'session-stopped', 'stopId': 'historical-stop'}
        self.call('message', 'historical-stop-report', 'associate', 'root', 'report',
                  json.dumps(stop_report))
        self.call('stop', 'associate', 'historical-stop', 'Preserve the child report.')
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE session_stops SET report_id='historical-stop-report' "
                       "WHERE session='associate' AND id='historical-stop'")
            db.execute("DELETE FROM session_stop_routes WHERE session='associate' "
                       "AND stop_id='historical-stop'")
        event = json.dumps({'type': 'result', 'result': body})
        self.observe(report_id, 'child', event)
        boundary = self.call('turn-boundary', report_id)
        self.assertEqual(boundary['snapshot']['recipient'], 'associate')
        self.assertIsNone(boundary['receipt'])
        self.assertEqual(self.call('delivery', stopped_id)['receipt'],
                         'The original coordinator handled the stop handoff.')
        self.assertEqual(self.call('turn-boundary', report_id)['event'], boundary['event'])

    def test_invalid_public_observation_preserves_session_and_report_state(self):
        before = self.call('session', 'worker')
        refused = self.observe('invalid-frame', 'worker', '{"type":', success=False)
        self.assertIn('turn-boundary-conflict', refused.stderr + refused.stdout)
        self.assertEqual(self.call('session', 'worker'), before)
        self.assertEqual(self.call('turns', 'worker'), [])

    def test_refusal_releases_earlier_session_lock_after_later_acquisition_failure(self):
        first = 'unsupported-first'
        second = 'unsupported-second'
        self.player(first, harness='muse')
        self.player(second, harness='claude-code')
        self.call('message', 'refusal-first-task', 'root', first, 'task',
                  'Retain the first unsupported session input.')
        self.call('message', 'refusal-second-task', 'root', second, 'task',
                  'Retain the second unsupported session input.')
        stopped = 'unsupported-stopped'
        self.player(stopped, harness='muse')
        self.call('message', 'refusal-stopped-task', 'root', stopped, 'task',
                  'Retain input covered by the existing stop.')
        self.call('stop', stopped, 'refusal-stop', 'Keep the explicit stop unchanged.')
        with sqlite3.connect(self.db) as db:
            stop_before = db.execute(
                'SELECT id,reason,attempt,signal,outcome,native_status,report_id '
                'FROM session_stops WHERE session=?', (stopped,)).fetchone()
        self.assertIsNotNone(stop_before)

        db_identity = self.db.stat()
        ipc = self.ipc_directory()
        first_lock = ipc / (f'owner-{db_identity.st_dev:x}-{db_identity.st_ino:x}'
                            f'.lock-{first.encode().hex()}')
        second_lock = ipc / (f'owner-{db_identity.st_dev:x}-{db_identity.st_ino:x}'
                             f'.lock-{second.encode().hex()}')
        second_lock.mkdir()

        def assert_lock_released(lock_path):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                with lock_path.open('a+b') as lock_file:
                    try:
                        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        time.sleep(0.01)
                        continue
                    fcntl.flock(lock_file, fcntl.LOCK_UN)
                    return
            self.fail(f'session lock remained held after refusal processing: {lock_path}')

        serve = subprocess.Popen([str(EXE), str(self.db), 'serve'],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, bufsize=1)
        lines = queue.Queue()
        captured = []

        def read_serve_output():
            for line in serve.stdout:
                lines.put(line)

        reader = threading.Thread(target=read_serve_output, daemon=True)
        reader.start()

        def clean_serve():
            if serve.poll() is None:
                subprocess.run([str(EXE), '--instance-shutdown', str(self.db)],
                               text=True, capture_output=True)
            try:
                serve.wait(timeout=15)
            except subprocess.TimeoutExpired:
                serve.kill()
                serve.wait()
            reader.join(timeout=5)
            serve.stderr.close()

        self.addCleanup(clean_serve)
        ready = lines.get(timeout=15)
        captured.append(ready)
        self.assertIn('generation', json.loads(ready))

        refusal_counts = {first: 0, second: 0}
        saw_later_acquisition_failure = False
        deadline = time.monotonic() + 15
        while (not saw_later_acquisition_failure or refusal_counts[first] < 1) and time.monotonic() < deadline:
            line = lines.get(timeout=max(0.1, deadline - time.monotonic()))
            captured.append(line)
            saw_later_acquisition_failure |= line.startswith(
                'Serve refusal lock acquisition failed for ' + second + ' ')
            if line.startswith('serve-refused '):
                refusal_counts[line.split(' ', 2)[1]] += 1
        self.assertTrue(saw_later_acquisition_failure, ''.join(captured))
        self.assertGreaterEqual(refusal_counts[first], 1, ''.join(captured))
        assert_lock_released(first_lock)

        second_lock.rmdir()
        self.call('message', 'refusal-first-guidance', 'root', first, 'guidance',
                  'New first-session guidance permits another refusal check.')
        self.call('message', 'refusal-second-guidance', 'root', second, 'guidance',
                  'New second-session guidance permits another refusal check.')
        deadline = time.monotonic() + 15
        while (refusal_counts[first] < 2 or refusal_counts[second] < 1) and time.monotonic() < deadline:
            line = lines.get(timeout=max(0.1, deadline - time.monotonic()))
            captured.append(line)
            if line.startswith('serve-refused '):
                refusal_counts[line.split(' ', 2)[1]] += 1
        self.assertGreaterEqual(refusal_counts[first], 2, ''.join(captured))
        self.assertGreaterEqual(refusal_counts[second], 1, ''.join(captured))

        for lock_path in (first_lock, second_lock):
            assert_lock_released(lock_path)

        shutdown = subprocess.run([str(EXE), '--instance-shutdown', str(self.db)],
                                  text=True, capture_output=True)
        self.assertEqual(shutdown.returncode, 0, shutdown.stderr)
        serve.wait(timeout=15)
        reader.join(timeout=5)
        while not lines.empty():
            captured.append(lines.get_nowait())
        stdout = ''.join(captured)
        stderr = serve.stderr.read()
        self.assertNotEqual(serve.returncode, 0, stdout + stderr)
        self.assertIn('Refused session ' + second + ' (serve-refused ' + second +
                      ' claude-code:', stderr, stdout + stderr)
        self.assertIn(') lock acquisition failed (', stderr,
                      stdout + stderr)
        self.assertIn('Is a directory', stderr, stdout + stderr)

        expected_messages = {
            'refusal-first-task': (first, 'task', 'Retain the first unsupported session input.'),
            'refusal-second-task': (second, 'task', 'Retain the second unsupported session input.'),
            'refusal-first-guidance': (first, 'guidance',
                                       'New first-session guidance permits another refusal check.'),
            'refusal-second-guidance': (second, 'guidance',
                                        'New second-session guidance permits another refusal check.'),
            'refusal-stopped-task': (stopped, 'task', 'Retain input covered by the existing stop.'),
        }
        for ident, (recipient, kind, body) in expected_messages.items():
            retained = self.call('delivery', ident)
            self.assertEqual((retained['sender'], retained['recipient'], retained['kind'],
                              retained['body'], retained['receipt']),
                             ('root', recipient, kind, body, None), ident)
        with sqlite3.connect(self.db) as db:
            stop_after = db.execute(
                'SELECT id,reason,attempt,signal,outcome,native_status,report_id '
                'FROM session_stops WHERE session=?', (stopped,)).fetchone()
        self.assertEqual(stop_after, stop_before)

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
        self.call('report', 'turn-1', 'worker', 'different', success=False)
        self.assertEqual(self.call('inbox', 'root')[0]['body'], 'first')
        self.assertEqual(len(self.call('inbox', 'root')), 1)
        self.call('ack', 'turn-1', 'worker', 'wrong-recipient', success=False)
        self.assertEqual(len(self.call('inbox', 'root')), 1)

    def test_route_observation_preserves_requested_route_and_workspace(self):
        self.call('bind', 'worker', 'real-session', 'observed-harness', 'observed-model', 'low')
        player = self.player('worker')
        self.assertEqual(player['harness'], 'requested-harness')
        self.assertEqual(player['model'], 'requested-model')
        self.assertEqual(player['effort'], 'high')
        self.assertEqual(player['observedHarness'], 'observed-harness')
        self.assertEqual(player['observedModel'], 'observed-model')
        self.assertEqual(player['native'], 'real-session')
        self.assertEqual(player['workspace'], str(self.checkouts / 'worker'))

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

        self.call('ack', 'turn-1', 'root', 'accepted')
        turns_after = self.call('turns', 'worker')
        self.assertEqual(turns_after[0]['receipt'], 'accepted')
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
