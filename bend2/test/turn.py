"""Integration checks with a controlled native-process protocol fixture."""
import errno
import importlib.util
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import fixture_teardown

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'

SPEC = importlib.util.spec_from_file_location('receive_fixture', pathlib.Path(__file__).with_name('receive.py'))
RECEIVE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RECEIVE)

COMPLETION_PROTOCOL = r'''
def finish_owned_input():
    for message in coordinator('inbox',model):
        if message['kind']=='task-assignment':
            reviewed=coordinator('delivery',message['id'])
            assert reviewed['body']==expected_task,reviewed
            coordinator('as',model,'read',message['id'])
    confirm_finished_fixture_task('Completed the controlled native protocol task.')
class NativeOutput:
    def __init__(self,output):
        self.output=output
        self.pending=''
        self.native=''
        self.completed=False
    def write(self,text):
        self.pending+=text
        while '\n' in self.pending:
            line,self.pending=self.pending.split('\n',1)
            try: frame=json.loads(line)
            except (ValueError,TypeError): frame={}
            if isinstance(frame,dict):
                if frame.get('type')=='system' and frame.get('subtype')=='init':
                    self.native=frame.get('session_id','')
                if frame.get('type')=='thread.started':
                    self.native=frame.get('thread_id','')
                if frame.get('type')=='response' and frame.get('command')=='get_state' and frame.get('success'):
                    self.native=frame.get('data',{}).get('sessionId','')
                if isinstance(frame.get('stream'),dict) and frame['stream'].get('kind')=='session':
                    self.native=frame['stream'].get('id','')
                terminal=frame.get('type') in ('result','turn.completed','turn.failed') or (
                    frame.get('type')=='agent_end' and frame.get('isTerminal',True)) or (
                    isinstance(frame.get('payload'),dict) and frame['payload'].get('kind')=='run_terminal')
                if terminal and self.native and not self.completed:
                    while coordinator('session',model)['native']!=self.native:
                        time.sleep(.01)
                    finish_owned_input()
                    self.completed=True
            self.output.write(line+'\n')
            self.output.flush()
        return len(text)
    def flush(self): self.output.flush()
    def finish(self):
        if self.pending:
            self.output.write(self.pending)
            self.pending=''
        self.output.flush()
    def __getattr__(self,name): return getattr(self.output,name)
original_stdout=sys.stdout
sys.stdout=NativeOutput(original_stdout)
'''

class Turn(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.cwd=pathlib.Path(self.temp.name)
        self.db=self.cwd/'state.db'
        self.task=self.cwd/'task.txt'
        self.task.write_text('Useful task with "quotes", unicode λ🙂,\nand multiple lines.')
        self.log=self.cwd/'turn.jsonl'
        self.player=self.cwd/'fixture-harness'
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys,pathlib
line=sys.stdin.readline()
prompt=json.loads(line)["message"]["content"]
pathlib.Path("received.txt").write_text(prompt)
print(json.dumps({"type":"system","subtype":"init","session_id":"native-fixture","model":"actual-model"}))
print(json.dumps({"type":"assistant","message":{"content":"text containing \\\"type\\\":\\\"result\\\""}}))
print(json.dumps({"type":"result","result":"Task recorded.","session_id":"native-fixture","is_error":False}))
''')
        self.player.chmod(0o700)
        self.repo = self.cwd / 'repository'
        self.repo.mkdir()
        self.checkouts = self.cwd / 'checkouts'
        self.checkouts.mkdir()
        for argv in (['init', '-q', '-b', 'main'], ['config', 'user.email', 'fixture@example.invalid'],
                     ['config', 'user.name', 'Turn fixture']):
            subprocess.run(['git', '-C', str(self.repo), *argv], check=True, capture_output=True)
        (self.repo / 'seed.txt').write_text('seed\n')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'seed.txt'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '-m', 'seed'],
                       check=True, capture_output=True)
        self.base = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'],
                                   check=True, capture_output=True, text=True).stdout.strip()
        self.call('attach','root','native-fixture','root-session','root-endpoint')
        self.call('role', 'root', 'principal-conductor')
        self.register('worker','root','claude-code','model','high',str(self.cwd),'branch','base')

    def register(self, name, parent, harness, model, effort, workspace=None, branch=None, base=None):
        """Recruit the session into this suite's fixture repository.

        The receiver that recruit registers would run the harness command beside the test's own turn,
        so it is disconnected again.
        """
        self.call('recruit', name, parent, harness, model, effort, str(self.repo),
                  branch or (name + '-branch'), str(self.checkouts / name), self.base)
        return self.call('connect', name, '', '')

    def tearDown(self):
        fixture_teardown.shut_down(EXE, self.db, self.cwd)
        self.temp.cleanup()

    def read_count(self, ident, recipient=None):
        with sqlite3.connect(self.db) as database:
            if recipient is None:
                return database.execute(
                    'SELECT count(*) FROM message_reads WHERE message=?', (ident,)).fetchone()[0]
            return database.execute(
                'SELECT count(*) FROM message_reads WHERE message=? AND recipient=?',
                (ident, recipient)).fetchone()[0]

    def call(self,*args):
        if args[0]=='turn' and args[3]==str(self.player):
            session,turn=args[1:3]
            completed=self.cwd/'completed-native-fixture'
            if self.player.exists():
                completed.write_text('#!'+sys.executable+'\nimport json,os,runpy,subprocess,sys,time\n'
                    + 'config='+repr({'exe':str(EXE),'db':str(self.db)})+'\nmodel='+repr(session)+'\n'
                    + 'expected_task='+repr(self.task.read_text())+'\n'
                    + RECEIVE.COMPLETION_EXCHANGE
                    + COMPLETION_PROTOCOL
                    + 'runpy.run_path('+repr(str(self.player))+',run_name="__main__")\n'
                    + 'sys.stdout.finish()\nsys.stdout=original_stdout\n')
                completed.chmod(0o700)
            args=(*args[:3],str(completed),*args[4:])
        p=subprocess.run([str(EXE),str(self.db),*args],text=True,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)
        return p.stdout

    def turn_reports(self,turn_id):
        """The root's messages from this turn. Baton's own notices, such as a shared finding, arrive beside them."""
        return [row for row in json.loads(self.call('inbox','root')) if row['id'].split(':')[0]==turn_id]

    def generation(self,turn_id):
        return self.cwd / (self.log.name + '.attempt-' + turn_id)

    def run_turn(self,cmd=None,turn_id='turn-1'):
        return self.call('turn','worker',turn_id,str(cmd or self.player),'model','high',str(self.cwd),str(self.task),str(self.log),'')

    @contextmanager
    def direct_wake_fixture(self, *, guidance=None, success=False):
        wakes = self.cwd / 'wakes.txt'
        record_wake = """import sys
with open(sys.argv[1], 'a', encoding='utf-8') as wakes:
    wakes.write(sys.argv[2] + '\\n')
"""
        endpoint = [sys.executable, '-c', record_wake, str(wakes)]
        self.call('connect', 'worker', '', json.dumps(endpoint))
        child = self.cwd / 'direct-wake-fixture'
        child.write_text('#!' + sys.executable + '\n'
                         + f'db = {str(self.db)!r}\nguidance = {guidance!r}\nsuccess = {success!r}\n'
                         + '''
import json, sqlite3, sys

prompt = json.loads(sys.stdin.readline())
assert prompt['message']['content']
if guidance:
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO messages(id,sender,recipient,kind,body) VALUES (?,'root','worker','guidance',?)",
            guidance)
if success:
    print(json.dumps({'type': 'system', 'subtype': 'init', 'session_id': 'wake-fixture'}))
    print(json.dumps({'type': 'result', 'result': 'Direct result.', 'session_id': 'wake-fixture'}))
else:
    print('unframed startup failure')
    sys.stderr.write('diagnosis')
    sys.exit(7)
''')
        child.chmod(0o700)
        try:
            yield child, wakes
        finally:
            stopped = subprocess.run([str(EXE), '--instance-shutdown', str(self.db)],
                                     capture_output=True, text=True)
            self.assertEqual(stopped.returncode, 0, stopped.stderr)

    def test_native_process_output_becomes_parent_report(self):
        self.run_turn()
        self.assertEqual([m['body'] for m in self.turn_reports('turn-1')],['Task recorded.'])
        delivered=(self.cwd/'received.txt').read_text()
        self.assertTrue(delivered.endswith(self.task.read_text()))
        self.assertIn('Message (task-assignment) from worker [id: turn-1:task-input]:',delivered)
        original=json.loads(self.call('delivery','turn-1:task-input'))
        self.assertEqual(original['body'],self.task.read_text())
        self.assertIsNone(original['receipt'])
        self.assertGreater(self.read_count('turn-1:task-input'),0)
        self.assertFalse(json.loads(self.call('session','worker'))['taskCompletion']['open'])
        self.assertEqual(json.loads(self.call('player','worker'))['native'],'native-fixture')
        self.assertEqual(len(self.generation('turn-1').read_text().splitlines()),3)

    def test_direct_launch_guides_work_and_evidence_against_the_assignment(self):
        try:
            self.run_turn()
        finally:
            shutdown = subprocess.run([str(EXE), '--instance-shutdown', str(self.db)],
                                      capture_output=True, text=True)
            self.assertEqual(shutdown.returncode, 0, shutdown.stderr)
        delivered = (self.cwd / 'received.txt').read_text()
        self.assertIn('Message (task-assignment) from worker [id: turn-1:task-input]:', delivered)
        self.assertTrue(delivered.endswith(self.task.read_text()))
        self.assertIn('Report completed work, unfinished work, and any qualification the assignment still requires.',
                      delivered)
        self.assertIn('Revisit established results when changes, gaps, or the assignment warrant further checks.',
                      delivered)
        self.assertIn('Reuse existing findings and record new ones with their supporting evidence and its limits.',
                      delivered)

    def test_completed_turn_retry_does_not_start_another_process(self):
        self.run_turn()
        before=self.generation('turn-1').read_text()
        self.player.unlink()
        self.run_turn()
        self.assertEqual(self.generation('turn-1').read_text(),before)
        self.assertEqual(len(self.turn_reports('turn-1')),1)

    def test_two_real_turns_keep_generations_for_one_output_log(self):
        self.run_turn(turn_id='generation-one')
        first = self.generation('generation-one')
        first_bytes = first.read_bytes()
        self.run_turn(turn_id='generation-two')
        second = self.generation('generation-two')
        self.assertTrue(first.is_file())
        self.assertEqual(first.read_bytes(), first_bytes)
        self.assertIn(b'Task recorded.', first_bytes)
        self.assertIn(b'Task recorded.', second.read_bytes())
        with sqlite3.connect(self.db) as connection:
            rows = connection.execute('SELECT attempt,log,base FROM log_generations ORDER BY attempt').fetchall()
        self.assertEqual(rows, [
            ('generation-one', str(first), str(self.log)),
            ('generation-two', str(second), str(self.log)),
        ])

    def test_turn_id_owned_by_another_player_does_not_replay_its_report(self):
        self.register('other','root','claude-code','model','high',str(self.cwd),'other-branch','base')
        self.call('report','turn-1','other','Other worker report')
        p=subprocess.run([str(EXE),str(self.db),'turn','worker','turn-1',str(self.player),'model','high',str(self.cwd),str(self.task),str(self.log),''],text=True,capture_output=True)
        self.assertNotEqual(p.returncode,0)
        self.assertFalse((self.cwd/'received.txt').exists())
        self.assertEqual(json.loads(self.call('delivery','turn-1'))['sender'],'other')

    def test_startup_output_and_large_input_are_drained_concurrently(self):
        self.task.write_text('large task '*40000)
        self.player.write_text('#!'+sys.executable+'\n'+'import json,sys\nprint(json.dumps({"type":"system","subtype":"init","session_id":"s","detail":"x"*400000}),flush=True)\nline=sys.stdin.readline()\nprompt=json.loads(line)["message"]["content"]\nprint(json.dumps({"type":"result","result":str(len(prompt))}))\n')
        self.run_turn()
        with sqlite3.connect(self.db) as connection:
            prompt,directory=connection.execute('SELECT task,directory FROM direct_turn_requests WHERE id=?',
                                                ('turn-1',)).fetchone()
        self.assertEqual(prompt,self.task.read_text())
        delivered=pathlib.Path(directory) / 'prompt.txt'
        self.assertEqual(self.turn_reports('turn-1')[0]['body'],str(len(delivered.read_text())))

    def test_start_failure_reports_to_parent(self):
        missing=self.cwd/'missing-program'
        self.run_turn(missing)
        inbox=self.turn_reports('turn-1')
        self.assertIn('without a native result (exit 127)',inbox[0]['body'])
        self.assertEqual(inbox[0]['recipient'],'root')
        with sqlite3.connect(self.db) as connection:
            directory=connection.execute('SELECT directory FROM direct_turn_requests WHERE id=?',
                                         ('turn-1',)).fetchone()[0]
        diagnostic=(pathlib.Path(directory)/'native.stderr').read_text()
        self.assertIn(str(missing),diagnostic)
        self.assertIn(os.strerror(errno.ENOENT),diagnostic)

    def test_exit_without_result_reports_failure_and_keeps_logs(self):
        self.player.write_text('#!'+sys.executable+'\nimport sys;sys.stdin.readline();print("unframed startup failure");sys.stderr.write("diagnosis");raise SystemExit(7)\n')
        self.run_turn()
        inbox=json.loads(self.call('inbox','root'))
        self.assertTrue(any('without a native result' in m['body'] for m in inbox))
        self.assertTrue(any('exit 7' in m['body'] for m in inbox))
        self.assertEqual(self.generation('turn-1').read_text(),'unframed startup failure\n')
        with sqlite3.connect(self.db) as connection:
            directory = connection.execute(
                'SELECT directory FROM executions WHERE session=? AND id=?',
                ('worker', 'turn-1')).fetchone()[0]
        self.assertTrue(directory)
        self.assertEqual((pathlib.Path(directory) / 'native.stderr').read_text(),'diagnosis')

    def test_failed_direct_turn_leaves_its_original_input_owed(self):
        with self.direct_wake_fixture() as (child, wakes):
            self.run_turn(child)
            report = json.loads(self.call('delivery', 'turn-1'))
            self.assertEqual(report['recipient'], 'root')
            self.assertIn('without a native result (exit 7)', report['body'])
            self.assertEqual(self.generation('turn-1').read_text(), 'unframed startup failure\n')
            with sqlite3.connect(self.db) as connection:
                execution = connection.execute(
                    'SELECT id, mode, status, directory FROM executions WHERE session=?',
                    ('worker',)).fetchone()
                retained = connection.execute(
                    'SELECT id, body FROM messages WHERE recipient=?', ('worker',)).fetchall()
            turn, mode, status, directory = execution
            self.assertEqual((turn, mode, status), ('turn-1', 'direct', 'exit 7'))
            self.assertEqual((pathlib.Path(directory) / 'native.stderr').read_text(), 'diagnosis')
            self.assertFalse(wakes.exists())
            self.assertEqual(retained, [('turn-1:task-input', self.task.read_text())])
            self.assertEqual(self.read_count('turn-1:task-input'), 0)

    def test_failed_direct_turn_wakes_later_guidance(self):
        guidance = 'later-guidance', 'Keep the original input for recovery.'
        with self.direct_wake_fixture(guidance=guidance) as (child, wakes):
            self.run_turn(child)
            ident, body = guidance
            self.assertEqual(wakes.read_text().splitlines(), [ident])
            with sqlite3.connect(self.db) as connection:
                stored = connection.execute(
                    'SELECT recipient, body FROM messages WHERE id=?', (ident,)).fetchone()
            self.assertEqual(stored, ('worker', body))
            self.call('as', 'root', 'read', ident)
            self.assertEqual(self.read_count(ident), 0)
            self.call('as', 'worker', 'read', ident)
            self.assertGreater(self.read_count(ident, 'worker'), 0)
            self.assertEqual(self.read_count(ident), self.read_count(ident, 'worker'))
            self.assertEqual(self.read_count('turn-1:task-input'), 0)

    def test_successful_direct_turn_wakes_from_the_first_owed_input(self):
        with self.direct_wake_fixture(success=True) as (child, wakes):
            with sqlite3.connect(self.db) as connection:
                connection.execute(
                    "INSERT INTO messages(id,sender,recipient,kind,body)"
                    " VALUES ('earlier-guidance','root','worker','guidance','Keep the pending instruction.')")
            self.run_turn(child)
            report = json.loads(self.call('delivery', 'turn-1'))
            self.assertEqual((report['recipient'], report['body']), ('root', 'Direct result.'))
            self.assertEqual(wakes.read_text().splitlines(), ['earlier-guidance'])
            self.assertEqual(self.read_count('earlier-guidance'), 0)

    def test_omp_prompt_session_route_and_terminal_report(self):
        self.register('omp-worker','root','omp','requested-model','high',str(self.cwd),'omp-branch','base')
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys,pathlib
mode=json.loads(sys.stdin.readline())
assert mode=={'type':'set_interrupt_mode','id':'baton:interrupt-mode','mode':'wait'},mode
request=json.loads(sys.stdin.readline())
assert request['type']=='set_event_filter' and request['id']=='baton:filter' and request['messageUpdates']=='delta' and 'tool_execution_update' not in request['events'] and 'message_end' in request['events'],request
state=json.loads(sys.stdin.readline())
assert state['type']=='get_state'
prompt=json.loads(sys.stdin.readline())['message']
pathlib.Path("received.txt").write_text(prompt)
pathlib.Path("argv.json").write_text(json.dumps(sys.argv))
print(json.dumps({'type':'response','command':'get_state','success':True,'id':state['id'],'data':{'sessionId':'omp-native','model':{'provider':'provider','id':'actual-model'}}}),flush=True)
print(json.dumps({'type':'message_update','assistantMessageEvent':{'type':'text_delta','delta':prompt},'message':{'role':'assistant','content':[{'type':'text','text':prompt}]}}))
print(json.dumps({'type':'tool_execution_update','toolCallId':'tool-1','partialResult':{'content':[{'type':'text','text':prompt}]}}))
print(json.dumps({'type':'message_start','message':{'role':'assistant','content':[]}}))
print(json.dumps({"type":"message_end","message":{"role":"assistant","provider":"provider","model":"actual-model","content":[]}}))
print(json.dumps({"type":"agent_end","isTerminal":False,"messages":[]}))
print(json.dumps({"type":"agent_end","isTerminal":True,"messages":[{"role":"assistant","content":[{"type":"text","text":"First answer"}]},{"role":"assistant","content":[{"type":"thinking","thinking":"private"},{"type":"text","text":"Full final answer λ"}]}]}),flush=True)
for frame in sys.stdin: assert json.loads(frame)['id'].endswith(':confirmed'),frame
''')
        self.call('turn','omp-worker','omp-turn',str(self.player),'requested-model','high',str(self.cwd),str(self.task),str(self.log),'')
        self.assertIn(self.task.read_text(),(self.cwd/'received.txt').read_text())
        self.assertEqual(self.turn_reports('omp-turn')[0]['body'],'Full final answer λ')
        session=json.loads(self.call('player','omp-worker'))
        self.assertEqual(session['native'],'omp-native')
        self.assertEqual(session['observedModel'],'provider/actual-model')
        self.assertEqual(session['model'],'requested-model')
        event_lines=self.generation('omp-turn').read_text().splitlines()
        frames=[json.loads(line) for line in event_lines]
        # The message_end supersedes the running view of its message; the unfinished tool keeps its last update.
        self.assertNotIn('message_update', [f.get('type') for f in frames])
        self.assertEqual([f['partialResult']['content'][0]['text'] for f in frames if f.get('type')=='tool_execution_update'], [(self.cwd/'received.txt').read_text()])
        with sqlite3.connect(self.db) as connection:
            stored_event=connection.execute('SELECT event FROM turns WHERE id=?',('omp-turn',)).fetchone()[0]
        observed=json.loads(stored_event)
        self.assertEqual(observed['type'],'agent_end')
        self.assertIs(observed['isTerminal'],True)
        self.assertEqual([message['role'] for message in observed['messages']],['assistant','assistant'])
        compact=next(frame for frame in frames
                     if frame.get('type')=='agent_end' and frame.get('isTerminal') is True)
        self.assertEqual(compact['text'],'Full final answer λ')
        self.assertEqual(compact['textCharacters'],len('Full final answer λ'))
        self.assertEqual(compact['messageCount'],2)
        args=json.loads((self.cwd/'argv.json').read_text())
        self.assertEqual(args[args.index('--mode')+1],'rpc')
        self.assertEqual(args[args.index('--session-dir')+1],str(self.db)+'.sessions')
        self.assertEqual(args[args.index('--extension')+1],str(ROOT/'bend2/scripts/omp-completion.mjs'))
        self.call('turn','omp-worker','omp-turn-2',str(self.player),'requested-model','high',str(self.cwd),str(self.task),str(self.cwd/'second.jsonl'),'omp-native')
        resumed=json.loads((self.cwd/'argv.json').read_text())
        self.assertEqual(resumed[resumed.index('--resume')+1],'omp-native')
        self.assertEqual(resumed[resumed.index('--session-dir')+1],args[args.index('--session-dir')+1])
        self.assertEqual(resumed[resumed.index('--extension')+1],args[args.index('--extension')+1])

    def test_omp_completion_extension_registers_and_calls_baton_tool(self):
        result = subprocess.run(['node', str(ROOT/'bend2/test/omp-completion-extension.mjs')],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('OMP session_stop gate and completion tool invoke Baton:ok', result.stdout)

    def test_omp_frame_retention_uses_exact_json_type(self):
        self.register('omp-worker','root','omp','model','low',str(self.cwd),'omp-branch','base')
        retained = [
            '{"type":null,"probe":"null"}',
            '{"type":123,"probe":"number"}',
            '{"type":["message_update"],"probe":"array"}',
            '{"probe":"message_update"}',
            r'{"type":"message_update\u0000suffix","probe":"nul suffix"}',
            '{invalid JSON containing message_update}',
        ]
        # Two running views of one unfinished message, their type written in two ways.
        updates = [
            '  {"message":{"content":"prefix"},"type":"message_update"}  ',
            r'{"typ\u0065":"message_\u0075pdate","probe":"escaped"}',
        ]
        final_text = "Final answer with apostrophe ' and unicode λ🙂."
        terminal = json.dumps({'type':'agent_end','isTerminal':True,'messages':[
            {'role':'assistant','content':[{'type':'text','text':final_text}]}]})
        (self.cwd/'events.jsonl').write_text('\n'.join(retained+updates+[terminal])+'\n')
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,pathlib,sys
mode=json.loads(sys.stdin.readline())
assert mode['type']=='set_interrupt_mode' and mode['mode']=='wait',mode
sys.stdin.readline()
state=json.loads(sys.stdin.readline())
sys.stdin.readline()
print(json.dumps({'type':'response','id':state['id'],'command':'get_state',
                  'success':True,'data':{'sessionId':'omp-retained-native'}}),flush=True)
print(pathlib.Path('events.jsonl').read_text(),end='',flush=True)
for frame in sys.stdin: assert json.loads(frame)['id'].endswith(':confirmed'),frame
''')
        self.call('turn','omp-worker','retained-turn',str(self.player),'model','low',str(self.cwd),str(self.task),str(self.log),'')
        note='{"type":"baton_event_filter","requested":"array+delta","active":false,"outcome":"unacknowledged"}'
        lines=self.generation('retained-turn').read_text().splitlines()
        header=json.loads(lines.pop(0))
        self.assertEqual((header['type'],header['command'],header['success'],header['data']),
                         ('response','get_state',True,{'sessionId':'omp-retained-native'}))
        self.assertEqual(lines[:len(retained)], retained)
        compact=json.loads(lines[len(retained)])
        self.assertEqual(compact['type'],'agent_end')
        self.assertEqual(compact['text'],final_text)
        self.assertEqual(compact['textCharacters'],len(final_text))
        self.assertEqual(compact['eventBytes'],len(terminal.encode()))
        self.assertEqual(compact['full']['turnsRow'],'retained-turn')
        self.assertEqual(compact['full']['log'],str(self.generation('retained-turn')))
        # The end of the turn writes the newest view of a message that never ended.
        self.assertEqual(lines[len(retained)+1:],[updates[-1],note])
        self.assertEqual(json.loads(self.call('delivery','retained-turn'))['body'],final_text)

    def test_omp_empty_terminal_envelope_delivers_streamed_trial_report(self):
        # Actual issue-608-reclaim native output, 2026-09-27 cutover trial.
        events = (ROOT / 'bend2/test/fixtures/issue608-omp-report.jsonl').read_text()
        final, terminal = [json.loads(line) for line in events.splitlines()]
        expected = '\n'.join(c['text'] for c in final['message']['content'] if c['type'] == 'text')
        self.assertEqual(terminal['messages'], [])
        self.register('omp-worker','root','omp','deepseek/deepseek-flash','low',str(self.cwd),'omp-branch','base')
        self.call('logs','omp-worker','quiet')
        (self.cwd / 'events.jsonl').write_text(events)
        receiver = self.cwd / 'root-receiver.py'
        receiver.write_text('import json,pathlib,sqlite3,sys\n'
                            'db, output, report = sys.argv[1:]\n'
                            'with sqlite3.connect(db) as connection:\n'
                            ' row = connection.execute("SELECT kind,body FROM messages WHERE id=?", (report,)).fetchone()\n'
                            'if row[0] != "report": sys.exit(0)\n'
                            'body=row[1]\n'
                            'with pathlib.Path(output).open("a") as stream: stream.write(json.dumps(body)+"\\n")\n')
        received = self.cwd / 'root-reports.jsonl'
        endpoint = json.dumps([sys.executable, str(receiver), str(self.db), str(received)])
        self.call('attach','root','native-fixture','root-session',endpoint)
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,pathlib,sys
mode=json.loads(sys.stdin.readline())
assert mode['type']=='set_interrupt_mode' and mode['mode']=='wait',mode
sys.stdin.readline()
state=json.loads(sys.stdin.readline())
sys.stdin.readline()
print(json.dumps({'type':'response','id':state['id'],'command':'get_state',
                  'success':True,'data':{'sessionId':'omp-trial-native'}}),flush=True)
print(pathlib.Path('events.jsonl').read_text(),end='',flush=True)
for frame in sys.stdin: assert json.loads(frame)['id'].endswith(':confirmed'),frame
''')
        self.call('turn','omp-worker','trial-report',str(self.player),'deepseek/deepseek-flash','low',str(self.cwd),str(self.task),str(self.log),'')
        self.assertEqual(json.loads(self.call('delivery','trial-report'))['body'], expected)
        self.assertEqual(self.turn_reports('trial-report')[0]['body'], expected)
        note='{"type":"baton_event_filter","requested":"array+delta","active":false,"outcome":"unacknowledged"}'
        lines=self.generation('trial-report').read_text().splitlines()
        compact=json.loads(lines[0])
        self.assertEqual(compact['type'],'agent_end')
        self.assertEqual(compact['messageCount'],0)
        self.assertEqual(compact['textCharacters'],len(expected))
        self.assertEqual(compact['eventBytes'],len(events.splitlines()[1].encode()))
        self.assertEqual(compact['text'],expected)
        self.assertEqual(compact['full']['turnsRow'],'trial-report')
        self.assertEqual(lines[1],note)
        self.assertEqual(len(lines),2)
        self.assertEqual([json.loads(line) for line in received.read_text().splitlines()], [expected])
        self.player.unlink()
        self.call('turn','omp-worker','trial-report',str(self.player),'deepseek/deepseek-flash','low',str(self.cwd),str(self.task),str(self.log),'')
        self.assertEqual(len(json.loads(self.call('turns','omp-worker'))),1)
        self.assertEqual([json.loads(line) for line in received.read_text().splitlines()], [expected])

    def test_omp_guidance_receipt_follows_native_steer_acceptance(self):
        self.register('omp-worker','root','omp','requested-model','low',str(self.cwd),'omp-branch','base')
        body='Change focus now: report the guidance label indigo λ.'
        self.call('message','guidance-1','root','omp-worker','guidance',body)
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys,pathlib,sqlite3,subprocess
mode=json.loads(sys.stdin.readline())
assert mode['type']=='set_interrupt_mode' and mode['mode']=='wait',mode
json.loads(sys.stdin.readline())
state=json.loads(sys.stdin.readline())
prompt=json.loads(sys.stdin.readline())
assert prompt['type']=='prompt'
print(json.dumps({'type':'response','command':'get_state','success':True,'id':state['id'],'data':{'sessionId':'omp-guided','model':{'provider':'deepseek','id':'deepseek-flash'}}}),flush=True)
print(json.dumps({'type':'agent_end','isTerminal':False,'messages':[]}),flush=True)
guide=json.loads(sys.stdin.readline())
assert guide['type']=='steer'
db=sys.argv[sys.argv.index('--session-dir')+1].removesuffix('.sessions')
with sqlite3.connect(db) as conn:
    assert conn.execute('SELECT receipt FROM messages WHERE id=?',(guide['id'],)).fetchone()[0] is None
pathlib.Path('guidance.json').write_text(json.dumps(guide))
response={'type':'response','command':'steer','success':True,'id':guide['id']}
print(json.dumps(response),flush=True)
subprocess.run([BATON_EXE,db,'as','omp-worker','read',guide['id']],check=True,stdout=subprocess.DEVNULL)
print(json.dumps({'type':'agent_end','isTerminal':True,'messages':[{'role':'assistant','content':[{'type':'text','text':guide['message']}]}]}),flush=True)
for frame in sys.stdin: assert json.loads(frame)['id'].endswith(':confirmed'),frame
'''.replace('BATON_EXE',repr(str(EXE))))
        self.call('turn','omp-worker','guided-turn',str(self.player),'requested-model','low',str(self.cwd),str(self.task),str(self.log),'')
        self.assertEqual(json.loads((self.cwd/'guidance.json').read_text())['message'],
                         'Message (guidance) from root [id: guidance-1]:\n'+body)
        self.assertIsNone(json.loads(self.call('delivery','guidance-1'))['receipt'])
        self.assertGreater(self.read_count('guidance-1','omp-worker'),0)
        self.assertTrue(json.loads(self.call('delivery','guided-turn'))['body'].endswith(body))
        self.assertEqual(json.loads(self.call('inbox','omp-worker')),[])

    def test_omp_receives_its_task_once_and_later_input_after_it_names_its_conversation(self):
        # OMP answers the two set-up requests before it names its conversation.
        self.register('omp-worker','root','omp','requested-model','low',str(self.cwd),'omp-branch','base')
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys,pathlib,subprocess
requests=[json.loads(sys.stdin.readline()) for _ in range(4)]
assert [request['type'] for request in requests]==['set_interrupt_mode','set_event_filter','get_state','prompt'],requests
def answer(request,**data):
    print(json.dumps({'type':'response','id':request['id'],'command':request['type'],'success':True,**data}),flush=True)
answer(requests[0])
answer(requests[1],data={key:requests[1][key] for key in ('events','messageUpdates')})
db=sys.argv[sys.argv.index('--session-dir')+1].removesuffix('.sessions')
subprocess.run([BATON_EXE,db,'message','early-input','root','omp-worker','report','Early words.'],check=True,stdout=subprocess.DEVNULL)
answer(requests[2],data={'sessionId':'omp-named','model':{'provider':'deepseek','id':'deepseek-flash'}})
answer(requests[3])
steer=json.loads(sys.stdin.readline())
pathlib.Path('first-steer.json').write_text(json.dumps(steer))
answer(steer)
print(json.dumps({'type':'agent_end','isTerminal':True,'messages':[{'role':'assistant','content':[{'type':'text','text':'Done.'}]}]}),flush=True)
for frame in sys.stdin: assert json.loads(frame)['id'].endswith(':confirmed'),frame
'''.replace('BATON_EXE',repr(str(EXE))))
        self.call('turn','omp-worker','named-turn',str(self.player),'requested-model','low',str(self.cwd),str(self.task),str(self.log),'')
        self.assertEqual(json.loads((self.cwd/'first-steer.json').read_text())['message'],
                         'Message (report) from root [id: early-input]:\nEarly words.')
        with sqlite3.connect(self.db) as database:
            self.assertIn(('named-turn',), database.execute(
                "SELECT attempt FROM message_reads WHERE message='early-input'").fetchall())

    def test_omp_delta_filter_echo_activates_the_projection(self):
        self.register('omp-worker','root','omp','requested-model','low',str(self.cwd),'omp-branch','base')
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys,pathlib
mode=json.loads(sys.stdin.readline())
assert mode['type']=='set_interrupt_mode' and mode['mode']=='wait',mode
request=json.loads(sys.stdin.readline())
events=request['events']
assert request['type']=='set_event_filter' and request['id']=='baton:filter' and request['messageUpdates']=='delta' and 'tool_execution_update' not in events and 'message_end' in events,request
emitted=[]
def emit(frame):
    line=json.dumps(frame)
    emitted.append(line)
    print(line,flush=True)
print(json.dumps({'type':'response','id':'baton:filter','command':'set_event_filter','success':True,'data':{'events':events,'messageUpdates':'delta'}}),flush=True)
state=json.loads(sys.stdin.readline())
assert state['type']=='get_state'
prompt=json.loads(sys.stdin.readline())['message']
emit({'type':'response','command':'get_state','success':True,'id':state['id'],'data':{'sessionId':'omp-delta','model':{'provider':'provider','id':'actual-model'}}})
emit({'type':'message_update','messageId':'m1','assistantMessageEvent':{'type':'text_delta','delta':'partial λ'}})
emit({'type':'message_end','message':{'id':'m1','role':'assistant','provider':'provider','model':'actual-model','content':[{'type':'text','text':'delta answer λ'}]}})
emit({'type':'agent_end','isTerminal':True,'messages':[{'role':'assistant','content':[{'type':'text','text':'delta answer λ'}]}]})
pathlib.Path('emitted.jsonl').write_text(chr(10).join(emitted)+chr(10))
''')
        self.call('turn','omp-worker','delta-turn',str(self.player),'requested-model','low',str(self.cwd),str(self.task),str(self.log),'')
        frames=[json.loads(line) for line in self.generation('delta-turn').read_text().splitlines()]
        self.assertEqual([f['type'] for f in frames],['response','response','message_end','agent_end','baton_event_filter'])
        echoed=frames[0]
        self.assertEqual((echoed['type'],echoed['id'],echoed['command'],echoed['success']),('response','baton:filter','set_event_filter',True))
        self.assertEqual(echoed['data']['messageUpdates'],'delta')
        self.assertNotIn('tool_execution_update',echoed['data']['events'])
        self.assertEqual(frames[-1],{'type':'baton_event_filter','selection':'array+delta','active':True})
        wire=[json.loads(line) for line in (self.cwd/'emitted.jsonl').read_text().splitlines()]
        self.assertEqual([f for f in wire if f['type']=='message_update'],
                         [{'type':'message_update','messageId':'m1','assistantMessageEvent':{'type':'text_delta','delta':'partial λ'}}])
        self.assertEqual(json.loads(self.call('delivery','delta-turn'))['body'],'delta answer λ')
        self.assertEqual(json.loads(self.call('player','omp-worker'))['native'],'omp-delta')

    def test_omp_diagnostic_level_requests_full_event_selection(self):
        self.register('omp-worker','root','omp','requested-model','low',str(self.cwd),'omp-branch','base')
        self.call('logs','omp-worker','diagnostic')
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys
mode=json.loads(sys.stdin.readline())
assert mode['type']=='set_interrupt_mode' and mode['mode']=='wait',mode
request=json.loads(sys.stdin.readline())
assert request=={'type':'set_event_filter','id':'baton:filter','events':None,'messageUpdates':'full'},request
print(json.dumps({'type':'response','id':'baton:filter','command':'set_event_filter','success':True,'data':{'events':None,'messageUpdates':'full'}}),flush=True)
state=json.loads(sys.stdin.readline())
assert state['type']=='get_state'
prompt=json.loads(sys.stdin.readline())['message']
print(json.dumps({'type':'response','command':'get_state','success':True,'id':state['id'],'data':{'sessionId':'omp-full','model':{'provider':'provider','id':'actual-model'}}}),flush=True)
print(json.dumps({'type':'tool_execution_update','toolCallId':'tool-1','partialResult':{'content':[{'type':'text','text':'partial λ'}]}}),flush=True)
print(json.dumps({'type':'message_end','message':{'role':'assistant','provider':'provider','model':'actual-model','content':[{'type':'text','text':'full answer λ'}]}}),flush=True)
print(json.dumps({'type':'agent_end','isTerminal':True,'messages':[{'role':'assistant','content':[{'type':'text','text':'full answer λ'}]}]}),flush=True)
''')
        self.call('turn','omp-worker','full-turn',str(self.player),'requested-model','low',str(self.cwd),str(self.task),str(self.log),'')
        frames=[json.loads(line) for line in self.generation('full-turn').read_text().splitlines()]
        progress=next(frame for frame in frames if frame.get('type')=='tool_execution_update')
        self.assertEqual(progress['partialResult']['content'][0]['text'],'partial λ')
        self.assertEqual(frames[-1],{'type':'baton_event_filter','selection':'null+full','active':True})
        self.assertEqual(json.loads(self.call('delivery','full-turn'))['body'],'full answer λ')

    def test_omp_filter_refusal_is_recorded_and_turn_completes(self):
        self.register('omp-worker','root','omp','requested-model','low',str(self.cwd),'omp-branch','base')
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys
mode=json.loads(sys.stdin.readline())
assert mode['type']=='set_interrupt_mode' and mode['mode']=='wait',mode
request=json.loads(sys.stdin.readline())
assert request['type']=='set_event_filter'
print(json.dumps({'type':'response','id':'baton:filter','command':'set_event_filter','success':False,'error':'Unknown request type set_event_filter'}),flush=True)
state=json.loads(sys.stdin.readline())
assert state['type']=='get_state'
prompt=json.loads(sys.stdin.readline())['message']
print(json.dumps({'type':'response','command':'get_state','success':True,'id':state['id'],'data':{'sessionId':'omp-refused','model':{'provider':'provider','id':'actual-model'}}}),flush=True)
print(json.dumps({'type':'message_update','assistantMessageEvent':{'type':'text_delta','delta':'partial λ'},'message':{'role':'assistant','content':[{'type':'text','text':'partial λ'}]}}),flush=True)
print(json.dumps({'type':'message_end','message':{'role':'assistant','provider':'provider','model':'actual-model','content':[{'type':'text','text':'refused answer λ'}]}}),flush=True)
print(json.dumps({'type':'agent_end','isTerminal':True,'messages':[{'role':'assistant','content':[{'type':'text','text':'refused answer λ'}]}]}),flush=True)
''')
        self.call('turn','omp-worker','refused-turn',str(self.player),'requested-model','low',str(self.cwd),str(self.task),str(self.log),'')
        frames=[json.loads(line) for line in self.generation('refused-turn').read_text().splitlines()]
        self.assertEqual([f['message']['content'][0]['text'] for f in frames
                          if f.get('type') in ('message_update','message_end')], ['refused answer λ'])
        self.assertIs(frames[0]['success'],False)
        self.assertEqual(frames[-1],{'type':'baton_event_filter','requested':'array+delta','active':False,'outcome':'refused'})
        self.assertEqual(json.loads(self.call('delivery','refused-turn'))['body'],'refused answer λ')
        self.assertEqual(json.loads(self.call('player','omp-worker'))['native'],'omp-refused')

    def test_omp_filter_refusal_without_id_is_recorded_and_turn_completes(self):
        # OMP 17.4 answers an unknown set_event_filter request with success
        # false and no id (issue #769). The refusal still names the command.
        self.register('omp-worker','root','omp','requested-model','low',str(self.cwd),'omp-branch','base')
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys
mode=json.loads(sys.stdin.readline())
assert mode['type']=='set_interrupt_mode' and mode['mode']=='wait',mode
request=json.loads(sys.stdin.readline())
assert request['type']=='set_event_filter'
print(json.dumps({'type':'response','command':'set_event_filter','success':False,'error':'Unknown command: set_event_filter'}),flush=True)
state=json.loads(sys.stdin.readline())
assert state['type']=='get_state'
prompt=json.loads(sys.stdin.readline())['message']
print(json.dumps({'type':'response','command':'get_state','success':True,'id':state['id'],'data':{'sessionId':'omp-refused-noid','model':{'provider':'provider','id':'actual-model'}}}),flush=True)
print(json.dumps({'type':'message_end','message':{'role':'assistant','provider':'provider','model':'actual-model','content':[{'type':'text','text':'refused answer λ'}]}}),flush=True)
print(json.dumps({'type':'agent_end','isTerminal':True,'messages':[{'role':'assistant','content':[{'type':'text','text':'refused answer λ'}]}]}),flush=True)
''')
        self.call('turn','omp-worker','refused-noid-turn',str(self.player),'requested-model','low',str(self.cwd),str(self.task),str(self.log),'')
        frames=[json.loads(line) for line in self.generation('refused-noid-turn').read_text().splitlines()]
        self.assertIs(frames[0]['success'],False)
        self.assertNotIn('id',frames[0])
        self.assertEqual(frames[-1],{'type':'baton_event_filter','requested':'array+delta','active':False,'outcome':'refused'})
        self.assertEqual(json.loads(self.call('delivery','refused-noid-turn'))['body'],'refused answer λ')
        self.assertEqual(json.loads(self.call('player','omp-worker'))['native'],'omp-refused-noid')

    def test_omp_nonmatching_filter_answers_stay_inactive(self):
        self.register('omp-worker','root','omp','requested-model','low',str(self.cwd),'omp-branch','base')
        scenarios = {
            'false-success': {'type':'response','id':'baton:filter','command':'set_event_filter','success':False,
                              'error':'Unknown request type set_event_filter'},
            'missing-events': {'type':'response','id':'baton:filter','command':'set_event_filter','success':True,
                               'data':{'messageUpdates':'delta'}},
            'restricted-events': {'type':'response','id':'baton:filter','command':'set_event_filter','success':True,
                                  'data':{'events':['message_end'],'messageUpdates':'delta'}},
        }
        expected = {'false-success':'refused','missing-events':'unconfirmed','restricted-events':'unconfirmed'}
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys,pathlib
mode=json.loads(sys.stdin.readline())
assert mode['type']=='set_interrupt_mode' and mode['mode']=='wait',mode
request=json.loads(sys.stdin.readline())
assert request['type']=='set_event_filter' and request['id']=='baton:filter' and request['messageUpdates']=='delta' and 'tool_execution_update' not in request['events'] and 'message_end' in request['events'],request
print(json.dumps(json.loads(pathlib.Path('scenario.json').read_text())),flush=True)
state=json.loads(sys.stdin.readline())
assert state['type']=='get_state'
prompt=json.loads(sys.stdin.readline())['message']
print(json.dumps({'type':'response','command':'get_state','success':True,'id':state['id'],'data':{'sessionId':'omp-partial','model':{'provider':'provider','id':'actual-model'}}}),flush=True)
print(json.dumps({'type':'message_end','message':{'role':'assistant','provider':'provider','model':'actual-model','content':[{'type':'text','text':'partial answer λ'}]}}),flush=True)
print(json.dumps({'type':'agent_end','isTerminal':True,'messages':[{'role':'assistant','content':[{'type':'text','text':'partial answer λ'}]}]}),flush=True)
''')
        for name, reply in scenarios.items():
            (self.cwd/'scenario.json').write_text(json.dumps(reply))
            self.task.write_text('run ' + name)
            turn_log = self.log.with_suffix('.' + name + '.jsonl')
            self.call('turn','omp-worker',name + '-turn',str(self.player),'requested-model','low',str(self.cwd),str(self.task),str(turn_log),'')
            generated=pathlib.Path(str(turn_log)+'.attempt-'+name+'-turn')
            frames=[json.loads(line) for line in generated.read_text().splitlines()]
            self.assertEqual(frames[0],reply,name)
            self.assertEqual(frames[-1],{'type':'baton_event_filter','requested':'array+delta','active':False,'outcome':expected[name]},name)
            self.assertEqual(json.loads(self.call('delivery',name + '-turn'))['body'],'partial answer λ',name)
        self.assertEqual(json.loads(self.call('player','omp-worker'))['native'],'omp-partial')

    def test_muse_resumed_turn_reads_new_task_in_recorded_session(self):
        self.register('muse-worker','root','muse','requested-model','low',str(self.cwd),'muse-branch','base')
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys,pathlib
args=sys.argv
assert args[1]=='exec'
prompt=pathlib.Path(args[args.index('--prompt-file')+1]).read_text()
pathlib.Path('received.txt').write_text(prompt)
session=args[args.index('--session-id')+1] if '--session-id' in args else 'native-muse'
print(json.dumps({'stream':{'kind':'session','id':session},'payload_type':'run.model.configured','payload':{'kind':'run_model_configured','model_id':'actual-muse'}}))
print(json.dumps({'stream':{'kind':'session','id':session},'payload_type':'turn.input.user','payload':{'kind':'turn_input_user','command_id':'muse-primary'}}))
print(json.dumps({'stream':{'kind':'session','id':session},'payload_type':'run.terminal.completed','payload':{'kind':'run_terminal','terminal':'completed','command_id':'muse-primary','text':prompt}}))
''')
        self.call('turn','muse-worker','muse-1',str(self.player),'requested-model','low',str(self.cwd),str(self.task),str(self.log),'')
        native=json.loads(self.call('player','muse-worker'))['native']
        self.assertEqual(native,'native-muse')
        self.task.write_text('Continue with a new task λ.')
        self.call('turn','muse-worker','muse-2',str(self.player),'requested-model','low',str(self.cwd),str(self.task),str(self.cwd/'resumed.jsonl'),native)
        self.assertIn(self.task.read_text(),(self.cwd/'received.txt').read_text())
        reports=json.loads(self.call('inbox','root'))
        self.assertEqual([r['id'] for r in reports],['muse-1','muse-2'])
        self.assertEqual(reports[-1]['body'],(self.cwd/'received.txt').read_text())
        self.assertEqual(json.loads(self.call('player','muse-worker'))['native'],native)

    def test_codex_command_pairs_keep_completed_and_unfinished_commands_at_each_level(self):
        self.register('codex-worker','root','codex','gpt-6-astra','low')
        self.player.write_text('#!'+sys.executable+'\n'+'''import pathlib,sys
sys.stdin.read()
print(pathlib.Path('codex-events.jsonl').read_text(),end='',flush=True)
''')
        native=''
        for level in ('default','quiet','diagnostic'):
            with self.subTest(level=level):
                self.call('logs','codex-worker',level)
                started=json.dumps({'type':'item.started','item':{'type':'command_execution',
                                   'id':'cmd-paired','command':'paired '+level,'status':'in_progress'}})
                completed=json.dumps({'type':'item.completed','item':{'type':'command_execution',
                                     'id':'cmd-paired','command':'paired '+level,'status':'completed',
                                     'exit_code':0,'aggregated_output':'full output λ '+level}})
                unpaired=json.dumps({'type':'item.completed','item':{'type':'command_execution',
                                    'id':'cmd-unpaired','command':'unpaired '+level,'status':'completed',
                                    'exit_code':1,'aggregated_output':'retained failure '+level}})
                unfinished=json.dumps({'type':'item.started','item':{'type':'command_execution',
                                      'id':'cmd-unfinished','command':'unfinished '+level,'status':'in_progress'}})
                raw=[
                    json.dumps({'type':'item.started','item':{'type':'command_execution','command':'id-less one'}}),
                    json.dumps({'type':'item.started','item':{'type':'command_execution','command':'id-less two'}}),
                    json.dumps({'type':'item.started','item':{'type':'command_execution','id':'','command':'empty id'}}),
                    json.dumps({'type':'item.started','item':{'type':'command_execution','id':7,'command':'non-text id'}}),
                    json.dumps({'type':'item.completed','item':{'type':'command_execution','aggregated_output':'id-less output'}}),
                    json.dumps({'type':'item.started','item':{'type':'file_change','id':'cmd-paired','changes':[]}}),
                    '{"type":"item.started","item":',
                    '{"probe":"after completed command"}',
                ]
                frames=[json.dumps({'type':'thread.started','thread_id':'native-codex-pairs'}),
                        started,completed,unpaired,*raw,unfinished,
                        json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'Done '+level}}),
                        json.dumps({'type':'turn.completed','usage':{'input_tokens':1,'output_tokens':1}})]
                (self.cwd/'codex-events.jsonl').write_text('\n'.join(frames)+'\n')
                turn='codex-pairs-'+level
                self.call('turn','codex-worker',turn,str(self.player),'gpt-6-astra','low',
                          str(self.cwd),str(self.task),str(self.log),native)
                lines=self.generation(turn).read_text().splitlines()
                self.assertEqual(lines.count(completed),1)
                self.assertEqual(lines.count(unpaired),1)
                self.assertEqual(lines.count(unfinished),1)
                self.assertLess(lines.index(completed),lines.index(raw[-1]))
                for line in raw:
                    self.assertIn(line,lines)
                if level=='diagnostic':
                    self.assertEqual(lines,frames)
                else:
                    self.assertNotIn(started,lines)
                native=json.loads(self.call('player','codex-worker'))['native']
                self.assertEqual(native,'native-codex-pairs')
                self.assertEqual(json.loads(self.call('inbox','root'))[-1]['body'],'Done '+level)

    def test_codex_terminal_report_uses_final_message_and_resumes_native_thread(self):
        self.register('codex-worker','root','codex','gpt-6-astra','low',str(self.cwd),'codex-branch','base')
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys,pathlib,os
args=sys.argv
native_args=args[3:] if args[1:3]==['-c','forced_login_method="chatgpt"'] else args[1:]
assert native_args[0]=='exec'
assert '--ephemeral' not in args
pathlib.Path('argv.json').write_text(json.dumps(args))
prompt=sys.stdin.read()
pathlib.Path('received.txt').write_text(prompt)
with pathlib.Path('native-launches.jsonl').open('a') as launches:
    launches.write(json.dumps({'args':args[1:],'cwd':os.getcwd(),'prompt':prompt,
                              'apiKeyVariablesPresent':[key for key in ('OPENAI_API_KEY','CODEX_API_KEY') if key in os.environ]})+'\\n')
print(json.dumps({'type':'thread.started','thread_id':'native-codex'}))
print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'Working on it.'}}))
print(json.dumps({'type':'item.started','item':{'type':'command_execution','id':'cmd-reused','command':prompt,'status':'in_progress'}}))
print(json.dumps({'type':'item.completed','item':{'type':'command_execution','id':'cmd-reused','command':prompt,'status':'completed','exit_code':0,'aggregated_output':'Output '+prompt}}))
print(json.dumps({'type':'item.completed','item':{'type':'command_execution','aggregated_output':'tool output'}}))
print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':prompt}}))
print(json.dumps({'type':'turn.completed','usage':{'input_tokens':42,'output_tokens':7}}))
''')
        with patch.dict(os.environ, {'OPENAI_API_KEY':'controlled-unused-key', 'CODEX_API_KEY':'controlled-unused-key'}):
            self.call('turn','codex-worker','codex-1',str(self.player),'gpt-6-astra','low',str(self.cwd),str(self.task),str(self.log),'')
        session=json.loads(self.call('player','codex-worker'))
        self.assertEqual(session['native'],'native-codex')
        self.assertEqual(session['observedModel'],'')
        self.assertEqual(json.loads(self.call('inbox','root'))[0]['body'],(self.cwd/'received.txt').read_text())
        initial_prompt=(self.cwd/'received.txt').read_text()
        self.task.write_text('Next instruction with trailing newline.\n')
        with patch.dict(os.environ, {'OPENAI_API_KEY':'controlled-unused-key', 'CODEX_API_KEY':'controlled-unused-key'}):
            self.call('turn','codex-worker','codex-2',str(self.player),'gpt-6-astra','low',str(self.cwd),str(self.task),str(self.cwd/'second.jsonl'),session['native'])
        args=json.loads((self.cwd/'argv.json').read_text())
        launches=[json.loads(line) for line in (self.cwd/'native-launches.jsonl').read_text().splitlines()]
        for launch, subcommand, prompt in zip(launches, [['exec'],['exec','resume','native-codex']], [initial_prompt,(self.cwd/'received.txt').read_text()]):
            self.assertEqual(launch['args'][:2], ['-c','forced_login_method="chatgpt"'])
            self.assertEqual(launch['args'][2:2+len(subcommand)],subcommand)
            configs=[launch['args'][i+1] for i,arg in enumerate(launch['args']) if arg=='-c']
            self.assertEqual(configs[:2],['forced_login_method="chatgpt"','model_reasoning_effort="low"'])
            self.assertEqual([config.partition('=')[0] for config in configs[2:]],['hooks.Stop','hooks.PostToolUse'])
            self.assertIn('--dangerously-bypass-hook-trust',launch['args'])
            self.assertEqual(launch['args'][launch['args'].index('--model')+1],'gpt-6-astra')
            self.assertEqual(launch['apiKeyVariablesPresent'],[])
            self.assertEqual(launch['cwd'],str(self.cwd))
            self.assertEqual(launch['prompt'],prompt)
        self.assertEqual(len(launches),2)
        for turn,base_log,prompt in (('codex-1',self.log,initial_prompt),
                                    ('codex-2',self.cwd/'second.jsonl',(self.cwd/'received.txt').read_text())):
            frames=[json.loads(line) for line in pathlib.Path(str(base_log)+'.attempt-'+turn).read_text().splitlines()]
            commands=[frame for frame in frames if frame.get('item',{}).get('id')=='cmd-reused']
            self.assertEqual(commands,[{'type':'item.completed','item':{'type':'command_execution',
                                        'id':'cmd-reused','command':prompt,'status':'completed',
                                        'exit_code':0,'aggregated_output':'Output '+prompt}}])
        self.assertEqual(json.loads(self.call('player','codex-worker'))['native'],session['native'])
        self.assertEqual(args[-1],'-')
        self.assertEqual(json.loads(self.call('inbox','root'))[-1]['body'],(self.cwd/'received.txt').read_text())
        self.player.unlink()
        self.call('turn','codex-worker','codex-2',str(self.player),'gpt-6-astra','low',str(self.cwd),str(self.task),str(self.cwd/'second.jsonl'),session['native'])
        self.assertEqual(len(json.loads(self.call('turns','codex-worker'))),2)

    def test_codex_failed_turn_retains_native_failure_for_parent(self):
        self.register('codex-worker','root','codex','gpt-6-astra','low',str(self.cwd),'codex-branch','base')
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys
sys.stdin.read()
print(json.dumps({'type':'thread.started','thread_id':'failed-codex'}))
print(json.dumps({'type':'item.started','item':{'type':'command_execution','id':'unfinished','command':'still running','status':'in_progress'}}))
print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'Unfinished work.'}}))
print(json.dumps({'type':'turn.failed','error':{'message':'Provider refused request'}}))
sys.exit(1)
''')
        self.call('turn','codex-worker','codex-failed',str(self.player),'gpt-6-astra','low',str(self.cwd),str(self.task),str(self.log),'')
        frames=[json.loads(line) for line in self.generation('codex-failed').read_text().splitlines()]
        self.assertIn({'type':'item.started','item':{'type':'command_execution','id':'unfinished',
                       'command':'still running','status':'in_progress'}},frames)
        report=json.loads(self.call('delivery','codex-failed'))
        event=json.loads(report['body'])
        self.assertEqual(event['nativeEvent']['type'],'turn.failed')
        self.assertEqual(event['result'],'Provider refused request')
        self.assertEqual(event['is_error'],1)


    def test_unresumable_conversation_restarts_fresh_and_finishes_the_task(self):
        # OMP answers "not found" for a conversation it never persisted; the
        # turn then runs fresh so the pending input still completes.
        self.register('omp-worker','root','omp','requested-model','low',str(self.cwd),'omp-branch','base')
        self.player.write_text('#!'+sys.executable+'\n'+'''import json,sys,pathlib
args=sys.argv
if '--resume' in args:
    sys.stderr.write('Error: Session "%s" not found.\\n' % args[args.index('--resume')+1])
    raise SystemExit(1)
mode=json.loads(sys.stdin.readline())
assert mode['type']=='set_interrupt_mode' and mode['mode']=='wait',mode
json.loads(sys.stdin.readline())
state=json.loads(sys.stdin.readline())
prompt=json.loads(sys.stdin.readline())['message']
pathlib.Path('fresh-prompt.txt').write_text(prompt)
print(json.dumps({'type':'response','command':'get_state','success':True,'id':state['id'],'data':{'sessionId':'omp-fresh','model':{'provider':'deepseek','id':'deepseek-flash'}}}),flush=True)
print(json.dumps({'type':'agent_end','isTerminal':True,'messages':[{'role':'assistant','content':[{'type':'text','text':'fresh answer'}]}]}),flush=True)
for frame in sys.stdin: assert json.loads(frame)['id'].endswith(':confirmed'),frame
''')
        self.call('turn','omp-worker','omp-resume-gone',str(self.player),'requested-model','low',str(self.cwd),str(self.task),str(self.log),'omp-native-gone')
        self.assertEqual(json.loads(self.call('player','omp-worker'))['native'],'omp-fresh')
        prompt=(self.cwd/'fresh-prompt.txt').read_text()
        self.assertIn(self.task.read_text(),prompt)
        self.assertIn('fresh conversation',prompt)
        with sqlite3.connect(self.db) as connection:
            connection.row_factory = sqlite3.Row
            initial = [dict(row) for row in connection.execute(
                'SELECT * FROM native_initial_inputs WHERE session=? AND turn=? ORDER BY rowid',
                ('omp-worker', 'omp-resume-gone'))]
            request = dict(connection.execute(
                'SELECT * FROM direct_turn_requests WHERE id=?', ('omp-resume-gone',)).fetchone())
            execution = dict(connection.execute(
                'SELECT * FROM executions WHERE session=?', ('omp-worker',)).fetchone())
        self.assertEqual({row['attempt'] for row in initial},
                         {request['directory'], request['directory'] + '.fresh'})
        self.assertEqual({row['seed'] for row in initial}, {initial[0]['seed']})
        self.assertRegex(initial[0]['seed'], r'^[0-9a-f]{128}$')
        self.assertEqual(request['task'], self.task.read_text())
        for row in initial:
            self.assertIn('abstract qualities', row['instruction'])
            self.assertIn(self.task.read_text(), row['guidance'])
            prefix = row['seed'] + '\n\n' + row['instruction'] + '\n\n'
            rendered = prefix + row['guidance']
            self.assertEqual((pathlib.Path(row['attempt']) / 'prompt.txt').read_bytes(), rendered.encode())
            self.assertEqual(rendered.count(prefix), 1)
            if row['attempt'] == execution['directory']:
                self.assertEqual(prompt, rendered)
                self.assertIn('fresh conversation', row['guidance'])
        raw = json.loads(self.call('delivery', 'omp-resume-gone:task-input'))
        self.assertEqual(raw['body'], self.task.read_text())
        inbox=self.turn_reports('omp-resume-gone')
        self.assertEqual(inbox[-1]['body'],'fresh answer')
        self.assertIn('omp-resume-gone:recovery',[r['id'] for r in inbox])

if __name__=='__main__': unittest.main()
