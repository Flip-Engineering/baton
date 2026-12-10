"""Integration test for the Bend2 Channels MCP Conductor adapter."""
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest

import fixture_teardown

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = pathlib.Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2'))
MCP_SCRIPT = ROOT / 'bend2/scripts/mcp-conductor.mjs'


def send_mcp(proc, msg):
    body = json.dumps(msg).encode()
    proc.stdin.write(body + b'\n')
    proc.stdin.flush()


_mcp_buf = {}

def read_mcp(proc, handle_ping=True):
    """Read one newline-delimited MCP message, as the native Claude client does."""
    fd = proc.stdout.fileno()
    if fd not in _mcp_buf:
        os.set_blocking(fd, True)
        _mcp_buf[fd] = b''
    buf = _mcp_buf[fd]
    while b'\n' not in buf:
        chunk = os.read(fd, 4096)
        if not chunk:
            raise EOFError('MCP server closed stdout')
        buf += chunk
    body, rest = buf.split(b'\n', 1)
    _mcp_buf[fd] = rest
    message = json.loads(body)
    if handle_ping and message.get('method') == 'ping':
        send_mcp(proc, {'jsonrpc': '2.0', 'id': message['id'], 'result': {}})
        return read_mcp(proc)
    return message


class McpRoot(unittest.TestCase):
    def setUp(self):
        if not EXE.exists():
            self.skipTest(f'Coordinator not built at {EXE}')
        self.temp = pathlib.Path(tempfile.mkdtemp(dir=ROOT / '.scratch/bend2'))
        self.keep_temp = False
        self.mcp_output = []
        self.addCleanup(self.cleanup_temp)
        self.repo = self.temp / 'repository'
        self.repo.mkdir()
        self.checkouts = self.temp / 'checkouts'
        self.checkouts.mkdir()
        for argv in (['init', '-q', '-b', 'main'], ['config', 'user.email', 'fixture@example.invalid'],
                     ['config', 'user.name', 'MCP root fixture']):
            subprocess.run(['git', '-C', str(self.repo), *argv], check=True, capture_output=True)
        (self.repo / 'seed.txt').write_text('seed\n')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'seed.txt'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '-m', 'seed'],
                       check=True, capture_output=True)
        self.base = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'],
                                   check=True, capture_output=True, text=True).stdout.strip()
        self.db = self.temp / 'state.db'
        self.addCleanup(self.shutdown_instance)

    def cleanup_temp(self):
        if self.keep_temp:
            print(f'MCP fixture state preserved at {self.temp}')
            return
        shutil.rmtree(self.temp)

    def shutdown_instance(self):
        try:
            fixture_teardown.shut_down(EXE, self.db, self.temp)
        except AssertionError as error:
            self.keep_temp = True
            raise AssertionError(f'{error}; MCP output={self.mcp_output!r}; '
                                 f'fixture state preserved at {self.temp}') from error

    def register(self, name, parent, harness, model, effort, workspace=None, branch=None, base=None):
        """Recruit the session into this suite's fixture repository."""
        return self.coord('recruit', name, parent, harness, model, effort, str(self.repo),
                          branch or (name + '-branch'), str(self.checkouts / name), self.base)

    def coord(self, *args, ok=True):
        p = subprocess.run(
            [str(EXE), str(self.db), *args],
            text=True, capture_output=True,
        )
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def start_mcp(self, session='root', script=MCP_SCRIPT, inherited_attempt=None):
        selected = None
        if self.db.exists():
            with sqlite3.connect(self.db) as database:
                selected = database.execute('SELECT id FROM sessions WHERE id=?', (session,)).fetchone()
        if selected is None:
            self.coord('attach', session, 'claude-code', 'fixture-native-' + session, '')
        env = dict(os.environ)
        for name in ('BATON_ATTEMPT_DIRECTORY', 'BATON_MCP_INPUT', 'CODEX_THREAD_ID'):
            env.pop(name, None)
        if inherited_attempt is not None:
            env['BATON_ATTEMPT_DIRECTORY'] = str(inherited_attempt)
        proc = subprocess.Popen(
            ['node', str(script), str(self.db), str(EXE), '--session', session],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env,
        )
        def cleanup():
            stdout_fd = proc.stdout.fileno()
            _mcp_buf.pop(stdout_fd, None)
            if proc.poll() is None:
                proc.terminate()
            stdout, stderr = proc.communicate()
            self.mcp_output.append({
                'stdout': stdout.decode(errors='replace'),
                'stderr': stderr.decode(errors='replace'),
            })
        self.addCleanup(cleanup)
        return proc

    def initialize(self, proc):
        send_mcp(proc, {
            'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
            'params': {
                'protocolVersion': '2024-11-05',
                'capabilities': {},
                'clientInfo': {'name': 'test', 'version': '0.0.1'},
            },
        })
        resp = read_mcp(proc)
        return resp

    def activate(self, proc):
        send_mcp(proc, {'jsonrpc': '2.0', 'method': 'notifications/initialized'})
        send_mcp(proc, {'jsonrpc': '2.0', 'id': 'channel-tools', 'method': 'tools/list'})
        self.assertEqual(read_mcp(proc)['id'], 'channel-tools')
        ready = read_mcp(proc, handle_ping=False)
        self.assertEqual((ready['id'], ready['method']), ('conductor-channel-ready', 'ping'))
        send_mcp(proc, {'jsonrpc': '2.0', 'id': ready['id'], 'result': {}})

    def test_initialize_advertises_channel_capability(self):
        proc = self.start_mcp()
        resp = self.initialize(proc)
        self.assertEqual(resp['result']['capabilities']['experimental'], {'claude/channel': {}})
        self.assertEqual(resp['result']['serverInfo']['name'], 'baton-conductor')

    def tool(self, proc, name, arguments=None, ok=True):
        send_mcp(proc, {'jsonrpc': '2.0', 'id': name, 'method': 'tools/call',
                        'params': {'name': name, 'arguments': arguments or {}}})
        result = read_mcp(proc)
        while 'method' in result:
            result = read_mcp(proc)
        self.assertEqual(result['id'], name)
        if ok:
            self.assertNotIn('isError', result['result'], result)
        else:
            return result['result']
        return json.loads(result['result']['content'][0]['text'])

    def without_usage_announcements(self, rows):
        """Rows without the usage-read announcements (#1025). Admission of the
        root reads its provider account's usage, and on a host whose account
        cannot be read the root reports that, as receive.py also allows."""
        kept = [row for row in rows if not row['id'].startswith('usage-read:')]
        self.assertTrue(all(row['body'].startswith('usage read ') for row in rows if row not in kept), rows)
        return kept

    def native_reads(self):
        with sqlite3.connect(self.db) as connection:
            connection.row_factory = sqlite3.Row
            if not connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='message_reads'").fetchone():
                return []
            return [dict(row) for row in connection.execute(
                'SELECT * FROM message_reads ORDER BY attempt,message')]

    def process_record(self, pid):
        stat = pathlib.Path('/proc') / str(pid) / 'stat'
        if stat.exists():
            fields = stat.read_text().rsplit(')', 1)[1].split()
            return {'pid': pid, 'parent': int(fields[1]), 'birth': fields[19]}
        result = subprocess.run(['/bin/ps', '-p', str(pid), '-o', 'ppid=',
                                 '-o', 'lstart=', '-o', 'stat='],
                                check=True, capture_output=True, text=True)
        found = re.fullmatch(r'\s*(\d+)\s+(.+?)\s+(\S+)\s*', result.stdout)
        self.assertIsNotNone(found, result)
        return {'pid': pid, 'parent': int(found[1]), 'birth': found[2]}

    def connected_claude(self):
        self.coord('attach', 'root', 'claude-code', 'retained-claude-native', '')
        self.coord('role', 'root', 'principal-conductor')
        self.coord('attach', 'operator', 'terminal', '', '')
        self.coord('role', 'operator', 'operator')
        self.register('foreign', 'root', 'omp', 'model', 'low')
        self.coord('message', 'connected-owned', 'operator', 'root', 'guidance',
                   '\ufeffComplete connected input.\nλ🙂\nFinal spaces  \n')
        self.coord('message', 'connected-foreign', 'root', 'foreign', 'guidance',
                   'Complete foreign input.\n')
        proc = self.start_mcp()
        self.initialize(proc)
        self.activate(proc)
        return proc

    def native_event(self, event, prompt, **fields):
        result = subprocess.run(['node', str(MCP_SCRIPT), str(self.db), str(EXE),
            '--session', 'root', '--native-event'], input=json.dumps({
                'hook_event_name': event, 'session_id': 'retained-claude-native',
                'prompt_id': prompt, **fields}), capture_output=True, text=True)
        return result

    def test_native_claude_stop_events_leave_recorded_reads_unchanged(self):
        proc = self.connected_claude()
        self.assertEqual(self.native_event('PreToolUse', 'failed-prompt').returncode, 0)
        self.tool(proc, 'baton2_inbox')
        failed = self.native_reads()[0]
        failure = self.native_event('StopFailure', 'failed-prompt', error='rate_limit',
            error_details='Complete native failure.\nλ🙂\nFinal spaces  ',
            last_assistant_message='API Error: rate limit')
        self.assertEqual(failure.returncode, 0, failure.stderr)
        stopped = self.native_event('Stop', 'failed-prompt', last_assistant_message='Complete.')
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertEqual(self.native_reads()[0], failed)
        self.assertTrue(failed['attempt'].endswith(':failed-prompt'), failed)
        self.assertIsNone(json.loads(self.coord('delivery', 'connected-owned'))['receipt'])
        proc.terminate()
        proc.wait()
        stderr = proc.stderr.read()
        observed = [json.loads(line)['event'] for line in stderr.decode().splitlines()
                    if line.startswith('{') and json.loads(line).get('type') == 'claudeNativeTurn']
        self.assertEqual(next(event for event in observed if event['hook_event_name'] == 'StopFailure'),
            {'hook_event_name': 'StopFailure', 'session_id': 'retained-claude-native',
             'prompt_id': 'failed-prompt', 'error': 'rate_limit',
             'error_details': 'Complete native failure.\nλ🙂\nFinal spaces  ',
             'last_assistant_message': 'API Error: rate limit'})

    def test_native_claude_events_keep_the_connection_fence(self):
        proc = self.connected_claude()
        self.assertEqual(self.native_event('PreToolUse', 'fenced-prompt').returncode, 0)
        self.tool(proc, 'baton2_inbox')
        original = self.native_reads()
        selected = json.loads(self.coord('session', 'root'))
        self.coord('connect', 'root', 'changed-native', selected['endpoint'])
        changed = self.native_event('Stop', 'fenced-prompt')
        self.assertNotEqual(changed.returncode, 0, changed)
        self.assertEqual(self.native_reads(), original)

    def test_connected_claude_records_only_its_complete_read_set(self):
        proc = self.connected_claude()
        self.assertEqual(self.native_reads(), [])
        self.tool(proc, 'baton2_inbox', {'index': True})
        refused = self.tool(proc, 'baton2_delivery', {'id': 'connected-foreign'}, ok=False)
        self.assertTrue(refused.get('isError'), refused)
        self.assertIn('was not returned by this active root channel', refused['content'][0]['text'])
        self.assertEqual(self.native_reads(), [])
        inbox = self.tool(proc, 'baton2_inbox')
        self.assertEqual([(row['id'], row['body']) for row in inbox],
                         [('connected-owned', '\ufeffComplete connected input.\nλ🙂\nFinal spaces  \n')])
        before = self.native_reads()
        self.assertEqual(len(before), 1, before)
        self.assertEqual((before[0]['message'], before[0]['recipient'], before[0]['native']),
                         ('connected-owned', 'root', 'retained-claude-native'))
        self.assertTrue(before[0]['attempt'].startswith('claude-mcp:'), before)
        identity = json.loads(before[0]['identity'])
        self.assertEqual(identity[0], 'claude-mcp')
        self.assertIsNone(before[0]['handled'])
        endpoint = json.loads(self.coord('session', 'root'))['endpoint']
        copied = {'database': str(self.db.resolve()), 'coordinator': str(EXE.resolve()),
                  'session': 'root', 'native': 'retained-claude-native', 'endpoint': endpoint,
                  'socket': json.loads(endpoint)[-1], 'connection': identity[2], 'ready': True,
                  'bridge': {'pid': identity[3], 'parent': identity[5], 'birth': identity[4]},
                  'client': {'pid': identity[5], 'parent': os.getppid(), 'birth': identity[6]}}
        outside = subprocess.run(['node', str(MCP_SCRIPT), str(self.db), str(EXE),
            '--session', 'root', '--input-witness', json.dumps(copied)], capture_output=True, text=True)
        self.assertEqual(outside.returncode, 2, outside)
        self.assertEqual(json.loads(outside.stderr.splitlines()[0])['error'], 'handling-context')
        self.assertEqual(outside.stdout, '')
        self.assertEqual(self.native_reads(), before)
        forged = dict(copied, bridge=self.process_record(os.getpid()),
                      client=self.process_record(os.getppid()))
        env = dict(os.environ, BATON_SESSION='root', BATON_DATABASE=str(self.db),
                   BATON_MCP_INPUT=json.dumps(forged))
        for name in ('BATON_ATTEMPT_DIRECTORY', 'CODEX_THREAD_ID'):
            env.pop(name, None)
        sibling = subprocess.run([str(EXE), str(self.db), 'as', 'root', 'read', 'connected-owned'],
                                 env=env, capture_output=True, text=True)
        self.assertEqual(sibling.returncode, 2, sibling)
        self.assertIn('socket belongs to a different MCP process', sibling.stderr)
        self.assertEqual(self.native_reads(), before)
        self.assertIsNone(json.loads(self.coord('delivery', 'connected-owned'))['receipt'])
        self.coord('message', 'connected-unread', 'operator', 'root', 'guidance',
                   'Arrived after the complete read.')
        # The earlier inbox read already recorded the complete read; reading the
        # late input records only it.
        late = self.tool(proc, 'baton2_delivery', {'id': 'connected-unread'})
        self.assertEqual(late['id'], 'connected-unread')
        self.assertEqual({row['message'] for row in self.native_reads()},
                         {'connected-owned', 'connected-unread'})
        self.assertTrue(all(row['handled'] is None for row in self.native_reads()))
        self.assertIsNone(json.loads(self.coord('delivery', 'connected-owned'))['receipt'])
        self.assertEqual(json.loads(self.coord('delivery', 'connected-owned'))['nativeInputStatus']['read'],
                         'recorded')
        self.assertIsNone(json.loads(self.coord('delivery', 'connected-foreign'))['receipt'])

    def test_history_from_another_connection_preserves_the_delivered_wake(self):
        body = 'Verify the original recipient.\nλ🙂  '
        self.coord('attach', 'root', 'claude-code', 'history-native', '')
        self.coord('role', 'root', 'principal-conductor')
        self.coord('attach', 'operator', 'terminal', '', '')
        self.coord('role', 'operator', 'operator')
        self.coord('message', 'history-wake', 'operator', 'root', 'guidance', body)
        receiver = self.start_mcp()
        self.initialize(receiver)
        self.activate(receiver)
        notice = read_mcp(receiver)
        self.assertEqual(notice['method'], 'notifications/claude/channel')
        self.assertIn(body, notice['params']['content'])

        observer = self.start_mcp()
        self.initialize(observer)
        selection = {'id': 'history-wake'}
        refused = self.tool(observer, 'baton2_delivery', selection, ok=False)
        self.assertTrue(refused['isError'])
        for connection in (observer, receiver):
            history = self.tool(connection, 'baton2_input', selection)
            self.assertEqual(history['message']['body'], body)
            self.assertEqual(history['attemptRelation']['status'], 'unrecorded')
        self.assertEqual(self.tool(observer, 'baton2_inbox')[0]['body'], body)
        self.assertEqual(self.native_reads(), [])

        delivery = self.tool(receiver, 'baton2_delivery', selection)
        self.assertEqual(delivery['body'], body)
        receipt, = self.native_reads()
        self.assertEqual((receipt['recipient'], receipt['native']), ('root', 'history-native'))
        self.assertTrue(receipt['attempt'].startswith('root-channel:'))
        self.assertEqual(receipt['identity'], receipt['attempt'] + ':history-wake')
        history = self.tool(observer, 'baton2_input', selection)
        self.assertEqual(history['message']['body'], body)
        self.assertEqual(history['attemptRelation']['status'], 'recorded')
        self.assertEqual(self.native_reads(), [receipt])

    def test_received_wake_uses_the_relay_when_its_launcher_carried_an_attempt_directory(self):
        self.coord('attach', 'root', 'claude-code', 'relay-native', '')
        self.coord('role', 'root', 'principal-conductor')
        self.coord('attach', 'operator', 'terminal', '', '')
        self.coord('role', 'operator', 'operator')
        self.coord('message', 'owned-wake', 'operator', 'root', 'guidance', 'Continue the review.')
        receiver = self.start_mcp(inherited_attempt=self.temp / 'earlier-launch')
        self.initialize(receiver)
        self.activate(receiver)
        self.assertEqual(read_mcp(receiver)['method'], 'notifications/claude/channel')
        self.assertEqual(self.tool(receiver, 'baton2_delivery', {'id': 'owned-wake'})['body'],
                         'Continue the review.')
        receipt, = self.native_reads()
        self.assertEqual((receipt['recipient'], receipt['native']), ('root', 'relay-native'))
        self.assertTrue(receipt['attempt'].startswith('root-channel:'))
        self.assertEqual(receipt['identity'], receipt['attempt'] + ':owned-wake')

    def test_replacement_channel_handles_a_pending_wake_after_an_overlap(self):
        self.coord('attach', 'root', 'claude-code', 'resumed-native', '')
        self.coord('role', 'root', 'principal-conductor')
        self.coord('attach', 'operator', 'terminal', '', '')
        self.coord('role', 'operator', 'operator')
        self.coord('message', 'overlap-wake', 'operator', 'root', 'guidance', 'Resume this assignment.')
        first = self.start_mcp()
        self.initialize(first)
        self.activate(first)
        self.assertEqual(read_mcp(first)['method'], 'notifications/claude/channel')
        replacement = self.start_mcp()
        self.initialize(replacement)
        self.activate(replacement)
        self.assertEqual(read_mcp(replacement)['method'], 'notifications/claude/channel')

        selection = {'id': 'overlap-wake'}
        history = self.tool(first, 'baton2_input', selection)
        self.assertEqual(history['message']['body'], 'Resume this assignment.')
        self.assertTrue(self.tool(first, 'baton2_delivery', selection, ok=False)['isError'])
        self.assertEqual(self.native_reads(), [])
        self.assertEqual(self.tool(replacement, 'baton2_delivery', selection)['id'], 'overlap-wake')
        receipt, = self.native_reads()
        self.assertEqual((receipt['native'], receipt['identity']),
                         ('resumed-native', receipt['attempt'] + ':overlap-wake'))

        self.coord('message', 'cli-wake', 'operator', 'root', 'guidance', 'Read this at the terminal.')
        self.coord('as', 'root', 'read', 'cli-wake')
        terminal, = (row for row in self.native_reads() if row['message'] == 'cli-wake')
        self.assertEqual((terminal['recipient'], terminal['attempt'], terminal['identity']),
                         ('root', 'cli', 'cli'))

    def test_restarted_claude_connection_rereads_before_the_read_state_applies(self):
        first = self.connected_claude()
        self.tool(first, 'baton2_inbox')
        original = self.native_reads()[0]
        original_endpoint = json.loads(self.coord('session', 'root'))['endpoint']
        first.terminate()
        first.wait()
        second = self.start_mcp()
        self.initialize(second)
        self.activate(second)
        self.assertNotEqual(json.loads(self.coord('session', 'root'))['endpoint'], original_endpoint)
        self.assertIsNone(json.loads(self.coord('delivery', 'connected-owned'))['receipt'])
        pending = self.without_usage_announcements(self.tool(second, 'baton2_pending', {'pretty': True}))
        # connected-owned was committed while root had no endpoint, so root's
        # report of that to the operator is pending too.
        self.assertEqual({row['id'] for row in pending}, {'connected-foreign', 'endpointless:root:1'})
        # Activation re-reads the owed input under the new attempt; the earlier
        # attempt's read row is preserved unchanged.
        reads = self.native_reads()
        self.assertEqual({row['message'] for row in reads}, {'connected-owned'})
        self.assertEqual(len(reads), 2, reads)
        reread = self.tool(second, 'baton2_delivery', {'id': 'connected-owned'})
        self.assertEqual(reread['id'], 'connected-owned')
        reads = self.native_reads()
        self.assertEqual(len(reads), 2, reads)
        current = next(row for row in reads if row['attempt'] != original['attempt'])
        self.assertNotEqual(current['identity'], original['identity'])
        self.assertIsNone(current['handled'])
        self.assertEqual(next(row for row in self.native_reads()
                              if row['attempt'] == original['attempt']), original)
        self.assertIsNone(json.loads(self.coord('delivery', 'connected-foreign'))['receipt'])

    def test_connected_claude_preserves_native_endpoint_and_stop_authority(self):
        proc = self.connected_claude()
        self.tool(proc, 'baton2_inbox')
        before = self.native_reads()
        original = json.loads(self.coord('session', 'root'))
        for native, endpoint in [('changed-native', original['endpoint']),
                                 (original['native'], '')]:
            with self.subTest(native=native, endpoint=endpoint):
                self.coord('connect', 'root', native, endpoint)
                self.assertEqual(self.native_reads(), before)
                self.assertIsNone(json.loads(self.coord('delivery', 'connected-owned'))['receipt'])
        self.coord('connect', 'root', original['native'], original['endpoint'])
        self.coord('stop', 'root', 'connected-explicit-stop', 'Keep this operator stop.')
        self.assertEqual(self.native_reads(), before)
        self.assertIsNone(json.loads(self.coord('delivery', 'connected-owned'))['receipt'])
        self.assertEqual(json.loads(self.coord('session', 'root'))['stop']['id'],
                         'connected-explicit-stop')

    def test_canonical_schemas_and_section_orchestra_controls(self):
        self.coord('attach', 'principal', 'claude-code', 'native-principal', '')
        self.coord('role', 'principal', 'principal-conductor')
        self.register('player-id', 'principal', 'omp', 'model', 'low')
        proc = self.start_mcp('principal')
        self.initialize(proc)
        send_mcp(proc, {'jsonrpc': '2.0', 'id': 'schemas', 'method': 'tools/list'})
        tools = {item['name']: item for item in read_mcp(proc)['result']['tools']}
        for name in ['baton2_action', 'baton2_outbox', 'baton2_delivery_batch', 'baton2_message_batch']:
            self.assertIn(name, tools)
        self.assertIn('baton2_players', tools)
        self.assertIn('baton2_player_status', tools)
        self.assertNotIn('baton2_ack', tools)
        self.assertNotIn('acknowledge', tools['baton2_action']['description'])
        self.assertNotIn('baton2_workers', tools)
        self.assertNotIn('baton2_worker_status', tools)
        for tool in tools.values():
            self.assertNotIn('worker', tool['inputSchema'].get('properties', {}))
        selected = self.tool(proc, 'baton2_player', {'player': 'player-id'})
        self.assertEqual((selected['kind'], selected['role']), ('player', 'player'))
        self.assertEqual(self.tool(proc, 'baton2_role', {'session': 'principal'})['role'],
                         'principal-conductor')
        self.assertEqual({row['id'] for row in self.tool(proc, 'baton2_players')},
                         {'principal', 'player-id'})
        created = self.tool(proc, 'baton2_ensemble', {'ensemble': 'team', 'owner': 'principal'})
        self.assertEqual(created['coupling'], 'tight')
        self.tool(proc, 'baton2_ensemble_member',
                  {'ensemble': 'team', 'player': 'player-id', 'action': 'add'})
        self.assertEqual(self.tool(proc, 'baton2_ensemble',
                                  {'ensemble': 'team', 'coupling': 'tight'})['coupling'], 'tight')
        retained = self.tool(proc, 'baton2_ensemble', {'ensemble': 'team', 'owner': 'principal'})
        self.assertEqual((retained['owner'], retained['coupling'], retained['members']),
                         ('principal', 'tight', ['player-id']))
        self.assertEqual(self.tool(proc, 'baton2_ensemble', {'ensemble': 'team'}), retained)
        self.assertEqual(self.tool(proc, 'baton2_ensemble',
                                  {'ensemble': 'team', 'coupling': 'loose'})['coupling'], 'loose')
        self.assertEqual(self.tool(proc, 'baton2_ensemble',
                                  {'ensemble': 'team', 'owner': 'principal',
                                   'coupling': 'tight'})['coupling'], 'tight')
        declared = self.tool(proc, 'baton2_section',
                             {'ensemble': 'team', 'section': 'git', 'capability': 'repository changes'})
        self.assertEqual(declared, {'ensemble': 'team', 'id': 'git',
                                    'capability': 'repository changes', 'members': []})
        member = self.tool(proc, 'baton2_section_member',
                          {'ensemble': 'team', 'section': 'git', 'player': 'player-id', 'action': 'add'})
        self.assertEqual(member['player'], 'player-id')
        section = self.tool(proc, 'baton2_section', {'ensemble': 'team', 'section': 'git'})
        self.assertEqual(section['members'], ['player-id'])
        orchestra = self.tool(proc, 'baton2_orchestra')
        self.assertEqual(orchestra['ensembles'][0]['sections'], [section])
        self.assertEqual({row['id'] for row in orchestra['players']}, {'principal', 'player-id'})
        self.assertEqual(orchestra['operators'], [])
        # Stored tool calls retain input compatibility, while schemas advertise Players.
        old = self.tool(proc, 'baton2_workers')
        self.assertEqual([row['id'] for row in old], ['player-id'])

    def test_selected_associate_receives_and_guides_with_empty_parent(self):
        associate = "delegated's λ"
        self.coord('attach', '', 'codex', 'native-parent', '')
        self.coord('role', '', 'principal-conductor')
        self.register(associate, '', 'claude-code', 'model', 'low', branch='associate-branch')
        self.coord('connect', associate, 'native-associate', '')
        self.register('child', associate, 'omp', 'model', 'low')
        proc = self.start_mcp(associate, ROOT / 'bend2/scripts/mcp-root.mjs')
        initialized = self.initialize(proc)
        self.assertIn('Associate Conductor', initialized['result']['instructions'])
        self.activate(proc)
        selected = json.loads(self.coord('player', associate))
        self.assertEqual((selected['parent'], selected['native'], selected['role']),
                         ('', 'native-associate', 'associate-conductor'))
        endpoint = json.loads(selected['endpoint'])
        self.assertIn(str(MCP_SCRIPT), endpoint)
        self.assertEqual(endpoint[endpoint.index('--session') + 1], associate)
        self.coord('report', 'associate-report', 'child', 'Delivered to the selected Associate.')
        notification = read_mcp(proc)
        self.assertEqual(notification['params']['meta']['recipient'], associate)
        self.assertEqual(json.loads(notification['params']['meta']['messageIds']), ['associate-report'])
        self.coord('as', associate, 'read', 'associate-report')
        self.assertEqual(json.loads(self.coord('inbox', associate)), [])
        self.assertEqual(self.without_usage_announcements(json.loads(self.coord('inbox', ''))), [])
        self.tool(proc, 'baton2_guide',
                  {'id': 'selected-guide', 'player': 'child', 'body': 'Selected guidance.'})
        guidance = json.loads(self.coord('inbox', 'child'))
        self.assertEqual([(row['sender'], row['recipient']) for row in guidance], [(associate, 'child')])
        self.coord('report', 'associate-finished', associate, 'Report to empty-ID parent.')
        parent_inbox = self.tool(proc, 'baton2_inbox', {'recipient': ''})
        self.assertEqual([row['id'] for row in parent_inbox], ['associate-finished'])

    def test_pending_report_triggers_channel_notification(self):
        self.coord('attach', 'root', 'claude-code', 'root-session', 'root-endpoint')
        self.register('w1', 'root', 'omp', 'model', 'high', '/wt', 'br', 'base')
        self.coord('report', 'turn-1', 'w1', 'Worker completed the task.')

        proc = self.start_mcp()
        self.initialize(proc)
        self.activate(proc)

        # Initialization replays the pending report.
        notification = read_mcp(proc)
        self.assertEqual(notification['method'], 'notifications/claude/channel')
        self.assertIn('baton2_delivery', notification['params']['content'])
        self.assertIn('Worker completed the task.', notification['params']['content'])
        self.assertEqual(json.loads(notification['params']['meta']['messageIds']), ['turn-1'])
        self.assertTrue(all(isinstance(value, str) for value in notification['params']['meta'].values()))

    def test_report_writer_notifies_an_initialized_channel(self):
        self.coord('attach', 'root', 'claude-code', 'root-session', '')
        self.register('w1', 'root', 'omp', 'model', 'low', '/wt', 'br', 'base')
        self.coord('report', 'before', 'w1', 'Before attachment.')
        proc = self.start_mcp()
        self.initialize(proc)
        self.activate(proc)
        self.assertIn('before', read_mcp(proc)['params']['meta']['messageIds'])
        self.coord('report', 'after', 'w1', 'After attachment.')
        pending = self.without_usage_announcements(json.loads(self.coord('inbox', 'root')))
        self.assertEqual([row['id'] for row in pending], ['before', 'after'])
        for row in pending:
            self.assertIsNone(json.loads(self.coord('delivery', row['id']))['receipt'])
        note = read_mcp(proc)
        self.assertEqual(json.loads(note['params']['meta']['messageIds']), ['after'])
        self.assertIn('baton2_delivery', note['params']['content'])
        self.assertIn('After attachment.', note['params']['content'])

    def test_tool_status_returns_sessions(self):
        self.coord('attach', 'root', 'claude-code', 'root-session', 'root-endpoint')
        proc = self.start_mcp()
        self.initialize(proc)
        self.activate(proc)

        send_mcp(proc, {
            'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
            'params': {'name': 'baton2_status', 'arguments': {}},
        })
        resp = read_mcp(proc)
        # May need to skip channel notifications.
        while 'method' in resp and resp['method'] == 'notifications/claude/channel':
            resp = read_mcp(proc)
        self.assertIn('root', resp['result']['content'][0]['text'])

    def test_tool_ack_clears_pending_message(self):
        self.coord('attach', 'root', 'claude-code', 'root-session', 'root-endpoint')
        self.register('w1', 'root', 'omp', 'model', 'high', '/wt', 'br', 'base')
        self.coord('report', 'turn-1', 'w1', 'Done.')

        proc = self.start_mcp()
        self.initialize(proc)
        self.activate(proc)

        # Wait for initial notification.
        notif = read_mcp(proc)
        self.assertEqual(notif['method'], 'notifications/claude/channel')

        # The recipient reads the complete body through the public CLI; the
        # read event records itself.
        self.coord('as', 'root', 'read', 'turn-1')

        # Inbox should hold no input other than usage-read announcements.
        send_mcp(proc, {
            'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
            'params': {'name': 'baton2_inbox', 'arguments': {}},
        })
        resp = read_mcp(proc)
        while 'method' in resp:
            resp = read_mcp(proc)
        self.assertEqual(self.without_usage_announcements(json.loads(resp['result']['content'][0]['text'])), [])

    def test_guide_sends_message_to_player_inbox(self):
        # Set up root and worker sessions
        self.coord('attach', 'root', 'claude-code', 'root-session', 'root-endpoint')
        self.register('w1', 'root', 'omp', 'model', 'high', '/wt', 'br', 'base')

        # Start MCP and initialize
        proc = self.start_mcp()
        self.initialize(proc)
        self.activate(proc)

        # Send guidance via the baton2_guide tool
        send_mcp(proc, {
            'jsonrpc': '2.0', 'id': 20, 'method': 'tools/call',
            'params': {
                'name': 'baton2_guide',
                'arguments': {
                    'id': 'guide-1',
                    'player': 'w1',
                    'body': 'Focus on the login endpoint first.',
                },
            },
        })
        resp = read_mcp(proc)
        while 'method' in resp:
            resp = read_mcp(proc)
        # The guide tool should succeed
        self.assertNotIn('isError', resp.get('result', {}))

        # Verify the message landed in the worker's inbox via the coordinator
        inbox = self.coord('inbox', 'w1')
        import json as _json
        messages = _json.loads(inbox)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]['id'], 'guide-1')
        self.assertEqual(messages[0]['kind'], 'guidance')
        self.assertIn('login endpoint', messages[0]['body'])

    def test_restart_delivers_pending_report(self):
        self.coord('attach', 'root', 'claude-code', 'root-session', 'root-endpoint')
        self.register('w1', 'root', 'omp', 'model', 'high', '/wt', 'br', 'base')
        self.coord('report', 'turn-1', 'w1', 'Pending across restart.')

        proc1 = self.start_mcp()
        self.initialize(proc1)
        self.activate(proc1)
        notif1 = read_mcp(proc1)
        self.assertEqual(notif1['method'], 'notifications/claude/channel')
        self.assertIn('Pending across restart', notif1['params']['content'])

        proc1.terminate()
        proc1.wait()

        proc2 = self.start_mcp()

        send_mcp(proc2, {
            'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
            'params': {
                'protocolVersion': '2024-11-05',
                'capabilities': {},
                'clientInfo': {'name': 'test', 'version': '0.0.1'},
            },
        })
        read_mcp(proc2)
        self.activate(proc2)

        notif2 = read_mcp(proc2)
        self.assertEqual(notif2['method'], 'notifications/claude/channel')
        self.assertIn('Pending across restart', notif2['params']['content'])
        self.assertIn('turn-1', notif2['params']['meta']['messageIds'])

    def test_players_and_turns_tools_return_coordinator_data(self):
        self.coord('attach', 'root', 'claude-code', 'root-session', 'root-endpoint')
        self.register('w1', 'root', 'omp', 'model', 'high', '/wt', 'br', 'base')
        event = self.temp / 'event.json'
        event.write_text(json.dumps({'type': 'result', 'result': 'done'}))
        self.coord('observe-file', 'turn-1', 'w1', str(event))

        proc = self.start_mcp()
        self.initialize(proc)
        self.activate(proc)

        def tool_call(call_id, name, arguments=None):
            send_mcp(proc, {
                'jsonrpc': '2.0', 'id': call_id, 'method': 'tools/call',
                'params': {'name': name, 'arguments': arguments or {}},
            })
            resp = read_mcp(proc)
            while 'method' in resp:
                resp = read_mcp(proc)
            return resp

        players_resp = tool_call(30, 'baton2_players')
        players = json.loads(players_resp['result']['content'][0]['text'])
        self.assertEqual({player['id'] for player in players}, {'root', 'w1'})
        reported = next(player for player in players if player['id'] == 'w1')
        self.assertEqual(reported['latestReport'], 'done')

        turns_resp = tool_call(31, 'baton2_turns', {'player': 'w1'})
        turns = json.loads(turns_resp['result']['content'][0]['text'])
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]['id'], 'turn-1')
        self.assertEqual(turns[0]['eventType'], 'result')

        pending_resp = tool_call(32, 'baton2_pending')
        pending = json.loads(pending_resp['result']['content'][0]['text'])
        self.assertTrue(len(pending) >= 1)
        self.assertEqual(pending[0]['id'], 'turn-1')

    def test_duplicate_notification_not_sent(self):
        self.coord('attach', 'root', 'claude-code', 'root-session', 'root-endpoint')
        self.register('w1', 'root', 'omp', 'model', 'high', '/wt', 'br', 'base')
        self.coord('report', 'turn-1', 'w1', 'First report.')

        proc = self.start_mcp()
        self.initialize(proc)
        self.activate(proc)

        # First notification.
        notif1 = read_mcp(proc)
        self.assertEqual(notif1['method'], 'notifications/claude/channel')

        # Re-deliver the same committed report to the attached channel.
        self.coord('report', 'turn-1', 'w1', 'First report.')
        send_mcp(proc, {'jsonrpc': '2.0', 'id': 10, 'method': 'ping', 'params': {}})

        msgs = []
        while True:
            msg = read_mcp(proc)
            if msg.get('id') == 10:
                self.assertEqual(msg.get('result'), {})
                break
            msgs.append(msg)

        channel_notifs = [m for m in msgs if m.get('method') == 'notifications/claude/channel']
        self.assertEqual(len(channel_notifs), 0, 'Duplicate notification sent')


if __name__ == '__main__':
    unittest.main()
