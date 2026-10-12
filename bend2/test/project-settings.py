"""Project settings for issue #703 through the installed CLI and MCP.

Each check drives the real coordinator binary against temporary fixture
projects. Saved project defaults express Muse Spark Contributor as
implementer, Muse Wonder Full as conductor, OpenAI Sol 6.1 or Luna as
implementation and review choices, and Astra as an OpenAI conductor choice;
the stored values carry no availability, quota, budget, cutoff, retry, task,
token, time or cost fields.
"""
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'
MCP_SCRIPT = ROOT / 'bend2/scripts/mcp-conductor.mjs'
POLICY_SCRIPT = ROOT / 'bend2/scripts/context-provider.mjs'

SETTINGS = {
    'schema': 'baton2-project-settings-v1',
    'routes': [
        {'name': 'implementer', 'harness': 'muse', 'model': 'muse-spark-1.3-contributor',
         'effort': 'high'},
        {'name': 'conductor', 'harness': 'muse', 'model': 'muse-wonder-full', 'effort': 'high'},
        {'name': 'review', 'harness': 'codex', 'model': 'openai-sol-6.1', 'effort': 'high'},
        {'name': 'luna-review', 'harness': 'codex', 'model': 'luna', 'effort': 'high'},
        {'name': 'astra-conductor', 'harness': 'codex', 'model': 'astra', 'effort': 'high',
         'profile': 'astra-main'},
    ],
    'context': {'disabled': ['example.disabled'], 'preferred': ['example.preferred']},
    'subscriptions': [
        {'harness': 'muse', 'label': 'primary', 'store': '/stores/muse-primary'},
        {'harness': 'muse', 'label': 'fallback', 'store': '/stores/muse fallback'},
        {'harness': 'codex', 'label': 'astra-main', 'store': '/stores/codex-astra'},
    ],
}


def git(*args, cwd=None):
    return subprocess.run(['git', *args], check=True, capture_output=True, text=True, cwd=cwd)


class SettingsCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.addCleanup(self.temp.cleanup)
        self.home = pathlib.Path(self.temp.name)
        self.repo = self.home / 'repository'
        self.repo.mkdir()
        git('init', '-q', '-b', 'main', str(self.repo))
        git('-C', str(self.repo), 'config', 'user.email', 'fixture@example.invalid')
        git('-C', str(self.repo), 'config', 'user.name', 'Settings fixture')
        (self.repo / 'seed.txt').write_text('seed\n')
        git('-C', str(self.repo), 'add', 'seed.txt')
        git('-C', str(self.repo), 'commit', '-q', '-m', 'seed')
        self.base = git('-C', str(self.repo), 'rev-parse', 'HEAD').stdout.strip()
        self.common = git('-C', str(self.repo), 'rev-parse', '--path-format=absolute',
                          '--git-common-dir').stdout.strip()
        self.db = self.home / 'state.db'
        self.settings_path = os.path.join(os.path.realpath(self.common), 'baton2', 'settings.json')
        self.call('attach', 'root', 'native-test', 'root-session', 'native-endpoint')
        self.call('role', 'root', 'principal-conductor')

    def run_cli(self, *args, cwd=None):
        return subprocess.run([str(EXE), str(self.db), *args], text=True,
                              capture_output=True, cwd=cwd or str(ROOT))

    def call(self, *args, cwd=None):
        p = self.run_cli(*args, cwd=cwd)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def call_fail(self, *args, cwd=None):
        p = self.run_cli(*args, cwd=cwd)
        self.assertNotEqual(p.returncode, 0)
        return p

    def settings_file(self, value):
        path = self.home / 'candidate.json'
        path.write_text(json.dumps(value))
        return str(path)

    def save(self, value=None, path=None):
        return self.call('project-settings-save', str(self.repo),
                         self.settings_file(SETTINGS if value is None else value)
                         if path is None else path)

    def read(self, *args):
        return self.call('project-settings', str(self.repo), *args)

    def tables(self):
        with closing(sqlite3.connect(self.db)) as db:
            names = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                " ORDER BY name")]
            return {name: db.execute(f'SELECT * FROM "{name}" ORDER BY rowid').fetchall()
                    for name in names}

    def sidecars(self):
        found = {}
        for child in sorted(self.home.glob('state.db.*')):
            found[child.name] = child.read_bytes()
        return found

    def test_strict_schema_and_atomic_save_failure_preservation(self):
        self.assertFalse(os.path.exists(self.settings_path))
        malformed = [
            '{',
            {**SETTINGS, 'schema': 'other'},
            {**SETTINGS, 'token': 'secret'},
            {**SETTINGS, 'routes': [{'name': 'a', 'harness': 'muse', 'model': 'm',
                                     'effort': 'high', 'token': 'secret'}]},
            {**SETTINGS, 'routes': [{'name': '', 'harness': 'muse', 'model': 'm',
                                     'effort': 'high'}]},
            {**SETTINGS, 'routes': [{'name': 'a', 'harness': 'nope', 'model': 'm',
                                     'effort': 'high'}]},
            {**SETTINGS, 'routes': [
                {'name': 'dup', 'harness': 'muse', 'model': 'm', 'effort': 'high'},
                {'name': 'dup', 'harness': 'codex', 'model': 'm', 'effort': 'high'}]},
            {**SETTINGS, 'subscriptions': [{'harness': 'muse', 'label': 'x',
                                            'store': '/a', 'credential': 'c'}]},
            {**SETTINGS, 'subscriptions': [
                {'harness': 'muse', 'label': 'x', 'store': '/a'},
                {'harness': 'muse', 'label': 'x', 'store': '/b'}]},
            {**SETTINGS, 'context': {'disabled': ['a', 'a'], 'preferred': []}},
        ]
        for value in malformed:
            with self.subTest(value=str(value)[:80]):
                path = self.home / 'bad.json'
                path.write_text(value if isinstance(value, str) else json.dumps(value))
                failed = self.call_fail('project-settings-save', str(self.repo), str(path))
                self.assertIn('projectSettingsMalformed', failed.stdout + failed.stderr)
                self.assertFalse(os.path.exists(self.settings_path))
        duplicated = '{"schema":"baton2-project-settings-v1","schema":"baton2-project-settings-v1",' \
            '"routes":[],"context":{"disabled":[],"preferred":[]},"subscriptions":[]}'
        path = self.home / 'dup.json'
        path.write_text(duplicated)
        failed = self.call_fail('project-settings-save', str(self.repo), str(path))
        self.assertIn('projectSettingsMalformed', failed.stdout + failed.stderr)
        self.assertFalse(os.path.exists(self.settings_path))

        self.save()
        before = pathlib.Path(self.settings_path).read_bytes()
        for value in malformed:
            with self.subTest(value=str(value)[:80]):
                path = self.home / 'bad.json'
                path.write_text(value if isinstance(value, str) else json.dumps(value))
                failed = self.call_fail('project-settings-save', str(self.repo), str(path))
                self.assertIn('projectSettingsMalformed', failed.stdout + failed.stderr)
                self.assertEqual(pathlib.Path(self.settings_path).read_bytes(), before)
        self.assertEqual(json.loads(before), SETTINGS)

    def test_read_output_path_saved_effective_session_overrides(self):
        fresh = self.read()
        self.assertEqual(fresh['path'], self.settings_path)
        self.assertFalse(fresh['present'])
        self.assertIsNone(fresh['saved'])
        self.assertEqual(fresh['effective']['routes'], [])
        self.assertIn('profiles', fresh['compat'])
        self.assertIn('context', fresh['compat'])
        self.assertIsNone(fresh['sessionOverrides'])

        self.call('recruit', 'leaf', 'root', 'muse', 'muse-spark-1.3-contributor', 'high',
                  str(self.repo), 'leaf-branch', str(self.home / 'checkouts' / 'leaf'), self.base)
        with_session = self.read('leaf')
        self.assertEqual(with_session['sessionOverrides']['session'], 'leaf')
        self.assertEqual(with_session['sessionOverrides']['route'],
                         {'harness': 'muse', 'model': 'muse-spark-1.3-contributor',
                          'effort': 'high'})
        self.assertIsNone(with_session['sessionOverrides']['profile'])

        self.save()
        reread = self.read('leaf')
        self.assertTrue(reread['present'])
        self.assertEqual(reread['saved'], SETTINGS)
        self.assertEqual(reread['effective']['routes'], SETTINGS['routes'])
        self.assertEqual(reread['effective']['context'], SETTINGS['context'])
        self.assertEqual(reread['effective']['subscriptions'], SETTINGS['subscriptions'])
        self.assertIsNone(reread['compat'])
        self.assertEqual(reread['sessionOverrides']['route'],
                         {'harness': 'muse', 'model': 'muse-spark-1.3-contributor',
                          'effort': 'high'})

    def test_same_project_reopen_new_session_and_linked_worktree(self):
        self.save()
        first = self.read()
        linked = self.home / 'linked'
        git('-C', str(self.repo), 'worktree', 'add', '--quiet', str(linked), '-b', 'linked-branch')
        self.call('recruit', 'first', 'root', 'muse', 'muse-spark-1.3-contributor', 'high',
                  str(self.repo), 'first-branch', str(self.home / 'checkouts' / 'first'),
                  self.base)
        self.call('recruit', 'second', 'root', 'codex', 'openai-sol-6.1', 'high',
                  str(self.repo), 'second-branch', str(self.home / 'checkouts' / 'second'),
                  self.base)
        reopened = self.call('project-settings', str(self.repo))
        self.assertEqual(reopened['effective'], first['effective'])
        self.assertEqual(self.call('project-settings', str(self.repo),
                                   'second')['effective'], first['effective'])
        from_linked = self.call('project-settings', str(linked))
        self.assertEqual(from_linked['path'], self.settings_path)
        self.assertEqual(from_linked['effective'], first['effective'])
        self.assertEqual(self.call('project-settings', str(linked),
                                   'first')['effective'], first['effective'])

    def test_unrelated_git_projects_retain_independent_values(self):
        other = self.home / 'other'
        other.mkdir()
        git('init', '-q', '-b', 'main', str(other))
        other_common = git('-C', str(other), 'rev-parse', '--path-format=absolute',
                           '--git-common-dir').stdout.strip()
        other_settings = os.path.join(os.path.realpath(other_common), 'baton2', 'settings.json')
        self.assertNotEqual(other_settings, self.settings_path)
        self.save()
        mine = self.read()
        theirs = self.call('project-settings', str(other))
        self.assertFalse(theirs['present'])
        self.assertEqual(theirs['effective']['routes'], [])
        other_candidate = self.home / 'other.json'
        other_candidate.write_text(json.dumps({**SETTINGS, 'routes': []}))
        self.call('project-settings-save', str(other), str(other_candidate))
        self.assertEqual(self.call('project-settings', str(other))['effective']['routes'], [])
        self.assertEqual(self.read()['effective'], mine['effective'])
        plain = self.home / 'plain'
        plain.mkdir()
        direct = self.call('project-settings', str(plain))
        self.assertEqual(direct['path'],
                         os.path.join(os.path.realpath(str(plain)), 'baton2', 'settings.json'))

    def test_package_runtime_path_changes_keep_git_common_settings_path(self):
        self.save()
        direct = self.read()
        self.call('project', str(self.repo))
        wrapped = subprocess.run([str(EXE), '--project', str(self.repo), 'project-settings',
                                  str(self.repo)], text=True, capture_output=True,
                                 cwd=str(self.home))
        self.assertEqual(wrapped.returncode, 0, wrapped.stderr)
        self.assertEqual(json.loads(wrapped.stdout)['path'], direct['path'])
        elsewhere = self.run_cli('project-settings', str(self.repo), cwd=str(self.home))
        self.assertEqual(elsewhere.returncode, 0, elsewhere.stderr)
        self.assertEqual(json.loads(elsewhere.stdout)['path'], direct['path'])
        self.assertTrue(direct['path'].endswith('/baton2/settings.json'))
        self.assertEqual(os.path.dirname(os.path.dirname(direct['path'])),
                         os.path.realpath(self.common))

    def test_saving_defaults_preserves_active_session_state(self):
        self.call('recruit', 'leaf', 'root', 'muse', 'muse-spark-1.3-contributor', 'high',
                  str(self.repo), 'leaf-branch', str(self.home / 'checkouts' / 'leaf'),
                  self.base)
        self.call('message', 'retained-task', 'root', 'leaf', 'task', 'Keep the assignment.')
        self.call('report', 'retained-report', 'leaf', 'Original report remains owed.')
        profiles = self.home / 'state.db.profiles'
        profiles.write_text('muse primary /stores/muse-primary\n')
        record = self.home / 'state.db.profile-6c656166'
        record.write_text(' muse primary /stores/muse-primary\n')
        history = self.home / 'state.db.history-6c656166'
        history.write_text('{"home": "/tmp/provider-home"}\n')
        before_tables = self.tables()
        before_sidecars = self.sidecars()
        before_session = self.call('session', 'leaf')
        before_inbox = self.call('inbox', 'leaf')
        before_delivery = self.call('delivery', 'retained-task')
        self.save()
        self.assertEqual(self.tables(), before_tables)
        self.assertEqual(self.sidecars(), before_sidecars)
        self.assertEqual(self.call('session', 'leaf'), before_session)
        self.assertEqual(self.call('inbox', 'leaf'), before_inbox)
        self.assertEqual(self.call('delivery', 'retained-task'), before_delivery)
        reread = self.read('leaf')
        self.assertEqual(reread['sessionOverrides']['profile'],
                         {'label': 'primary', 'store': '/stores/muse-primary'})

    def test_named_default_join_recruit_and_explicit_named_configure(self):
        self.save()
        joined = self.call('join-route', 'shared', 'root', 'implementer', str(self.repo))
        self.assertEqual((joined['harness'], joined['model'], joined['effort']),
                         ('muse', 'muse-spark-1.3-contributor', 'high'))
        self.assertEqual(joined['workspace'], os.path.realpath(str(self.repo)))
        recruited = self.call('recruit-route', 'worker', 'root', 'review', str(self.repo),
                              'worker-branch', str(self.home / 'checkouts' / 'worker'),
                              self.base)
        self.assertEqual((recruited['harness'], recruited['model'], recruited['effort']),
                         ('codex', 'openai-sol-6.1', 'high'))
        log = self.home / 'worker.jsonl'
        configured = self.call('configure-route', 'worker', 'astra-conductor',
                               sys.executable, str(log))
        self.assertEqual((configured['harness'], configured['model'], configured['effort']),
                         ('codex', 'astra', 'high'))
        self.assertEqual(self.call('session', 'worker')['model'], 'astra')

        before = self.call('session', 'worker')
        delayed = self.call_fail('configure', 'worker', 'codex', 'openai-sol-6.1', 'high',
                                 sys.executable, str(log), 'codex', 'openai-sol-6.1',
                                 'high')
        self.assertIn('configure-refused', delayed.stderr)
        self.assertEqual(self.call('session', 'worker'), before)
        unknown = self.call_fail('join-route', 'missing', 'root', 'no-such-route',
                                 str(self.repo))
        self.assertIn('projectSettingsUnknownRoute', unknown.stdout + unknown.stderr)
        missing = self.call_fail('session', 'missing')
        self.assertEqual(missing.stdout.strip(), '')

    def test_settings_subscriptions_vs_legacy_empty_preservation_order(self):
        profiles = self.home / 'state.db.profiles'
        profiles.write_text('codex legacy /stores/legacy\n')
        legacy_bytes = profiles.read_bytes()
        self.save()
        reread = self.read()
        self.assertEqual(reread['effective']['subscriptions'], SETTINGS['subscriptions'])
        self.assertEqual([entry['label'] for entry in reread['effective']['subscriptions']],
                         ['primary', 'fallback', 'astra-main'])
        self.assertEqual(profiles.read_bytes(), legacy_bytes)
        record = self.home / 'state.db.profile-6c656166'
        record.write_text(' muse primary /stores/muse-primary\n')
        record_bytes = record.read_bytes()
        emptied = self.home / 'empty.json'
        emptied.write_text(json.dumps({**SETTINGS, 'subscriptions': []}))
        self.call('project-settings-save', str(self.repo), str(emptied))
        cleared = self.read()
        self.assertEqual(cleared['effective']['subscriptions'], [])
        self.assertEqual(record.read_bytes(), record_bytes)
        self.assertEqual(profiles.read_bytes(), legacy_bytes)

    def test_settings_context_vs_legacy_and_linked_custody(self):
        worktree_policy = {'schema': 'baton2-context-project-v1', 'disabled': ['legacy.only'],
                           'preferred': []}
        baton = self.repo / '.baton'
        baton.mkdir()
        (baton / 'context.json').write_text(json.dumps(worktree_policy))

        def policy(owner, worktree):
            p = subprocess.run(['node', str(POLICY_SCRIPT), '--project-policy'],
                               input=json.dumps({'owner': owner, 'worktree': str(worktree)}),
                               text=True, capture_output=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)

        legacy = policy('query-legacy', self.repo)
        self.assertEqual(legacy['status'], 'present')
        self.assertEqual(legacy['disabled'], ['legacy.only'])

        self.save()
        current = policy('query-settings', self.repo)
        self.assertEqual(current['status'], 'present')
        self.assertEqual(current['path'], self.settings_path)
        self.assertEqual(current['disabled'], ['example.disabled'])
        self.assertEqual(current['preferred'], ['example.preferred'])
        self.assertIn('retainedReadSet', current)

        linked = self.home / 'linked'
        git('-C', str(self.repo), 'worktree', 'add', '--quiet', str(linked), '-b', 'linked-branch')
        from_linked = policy('query-linked', linked)
        self.assertEqual(from_linked['status'], 'present')
        self.assertEqual(from_linked['path'], self.settings_path)
        self.assertEqual(from_linked['disabled'], ['example.disabled'])

        self.call('project', str(self.repo))
        inventory = subprocess.run(
            ['node', str(POLICY_SCRIPT), '--inventory', '--session'],
            input=json.dumps({'owner': 'root', 'worktree': str(self.repo)}),
            text=True, capture_output=True)
        self.assertEqual(inventory.returncode, 0, inventory.stderr)
        scoped = json.loads(inventory.stdout)
        self.assertEqual(scoped['projectPolicy']['status'], 'present')
        self.assertEqual(scoped['projectPolicy']['path'], self.settings_path)

        broken = self.home / 'broken.json'
        broken.write_text('{')
        broken_run = self.run_cli('project-settings-save', str(self.repo), str(broken))
        self.assertNotEqual(broken_run.returncode, 0)
        raw = self.settings_path
        pathlib.Path(raw).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(raw).write_text('{')
        try:
            refused = policy('query-broken', self.repo)
            self.assertEqual(refused['status'], 'refused')
            self.assertEqual(refused['path'], self.settings_path)
        finally:
            pathlib.Path(raw).unlink()

    def test_native_cli_command_parsing_and_help(self):
        help_text = self.run_cli('help').stdout
        for command in ('project-settings PATH [SESSION]',
                        'project-settings-save PATH FILE',
                        'join-route ID PARENT ROUTE PATH',
                        'recruit-route ID PARENT ROUTE REPO BRANCH PATH BASE',
                        'configure-route ID ROUTE HARNESS_CMD OUTPUT_LOG'):
            self.assertIn(command, help_text)
        for args in (['project-settings'], ['project-settings-save', str(self.repo)],
                     ['join-route', 'a', 'b'], ['recruit-route', 'a'],
                     ['configure-route', 'a', 'b']):
            failed = self.call_fail(*args)
            self.assertNotEqual(failed.stderr.strip(), '')


class SettingsMcp(unittest.TestCase):
    def setUp(self):
        if not EXE.exists():
            self.skipTest(f'Coordinator not built at {EXE}')
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.addCleanup(self.temp.cleanup)
        self.home = pathlib.Path(self.temp.name)
        self.repo = self.home / 'repository'
        self.repo.mkdir()
        git('init', '-q', '-b', 'main', str(self.repo))
        git('-C', str(self.repo), 'config', 'user.email', 'fixture@example.invalid')
        git('-C', str(self.repo), 'config', 'user.name', 'MCP settings fixture')
        (self.repo / 'seed.txt').write_text('seed\n')
        git('-C', str(self.repo), 'add', 'seed.txt')
        git('-C', str(self.repo), 'commit', '-q', '-m', 'seed')
        self.db = self.home / 'state.db'
        self.coord('attach', 'root', 'claude-code', 'native-root', '')
        self.candidate = self.home / 'candidate.json'
        self.candidate.write_text(json.dumps(SETTINGS))

    def coord(self, *args, ok=True):
        p = subprocess.run([str(EXE), str(self.db), *args], text=True, capture_output=True)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def mcp(self, *requests):
        result = subprocess.run(
            ['node', str(MCP_SCRIPT), str(self.db), str(EXE), '--session', 'root'],
            input=''.join(json.dumps(row) + '\n' for row in requests),
            text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def tool(self, name, arguments=None):
        replies = self.mcp(
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
             'params': {'protocolVersion': '2024-11-05', 'capabilities': {},
                        'clientInfo': {'name': 'mcp-settings', 'version': '0'}}},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
             'params': {'name': name, 'arguments': arguments or {}}},
        )
        self.assertEqual([row['id'] for row in replies], [1, 2])
        self.assertNotIn('error', replies[1], replies[1])
        return replies[1]['result']

    def test_mcp_schemas_argv_forwarding_and_tool_compatibility(self):
        tools = {row['name']: row for row in self.mcp(
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
             'params': {'protocolVersion': '2024-11-05', 'capabilities': {},
                        'clientInfo': {'name': 'mcp-settings', 'version': '0'}}},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}},
        )[1]['result']['tools']}
        expected = {
            'baton2_project_settings': ['path'],
            'baton2_project_settings_save': ['path', 'file'],
            'baton2_join_route': ['player', 'route', 'workspace'],
            'baton2_recruit_route': ['player', 'route', 'repo', 'branch', 'workspace',
                                     'base'],
            'baton2_configure_route': ['player', 'route', 'command', 'log'],
        }
        for name, required in expected.items():
            with self.subTest(tool=name):
                self.assertIn(name, tools)
                self.assertEqual(tools[name]['inputSchema']['type'], 'object')
                self.assertEqual(tools[name]['inputSchema']['required'], required)
                self.assertNotIn('outputSchema', tools[name])

        native = json.loads(self.coord('project-settings', str(self.repo)).stdout)
        result = self.tool('baton2_project_settings', {'path': str(self.repo)})
        self.assertFalse(result.get('isError', False), result)
        self.assertEqual(json.loads(result['content'][0]['text']), native)

        saved = self.tool('baton2_project_settings_save',
                          {'path': str(self.repo), 'file': str(self.candidate)})
        self.assertFalse(saved.get('isError', False), saved)
        reread = self.tool('baton2_project_settings', {'path': str(self.repo)})
        self.assertEqual(json.loads(reread['content'][0]['text'])['saved'], SETTINGS)

        created = self.tool('baton2_join_route',
                            {'player': 'shared', 'route': 'implementer',
                             'workspace': str(self.repo)})
        self.assertFalse(created.get('isError', False), created)
        session = json.loads(self.coord('player', 'shared').stdout)
        self.assertEqual((session['harness'], session['model'], session['effort']),
                         ('muse', 'muse-spark-1.3-contributor', 'high'))

        log = self.home / 'shared.jsonl'
        applied = self.tool('baton2_configure_route',
                            {'player': 'shared', 'route': 'review', 'command': sys.executable,
                             'log': str(log)})
        self.assertFalse(applied.get('isError', False), applied)
        moved = json.loads(self.coord('player', 'shared').stdout)
        self.assertEqual((moved['harness'], moved['model']), ('codex', 'openai-sol-6.1'))


if __name__ == '__main__':
    unittest.main()
