"""Exercise default report delivery and input committed during a live turn.

The coordinator launches generated receiver delivery asynchronously and returns public
App admission results. Fixtures cover read ownership, parent reports and continued
input through recorded receivers and the public managed Codex lifecycle.
"""
import importlib.util
import json
import os
import pathlib
import re
import shlex
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'


def closed_unix_reader(pid):
    process = pathlib.Path('/proc') / str(pid)
    for task in (process / 'task').glob('*'):
        try:
            if (task / 'wchan').read_text().strip() != 'unix_stream_data_wait':
                continue
            call = (task / 'syscall').read_text()
            fields = call.split()
            if len(fields) < 2:
                continue
            descriptor = int(fields[1], 0)
            try:
                (process / 'fd' / str(descriptor)).readlink()
                continue
            except FileNotFoundError:
                pass
            # A normal read can return and close the descriptor during sampling.
            if ((task / 'syscall').read_text() == call
                    and (task / 'wchan').read_text().strip() == 'unix_stream_data_wait'):
                return task.name, descriptor
        except (OSError, ValueError):
            continue
    return None


class BusyObserver:
    """Observe the real SQLite busy callback in one fixture receiver."""

    def __init__(self, directory):
        self.library = pathlib.Path(directory) / ('sqlite-busy-observer.dylib'
                                                if sys.platform == 'darwin'
                                                else 'sqlite-busy-observer.so')
        command = [*shlex.split(os.environ.get('CC', 'clang')), '-std=c11', '-O1',
                   '-pthread', '-dynamiclib' if sys.platform == 'darwin' else '-shared',
                   '-fPIC', str(ROOT / 'bend2/test/sqlite-busy-observer.c'),
                   '-lsqlite3', *([] if sys.platform == 'darwin' else ['-ldl']),
                   '-o', str(self.library)]
        result = subprocess.run(command, capture_output=True)
        (self.library.parent / 'sqlite-busy-build.command.json').write_text(json.dumps(command) + '\n')
        (self.library.parent / 'sqlite-busy-build.stdout').write_bytes(result.stdout)
        (self.library.parent / 'sqlite-busy-build.stderr').write_bytes(result.stderr)
        if result.returncode:
            raise RuntimeError(f'{command!r}\n{result.stdout.decode()}\n{result.stderr.decode()}')

    def environment(self, base, database, marker):
        variable = 'DYLD_INSERT_LIBRARIES' if sys.platform == 'darwin' else 'LD_PRELOAD'
        existing = base.get(variable)
        return {**base, variable: str(self.library) + (os.pathsep + existing if existing else ''),
                'BATON_TEST_BUSY_DATABASE': str(pathlib.Path(database).resolve()),
                'BATON_TEST_BUSY_MARKER': str(marker)}

    @staticmethod
    def observed(marker, pid):
        if not pathlib.Path(marker).exists():
            return False
        return any(int(line.split()[0]) == pid
                   for line in pathlib.Path(marker).read_bytes().split(b'\n')[:-1])


spec = importlib.util.spec_from_file_location('receive_fixture', pathlib.Path(__file__).with_name('receive.py'))
receive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receive)
spec = importlib.util.spec_from_file_location('wake_wait', pathlib.Path(__file__).with_name('wake_wait.py'))
wake_wait = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wake_wait)

# The fixture serves whichever adapter started it: Codex, OMP and Muse each name the
# harness with a distinct argv shape. Every turn records its own invocation, accepts
# the delivered input through the coordinator CLI, publishes the identity frames its
# adapter records, and holds its terminal event until the test releases that turn, so
# the test controls when the completion path runs.
FIXTURE = '''#!__PYTHON__
import json,os,pathlib,re,sqlite3,subprocess,sys,time
EXE=__EXE__
DB=__DB__
CALLS=pathlib.Path(__CALLS__)
RELEASES=pathlib.Path(__RELEASES__)
args=sys.argv[1:]
session=args[args.index('--model')+1]
omp='--mode' in args
muse='--prompt-file' in args
claude='--input-format' in args
frame=''
if muse:
    prompt=pathlib.Path(args[args.index('--prompt-file')+1]).read_text()
    resume=args[args.index('--session-id')+1] if '--session-id' in args else ''
elif claude:
    frame=sys.stdin.readline()
    prompt=json.loads(frame)['message']['content']
    resume=args[args.index('--resume')+1] if '--resume' in args else ''
elif omp:
    print(json.dumps({'type':'ready'}),flush=True)
    line=sys.stdin.readline()
    if not line:
        sys.exit(0)
    interrupt=json.loads(line)
    assert interrupt['type']=='set_interrupt_mode', interrupt
    state=json.loads(sys.stdin.readline())
    if state['type']=='set_event_filter':
        print(json.dumps({'type':'response','command':'set_event_filter','success':True,
                          'id':state.get('id'),'data':{'events':state['events'],
                          'messageUpdates':state['messageUpdates']}}),flush=True)
        state=json.loads(sys.stdin.readline())
    request=json.loads(sys.stdin.readline())
    assert state['type']=='get_state' and request['type']=='prompt', (state,request)
    prompt=request['message']
    resume=args[args.index('--resume')+1] if '--resume' in args else ''
else:
    prompt=sys.stdin.read()
    resume=args[args.index('resume')+1] if 'resume' in args else ''
native=resume or ('native-'+session)
record=pathlib.Path(CALLS,session+'.jsonl')
with record.open('a') as output:
    output.write(json.dumps({'pid':os.getpid(),'args':args,'cwd':os.getcwd(),'prompt':prompt,
                             'native':native,'resume':resume,'frame':frame})+chr(10))
turn=len([line for line in record.read_text().splitlines() if line.strip()])
if omp:
    print(json.dumps({'type':'response','command':'get_state','success':True,'id':state['id'],
                      'data':{'sessionId':native,'model':{'provider':'fixture','id':session}}}),flush=True)
elif muse:
    print(json.dumps({'stream':{'kind':'session','id':native},'payload_type':'turn.input.user',
                      'payload':{'kind':'turn_input_user','command_id':'fixture-primary'}}),flush=True)
elif claude:
    print(json.dumps({'type':'system','subtype':'init','session_id':native,'model':session}),flush=True)
else:
    print(json.dumps({'type':'thread.started','thread_id':native}),flush=True)
# Wait for the binding of the session event we just emitted and the delivered prompt.
directory = pathlib.Path(os.environ['BATON_ATTEMPT_DIRECTORY'])
while True:
    with sqlite3.connect(pathlib.Path(DB).as_uri()+'?mode=ro', uri=True) as database:
        bound = database.execute(
            "SELECT 1 FROM sessions s JOIN executions e ON e.session=s.id "
            "WHERE s.id=? AND s.native=? AND e.directory=? AND e.phase='running' "
            "AND NOT EXISTS(SELECT 1 FROM session_stops WHERE session=s.id)",
            (session, native, str(directory))).fetchone()
    if bound and (directory / 'input-delivered').exists():
        break
    time.sleep(.01)
reads={}
for ident in re.findall(r'\\[id: (.*?)\\]',prompt):
    accepted=subprocess.run([EXE,DB,'read',ident],capture_output=True,text=True,env=os.environ)
    assert accepted.returncode==0, (ident,accepted.stderr)
    value=json.loads(accepted.stdout)
    if isinstance(value,list):
        assert len(value)==1, value
        value=value[0]
    reads[ident]=value.get('delivery',value)['body']
target=pathlib.Path(CALLS,session+'.'+str(turn)+'.reads')
temporary=target.with_suffix('.tmp')
temporary.write_text(json.dumps(reads))
temporary.rename(target)
while not pathlib.Path(RELEASES,session+'.'+str(turn)+'.release').exists():
    time.sleep(0.05)
body='Fixture turn '+str(turn)+' for '+session+' completed.'
if omp:
    print(json.dumps({'type':'agent_end','isTerminal':True,
                      'messages':[{'role':'assistant','content':[{'type':'text','text':body}]}]}),flush=True)
    sys.stdin.read()
elif muse:
    print(json.dumps({'stream':{'kind':'session','id':native},'payload_type':'run.terminal.completed',
                      'payload':{'kind':'run_terminal','terminal':'completed',
                                 'command_id':'fixture-primary','text':body}}),flush=True)
elif claude:
    print(json.dumps({'type':'result','session_id':native,'result':body,'is_error':False}),flush=True)
else:
    print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':body}}),flush=True)
    print(json.dumps({'type':'turn.completed'}),flush=True)
'''


class RootWake(unittest.TestCase):
    """Delivery wake for a Codex principal root and for Muse and OMP sessions."""

    close_children = receive.Receive.close_children
    owned_processes = receive.Receive.owned_processes
    process_names = receive.Receive.process_names

    def test_managed_roster_compares_after_reading_an_offered_message(self):
        requests, _ = self.public_proxy()
        native = 'native-app-root'
        self.coord('attach', 'root', 'codex', native, '')
        self.coord('role', 'root', 'principal-conductor')
        for child in ('child', 'other'):
            self.recruit(child, 'root', 'fixture')
            self.coord('connect', child, '', json.dumps([sys.executable, '-c', 'pass']))
            self.coord('message', child + '-job', 'root', child, 'task-assignment', 'Original ' + child)
        receiver = [str(EXE), str(self.db), 'codex-inbox-session', 'root', native]
        self.coord('connect', 'root', native, json.dumps(receiver))

        rosters = []
        for index in range(3):
            if index == 2:
                self.coord('message', 'updated-job', 'root', 'child', 'task-assignment', 'Updated child')
            message = 'wake-' + str(index)
            state = json.loads(self.public_app_state.read_text())
            self.public_app_state.write_text(json.dumps({**state, 'status': 'idle'}))
            self.coord('report', message, 'child', 'Independent wake ' + str(index))
            calls = [json.loads(line) for line in requests.read_text().splitlines()]
            self.assertEqual(len(calls), index + 1)
            prompt = calls[-1]['params']['input'][0]['text']
            line = next(line for line in prompt.splitlines() if line.startswith('Direct child seats'))
            rosters.append({row['seat']: row for row in json.loads(line[line.index('['):])})
            self.coord('as', 'root', 'read', message)
            reads = self.rows('SELECT message, recipient, native FROM message_reads')
            self.assertIn({'message': message, 'recipient': 'root', 'native': native}, reads)

        first, unchanged, changed = rosters
        self.assertEqual(first['child']['assignment'], 'child-job')
        self.assertEqual(first['other']['assignment'], 'other-job')
        self.assertEqual(unchanged, {seat: {'seat': seat, 'state': 'open'} for seat in first})
        self.assertEqual(changed['child']['assignment'], 'updated-job')
        self.assertEqual(changed['other'], unchanged['other'])

    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        cls.addClassCleanup(directory.cleanup)
        cls.busy_observer = BusyObserver(directory.name)

    def setUp(self):
        if not EXE.exists():
            self.skipTest(f'Coordinator not built at {EXE}')
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.directory = pathlib.Path(self.temp.name)
        self.children = []
        self.controls = []
        self.termination = wake_wait.on_termination(self.cleanup_fixture)
        self.home = self.directory / 'isolated-home'
        self.home.mkdir()
        self.environment = dict(os.environ, HOME=str(self.home))
        self.environment.pop('BATON2_GIT_REGISTRY', None)
        self.repo = self.directory / 'repository'
        self.repo.mkdir()
        self.checkouts = self.directory / 'checkouts'
        self.checkouts.mkdir()
        for argv in (['init', '-q', '-b', 'main'], ['config', 'user.email', 'fixture@example.invalid'],
                     ['config', 'user.name', 'Root wake fixture']):
            subprocess.run(['git', '-C', str(self.repo), *argv], check=True, capture_output=True,
                           env=self.environment)
        (self.repo / 'seed.txt').write_text('seed\n')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'seed.txt'], check=True,
                       capture_output=True, env=self.environment)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '-m', 'seed'], check=True,
                       capture_output=True, env=self.environment)
        self.base = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'], check=True,
                                   capture_output=True, text=True,
                                   env=self.environment).stdout.strip()
        self.db = self.directory / 'state.db'
        self.calls_directory = self.directory / 'calls'
        self.calls_directory.mkdir()
        self.releases = self.directory / 'releases'
        self.releases.mkdir()
        self.fixture = self.directory / 'native fixture'
        self.fixture.write_text(FIXTURE
                                .replace('__PYTHON__', sys.executable)
                                .replace('__EXE__', repr(str(EXE)))
                                .replace('__DB__', repr(str(self.db)))
                                .replace('__CALLS__', repr(str(self.calls_directory)))
                                .replace('__RELEASES__', repr(str(self.releases))))
        self.fixture.chmod(0o700)
        self.root_log = self.directory / 'root.jsonl'
        self.task = self.write('start-task.txt', 'Start the principal.\n')
        self.report_body = self.write('report.txt', 'Report body for the root.\n')
        self.question_body = self.write('question.txt', 'Question for the root.\n')
        self.child_task = self.write('child-task.txt', 'Task for the OMP child.\n')
        self.late_lead = self.write('late-lead.txt', 'Late guidance for the Muse lead.\n')
        self.late_root = self.write('late-root.txt', 'Late report for the Codex root.\n')
        self.leaf_task = self.write('leaf-task.txt', 'Task for the Claude player.\n')
        self.leaf_followup = self.write('leaf-followup.txt', 'Follow-up for the Claude player.\n')

    def tearDown(self):
        wake_wait.restore_termination(self.termination)
        self.cleanup_fixture()
        self.temp.cleanup()

    def cleanup_fixture(self):
        """Idle database owners stop through the supported shutdown command; any
        process still left is then stopped with the rest of the fixture."""
        try:
            stopped = wake_wait.stop_owners(EXE, self.db, self.owned_processes)
            if stopped is not None and stopped.returncode:
                print(f'instance shutdown for {self.db} failed: {stopped.stderr}', file=sys.stderr)
        finally:
            self.close_children()

    def write(self, name, text):
        path = self.directory / name
        path.write_text(text)
        return path

    def coord(self, *args, ok=True):
        child = subprocess.run([str(EXE), str(self.db), *map(str, args)], env=self.environment,
                               text=True, capture_output=True)
        if ok:
            self.assertEqual(child.returncode, 0, child.stderr)
        return child.stdout.strip()

    def coord_raw(self, *args):
        return subprocess.run([str(EXE), str(self.db), *map(str, args)], env=self.environment,
                              text=True, capture_output=True)

    def rows(self, sql, parameters=()):
        with sqlite3.connect(f'file:{self.db}?mode=ro', uri=True) as database:
            database.row_factory = sqlite3.Row
            return [dict(row) for row in database.execute(sql, parameters)]

    def message_row(self, ident):
        # A terminal delivery lookup can record a read and change the next wake.
        messages = self.rows('SELECT * FROM messages WHERE id=?', (ident,))
        self.assertEqual(len(messages), 1, ident)
        return messages[0]

    def unread_message(self, ident):
        message = self.message_row(ident)
        self.assertFalse(receive.read_recorded(self.db, ident, message['recipient']), ident)
        return message

    def owed_messages(self, recipient):
        return self.rows(
            "SELECT m.* FROM messages m WHERE m.recipient=? AND NOT EXISTS "
            "(SELECT 1 FROM message_reads r WHERE r.message=m.id AND r.recipient=m.recipient)",
            (recipient,))

    def codex_admission_notices(self):
        # The isolated proxy does not provide a live quota read. Match only its
        # self-addressed diagnostics backed by a recorded admission read.
        return {row['message'] for row in self.rows(
            "SELECT m.id AS message FROM messages m JOIN usage_reads r "
            "ON m.id='usage-read:'||r.id||':unreadable' AND m.sender=r.session "
            "WHERE m.sender='root' AND m.recipient='root' AND m.kind='report' "
            "AND r.provider='codex' AND r.trigger='admission' AND r.state='unreadable'")}

    def calls(self, session):
        path = self.calls_directory / f'{session}.jsonl'
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    def prompt_ids(self, call):
        return re.findall(r'\[id: (.*?)\]', call['prompt'])

    def complete_reads(self, session, turn):
        path = self.calls_directory / f'{session}.{turn}.reads'
        return self.eventually(lambda: json.loads(path.read_text()) if path.exists() else None,
                               f'{session} did not read its input in turn {turn}')

    def terminal_reports(self, recipient):
        return self.rows("SELECT m.* FROM messages m JOIN turns t ON m.id=t.id "
                         "WHERE m.recipient=? AND m.kind='report'", (recipient,))

    def finish_first_review_turn(self):
        # Keep the assignment open with a real review request so the first
        # terminal turn does not also start an automatic task continuation.
        request = 'root-ready-for-review'
        body = 'The first controlled turn is ready for review.'
        self.coord_raw('message', request, 'root', 'operator', 'completion-request', body)
        self.assertEqual(self.rows(
            'SELECT sender,recipient,kind,body FROM messages WHERE id=?', (request,)),
            [{'sender': 'root', 'recipient': 'operator', 'kind': 'completion-request', 'body': body}])
        self.release('root', 1)
        self.completed('root', 1)

    def release(self, session, turn):
        (self.releases / f'{session}.{turn}.release').write_text('go\n')

    def eventually(self, observation, description):
        return wake_wait.wait_for(observation, description, self.owned_processes, self.db,
                                  self.diagnostics)

    def diagnostics(self):
        return wake_wait.evidence(self.directory, self.db, self.owned_processes(), self.rows)

    def busy_environment(self, name):
        marker = self.directory / (name + '.busy')
        return self.busy_observer.environment(self.environment, self.db, marker), marker

    def waiting_on_writer(self, process, marker, output, diagnostic):
        self.assertIsNone(process.poll(), output.read_text() + diagnostic.read_text())
        return self.busy_observer.observed(marker, process.pid)

    def wait_stopped_follower(self, follower, output, diagnostic):
        if sys.platform.startswith('linux'):
            def finished():
                if follower.poll() is not None:
                    return True
                frames = output.read_bytes().split(b'\n')[:-1]
                if any(json.loads(frame).get('type') == 'codexProxyExit' for frame in frames):
                    # The terminal proxy frame follows unsubscribe. A reader
                    # parked on its closed descriptor cannot finish teardown.
                    blocked = closed_unix_reader(follower.pid)
                    if blocked is not None:
                        thread, descriptor = blocked
                        self.fail(f'Follower thread {thread} still reads closed Unix socket '
                                  f'descriptor {descriptor} after the proxy exited.\n'
                                  + output.read_text() + diagnostic.read_text())
                return False

            self.eventually(finished, 'the stopped follower did not exit')
        else:
            follower.wait()
        self.assertEqual(follower.returncode, 0, diagnostic.read_text())

    def assert_managed_endpoint(self, session, thread):
        record = json.loads(self.coord('session', session))
        self.assertEqual(record['native'], thread)
        endpoint = json.loads(record['endpoint'])
        self.assertEqual(endpoint[-5:],
                         [str(EXE), str(self.db), 'codex-inbox-session', session, thread])
        return endpoint

    def dispatch(self, *args):
        result = json.loads(self.coord(*args))
        self.assertEqual(result['state'], 'launched')
        self.assertGreater(result['deliveryPid'], 0)
        return result

    def recruit(self, session, parent, harness):
        return json.loads(self.coord('recruit', session, parent, harness, session, 'low', str(self.repo),
                                     session + '-branch', str(self.checkouts / session), self.base))

    def accepted(self, ident):
        return self.eventually(lambda: receive.read_recorded(self.db, ident),
                               f'{ident} was never read by its recipient')

    def completed(self, session, turn):
        body = f'Fixture turn {turn} for {session} completed.'
        return self.eventually(lambda: any(row['reportBody'] == body
                                           for row in json.loads(self.coord('turns', session))),
                               f'{session} did not retain its completed report')

    def assert_consumed_once_and_by_its_recipient(self, sessions):
        """Every delivered input appeared in exactly one prompt, in its own session."""
        seen = [ident for session in sessions for call in self.calls(session)
                for ident in self.prompt_ids(call)]
        self.assertEqual(len(seen), len(set(seen)), f'an input was consumed twice: {seen}')
        stored = {row['id']: row for row in self.rows('SELECT id,recipient FROM messages')}
        read = {row['id'] for row in self.rows(
            'SELECT m.id FROM messages m WHERE EXISTS(SELECT 1 FROM message_reads r '
            'WHERE r.message=m.id AND r.recipient=m.recipient)')}
        self.assertEqual(set(seen), read)
        for session in sessions:
            own = {ident for call in self.calls(session) for ident in self.prompt_ids(call)}
            self.assertTrue(all(stored[ident]['recipient'] == session for ident in own),
                            f'{session} consumed a row addressed to another session')

    def public_proxy(self):
        queued = self.directory / 'queue-arguments.json'
        refused = self.directory / 'queue-refused'
        self.public_app_state = self.directory / 'public-app-state.json'
        self.admission_barrier = self.directory / 'public-read-held'
        self.admission_release = self.directory / 'public-read-released'
        self.admitted_barrier = self.directory / 'public-admitted-held'
        self.admitted_release = self.directory / 'public-admitted-released'
        self.terminal_barrier = self.directory / 'public-terminal-held'
        self.terminal_release = self.directory / 'public-terminal-released'
        self.proxy_environment = self.directory / 'public-proxy-environment.jsonl'
        self.public_app_state.write_text(json.dumps({'status': 'active', 'turn': 'fixture-turn', 'number': 0}))
        command = self.directory / 'codex'
        command.write_text('#!' + sys.executable + '\n' + '''
import base64,hashlib,json,os,pathlib,sqlite3,struct,sys,time
assert sys.argv[1:]==['app-server','proxy'], sys.argv
with pathlib.Path(__ENVIRONMENT__).open('a') as log:
    log.write(json.dumps({'home':os.environ.get('HOME'),'codexHome':os.environ.get('CODEX_HOME')})+'\\n')
state=pathlib.Path(__STATE__)
if json.loads(state.read_text()).get('exitBeforeRpc'):raise SystemExit(9)
def exact(n):
    data=b''
    while len(data)<n:
        part=sys.stdin.buffer.read(n-len(data))
        if not part: raise EOFError('fixture input closed')
        data+=part
    return data
def reply(value):
    payload=json.dumps(value).encode()
    n=len(payload)
    size=bytes([n]) if n<126 else bytes([126])+struct.pack('!H',n) if n<65536 else bytes([127])+struct.pack('!Q',n)
    sys.stdout.buffer.write(bytes([129])+size+payload)
    sys.stdout.buffer.flush()
header=b''
while not header.endswith(b'\\r\\n\\r\\n'):header+=exact(1)
key=next(line.split(b':',1)[1].strip() for line in header.split(b'\\r\\n') if line.lower().startswith(b'sec-websocket-key:'))
accept=base64.b64encode(hashlib.sha1(key+b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
sys.stdout.buffer.write(b'HTTP/1.1 101 Switching Protocols\\r\\nUpgrade: websocket\\r\\nConnection: Upgrade\\r\\nSec-WebSocket-Accept: '+accept+b'\\r\\n\\r\\n')
sys.stdout.buffer.flush()
while True:
    a,b=exact(2)
    n=b&127
    if n==126:n=struct.unpack('!H',exact(2))[0]
    elif n==127:n=struct.unpack('!Q',exact(8))[0]
    mask=exact(4) if b&128 else None
    data=exact(n)
    if mask:data=bytes(v^mask[i%4] for i,v in enumerate(data))
    if a&15==8:raise SystemExit(json.loads(state.read_text()).get('closeExit',0))
    request=json.loads(data)
    method=request['method']
    if 'id' not in request:continue
    if method=='initialize':result={}
    elif method in ('thread/read','thread/resume'):
        current=json.loads(state.read_text())
        if method=='thread/read' and current.get('holdRead'):
            pathlib.Path(__BARRIER__).write_text('Native metadata read is in flight.')
            while not pathlib.Path(__RELEASE__).exists():time.sleep(0.01)
            current=json.loads(state.read_text())
        result={'thread':{'id':current.get('thread','native-app-root'),'status':{'type':current['status']}}}
    elif method=='thread/turns/list':
        assert request['params']['itemsView']=='notLoaded', request
        current=json.loads(state.read_text())
        result={'data':[{'id':current['turn'],'status':current.get('turnStatus','inProgress' if current['status']=='active' else 'failed')}],'nextCursor':None}
    elif method in ('turn/steer','turn/start'):
        with pathlib.Path(__QUEUED__).open('a') as calls:
            calls.write(json.dumps(request)+chr(10))
        if pathlib.Path(__REFUSED__).exists():
            reply({'id':request['id'],'error':{'code':-32600,'message':'Queue is full (100 queued messages): café Ω 🙂'}})
            continue
        current=json.loads(state.read_text())
        if method=='turn/start':
            assert current['status']=='idle', current
            current={**current,'status':'active','number':current['number']+1}
            current['turn']='fixture-turn-'+str(current['number'])
            state.write_text(json.dumps(current))
            result={'turn':{'id':current['turn'],'status':'inProgress','items':[]}}
        else:result={'turnId':current['turn']}
        if current.get('holdAdmitted'):
            with sqlite3.connect(__DB__) as writer:
                writer.execute('BEGIN EXCLUSIVE')
                pathlib.Path(__ADMITTED_BARRIER__).write_text('Successful native response holds the SQLite writer.')
                reply({'id':request['id'],'result':result})
                while not pathlib.Path(__ADMITTED_RELEASE__).exists():time.sleep(0.01)
                writer.rollback()
            continue
    else:raise AssertionError(request)
    reply({'id':request['id'],'result':result})
    if method=='thread/resume' and current.get('replayTerminalOnResume'):
        reply({'method':'turn/completed','params':{'threadId':'native-app-root','turn':current['terminal']}})
    if method in ('turn/steer','turn/start') and current.get('terminalAfterAdmission'):
        turn=result.get('turnId') or result['turn']['id']
        item={'id':'retained-item','type':'agentMessage','text':'Complete first result: café Ω 🙂\\nSecond line.'}
        terminal={'id':turn,'status':'completed','items':[],'error':None}
        state.write_text(json.dumps({**current,'status':'idle','turnStatus':'completed','terminal':terminal}))
        reply({'method':'item/completed','params':{'threadId':'native-app-root','turnId':turn,'item':item}})
        reply({'method':'turn/completed','params':{'threadId':'native-app-root','turn':terminal}})
    if method in ('turn/steer','turn/start') and current.get('holdTerminalWriter'):
        turn=result.get('turnId') or result['turn']['id']
        while True:
            with sqlite3.connect(__DB__) as recorded:
                claim=recorded.execute("SELECT json_extract(cause,'$.turnId') FROM codex_inbox_wakes WHERE session=? AND native=?",
                                       (current['session'],'native-app-root')).fetchone()
            if claim and claim[0]==turn:break
            time.sleep(0.01)
        with sqlite3.connect(__DB__) as writer:
            writer.execute('BEGIN EXCLUSIVE')
            terminal={'id':turn,'status':'completed','items':[],'error':None}
            state.write_text(json.dumps({**current,'status':'idle','terminal':terminal}))
            reply({'method':'turn/completed','params':{'threadId':'native-app-root','turn':terminal}})
            pathlib.Path(__TERMINAL_BARRIER__).write_text('Native terminal emitted while the SQLite writer is held.')
            while not pathlib.Path(__TERMINAL_RELEASE__).exists():time.sleep(0.01)
            writer.rollback()
'''.replace('__QUEUED__', repr(str(queued))).replace('__REFUSED__', repr(str(refused)))
   .replace('__STATE__', repr(str(self.public_app_state)))
   .replace('__BARRIER__', repr(str(self.admission_barrier)))
   .replace('__RELEASE__', repr(str(self.admission_release)))
   .replace('__DB__', repr(str(self.db)))
   .replace('__ADMITTED_BARRIER__', repr(str(self.admitted_barrier)))
   .replace('__ADMITTED_RELEASE__', repr(str(self.admitted_release)))
   .replace('__TERMINAL_BARRIER__', repr(str(self.terminal_barrier)))
   .replace('__TERMINAL_RELEASE__', repr(str(self.terminal_release)))
   .replace('__ENVIRONMENT__', repr(str(self.proxy_environment))))
        command.chmod(0o700)
        self.environment['PATH'] = str(self.directory) + os.pathsep + self.environment.get('PATH', '')
        return queued, refused

    def test_native_input_witness_reads_the_actual_active_turn_without_admitting_input(self):
        queued, _ = self.public_proxy()
        for status, turn, expected in (
                ('active', 'first-turn-λ', 'first-turn-λ'),
                ('active', 'second-turn-🙂', 'second-turn-🙂'),
                ('idle', 'second-turn-🙂', None)):
            with self.subTest(status=status, turn=turn):
                self.public_app_state.write_text(json.dumps({'status': status, 'turn': turn, 'number': 0}))
                result = subprocess.run([str(EXE), str(self.db), 'codex-input-witness', 'native-app-root'],
                                        env=self.environment, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {
                    'threadId': 'native-app-root', 'turnId': expected, 'active': status == 'active'})
                self.assertEqual(len(result.stdout.splitlines()), 1, result.stdout)
                self.assertEqual(json.loads(result.stderr), {
                    'type': 'codexProxyExit', 'code': 0, 'signal': None, 'status': 'exit 0'})
                self.assertFalse(queued.exists(), 'Reading a witness admitted a native input')

    def test_native_input_witness_preserves_failed_proxy_cleanup(self):
        queued, _ = self.public_proxy()
        self.public_app_state.write_text(json.dumps({
            'status': 'active', 'turn': 'cleanup-turn-λ', 'number': 0, 'closeExit': 7}))
        result = subprocess.run([str(EXE), str(self.db), 'codex-input-witness', 'native-app-root'],
                                env=self.environment, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            'threadId': 'native-app-root', 'turnId': 'cleanup-turn-λ', 'active': True})
        errors = result.stderr.splitlines()
        self.assertEqual(json.loads(errors[0]), {
            'type': 'codexProxyExit', 'code': 7, 'signal': None, 'status': 'exit 7'})
        self.assertIn('Public Codex proxy exit: exit 7', result.stderr)
        self.assertFalse(queued.exists(), 'Reading a witness admitted a native input')

    def test_managed_initial_prompt_survives_retry_and_changes_with_native_conversation(self):
        queued, refused = self.public_proxy()
        self.public_app_state.write_text(json.dumps({'status': 'idle', 'number': 0}))
        refused.write_text('Retain the refused native input.\n')
        self.coord('attach', 'root', 'codex', 'native-app-root', '')
        self.recruit('child', 'root', 'omp')
        body = 'Complete authored input: café Ω 🙂\nPreserve both lines.'
        failed = self.coord_raw('report', 'seeded-app-input', 'child', body)
        self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
        first = json.loads(queued.read_text().splitlines()[0])
        self.assertEqual(first['method'], 'turn/start')
        first_prompt = first['params']['input'][0]['text']
        self.assert_contextual_notice(first_prompt)
        first_seed = first_prompt.split('\n\n', 1)[0]
        refused.unlink()
        self.coord('resume', 'root')
        calls = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(calls[-1]['params']['input'][0]['text'], first_prompt)
        self.assertEqual(json.loads(self.coord('delivery', 'seeded-app-input'))['body'], body)
        self.assertIsNone(json.loads(self.coord('delivery', 'seeded-app-input'))['receipt'])

        self.coord('connect', 'root', 'native-app-next', '')
        self.public_app_state.write_text(json.dumps({'status': 'idle', 'number': 0,
                                                    'thread': 'native-app-next'}))
        self.coord('resume', 'root')
        calls = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual(len(calls), 3, calls)
        self.assertEqual(calls[-1]['params']['threadId'], 'native-app-next')
        next_prompt = calls[-1]['params']['input'][0]['text']
        self.assert_contextual_notice(next_prompt)
        self.assertNotEqual(next_prompt.split('\n\n', 1)[0], first_seed)
        self.assertEqual(json.loads(self.coord('delivery', 'seeded-app-input'))['body'], body)
        self.assertIsNone(json.loads(self.coord('delivery', 'seeded-app-input'))['receipt'])

    def test_initial_prompt_storage_failure_keeps_input_and_closes_the_native_proxy(self):
        queued, _ = self.public_proxy()
        self.coord('attach', 'root', 'codex', 'native-app-root', '')
        self.recruit('child', 'root', 'omp')
        self.coord('report', 'seeded-before-storage-failure', 'child', 'Keep the first report.')
        self.assertEqual(len(queued.read_text().splitlines()), 1)
        cause = 'Native initialization storage refused: café Ω 🙂'
        with sqlite3.connect(self.db) as database:
            database.execute("CREATE TRIGGER refuse_initial_input BEFORE INSERT ON native_initial_inputs "
                             "BEGIN SELECT RAISE(ABORT, '" + cause + "'); END")
        body = 'Complete unread control input: café Ω 🙂\nPreserve this line.'
        failed = self.coord_raw('message', 'seed-storage-failure', 'child', 'root', 'question', body)
        self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
        self.assertIn(cause, failed.stderr)
        self.assertEqual(len(queued.read_text().splitlines()), 1,
                         'Native input was admitted after initialization storage failed')
        retained = json.loads(self.coord('delivery', 'seed-storage-failure'))
        self.assertEqual(retained['body'], body)
        self.assertIsNone(retained['receipt'])
        log = pathlib.Path(str(self.db) + '.root.log').read_text()
        events = [json.loads(line) for line in log.splitlines() if line.startswith('{')]
        exits = [event for event in events if event.get('type') == 'codexProxyExit']
        self.assertEqual(len(exits), 2, log)
        self.assertTrue(all(event['status'] == 'exit 0' for event in exits), exits)


    def test_endpointless_codex_root_coalesces_owed_input_until_recipient_progress(self):
        queued, _ = self.public_proxy()
        self.coord('attach', 'root', 'codex', '', '')
        self.recruit('child', 'root', 'omp')
        owed = {'app-root-early-' + str(index): 'Earlier child work ' + str(index)
                for index in range(3)}
        for ident, body in owed.items():
            pending = self.coord_raw('report', ident, 'child', body)
            self.assertNotEqual(pending.returncode, 0)
            self.assertIsNone(self.unread_message(ident)['receipt'])
        self.assertFalse(queued.exists())
        self.coord('connect', 'root', 'native-app-root', '')
        owed['app-root-report'] = 'Read the completed child work.'
        self.coord('report', 'app-root-report', 'child', 'Read the completed child work.')
        additions = [('app-root-more-' + str(index), 'Additional child work ' + str(index))
                     for index in range(2)]
        children = [subprocess.Popen([str(EXE), str(self.db), 'report', ident, 'child', body],
                                    env=self.environment, text=True, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE)
                    for ident, body in additions]
        results = [(child, *child.communicate()) for child in children]
        for child, stdout, stderr in results:
            self.assertEqual(child.returncode, 0, stderr)
        owed.update(additions)
        delivery_log = pathlib.Path(str(self.db) + '.root.log')
        self.eventually(lambda: delivery_log.exists() and 'codexInboxAdmission' in delivery_log.read_text(),
                        'the public input admission result was not retained')
        self.eventually(lambda: not any('--dispatch-message' in process['command']
                                        for process in self.owned_processes()),
                        'the public delivery process did not finish')
        calls = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual(len(calls), 1, calls)
        request = calls[0]
        self.assertEqual(request['method'], 'turn/steer')
        self.assertEqual(request['params']['threadId'], 'native-app-root')
        self.assertEqual(request['params']['expectedTurnId'], 'fixture-turn')
        text = request['params']['input'][0]['text']
        self.assert_contextual_notice(text)
        inbox = {message['id']: message for message in self.owed_messages('root')}
        self.assertEqual(set(inbox) - self.codex_admission_notices(), set(owed))
        for ident, body in owed.items():
            self.assertEqual(inbox[ident]['body'], body)
            self.assertIsNone(self.unread_message(ident)['receipt'])
        self.assertEqual(json.loads(self.coord('turns', 'root')), [])
        self.assert_managed_endpoint('root', 'native-app-root')

        accepted = next(iter(owed))
        self.coord('as', 'root', 'read', accepted)
        self.coord('report', 'app-root-after-progress', 'child', 'Continue after root progress.')
        calls = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual(len(calls), 2, calls)
        self.assert_contextual_notice(calls[1]['params']['input'][0]['text'])
        self.assertTrue(receive.read_recorded(self.db, accepted, 'root'))
        for ident in set(owed) - {accepted}:
            self.assertIsNone(self.unread_message(ident)['receipt'])

    def test_refused_codex_input_preserves_pending_input_and_failure(self):
        queued, refused_queue = self.public_proxy()
        refused_queue.write_text('The public daemon queue is full.\n')
        self.coord('attach', 'root', 'codex', 'native-app-root', '')
        self.recruit('child', 'root', 'omp')
        refused = subprocess.run([str(EXE), str(self.db), 'report', 'refused-app-input',
                                  'child', 'This report remains owed.'],
                                 env=self.environment, text=True, capture_output=True)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('Message committed; session delivery failed', refused.stderr)
        retained = self.unread_message('refused-app-input')
        self.assertEqual(retained['body'], 'This report remains owed.')
        self.assertIsNone(retained['receipt'])
        self.assertEqual(json.loads(self.coord('turns', 'root')), [])
        log = pathlib.Path(str(self.db) + '.root.log').read_text()
        self.assertIn('exit 1', log)
        cause = {'code': -32600, 'message': 'Queue is full (100 queued messages): café Ω 🙂'}
        def assert_cause(text):
            failures = [json.loads(line.split('refused input: ', 1)[1])['error']
                        for line in text.splitlines() if 'refused input: ' in line]
            self.assertIn(cause, failures, text)
        assert_cause(log)
        assert_cause(refused.stderr)

        for _ in range(3):
            replay = self.coord_raw('report', 'refused-app-input', 'child', 'This report remains owed.')
            self.assertNotEqual(replay.returncode, 0)
            assert_cause(replay.stderr)
        self.assertEqual(len(queued.read_text().splitlines()), 1,
                         'unchanged failed input was retried')

        for index in range(3):
            ident = 'refused-app-more-' + str(index)
            additional = self.coord_raw('report', ident, 'child', 'Further work remains owed.')
            self.assertNotEqual(additional.returncode, 0)
            assert_cause(additional.stderr)
            self.assertIsNone(self.unread_message(ident)['receipt'])
        calls = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual(len(calls), 4, calls)
        self.assertIsNone(self.unread_message('refused-app-input')['receipt'])

        retried = self.coord_raw('resume', 'root')
        self.assertNotEqual(retried.returncode, 0, retried.stdout)
        assert_cause(retried.stderr)
        self.assertEqual(len(queued.read_text().splitlines()), 5)
        self.assertIsNone(self.unread_message('refused-app-input')['receipt'])

        refused_queue.unlink()
        self.coord('resume', 'root')
        calls = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual(len(calls), 6, calls)
        self.assertEqual(calls[-1]['method'], 'turn/steer')
        self.assertEqual(calls[-1]['params']['threadId'], 'native-app-root')
        self.assert_contextual_notice(calls[-1]['params']['input'][0]['text'])
        owed = ['refused-app-input'] + ['refused-app-more-' + str(index) for index in range(3)]
        for ident in owed:
            self.assertIsNone(self.unread_message(ident)['receipt'])
        self.coord('resume', 'root')
        self.assertEqual(len(queued.read_text().splitlines()), 6)

        self.coord('as', 'root', 'read', 'refused-app-input')
        self.coord('report', 'retry-after-root-progress', 'child', 'Read the remaining inbox.')
        calls = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual(len(calls), 7, calls)
        self.assert_contextual_notice(calls[-1]['params']['input'][0]['text'])
        for ident in ['refused-app-more-' + str(index) for index in range(3)] + ['retry-after-root-progress']:
            self.assertIsNone(self.unread_message(ident)['receipt'])

    def test_recorded_codex_endpoint_coalesces_bursts_and_admits_new_idle_input(self):
        queued, _ = self.public_proxy()
        self.coord('attach', 'root', 'codex', 'native-app-root', '')
        self.recruit('child', 'root', 'omp')
        recorded = self.directory / 'recorded-helper'
        recorded.mkdir()
        helper = recorded / 'receiver.py'
        invocations = recorded / 'invocations.jsonl'
        helper.write_text('import json,os,pathlib,sys\n'
                          + 'with pathlib.Path(' + repr(str(invocations)) + ").open('a') as log:\n"
                          + "    log.write(json.dumps(sys.argv[1:])+'\\n')\n"
                          + 'os.execv(sys.argv[1],sys.argv[1:])\n')
        self.coord('connect', 'root', 'native-app-root', json.dumps([
            sys.executable, str(helper), str(EXE), str(self.db),
            'codex-inbox-session', 'root', 'native-app-root']))
        owed = {'managed-first': 'Complete first report. café Ω 🙂\nRetain both lines.'}
        self.coord('report', 'managed-first', 'child', owed['managed-first'])
        for index in range(16):
            ident = 'managed-burst-' + str(index)
            owed[ident] = 'Another complete report ' + str(index)
            self.coord('report', ident, 'child', owed[ident])
        self.assertEqual(len(queued.read_text().splitlines()), 1,
                         'active report bursts repeatedly steered the native agent')
        self.coord('report', 'managed-first', 'child', owed['managed-first'])
        self.assertEqual(len(queued.read_text().splitlines()), 1)
        self.coord('message', 'managed-question', 'child', 'root', 'question', 'Review this decision now.')
        self.assertEqual(len(queued.read_text().splitlines()), 2,
                         'a new question was hidden behind the active report claim')
        self.coord('message', 'managed-question', 'child', 'root', 'question', 'Review this decision now.')
        self.assertEqual(len(queued.read_text().splitlines()), 2,
                         'the same control input was admitted twice')
        owed['managed-question'] = 'Review this decision now.'

        current = json.loads(self.public_app_state.read_text())
        self.public_app_state.write_text(json.dumps({**current, 'status': 'idle'}))
        owed['managed-idle-report'] = 'New result after the native turn ended.'
        self.coord('report', 'managed-idle-report', 'child', owed['managed-idle-report'])
        calls = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual([call['method'] for call in calls], ['turn/steer', 'turn/steer', 'turn/start'])
        self.assertEqual(calls[-1]['params']['threadId'], 'native-app-root')
        recorded_calls = [json.loads(line) for line in invocations.read_text().splitlines()]
        self.assertEqual(recorded_calls[-1][:6],
                         [str(EXE), str(self.db), 'codex-inbox-session',
                          'root', 'native-app-root', 'managed-idle-report'],
                         'the idle recheck bypassed the recorded endpoint arguments')
        self.coord('report', 'managed-idle-report', 'child', owed['managed-idle-report'])
        self.assertEqual(len(queued.read_text().splitlines()), 3)
        inbox = {message['id']: message for message in self.owed_messages('root')}
        self.assertEqual(set(inbox) - self.codex_admission_notices(), set(owed))
        for ident, body in owed.items():
            self.assertEqual(inbox[ident]['body'], body)
            self.assertIsNone(self.unread_message(ident)['receipt'])

        direct = 'Stop the current work.\nPreserve the operator text: café Ω 🙂'
        delivered = subprocess.run([str(EXE), str(self.db), 'codex-inbox-deliver',
                                    'native-app-root', direct], env=self.environment,
                                   text=True, capture_output=True)
        self.assertEqual(delivered.returncode, 0, delivered.stderr)
        self.assertEqual(json.loads(queued.read_text().splitlines()[-1])['params']['input'][0]['text'], direct)

        self.coord('stop', 'root', 'operator-stop', 'Retain the inbox.')
        stopped = subprocess.run([str(EXE), str(self.db), 'codex-inbox-session', 'root', 'native-app-root',
                                  'managed-idle-report'], env=self.environment,
                                 text=True, capture_output=True)
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertEqual(len(queued.read_text().splitlines()), 4,
                         'an explicit stop admitted more generated native input')

    def test_legacy_failure_claim_retains_complete_cause_on_unchanged_delivery(self):
        queued, refused_queue = self.public_proxy()
        refused_queue.write_text('The native queue refused this input.\n')
        self.coord('attach', 'root', 'codex', 'native-app-root', '')
        self.recruit('child', 'root', 'omp')
        self.assertNotEqual(self.coord_raw('report', 'legacy-pending', 'child', 'Preserve this body.').returncode, 0)
        with sqlite3.connect(str(self.db)) as database:
            stored = json.loads(database.execute("SELECT cause FROM codex_inbox_wakes WHERE session='root'").fetchone()[0])
            database.execute("UPDATE codex_inbox_wakes SET cause=? WHERE session='root'", (stored['cause'],))
        replay = self.coord_raw('report', 'legacy-pending', 'child', 'Preserve this body.')
        self.assertNotEqual(replay.returncode, 0)
        self.assertIn(stored['cause'], replay.stderr)
        self.assertEqual(len(queued.read_text().splitlines()), 1)
        refused_queue.unlink()
        self.coord('resume', 'root')
        self.assertEqual(len(queued.read_text().splitlines()), 2)
        self.assertIsNone(json.loads(self.coord('delivery', 'legacy-pending'))['receipt'])

    def test_legacy_codex_receiver_migrates_its_recorded_environment(self):
        queued, _ = self.public_proxy()
        self.coord('attach', 'root', 'codex', 'native-app-root', '')
        self.recruit('child', 'root', 'omp')
        home = self.directory / 'recorded home'
        codex_home = self.directory / 'recorded codex home'
        home.mkdir()
        codex_home.mkdir()
        legacy = self.directory / 'retired-helper/codex-inbox-wake.mjs'
        self.coord('connect', 'root', 'native-app-root', json.dumps([
            '/usr/bin/env', 'HOME=' + str(home), 'CODEX_HOME=' + str(codex_home),
            'node', str(legacy), '--session', str(EXE), str(self.db), 'root', 'native-app-root']))
        endpoint = self.assert_managed_endpoint('root', 'native-app-root')
        self.assertIn('HOME=' + str(home), endpoint)
        self.assertIn('CODEX_HOME=' + str(codex_home), endpoint)
        self.assertNotIn(str(legacy), endpoint)
        body = 'Complete input through the migrated receiver: café Ω 🙂\nSecond line.'
        self.coord('report', 'migrated-receiver-input', 'child', body)
        calls = [json.loads(line) for line in queued.read_bytes().split(b'\n')[:-1]]
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(calls[0]['method'], 'turn/steer')
        environments = [json.loads(line) for line in self.proxy_environment.read_bytes().split(b'\n')[:-1]]
        self.assertTrue(environments)
        self.assertTrue(all(environment == {'home': str(home), 'codexHome': str(codex_home)}
                            for environment in environments), environments)
        retained = json.loads(self.coord('delivery', 'migrated-receiver-input'))
        self.assertEqual(retained['body'], body)
        self.assertIsNone(retained['receipt'])

    def test_direct_follower_restart_retains_emitted_input_and_accepts_fresh_report(self):
        queued, _ = self.public_proxy()
        current = json.loads(self.public_app_state.read_text())
        self.public_app_state.write_text(json.dumps({**current, 'status': 'idle'}))
        self.coord('attach', 'root', 'codex', '', '')
        self.coord('role', 'root', 'principal-conductor')
        self.coord('attach', 'operator', 'terminal', '', '')
        self.coord('role', 'operator', 'operator')
        self.recruit('child', 'root', 'omp')
        self.assertNotEqual(self.coord_raw('report', 'initial-follow-input', 'child',
                                          'Full initial report: café Ω 🙂').returncode, 0)
        self.coord('connect', 'root', 'native-app-root', '')

        def follower(name):
            output = self.directory / (name + '.jsonl')
            diagnostic = self.directory / (name + '.stderr')
            with output.open('w') as stdout, diagnostic.open('w') as stderr:
                child = subprocess.Popen([str(EXE), str(self.db), 'codex-inbox-follow', 'root', 'native-app-root'],
                                         env=self.environment, stdout=stdout, stderr=stderr)
            self.children.append(child)
            return child, output, diagnostic

        def decision(child, output_file, error_file, expected):
            output = output_file.read_text()
            self.assertIsNone(child.poll(), error_file.read_text() + output)
            for line in output.splitlines(keepends=True):
                if line.endswith('\n'):
                    event = json.loads(line)
                    kind = event.get('type')
                    if kind in expected:
                        return True
                    if kind in ('codexInboxAdmission', 'codexInboxReleased', 'codexInboxFailureReport'):
                        self.fail(f'Expected {expected} but the follower recorded {event}')
            return False

        first, first_output, first_error = follower('first-follow')
        self.eventually(lambda: decision(first, first_output, first_error,
                                         ('codexInboxAdmission', 'codexInboxTurnRetained')),
                        'the direct follower did not record its admission decision')
        self.assertIn('codexInboxAdmission', first_output.read_text(), first_error.read_text())
        self.assertEqual(len(queued.read_text().splitlines()), 1)
        claim = self.eventually(lambda: next((value for row in self.rows(
            "SELECT cause FROM codex_inbox_wakes WHERE session='root'")
            if (value := json.loads(row['cause'])).get('turnId') == 'fixture-turn-1'), None),
            'the direct follower did not retain its actual admitted native turn')
        self.assertEqual(claim['inputSeq'], self.rows("SELECT max(seq) AS seq FROM messages WHERE recipient='root'")[0]['seq'])
        self.assertEqual(claim['turnId'], 'fixture-turn-1')
        current = json.loads(self.public_app_state.read_text())
        self.public_app_state.write_text(json.dumps({**current, 'status': 'idle'}))
        first.terminate()
        first.wait()
        self.assertNotEqual(first.returncode, 0, first_error.read_text())
        self.assertEqual(self.rows('SELECT receipt FROM messages WHERE id=?', ('initial-follow-input',)),
                         [{'receipt': None}])
        self.assertFalse(receive.read_recorded(self.db, 'initial-follow-input', 'root'))

        second, second_output, second_error = follower('second-follow')
        self.eventually(lambda: decision(second, second_output, second_error, ('codexInboxTurnRetained',)),
                        'the restarted follower did not retain its already-notified pending input')
        self.assertEqual(len(queued.read_text().splitlines()), 1,
                         'restart retried the unchanged failed input snapshot')
        self.coord('report', 'fresh-after-follower-exit', 'child', 'A genuine newer report after connection recovery.')
        self.eventually(lambda: 'fixture-turn-2' in self.public_app_state.read_text(),
                        'fresh input remained behind the failed admission claim')
        self.assertEqual(len(queued.read_text().splitlines()), 2)
        for ident in ('initial-follow-input', 'fresh-after-follower-exit'):
            self.assertEqual(self.rows('SELECT receipt FROM messages WHERE id=?', (ident,)),
                             [{'receipt': None}])
            self.assertFalse(receive.read_recorded(self.db, ident, 'root'))
        self.coord('stop', 'root', 'follow-stop', 'Keep the remaining input.')
        self.wait_stopped_follower(second, second_output, second_error)

    def assert_contextual_notice(self, text):
        parts = text.split('\n\n', 2)
        self.assertEqual(len(parts), 3, text)
        seed, instruction, guidance = parts
        self.assertRegex(seed, r'^[0-9a-f]{128}$')
        self.assertIn('abstract qualities of the random seed', instruction)
        self.assertNotIn('\0', text)
        self.assertTrue(any(row['seed'] == seed and row['instruction'] == instruction
                            and row['guidance'] == guidance
                            for row in self.rows('SELECT * FROM native_initial_inputs')),
                        'The actual native prompt has no complete database initialization record')
        self.assertIn('baton inbox', text)
        self.assertIn('Baton records delivery and complete reads internally.', text)
        self.assertNotIn(str(self.db), text)
        self.assertNotIn('"claimToken"', text)
        self.assertNotIn('"recipient"', text)
        self.assertNotIn('baton acknowledge', text)

    def seed_follower_task(self, ident, body):
        # The follower is the producer under test. Seed its owed task without
        # starting a parallel automatic receive from the message command.
        with sqlite3.connect(self.db) as database:
            database.execute("INSERT INTO messages (id,sender,recipient,kind,body) "
                             "VALUES (?, 'root', 'worker', 'task', ?)", (ident, body))
        self.assertFalse(receive.read_recorded(self.db, ident, 'worker'))

    def test_restarted_follower_preserves_the_first_terminal_report_and_read(self):
        queued, _ = self.public_proxy()
        current = json.loads(self.public_app_state.read_text())
        self.public_app_state.write_text(json.dumps({**current, 'status': 'idle',
                                                    'terminalAfterAdmission': True}))
        self.coord('attach', 'root', 'terminal', '', '')
        self.coord('role', 'root', 'principal-conductor')
        self.recruit('worker', 'root', 'codex')
        body = 'Retain the complete unread task: café Ω 🙂\nSecond line.'
        self.seed_follower_task('terminal-restart-input', body)
        self.coord('connect', 'worker', 'native-app-root', '')

        def follower(name):
            output = self.directory / (name + '.jsonl')
            diagnostic = self.directory / (name + '.stderr')
            with output.open('w') as stdout, diagnostic.open('w') as stderr:
                child = subprocess.Popen(
                    [str(EXE), str(self.db), 'codex-inbox-follow', 'worker', 'native-app-root'],
                    env=self.environment, stdout=stdout, stderr=stderr)
            self.children.append(child)

            def reported():
                self.assertIsNone(child.poll(), diagnostic.read_text() + output.read_text())
                return any(event.get('type') == 'codexInboxTurnReport' for event in
                           (json.loads(line) for line in output.read_bytes().split(b'\n')[:-1]))

            self.eventually(reported, 'The follower did not commit its native terminal report.')
            return child, output, diagnostic

        first, _, first_error = follower('terminal-restart-first')
        ident = 'codex-inbox-turn:worker:native-app-root:fixture-turn-1'
        self.coord('as', 'root', 'read', ident)
        original = self.rows('SELECT * FROM messages WHERE id=' + repr(ident))[0]
        report = json.loads(original['body'])
        self.assertEqual(report['completedItems'], [{'id': 'retained-item', 'type': 'agentMessage',
            'text': 'Complete first result: café Ω 🙂\nSecond line.'}])
        self.assertTrue(receive.read_recorded(self.db, ident, 'root'))
        # A crash leaves the stored report for the new follower. SIGTERM
        # exercises live recovery and can launch a separate native receive.
        first.kill()
        first.wait()
        self.assertEqual(first.returncode, -signal.SIGKILL, first_error.read_text())
        current = json.loads(self.public_app_state.read_text())
        self.public_app_state.write_text(json.dumps({**current, 'terminalAfterAdmission': False,
                                                    'replayTerminalOnResume': True}))
        second, second_output, second_error = follower('terminal-restart-second')
        self.assertEqual(self.rows('SELECT * FROM messages WHERE id=' + repr(ident)), [original])
        self.assertEqual(len(queued.read_text().splitlines()), 1)
        self.assertEqual(self.rows('SELECT body,receipt FROM messages WHERE id=?',
                                   ('terminal-restart-input',)), [{'body': body, 'receipt': None}])
        self.assertFalse(receive.read_recorded(self.db, 'terminal-restart-input', 'worker'))
        self.coord('stop', 'worker', 'terminal-restart-stop', 'Keep the complete unread task.')
        self.wait_stopped_follower(second, second_output, second_error)

    def test_legacy_pointer_refresh_waits_out_a_held_database_writer(self):
        queued, _ = self.public_proxy()
        current = json.loads(self.public_app_state.read_text())
        self.public_app_state.write_text(json.dumps({**current, 'holdRead': True}))
        self.coord('attach', 'root', 'codex', '', '')
        self.coord('role', 'root', 'principal-conductor')
        self.coord('attach', 'operator', 'terminal', '', '')
        self.coord('role', 'operator', 'operator')
        self.recruit('child', 'root', 'omp')
        body = 'Complete report during legacy refresh contention: café Ω 🙂\nSecond line.'
        self.assertNotEqual(self.coord_raw('report', 'legacy-busy-input', 'child', body).returncode, 0)
        self.coord('connect', 'root', 'native-app-root', '')
        notice = {'database': str(self.db), 'recipient': 'root', 'message': 'legacy-busy-input',
                  'pendingCount': 1}
        suffix = '\nComplete pointer instructions: café Ω 🙂\nKeep this second line.'
        pointer = 'Baton input is pending.\n' + json.dumps(notice) + suffix
        output = self.directory / 'legacy-busy.jsonl'
        diagnostic = self.directory / 'legacy-busy.stderr'
        environment, busy_marker = self.busy_environment('legacy-refresh')
        with output.open('w') as stdout, diagnostic.open('w') as stderr:
            wake = subprocess.Popen(
                [str(EXE), str(self.db), 'codex-inbox-deliver', 'native-app-root', pointer],
                env=environment, stdout=stdout, stderr=stderr)
        self.children.append(wake)

        def metadata_held():
            self.assertIsNone(wake.poll(), output.read_text() + diagnostic.read_text())
            return self.admission_barrier.exists()

        self.eventually(metadata_held, 'the native metadata read was not held')
        with sqlite3.connect(self.db) as writer:
            writer.execute('BEGIN IMMEDIATE')
            self.admission_release.write_text('go\n')

            def refresh_busy():
                self.assertFalse(queued.exists(), queued.read_text() if queued.exists() else '')
                return self.waiting_on_writer(wake, busy_marker, output, diagnostic)

            self.eventually(refresh_busy, 'the pointer refresh did not enter the SQLite busy callback')
            self.assertFalse(queued.exists(), queued.read_text() if queued.exists() else '')
            writer.commit()
        wake.wait()
        self.assertEqual(wake.returncode, 0, output.read_text() + diagnostic.read_text())
        admitted = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual(len(admitted), 1, admitted)
        self.assertEqual(admitted[0]['method'], 'turn/steer')
        self.assertEqual(admitted[0]['params']['threadId'], 'native-app-root')
        text = admitted[0]['params']['input'][0]['text']
        self.assert_contextual_notice(text)
        self.assertTrue(text.endswith(suffix), text)
        retained = self.unread_message('legacy-busy-input')
        self.assertEqual(retained['body'], body)
        self.assertIsNone(retained['receipt'])
        self.assert_managed_endpoint('root', 'native-app-root')

        changed_suffix = '\nChanged pointer guidance: café Ω 🙂\nKeep the complete new component.'
        changed_pointer = 'Baton input is pending.\n' + json.dumps(notice) + changed_suffix
        changed = self.coord_raw('codex-inbox-deliver', 'native-app-root', changed_pointer)
        self.assertEqual(changed.returncode, 0, changed.stdout + changed.stderr)
        calls = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual(len(calls), 2, calls)
        changed_text = calls[-1]['params']['input'][0]['text']
        self.assert_contextual_notice(changed_text)
        self.assertTrue(changed_text.endswith(changed_suffix), changed_text)
        self.assertEqual(changed_text.split('\n\n', 1)[0], text.split('\n\n', 1)[0])
        self.assertIsNone(self.unread_message('legacy-busy-input')['receipt'])

    def test_legacy_admitted_metadata_waits_out_a_held_database_writer(self):
        queued, _ = self.public_proxy()
        current = json.loads(self.public_app_state.read_text())
        self.public_app_state.write_text(json.dumps({**current, 'exitBeforeRpc': True}))
        self.coord('attach', 'root', 'codex', 'native-app-root', '')
        self.recruit('child', 'root', 'omp')
        body = 'Complete report during admitted metadata contention: café Ω 🙂\nSecond line.'
        initial = self.coord_raw('report', 'admitted-busy-input', 'child', body)
        self.assertNotEqual(initial.returncode, 0)
        self.write('admitted-before-rpc.stdout', initial.stdout)
        self.write('admitted-before-rpc.stderr', initial.stderr)
        self.assertFalse(queued.exists(), 'The initial proxy failure admitted an RPC')
        claim = self.rows("SELECT native,token,cause FROM codex_inbox_wakes WHERE session='root'")[0]
        self.assertEqual(claim['native'], 'native-app-root')
        self.assertTrue(claim['token'])
        input_seq = json.loads(claim['cause'])['inputSeq']
        self.public_app_state.write_text(json.dumps({**current, 'holdAdmitted': True}))
        notice = {'database': str(self.db), 'recipient': 'root', 'message': 'admitted-busy-input',
                  'pendingCount': 1, 'claimToken': claim['token']}
        suffix = '\nComplete pointer instructions: café Ω 🙂\nKeep this second line.'
        pointer = 'Baton input is pending.\n' + json.dumps(notice) + suffix
        output = self.directory / 'admitted-busy.jsonl'
        diagnostic = self.directory / 'admitted-busy.stderr'
        environment, busy_marker = self.busy_environment('admitted-metadata')
        with output.open('w') as stdout, diagnostic.open('w') as stderr:
            wake = subprocess.Popen(
                [str(EXE), str(self.db), 'codex-inbox-deliver', 'native-app-root', pointer],
                env=environment, stdout=stdout, stderr=stderr)
        self.children.append(wake)

        def admitted_busy():
            self.assertIsNone(wake.poll(), output.read_text() + diagnostic.read_text())
            error = diagnostic.read_text()
            self.assertNotIn('Error:', error, output.read_text() + error)
            admissions = [event for line in output.read_bytes().split(b'\n')[:-1]
                          if (event := json.loads(line)).get('type') == 'codexInboxAdmission']
            return admissions and self.waiting_on_writer(wake, busy_marker, output, diagnostic)

        try:
            self.eventually(admitted_busy, 'The admitted metadata update did not enter the SQLite busy callback')
            self.assertTrue(self.admitted_barrier.exists())
            self.assertEqual(len(queued.read_text().splitlines()), 1)
        finally:
            self.admitted_release.write_text('go\n')
            wake.wait()
        self.assertEqual(wake.returncode, 0, output.read_text() + diagnostic.read_text())
        calls = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(calls[0]['method'], 'turn/steer')
        self.assertEqual(calls[0]['params']['threadId'], 'native-app-root')
        self.assertEqual(calls[0]['params']['expectedTurnId'], 'fixture-turn')
        text = calls[0]['params']['input'][0]['text']
        self.assert_contextual_notice(text)
        self.assertTrue(text.endswith(suffix), text)
        retained_claim = self.rows("SELECT native,token,cause FROM codex_inbox_wakes WHERE session='root'")[0]
        self.assertEqual((retained_claim['native'], retained_claim['token']),
                         ('native-app-root', claim['token']))
        self.assertEqual(json.loads(retained_claim['cause']),
                         {'inputSeq': input_seq, 'turnId': 'fixture-turn'})
        retained = json.loads(self.coord('delivery', 'admitted-busy-input'))
        self.assertEqual(retained['body'], body)
        self.assertIsNone(retained['receipt'])
        self.assertEqual(json.loads(self.coord('turns', 'root')), [])

    def test_follower_claim_retries_after_a_writer_releases_without_a_change(self):
        queued, _ = self.public_proxy()
        current = json.loads(self.public_app_state.read_text())
        self.public_app_state.write_text(json.dumps({**current, 'status': 'idle', 'turnStatus': 'completed',
                                                      'holdRead': True}))
        self.coord('attach', 'root', 'codex', '', '')
        self.coord('role', 'root', 'principal-conductor')
        self.coord('attach', 'operator', 'terminal', '', '')
        self.coord('role', 'operator', 'operator')
        self.recruit('child', 'root', 'omp')
        body = 'Complete input after an empty writer transaction: café Ω 🙂\nSecond line.'
        self.assertNotEqual(self.coord_raw('report', 'claim-empty-writer-input', 'child', body).returncode, 0)
        self.coord('connect', 'root', 'native-app-root', '')
        output = self.directory / 'empty-writer-follow.jsonl'
        diagnostic = self.directory / 'empty-writer-follow.stderr'
        environment, busy_marker = self.busy_environment('empty-writer-claim')
        with output.open('w') as stdout, diagnostic.open('w') as stderr:
            follower = subprocess.Popen(
                [str(EXE), str(self.db), 'codex-inbox-follow', 'root', 'native-app-root'],
                env=environment, stdout=stdout, stderr=stderr)
        self.children.append(follower)
        def metadata_held():
            self.assertIsNone(follower.poll(), output.read_text() + diagnostic.read_text())
            return self.admission_barrier.exists()

        self.eventually(metadata_held, 'the native metadata read was not held')

        def claim_waits_for_writer():
            admitted = queued.read_text() if queued.exists() else ''
            self.assertFalse(admitted, 'Native input was admitted while the SQLite writer was held:\n' + admitted)
            return self.waiting_on_writer(follower, busy_marker, output, diagnostic)

        with sqlite3.connect(self.db) as writer:
            writer.execute('BEGIN IMMEDIATE')
            self.admission_release.write_text('go\n')
            self.eventually(claim_waits_for_writer, 'the follower did not observe the SQLite writer')
            writer.commit()
        self.eventually(lambda: queued.exists() and queued.read_text(),
                        'the empty writer release did not resume native admission')
        calls = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(calls[0]['method'], 'turn/start')
        self.assertEqual(calls[0]['params']['threadId'], 'native-app-root')
        self.assert_contextual_notice(calls[0]['params']['input'][0]['text'])
        retained = json.loads(self.coord('delivery', 'claim-empty-writer-input'))
        self.assertEqual(retained['body'], body)
        self.assertIsNone(retained['receipt'])
        self.coord('stop', 'root', 'empty-writer-stop', 'Keep the complete input.')
        self.wait_stopped_follower(follower, output, diagnostic)

    def test_follower_reports_a_terminal_after_a_silent_writer_release(self):
        queued, _ = self.public_proxy()
        current = json.loads(self.public_app_state.read_text())
        self.public_app_state.write_text(json.dumps({**current, 'status': 'idle',
            'turnStatus': 'completed', 'holdTerminalWriter': True, 'session': 'worker'}))
        self.coord('attach', 'root', 'terminal', '', '')
        self.coord('role', 'root', 'principal-conductor')
        self.recruit('worker', 'root', 'codex')
        body = 'Retain the complete input across terminal contention: café Ω 🙂\nSecond line.'
        self.seed_follower_task('terminal-writer-input', body)
        self.coord('connect', 'worker', 'native-app-root', '')
        output = self.directory / 'terminal-writer-follow.jsonl'
        diagnostic = self.directory / 'terminal-writer-follow.stderr'
        environment, busy_marker = self.busy_environment('terminal-inbox-read')
        with output.open('w') as stdout, diagnostic.open('w') as stderr:
            follower = subprocess.Popen(
                [str(EXE), str(self.db), 'codex-inbox-follow', 'worker', 'native-app-root'],
                env=environment, stdout=stdout, stderr=stderr)
        self.children.append(follower)

        def events():
            self.assertIsNone(follower.poll(), diagnostic.read_text() + output.read_text())
            return [json.loads(line) for line in output.read_bytes().split(b'\n')[:-1]]

        def terminal_is_held():
            events()
            return self.terminal_barrier.exists()

        self.eventually(terminal_is_held, 'The native terminal did not reach the held writer.')
        try:
            self.eventually(lambda: self.waiting_on_writer(follower, busy_marker, output, diagnostic),
                            'The terminal report did not enter the SQLite busy callback.')
            self.assertFalse(any(event.get('type') == 'codexInboxTurnReport' for event in events()))
            calls = [json.loads(line) for line in queued.read_text().splitlines()]
            self.assertEqual(len(calls), 1, calls)
            self.assertEqual(calls[0]['method'], 'turn/start')
        finally:
            self.terminal_release.write_text('Release the empty writer transaction.\n')
        self.eventually(lambda: any(event.get('type') == 'codexInboxTurnReport'
                                    and event.get('code') == 0 for event in events()),
                        'The released writer left the native terminal unreported.')
        self.coord('stop', 'worker', 'terminal-writer-stop', 'Keep the complete input.')
        self.wait_stopped_follower(follower, output, diagnostic)
        reports = self.rows("SELECT id,body FROM messages WHERE sender='worker' "
                            "AND recipient='root' AND kind='report' ORDER BY seq")
        self.assertEqual([report['id'] for report in reports],
                         ['codex-inbox-turn:worker:native-app-root:fixture-turn-1'])
        terminal = json.loads(reports[0]['body'])
        self.assertEqual(terminal['turn'],
                         {'id': 'fixture-turn-1', 'status': 'completed', 'items': [], 'error': None})
        self.assertEqual(self.rows('SELECT body,receipt FROM messages WHERE id=?',
                                   ('terminal-writer-input',)), [{'body': body, 'receipt': None}])
        self.assertFalse(receive.read_recorded(self.db, 'terminal-writer-input', 'worker'))
        self.assertEqual(len(queued.read_text().splitlines()), 1)

    def test_stop_while_follower_claim_is_busy_releases_retained_input(self):
        queued, _ = self.public_proxy()
        current = json.loads(self.public_app_state.read_text())
        self.public_app_state.write_text(json.dumps({**current, 'status': 'idle', 'turnStatus': 'completed',
                                                      'holdRead': True}))
        self.coord('attach', 'root', 'codex', '', '')
        self.coord('role', 'root', 'principal-conductor')
        self.coord('attach', 'operator', 'terminal', '', '')
        self.coord('role', 'operator', 'operator')
        self.recruit('child', 'root', 'omp')
        body = 'Full retained input during claim contention: café Ω 🙂\nSecond line.'
        self.assertNotEqual(self.coord_raw('report', 'claim-busy-input', 'child', body).returncode, 0)
        self.coord('connect', 'root', 'native-app-root', '')

        output = self.directory / 'busy-follow.jsonl'
        diagnostic = self.directory / 'busy-follow.stderr'
        environment, busy_marker = self.busy_environment('stopped-claim')
        with output.open('w') as stdout, diagnostic.open('w') as stderr:
            follower = subprocess.Popen(
                [str(EXE), str(self.db), 'codex-inbox-follow', 'root', 'native-app-root'],
                env=environment, stdout=stdout, stderr=stderr)
        self.children.append(follower)
        def metadata_held():
            self.assertIsNone(follower.poll(), output.read_text() + diagnostic.read_text())
            return self.admission_barrier.exists()

        self.eventually(metadata_held, 'the native metadata read was not held')

        def claim_waits_for_writer():
            admitted = queued.read_text() if queued.exists() else ''
            self.assertFalse(admitted, 'Native input was admitted while the SQLite writer was held:\n' + admitted)
            return self.waiting_on_writer(follower, busy_marker, output, diagnostic)

        with sqlite3.connect(self.db) as writer:
            writer.execute('BEGIN IMMEDIATE')
            self.admission_release.write_text('go\n')
            self.eventually(claim_waits_for_writer,
                            'the follower did not observe the held SQLite writer')
            self.admission_release.unlink()
            stop = subprocess.Popen(
                [str(EXE), str(self.db), 'stop', 'root', 'claim-busy-stop',
                 'Keep the complete input.'], env=self.environment,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.children.append(stop)
            writer.commit()
        stdout, stderr = stop.communicate()
        self.assertEqual(stop.returncode, 0, stderr)
        self.assertEqual(json.loads(stdout)['stopId'], 'claim-busy-stop')
        self.admission_release.write_text('go\n')
        self.wait_stopped_follower(follower, output, diagnostic)
        self.assertTrue(any(event.get('type') == 'codexInboxReleased' and event.get('stopped')
                            for line in output.read_text().splitlines()
                            if (event := json.loads(line))), output.read_text())
        self.assertFalse(queued.exists(), queued.read_text() if queued.exists() else '')
        retained = json.loads(self.coord('delivery', 'claim-busy-input'))
        self.assertEqual(retained['body'], body)
        self.assertIsNone(retained['receipt'])

    def test_stop_or_read_during_native_metadata_read_prevents_admission(self):
        for disposition in ('stop', 'read'):
            with self.subTest(disposition=disposition):
                queued, _ = self.public_proxy()
                self.admission_barrier.unlink(missing_ok=True)
                self.admission_release.unlink(missing_ok=True)
                self.coord('attach', disposition, 'codex', '', '')
                self.recruit(disposition + '-child', disposition, 'omp')
                ident = disposition + '-in-flight'
                body = 'Complete owed input: café Ω 🙂\nSecond line.'
                self.assertNotEqual(self.coord_raw('report', ident, disposition + '-child', body).returncode, 0)
                self.coord('connect', disposition, 'native-app-root', '')
                current = json.loads(self.public_app_state.read_text())
                self.public_app_state.write_text(json.dumps({**current, 'holdRead': True}))
                delivery = subprocess.Popen([str(EXE), str(self.db), 'codex-inbox-session', disposition,
                                             'native-app-root', ident], env=self.environment,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                self.children.append(delivery)
                def metadata_held():
                    if delivery.poll() is not None:
                        output, diagnostic = delivery.communicate()
                        self.fail('Native delivery exited before its metadata read: '
                                  + output + diagnostic)
                    return self.admission_barrier.exists()

                self.eventually(metadata_held,
                                'the actual native metadata read was not held in flight')
                if disposition == 'stop':
                    self.coord('stop', disposition, 'in-flight-stop', 'Keep the original input.')
                else:
                    self.coord('as', disposition, 'read', ident)
                self.admission_release.write_text('Release the native response.\n')
                output, diagnostic = delivery.communicate()
                self.assertEqual(delivery.returncode, 0, diagnostic)
                self.assertFalse(queued.exists(), 'the obsolete snapshot reached native input admission')
                events = [json.loads(line) for line in output.splitlines()]
                retained = next(event for event in events if event['type'] == 'codexInboxCoalesced')
                self.assertEqual(retained['stopped'], disposition == 'stop')
                saved = self.message_row(ident)
                self.assertEqual(saved['body'], body)
                self.assertEqual(saved['receipt'], None)
                self.assertEqual(receive.read_recorded(self.db, ident, disposition),
                                 disposition != 'stop')

    def test_codex_root_endpoint_wakes_the_root_and_routes_to_the_operator(self):
        self.dispatch('start', 'root', 'codex', str(self.fixture), 'root', 'low', str(self.repo),
                      str(self.root_log), 'start-task', str(self.task))
        first = self.eventually(lambda: self.calls('root')[:1], 'the principal never started its task turn.')
        self.assertTrue(self.accepted('start-task'))
        root = json.loads(self.coord('player', 'root'))
        operator = json.loads(self.coord('session', 'operator'))
        self.assertEqual((root['role'], root['parent']), ('principal-conductor', None))
        self.assertEqual(root['workspace'], str(self.repo.resolve()))
        # The operator-role rule: the routed row is parentless and holds the operator role.
        self.assertEqual((operator['parent'], operator['role']), (None, 'operator'))
        # The wake address is the session's recorded endpoint, built from its own command.
        self.assertEqual(json.loads(self.coord('session', 'root'))['endpointArgv'],
                         [str(EXE.resolve()), str(self.db.resolve()), 'receive', 'root',
                          str(self.fixture.resolve()), '', '', '', str(self.root_log.resolve())])
        # The Codex adapter requests the subscription login and removes the API keys.
        self.assertEqual(first[0]['args'][:2], ['-c', 'forced_login_method="chatgpt"'])
        configs = [first[0]['args'][index + 1] for index, arg in enumerate(first[0]['args'])
                   if arg == '-c']
        self.assertEqual(configs[:2], ['forced_login_method="chatgpt"', 'model_reasoning_effort="low"'])
        self.assertEqual([config.partition('=')[0] for config in configs[2:]], ['hooks.Stop', 'hooks.PostToolUse'])
        self.assertIn('--dangerously-bypass-hook-trust', first[0]['args'])
        self.assertEqual(first[0]['args'][first[0]['args'].index('--model') + 1], 'root')
        self.assertEqual(first[0]['native'], 'native-root')

        # Keep assignment completion awaiting an explicit operator decision.
        self.finish_first_review_turn()
        self.assertEqual(self.rows("SELECT id FROM messages WHERE recipient='root' "
                                  "AND kind='task-continuation'"), [])

        # A child's report and question each start a turn in the idle root through
        # the recorded endpoint, resuming the thread the first turn recorded.
        self.recruit('child', 'root', 'omp')
        self.release('root', 2)
        self.release('root', 3)
        self.dispatch('dispatch-file', 'child-report', 'child', 'root', 'report', str(self.report_body))
        second = self.eventually(lambda: self.calls('root')[1:2], 'the report never woke the root.')
        self.completed('root', 2)
        self.dispatch('dispatch-file', 'child-question', 'child', 'root', 'question',
                      str(self.question_body))
        third = self.eventually(lambda: self.calls('root')[2:3], 'the question never woke the root.')
        self.eventually(lambda: len(self.calls('root')) == 3, 'the root started a fourth turn.')
        self.assertEqual(len(self.calls('root')), 3)
        for call in (second[0], third[0]):
            self.assertEqual(call['args'][call['args'].index('resume') + 1], 'native-root')
        self.assertIn('child-report', self.prompt_ids(second[0]))
        self.assertEqual(self.complete_reads('root', 2)['child-report'], self.report_body.read_text())
        self.assertNotIn('child-question', self.prompt_ids(second[0]))
        self.assertIn('child-question', self.prompt_ids(third[0]))
        self.assertEqual(self.complete_reads('root', 3)['child-question'], self.question_body.read_text())
        for ident, kind in (('child-report', 'report'), ('child-question', 'question')):
            self.assertTrue(self.accepted(ident))
            saved = self.rows('SELECT sender,recipient,kind FROM messages WHERE id=?', (ident,))[0]
            self.assertEqual((saved['sender'], saved['recipient'], saved['kind']),
                             ('child', 'root', kind))
        self.assertEqual(json.loads(self.coord('player', 'root'))['native'], 'native-root')

        # Each principal terminal result reaches the operator row.
        self.completed('root', 3)
        inbox = self.terminal_reports('operator')
        self.assertEqual({row['sender'] for row in inbox}, {'root'})
        self.assertEqual(len(inbox), len(json.loads(self.coord('turns', 'root'))))
        self.assert_consumed_once_and_by_its_recipient(['root'])

    def test_muse_and_omp_reports_chain_to_the_codex_root_on_one_database(self):
        self.dispatch('start', 'root', 'codex', str(self.fixture), 'root', 'low', str(self.repo),
                      str(self.root_log), 'start-task', str(self.task))
        self.eventually(lambda: self.calls('root')[:1], 'the principal never started its task turn.')
        self.assertTrue(self.accepted('start-task'))
        self.finish_first_review_turn()
        self.recruit('lead', 'root', 'muse')
        self.coord('role', 'lead', 'associate-conductor')
        self.coord('receiver', 'lead', str(self.fixture), str(self.directory / 'lead.jsonl'))
        self.recruit('child', 'lead', 'omp')
        self.coord('receiver', 'child', str(self.fixture), str(self.directory / 'child.jsonl'))

        # The ordinary sender returns while the controlled recipient turn is running.
        admitted = json.loads(self.coord('message-file', 'child-task', 'lead', 'child',
                                         'task', str(self.child_task)))
        self.assertEqual(admitted['id'], 'child-task')
        child_turn = self.eventually(lambda: self.calls('child')[:1], 'the OMP child never started.')
        self.assertTrue(self.accepted('child-task'))
        self.assertEqual(self.rows("SELECT phase FROM executions WHERE session='child'"),
                         [{'phase': 'running'}])
        os.kill(child_turn[0]['pid'], 0)
        self.assertFalse((self.releases / 'child.1.release').exists())
        self.assertEqual(json.loads(self.coord('turns', 'child')), [])
        # Releasing that turn delivers its completed report to the Muse parent.
        self.release('child', 1)
        self.eventually(lambda: self.calls('lead')[:1], 'the child report never woke the Muse lead.')
        self.completed('child', 1)
        self.assertIn('Task for the OMP child.', child_turn[0]['prompt'])
        self.assertEqual(child_turn[0]['cwd'], str(self.checkouts / 'child'))

        # Input committed while the lead's turn is live waits for the session owner.
        self.dispatch('dispatch-file', 'late-lead', 'root', 'lead', 'guidance', str(self.late_lead))
        self.assertEqual(len(self.calls('lead')), 1)
        self.assertEqual(self.rows('SELECT receipt FROM messages WHERE id=?', ('late-lead',)),
                         [{'receipt': None}])
        self.assertFalse(receive.read_recorded(self.db, 'late-lead', 'lead'))
        self.release('lead', 1)

        # The lead's completion report starts the Codex root's second turn, and the
        # lead's own drain starts a second Muse turn that continues the conversation.
        self.eventually(lambda: self.calls('root')[1:2], 'the lead report never woke the Codex root.')
        drained = self.eventually(lambda: self.calls('lead')[1:2], 'the queued lead input was never drained.')
        self.assertEqual(drained[0]['args'][drained[0]['args'].index('--session-id') + 1], 'native-lead')
        self.assertIn('late-lead', self.prompt_ids(drained[0]))
        self.assertEqual(self.complete_reads('lead', 2)['late-lead'], self.late_lead.read_text())
        self.assertNotIn('child-task', self.prompt_ids(drained[0]))

        # A report committed while the root's turn is live waits for the root.
        self.dispatch('dispatch-file', 'late-root', 'lead', 'root', 'report', str(self.late_root))
        self.assertEqual(len(self.calls('root')), 2)
        self.assertEqual(self.rows('SELECT receipt FROM messages WHERE id=?', ('late-root',)),
                         [{'receipt': None}])
        self.assertFalse(receive.read_recorded(self.db, 'late-root', 'root'))
        self.release('lead', 2)

        # The lead's second completion reaches the live root, and the root's own drain
        # then consumes that report and the late input in one turn.
        self.completed('lead', 2)
        self.release('root', 2)
        root_drain = self.eventually(lambda: self.calls('root')[2:3], 'the root never drained its late input.')
        self.assertIn('late-root', self.prompt_ids(root_drain[0]))
        root_reads = self.complete_reads('root', 3)
        self.assertEqual(root_reads['late-root'], self.late_root.read_text())
        self.assertIn('Fixture turn 2 for lead completed.', root_reads.values())
        self.assertNotIn('Start the principal.', root_drain[0]['prompt'])
        self.release('root', 3)
        self.completed('root', 3)

        # The child has open work, so its turn end queues its continuation. The lead waits
        # for that child, and the child's next message resumes it.
        [continued] = self.rows("SELECT id,recipient FROM messages WHERE kind='task-continuation'")
        self.assertEqual(continued['recipient'], 'child')
        self.assertIn(continued['id'], self.complete_reads('child', 2))
        self.assertEqual([len(self.calls(session)) for session in ('root', 'lead', 'child')], [3, 2, 2])
        self.assertEqual([len(json.loads(self.coord('turns', session)))
                          for session in ('root', 'lead', 'child')], [3, 2, 1])
        self.assertEqual([call['resume'] for call in self.calls('root')[1:]], ['native-root'] * 2)
        self.assertEqual(self.calls('lead')[1]['resume'], 'native-lead')
        for session, parent, assignment in (
                ('lead', 'root', 'late-lead'), ('child', 'lead', 'child-task')):
            state = json.loads(self.coord('session', session))['taskCompletion']
            self.assertEqual((state['assignmentId'], state['coordinator'], state['requestId']),
                             (assignment, parent, None))
            self.assertTrue(state['open'])
            self.assertFalse(state['confirmed'])
        for session in ('root', 'lead', 'child'):
            self.assertEqual(json.loads(self.coord('player', session))['native'], f'native-{session}')
        # Every hop reached its own recipient, and each input was consumed once.
        self.assertEqual(self.rows('SELECT recipient FROM messages WHERE id=?', ('child-task',))[0]['recipient'], 'child')
        self.assertTrue(self.accepted('late-lead'))
        self.assertTrue(self.accepted('late-root'))
        self.assertEqual({row['recipient'] for row in self.rows(
            "SELECT recipient FROM messages WHERE sender='lead' AND kind<>'task-continuation'")},
            {'root', 'child'})
        inbox = self.terminal_reports('operator')
        self.assertEqual({row['sender'] for row in inbox}, {'root'})
        self.assertEqual(len(inbox), 3)
        self.assert_consumed_once_and_by_its_recipient(['root', 'lead', 'child'])

    def test_completion_request_replaces_a_held_codex_root_wake(self):
        queued, _ = self.public_proxy()
        self.coord('attach', 'root', 'codex', 'native-app-root', '')
        self.coord('role', 'root', 'principal-conductor')
        self.recruit('child', 'root', 'omp')
        self.coord('report', 'held-child-report', 'child', 'Report while the root app is active.')
        first = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual([call['method'] for call in first], ['turn/steer'])
        self.assertFalse(receive.read_recorded(self.db, 'held-child-report', 'root'))
        with sqlite3.connect(str(self.db)) as database:
            database.execute("UPDATE codex_inbox_wakes SET cause='' WHERE session='root'")

        body = 'Completion request: review the child work and confirm or guide the player. Evidence: full report body.'
        admitted = self.coord_raw('message', 'child-completion-request', 'child', 'root',
                                  'completion-request', body)
        self.assertEqual(admitted.returncode, 0, admitted.stdout + admitted.stderr)
        calls = [json.loads(line) for line in queued.read_text().splitlines()]
        self.assertEqual(len(calls), 2, calls)
        notice = calls[-1]['params']['input'][0]['text']
        self.assert_contextual_notice(notice)
        request = self.message_row('child-completion-request')
        self.assertEqual((request['kind'], request['recipient'], request['body']),
                         ('completion-request', 'root', body))
        self.assertFalse(receive.read_recorded(self.db, request['id'], 'root'))
        with sqlite3.connect(str(self.db)) as database:
            self.assertEqual(database.execute(
                "SELECT json_extract(cause,'$.inputSeq'),json_extract(cause,'$.turnId') "
                "FROM codex_inbox_wakes WHERE session='root'").fetchone(),
                (request['seq'], 'fixture-turn'))
            database.execute(
                "INSERT INTO message_reads(attempt,message,recipient,native,identity) "
                "VALUES('completion-review','child-completion-request','root','native-app-root','fixture')")
            self.assertIsNone(database.execute(
                "SELECT 1 FROM codex_inbox_wakes WHERE session='root'").fetchone())

    def test_receiver_requires_a_model_and_directory_and_records_the_supplied_directory(self):
        # An existing Codex session is registered for wake by recording the model,
        # effort and working directory its turns need, or by passing the directory.
        self.coord('attach', 'root', 'codex', 'native-attached', '')
        self.coord('role', 'root', 'principal-conductor')
        self.recruit('child', 'root', 'omp')
        refused = self.coord_raw('receiver', 'root', str(self.fixture), str(self.root_log))
        self.assertEqual(refused.returncode, 2)
        self.assertIn('receiver-refused', refused.stderr)
        self.assertIn('recorded model', refused.stderr)
        self.assertIn('Record the model with configure', refused.stderr)
        self.assertIn('working directory with receiver', refused.stderr)
        self.assertIn('dispatch TEXT --to SESSION', refused.stderr)
        self.assertIsNone(json.loads(self.coord('session', 'root'))['endpointArgv'])

        # start records the model, effort, working directory and endpoint for the
        # existing session, preserves its native conversation and starts a turn.
        self.dispatch('start', 'root', 'codex', str(self.fixture), 'root', 'low', str(self.repo),
                      str(self.root_log), 'start-task', str(self.task))
        first = self.eventually(lambda: self.calls('root')[:1], 'the registered root never started a turn.')
        self.assertTrue(self.accepted('start-task'))
        binding = first[0]['args']
        self.assertEqual(binding[binding.index('resume') + 1], 'native-attached')
        self.assertEqual(first[0]['cwd'], str(self.repo.resolve()))
        self.assertEqual(json.loads(self.coord('session', 'root'))['endpointArgv'],
                         [str(EXE.resolve()), str(self.db.resolve()), 'receive', 'root',
                          str(self.fixture.resolve()), '', '', '', str(self.root_log.resolve())])
        self.finish_first_review_turn()

        # A supplied working directory is recorded by receiver, and the next wake
        # starts the turn in it.
        directory = self.checkouts / 'child'
        configured = json.loads(self.coord('receiver', 'root', str(self.fixture), str(self.root_log),
                                          str(directory)))
        self.assertEqual(configured['workspace'], str(directory.resolve()))
        self.dispatch('dispatch-file', 'child-report', 'child', 'root', 'report', str(self.report_body))
        second = self.eventually(lambda: self.calls('root')[1:2], 'the report never woke the registered root.')
        self.assertEqual(second[0]['cwd'], str(directory.resolve()))
        self.assertIn('child-report', self.prompt_ids(second[0]))
        self.assertEqual(self.complete_reads('root', 2)['child-report'], self.report_body.read_text())
        self.assertTrue(self.accepted('child-report'))
        self.assertEqual(json.loads(self.coord('player', 'root'))['native'], 'native-attached')
        self.release('root', 2)
        self.completed('root', 2)
        self.assert_consumed_once_and_by_its_recipient(['root', 'child'])

    def test_a_claude_player_wakes_through_the_same_receive_endpoint(self):
        # A Claude Player's recorded endpoint starts its turn with the pending input
        # as one user frame and resumes the conversation the first turn recorded.
        notifications = self.directory / 'root-notifications'
        endpoint = self.write('root-endpoint.py',
                              'import pathlib, sys\n'
                              'with pathlib.Path(sys.argv[1]).open("a") as log:\n'
                              '    log.write(sys.argv[2] + "\\n")\n')
        self.coord('attach', 'root', 'codex', 'native-root',
                   json.dumps([sys.executable, str(endpoint), str(notifications)]))
        self.coord('role', 'root', 'principal-conductor')
        self.coord('attach', 'operator', 'terminal', '', '')
        self.coord('role', 'operator', 'operator')
        self.recruit('leaf', 'root', 'claude-code')
        self.coord('receiver', 'leaf', str(self.fixture), str(self.directory / 'leaf.jsonl'))
        self.dispatch('dispatch-file', 'leaf-task', 'root', 'leaf', 'task', str(self.leaf_task))
        first = self.eventually(lambda: self.calls('leaf')[:1], 'the Claude player never started a turn.')
        self.assertEqual(first[0]['cwd'], str(self.checkouts / 'leaf'))
        self.assertEqual(first[0]['args'][first[0]['args'].index('--model') + 1], 'leaf')
        self.assertNotIn('--resume', first[0]['args'])
        frame = json.loads(first[0]['frame'])
        self.assertEqual(frame['message']['role'], 'user')
        self.assertIn('Task for the Claude player.', frame['message']['content'])
        self.assertIn('[id: leaf-task]', frame['message']['content'])
        self.assertEqual(self.complete_reads('leaf', 1)['leaf-task'], self.leaf_task.read_text())

        self.dispatch('dispatch-file', 'leaf-followup', 'root', 'leaf', 'guidance', str(self.leaf_followup))
        self.assertEqual(self.rows('SELECT receipt FROM messages WHERE id=?', ('leaf-followup',)),
                         [{'receipt': None}])
        self.assertFalse(receive.read_recorded(self.db, 'leaf-followup', 'leaf'))
        self.release('leaf', 1)
        second = self.eventually(lambda: self.calls('leaf')[1:2], 'the follow-up never woke the leaf.')
        self.assertEqual(second[0]['args'][second[0]['args'].index('--resume') + 1], 'native-leaf')
        self.assertIn('leaf-followup', self.prompt_ids(second[0]))
        self.assertEqual(self.complete_reads('leaf', 2)['leaf-followup'], self.leaf_followup.read_text())

        # Request review of the follow-up assignment while the native turn is still held.
        request = 'leaf-ready-for-review'
        body = 'The Claude follow-up is ready for review.'
        delivered = self.coord_raw('message', request, 'leaf', 'root', 'completion-request', body)
        self.assertEqual(delivered.returncode, 0, delivered.stdout + delivered.stderr)
        self.assertEqual(self.rows('SELECT sender,recipient,kind,body FROM messages WHERE id=?', (request,)),
                         [{'sender': 'leaf', 'recipient': 'root', 'kind': 'completion-request', 'body': body}])
        state = json.loads(self.coord('session', 'leaf'))['taskCompletion']
        self.assertEqual((state['assignmentId'], state['coordinator'], state['requestId']),
                         ('leaf-followup', 'root', request))
        self.assertTrue(state['open'])
        self.assertFalse(state['confirmed'])

        [first_read] = receive.message_reads(self.db, 'leaf-task')
        [second_read] = receive.message_reads(self.db, 'leaf-followup')
        for read in (first_read, second_read):
            self.assertEqual((read['recipient'], read['native']), ('leaf', 'native-leaf'))
        self.release('leaf', 2)
        self.eventually(lambda: self.rows(
            "SELECT id FROM executions WHERE session='leaf' AND id=? AND phase='exited' AND status='exit 0'",
            (second_read['attempt'],)), 'the Claude follow-up did not finish its native turn')
        # The explicit endpoint receives notifications through detached delivery.
        self.eventually(lambda: wake_wait.stalled(self.owned_processes(), self.db),
                        'the Claude receiver and root notifications did not settle')
        self.assertEqual(self.rows(
            "SELECT m.id,m.recipient,m.body FROM messages m JOIN turns t ON m.id=t.id "
            "WHERE m.sender='leaf' AND m.kind='report' ORDER BY m.seq"),
            [{'id': read['attempt'], 'recipient': 'root', 'body': f'Fixture turn {turn} for leaf completed.'}
             for turn, read in enumerate((first_read, second_read), 1)])
        self.assertEqual([len(self.calls('leaf')), len(json.loads(self.coord('turns', 'leaf')))], [2, 2])
        self.assertEqual(self.rows("SELECT id FROM messages WHERE recipient='leaf' AND kind='task-continuation'"), [])
        self.assertEqual(self.rows("SELECT id,body FROM messages WHERE sender='leaf' "
                                   "AND id LIKE '%:continuation-failure'"), [])
        notified = notifications.read_text().splitlines()
        for ident in (request, first_read['attempt'], second_read['attempt']):
            self.assertIn(ident, notified)
        self.assertEqual(json.loads(self.coord('session', 'leaf'))['taskCompletion'], state)
        self.assertEqual(json.loads(self.coord('player', 'leaf'))['native'], 'native-leaf')
        self.assertEqual({row['recipient'] for row in self.rows("SELECT recipient FROM messages WHERE sender='leaf'")},
                         {'root'})
        self.assert_consumed_once_and_by_its_recipient(['leaf'])

    def test_a_parentless_conductor_without_the_operator_role_reaches_no_inbox(self):
        self.dispatch('start', 'root', 'codex', str(self.fixture), 'root', 'low', str(self.repo),
                      str(self.root_log), 'start-task', str(self.task))
        self.assertTrue(self.accepted('start-task'))
        self.finish_first_review_turn()
        before = (len(json.loads(self.coord('turns', 'root'))), len(self.terminal_reports('operator')))
        self.assertEqual(before, (1, 1))
        # Withdrawing the operator role from the parentless row removes the routing.
        self.coord('role', 'operator', 'player')
        self.recruit('child', 'root', 'omp')
        self.dispatch('dispatch-file', 'after-role-change', 'child', 'root', 'report', str(self.report_body))
        self.assertEqual(self.complete_reads('root', 2)['after-role-change'], self.report_body.read_text())
        [read] = receive.message_reads(self.db, 'after-role-change', 'root')
        self.release('root', 2)
        self.eventually(lambda: self.rows(
            "SELECT id,status FROM executions WHERE session='root' AND phase='exited' "
            "AND id=? AND status='exit 0'", (read['attempt'],)),
            'the root did not complete the native turn after the role change')
        self.assertEqual(len(self.calls('root')), 2)
        after = (len(json.loads(self.coord('turns', 'root'))), len(self.terminal_reports('operator')))
        self.assertEqual(after, before)


if __name__ == '__main__':
    unittest.main()
