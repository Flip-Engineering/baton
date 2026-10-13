"""Headless Muse continuation input: admission, selection, launch and handling stay separate (issue #671).

The supported headless path carries no live steer channel: `muse exec`
reads its task from the prompt file with stdin closed, and peer messaging
excludes headless surfaces. Committed guidance waits for the
same-conversation continuation after native settlement. This suite proves,
against the real coordinator binary, four distinct facts with truthful
unknowns: admission stores the row; selection records the carried set per
attempt before Stop.admit and before launch; the observed launch outcome
is the executions phase for the attempt directory together with the
observed native calls (running with the complete bodies in the spawned
native prompt means that native process spawned with this prompt; the
pinned failure case is the specific start failed status with no native
call at all; any other phase or status is uninterpreted); and only the
recipient-owned ack records handling. Admission, handling, the public
execution snapshot, and the public attempt-relation status are asserted
through the public input and delivery commands. The message-to-attempt
linkage is asserted through fixture-internal SQLite only: the public
input detail honestly reports that relation unrecorded, and wiring that
read surface belongs to its current owner.
"""
import importlib.util
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'

spec = importlib.util.spec_from_file_location('receive_fixture', pathlib.Path(__file__).with_name('receive.py'))
receive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receive)

# The fixture speaks the Muse adapter's `exec --json` stream with the prompt
# file as its only input, as the supported headless launch does. Each turn
# records its prompt and waits for the release level to pass its own index,
# so the test observes the continuation prompt before handling. It
# acknowledges prompt markers only after the test creates the ack file, so
# delivery without handling is an observable state rather than a race.
MUSE_FIXTURE = '''#!__PYTHON__
import json,os,pathlib,re,subprocess,sys,time
EXE=__EXE__
DB=__DB__
CALLS=pathlib.Path(__CALLS__)
RELEASE=pathlib.Path(__RELEASE__)
ACK=pathlib.Path(__ACK__)
args=sys.argv[1:]
assert args[0]=='exec', args
prompt=pathlib.Path(args[args.index('--prompt-file')+1]).read_text()
native=args[args.index('--session-id')+1] if '--session-id' in args else 'native-muse-fresh'
prior=CALLS.read_text().splitlines() if CALLS.exists() else []
index=len([line for line in prior if line.strip()])
with CALLS.open('a') as output:
    output.write(json.dumps({'index':index,'pid':os.getpid(),'args':args,'cwd':os.getcwd(),
                             'prompt':prompt,'native':native})+chr(10))
print(json.dumps({'stream':{'kind':'session','id':native},'payload_type':'turn.input.user',
                  'payload':{'kind':'turn_input_user','command_id':'muse-primary'}}),flush=True)
while True:
    try:
        level=int(RELEASE.read_text().strip() or '0')
    except OSError:
        level=0
    if level>index:
        break
    time.sleep(0.05)
if ACK.exists():
    for ident in re.findall(r'\\[id: (.*?)\\]:',prompt):
        accepted=subprocess.run([EXE,DB,'ack',ident,'root','muse reviewed this input'],
                                capture_output=True,text=True)
        assert accepted.returncode==0, accepted.stderr
print(json.dumps({'stream':{'kind':'session','id':native},'payload_type':'run.terminal.completed',
                  'payload':{'kind':'run_terminal','terminal':'completed','command_id':'muse-primary',
                             'text':'Muse reviewed the continuation input.'}}),flush=True)
'''


class MuseHeadlessContinuation(unittest.TestCase):
    """Guidance admitted mid-turn rides the same-conversation continuation."""

    close_children = receive.Receive.close_children
    owned_processes = receive.Receive.owned_processes

    def setUp(self):
        if not EXE.exists():
            self.skipTest(f'Coordinator not built at {EXE}')
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.directory = pathlib.Path(self.temp.name)
        self.children = []
        self.controls = []
        self.home = self.directory / 'isolated-home'
        self.home.mkdir()
        self.environment = dict(os.environ, HOME=str(self.home))
        self.environment.pop('BATON2_GIT_REGISTRY', None)
        self.repo = self.directory / 'repository'
        self.repo.mkdir()
        self.checkouts = self.directory / 'checkouts'
        self.checkouts.mkdir()
        for argv in (['init', '-q', '-b', 'main'], ['config', 'user.email', 'fixture@example.invalid'],
                     ['config', 'user.name', 'Muse continuation fixture']):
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
        self.calls = self.directory / 'muse-calls.jsonl'
        self.release = self.directory / 'release-level'
        self.ack = self.directory / 'ack-now'
        self.log = self.directory / 'root.jsonl'
        self.native = self.directory / 'muse fixture'
        self.native.write_text(MUSE_FIXTURE
                               .replace('__PYTHON__', sys.executable)
                               .replace('__EXE__', repr(str(EXE)))
                               .replace('__DB__', repr(str(self.db)))
                               .replace('__CALLS__', repr(str(self.calls)))
                               .replace('__RELEASE__', repr(str(self.release)))
                               .replace('__ACK__', repr(str(self.ack))))
        self.native.chmod(0o700)
        self.task = self.directory / 'start-task.txt'
        self.task.write_text('Start the Muse worker.\n')

    def tearDown(self):
        self.close_children()
        self.temp.cleanup()

    def invoke(self, *args):
        return subprocess.run([str(EXE), str(self.db), *map(str, args)], env=self.environment,
                              text=True, capture_output=True)

    def coord(self, *args, ok=True):
        child = self.invoke(*args)
        if ok:
            self.assertEqual(child.returncode, 0, child.stderr)
        return child.stdout.strip()

    def calls_made(self):
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text().splitlines() if line.strip()]

    def eventually(self, observation, description):
        deadline = time.time() + 60
        while True:
            result = observation()
            if result:
                return result
            self.assertLess(time.time(), deadline, description)
            time.sleep(0.05)

    def query(self, sql):
        with sqlite3.connect(self.db) as database:
            return database.execute(sql).fetchall()

    def carried_inputs(self, message):
        tables = self.query("SELECT name FROM sqlite_master WHERE name='attempt_inputs'")
        if not tables:
            return []
        return self.query("SELECT attempt, message FROM attempt_inputs WHERE message='%s'" % message)

    def test_live_guidance_waits_for_the_same_conversation_continuation(self):
        launched = json.loads(self.coord('start', 'root', 'muse', str(self.native), 'muse-model',
                                         'low', str(self.repo), str(self.log), 'task-1',
                                         str(self.task)))
        self.assertEqual(launched['state'], 'launched')
        self.coord('recruit', 'child', 'root', 'omp', 'child-model', 'low', str(self.repo),
                   'child-branch', str(self.checkouts / 'child'), self.base)
        self.eventually(lambda: self.calls_made()[:1], 'The Muse turn did not start.')

        # Admission while the turn is live: the row is stored, unhandled, and
        # starts no new native conversation. Reports flow upward to the
        # recorded parent, which is the supported route into this session.
        self.coord('report', 'g1', 'child', 'Live correction body.')
        self.coord('report', 'g3', 'child', 'Second live body.')
        self.assertEqual(len(self.calls_made()), 1)
        self.assertIsNone(json.loads(self.coord('delivery', 'g1'))['receipt'])
        self.assertEqual(self.carried_inputs('g1'), [])
        self.assertEqual(self.carried_inputs('g3'), [])
        admitted = json.loads(self.coord('input', 'g1'))
        self.assertEqual(admitted['admission']['status'], 'admitted')
        self.assertEqual(admitted['handling']['status'], 'pending')

        # Settlement drives the continuation in the recorded conversation.
        self.release.write_text('1\n')
        second = self.eventually(lambda: self.calls_made()[1:2], 'No continuation turn started.')
        self.assertEqual(second[0]['args'][second[0]['args'].index('--session-id') + 1],
                         'native-muse-fresh')
        self.assertEqual(json.loads(self.coord('player', 'root'))['native'], 'native-muse-fresh')
        self.assertIn('Live correction body.', second[0]['prompt'])
        self.assertIn('Second live body.', second[0]['prompt'])

        # Selection names this attempt while handling is still owed. The
        # session's current execution snapshot reads running, and the
        # observed native call above carries the complete bodies: that
        # spawned process is the transport fact. The snapshot alone is
        # not per-message proof. The receipt is still null.
        attempts = self.query("SELECT directory, phase FROM executions WHERE session='root'")
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0][1], 'running')
        rows = self.carried_inputs('g1')
        self.assertEqual(rows, [(attempts[0][0], 'g1')])
        self.assertEqual(self.carried_inputs('g3'), [(attempts[0][0], 'g3')])
        self.assertIsNone(json.loads(self.coord('delivery', 'g1'))['receipt'])
        delivered = json.loads(self.coord('input', 'g1'))
        self.assertEqual(delivered['handling']['status'], 'pending')
        # The public surface carries the launch outcome without private
        # SQL: the recipient-current execution phase is running. The public
        # attempt relation honestly reports unrecorded; wiring that read
        # surface belongs to its current owner.
        self.assertEqual(delivered['recipientCurrent']['execution']['phase'], 'running')
        self.assertEqual(delivered['attemptRelation']['status'], 'unrecorded')

        # Only the recipient-owned ack records handling; the selection row
        # survives it as evidence.
        self.ack.write_text('ack\n')
        self.release.write_text('2\n')
        self.eventually(lambda: json.loads(self.coord('delivery', 'g1'))['receipt'] ==
                        'muse reviewed this input', 'The recipient never acknowledged.')
        handled = json.loads(self.coord('input', 'g1'))
        self.assertEqual(handled['handling']['status'], 'acknowledged')
        self.assertEqual(handled['handling']['receipt'], 'muse reviewed this input')
        self.assertEqual(self.carried_inputs('g1'), rows)
        self.assertEqual(self.carried_inputs('g3'), [(attempts[0][0], 'g3')])

    def test_stopped_session_refuses_at_the_admission_boundary(self):
        launched = json.loads(self.coord('start', 'root', 'muse', str(self.native), 'muse-model',
                                         'low', str(self.repo), str(self.log), 'task-1',
                                         str(self.task)))
        self.assertEqual(launched['state'], 'launched')
        self.coord('recruit', 'child', 'root', 'omp', 'child-model', 'low', str(self.repo),
                   'child-branch', str(self.checkouts / 'child'), self.base)
        self.eventually(lambda: self.calls_made()[:1], 'The Muse turn did not start.')
        # The guidance is admitted while the turn is still live: reporting to
        # a stopped session is itself refused (exit 2, message retained), so
        # the stopped-before-admission case is staged live-report then stop.
        self.coord('report', 'g2', 'child', 'Stopped-session body.')
        stopped = json.loads(self.coord('stop', 'root', 's1', 'Halt the worker.'))
        # The immediate receipt pins the stop identity only. Its status
        # string is transient: stop.bend request_sql records 'requested'
        # while the attempt is live, the stop signal is delivered, and only
        # observer settlement writes 'stopped' (exited_sql), so the command's
        # final read can return either. The admission barrier is the stop row
        # itself (Stop.admit refuses when any session_stops row exists).
        self.assertEqual(stopped['session'], 'root')
        self.assertEqual(stopped['stopId'], 's1')
        self.assertEqual(len(self.calls_made()), 1)
        self.release.write_text('1\n')
        # The live turn settles first; settlement is event-observed, never
        # slept for.
        self.eventually(lambda: self.query("SELECT phase FROM executions WHERE session='root'"
                                           ) == [('exited',)],
                        'The live turn never settled.')
        # Exact final stopped semantics are asserted only after observed
        # settlement, through a side-effect-free row read. Re-invoking the
        # stop command would re-drive its claim-clear and reconcile writes;
        # the printed receipt already pinned the stop identity above, so the
        # settled outcome is read the same way the fixture reads other
        # message-to-attempt linkage: fixture-internal SQLite. The executions
        # phase and the stop outcome flip in one exited_sql transaction, so
        # once phase reads exited the outcome is deterministically stopped.
        settled = self.query("SELECT id, outcome FROM session_stops WHERE session='root'")
        self.assertEqual(settled, [('s1', 'stopped')])
        # The deterministic refusal barrier is a synchronous wake driver
        # for the pending input on the stopped session. Every receive
        # entry (run, serve) checks the recorded stop before selected()
        # writes any selection row, so the boundary refuses here with the
        # exact terminally-stopped text: no selection rows, no launch, and
        # the body stays retained unhandled. Selection rows plus a refusal
        # co-occur only for a stop landing mid-run between those two
        # synchronous checks, which has no CLI synchronization point and
        # gets no new mechanism.
        refused = self.invoke('receive', 'root', str(self.native), 'muse-model', 'low',
                              str(self.repo), str(self.log), 'g2')
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('terminally stopped', refused.stdout + refused.stderr)
        self.assertEqual(len(self.calls_made()), 1)
        self.assertEqual(self.carried_inputs('g2'), [])
        self.assertEqual(len(self.query("SELECT directory FROM executions WHERE session='root'")), 1)
        self.assertIsNone(json.loads(self.coord('delivery', 'g2'))['receipt'])
        held = json.loads(self.coord('input', 'g2'))
        self.assertEqual(held['admission']['status'], 'admitted')
        self.assertEqual(held['handling']['status'], 'pending')
        self.assertEqual(held['attemptRelation']['status'], 'unrecorded')

    def test_failed_launch_selects_without_transport(self):
        # A missing executable fails synchronously in native setup (control.c
        # kind 5 ENOENT, exit 2) with no execution row at all. The recorded
        # 'start failed' outcome needs resolution to succeed and spawn to
        # fail, so this driver resolves (regular file, execute bit) but can
        # never spawn (absent interpreter).
        unspawnable = self.directory / 'unspawnable-muse'
        unspawnable.write_text('#!/nonexistent/interpreter-671\nexit 0\n')
        unspawnable.chmod(0o700)
        launched = json.loads(self.coord('start', 'w3', 'muse', str(unspawnable),
                                         'muse-model', 'low', str(self.repo), str(self.log),
                                         'task-3', str(self.task)))
        self.assertEqual(launched['state'], 'launched')
        # The native process never spawns, but selection ran first: the
        # carried set names the attempt while executions records the failed
        # launch outcome, and the receipt stays null.
        phases = self.eventually(
            lambda: [row for row in self.query(
                "SELECT phase, status FROM executions WHERE session='w3'")
                     if row[0] == 'exited'][:1],
            'No failed launch was recorded.')
        self.assertIn('start failed', phases[0][1])
        self.assertEqual(self.calls_made(), [])
        rows = self.carried_inputs('task-3')
        self.assertTrue(rows, 'Selection recorded nothing for the failed attempt.')
        self.assertIsNone(json.loads(self.coord('delivery', 'task-3'))['receipt'])
        unhandled = json.loads(self.coord('input', 'task-3'))
        self.assertEqual(unhandled['handling']['status'], 'pending')
        # Public launch outcome without private SQL: the execution never
        # reaches running, and the public attempt relation stays unrecorded.
        self.assertNotEqual(unhandled['recipientCurrent']['execution']['phase'], 'running')
        self.assertIn('start failed', unhandled['recipientCurrent']['execution']['status'])
        self.assertEqual(unhandled['attemptRelation']['status'], 'unrecorded')


if __name__ == '__main__':
    unittest.main()
