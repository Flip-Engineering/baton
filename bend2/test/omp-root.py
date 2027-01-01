"""Integration test for the Bend2 OMP Conductor adapter."""
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

import fixture_teardown

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'
OMP_CONDUCTOR_SCRIPT = ROOT / 'bend2/scripts/omp-conductor.mjs'
OMP_EXE = pathlib.Path('/opt/homebrew/bin/omp')

# Baton writes the interrupt mode, the event filter, a state request and the prompt. An owned
# read needs this attempt's running execution and its native recorded for the session (#1412).
RPC_INPUT = '''import os,sqlite3,time
from urllib.parse import quote
for expected in ("set_interrupt_mode","set_event_filter"):
    request=json.loads(sys.stdin.readline())
    assert request["type"]==expected,request
state_request=json.loads(sys.stdin.readline())
prompt=json.loads(sys.stdin.readline())["message"]
print(json.dumps({"type":"response","command":"get_state","success":True,"id":state_request["id"],
    "data":{"sessionId":native_id,"model":{"provider":"fixture","id":sys.argv[sys.argv.index("--model")+1]}}}),flush=True)
while True:
    with sqlite3.connect("file:"+quote(os.environ["BATON_DATABASE"])+"?mode=ro",uri=True) as database:
        if database.execute("SELECT 1 FROM sessions s JOIN executions e ON e.session=s.id "
                            "WHERE s.id=? AND s.native=? AND e.directory=? AND e.phase='running'",
                            (os.environ["BATON_SESSION"],native_id,os.environ["BATON_ATTEMPT_DIRECTORY"])).fetchone(): break
    time.sleep(.01)
'''


class OmpRootAdapter(unittest.TestCase):
    """Test the OMP Conductor adapter's report-triggered delivery and message formatting."""

    def setUp(self):
        if not EXE.exists():
            self.skipTest(f'Coordinator not built at {EXE}')
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.db = pathlib.Path(self.temp.name) / 'state.db'
        self.addCleanup(self.cleanup_fixture)
        self.repo = pathlib.Path(self.temp.name) / 'repository'
        self.repo.mkdir()
        self.checkouts = pathlib.Path(self.temp.name) / 'checkouts'
        self.checkouts.mkdir()
        for argv in (['init', '-q', '-b', 'main'], ['config', 'user.email', 'fixture@example.invalid'],
                     ['config', 'user.name', 'OMP adapter fixture']):
            subprocess.run(['git', '-C', str(self.repo), *argv], check=True, capture_output=True)
        (self.repo / 'seed.txt').write_text('seed\n')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'seed.txt'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '-m', 'seed'],
                       check=True, capture_output=True)
        self.base = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'],
                                   check=True, capture_output=True, text=True).stdout.strip()

    def register(self, name, parent, harness, model, effort, workspace=None, branch=None, base=None):
        """Recruit the session into this suite's fixture repository."""
        return self.coord('recruit', name, parent, harness, model, effort, str(self.repo),
                          branch or (name + '-branch'), str(self.checkouts / name), self.base)

    def cleanup_fixture(self):
        fixture_teardown.shut_down(EXE, self.db, self.temp.name)
        self.temp.cleanup()

    def coord(self, *args, ok=True):
        p = subprocess.run(
            [str(EXE), str(self.db), *args],
            text=True, capture_output=True,
        )
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def eventually(self, observation):
        while True:
            result = observation()
            if result:
                return result
            time.sleep(0.05)

    def accepted_count(self, ident):
        with sqlite3.connect(f'{self.db.as_uri()}?mode=ro', uri=True) as database:
            return database.execute(
                'SELECT count(*) FROM message_reads WHERE message=?', (ident,)).fetchone()[0]

    def accepted(self, ident):
        def observation():
            with sqlite3.connect(f'{self.db.as_uri()}?mode=ro', uri=True) as database:
                count = database.execute(
                    'SELECT count(*) FROM message_reads WHERE message=?', (ident,)).fetchone()[0]
            return count if count else None
        observed = self.eventually(observation)
        self.assertGreater(observed, 0)

    def exited(self, session, status='exit 0'):
        def observation():
            player = next(row for row in json.loads(self.coord('players')) if row['id'] == session)
            execution = player['execution']
            return execution if execution and execution['phase'] == 'exited' else None
        execution = self.eventually(observation)
        self.assertEqual(execution['status'], status)
        return execution

    def completed(self, session, bodies):
        def observation():
            turns = json.loads(self.coord('turns', session))
            return turns if len(turns) >= len(bodies) else None
        turns = self.eventually(observation)
        self.assertEqual([turn['reportBody'] for turn in turns], bodies)
        self.exited(session)
        return turns

    def test_player_report_wakes_lead_and_lead_report_wakes_root(self):
        temp = pathlib.Path(self.temp.name)
        root_calls = temp / 'root.jsonl'
        root_endpoint = temp / 'root.py'
        root_endpoint.write_text(
            'import sys,json,subprocess,pathlib\n'
            f'cmd={ [str(EXE), str(self.db)]!r}\n'
            'row=json.loads(subprocess.check_output(cmd+["delivery",sys.argv[-1]],text=True))\n'
            f'with pathlib.Path({str(root_calls)!r}).open("a") as f: f.write(json.dumps(row)+"\\n")\n'
            'subprocess.run(cmd+["as","root","read",row["id"]],check=True)\n')
        self.coord('attach', 'root', 'codex', 'native-root',
                   json.dumps([sys.executable, str(root_endpoint)]))
        self.register('lead', 'root', 'omp', 'lead-model', 'low', str(temp), 'lead-branch', 'base')
        self.register('child', 'lead', 'omp', 'worker-model', 'low', str(temp), 'child-branch', 'base')
        native = temp / 'lead.py'
        calls = temp / 'lead.jsonl'
        native.write_text(
            '#!' + sys.executable + '\nimport json,sys,pathlib,subprocess,os\n'
            f'cmd={ [str(EXE), str(self.db)]!r}\n'
            'native_id="native-lead"\n' + RPC_INPUT +
            'ident="first" if "[id: first]" in prompt else "second"\n' +
            f'with pathlib.Path({str(calls)!r}).open("a") as f: f.write(json.dumps({{"args":sys.argv[1:],"cwd":os.getcwd(),"prompt":prompt}})+"\\n")\n' +
            'print(json.dumps({"type":"session","id":"native-lead"}),flush=True)\n'
            'subprocess.run(cmd+["as","lead","read",ident],check=True,stdout=subprocess.DEVNULL)\n'
            'print(json.dumps({"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"Reviewed and landed "+ident}]}}),flush=True)\n'
            'print(json.dumps({"type":"agent_end","messages":[{"role":"assistant","content":[{"type":"text","text":"Reviewed and landed "+ident}]}],"isTerminal":True}),flush=True)\n'
            'sys.stdin.read()\n')
        native.chmod(0o700)
        args = ['node', str(OMP_CONDUCTOR_SCRIPT), str(self.db), str(EXE), str(native), '--session', 'lead', '--attach']
        for number, ident in enumerate(['first', 'second'], 1):
            attached = subprocess.run(args, text=True, capture_output=True)
            self.assertEqual(attached.returncode, 0, attached.stderr)
            self.coord('report', ident, 'child', 'Child completed ' + ident)
            self.accepted(ident)
            turns = self.completed('lead', ['Reviewed and landed ' + item
                                           for item in ['first', 'second'][:number]])
            self.accepted(turns[-1]['id'])
        lead = json.loads(self.coord('player', 'lead'))
        root = json.loads(self.coord('player', 'root'))
        self.assertEqual((lead['parent'], lead['branch'], lead['base'], lead['workspace']),
                         ('root', 'lead-branch', self.base, str(self.checkouts / 'lead')))
        self.assertEqual(lead['native'], 'native-lead')
        self.assertEqual(lead['role'], 'associate-conductor')
        self.assertEqual(root['native'], 'native-root')
        native_calls = [json.loads(line) for line in calls.read_text().splitlines()]
        self.assertEqual(len(native_calls), 2)
        self.assertEqual(native_calls[0]['cwd'], str(self.checkouts / 'lead'))
        prompt = native_calls[0]['prompt']
        self.assertIn('You are session lead in a Baton Orchestra.', prompt)
        self.assertIn('Read complete owed input with inbox.', prompt)
        self.assertNotIn('Use acknowledge', prompt)
        self.assertEqual(native_calls[1]['args'][native_calls[1]['args'].index('--resume') + 1], 'native-lead')
        reports = [json.loads(line) for line in root_calls.read_text().splitlines()]
        self.assertEqual([r['body'] for r in reports], ['Reviewed and landed first', 'Reviewed and landed second'])
        self.assertTrue(all(r['sender'] == 'lead' and r['recipient'] == 'root' for r in reports))
        self.coord('report', 'second', 'child', 'Child completed second')
        self.assertEqual(len(root_calls.read_text().splitlines()), 2)

    def test_selected_associate_with_empty_parent_quotes_commands(self):
        temp = pathlib.Path(self.temp.name)
        self.db = temp / "state's λ.db"
        associate = "delegated's λ"
        self.coord('attach', '', 'codex', 'parent-native',
                   json.dumps([sys.executable, '-c', 'pass']))
        self.coord('role', '', 'principal-conductor')
        self.register(associate, '', 'omp', 'stored-model', 'low', branch='associate-branch')
        self.coord('connect', associate, 'saved-omp', '')
        self.register('child', associate, 'fixture', 'child-model', 'low')
        calls = temp / 'selected.json'
        native = temp / 'selected.py'
        native.write_text('#!' + sys.executable + '\nimport json,os,pathlib,subprocess,sys\n'
            + 'native_id="saved-omp"\n' + RPC_INPUT
            + f'pathlib.Path({str(calls)!r}).write_text(json.dumps({{"argv":sys.argv[1:],"cwd":os.getcwd(),"prompt":prompt}}))\n'
            + f'subprocess.run({[str(EXE), str(self.db), "as", associate, "read", "selected-report"]!r},check=True,stdout=subprocess.DEVNULL)\n'
            + 'print(json.dumps({"type":"session","id":"saved-omp"}),flush=True)\n'
            + 'print(json.dumps({"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"Selected Associate reviewed."}]}}),flush=True)\n'
            + 'print(json.dumps({"type":"agent_end","isTerminal":True,"messages":[{"role":"assistant","content":[{"type":"text","text":"Selected Associate reviewed."}]}]}),flush=True)\n'
            + 'sys.stdin.read()\n')
        native.chmod(0o700)
        legacy = ROOT / 'bend2/scripts/omp-root.mjs'
        attached = subprocess.run(['node', str(legacy), str(self.db), str(EXE), str(native),
                                   '--session', associate, '--attach'], text=True, capture_output=True,
                                  env={**os.environ, 'OMP_ROOT_MODEL': 'legacy-model',
                                       'OMP_ROOT_THINKING': 'low'})
        self.assertEqual(attached.returncode, 0, attached.stderr)
        self.assertFalse(calls.exists())
        self.coord('report', 'selected-report', 'child', 'Selected child report')
        self.accepted('selected-report')
        self.completed(associate, ['Selected Associate reviewed.'])
        observed = json.loads(calls.read_text())
        self.assertEqual(observed['cwd'], str(self.checkouts / associate))
        argv = observed['argv']
        self.assertEqual(argv[argv.index('--resume') + 1], 'saved-omp')
        self.assertEqual(argv[argv.index('--model') + 1], 'legacy-model')
        prompt = observed['prompt']
        self.assertIn('You are session ' + associate + ' in a Baton Orchestra.', prompt)
        prefix = 'Coordinator executable/database argv: '
        coordinator = next(line[len(prefix):] for line in prompt.splitlines()
                           if line.startswith(prefix))
        self.assertEqual(json.loads(coordinator), [str(EXE), str(self.db)])
        self.assertIn('Read complete owed input with inbox.', prompt)
        self.assertNotIn('Use acknowledge', prompt)
        selected = json.loads(self.coord('player', associate))
        self.assertEqual(selected['role'], 'associate-conductor')
        self.assertEqual(json.loads(selected['endpoint'])[2:4], ['receive', associate])
        reports = json.loads(self.coord('inbox', ''))
        self.assertEqual([(r['sender'], r['recipient'], r['body']) for r in reports],
                         [(associate, '', 'Selected Associate reviewed.')])

    def test_failed_lead_turn_reports_to_parent_and_keeps_child_report(self):
        temp = pathlib.Path(self.temp.name)
        self.coord('attach', 'root', 'codex', 'native-root',
                   json.dumps([sys.executable, '-c', 'pass']))
        self.register('lead', 'root', 'omp', 'lead-model', 'low', str(temp), 'lead-branch', 'base')
        self.register('child', 'lead', 'omp', 'worker-model', 'low', str(temp), 'child-branch', 'base')
        native = temp / 'failure.sh'
        native.write_text('#!/bin/sh\nexit 23\n')
        native.chmod(0o700)
        attached = subprocess.run(['node', str(OMP_CONDUCTOR_SCRIPT), str(self.db), str(EXE), str(native),
                                  '--session', 'lead', '--attach'], text=True, capture_output=True)
        self.assertEqual(attached.returncode, 0, attached.stderr)
        failed = subprocess.run([str(EXE), str(self.db), 'report', 'child-done', 'child', 'Work retained'],
                                text=True, capture_output=True)
        self.assertEqual(failed.returncode, 0, failed.stderr)
        # Baton delivers the failed input once more, then reports it as undelivered (#1054).
        # inbox records the reads of the rows it prints, so waiting reads the index.
        reports = self.eventually(
            lambda: rows if (rows := json.loads(self.coord('inbox', 'root', '--index')))
            and rows[-1]['id'] == 'child-done:undelivered' else None)
        self.assertIsNone(json.loads(self.coord('delivery', 'child-done'))['receipt'])
        with sqlite3.connect(self.db) as connection:
            attempts = [row[0] for row in connection.execute(
                "SELECT attempt FROM log_generations WHERE session='lead' ORDER BY rowid")]
        self.assertEqual(len(attempts), 2)
        self.assertEqual([row['id'] for row in reports],
                         [f'{attempt}{suffix}' for attempt in attempts for suffix in ('', ':exit')]
                         + ['child-done:undelivered'])
        self.assertEqual(self.exited('lead', 'exit 23')['attempt'], attempts[-1])
        reports = [json.loads(self.coord('delivery', row['id'])) for row in reports]
        self.assertTrue(all((row['sender'], row['recipient'], row['kind']) == ('lead', 'root', 'report')
                            and row['receipt'] is None for row in reports))
        for ended, exited in (reports[:2], reports[2:4]):
            self.assertTrue(ended['body'].startswith('Player process ended without a native result (exit 23).'))
            self.assertEqual(exited['body'], 'Player process ended with exit 23')

    def test_report_file_migrates_stored_callback_to_native_receive(self):
        temp = pathlib.Path(self.temp.name)
        conductor = 'main-conductor'
        received = temp / 'received.txt'
        argv_file = temp / 'received-argv.json'
        native = temp / 'root.py'
        native.write_text('#!' + sys.executable + '\n' +
            'import sys,pathlib,subprocess,json\n' +
            'native_id="native-root"\n' + RPC_INPUT +
            f'pathlib.Path({str(received)!r}).write_text(prompt)\n' +
            f'pathlib.Path({str(argv_file)!r}).write_text(json.dumps(sys.argv[1:]))\n' +
            f'subprocess.run({[str(EXE), str(self.db), "as", conductor, "read", "finished"]!r},check=True,stdout=subprocess.DEVNULL)\n' +
            'print(json.dumps({"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"Reviewed."}]}}))\n' +
            'print(json.dumps({"type":"agent_end","isTerminal":True,"messages":[{"role":"assistant","content":[{"type":"text","text":"Reviewed."}]}]}),flush=True)\n' +
            'sys.stdin.read()\n')
        native.chmod(0o700)
        attached = subprocess.run(['node', str(OMP_CONDUCTOR_SCRIPT), str(self.db), str(EXE),
                                   str(native), '--session', conductor, '--attach'], capture_output=True, text=True)
        self.assertEqual(attached.returncode, 0, attached.stderr)
        self.assertFalse(received.exists())
        legacy = ROOT / 'bend2/scripts/omp-root.mjs'
        legacy_store = pathlib.Path(str(self.db) + '.session-' + conductor.encode().hex())
        legacy_store.mkdir()
        conversation = legacy_store / '2026_native-root.jsonl'
        conversation.write_text(json.dumps({'type': 'session', 'id': 'native-root'}) + '\n')
        callback = ['/usr/bin/env', 'OMP_ROOT_MODEL=legacy-model', 'OMP_ROOT_THINKING=low',
                    'node', str(legacy), str(self.db), str(EXE), str(native),
                    '--session', conductor, '--message']
        self.coord('connect', conductor, 'native-root', json.dumps(callback))
        self.register('w1', conductor, 'omp', 'model', 'low', str(temp), 'branch', 'base')
        report = temp / 'report.txt'
        report.write_text('Completed task with full report.')
        self.coord('report', 'finished', 'w1', report.read_text())
        self.accepted('finished')
        self.exited(conductor)
        self.assertIn('Message (report) from w1 [id: finished] retained', received.read_text())
        self.assertGreater(self.accepted_count('finished'), 0)
        selected = json.loads(self.coord('player', conductor))
        endpoint = json.loads(selected['endpoint'])
        self.assertEqual(endpoint[2:4], ['receive', conductor])
        self.assertEqual(endpoint[5:7], ['legacy-model', 'low'])
        self.assertEqual(selected['native'], 'native-root')
        self.assertIsNone(selected['parent'])
        observed_argv = json.loads(argv_file.read_text())
        self.assertEqual(observed_argv[observed_argv.index('--resume') + 1], str(conversation))

    def test_attached_session_continues_later_input_and_reattaches_same_native(self):
        temp = pathlib.Path(self.temp.name)
        calls = temp / 'calls.jsonl'
        native = temp / 'root.py'
        native.write_text('#!' + sys.executable + '\nimport sys,pathlib,json,subprocess\n' +
            'native_id="native-root"\n' + RPC_INPUT +
            'ident="first" if "[id: first]" in prompt else "second"\n' +
            'call={"argv":sys.argv[1:],"prompt":prompt}\n' +
            'print(\'{"type": "session", "id": "native-root"}\',flush=True)\n' +
            f'subprocess.run({[str(EXE), str(self.db), "as", "root", "read"]!r}+[ident],check=True,stdout=subprocess.DEVNULL)\n' +
            'if ident=="first":\n' +
            f' subprocess.run({[str(EXE), str(self.db), "report", "during-turn", "sender", "Later report during the live turn."]!r},check=True,stdout=subprocess.DEVNULL)\n' +
            'print(\'{"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": "Reviewed"}]}}\',flush=True)\n' +
            # A live OMP native receives each owed input as a steer frame, which records its read.
            'while ident=="first" and call.get("steer",{}).get("id")!="during-turn": call["steer"]=json.loads(sys.stdin.readline())\n' +
            f'with pathlib.Path({str(calls)!r}).open("a") as f:f.write(json.dumps(call)+"\\n")\n' +
            'print(\'{"type":"agent_end","isTerminal":true,"messages":[{"role":"assistant","content":[{"type":"text","text":"Reviewed"}]}]}\',flush=True)\n' +
            'sys.stdin.read()\n')
        native.chmod(0o700)
        args = ['node', str(OMP_CONDUCTOR_SCRIPT), str(self.db), str(EXE), str(native), '--attach']
        for message in ['first', 'second']:
            attached = subprocess.run(args, text=True, capture_output=True)
            self.assertEqual(attached.returncode, 0, attached.stderr)
            if message == 'first':
                self.register('sender', 'root', 'fixture', 'model', 'low')
            self.coord('report', message, 'sender', 'Review this message.')
            self.accepted(message)
            if message == 'first':
                self.accepted('during-turn')
            self.exited('root')
            self.assertEqual(len(calls.read_text().splitlines()), 1 if message == 'first' else 2)
            self.assertEqual(json.loads(self.coord('player', 'root'))['native'], 'native-root')
        observed = [json.loads(line) for line in calls.read_text().splitlines()]
        self.assertEqual(len(observed), 2)
        self.assertEqual(observed[0]['steer']['type'], 'steer')
        self.assertIn('Later report during the live turn.', observed[0]['steer']['message'])
        self.assertGreater(self.accepted_count('during-turn'), 0)
        self.assertEqual(json.loads(self.coord('inbox', 'root')), [])
        for call in observed[1:]:
            self.assertEqual(call['argv'][call['argv'].index('--resume') + 1], 'native-root')
        self.assertNotIn('--no-session', observed[0]['argv'])

    def test_adapter_exits_cleanly_with_no_pending_messages(self):
        """With no root and no messages, the adapter exits 0."""
        p = subprocess.run(
            ['node', str(OMP_CONDUCTOR_SCRIPT), str(self.db), str(EXE), str(OMP_EXE), '--once'],
            text=True, capture_output=True,
        )
        self.assertEqual(p.returncode, 0)
        self.assertIn('no pending messages', p.stderr)

    def once_client(self, text='Acknowledged', failed=False):
        native = pathlib.Path(self.temp.name) / 'once-omp.py'
        observed = pathlib.Path(self.temp.name) / 'once-observed.json'
        native.write_text('#!' + sys.executable + '\nimport json,os,pathlib,sys\n'
            + 'import re,subprocess\n'
            + 'native_id="mock-session"\n' + RPC_INPUT
            + f'pathlib.Path({str(observed)!r}).write_text(json.dumps({{"argv":sys.argv[1:],"cwd":os.getcwd(),"prompt":prompt}}))\n'
            + ('' if failed else 'for ident in re.findall(r"^Message \\(.*\\[id: (.*?)\\] retained",prompt,re.M):\n'
               + f'    subprocess.run([{str(EXE)!r},{str(self.db)!r},"as",os.environ["BATON_SESSION"],"read",ident],check=True,stdout=subprocess.DEVNULL)\n')
            + f'message={{"role":"assistant","content":[{{"type":"text","text":{text!r}}}]}}\n'
            + ('message.update(stopReason="error",errorMessage="Fixture provider failure.")\n' if failed else '')
            + 'print(json.dumps({"type":"message_end","message":message}),flush=True)\n'
            + 'print(json.dumps({"type":"turn_end","message":message}),flush=True)\n'
            + 'print(json.dumps({"type":"agent_end"}),flush=True)\n'
            + ('sys.exit(9)\n' if failed else ''))
        native.chmod(0o700)
        return native, observed

    def once(self, native):
        return subprocess.run(
            ['node', str(OMP_CONDUCTOR_SCRIPT), str(self.db), str(EXE), str(native), '--once'],
            text=True, capture_output=True)

    def assert_seeded_input(self, observed):
        with sqlite3.connect(self.db) as connection:
            row = connection.execute(
                'SELECT n.seed,n.instruction,n.guidance,e.directory,e.id,e.phase '
                'FROM native_initial_inputs n JOIN executions e '
                'ON e.session=n.session AND e.id=n.turn AND e.directory=n.attempt '
                'WHERE n.session=?', ('root',)).fetchone()
        self.assertIsNotNone(row)
        seed, instruction, guidance, directory, turn, phase = row
        self.assertRegex(seed, r'^[0-9a-f]{128}$')
        self.assertEqual(observed['prompt'], seed + '\n\n' + instruction + '\n\n' + guidance)
        self.assertIn('Ideate briefly', instruction)
        self.assertEqual(phase, 'exited')
        self.assertEqual((pathlib.Path(directory) / 'prompt.txt').read_text(), observed['prompt'])
        self.assertEqual(json.loads(self.coord('player', 'root'))['endpoint'], 'root-endpoint')
        return guidance

    def test_adapter_formats_pending_report(self):
        self.coord('attach', 'root', 'omp', 'root-session', 'root-endpoint')
        self.register('w1', 'root', 'omp', 'model', 'high', '/wt', 'br', 'base')
        body = 'Task completed successfully. café λ🙂\nComplete report.\n'
        self.coord('report', 'turn-1', 'w1', body)
        native, observed_path = self.once_client()
        p = self.once(native)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('1 pending message(s)', p.stderr)
        observed = json.loads(observed_path.read_text())
        # A report reaches a native prompt as a reference by ID and size; the native reads the body.
        self.assertIn(f'Message (report) from w1 [id: turn-1] retained {len(body.encode())} bytes; '
                      'read the complete body with baton read turn-1.', self.assert_seeded_input(observed))
        self.assertEqual(p.stdout, 'Acknowledged\n')

    def test_once_selected_associate_reports_through_retained_turn(self):
        self.coord('attach', 'root', 'omp', 'parent-native', '')
        self.coord('role', 'root', 'principal-conductor')
        self.register('lead', 'root', 'omp', 'stored-model', 'low')
        self.coord('connect', 'lead', 'mock-session', '')
        self.register('child', 'lead', 'fixture', 'model', 'low')
        self.coord('report', 'child-report', 'child', 'Complete child evidence. café λ🙂')
        native, observed_path = self.once_client('Full Associate result. λ🙂')
        p = subprocess.run(['node', str(OMP_CONDUCTOR_SCRIPT), str(self.db), str(EXE),
                            str(native), '--session', 'lead', '--once'],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, 'Full Associate result. λ🙂\n')
        observed = json.loads(observed_path.read_text())
        self.assertEqual(observed['cwd'], str(self.checkouts / 'lead'))
        argv = observed['argv']
        self.assertEqual(argv[argv.index('--model') + 1], 'stored-model')
        self.assertEqual(argv[argv.index('--thinking') + 1], 'low')
        self.assertEqual(argv[argv.index('--resume') + 1], 'mock-session')
        # The report to a lead without an endpoint is announced to root first.
        announced, *reports = json.loads(self.coord('inbox', 'root'))
        self.assertEqual(announced['id'], 'endpointless:lead:1')
        self.assertEqual([(row['sender'], row['body']) for row in reports],
                         [('lead', 'Full Associate result. λ🙂')])
        with sqlite3.connect(self.db) as connection:
            report_id, worker = connection.execute(
                'SELECT t.id,t.worker FROM turns t WHERE t.id=?', (reports[0]['id'],)).fetchone()
            attempt, phase = connection.execute(
                'SELECT id,phase FROM executions WHERE session=?', ('lead',)).fetchone()
        self.assertEqual((report_id, worker, phase), (attempt, 'lead', 'exited'))
        lead = json.loads(self.coord('player', 'lead'))
        self.assertEqual((lead['native'], lead['endpoint']), ('mock-session', ''))

    def test_once_retains_provider_failure_and_pending_input(self):
        self.coord('attach', 'root', 'omp', 'root-session', 'root-endpoint')
        self.register('w1', 'root', 'omp', 'model', 'high')
        self.coord('report', 'r1', 'w1', 'Keep this complete input pending on failure.')
        native, _ = self.once_client('Fixture provider failure. λ🙂', failed=True)
        p = self.once(native)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn('Fixture provider failure. λ🙂', p.stdout)
        self.assertIsNone(json.loads(self.coord('delivery', 'r1'))['receipt'])
        with sqlite3.connect(self.db) as connection:
            status, directory = connection.execute(
                'SELECT status,directory FROM executions WHERE session=?', ('root',)).fetchone()
        self.assertIn('9', status)
        self.assertIn('Fixture provider failure.', (pathlib.Path(directory) / 'stdout').read_text())

    def test_adapter_detects_multiple_messages(self):
        self.coord('attach', 'root', 'omp', 'root-session', 'root-endpoint')
        for player, ident, body in [('w1', 'r1', 'First report.'), ('w2', 'r2', 'Second report.')]:
            self.register(player, 'root', 'omp', 'model', 'high')
            self.coord('report', ident, player, body)
        native, observed_path = self.once_client()
        p = self.once(native)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('2 pending message(s)', p.stderr)
        prompt = json.loads(observed_path.read_text())['prompt']
        self.assertIn('Message (report) from w1 [id: r1] retained', prompt)
        self.assertIn('Message (report) from w2 [id: r2] retained', prompt)

    def test_system_prompt_contains_coordinator_commands(self):
        self.coord('attach', 'root', 'omp', 'root-session', 'root-endpoint')
        self.register('w1', 'root', 'omp', 'model', 'high')
        self.coord('report', 'r1', 'w1', 'done')
        native, observed_path = self.once_client()
        p = self.once(native)
        self.assertEqual(p.returncode, 0, p.stderr)
        observed = json.loads(observed_path.read_text())
        for action in ['baton inbox', 'baton report "text"', 'baton ask "question"',
                       'baton send PLAYER "text"', 'baton guide PLAYER "text"',
                       'baton finish "summary"', 'baton confirm PLAYER', 'Use baton knowledge']:
            self.assertIn(action, observed['prompt'])
        self.assertIn('Baton records delivery and complete reads internally.', observed['prompt'])
        self.assertNotIn('acknowledge', observed['prompt'])
        self.assertNotIn('ack ID', observed['prompt'])
        self.assertNotIn('--system-prompt', observed['argv'])

    def test_adapter_passes_rpc_mode(self):
        self.coord('attach', 'root', 'omp', 'root-session', 'root-endpoint')
        self.register('w1', 'root', 'omp', 'model', 'high')
        self.coord('report', 'r1', 'w1', 'done')
        native, observed_path = self.once_client()
        p = self.once(native)
        self.assertEqual(p.returncode, 0, p.stderr)
        argv = json.loads(observed_path.read_text())['argv']
        self.assertEqual(argv[argv.index('--mode') + 1], 'rpc')
        self.assertEqual(argv[argv.index('--approval-mode') + 1], 'yolo')
        self.assertEqual(argv[argv.index('--resume') + 1], 'root-session')
        self.assertEqual(argv[argv.index('--session-dir') + 1], str(self.db) + '.root-sessions')

    def test_adapter_extracts_result_text(self):
        self.coord('attach', 'root', 'omp', 'root-session', 'root-endpoint')
        self.register('w1', 'root', 'omp', 'model', 'high')
        self.coord('report', 'r1', 'w1', 'done')
        text = 'I have acknowledged the report. café λ🙂\nFull result.\n'
        native, _ = self.once_client(text)
        p = self.once(native)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, text + '\n')


class OmpRootEndToEnd(unittest.TestCase):
    """End-to-end: recruit a worker, report, process with OMP root."""

    cleanup_fixture = OmpRootAdapter.cleanup_fixture

    def setUp(self):
        if not EXE.exists():
            self.skipTest(f'Coordinator not built at {EXE}')
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.directory = pathlib.Path(self.temp.name)
        self.db = self.directory / 'state.db'
        self.addCleanup(self.cleanup_fixture)
        self.repo = self.directory / 'repository'
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Baton test')
        self.git('config', 'user.email', 'baton@example.invalid')
        self.git('commit', '-q', '--allow-empty', '-m', 'initial')
        self.base = self.git('rev-parse', 'HEAD').strip()

    def git(self, *args):
        return subprocess.run(
            ['git', '-C', str(self.repo), *args],
            check=True, text=True, capture_output=True,
        ).stdout

    def coord(self, *args, ok=True):
        p = subprocess.run(
            [str(EXE), str(self.db), *map(str, args)],
            text=True, capture_output=True,
        )
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def test_recruit_report_omp_root_processes(self):
        """Full cycle: recruit worker, worker reports, OMP root processes."""
        # 1. Attach root (OMP harness) and recruit a worker.
        self.coord('attach', 'root', 'omp', 'root-session', 'root-endpoint')
        self.coord('recruit', 'w1', 'root', 'omp', 'model', 'high',
                   self.repo, 'w1-branch', 'wt', self.base)

        # 2. Worker makes a commit.
        wt = self.repo / 'wt'
        (wt / 'feature.txt').write_text('omp root delivered')
        subprocess.run(['git', '-C', str(wt), 'add', 'feature.txt'],
                       check=True, capture_output=True)
        subprocess.run(['git', '-C', str(wt), 'commit', '-q', '-m', 'worker feature'],
                       check=True, capture_output=True)
        player_commit = self.git('rev-parse', 'w1-branch').strip()

        # 3. Player reports.
        self.coord('report', 'turn-1', 'w1',
                   'Feature implemented. Committed feature.txt on w1-branch.')

        # 4. Mock OMP root: acknowledges the report and lands the change.
        mock_omp = self.directory / 'mock-omp-land.sh'
        mock_omp.write_text(
            '#!/bin/sh\n'
            'IFS= read -r interrupt_request\n'
            'IFS= read -r filter_request\n'
            'IFS= read -r state_request\n'
            'IFS= read -r prompt_request\n'
            '# Simulate OMP root: ack the report and land the worker\n'
            'echo \'{"type":"session","id":"mock"}\'\n'
            'echo \'{"type":"turn_start"}\'\n'
            # Simulate bash tool calls that ack and land
            f'{EXE} {self.db} as root read turn-1\n'
            f'{EXE} {self.db} land w1 {self.repo} main\n'
            'echo \'{"type":"turn_end","message":{"role":"assistant","content":[{"type":"text","text":"Read and landed."}]}}\'\n'
            'echo \'{"type":"agent_end","messages":[{"role":"assistant","content":[{"type":"text","text":"Read and landed."}]}]}\'\n'
        )
        mock_omp.chmod(0o755)

        p = subprocess.run(
            ['node', str(OMP_CONDUCTOR_SCRIPT), str(self.db), str(EXE),
             str(mock_omp), '--once'],
            text=True, capture_output=True,
        )
        self.assertEqual(p.returncode, 0, f'stderr: {p.stderr}')

        # 5. Verify the message was acknowledged.
        inbox = json.loads(self.coord('inbox', 'root'))
        self.assertEqual(len(inbox), 0, 'Root inbox should be empty after the read')

        # 6. Verify the target branch advanced.
        main_tip = self.git('rev-parse', 'main').strip()
        self.assertEqual(main_tip, player_commit)


if __name__ == '__main__':
    unittest.main()
