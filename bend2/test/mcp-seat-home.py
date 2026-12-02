"""Exercise the multi-database operator channel and its native Baton actions."""
import importlib.util
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
import uuid


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(os.environ.get('BATON_SEAT_CHANNEL', ROOT / 'bend2/scripts/mcp-seat-home.mjs'))
EXE = Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).resolve()


class Connection:
    def __init__(self, command, env, log):
        self.log = log
        self.stderr = log.open('ab')
        self.process = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=self.stderr, bufsize=0)
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.process.stdout, selectors.EVENT_READ)
        self.buffer = b''

    def send(self, **frame):
        self.process.stdin.write(json.dumps(dict(jsonrpc='2.0', **frame)).encode() + b'\n')

    def receive(self, seconds=15):
        end = time.monotonic() + seconds
        while b'\n' not in self.buffer:
            if not self.selector.select(max(0, end - time.monotonic())):
                raise TimeoutError(f'Timed out reading channel. See {self.log}')
            data = os.read(self.process.stdout.fileno(), 65536)
            if not data:
                raise EOFError(f'Channel closed. See {self.log}')
            self.buffer += data
        line, self.buffer = self.buffer.split(b'\n', 1)
        return json.loads(line)

    def start(self):
        self.send(id=1, method='initialize', params={'protocolVersion': '2024-11-05'})
        response = self.receive()
        assert response['result']['capabilities']['experimental'] == {'claude/channel': {}}
        self.send(method='notifications/initialized')
        self.send(id=2, method='tools/list')
        assert self.receive()['result']['tools'][0]['name'] == 'baton2_seat_action'
        ping = self.receive()
        assert ping['method'] == 'ping'
        self.send(id=ping['id'], result={})

    def close(self):
        if self.process.stdin.closed:
            return
        self.process.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.selector.close()
        self.process.stdout.close()
        self.stderr.close()


class McpSeatHome(unittest.TestCase):
    def setUp(self):
        self.assertTrue(EXE.is_file(), f'Build the coordinator at {EXE} or set BATON2_EXE')
        self.assertTrue(SCRIPT.is_file(), f'Baton is missing its seat-home MCP entry: {SCRIPT}')
        fixture_root = ROOT / '.scratch/bend2'
        fixture_root.mkdir(parents=True, exist_ok=True)
        self.directory = Path(tempfile.mkdtemp(prefix='mcp-seat-home-', dir=fixture_root))
        self.addCleanup(lambda: print(f'Fixture evidence: {self.directory}'))
        self.env = dict(os.environ)
        for key in ('BATON_SESSION', 'BATON_DATABASE', 'BATON_ATTEMPT_DIRECTORY', 'BATON_MCP_INPUT'):
            self.env.pop(key, None)
        self.home = self.directory / 'seats'
        self.home.mkdir()
        self.cursor = self.directory / 'cursor.json'
        self.transcript = self.directory / 'operator.jsonl'
        self.socket = self.directory / 'operator.sock'

    def coord(self, database, *args, input=None):
        run = subprocess.run([str(EXE), str(database), *args], input=input, env=self.env,
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return json.loads(run.stdout)

    def seat(self, name):
        checkout = self.home / name
        subprocess.run(['git', 'init', '-q', str(checkout)], check=True, env=self.env)
        database = checkout / '.git/baton2/orchestra.db'
        database.parent.mkdir(mode=0o700)
        self.coord(database, 'attach', 'operator', 'operator', '', '')
        self.addCleanup(subprocess.run, [str(EXE), '--instance-shutdown', str(database)],
                        env=self.env, capture_output=True, timeout=30)
        self.coord(database, 'role', 'operator', 'operator')
        self.player(database, f'{name}-live')
        return database

    def player(self, database, player, harness='omp', native=None):
        self.coord(database, 'attach', player, harness, native or f'native-{player}', '')
        self.coord(database, 'role', player, 'principal-conductor')
        self.coord(database, 'agent-contextual-input', 'operator', input=json.dumps(
            ['send', player, '--kind', 'task', '--text', 'Exercise the operator channel.']))

    def follow(self):
        command = ['node', str(SCRIPT), '--follow', str(self.home), str(EXE), 'operator',
                   str(self.cursor), str(self.socket)]
        with (self.directory / 'follower.log').open('ab') as output:
            follower = subprocess.Popen(command, env=self.env, stdout=output, stderr=subprocess.STDOUT)
        def stop():
            if follower.poll() is None:
                follower.terminate()
                follower.wait(timeout=15)
        self.addCleanup(stop)
        self.wait(lambda: self.socket.exists() and self.cursor.exists()
                  and json.loads(self.cursor.read_text()).get('initialized'))
        return stop

    def start(self):
        command = ['node', str(SCRIPT), '--bridge', str(self.transcript), 'node', str(SCRIPT),
                   '--connect', str(self.socket)]
        connection = Connection(command, self.env, self.directory / 'channel.stderr')
        self.addCleanup(connection.close)
        connection.start()
        return connection

    def wait(self, predicate):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.025)
        self.fail('Timed out waiting for fixture evidence')

    def record(self, event):
        event_id = event['params']['meta']['baton_event']
        frame = {'type': 'user', 'isMeta': True, 'origin': {'kind': 'channel', 'server': 'baton-seats'},
                 'message': {'content': f'<channel source="baton-seats" baton_event="{event_id}">\n'
                                        + event['params']['content'] + '\n</channel>'}}
        with self.transcript.open('a') as stream:
            stream.write(json.dumps(frame) + '\n')

    def test_report_and_full_question_across_an_operator_restart(self):
        alpha = self.seat('alpha')
        beta = self.seat('beta')
        self.coord(alpha, 'as', 'alpha-live', 'report', 'Old history.')
        stop_follower = self.follow()
        root = self.start()
        body = 'Live report.\n' + 'λ🙂' * 500
        self.coord(alpha, 'as', 'alpha-live', 'report', body)
        report = root.receive()
        self.assertEqual(report['method'], 'notifications/claude/channel')
        self.assertIn(body, report['params']['content'])
        self.record(report)
        root.close()

        self.coord(beta, 'as', 'beta-live', 'knowledge', 'record', '--kind', 'question',
                   '--claim', 'Which release?', '--evidence', 'Path with two\nlines.', '--limits', 'Test scope only.')
        self.wait(lambda: json.loads(self.cursor.read_text())['databases'][str(beta)].get('pending'))
        stop_follower()
        self.follow()
        resumed = self.start()
        question = resumed.receive()
        self.assertEqual(question['method'], 'notifications/claude/channel')
        self.assertIn('Which release?\n\nEvidence:\nPath with two\nlines.\n\nLimits:\nTest scope only.',
                      question['params']['content'])
        self.record(question)
        self.wait(lambda: all(not entry.get('pending') for entry in json.loads(self.cursor.read_text())['databases'].values()))
        with self.assertRaises(TimeoutError):
            resumed.receive(0.5)
        self.assertEqual(len(self.transcript.read_text().splitlines()), 2)

    def test_baton_action_selects_newest_open_assignment_and_takes_complete_input(self):
        database = self.seat('alpha')
        self.player(database, 'newest')
        self.follow()
        root = self.start()
        text = 'Review this message.\n' + 'λ🙂' * 2000
        root.send(id=3, method='tools/call', params={'name': 'baton2_seat_action', 'arguments': {
            'database': str(database), 'verb': 'guide', 'text': text}})
        response = root.receive()
        self.assertEqual(response['id'], 3, response)
        self.assertFalse(response['result']['isError'], response)
        with sqlite3.connect(database) as db:
            rows = db.execute("SELECT recipient,body FROM messages WHERE kind='guidance'").fetchall()
        self.assertEqual(rows, [('newest', text)])
        self.coord(database, 'as', 'newest', 'finish', 'Ready for review.')
        with sqlite3.connect(database) as db:
            request = db.execute("SELECT id FROM messages WHERE kind='completion-request'").fetchone()[0]
        root.send(id=4, method='tools/call', params={'name': 'baton2_seat_action', 'arguments': {
            'database': str(database), 'verb': 'confirm'}})
        while (response := root.receive()).get('id') != 4:
            pass
        self.assertFalse(response['result']['isError'], response)
        with sqlite3.connect(database) as db:
            confirmed = db.execute("SELECT recipient,body FROM messages WHERE kind='completion-confirmed'").fetchall()
        self.assertEqual(confirmed, [('newest', request)])

    def test_new_seat_is_discovered_from_the_worktree_changes(self):
        self.follow()
        root = self.start()
        # Git can resolve the enclosing checkout while a seat's Git directory
        # is being populated. That database belongs outside this seat home.
        (self.home / 'partial' / '.git').mkdir(parents=True)
        database = self.seat('new-seat')
        self.coord(database, 'as', 'new-seat-live', 'report', 'First output from a new seat.')
        while True:
            event = root.receive()
            self.assertEqual(event['method'], 'notifications/claude/channel')
            self.assertIn(str(database), event['params']['content'])
            if 'First output from a new seat.' in event['params']['content']:
                break

    def test_follower_restart_reconnects_a_running_operator_without_reinjecting(self):
        database = self.seat('alpha')
        stop_follower = self.follow()
        root = self.start()
        self.coord(database, 'as', 'alpha-live', 'report', 'Before the follower restarted.')
        event = root.receive()
        self.assertIn('Before the follower restarted.', event['params']['content'])
        stop_follower()
        self.record(event)
        self.follow()
        self.wait(lambda: not json.loads(self.cursor.read_text())['databases'][str(database)].get('pending'))
        self.coord(database, 'as', 'alpha-live', 'report', 'After the follower restarted.')
        event = root.receive()
        self.assertIn('After the follower restarted.', event['params']['content'])

    def test_native_ends_are_replayed_after_the_attempt_changes_during_a_restart(self):
        database = self.seat('alpha')
        with sqlite3.connect(database) as db:
            db.execute("INSERT INTO executions VALUES('alpha-live','first','retained','','running','')")
        stop_follower = self.follow()
        stop_follower()
        with sqlite3.connect(database) as db:
            db.execute("UPDATE executions SET phase='exited',status='exit 7'")
            db.execute("UPDATE executions SET id='second',phase='running',status=''")
        self.follow()
        root = self.start()
        event = root.receive()
        self.assertIn('native-ended', event['params']['content'])
        self.assertIn('exit 7', event['params']['content'])
        self.record(event)
        with self.assertRaises(TimeoutError):
            root.receive(0.5)

    @unittest.skipUnless(os.environ.get('BATON_SEAT_TEST_CLAUDE_CONFIG'), 'requires a logged-in Claude Code test route')
    def test_two_real_native_seats_deliver_once_to_a_resumed_claude_operator(self):
        spec = importlib.util.spec_from_file_location('native_root', ROOT / 'bend2/scripts/accept-root-day.py')
        native_root = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(native_root)
        config_dir = Path(os.environ['BATON_SEAT_TEST_CLAUDE_CONFIG']).resolve()
        claude = shutil.which('claude')
        self.assertIsNotNone(claude)
        self.env.pop('CLAUDECODE', None)
        self.env.update(CLAUDE_CONFIG_DIR=str(config_dir), TERM='xterm-256color')
        root_id = str(uuid.uuid4())
        root_transcript = config_dir / 'projects' / re.sub(r'[^a-zA-Z0-9-]', '-', str(ROOT)) / (root_id + '.jsonl')
        root_transcript.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        mcp = json.dumps({'mcpServers': {'baton-seats': {'command': shutil.which('node'), 'args': [
            str(SCRIPT), '--bridge', str(root_transcript), shutil.which('node'), str(SCRIPT),
            '--connect', str(self.socket)]}}})

        def launch(mode):
            log = self.directory / f'claude-{mode}.terminal'
            debug = self.directory / f'claude-{mode}.debug'
            terminal = native_root.Terminal([claude, f'--{mode}', root_id, '--model', 'haiku',
                                             '--strict-mcp-config', '--mcp-config', mcp,
                                             '--dangerously-load-development-channels', 'server:baton-seats',
                                             '--ax-screen-reader', '--debug-file', str(debug)], log, self.env)
            def stop():
                if terminal.poll() is None:
                    native_root.kill_tree(terminal, self.directory / f'claude-{mode}.exit.json')
            self.addCleanup(stop)
            return stop

        def native_seat(database, name, native_id, action):
            argv = shlex.join([str(EXE), str(database), 'as', name, *action])
            prompt = f'Execute this exact command one time with Bash and then reply OK.\n{argv}'
            log = self.directory / f'{name}.native.jsonl'
            with log.open('wb') as output:
                finished = subprocess.run([claude, '-p', '--session-id', native_id, '--model', 'haiku',
                                           '--allowedTools', 'Bash', '--strict-mcp-config', '--verbose',
                                           '--output-format', 'stream-json', prompt], cwd=database.parents[2],
                                          env=self.env, stdout=output, stderr=subprocess.STDOUT, timeout=90)
            self.assertEqual(finished.returncode, 0, f'Native seat exit {finished.returncode}. See {log}')

        def received():
            return [row['message']['content'] for row in native_root.events(root_transcript)
                    if row.get('type') == 'user' and row.get('origin') == {'kind': 'channel', 'server': 'baton-seats'}]

        alpha = self.seat('alpha')
        beta = self.seat('beta')
        alpha_native = str(uuid.uuid4())
        beta_native = str(uuid.uuid4())
        self.player(alpha, 'native-report', 'claude-code', alpha_native)
        self.player(beta, 'native-question', 'claude-code', beta_native)
        self.follow()
        stop_first = launch('session-id')
        self.wait(lambda: (self.directory / 'claude-session-id.terminal').exists()
                  and b'Claude Code' in (self.directory / 'claude-session-id.terminal').read_bytes())
        native_seat(alpha, 'native-report', alpha_native, ['report', 'Native seat alpha report.'])
        self.wait(lambda: any('Native seat alpha report.' in body for body in received()))
        stop_first()
        native_seat(beta, 'native-question', beta_native, ['knowledge', 'record', '--kind', 'question', '--claim',
                                              'Native seat beta question?', '--evidence', 'The fixture path.',
                                              '--limits', 'The test directory.'])
        launch('resume')
        self.wait(lambda: any('Native seat beta question?' in body for body in received()))
        self.wait(lambda: all(not entry.get('pending') for entry in json.loads(self.cursor.read_text())['databases'].values()))
        events = received()
        self.assertEqual(len(events), 2, events)
        self.assertIn('Native seat alpha report.', events[0])
        self.assertIn('Native seat beta question?', events[1])
        self.assertIn('The fixture path.', events[1])
        self.assertIn('The test directory.', events[1])
        (self.directory / 'native-result.json').write_text(json.dumps(
            {'transcript': str(root_transcript), 'report': 1, 'question': 1, 'events': len(events)}) + '\n')


if __name__ == '__main__':
    unittest.main()
