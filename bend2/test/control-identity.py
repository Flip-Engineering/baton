"""Packaged native receiver applies the shipped Node identity helper."""
import hashlib
import importlib.util
import json
import pathlib
import shutil
import shlex
import subprocess
import sys
import unittest


SPEC = importlib.util.spec_from_file_location('native_control_fixture', pathlib.Path(__file__).with_name('control.py'))
controls = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(controls)


class ControlIdentity(unittest.TestCase):
    read_count = controls.Control.read_count
    git = controls.Control.git
    call = controls.Control.call
    root = controls.Control.root
    dispatch = controls.Control.dispatch
    accept = controls.Control.accept
    owned_processes = controls.Control.owned_processes
    process_names = controls.Control.process_names
    producers = controls.Control.producers
    accept_any = controls.Control.accept_any
    capture_child_output = controls.Control.capture_child_output
    child_communication = controls.Control.child_communication
    action = controls.Control.action
    finish = controls.Control.finish
    rows = controls.Control.rows
    eventually = controls.Control.eventually
    process_rows = controls.Control.process_rows
    exited = controls.Control.exited
    close_fixtures = controls.Control.close_fixtures

    def setUp(self):
        controls.Control.setUp(self)
        subprocess.run(['git', '-C', str(self.repo), 'remote', 'add', 'origin',
                        'https://github.com/Flip-Engineering/baton.git'],
                       env=self.environment, check=True, capture_output=True)
        previous = controls.EXE

        self.prefix = self.directory / 'installed-prefix'
        self.binary = self.prefix / 'bin/baton2'
        self.helper = self.prefix / 'libexec/baton2/git-series.mjs'
        self.binary.parent.mkdir(parents=True)
        self.helper.parent.mkdir(parents=True)
        original_helper = controls.ROOT / 'bend2/harness/git-series.mjs'
        shutil.copy2(previous, self.binary)
        shutil.copy2(original_helper, self.helper)
        # An OMP launch finds the agent helper directory by its dsh-worker.mjs and takes
        # omp-completion.mjs from it. A package installs both beside the identity helper.
        for name in ('dsh-worker.mjs', 'omp-completion.mjs'):
            shutil.copy2(controls.ROOT / 'bend2/scripts' / name, self.helper.parent / name)
        self.pins = []
        for source, copy in ((previous, self.binary), (original_helper, self.helper)):
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            self.assertEqual(hashlib.sha256(copy.read_bytes()).hexdigest(), digest)
            self.pins.append({'source': str(source), 'copy': str(copy), 'sha256': digest})
        controls.EXE = self.binary
        self.addCleanup(setattr, controls, 'EXE', previous)
        config_path = self.directory / 'fixture.json'
        config = json.loads(config_path.read_text())
        config.update(exe=str(self.binary), sessions={'kimi-code/k3': 'recipient'},
                      envDump=str(self.directory / 'native-env.json'))
        config_path.write_text(json.dumps(config))
        original = controls.FIXTURE
        marker = "'apiKeyVariablesPresent':"
        self.assertIn(marker, original)
        fixture = original.replace(marker,
            "'author':os.environ.get('GIT_AUTHOR_NAME'),'authorEmail':os.environ.get('GIT_AUTHOR_EMAIL'),"
            "'committer':os.environ.get('GIT_COMMITTER_NAME'),'committerEmail':os.environ.get('GIT_COMMITTER_EMAIL'),"
            "'gitConfig':{k:v for k,v in os.environ.items() if k.startswith('GIT_CONFIG_')},"
            "'askpass':os.environ.get('GIT_ASKPASS'),"
            "'envDump':(pathlib.Path(config['envDump']).write_text(json.dumps("
            "{k:v for k,v in os.environ.items() if k.startswith('GIT_') "
            "or k == 'BATON2_GIT_REGISTRY' or k in ('HOME','PATH')})),None)[1],"
            + marker, 1)
        self.fixture.write_text('#!' + sys.executable + '\n' + fixture)
        self.registry = self.home / '.config/baton/github-apps/series.json'
        self.registry.parent.mkdir(parents=True)
        profiles = {}
        self.identities = {}
        for index, (series, display) in enumerate((('gpt', 'GPT'), ('kimi', 'Kimi'))):
            directory = self.registry.parent / series
            directory.mkdir()
            slug = 'fixture-series-' + series
            bot = 10000 + index
            github = {'appId': 20000 + index, 'clientId': 'fixture-client-' + series,
                      'slug': slug, 'botLogin': slug + '[bot]', 'botId': bot,
                      'commitEmail': f'{bot}+{slug}[bot]@users.noreply.github.com',
                      'installationId': 30000 + index,
                      'permissions': {'contents': 'write', 'pull_requests': 'write', 'metadata': 'read'}}
            metadata = directory / 'identity-series.json'
            metadata.write_text(json.dumps({'seriesKey': series, 'displaySeries': display, 'github': github}))
            metadata.chmod(0o600)
            self.identities[series] = github
            profiles[series] = str(directory)
            private_key = subprocess.run(['node', '-e', "process.stdout.write(require('node:crypto').generateKeyPairSync('rsa',{modulusLength:2048,privateKeyEncoding:{type:'pkcs8',format:'pem'}}).privateKey)"],
                                         check=True, capture_output=True, text=True).stdout
            (directory / 'private-key.pem').write_text(private_key)
            (directory / 'private-key.pem').chmod(0o600)
        self.registry.write_text(json.dumps({'models': {'gpt-6-astra': 'gpt', 'kimi-code/k3': 'kimi'},
                                            'series': profiles}))
        self.registry.chmod(0o600)
        api_stub = self.directory / 'fixture-github-api.mjs'
        api_stub.write_text('''import https from 'node:https';
import { EventEmitter } from 'node:events';
import { PassThrough } from 'node:stream';
https.request = (url, options, received) => {
  const outgoing = new EventEmitter();
  outgoing.end = () => {
    const parsed = new URL(url), path = parsed.pathname;
    const apps = {
      'fixture-client-gpt': { id: 20000, slug: 'fixture-series-gpt' },
      'fixture-client-kimi': { id: 20001, slug: 'fixture-series-kimi' },
    };
    const match = /^Bearer ([^.]+)\\.([^.]+)\\./.exec(options.headers.Authorization);
    const jwt = match && JSON.parse(Buffer.from(match[2], 'base64url').toString());
    const app = Object.entries(apps).find(([client]) => client === jwt?.iss)?.[1];
    const owner = /^\\/repos\\/([^/]+)\\/([^/]+)\\/installation$/.exec(path)?.[1];
    const rejected = process.env.BATON2_FIXTURE_REJECT_REPOSITORY;
    const statusCode = path.startsWith('/app') || (owner && path !== rejected) ? 200 : 404;
    const response = path === '/app/installations' ? []
      : path === '/app' ? { ...app, client_id: jwt.iss }
      : { id: app.id + 10000, app_id: app.id, app_slug: app.slug,
          account: { login: owner }, suspended_at: null,
          permissions: { contents: 'write', pull_requests: 'write', metadata: 'read' } };
    const incoming = new PassThrough(); incoming.statusCode = statusCode;
    queueMicrotask(() => { received(incoming); incoming.end(JSON.stringify(statusCode === 200
      ? response : { message: 'Not Found' })); });
  };
  return outgoing;
};
''')
        self.environment['NODE_OPTIONS'] = '--import=' + api_stub.as_uri()
        self.environment.update(GIT_AUTHOR_NAME='Flip Baton - GPT', GIT_COMMITTER_NAME='Flip Baton - GPT',
                                GIT_AUTHOR_EMAIL=self.identities['gpt']['commitEmail'],
                                GIT_COMMITTER_EMAIL=self.identities['gpt']['commitEmail'])
        (self.directory / 'identity-boundary.json').write_text(json.dumps({
            'actual_credentials': False, 'actual_profile_reads': False, 'network': False,
            'provider_execution': False, 'metadata': 'generated public fixture profiles',
            'copies': self.pins}, indent=2) + '\n')

    def test_packaged_receiver_reselects_recipient_identity_and_finishes_native_delivery(self):
        self.root()
        assignment = self.call('recruit', 'recipient', 'root', 'omp', 'kimi-code/k3', 'low',
                               self.repo, 'recipient-branch', self.checkouts / 'recipient', self.base)
        log = self.directory / 'recipient.jsonl'
        configured = self.call('receiver', 'recipient', self.fixture, log)
        endpoint = ['node', str(self.helper.resolve()), 'launch', '--registry', str(self.registry.resolve()),
                    '--model-key', 'kimi-code/k3', '--repository', 'Flip-Engineering/baton',
                    '--', str(self.binary.resolve()), str(self.db.resolve()),
                    'receive', 'recipient', str(self.fixture.resolve()), '', '', '', str(log.resolve())]
        self.assertEqual(configured['endpoint'], endpoint)
        self.dispatch('dispatch-file', 'recipient-task', 'root', 'recipient', 'task', self.task)
        stream, native = self.accept('recipient')
        self.assertEqual(native['args'][native['args'].index('--model') + 1], 'kimi-code/k3')
        self.assertEqual(native['cwd'], assignment['workspace'])
        self.assertIn(self.task.read_text(), native['prompt'])
        self.assertEqual((native['author'], native['committer']), ('Flip Baton - Kimi', 'Flip Baton - Kimi'))
        self.assertEqual((native['authorEmail'], native['committerEmail']),
                         (self.identities['kimi']['commitEmail'], self.identities['kimi']['commitEmail']))
        self.assertEqual(self.environment['GIT_AUTHOR_NAME'], 'Flip Baton - GPT')
        report = 'The compiled receiver used the packaged Kimi identity.\nComplete retained native report λ.'
        self.finish(stream, report)
        self.exited('recipient')
        self.eventually(lambda: any(row['reportBody'] == report for row in self.call('turns', 'recipient')))
        self.assertGreater(self.read_count('recipient-task'), 0)
        saved = self.call('turns', 'recipient')[0]
        delivery = self.call('delivery', saved['id'])
        self.assertEqual((delivery['sender'], delivery['recipient'], delivery['body']),
                         ('recipient', 'root', report))
        self.assertEqual(self.call('player', 'recipient')['native'], native['native'])
        controls.shutdown_fixture_owner(self)
        self.eventually(lambda: not self.process_rows())
        for pin in self.pins:
            self.assertEqual(hashlib.sha256(pathlib.Path(pin['copy']).read_bytes()).hexdigest(), pin['sha256'])
        self.assertEqual({path.parent for path in self.directory.rglob('private-key.pem')},
                         {self.registry.parent / series for series in self.identities})

    def test_native_worker_commit_uses_the_selected_series_over_shared_configuration(self):
        self.root()
        assignment = self.call('recruit', 'recipient', 'root', 'omp', 'kimi-code/k3', 'low',
                               self.repo, 'recipient-branch', self.checkouts / 'recipient', self.base)
        log = self.directory / 'recipient.jsonl'
        self.call('receiver', 'recipient', self.fixture, log)
        self.dispatch('dispatch-file', 'recipient-task', 'root', 'recipient', 'task', self.task)
        stream, native = self.accept('recipient')
        result = self.action(stream, git_commit=['worker.txt', 'worker change\n'])
        self.assertEqual(result['git_commit']['code'], 0, result)
        header = subprocess.run(
            ['git', '-C', assignment['workspace'], 'cat-file', '-p', 'HEAD'],
            check=True, text=True, capture_output=True, env=self.environment).stdout
        for field in ('author', 'committer'):
            self.assertIn(f"{field} Flip Baton - Kimi <{self.identities['kimi']['commitEmail']}> ", header)
        self.assertNotIn('fixture@example.invalid', header)
        self.finish(stream, 'The worker commit retained the selected series identity.')
        self.exited('recipient')
        controls.shutdown_fixture_owner(self)
        self.eventually(lambda: not self.process_rows())

    def credential_series(self, config):
        """The series of every GitHub credential helper. The repository is the one Git requests."""
        helpers = [shlex.split(config[f'GIT_CONFIG_VALUE_{index}'][1:])
                   for index in range(int(config['GIT_CONFIG_COUNT']))
                   if config[f'GIT_CONFIG_KEY_{index}'] == 'credential.https://github.com.helper']
        return [helper[helper.index('--series-key') + 1] for helper in helpers]

    def test_nested_receiver_selects_its_repository_and_series_over_the_inherited_ones(self):
        self.root()
        outer = self.call('recruit', 'outer', 'root', 'omp', 'gpt-6-astra', 'low',
                          self.repo, 'outer-branch', self.checkouts / 'outer', self.base)
        outer_log = self.directory / 'outer.jsonl'
        outer_endpoint = self.call('receiver', 'outer', self.fixture, outer_log)['endpoint']
        self.assertEqual(outer_endpoint[outer_endpoint.index('--repository') + 1],
                         'Flip-Engineering/baton')
        self.dispatch('dispatch-file', 'outer-task', 'root', 'outer', 'task', self.task)
        outer_stream, outer_native = self.accept('outer')
        self.assertEqual(outer_native['cwd'], outer['workspace'])
        # The inherited environment keeps the fixture's GitHub API.
        inherited = {**json.loads((self.directory / 'native-env.json').read_text()),
                     'NODE_OPTIONS': self.environment['NODE_OPTIONS']}
        self.assertEqual(self.credential_series(inherited), ['gpt'])

        flip_repo = self.directory / 'flip-repository'
        flip_repo.mkdir()
        for args in (['init', '-q', '-b', 'main'], ['config', 'user.name', 'Flip fixture'],
                     ['config', 'user.email', 'flip@example.invalid']):
            subprocess.run(['git', '-C', str(flip_repo), *args], env=self.environment,
                           check=True, capture_output=True)
        (flip_repo / 'seed.txt').write_text('flip seed\n')
        for args in (['add', 'seed.txt'], ['commit', '-q', '-m', 'Flip seed'],
                     ['remote', 'add', 'origin', 'https://github.com/flip-engineer/flip.git']):
            subprocess.run(['git', '-C', str(flip_repo), *args], env=self.environment,
                           check=True, capture_output=True)
        flip_base = subprocess.run(['git', '-C', str(flip_repo), 'rev-parse', 'HEAD'],
                                   env=self.environment, check=True, capture_output=True,
                                   text=True).stdout.strip()
        self.call('recruit', 'nested', 'outer', 'omp', 'kimi-code/k3', 'low',
                  flip_repo, 'nested-branch', self.checkouts / 'nested', flip_base, env=inherited)
        nested_log = self.directory / 'nested.jsonl'
        nested_endpoint = self.call('receiver', 'nested', self.fixture, nested_log,
                                    env=inherited)['endpoint']
        self.assertEqual(nested_endpoint[nested_endpoint.index('--repository') + 1],
                         'flip-engineer/flip')
        launched = self.call('dispatch-file', 'nested-task', 'outer', 'nested', 'task',
                             self.task, env=inherited)
        self.assertEqual(launched['state'], 'launched')
        nested_stream, nested_native = self.accept('nested')
        config = nested_native['gitConfig']
        pairs = {config[f'GIT_CONFIG_KEY_{index}']: config[f'GIT_CONFIG_VALUE_{index}']
                 for index in range(int(config['GIT_CONFIG_COUNT']))}
        self.assertEqual(nested_native['askpass'], 'false')
        self.assertEqual(self.credential_series(config), ['kimi'])
        self.assertFalse(any('Flip-Engineering/baton' in key for key in pairs), pairs)
        self.finish(nested_stream, 'The nested worker retained its assigned repository.')
        self.exited('nested')
        self.finish(outer_stream, 'The outer worker completed its fixture turn.')
        self.exited('outer')
        controls.shutdown_fixture_owner(self)
        self.eventually(lambda: not self.process_rows())

    def test_unmapped_recorded_model_refuses_configuration_before_launch(self):
        self.root()
        # The model is mapped while the Players are recruited and leaves the registry afterwards.
        registry = json.loads(self.registry.read_text())
        self.registry.write_text(json.dumps(
            {**registry, 'models': {**registry['models'], 'zai/glm-5.3-flash': 'kimi'}}))
        for session, harness in (('unmapped-receiver', 'omp'), ('unmapped-turn', 'muse')):
            self.call('recruit', session, 'root', harness, 'zai/glm-5.3-flash', 'low',
                      self.repo, session + '-branch', self.checkouts / session, self.base)
            self.call('connect', session, '', '')
        self.registry.write_text(json.dumps(registry))
        self.call('message', 'unmapped-input', 'root', 'unmapped-receiver', 'guidance', 'Continue.')
        refused = self.call('receiver', 'unmapped-receiver', self.fixture,
                            self.directory / 'unmapped.jsonl', ok=False)
        self.assertEqual(refused['code'], 2)
        self.assertIn('Series Git operation refused', refused['stderr'])
        self.assertIn('identity check failed for recorded model zai/glm-5.3-flash', refused['stderr'])
        self.assertIn('helper exited 1:', refused['stderr'])
        self.assertEqual(self.call('session', 'unmapped-receiver')['endpoint'], '')
        self.assertEqual([row['id'] for row in self.call('inbox', 'unmapped-receiver')], ['unmapped-input'])
        turn = self.call('dispatch-turn', 'unmapped-turn', 'muse-turn-1', self.fixture,
                         self.directory / 'muse.jsonl', self.task, ok=False)
        self.assertEqual(turn['code'], 2)
        self.assertIn('identity check failed for recorded model zai/glm-5.3-flash', turn['stderr'])
        self.assertIn('helper exited 1:', turn['stderr'])
        self.assertEqual(self.controls, [])
        self.assertEqual(self.call('turns', 'unmapped-turn'), [])

    def test_recruit_reports_the_requested_repository_and_github_lookup_cause(self):
        self.root()
        self.git('remote', 'set-url', 'origin', 'https://github.com/Flip-Engineering/flip.git')
        self.environment['BATON2_FIXTURE_REJECT_REPOSITORY'] = '/repos/Flip-Engineering/flip/installation'
        refused = self.call('recruit', 'wrong-repository', 'root', 'omp', 'gpt-6-astra', 'low',
                            self.repo, 'wrong-repository-branch', self.checkouts / 'wrong-repository', self.base,
                            ok=False, raw=True)
        self.assertIn('Flip-Engineering/flip', refused['stderr'])
        self.assertIn('account Flip-Engineering', refused['stderr'])
        self.assertIn('HTTP 404: Not Found', refused['stderr'])
        self.assertEqual(self.call('session', 'wrong-repository')['endpoint'], '')

if __name__ == '__main__':
    unittest.main()
