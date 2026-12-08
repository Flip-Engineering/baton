"""Check the Vibe app-server contract and the packaged subscription reader."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CLIENT = ROOT / 'bend2/scripts/vibe-client.mjs'
MODEL = 'deepseek-v4-1-flash-1017'


def fake_server():
    def write(obj):
        print(json.dumps({'jsonrpc': '2.0', **obj}), flush=True)

    session = {'id': 'vibe-native-1', 'model': MODEL, 'reasoningEffort': 'high',
               'cwd': os.getcwd(), 'tokenUsage': {'inputTokens': 23, 'outputTokens': 5}}

    def check_callback(tool, owner, expected, choices=('approve', 'deny')):
        callback = {'id': 'history-entry', 'callbackId': 'approval-' + tool, 'sessionId': owner,
                    'detail': {'kind': 'approval', 'choices': choices,
                               'effect': {'kind': 'tool', 'toolName': tool}}}
        write({'id': 'server-request', 'method': 'callback/call', 'params': {'callback': callback}})
        ack = json.loads(sys.stdin.readline())
        assert ack['id'] == 'server-request'
        assert ack['result'] == {'callbackId': callback['callbackId'], 'accepted': expected}
        if expected:
            grant = json.loads(sys.stdin.readline())
            assert grant['method'] == 'callback/result'
            assert grant['params'] == {'sessionId': owner, 'result': {'callbackId': callback['callbackId'],
                                      'output': {'type': 'approval', 'decision': {'type': 'approve'}}}}
            write({'id': grant['id'], 'result': {'accepted': True}})

    for line in sys.stdin:
        frame = json.loads(line)
        method = frame['method']
        params = frame['params']
        if method == 'initialized':
            continue
        if method == 'initialize':
            if 'TEST_CALLBACKS' in os.environ:
                expected = ['approval'] if os.environ['TEST_CALLBACKS'] == 'bound' else []
                assert params['capabilities']['callbackKinds'] == expected
            result = {}
        elif method in ('session/start', 'session/resume'):
            assert params['agentConfig']['cwd'] == os.getcwd()
            if 'EXPECTED_MCP_COMMAND' in os.environ:
                server = params['agentConfig']['mcpServers'][0]
                assert server['command'] == os.environ['EXPECTED_MCP_COMMAND']
                assert server['args'] == []
            if method == 'session/resume':
                assert params['sessionId'] == session['id']
            else:
                assert params['sessionOnly'] is True
                if params['kind'] == 'normal':
                    assert params['model'] == MODEL and params['reasoningEffort'] == 'high'
            result = {'state': {'session': session}}
        elif method == 'account/read':
            assert params['sessionId'] == session['id']
            account = {'plan': {'title': 'Pro'}, 'apiKey': {'key': 'private-fixture-key'}}
            if os.environ.get('MONTHLY') != 'missing':
                account['budget'] = {'usagePercentage': float(os.environ.get('MONTHLY', 0)),
                                     'resetAt': '2027-01-01T00:00:00Z',
                                     'paygEnabled': os.environ.get('OVERAGE') == 'on'}
            result = {'account': account}
        elif method == 'config/read':
            result = {'config': {'apiKey': 'private-fixture-key',
                                 'models': [{'alias': MODEL, 'name': MODEL, 'thinkingLevels': ['high']}]}}
        elif method == 'session/ready/wait':
            assert params['integrations'] is True
            result = {'ready': True}
        elif method == 'turn/start':
            content = params['message']
            assert len(content) == 1 and content[0]['type'] == 'text'
            if 'TEST_CALLBACKS' in os.environ:
                has_worker = os.environ['TEST_CALLBACKS'] == 'bound'
                check_callback('mcp_baton.report', session['id'], has_worker)
                check_callback('mcp_baton.inbox', 'another-session', False)
                check_callback('mcp_baton.commit', session['id'], False, ['deny'])
                check_callback('file_system.bash', session['id'], False)
            turn = {'id': 'turn-1', 'status': 'completed', 'finalAnswer': content[0]['text']}
            write({'method': 'turn/completed', 'params': {'sessionId': 'another-seat', 'turn': {**turn, 'finalAnswer': 'wrong'}}})
            if os.environ.get('REFUSAL'):
                turn.update(status='failed', error={'code': 'usage_limit', 'message': 'Monthly allowance used'})
            write({'method': 'turn/completed', 'params': {'sessionId': session['id'], 'turn': turn}})
            result = {'turn': {'id': 'turn-1'}}
        elif method == 'session/read':
            result = {'state': {'session': session, 'history': []}}
        else:
            raise ValueError(method)
        write({'id': frame['id'], 'result': result})


class Vibe(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.command = self.root / 'vibe'
        self.command.write_text('#!/bin/sh\nexit 99\n')
        self.command.chmod(0o755)
        server = self.root / 'vibe-app-server'
        server.write_text('#!/bin/sh\nexec ' + shlex.join([sys.executable, str(Path(__file__).resolve()), 'server']) + '\n')
        server.chmod(0o755)

    def invoke(self, *args, stdin='', env=None, code=0):
        run = subprocess.run(args, cwd=self.root, input=stdin, text=True, capture_output=True,
                             timeout=30, env=os.environ | (env or {}))
        self.assertEqual(run.returncode, code, (run.stdout, run.stderr))
        self.assertNotIn('private-fixture-key', run.stdout + run.stderr)
        return [json.loads(line) for line in run.stdout.splitlines() if line]

    def test_start_resume_and_terminal_refusal(self):
        for native in ('', 'vibe-native-1'):
            args = ['node', CLIENT, 'turn', self.command, MODEL, 'high', native]
            prompt = 'first line\nsecond line 🏔'
            opening, answer = self.invoke(*args, stdin=prompt)
            self.assertEqual((opening['id'], answer['model'], answer['result']), ('vibe-native-1', MODEL, prompt))
            self.assertEqual(answer['usage']['inputTokens'], 23)
        _, refusal = self.invoke(*args, stdin=prompt, env={'REFUSAL': 'yes'}, code=1)
        self.assertTrue(refusal['is_error'])
        self.assertEqual(refusal['code'], 'usage_limit')

    def test_account_and_catalog(self):
        models, = self.invoke('node', CLIENT, 'models', self.command)
        self.assertEqual(models['models'][0]['alias'], MODEL)
        for percentage, payg, exhausted in [('0', 'off', False), ('100', 'off', True), ('110', 'on', False)]:
            quota, = self.invoke('node', CLIENT, 'quota', self.command, '1796238000000',
                                 env={'MONTHLY': percentage, 'OVERAGE': payg})
            self.assertEqual(quota['state'], 'read')
            self.assertEqual(quota['windows'], [{'window': 'monthly', 'usedPercent': float(percentage),
                                                 'resetsAt': 1798761600000, 'exhausted': exhausted}])
        missing, = self.invoke('node', CLIENT, 'quota', self.command, '100', env={'MONTHLY': 'missing'})
        self.assertEqual(missing['state'], 'unreadable')
        self.assertNotIn('windows', missing)

    def test_only_the_bound_worker_can_approve_its_own_callbacks(self):
        context = {key: 'fixture' for key in
                   ('BATON_DATABASE', 'BATON_SESSION', 'BATON_ATTEMPT_DIRECTORY', 'BATON_COORDINATOR')}
        for mode in ('bound', 'unbound'):
            with self.subTest(mode=mode):
                env = context | {'TEST_CALLBACKS': mode}
                if mode == 'unbound':
                    env['BATON_ATTEMPT_DIRECTORY'] = ''
                _, answer = self.invoke('node', CLIENT, 'turn', self.command, MODEL, 'high', stdin='ready', env=env)
                self.assertEqual(answer['result'], 'ready')

    def test_sibling_mcp_launcher_keeps_the_subscription_account_separate(self):
        launcher = self.root / 'baton-mcp'
        launcher.write_text('#!/bin/sh\nexit 99\n')
        launcher.chmod(0o755)
        context = {key: 'fixture' for key in
                   ('BATON_DATABASE', 'BATON_SESSION', 'BATON_ATTEMPT_DIRECTORY', 'BATON_COORDINATOR')}
        _, answer = self.invoke('node', CLIENT, 'turn', self.command, MODEL, 'high',
                                stdin='ready', env=context | {'EXPECTED_MCP_COMMAND': str(launcher)})
        self.assertEqual(answer['result'], 'ready')

    @unittest.skipUnless(os.getenv('BATON2_USAGE_READ'), 'native usage reader supplied by the build')
    def test_native_reader_selects_profile(self):
        profile = self.root / 'Mistral Pro'
        profile.mkdir()
        document, = self.invoke(os.environ['BATON2_USAGE_READ'], 'mistral', 'vibe-home:' + str(profile), self.command,
                                env={'EXPECTED_VIBE_PROFILE': str(profile)})
        self.assertEqual((document['provider'], document['state'], document['windows'][0]['window']),
                         ('mistral', 'read', 'monthly'))


if __name__ == '__main__':
    if sys.argv[1:] == ['server']:
        if 'EXPECTED_VIBE_PROFILE' in os.environ:
            assert os.environ['VIBE_HOME'] == os.environ['EXPECTED_VIBE_PROFILE']
        fake_server()
    else:
        unittest.main()
