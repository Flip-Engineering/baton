"""Exercise contextual native message actions against retained public records."""

import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'


class AgentActions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.addCleanup(self.temp.cleanup)
        self.directory = pathlib.Path(self.temp.name)
        self.db = self.directory / 'state.db'
        self.addCleanup(self.shutdown_private_owner)
        self.repo = self.directory / 'repo'
        self.repo.mkdir()
        for args in [('init', '-q'), ('config', 'user.name', 'Agent actions fixture'),
                     ('config', 'user.email', 'fixture@example.invalid'),
                     ('commit', '-qm', 'Initial tree', '--allow-empty')]:
            subprocess.run(['git', '-C', str(self.repo), *args], check=True,
                           capture_output=True, text=True)
        self.deliveries = self.directory / 'deliveries.jsonl'
        endpoint = self.directory / 'endpoint.py'
        endpoint.write_text('import pathlib,sys\n'
                            f'with pathlib.Path({str(self.deliveries)!r}).open("a") as f:\n'
                            ' f.write(sys.argv[-1]+"\\n")\n')
        self.endpoint = json.dumps([sys.executable, str(endpoint)])
        self.legacy('attach', 'root', 'fixture', '', self.endpoint)
        self.legacy('role', 'root', 'principal-conductor')
        self.legacy('attach', 'other-root', 'fixture', '', self.endpoint)
        self.legacy('role', 'other-root', 'principal-conductor')
        for name in ('worker-a', 'worker-b'):
            self.legacy('recruit', name, 'root', 'fixture', 'model', 'low',
                        str(self.repo), name + '-branch',
                        str(self.directory / name), 'HEAD')
            self.legacy('connect', name, '', self.endpoint)

    def shutdown_private_owner(self, database=None):
        database = self.db if database is None else database
        if not database.exists():
            return
        result = subprocess.run([str(EXE), '--instance-shutdown', str(database)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def invoke(self, *args, cwd=None, success=True, environment=None):
        env = os.environ.copy()
        for key in ('BATON_DATABASE', 'BATON_SESSION', 'CODEX_THREAD_ID'):
            env.pop(key, None)
        if environment:
            env.update(environment)
        result = subprocess.run([str(EXE), *map(str, args)], cwd=cwd,
                                env=env, capture_output=True, text=True)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def legacy(self, *args, success=True):
        return self.invoke(self.db, *args, success=success)

    def action(self, session, *args, success=True):
        return self.invoke(self.db, 'as', session, *args, success=success)

    def stored_messages(self):
        with sqlite3.connect(self.db) as db:
            return db.execute('SELECT id,sender,recipient,kind,body,receipt '
                              'FROM messages ORDER BY seq').fetchall()

    def endpoint_output(self):
        return self.deliveries.read_bytes() if self.deliveries.exists() else b''

    def test_help_actions_need_no_project_pointer(self):
        for args in [('help',), ('inbox', '--help'), ('read', '--help'),
                     ('send', '--help'), ('acknowledge', '--help'),
                     ('session', '--help'), ('player', '--help'),
                     ('players', '--help'), ('assignment', '--help'),
                     ('completion-request', '--help'),
                     ('completion-confirmed', '--help'), ('guide', '--help')]:
            with self.subTest(args=args):
                result = subprocess.run([str(EXE), 'as', 'root', *args],
                                        cwd=self.directory, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(result.stdout or result.stderr)

    def test_contextual_help_keeps_two_token_precedence(self):
        cases = (
            (('help', '--help'), ('help',)),
            (('help', '-h'), ('help',)),
            (('unknown-action', '--help'), ('help',)),
            (('', '-h'), ('help',)),
            (('--help', '--help'), ('help',)),
            (('-h', '-h'), ('help',)),
            (('player', '-h'), ('help', 'player')),
            (('players', '--help'), ('help', 'players')),
            (('session', '--help'), ('help', 'session')),
            (('assignment', '-h'), ('help', 'assignment')),
            (('completion-request', '--help'), ('help', 'completion-request')),
            (('completion-confirmed', '-h'), ('help', 'completion-confirmed')),
            (('guide', '--help'), ('help', 'guide')),
        )
        for args, expected in cases:
            with self.subTest(args=args):
                actual = subprocess.run([str(EXE), 'as', 'root', *args],
                                        cwd=self.directory, capture_output=True, text=True)
                reference = subprocess.run([str(EXE), 'as', 'root', *expected],
                                           cwd=self.directory, capture_output=True, text=True)
                self.assertEqual(actual.returncode, 0, actual.stdout + actual.stderr)
                self.assertEqual(reference.returncode, 0,
                                 reference.stdout + reference.stderr)
                self.assertEqual((actual.stdout, actual.stderr),
                                 (reference.stdout, reference.stderr))

    def test_contextual_inspection_and_help_reject_extra_arguments(self):
        before = self.stored_messages()
        delivered = self.endpoint_output()
        for args in (('player',), ('player', ''), ('player', 'worker-a', 'extra'),
                     ('players', 'extra'), ('session', ''),
                     ('session', 'worker-a', 'extra'), ('assignment', ''),
                     ('assignment', 'worker-a', 'extra'),
                     ('help', 'players', 'extra'), ('guide', '--help', 'extra')):
            with self.subTest(args=args):
                self.action('root', *args, success=False)
                self.assertEqual(self.stored_messages(), before)
                self.assertEqual(self.endpoint_output(), delivered)

    def test_bare_and_project_contextual_inspection_and_task_messages(self):
        self.legacy('project', self.repo)
        routes = [('bare', ()), ('project', ('--project', self.repo))]
        for name in ('read', 'inbox', 'send'):
            project = self.directory / name
            project.mkdir()
            subprocess.run(['git', '-C', str(project), 'init', '-q'], check=True,
                           capture_output=True, text=True)
            self.legacy('project', project)
            routes.append(('project-' + name, ('--project', name)))
        for label, prefix in routes:
            with self.subTest(route=label):
                selected_db = self.db if label == 'bare' else self.directory / 'absent.db'
                worker_env = {'BATON_DATABASE': str(selected_db),
                              'BATON_SESSION': 'worker-a'}
                root_env = {**worker_env, 'BATON_SESSION': 'root'}
                worker = self.legacy('session', 'worker-a')
                self.assertEqual(self.invoke(*prefix, 'session', cwd=self.directory,
                                             environment=worker_env), worker)
                self.assertEqual(self.invoke(*prefix, 'session', 'root',
                                             cwd=self.directory, environment=worker_env),
                                 self.legacy('session', 'root'))
                self.assertEqual(self.invoke(*prefix, 'player', 'worker-a',
                                             cwd=self.directory, environment=root_env),
                                 self.legacy('player', 'worker-a'))
                self.assertEqual(self.invoke(*prefix, 'players', cwd=self.directory,
                                             environment=root_env), self.legacy('players'))
                self.assertEqual(self.invoke(*prefix, 'assignment', cwd=self.directory,
                                             environment=worker_env), worker)
                self.legacy('message', label + '-task', 'root', 'worker-a',
                            'task-assignment', 'Complete this contextual task.')
                request = self.invoke(*prefix, 'completion-request', '--text',
                                      'Complete report with λ🙂.\n', '--id', label + '-request',
                                      cwd=self.directory, environment=worker_env)
                self.assertEqual(request[0]['status'], 'admitted')
                self.assertEqual(request[0]['delivery']['sender'], 'worker-a')
                self.assertEqual(request[0]['delivery']['recipient'], 'root')
                self.assertEqual(request[0]['delivery']['body'], 'Complete report with λ🙂.\n')
                confirmation = self.invoke(*prefix, 'completion-confirmed', '--request',
                                           request[0]['id'], cwd=self.directory,
                                           environment=root_env)
                self.assertEqual(confirmation[0]['status'], 'admitted')
                self.assertEqual(confirmation[0]['delivery']['recipient'], 'worker-a')
                self.assertEqual(confirmation[0]['delivery']['body'], request[0]['id'])
                state = self.legacy('session', 'worker-a')['taskCompletion']
                self.assertEqual(state['requestId'], request[0]['id'])
                self.assertTrue(state['confirmed'])
                self.assertFalse(state['open'])
                guidance = self.invoke(*prefix, 'guide', '--to', 'worker-a', '--text',
                                       'Continue with the next task.\n', '--id', label + '-guide',
                                       cwd=self.directory, environment=root_env)
                self.assertEqual(guidance[0]['status'], 'admitted')
                self.assertEqual(guidance[0]['delivery']['sender'], 'root')
                self.assertEqual(guidance[0]['delivery']['kind'], 'guidance')
                self.assertEqual(guidance[0]['delivery']['body'], 'Continue with the next task.\n')

    def test_bare_and_project_new_action_help_needs_no_context(self):
        env = {'PATH': os.environ.get('PATH', '')}
        for action in ('session', 'player', 'players', 'assignment',
                       'completion-request', 'completion-confirmed', 'guide'):
            for prefix in ((), ('--project', str(self.directory / 'unregistered'))):
                with self.subTest(action=action, prefix=prefix):
                    result = subprocess.run([str(EXE), *prefix, action, '--help'],
                                            cwd=self.directory, env=env,
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertTrue(result.stdout)

    def test_database_first_inspection_keeps_legacy_actor_and_database(self):
        env = {'BATON_DATABASE': str(self.directory / 'absent.db'),
               'BATON_SESSION': 'worker-b'}
        for args in (('session', 'root'), ('player', 'worker-a'), ('players',)):
            with self.subTest(args=args):
                self.assertEqual(self.invoke(self.db, *args, cwd=self.directory,
                                             environment=env), self.legacy(*args))

    def test_new_inspection_words_accept_ids_named_after_old_actions(self):
        self.legacy('project', self.repo)
        for name in ('read', 'inbox', 'send'):
            self.legacy('attach', name, 'fixture', '', self.endpoint)
        before = self.stored_messages()
        delivered = self.endpoint_output()
        env = {'BATON_DATABASE': str(self.db), 'BATON_SESSION': 'root'}
        for prefix in ((), ('--project', self.repo), ('as', 'root')):
            for name in ('read', 'inbox', 'send'):
                for action, legacy_action in (('session', 'session'),
                                              ('player', 'player'),
                                              ('assignment', 'session')):
                    with self.subTest(prefix=prefix, action=action, name=name):
                        self.assertEqual(
                            self.invoke(*prefix, action, name, cwd=self.directory,
                                        environment=env),
                            self.legacy(legacy_action, name))
        self.assertEqual(self.stored_messages(), before)
        self.assertEqual(self.endpoint_output(), delivered)

    def test_malformed_task_actions_report_grammar_before_resolving_context(self):
        before = self.stored_messages()
        delivered = self.endpoint_output()
        absent_db = self.directory / 'unopened.db'
        absent_project = self.directory / 'unregistered-project'
        env = {'BATON_DATABASE': str(absent_db), 'BATON_SESSION': 'missing-actor'}
        causes = {
            'completion-request': 'completion-request accepts --text TEXT or --file PATH '
                                  'and optional --id ID; use help completion-request.',
            'completion-confirmed': 'completion-confirmed accepts --request REQUEST_ID, '
                                    'optional --to PLAYER, and optional --id ID.',
            'guide': 'guide expects --to SESSION and its documented named arguments; '
                     'use help guide.',
        }
        for prefix in ((), ('--project', absent_project), ('as', 'root'),
                       ('--project', 'read'), ('--project', 'inbox'),
                       ('--project', 'send')):
            for action, cause in causes.items():
                for old_verb in ('read', 'inbox', 'send'):
                    with self.subTest(prefix=prefix, action=action, old_verb=old_verb):
                        refused = self.invoke(*prefix, action, old_verb,
                                              cwd=self.directory, environment=env,
                                              success=False)
                        self.assertEqual(refused.returncode, 2)
                        self.assertEqual(refused.stdout, '')
                        self.assertEqual(refused.stderr.splitlines()[0], cause)
                        self.assertFalse(absent_db.exists())
                        self.assertFalse(absent_project.exists())
                        self.assertEqual(self.stored_messages(), before)
                        self.assertEqual(self.endpoint_output(), delivered)

    def test_reserved_database_name_uses_explicit_relative_path(self):
        database = self.directory / 'session'
        self.addCleanup(self.shutdown_private_owner, database)
        self.invoke('./session', 'attach', 'reserved-reader', 'fixture', '',
                    self.endpoint, cwd=self.directory)
        env = {'BATON_DATABASE': str(self.db), 'BATON_SESSION': 'worker-b'}
        for args in (('session', 'reserved-reader'), ('player', 'reserved-reader'),
                     ('players',)):
            with self.subTest(args=args):
                self.assertEqual(self.invoke('./session', *args, cwd=self.directory,
                                             environment=env),
                                 self.invoke(database, *args))

    def test_contextual_session_player_and_assignment_reads_use_existing_views(self):
        self.legacy('message', 'assignment-input', 'root', 'worker-a',
                    'task-assignment', 'Implement the assigned change.')
        self.assertEqual(self.action('worker-a', 'session'),
                         self.legacy('session', 'worker-a'))
        self.assertEqual(self.action('root', 'player', 'worker-a'),
                         self.legacy('player', 'worker-a'))
        self.assertEqual(self.action('root', 'players'), self.legacy('players'))
        assignment = self.action('worker-a', 'assignment')
        self.assertEqual(assignment, self.legacy('session', 'worker-a'))
        self.assertEqual(assignment['taskCompletion']['assignmentId'],
                         'assignment-input')
        self.assertEqual(self.action('root', 'assignment', 'worker-a'), assignment)

    def test_contextual_completion_request_and_confirmation_keep_request_identity(self):
        self.legacy('message', 'completion-assignment', 'root', 'worker-a',
                    'task-assignment', 'Implement and report the change.')
        self.legacy('message', 'not-completion-request', 'worker-a', 'root',
                    'guidance', 'This message cannot be confirmed as completion.')
        report = 'Completed the change.\nEvidence: retained source fixture.\n'
        request = self.action('worker-a', 'completion-request', '--text', report)
        self.assertEqual(request[0]['status'], 'admitted')
        self.assertEqual(request[0]['delivery']['sender'], 'worker-a')
        self.assertEqual(request[0]['delivery']['recipient'], 'root')
        self.assertEqual(request[0]['delivery']['kind'], 'completion-request')
        self.assertEqual(request[0]['delivery']['body'], report)

        before = self.stored_messages()
        delivered = self.endpoint_output()
        invalid = (
            ('root', ('--request', 'unknown-completion-request'),
             'No retained completion-request has the supplied ID.'),
            ('root', ('--request', 'not-completion-request'),
             'The supplied message is not a completion-request.'),
            ('worker-b', ('--request', request[0]['id']),
             'The completion-request is addressed to another coordinator.'),
            ('root', ('--request', request[0]['id'], '--to', 'worker-b'),
             '--to does not match the author of the completion-request.'),
        )
        for actor, args, cause in invalid:
            with self.subTest(actor=actor, args=args):
                refused = self.action(actor, 'completion-confirmed', *args)
                self.assertEqual(refused[0]['status'], 'refused')
                self.assertEqual(refused[0]['admission']['status'], 'refused')
                self.assertEqual(refused[0]['admission']['cause'], cause)
                self.assertEqual(self.stored_messages(), before)
                self.assertEqual(self.endpoint_output(), delivered)

        confirmation = self.action('root', 'completion-confirmed',
                                   '--request', request[0]['id'])
        self.assertEqual(confirmation[0]['status'], 'admitted')
        self.assertEqual(confirmation[0]['delivery']['kind'], 'completion-confirmed')
        self.assertEqual(confirmation[0]['delivery']['recipient'], 'worker-a')
        self.assertEqual(confirmation[0]['delivery']['body'], request[0]['id'])
        state = self.legacy('session', 'worker-a')['taskCompletion']
        self.assertEqual(state['requestId'], request[0]['id'])
        self.assertTrue(state['confirmed'])
        self.assertFalse(state['open'])

        second_request = self.action('worker-a', 'completion-request', '--text',
                                     'The recorded author may also be selected explicitly.',
                                     '--id', 'completion-request-explicit')
        explicit_confirmation = self.action(
            'root', 'completion-confirmed', '--to', 'worker-a',
            '--request', second_request[0]['id'])
        self.assertEqual(explicit_confirmation[0]['status'], 'admitted')
        self.assertEqual(explicit_confirmation[0]['delivery']['recipient'], 'worker-a')
        self.assertEqual(explicit_confirmation[0]['delivery']['body'],
                         second_request[0]['id'])

        before = self.stored_messages()
        parentless = self.action('root', 'completion-request', '--text',
                                 'A top-level session has no parent.')
        self.assertEqual(parentless[0]['status'], 'refused')
        self.assertEqual(parentless[0]['admission']['status'], 'refused')
        self.assertEqual(parentless[0]['admission']['cause'],
                         'The current session has no recorded immediate parent.')
        self.assertEqual(self.stored_messages(), before)

    def test_contextual_guidance_reads_complete_file_and_malformed_decisions_write_nothing(self):
        body = "Continue the assigned work.\nKeep this line and λ🙂.\n"
        path = self.directory / 'guidance.txt'
        path.write_text(body)
        before = self.stored_messages()
        delivered = self.endpoint_output()
        for args in (
                ('completion-request',),
                ('completion-confirmed', '--to', 'worker-a'),
                ('guide', '--to', 'worker-a', '--text', 'first',
                 '--text', 'duplicate')):
            with self.subTest(args=args):
                self.action('root', *args, success=False)
                self.assertEqual(self.stored_messages(), before)
                self.assertEqual(self.endpoint_output(), delivered)

        guidance = self.action('root', 'guide', '--to', 'worker-a',
                               '--file', path)
        self.assertEqual(guidance[0]['status'], 'admitted')
        self.assertEqual(guidance[0]['delivery']['kind'], 'guidance')
        self.assertEqual(guidance[0]['delivery']['body'], body)

    def test_inbox_uses_named_session_and_selected_project(self):
        self.legacy('message', 'worker-input', 'root', 'worker-a', 'guidance',
                    'Work for worker-a.')
        self.legacy('message', 'root-report', 'worker-a', 'root', 'report',
                    'Full report for root.\nSecond line.\n')
        root_inbox = self.legacy('inbox', 'root')
        worker_inbox = self.legacy('inbox', 'worker-a')
        self.assertEqual(self.action('root', 'inbox'), root_inbox)
        self.assertEqual(self.action('worker-a', 'inbox'), worker_inbox)
        self.assertEqual([row['id'] for row in root_inbox], ['root-report'])
        self.assertEqual([row['id'] for row in worker_inbox], ['worker-input'])

        registered = self.legacy('project', self.repo)
        self.assertTrue(pathlib.Path(registered['pointer']).is_file())
        nested = self.repo / 'nested directory'
        nested.mkdir()
        self.assertEqual(self.invoke('as', 'root', 'inbox', cwd=nested), root_inbox)
        self.assertEqual(self.invoke('--project', nested, 'as', 'root', 'inbox',
                                     cwd=self.directory), root_inbox)
        self.assertEqual(self.invoke('--project', nested, 'inbox', 'root',
                                     cwd=self.directory), root_inbox)

    def test_implicit_context_selects_database_and_session_with_overrides(self):
        self.legacy('message', 'implicit-report', 'worker-a', 'root', 'report',
                    'Full report for the inferred root.\n')
        self.legacy('message', 'other-inbox', 'root', 'worker-a', 'guidance',
                    'Input owned by worker-a.')
        root_inbox = self.legacy('inbox', 'root')
        worker_inbox = self.legacy('inbox', 'worker-a')
        env = {'BATON_DATABASE': str(self.db), 'BATON_SESSION': 'root'}
        self.assertEqual(self.invoke('inbox', cwd=self.directory,
                                     environment=env), root_inbox)
        self.assertEqual(self.invoke('as', 'worker-a', 'inbox', cwd=self.directory,
                                     environment=env), worker_inbox)
        self.assertEqual(self.invoke(self.db, 'inbox', cwd=self.directory,
                                     environment={'BATON_SESSION': 'root',
                                                  'BATON_DATABASE': str(self.directory / 'absent.db')}),
                         root_inbox)

        self.legacy('project', self.repo)
        nested = self.repo / 'nested'
        nested.mkdir()
        self.assertEqual(self.invoke('inbox', cwd=nested,
                                     environment={'BATON_SESSION': 'root'}), root_inbox)
        self.assertEqual(self.invoke('--project', nested, 'inbox',
                                     cwd=self.directory,
                                     environment={'BATON_DATABASE': str(self.directory / 'absent.db'),
                                                  'BATON_SESSION': 'root'}), root_inbox)
        self.assertEqual(self.invoke('--project', nested, 'as', 'worker-a', 'inbox',
                                     cwd=self.directory, environment=env), worker_inbox)
        sent = self.invoke('send', 'worker-a', '--kind', 'guidance', '--text',
                           'Sent from inferred root.', '--id', 'implicit-send',
                           cwd=self.directory, environment=env)
        self.assertEqual(sent[0]['delivery']['sender'], 'root')
        acknowledged = self.invoke('acknowledge', 'implicit-report', '--receipt',
                                    'Handled by inferred root.', cwd=self.directory,
                                    environment=env)
        self.assertEqual(acknowledged[0]['acknowledgement']['receipt'],
                         'Handled by inferred root.')
        self.assertEqual(self.legacy('delivery', 'implicit-report')['receipt'],
                         'Handled by inferred root.')

    def test_implicit_codex_native_requires_one_exact_session(self):
        native = 'fixture-codex-thread-714'
        self.legacy('attach', 'root', 'codex', native, self.endpoint)
        self.legacy('message', 'context-report', 'worker-a', 'root',
                    'report', 'Retained Codex report.')
        env = {'BATON_DATABASE': str(self.db), 'CODEX_THREAD_ID': native}
        inbox = self.invoke('inbox', cwd=self.directory, environment=env)
        self.assertEqual([row['id'] for row in inbox], ['context-report'])
        read = self.invoke('read', 'context-report', cwd=self.directory,
                           environment=env)
        self.assertEqual(read[0]['delivery']['body'], 'Retained Codex report.')
        self.assertEqual(self.invoke('as', 'root', 'inbox', cwd=self.directory,
                                     environment=env), self.legacy('inbox', 'root'))
        self.assertEqual(self.invoke('inbox', cwd=self.directory,
                                     environment={**env, 'BATON_SESSION': 'root'}),
                         self.legacy('inbox', 'root'))

        before = self.stored_messages()
        absent = self.invoke('send', 'worker-a', '--kind', 'guidance', '--text',
                             'Never admitted.', cwd=self.directory, success=False,
                             environment={'BATON_DATABASE': str(self.db)})
        self.assertTrue(absent.stderr)
        unknown = self.invoke('acknowledge', 'context-report', '--receipt', 'Never stored.',
                              cwd=self.directory, success=False,
                              environment={'BATON_DATABASE': str(self.db),
                                           'CODEX_THREAD_ID': 'unknown-codex-thread'})
        self.assertTrue(unknown.stderr)
        self.assertEqual(self.stored_messages(), before)

        self.legacy('attach', 'other-root', 'codex', native, self.endpoint)
        ambiguous = self.invoke('send', 'worker-a', '--kind', 'guidance', '--text',
                                'Never admitted under ambiguous native.',
                                cwd=self.directory, success=False, environment=env)
        self.assertTrue(ambiguous.stderr)
        self.assertEqual(self.stored_messages(), before)
        self.assertEqual(self.invoke('as', 'root', 'inbox',
                                     cwd=self.directory, environment=env)[0]['id'],
                         'context-report')

    def test_help_and_malformed_actions_resolve_before_implicit_context(self):
        help_result = subprocess.run([str(EXE), 'help'], cwd=self.directory,
                                     env={'PATH': os.environ.get('PATH', '')},
                                     capture_output=True, text=True)
        self.assertEqual(help_result.returncode, 0,
                         help_result.stdout + help_result.stderr)
        self.assertIn('send', help_result.stdout)
        before = self.stored_messages()
        invalid = self.invoke('send', 'worker-a', '--kind', 'report',
                              cwd=self.directory, success=False)
        self.assertIn('--text', invalid.stderr)
        self.assertEqual(self.stored_messages(), before)

    def test_read_returns_complete_selected_records_in_order(self):
        large = "Report with apostrophe ' and λ🙂.\n" * 4000
        second = 'Second complete body.\nAnother line.\n'
        large_file = self.directory / 'large-report.txt'
        large_file.write_text(large)
        self.legacy('message-file', 'read-first', 'worker-a', 'root', 'report',
                    large_file)
        self.legacy('message', 'read-second', 'worker-b', 'root', 'report', second)
        self.legacy('message', 'read-foreign', 'root', 'worker-a', 'guidance',
                    'Retained input for worker-a.')
        rows = self.action('root', 'read', 'read-first', 'read-second',
                           'missing-read', 'read-first', 'read-foreign')
        self.assertEqual([row['id'] for row in rows],
                         ['read-first', 'read-second', 'missing-read',
                          'read-first', 'read-foreign'])
        self.assertEqual([row['status'] for row in rows],
                         ['found', 'found', 'absent', 'found', 'found'])
        for row, ident in zip(rows, ('read-first', 'read-second', None,
                                     'read-first', 'read-foreign')):
            if ident is not None:
                stored = self.legacy('delivery', ident)
                for field in ('id', 'sender', 'recipient', 'kind', 'body', 'receipt'):
                    self.assertEqual(row['delivery'][field], stored[field])
        self.assertEqual(rows[0]['delivery']['body'], large)
        self.assertEqual(rows[1]['delivery']['body'], second)
        self.assertEqual(rows[4]['delivery']['recipient'], 'worker-a')
        self.assertIsNone(rows[2].get('delivery'))

    def test_contextual_reads_and_acknowledgements_keep_private_argv_shapes(self):
        ids = [f'arity-report-{i}' for i in range(10)]
        for ident in ids:
            self.legacy('message', ident, 'worker-a', 'root', 'report',
                        f'Complete report {ident}.')
        self.legacy('project', self.repo)
        current_project = self.invoke('as', 'root', 'read', *ids, cwd=self.repo)
        explicit_database = self.action('root', 'read', *ids[:9])
        self.assertEqual([row['id'] for row in current_project], ids)
        self.assertEqual([row['id'] for row in explicit_database], ids[:9])
        self.assertTrue(all(row['status'] == 'found' for row in current_project))
        self.assertTrue(all(row['status'] == 'found' for row in explicit_database))
        acknowledged = self.action('root', 'acknowledge', *ids[:7],
                                   '--receipt', 'Handled in order.')
        self.assertEqual([row['id'] for row in acknowledged], ids[:7])
        for ident in ids[:7]:
            self.assertEqual(self.legacy('delivery', ident)['receipt'],
                             'Handled in order.')
        for ident in ids[7:]:
            self.assertIsNone(self.legacy('delivery', ident)['receipt'])

    def test_acknowledge_applies_each_owned_receipt_and_keeps_foreign_input(self):
        for ident in ('ack-first', 'ack-second'):
            self.legacy('message', ident, 'worker-a', 'root', 'report', ident)
        self.legacy('message', 'ack-foreign', 'root', 'worker-a', 'guidance',
                    'worker-a owns this input')
        rows = self.action('root', 'acknowledge', 'ack-first', 'ack-foreign',
                           'ack-second', '--receipt', 'Read and handled.')
        self.assertEqual([row['id'] for row in rows],
                         ['ack-first', 'ack-foreign', 'ack-second'])
        self.assertEqual([str(row['index']) for row in rows], ['0', '1', '2'])
        self.assertEqual(rows[0]['acknowledgement'],
                         {'id': 'ack-first', 'receipt': 'Read and handled.'})
        self.assertEqual(rows[2]['acknowledgement'],
                         {'id': 'ack-second', 'receipt': 'Read and handled.'})
        self.assertEqual(rows[1]['status'], 'absent')
        self.assertEqual(rows[1]['cause'],
                         'No matching message owned by SESSION.')
        self.assertEqual(self.legacy('delivery', 'ack-first')['receipt'],
                         'Read and handled.')
        self.assertEqual(self.legacy('delivery', 'ack-second')['receipt'],
                         'Read and handled.')
        self.assertIsNone(self.legacy('delivery', 'ack-foreign')['receipt'])
        repeated = self.action('root', 'acknowledge', 'ack-first', '--receipt',
                               'A later receipt.')
        self.assertEqual(repeated[0]['acknowledgement']['receipt'],
                         'Read and handled.')
        self.assertEqual(self.legacy('delivery', 'ack-first')['receipt'],
                         'Read and handled.')

    def test_send_keeps_each_clause_identity_body_and_wake_result(self):
        file_body = 'File body with λ🙂.\nSecond line.\n'
        body_file = self.directory / 'report body.txt'
        body_file.write_text(file_body)
        rows = self.action('root', 'send', 'worker-a', '--kind', 'guidance',
                           '--text', 'First body.\n', '--id', 'send-first',
                           'and', 'worker-b', '--kind', 'report', '--file',
                           body_file, '--id', 'send-second')
        self.assertEqual([row['status'] for row in rows], ['admitted', 'admitted'])
        for row, ident, recipient, kind, body in zip(
                rows, ('send-first', 'send-second'), ('worker-a', 'worker-b'),
                ('guidance', 'report'), ('First body.\n', file_body)):
            self.assertEqual(row['id'], ident)
            self.assertEqual(row['admission']['status'], 'admitted')
            self.assertEqual(row['delivery']['id'], ident)
            self.assertEqual((row['delivery']['sender'], row['delivery']['recipient'],
                              row['delivery']['kind'], row['delivery']['body']),
                             ('root', recipient, kind, body))
            stored = self.legacy('delivery', ident)
            self.assertEqual((stored['id'], stored['sender'], stored['recipient'],
                              stored['kind'], stored['body']),
                             (ident, 'root', recipient, kind, body))
            self.assertIn('status', row['wake'])
        replay = self.action('root', 'send', 'worker-a', '--kind', 'guidance',
                             '--text', 'First body.\n', '--id', 'send-first')
        self.assertEqual(replay[0]['delivery']['body'], 'First body.\n')
        self.assertEqual([row[0] for row in self.stored_messages()].count('send-first'), 1)
        generated = self.action('root', 'send', 'worker-a', '--kind', 'custom',
                                '--text', 'Generated identity.')
        self.assertEqual(generated[0]['status'], 'admitted')
        generated_id = generated[0]['id']
        self.assertTrue(generated_id)
        self.assertNotIn(generated_id, ('send-first', 'send-second'))
        self.assertEqual(self.legacy('delivery', generated_id)['body'],
                         'Generated identity.')

    def test_send_item_failures_preserve_other_admissions(self):
        missing_file = self.directory / 'missing-body.txt'
        failing_endpoint = json.dumps([sys.executable, '-c',
                                       'import sys;sys.exit(7)'])
        self.legacy('connect', 'worker-b', '', failing_endpoint)
        rows = self.action('root', 'send', 'worker-a', '--kind', 'report',
                           '--file', missing_file, '--id', 'missing-file',
                           'and', 'other-root', '--kind', 'report', '--text',
                           'Denied route.', '--id', 'denied-route',
                           'and', 'worker-b', '--kind', 'guidance', '--text',
                           'Retained after wake refusal.', '--id', 'wake-refused',
                           'and', 'worker-a', '--kind', 'guidance', '--text',
                           'Valid body.', '--id', 'valid-after-errors')
        self.assertEqual([row['id'] for row in rows],
                         ['missing-file', 'denied-route', 'wake-refused',
                          'valid-after-errors'])
        self.assertNotEqual(rows[0]['status'], 'admitted')
        self.assertNotEqual(rows[1]['status'], 'admitted')
        self.assertTrue(rows[0].get('error') or rows[0].get('admission'))
        self.assertEqual(rows[2]['admission']['status'], 'admitted')
        self.assertEqual(rows[2]['wake']['status'], 'refused')
        self.assertEqual(rows[2]['delivery']['body'],
                         'Retained after wake refusal.')
        self.assertEqual(rows[3]['status'], 'admitted')
        self.assertEqual(rows[3]['delivery']['body'], 'Valid body.')
        stored = {row[0] for row in self.stored_messages()}
        self.assertNotIn('missing-file', stored)
        self.assertNotIn('denied-route', stored)
        self.assertIn('wake-refused', stored)
        self.assertIn('valid-after-errors', stored)

    def test_invalid_whole_grammar_preserves_existing_messages(self):
        cases = [
            ('send', 'worker-a', '--kind', 'report', '--id', 'missing-body'),
            ('send', 'worker-a', '--text', 'Missing kind.'),
            ('send', 'worker-a', '--kind', 'report', '--text', 'one', '--file',
             self.directory / 'body.txt'),
            ('send', 'worker-a', '--kind', 'report', '--text', 'one', '--text', 'two'),
            ('send', 'worker-a', '--kind', 'report', '--kind', 'task', '--text', 'one'),
            ('send', 'worker-a', '--kind', 'report', '--text', 'one',
             '--id', 'one', '--id', 'two'),
            ('send', 'worker-a', '--kind', 'report', '--text', 'one', '--unknown'),
            ('send', 'worker-a', '--kind', 'report', '--text', 'one', 'and'),
            ('send', 'worker-a', '--kind', 'report', '--text', 'one', 'and',
             'worker-b', '--text', 'Missing kind in second clause.'),
            ('read',),
            ('acknowledge', 'missing-receipt'),
        ]
        for args in cases:
            with self.subTest(args=args):
                before = self.stored_messages()
                delivered = self.endpoint_output()
                self.action('root', *args, success=False)
                self.assertEqual(self.stored_messages(), before)
                self.assertEqual(self.endpoint_output(), delivered)

    def test_project_pointer_errors_and_explicit_database(self):
        self.legacy('message', 'pointer-report', 'worker-a', 'root', 'report',
                    'Retained after pointer errors.')
        registered = self.legacy('project', self.repo)
        pointer = pathlib.Path(registered['pointer'])
        original = pointer.read_bytes()
        before = self.stored_messages()
        pointer.unlink()
        missing = self.invoke('as', 'root', 'inbox', cwd=self.repo, success=False)
        self.assertIn('Project database pointer', missing.stderr)
        pointer.write_bytes(b'')
        empty = self.invoke('--project', self.repo, 'as', 'root', 'inbox',
                            cwd=self.directory, success=False)
        self.assertIn('Project database pointer', empty.stderr)
        pointer.unlink()
        pointer.mkdir()
        unreadable = self.invoke('as', 'root', 'inbox', cwd=self.repo, success=False)
        self.assertIn('Project database pointer', unreadable.stderr)
        pointer.rmdir()
        pointer.write_bytes(original)
        self.assertEqual(self.stored_messages(), before)
        self.assertEqual(self.action('root', 'inbox'), self.legacy('inbox', 'root'))

    def test_legacy_commands_and_private_shutdown_keep_their_argv(self):
        self.legacy('message', 'legacy-input', 'root', 'worker-a', 'guidance',
                    'Legacy body.')
        before = self.legacy('session', 'root')
        self.assertEqual(self.legacy('delivery', 'legacy-input')['body'],
                         'Legacy body.')
        stopped = subprocess.run([str(EXE), '--instance-shutdown', str(self.db)],
                                 capture_output=True, text=True)
        self.assertEqual(stopped.returncode, 0, stopped.stdout + stopped.stderr)
        self.assertEqual(self.legacy('session', 'root'), before)
        self.assertEqual(self.action('worker-a', 'inbox')[0]['id'], 'legacy-input')


if __name__ == '__main__':
    unittest.main()
