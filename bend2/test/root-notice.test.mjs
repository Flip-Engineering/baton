import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createServer } from 'node:net';
import { mkdtempSync, writeFileSync, readFileSync, existsSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';

const script = resolve('bend2/scripts/root-notice.mjs');
async function fixture(t) {
  const dir = mkdtempSync(join(tmpdir(), 'root-notice-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const database = join(dir, 'orchestra.db');
  const db = new DatabaseSync(database);
  db.exec(`PRAGMA journal_mode=WAL;
    CREATE TABLE sessions(id TEXT PRIMARY KEY,parent TEXT,harness TEXT,native TEXT,endpoint TEXT);
    CREATE TABLE session_stops(session TEXT PRIMARY KEY);
    CREATE TABLE messages(seq INTEGER PRIMARY KEY,id TEXT,sender TEXT,recipient TEXT,kind TEXT,body TEXT);
    CREATE TABLE message_reads(message TEXT,recipient TEXT,native TEXT);
    INSERT INTO sessions VALUES('operator',NULL,'codex','retained-codex-thread','retained-codex-endpoint');`);
  t.after(() => db.close());
  const clients = [];
  const server = createServer(socket => {
    socket.on('error', () => {});
    clients.push(socket);
    socket.write('{"kind":"ready"}\n');
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => { for (const client of clients) client.destroy(); server.close(); });
  const coordinator = join(dir, 'baton');
  const rosterFile = join(dir, 'roster.json');
  writeFileSync(rosterFile, JSON.stringify([{seat:'child',state:'open',assignment:'new-assignment',summary:'Current work'}]));
  writeFileSync(coordinator, `#!${process.execPath}
require('fs').appendFileSync(${JSON.stringify(join(dir, 'calls'))},JSON.stringify(process.argv.slice(2))+'\\n');
if (process.argv[3] === 'child-roster') { process.stdout.write(require('fs').readFileSync(${JSON.stringify(rosterFile)})); process.exit(0); }
const socket=require('net').createConnection(${server.address().port}, '127.0.0.1');
socket.pipe(process.stdout);
socket.on('error',error=>{console.error(error.message);process.exitCode=1;});
`, { mode: 0o755 });
  const start = (native, fresh = true, ssh = false, index = false, extra = []) => {
    if (ssh) {
      writeFileSync(join(dir, 'ssh'), '#!/bin/sh\nwhile [ "$1" = "-o" ]; do echo "$2" >> "' + join(dir, 'ssh-options')
        + '"; shift 2; done\nshift 2\nexec /bin/sh -c "$1"\n', { mode: 0o755 });
      writeFileSync(join(dir, 'sudo'), '#!/bin/sh\n[ "$1 $2 $3 $4" = "-n -u batonci --" ] || exit 2\nshift 4\nexec "$@"\n', { mode: 0o755 });
    }
    const child = spawn(process.execPath, [ssh ? resolve('bend2/scripts/root-notice-ssh.mjs') : script,
      ...(ssh ? ['--ssh', 'fixture-host', '--as-user', 'batonci', '--node', process.execPath, '--script', script] : []),
      '--database', database, '--coordinator', coordinator,
      '--session', 'operator', ...(native === null ? [] : ['--native', native]), ...(fresh ? ['--new'] : []), ...(index ? ['--index'] : []), ...extra],
    { env: { ...process.env, PATH: dir + ':' + process.env.PATH } });
    let out = '', error = '';
    child.stdout.on('data', chunk => { out += chunk; });
    child.stderr.on('data', chunk => { error += chunk; });
    const ended = once(child, 'close').then(([code, signal]) => ({ code, signal, out, error }));
    t.after(async () => { if (child.exitCode === null && child.signalCode === null) child.kill(); await ended; });
    return { child, ended };
  };
  const ready = async count => {
    while (clients.length < count) await once(server, 'connection');
  };
  return { database, db, clients, coordinator, dir, start, ready,
    commit() { for (const client of clients) client.write('{"kind":"commit"}\n'); } };
}

test('independent native roots receive complete committed questions and keep the recorded root identity', async t => {
  const f = await fixture(t);
  const first = f.start('claude-on-mac');
  const second = f.start('codex-on-mac');
  await f.ready(2);
  const body = 'Blocking question with complete unicode input: café.\n' + 'detail '.repeat(3000);
  f.db.prepare('INSERT INTO messages(id,sender,recipient,kind,body) VALUES(?,?,?,?,?)')
    .run('question', 'worker', 'operator', 'question', body);
  f.commit();
  for (const [run, native] of [[first, 'claude-on-mac'], [second, 'codex-on-mac']]) {
    const ended = await run.ended;
    assert.equal(ended.code, 0, ended.error);
    const notice = JSON.parse(ended.out);
    assert.equal(notice.native, native);
    assert.equal(notice.messages[0].body, body);
    assert.ok(notice.content.includes(body));
  }
  assert.deepEqual({ ...f.db.prepare('SELECT harness,native,endpoint FROM sessions').get() },
    { harness: 'codex', native: 'retained-codex-thread', endpoint: 'retained-codex-endpoint' });
  assert.equal(f.db.prepare('SELECT count(*) AS n FROM message_reads').get().n, 0);
  const records = readFileSync(f.database + '.root.log', 'utf8').trim().split('\n').map(JSON.parse);
  assert.deepEqual(new Set(records.map(row => row.native)), new Set(['claude-on-mac', 'codex-on-mac']));
  assert.ok(records.every(row => row.read === 'unrecorded'));
  const calls = readFileSync(join(f.dir, 'calls'), 'utf8').trim().split('\n').map(JSON.parse);
  assert.deepEqual(calls, Array(2).fill([f.database, 'ui-subscribe', '0', '0']));
});

test('a root wake contains current child assignment references alongside retained input', async t => {
  const f = await fixture(t);
  f.db.exec("INSERT INTO sessions VALUES('child','operator','fixture','','')");
  const root = f.start('codex-root');
  await f.ready(1);
  f.db.exec("INSERT INTO messages(id,sender,recipient,kind,body) VALUES('m','child','operator','report','ready')");
  f.commit();
  const ended = await root.ended;
  assert.equal(ended.code, 0, ended.error);
  const notice = JSON.parse(ended.out);
  assert.equal(notice.messages[0].body, 'ready');
  assert.match(notice.content, /Direct child seats.*new-assignment/);
  const sibling = {seat:'sibling',state:'open',assignment:'next',summary:'New work'};
  const child = {seat:'child',state:'open',assignment:'new-assignment',summary:'Current work'};
  writeFileSync(join(f.dir, 'roster.json'), JSON.stringify([child, sibling]));
  f.db.exec("INSERT INTO messages(id,sender,recipient,kind,body) VALUES('m2','child','operator','report','again')");
  const next = await f.start('codex-root', false, false, false, ['--after', String(notice.through)]).ended;
  assert.equal(next.code, 0, next.error);
  const updated = JSON.parse(next.out);
  assert.match(updated.content, /\{"seat":"child","state":"open"\}/);
  assert.ok(!updated.content.includes('new-assignment'));
  assert.ok(updated.content.includes('New work'));
  writeFileSync(join(f.dir, 'roster.json'), JSON.stringify([{...child, state:'stopped'}, sibling]));
  const replay = await f.start('codex-root', false, false, false, ['--after', String(notice.through)]).ended;
  assert.equal(JSON.parse(replay.out).content, updated.content);
  f.db.exec("INSERT INTO messages(id,sender,recipient,kind,body) VALUES('m3','child','operator','report','last')");
  const last = await f.start('codex-root', false, false, false, ['--after', String(updated.through)]).ended;
  const stopped = JSON.parse(last.out).content;
  assert.ok(stopped.includes('"state":"stopped","assignment":"new-assignment"'));
  assert.ok(!stopped.includes('New work'));

  f.db.exec("INSERT INTO messages(id,sender,recipient,kind,body) VALUES('succession:old:operator','operator','old','succession','{}'),('m4','child','operator','forwarded-input','handoff')");
  const inherited = await f.start('codex-root', false, false, false, ['--after', String(JSON.parse(last.out).through)]).ended;
  const handoff = JSON.parse(inherited.out);
  assert.ok(handoff.content.includes('New work'));
  f.db.exec("INSERT INTO messages(id,sender,recipient,kind,body) VALUES('m5','child','operator','report','ordinary')");
  const settled = await f.start('codex-root', false, false, false, ['--after', String(handoff.through)]).ended;
  assert.ok(!JSON.parse(settled.out).content.includes('New work'));
});

test('the SSH adapter forwards retained complete input and leaves it unread', async t => {
  const f = await fixture(t);
  f.db.exec("INSERT INTO messages VALUES(1,'retained','worker','operator','report','Retained failure report')");
  const run = f.start('claude-on-mac', false, true);
  const ended = await run.ended;
  assert.equal(ended.code, 0, ended.error);
  assert.equal(JSON.parse(ended.out).messages[0].id, 'retained');
  assert.equal(f.db.prepare('SELECT count(*) AS n FROM message_reads').get().n, 0);
});

test('a stopped root keeps the message pending and emits no delivery record', async t => {
  const f = await fixture(t);
  const run = f.start('claude-on-mac');
  await f.ready(1);
  f.db.exec("INSERT INTO session_stops VALUES('operator'); INSERT INTO messages VALUES(1,'retained','worker','operator','question','Pending question')");
  f.commit();
  const ended = await run.ended;
  assert.equal(ended.code, 1);
  assert.match(ended.error, /explicitly stopped/);
  assert.equal(ended.out, '');
  assert.equal(existsSync(f.database + '.root.log'), false);
});

test('an index notice batches pending input and preserves the complete bodies for reads and re-arming', async t => {
  const f = await fixture(t);
  const body = 'Complete retained question: café.\n' + 'details '.repeat(3000);
  const insert = f.db.prepare('INSERT INTO messages(id,sender,recipient,kind,body) VALUES(?,?,?,?,?)');
  insert.run('first', 'worker-a', 'operator', 'question', body);
  insert.run('second', 'worker-b', 'operator', 'report', 'Blocking report.');
  const run = f.start('claude-on-mac', false, false, true);
  const ended = await run.ended;
  assert.equal(ended.code, 0, ended.error);
  const notice = JSON.parse(ended.out);
  assert.deepEqual(notice.messages.map(row => row.id), ['first', 'second']);
  assert.equal(notice.messages[0].bodyBytes, Buffer.byteLength(body));
  assert.equal(Object.hasOwn(notice.messages[0], 'body'), false);
  assert.equal(f.db.prepare('SELECT body FROM messages WHERE id=?').get('first').body, body);
  assert.match(notice.rearm, /--new omitted/);
  assert.equal(f.db.prepare('SELECT count(*) AS n FROM message_reads').get().n, 0);
});

test('--after selects every message past the position, read or unread, and reports the next position', async t => {
  const f = await fixture(t);
  const insert = f.db.prepare('INSERT INTO messages(seq,id,sender,recipient,kind,body) VALUES(?,?,?,?,?,?)');
  insert.run(1, 'handled-earlier', 'worker-a', 'operator', 'report', 'Handled by this root in its last batch.');
  insert.run(2, 'read-by-other-root', 'worker-a', 'operator', 'report', 'The other root recorded a read.');
  insert.run(3, 'for-a-seat', 'operator', 'worker-a', 'task', 'Addressed to a seat.');
  insert.run(4, 'newest', 'worker-b', 'operator', 'question', 'Committed while the last batch was handled.');
  f.db.exec("INSERT INTO message_reads VALUES('read-by-other-root','operator','codex-on-mac')");
  const run = f.start('claude-on-mac', false, false, false, ['--after', '1']);
  const ended = await run.ended;
  assert.equal(ended.code, 0, ended.error);
  const notice = JSON.parse(ended.out);
  assert.deepEqual(notice.messages.map(row => row.id), ['read-by-other-root', 'newest']);
  assert.equal(notice.through, 4);
  assert.match(notice.rearm, /--after 4\b/);
  assert.equal(f.db.prepare('SELECT count(*) AS n FROM message_reads').get().n, 1);
  assert.equal(JSON.parse(readFileSync(f.database + '.root.log', 'utf8').trim()).through, 4);
});

test('a scripted operator waits without a native conversation for the input after its dispatched task', async t => {
  const f = await fixture(t);
  const insert = f.db.prepare('INSERT INTO messages(seq,id,sender,recipient,kind,body) VALUES(?,?,?,?,?,?)');
  insert.run(1, 'unread-earlier', 'seat-a', 'operator', 'report', 'Committed before the dispatch.');
  insert.run(2, 'dispatch:fixture', 'operator', 'seat-b', 'task', 'Do the work.');
  const run = f.start(null, false, false, false, ['--after-message', 'dispatch:fixture']);
  const early = await Promise.race([f.ready(1).then(() => null), run.ended]);
  assert.equal(early, null, 'the subscription ended before it started: ' + JSON.stringify(early));
  const body = 'Completion request with its complete summary.\n' + 'evidence '.repeat(2000);
  f.db.prepare('INSERT INTO messages(id,sender,recipient,kind,body) VALUES(?,?,?,?,?)')
    .run('request', 'seat-b', 'operator', 'completion-request', body);
  f.commit();
  const ended = await run.ended;
  assert.equal(ended.code, 0, ended.error);
  const notice = JSON.parse(ended.out);
  assert.equal(notice.native, null);
  assert.deepEqual(notice.messages.map(row => row.id), ['request']);
  assert.equal(notice.messages[0].body, body);
  assert.ok(notice.content.includes(body));
  assert.equal(notice.through, 3);
  assert.match(notice.rearm, /--after 3\b/);
});

test('--after-message names a recorded message', async t => {
  const f = await fixture(t);
  const run = f.start(null, false, false, false, ['--after-message', 'dispatch:absent']);
  const ended = await run.ended;
  assert.equal(ended.code, 1);
  assert.match(ended.error, /dispatch:absent is not recorded/);
  assert.equal(existsSync(join(f.dir, 'calls')), false);
});

test('--from limits a subscription to the named senders', async t => {
  const f = await fixture(t);
  const run = f.start('claude-on-mac', true, false, false, ['--from', 'engineer', '--from', 'reviewer']);
  await f.ready(1);
  const insert = f.db.prepare('INSERT INTO messages(id,sender,recipient,kind,body) VALUES(?,?,?,?,?)');
  insert.run('other-ensemble', 'client-seat', 'operator', 'report', 'For the other root.');
  f.commit();
  insert.run('mine', 'engineer', 'operator', 'report', 'For this root.');
  f.commit();
  const ended = await run.ended;
  assert.equal(ended.code, 0, ended.error);
  const notice = JSON.parse(ended.out);
  assert.deepEqual(notice.messages.map(row => row.id), ['mine']);
  assert.equal(notice.through, 2);
  assert.match(notice.rearm, /--after 2\b/);
});

test('--new and --after together are refused before a subscription starts', async t => {
  const f = await fixture(t);
  const run = f.start('claude-on-mac', true, false, false, ['--after', '3']);
  const ended = await run.ended;
  assert.equal(ended.code, 1);
  assert.match(ended.error, /pass one of them/);
  assert.equal(existsSync(join(f.dir, 'calls')), false);
});

test('the SSH adapter passes each --ssh-option to ssh and forwards the other arguments', async t => {
  const f = await fixture(t);
  f.db.exec("INSERT INTO messages VALUES(1,'retained','worker','operator','report','Retained failure report')");
  const run = f.start('claude-on-mac', false, true, false,
    ['--ssh-option', 'ServerAliveInterval=30', '--after', '0', '--ssh-option', 'ServerAliveCountMax=3']);
  const ended = await run.ended;
  assert.equal(ended.code, 0, ended.error);
  assert.equal(JSON.parse(ended.out).through, 1);
  assert.equal(readFileSync(join(f.dir, 'ssh-options'), 'utf8'), 'ServerAliveInterval=30\nServerAliveCountMax=3\n');
});
