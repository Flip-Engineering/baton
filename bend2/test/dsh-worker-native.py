"""Production worker context and generated overlay under real native custody.

Set BATON2_DSH_WORKER_NATIVE_EXE to the focused fixture binary and
BATON_DSH_MODULES to an installed DSH node_modules directory. The controlled
native process owns the admitted birth; no model provider or live worker runs.
Set BATON2_DSH_WORKER_ROUTE_EXE to test the production focused receiver's
receive command, native worker admission and contextual input routes.
"""
import importlib.util
import json
import os
import pathlib
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('worker_fixture', ROOT / 'bend2/test/dsh-worker.py')
WORKER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WORKER)

NATIVE = r'''import json,os,pathlib,socket,subprocess,sys
args=sys.argv[1:]
assert args[:2]==['--profile','headless'],args
patches=[args[i+1] for i,x in enumerate(args) if x=='--patch']
assert len(patches)==2 and all(pathlib.Path(p).is_file() for p in patches)
assert args[-2:]==['--session-id','session-retained-fixture'],args
prompt=sys.stdin.read()
assert 'Fixture worker task.' in prompt or os.environ.get('BATON_DSH_FIXTURE_SECOND')=='1',prompt
control=socket.create_connection(('127.0.0.1',int(os.environ['BATON_DSH_FIXTURE_PORT'])))
stream=control.makefile('rwb',buffering=0)
def send(value):stream.write((json.dumps(value)+'\n').encode())
names=['BATON_DATABASE','BATON_SESSION','BATON_ATTEMPT_DIRECTORY','BATON_COORDINATOR','BATON_DSH_WORKER_BRIDGE','DSH_HOME']
send({'pid':os.getpid(),'argv':args,'cwd':os.getcwd(),'context':{k:os.environ[k] for k in names},'prompt':prompt})
os.environ['TOOLS_OVERLAY']=patches[0]
print(json.dumps({'type':'session','sessionId':'session-retained-fixture','cwd':os.getcwd()},separators=(',',':')),flush=True)
for line in stream:
    action=json.loads(line)
    if action['kind']=='quit':break
    if action['kind']=='context':argv=[os.environ['BATON_COORDINATOR'],os.environ['BATON_DATABASE'],'agent-worker-context']
    else:argv=[os.environ['NODE'],os.environ['BATON_DSH_FIXTURE_PIPELINE']]
    child=subprocess.Popen(argv,env={**os.environ,**action.get('environment',{})},
                           stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    stdout,stderr=child.communicate()
    send({'pid':os.getpid(),'child_pid':child.pid,'argv':argv,'code':child.returncode,'stdout':stdout,'stderr':stderr})
print(json.dumps({'type':'final','text':'Controlled worker finished.'},separators=(',',':')),flush=True)
stream.close();control.close()
'''

PIPELINE = r'''import assert from 'node:assert/strict';
import { Context } from CORDIS;
import { SystemPrompt } from PROMPT;
import { ToolRuntime } from TOOLS;
import * as MCP from MCP_MODULE;
import { loadOverlayPatches } from APP_BOOT;
import { interpolate } from LOADER;
const root=new Context();
try {
  await root.plugin(SystemPrompt,{});
  await root.plugin(ToolRuntime,{});
  const patches=loadOverlayPatches('dsh-worker-fixture',process.env.TOOLS_OVERLAY);
  const row=patches.flatMap(p=>p.insert??[]).find(p=>p.id==='baton-worker');
  assert.ok(row);
  assert.equal(interpolate(root,row.disabled),false);
  const config=interpolate(root,row.config);
  assert.equal(config.args[0],process.env.BATON_DSH_WORKER_BRIDGE);
  assert.ok(Object.keys(config.env).every(k=>/^GIT_CONFIG_KEY_[0-9]+$/.test(k)));
  await root.plugin(MCP,config);
  const agent={};
  const visible=[...root.tools.view(agent).visible.keys()];
  const results={};
  const owed=process.env.BATON_DSH_FIXTURE_SECOND==='1'?'second-detail':'owed-detail';
  for(const [tool,args] of [['inbox',{}], ['read',{ids:[owed,'already-handled']}],
      ['report',{text:'Production native worker report λ'}],
      ['completion_request',{text:'Production native completion evidence λ'}],
      ['commit',{paths:['native-contribution'],message:'Native worker scoped contribution'}]]) {
    assert.ok(visible.includes('mcp__baton-worker__'+tool),JSON.stringify(visible));
    const result=await root.tools.execute({agent,callId:tool,name:'mcp__baton-worker__'+tool,
      arguments:args,signal:new AbortController().signal});
    results[tool]=result;
    assert.ok(!result.isError,JSON.stringify(result));
    if(tool==='inbox'||tool==='read') {
      const child=JSON.parse(result.content[0].text);
      const rows=JSON.parse(child.stdout);
      const messages=tool==='read'?rows.map(row=>row.delivery):rows;
      assert.equal(messages.find(row=>row.id===owed).body,'Complete native input λ🙂\n'.repeat(10000));
      if(tool==='read') assert.equal(messages.find(row=>row.id==='already-handled').receipt,'earlier-receipt');
    }
  }
  console.log(JSON.stringify({visible,results,overlay:process.env.TOOLS_OVERLAY}));
} finally {await root.fiber.dispose();}
'''


class NativeWorker(unittest.TestCase):
    def setUp(self):
        route = os.environ.get('BATON2_DSH_WORKER_ROUTE_EXE')
        self.production = bool(route)
        self.binary = pathlib.Path(route or os.environ['BATON2_DSH_WORKER_NATIVE_EXE']).resolve()
        self.modules = pathlib.Path(os.environ['BATON_DSH_MODULES']).resolve()
        self.fixture = WORKER.DshWorker('test_report_and_completion_forward_complete_text_with_recorded_actor')
        self.fixture._testMethodName = self._testMethodName
        self.fixture.setUp()
        self.root = self.fixture.root
        self.env = self.fixture.env
        registry = pathlib.Path(self.env['BATON2_GIT_REGISTRY'])
        data = json.loads(registry.read_text())
        data['models'] = {'deepseek-flash': 'deepseek'}
        registry.write_text(json.dumps(data))
        pipeline = PIPELINE
        for label, package in [('CORDIS', 'cordis'), ('PROMPT', 'dsh-system-prompt'),
                               ('TOOLS', 'dsh-tools'), ('MCP_MODULE', 'dsh-mcp-client'),
                               ('APP_BOOT', 'dsh-app-boot'), ('LOADER', 'cordis-plugin-loader')]:
            pipeline = pipeline.replace('from ' + label + ';',
                'from ' + json.dumps((self.modules / '@deepseek-ai' / package / 'lib/index.js').as_uri()) + ';')
        self.pipeline = self.root / 'pipeline.mjs'
        self.pipeline.write_text(pipeline)
        self.native = self.root / 'native-fixture'
        self.native.write_text('#!' + sys.executable + '\n' + NATIVE)
        self.native.chmod(0o700)
        self.server = socket.socket()
        self.server.bind(('127.0.0.1', 0))
        self.server.listen()
        self.server.settimeout(.2)
        self.addCleanup(self.server.close)
        runtime = pathlib.Path(tempfile.mkdtemp(prefix='bdsh-worker-ipc-'))
        (self.root / 'runtime-path.json').write_text(json.dumps({'XDG_RUNTIME_DIR': str(runtime)}))
        (runtime / 'baton2').mkdir(mode=0o700)
        self.env.update(NODE=WORKER.NODE, BATON_DSH_FIXTURE_PORT=str(self.server.getsockname()[1]),
                        BATON_DSH_FIXTURE_PIPELINE=str(self.pipeline), XDG_RUNTIME_DIR=str(runtime))
        if self.production:
            setup = self.fixture.child([self.binary, '--ensure-schema', self.fixture.database], self.root)
        else:
            setup = self.fixture.child([self.binary, 'setup', self.fixture.database, self.fixture.attempt,
                                self.fixture.workspace, 'session-retained-fixture'], self.root)
        self.assertEqual(setup['returncode'], 0, setup)
        with sqlite3.connect(self.fixture.database) as db:
            if self.production:
                db.execute("INSERT INTO sessions(id,harness) VALUES('operator','terminal')")
                db.execute("INSERT INTO session_roles(session,role) VALUES('operator','operator')")
                db.execute("INSERT INTO sessions(id,parent,harness,model,effort,native,workspace,branch) "
                           "VALUES('worker','operator','dsh','deepseek-flash','max',?,?, 'worker-branch')",
                           ('session-retained-fixture', str(self.fixture.workspace)))
                db.execute("INSERT INTO session_roles(session,role) VALUES('worker','player')")
            db.executemany('INSERT INTO messages(id,sender,recipient,kind,body,receipt) VALUES(?,?,?,?,?,?)', [
                ('owed-detail', 'operator', 'worker', 'guidance', 'Complete native input λ🙂\n' * 10000, None),
                ('owed-inbox', 'operator', 'worker', 'task' if self.production else 'guidance',
                 'Fixture worker task.\nComplete inbox body', None),
                ('already-handled', 'operator', 'worker', 'guidance', 'Retained history', 'earlier-receipt'),
                ('other-recipient', 'worker', 'operator', 'report', 'Other recipient body', None)])
        (self.fixture.workspace / 'native-contribution').write_text('Native fixture contribution\n')
        self.addCleanup(self.finish)
        self.start_native()

    def start_native(self, label='native-observer'):
        self.launch_label = label
        self.output = (self.root / (label + '.stdout')).open('w')
        self.errors = (self.root / (label + '.stderr')).open('w')
        if self.production:
            argv = [str(self.binary), str(self.fixture.database), 'receive', 'worker', str(self.native),
                    '', '', '', str(self.root / 'worker.native.jsonl'), '']
        else:
            argv = [str(self.binary), 'launch', str(self.fixture.database), str(self.fixture.attempt),
                    str(self.fixture.workspace), str(self.native), 'session-retained-fixture']
        self.launch = subprocess.Popen(argv,
            cwd=self.fixture.workspace, env=self.env, stdout=self.output, stderr=self.errors)
        while True:
            try:
                self.connection, _ = self.server.accept()
                break
            except socket.timeout:
                if self.launch.poll() is not None:
                    self.fail((self.root / (label + '.stderr')).read_text())
        self.stream = self.connection.makefile('rwb', buffering=0)
        self.started = json.loads(self.stream.readline())
        (self.root / (label + '.started.json')).write_text(json.dumps(self.started, indent=2))
        with sqlite3.connect(self.fixture.database) as db:
            self.attempt_id, self.attempt_directory = db.execute(
                "SELECT id,directory FROM executions WHERE session='worker'").fetchone()

    def action(self, kind, **fields):
        self.stream.write((json.dumps({'kind': kind, **fields}) + '\n').encode())
        result = json.loads(self.stream.readline())
        with (self.root / 'native-actions.jsonl').open('a') as out:
            out.write(json.dumps(result) + '\n')
        return result

    def finish(self):
        if not hasattr(self, 'output') or self.output.closed:
            return
        if hasattr(self, 'stream'):
            try:
                self.stream.write(b'{"kind":"quit"}\n')
            except (OSError, ValueError):
                pass
            self.stream.close()
            self.connection.close()
            del self.stream
        code = self.launch.wait()
        self.output.close()
        self.errors.close()
        (self.root / (self.launch_label + '.result.json')).write_text(json.dumps({'pid': self.launch.pid, 'exit_code': code}))
        result = self.fixture.child([self.binary, '--instance-shutdown', self.fixture.database], self.root)
        self.assertEqual(result['returncode'], 0, result)

    def test_native_context_generated_overlay_and_scoped_operations(self):
        if self.production:
            self.production_route()
            return
        self.assertEqual(self.started['cwd'], str(self.fixture.workspace))
        self.assertEqual(self.started['context']['BATON_COORDINATOR'], str(self.binary))
        self.assertEqual(self.started['context']['BATON_ATTEMPT_DIRECTORY'], self.attempt_directory)
        context = self.action('context')
        self.assertEqual(context['code'], 0, context)
        value = json.loads(context['stdout'])
        self.assertEqual((value['session'], value['attempt'], value['native'], value['model'], value['branch']),
                         ('worker', self.attempt_id, 'session-retained-fixture', 'deepseek-flash', 'worker-branch'))
        other_database = self.root / 'other.db'
        other_database.touch()
        for changed in [{'BATON_DATABASE': str(other_database)}, {'BATON_SESSION': 'other-worker'},
                        {'BATON_ATTEMPT_DIRECTORY': str(self.root)}]:
            refused = self.action('context', environment=changed)
            self.assertNotEqual(refused['code'], 0, refused)
        result = self.action('mcp')
        self.assertEqual(result['code'], 0, result)
        with sqlite3.connect(self.fixture.database) as db:
            messages = db.execute("SELECT sender,recipient,kind,body FROM messages WHERE sender='worker'").fetchall()
            self.assertIn(('worker', 'operator', 'report', 'Production native worker report λ'), messages)
            self.assertIn(('worker', 'operator', 'completion-request', 'Production native completion evidence λ'), messages)
            read_query = "SELECT message,recipient,attempt,native,identity,handled FROM message_reads WHERE attempt=? ORDER BY message"
            reads = db.execute(read_query, (self.attempt_id,)).fetchall()
            self.assertEqual({row[0] for row in reads}, {'owed-detail', 'owed-inbox', 'already-handled'})
            self.assertTrue(all(row[1:4] == ('worker', self.attempt_id, 'session-retained-fixture')
                                and row[4] and row[5] is None
                                for row in reads), reads)
            owed_query = "SELECT m.id FROM messages m WHERE m.recipient='worker' AND NOT EXISTS(SELECT 1 FROM message_reads r WHERE r.message=m.id AND r.recipient=m.recipient) ORDER BY m.id"
            self.assertEqual(db.execute(owed_query).fetchall(), [])
            self.assertEqual(db.execute("SELECT receipt FROM messages WHERE id='owed-detail'").fetchone(), (None,))
            db.execute("INSERT INTO messages(id,sender,recipient,kind,body) VALUES('late-unread','operator','worker','guidance','Arrived after the reads')")
            db.execute("UPDATE executions SET phase='exited' WHERE session='worker'")
        self.assertNotEqual(self.action('context')['code'], 0)
        with sqlite3.connect(self.fixture.database) as db:
            db.execute("UPDATE executions SET phase='running' WHERE session='worker'")
            db.execute("INSERT INTO session_stops(session,id,reason,outcome) VALUES('worker','fixture-stop','fixture stop','stopped')")
        self.assertNotEqual(self.action('context')['code'], 0)
        with sqlite3.connect(self.fixture.database) as db:
            db.execute("DELETE FROM session_stops WHERE session='worker'")
        self.assertEqual(self.action('context')['code'], 0)
        self.assertEqual(self.fixture.git('show', '-s', '--format=%an').strip(), 'Flip Baton - DeepSeek')
        self.finish()
        self.assertEqual(self.launch.returncode, 0, (self.root / 'native-observer.stderr').read_text())
        with sqlite3.connect(self.fixture.database) as db:
            self.assertEqual(db.execute(read_query, (self.attempt_id,)).fetchall(), reads)
            self.assertEqual(db.execute(owed_query).fetchall(), [('late-unread',)])
            self.assertEqual(db.execute("SELECT receipt FROM messages WHERE id='owed-detail'").fetchone(),
                             (None,))
            self.assertEqual(db.execute("SELECT receipt FROM messages WHERE id='already-handled'").fetchone(),
                             ('earlier-receipt',))
            self.assertEqual(db.execute("SELECT receipt FROM messages WHERE id='late-unread'").fetchone(), (None,))
            self.assertEqual(db.execute("SELECT receipt FROM messages WHERE id='other-recipient'").fetchone(), (None,))
            self.assertEqual(db.execute("SELECT count(*) FROM message_reads WHERE message IN ('late-unread','other-recipient')").fetchone(), (0,))
        dead_env = {**self.env, **self.started['context']}
        old = self.fixture.env
        self.fixture.env = dead_env
        try:
            ended = self.fixture.child([self.binary, self.fixture.database, 'agent-worker-context'], self.fixture.workspace)
            self.assertNotEqual(ended['returncode'], 0, ended)
        finally:
            self.fixture.env = old

    def production_route(self):
        self.assertEqual(self.started['cwd'], str(self.fixture.workspace))
        self.assertEqual(self.started['context']['BATON_COORDINATOR'], str(self.binary))
        first = self.started
        first_attempt = self.attempt_id
        for changed in [{}, {'BATON_SESSION': 'other-worker'},
                        {'BATON_ATTEMPT_DIRECTORY': str(self.root)}]:
            result = self.action('context', environment=changed)
            if changed:
                self.assertNotEqual(result['code'], 0, result)
            else:
                self.assertEqual(result['code'], 0, result)
                value = json.loads(result['stdout'])
                self.assertEqual((value['session'], value['native'], value['attempt']),
                                 ('worker', 'session-retained-fixture', first_attempt))
        result = self.action('mcp')
        self.assertEqual(result['code'], 0, result)
        self.finish()
        self.assertEqual(self.launch.returncode, 0)
        with sqlite3.connect(self.fixture.database) as db:
            reads = db.execute("SELECT message,native,identity FROM message_reads "
                               "WHERE attempt=? ORDER BY message", (first_attempt,)).fetchall()
            self.assertEqual({r[0] for r in reads}, {'owed-detail', 'owed-inbox', 'already-handled'})
            self.assertTrue(all(r[1]=='session-retained-fixture' and r[2] for r in reads), reads)
            db.execute("INSERT INTO messages(id,sender,recipient,kind,body) "
                       "VALUES('second-detail','operator','worker','guidance',?)",
                       ('Complete native input λ🙂\n' * 10000,))
        (self.fixture.workspace / 'native-contribution').write_text('Second native fixture contribution\n')
        self.env['BATON_DSH_FIXTURE_SECOND'] = '1'
        self.start_native('resumed-observer')
        self.assertNotEqual(self.started['pid'], first['pid'])
        self.assertNotEqual(self.attempt_id, first_attempt)
        for name in ['BATON_DATABASE', 'BATON_SESSION', 'DSH_HOME']:
            self.assertEqual(self.started['context'][name], first['context'][name])
        self.assertEqual(self.started['argv'][-2:], ['--session-id','session-retained-fixture'])
        self.assertEqual(self.started['cwd'], first['cwd'])
        result = self.action('mcp')
        self.assertEqual(result['code'], 0, result)
        self.finish()
        self.assertEqual(self.launch.returncode, 0)
        with sqlite3.connect(self.fixture.database) as db:
            self.assertEqual(db.execute("SELECT message,native,identity FROM message_reads "
                                        "WHERE attempt=? ORDER BY message", (first_attempt,)).fetchall(), reads)
            self.assertEqual(db.execute("SELECT count(*) FROM message_reads WHERE message='second-detail' "
                                        "AND attempt=? AND native='session-retained-fixture'", (self.attempt_id,)).fetchone(), (1,))
            self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE sender='worker' AND recipient='operator' "
                                        "AND kind='report' AND body='Production native worker report λ'").fetchone(), (2,))
            self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE sender='worker' AND recipient='operator' "
                                        "AND kind='completion-request' AND body='Production native completion evidence λ'").fetchone(), (2,))
            self.assertEqual(db.execute("SELECT receipt FROM messages WHERE id='second-detail'").fetchone(), (None,))
        self.assertEqual(self.fixture.git('show', '-s', '--format=%an').strip(), 'Flip Baton - DeepSeek')


if __name__ == '__main__':
    unittest.main()
