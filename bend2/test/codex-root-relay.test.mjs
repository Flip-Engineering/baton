import { test } from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createHash } from 'node:crypto';
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { spawn, spawnSync } from 'node:child_process';

const RELAY = resolve(new URL('../scripts/codex-root-relay.mjs', import.meta.url).pathname);

function scratch(t) {
  const directory = mkdtempSync(join(tmpdir(), 'codex-root-relay-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  return directory;
}

function executable(path, source) {
  writeFileSync(path, source);
  chmodSync(path, 0o755);
  return path;
}

function rootThreadLockIsBusy(path) {
  const lockProgram = process.platform === 'darwin' ? 'lockf' : 'flock';
  const lockArgs = process.platform === 'darwin'
    ? ['-k', '-t', '0', path, process.execPath, '-e', 'process.exit(0)']
    : ['--exclusive', '--nonblock', path, process.execPath, '-e', 'process.exit(0)'];
  return spawnSync(lockProgram, lockArgs, { encoding: 'utf8' }).status !== 0;
}

function fakeSsh(path) {
  return executable(path, `#!${process.execPath}
const readline = require('node:readline');
const fs = require('node:fs');
const args = process.argv.slice(2);
fs.writeFileSync(process.env.ROOT_RELAY_SSH_LOG, JSON.stringify(args));
const host = args[1];
if (process.env.ROOT_RELAY_SSH_HOSTS_LOG) fs.appendFileSync(process.env.ROOT_RELAY_SSH_HOSTS_LOG, host + '\\n');
if (process.env.ROOT_RELAY_SSH_FAIL_FILE && fs.existsSync(process.env.ROOT_RELAY_SSH_FAIL_FILE)
    && fs.readFileSync(process.env.ROOT_RELAY_SSH_FAIL_FILE, 'utf8').split('\\n').includes(host)) {
  process.stderr.write('ssh: connect to host ' + host + ' port 22: Network is unreachable\\n');
  process.exit(255);
}
if (process.env.ROOT_RELAY_REFUSE_READ) process.on('SIGTERM', () => setTimeout(() => process.exit(0), 300));
if (process.env.ROOT_RELAY_APP_DIR) fs.appendFileSync(process.env.ROOT_RELAY_APP_DIR + '/ssh-launches', 'x');
const launches = process.env.ROOT_RELAY_APP_DIR ? fs.readFileSync(process.env.ROOT_RELAY_APP_DIR + '/ssh-launches', 'utf8').length : 1;
let call;
const line = readline.createInterface({ input: process.stdin });
line.on('line', value => {
  const request = JSON.parse(value);
  if (request.id === 'conductor-channel-ready') {
    process.stdout.write(JSON.stringify({ jsonrpc:'2.0', method:'notifications/claude/channel', params:{
      content: "Message (completion-request) from lead [id: request-1]:\\nFull body\\nReview the work against lead's assignment.",
      meta: { recipient:'operator', messageIds:'[\\"request-1\\"]', ...(process.env.ROOT_RELAY_META_THREAD ? { thread: process.env.ROOT_RELAY_META_THREAD } : {}) }
    } }) + '\\n');
    if (process.env.ROOT_RELAY_SSH_DROP_AFTER_HUNG_PROXY && launches === 1) {
      const deadline = Date.now() + 5000;
      const wait = setInterval(() => {
        if (fs.existsSync(process.env.ROOT_RELAY_APP_DIR + '/hung-proxy') || Date.now() >= deadline) {
          clearInterval(wait);
          process.exit(255);
        }
      }, 10);
    }
    if (process.env.ROOT_RELAY_SECOND_THREAD) setTimeout(() => process.stdout.write(JSON.stringify({
      jsonrpc:'2.0', method:'notifications/claude/channel', params:{
        content:'Message (report) from lead [id: request-2]:\\nSecond body',
        meta:{ recipient:'operator', messageIds:'[\\"request-2\\"]', thread: process.env.ROOT_RELAY_SECOND_THREAD }
      }
    }) + '\\n'), 1500);
    if (process.env.ROOT_RELAY_REFUSE_READ) process.stdout.write(JSON.stringify({
      jsonrpc:'2.0', method:'notifications/claude/channel', params:{
        content:'Second notice', meta:{ recipient:'operator', messageIds:'[\\"request-2\\"]' }
      }
    }) + '\\n');
  } else if (request.method === 'initialize') {
    process.stdout.write(JSON.stringify({ jsonrpc:'2.0', id:request.id, result:{ protocolVersion:'2024-11-05', capabilities:{ tools:{} }, serverInfo:{ name:'fake-conductor', version:'1' } } }) + '\\n');
  } else if (request.method === 'tools/list') {
    process.stdout.write(JSON.stringify({ jsonrpc:'2.0', id:request.id, result:{ tools:[] } }) + '\\n');
    // The first connection ends after discovery, as when the network drops.
    if (process.env.ROOT_RELAY_SSH_DROP && launches === 1) setTimeout(() => process.exit(255), 100);
    else process.stdout.write(JSON.stringify({ jsonrpc:'2.0', id:'conductor-channel-ready', method:'ping', params:{} }) + '\\n');
  } else if (request.method === 'tools/call') {
    fs.appendFileSync(process.env.ROOT_RELAY_READ_LOG, JSON.stringify({ name:request.params.name, ...request.params.arguments }) + '\\n');
    if (process.env.ROOT_RELAY_REFUSE_READ) {
      process.stdout.write(JSON.stringify({ jsonrpc:'2.0', id:request.id,
        result:{ isError:true, content:[{type:'text',text:'Refused fixture read'}] } }) + '\\n');
      return;
    }
    if (process.env.ROOT_RELAY_REBIND_ON_READ && request.params.arguments.thread === 'thread-1') {
      // The record changes while this read is pending: the conductor names the
      // new conversation and refuses the read for the previous one.
      process.stdout.write(JSON.stringify({ jsonrpc:'2.0', method:'notifications/claude/channel', params:{
        content:'Message (report) from lead [id: request-2]:\\nSecond body',
        meta:{ recipient:'operator', messageIds:'[\\"request-2\\"]', thread:'thread-2' } } }) + '\\n');
      process.stdout.write(JSON.stringify({ jsonrpc:'2.0', id:request.id,
        result:{ isError:true, content:[{type:'text',text:'Error: Codex read evidence does not match the complete root notice'}] } }) + '\\n');
      return;
    }
    call = request.id;
    const { thread, turn, item } = request.params.arguments;
    process.stdout.write(JSON.stringify({ jsonrpc:'2.0', id:'client:1', method:'baton/rootThreadItem', params:{ thread, turn, item } }) + '\\n');
    // The first connection ends while the relay reads the item, as when the network drops.
    if (process.env.ROOT_RELAY_SSH_DROP_ITEM && launches === 1) setTimeout(() => process.exit(255), 50);
  } else if (request.id === 'client:1') {
    fs.appendFileSync(process.env.ROOT_RELAY_ITEM_LOG, JSON.stringify(request) + '\\n');
    process.stdout.write(JSON.stringify({ jsonrpc:'2.0', id:call, result:{ content:[{ type:'text', text:'read request-1' }] } }) + '\\n');
  }
});
`);
}

const NOTICE = "Message (completion-request) from lead [id: request-1]:\nFull body\nReview the work against lead's assignment.";

// A fake Codex CLI. 'queue' records the message. 'app-server proxy' answers the
// app-server protocol from a state directory. ROOT_RELAY_APP_MODE selects when
// the queued message appears as a user message: 'consume' after two history
// reads, 'never' not at all, 'slow-accepted' keeps it in the queue for
// eighteen reads, 'slow-dispatched' keeps its turn active for eight reads,
// 'owner-waits' hides a queued item from its owner,
// 'first-never' not at all for thread-1, 'loads-late' lists the thread as loaded from the
// fourth request on, 'no-upgrade' closes without answering the Upgrade request
// (what the proxy does for a non-WebSocket byte stream), 'drop-once' ends the first proxy that is asked for history
// after the queue without replying, and 'drop-scan-once' ends the first proxy that is asked
// for history before the queue. ROOT_RELAY_HISTORY_TURNS adds that many older turns
// ('turn-archive-N', oldest last) and 'old-copy' mode places a copy of the current
// notice in the oldest archive turn. Full history reads are paged: a cursor is the
// offset into the newest-first turn list, and each served page is logged to
// 'history-pages-<thread>' with its oldest returned turn. History starts with an
// earlier notice that has a different message ID.
function fakeCodex(path) {
  return executable(path, `#!${process.execPath}
const fs = require('node:fs');
const readline = require('node:readline');
const args = process.argv.slice(2);
const dir = process.env.ROOT_RELAY_APP_DIR;
const mode = process.env.ROOT_RELAY_APP_MODE || 'consume';
const notice = ${JSON.stringify(NOTICE)};
if (args[0] === 'queue') {
  fs.writeFileSync(process.env.ROOT_RELAY_CODEX_LOG, JSON.stringify(args));
  fs.appendFileSync(dir + '/queues.jsonl', JSON.stringify(args) + '\\n');
  const queuedThread = args[args.indexOf('--thread') + 1];
  fs.writeFileSync(dir + '/queued-' + queuedThread, args[args.indexOf('--message') + 1]);
  // Each queued copy appears as its own turn two history reads after it was queued.
  const readsNow = fs.existsSync(dir + '/history-reads-' + queuedThread) ? fs.readFileSync(dir + '/history-reads-' + queuedThread, 'utf8').length : 0;
  fs.appendFileSync(dir + '/queue-marks-' + queuedThread, readsNow + '\\n');
  process.exit(0);
}
if (args[0] !== 'app-server' || args[1] !== 'proxy') process.exit(64);
fs.appendFileSync(dir + '/proxy-launches', 'x');
const crypto = require('node:crypto');
const user = (id, text) => ({ type: 'userMessage', id, content: [{ type: 'text', text }] });
// The proxy copies bytes between its streams and the app-server socket, which
// answers an HTTP Upgrade request with status 101 and then speaks WebSocket
// frames. Frames from the client must be masked; frames to it are not.
function frame(opcode, payload, fin = true) {
  const first = (fin ? 0x80 : 0) | opcode;
  const head = payload.length < 126 ? Buffer.from([first, payload.length])
    : Buffer.from([first, 126, payload.length >> 8, payload.length & 255]);
  process.stdout.write(Buffer.concat([head, payload]));
}
// Replies longer than 40 bytes are split into a text frame and a continuation.
function send(id, result) {
  const body = Buffer.from(JSON.stringify({ id, result }));
  if (body.length > 40) { frame(1, body.subarray(0, 20), false); frame(0, body.subarray(20)); }
  else frame(1, body);
}
let buffer = Buffer.alloc(0);
let upgraded = false;
let afterPong = null;
function handle(request) {
  if (request.jsonrpc !== undefined) process.exit(65);
  if (request.id === undefined) return;
  if (request.method === 'initialize') {
    // The client must answer a ping before this reply is sent.
    afterPong = () => send(request.id, { userAgent: 'fake' });
    frame(9, Buffer.from('ping'));
  } else if (request.method === 'thread/loaded/list') {
    fs.appendFileSync(dir + '/loaded-calls', 'x');
    if (mode === 'hang-first-loaded' && !fs.existsSync(dir + '/hung-proxy')) {
      fs.writeFileSync(dir + '/hung-proxy', 'x');
      return;
    }
    const calls = fs.readFileSync(dir + '/loaded-calls', 'utf8').length;
    send(request.id, { data: mode === 'loads-late' && calls < 4 ? [] : ['thread-1', 'thread-2'] });
  } else if (request.method === 'thread/queue/list') {
    const thread = request.params.threadId;
    const queued = fs.existsSync(dir + '/queued-' + thread) ? fs.readFileSync(dir + '/queued-' + thread, 'utf8') : null;
    const data = queued === null || mode === 'slow-dispatched' ? [] : [
      { id: 'submission-1', input: [{ type: 'text', text: queued }] },
    ];
    send(request.id, { data, nextCursor: null });
  } else if (request.method === 'thread/read') {
    const active = mode === 'slow-dispatched' && fs.existsSync(dir + '/queued-' + request.params.threadId);
    send(request.id, { thread: { status: active ? { type: 'active', activeFlags: [] } : { type: 'idle' } } });
  } else if (request.method === 'thread/turns/list') {
    const thread = request.params.threadId;
    const queued = fs.existsSync(dir + '/queued-' + thread) ? fs.readFileSync(dir + '/queued-' + thread, 'utf8') : null;
    if (mode === 'drop-once' && queued !== null && request.params.itemsView === 'full' && !fs.existsSync(dir + '/dropped')) {
      fs.writeFileSync(dir + '/dropped', 'x');
      process.exit(1);
    }
    if (mode === 'drop-scan-once' && queued === null && request.params.itemsView === 'full' && !fs.existsSync(dir + '/scan-dropped')) {
      fs.writeFileSync(dir + '/scan-dropped', 'x');
      process.exit(1);
    }
    const turns = [];
    const ownerReleased = mode !== 'owner-waits';
    if (request.params.itemsView === 'full' && (queued !== null || mode === 'preexisting' || mode === 'old-copy')) {
      const reads = fs.existsSync(dir + '/history-reads-' + thread) ? fs.readFileSync(dir + '/history-reads-' + thread, 'utf8').length : 0;
      fs.appendFileSync(dir + '/history-reads-' + thread, 'x');
      const marks = queued === null ? [] : fs.readFileSync(dir + '/queue-marks-' + thread, 'utf8').trim().split('\\n').map(Number);
      if (mode === 'preexisting') turns.push({ id: 'turn-existing', status: 'completed', items: [user('item-existing', 'queued: ' + notice)] });
      else if (ownerReleased && mode !== 'never' && mode !== 'old-copy' && !(mode === 'first-never' && thread === 'thread-1')) {
        const delay = mode === 'slow-accepted' ? 18 : mode === 'slow-dispatched' ? 8 : 2;
        marks.forEach((mark, index) => {
          if (reads >= mark + delay) turns.unshift({ id: 'turn-' + (index + 1), status: 'completed', items: [
            { type: 'agentMessage', id: 'item-a' + (index + 1), text: 'working' }, user('item-' + (index + 1), 'queued: ' + queued)] });
        });
      }
    }
    const earlier = { id: 'turn-0', status: 'completed', items: [user('item-0', notice.replace('request-1', 'older-request'))] };
    const all = [...turns, earlier];
    const archives = Number(process.env.ROOT_RELAY_HISTORY_TURNS || 0);
    for (let i = 1; i <= archives; i++) {
      all.push({ id: 'turn-archive-' + i, status: 'completed', items: [
        user('item-archive-' + i, mode === 'old-copy' && i === archives ? 'queued: ' + notice : 'archived ' + i)] });
    }
    const limit = request.params.limit || 100;
    const offset = request.params.cursor ? Number(request.params.cursor) : 0;
    const page = all.slice(offset, offset + limit);
    if (request.params.itemsView === 'full') {
      fs.appendFileSync(dir + '/history-pages-' + thread,
        JSON.stringify({ oldest: page.length ? page[page.length - 1].id : null }) + '\\n');
    }
    send(request.id, { data: page, nextCursor: offset + limit < all.length ? String(offset + limit) : null });
  } else send(request.id, {});
}
function clientFrames() {
  for (;;) {
    if (buffer.length < 2) return;
    if ((buffer[1] & 0x80) === 0) process.exit(66);
    let length = buffer[1] & 0x7f;
    let offset = 2;
    if (length === 126) { if (buffer.length < 4) return; length = buffer.readUInt16BE(2); offset = 4; }
    else if (length === 127) process.exit(67);
    if (buffer.length < offset + 4 + length) return;
    const mask = buffer.subarray(offset, offset + 4);
    const payload = Buffer.from(buffer.subarray(offset + 4, offset + 4 + length));
    for (let i = 0; i < payload.length; i++) payload[i] ^= mask[i % 4];
    const opcode = buffer[0] & 0x0f;
    if ((buffer[0] & 0x80) === 0 || opcode === 0) process.exit(68);
    buffer = buffer.subarray(offset + 4 + length);
    if (opcode === 1) handle(JSON.parse(payload.toString('utf8')));
    else if (opcode === 10 && afterPong) { const reply = afterPong; afterPong = null; reply(); }
    else if (opcode === 8) process.exit(0);
  }
}
process.stdin.on('data', chunk => {
  buffer = Buffer.concat([buffer, chunk]);
  if (!upgraded) {
    const end = buffer.indexOf('\\r\\n\\r\\n');
    if (end === -1) return;
    const head = buffer.subarray(0, end).toString('latin1');
    buffer = buffer.subarray(end + 4);
    const key = /^Sec-WebSocket-Key: (.+)$/mi.exec(head);
    // A byte stream that is not an Upgrade request gets no reply, as from the real app-server.
    if (!/^GET [^ ]+ HTTP[/]1[.]1/.test(head) || !/^Upgrade: websocket$/mi.test(head) || !key || mode === 'no-upgrade') process.exit(0);
    const accept = crypto.createHash('sha1').update(key[1] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
    process.stdout.write('HTTP/1.1 101 Switching Protocols\\r\\nUpgrade: websocket\\r\\nConnection: Upgrade\\r\\nSec-WebSocket-Accept: ' + accept + '\\r\\n\\r\\n');
    upgraded = true;
  }
  clientFrames();
});
process.stdin.on('end', () => process.exit(0));
`);
}

test('the Codex root relay records the read after the root thread returns the notice', async (t) => {
  const directory = scratch(t);
  const ssh = fakeSsh(join(directory, 'ssh'));
  const codex = fakeCodex(join(directory, 'codex'));
  const sshLog = join(directory, 'ssh.json');
  const queueLog = join(directory, 'queue.json');
  const readLog = join(directory, 'read.jsonl');
  const child = spawn(process.execPath, [RELAY, '--ssh', 'database-host', '--database', '/scratch/orchestra.db',
    '--coordinator', '/scratch/bin/baton', '--conductor', '/scratch/lib/mcp-conductor.mjs',
    '--session', 'operator', '--thread', 'thread-1', '--codex', codex], {
    env: { ...process.env, PATH: `${directory}:${process.env.PATH}`, ROOT_RELAY_SSH_LOG: sshLog,
      ROOT_RELAY_CODEX_LOG: queueLog, ROOT_RELAY_READ_LOG: readLog,
      ROOT_RELAY_APP_DIR: directory, ROOT_RELAY_ITEM_LOG: join(directory, 'item.jsonl') },
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  t.after(() => { if (child.exitCode === null && child.signalCode === null) child.kill('SIGTERM'); });
  let output = '';
  let diagnostic = '';
  const responses = new Map();
  child.stdout.on('data', chunk => {
    output += chunk;
    let newline;
    while ((newline = output.indexOf('\n')) !== -1) {
      const row = output.slice(0, newline);
      output = output.slice(newline + 1);
      const message = JSON.parse(row);
      if (message.id !== undefined) responses.set(message.id, message);
    }
  });
  child.stderr.on('data', chunk => { diagnostic += chunk; });
  const send = message => child.stdin.write(JSON.stringify({ jsonrpc:'2.0', ...message }) + '\n');
  const response = async (id) => {
    while (!responses.has(id)) await once(child.stdout, 'data');
    return responses.get(id);
  };

  send({ id:1, method:'initialize', params:{ protocolVersion:'2024-11-05', capabilities:{}, clientInfo:{ name:'fixture', version:'1' } } });
  const initialized = await response(1);
  assert.equal(initialized.result.serverInfo.name, 'baton-codex-root-relay');
  send({ method:'notifications/initialized' });
  send({ id:2, method:'tools/list', params:{} });
  assert.deepEqual((await response(2)).result.tools, []);

  const accepted = new Promise(resolveAccepted => {
    const check = () => {
      if (diagnostic.includes('codexRootMessageReceived')) resolveAccepted();
    };
    child.stderr.on('data', check);
    check();
  });
  await accepted;
  child.stdin.end();
  const [code, signal] = await once(child, 'exit');
  assert.equal(code, 0, `${signal || ''} ${diagnostic}`);
  const queued = JSON.parse(readFileSync(queueLog, 'utf8'));
  assert.deepEqual(queued.slice(0, 3), ['queue', '--thread', 'thread-1']);
  assert.ok(queued.at(-1).includes('Full body'));
  assert.ok(queued.at(-1).includes("Review the work against lead's assignment."));
  const reads = readFileSync(readLog, 'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(reads.length, 1);
  assert.equal(reads[0].name, 'baton2_root_delivery');
  assert.equal(reads[0].id, 'request-1');
  assert.equal(reads[0].thread, 'thread-1');
  assert.equal(reads[0].turn, 'turn-1');
  assert.equal(reads[0].item, 'item-1');
  assert.ok(reads[0].content.includes('Full body'));
  assert.ok(reads[0].content.includes('Review the work against lead\'s assignment.'));
  const item = JSON.parse(readFileSync(join(directory, 'item.jsonl'), 'utf8').trim());
  assert.deepEqual({ thread: item.result.thread, turn: item.result.turn, item: item.result.item, type: item.result.type },
    { thread: 'thread-1', turn: 'turn-1', item: 'item-1', type: 'userMessage' });
  assert.ok(item.result.text.includes('Full body'));
  const remoteArgs = JSON.parse(readFileSync(sshLog, 'utf8'));
  assert.deepEqual(remoteArgs.slice(0, 2), ['-T', 'database-host']);
  assert.ok(remoteArgs[2].includes("'--root-harness' 'codex' '--thread' 'thread-1'"));
});

test('a retry reuses an exact notice already returned by the root thread', async (t) => {
  const run = await runRelay(t, 'preexisting');
  await until(run, 'codexRootMessageReceived');
  assert.equal(existsSync(join(run.directory, 'queue.json')), false, 'The retry queued a duplicate notice.');
  assert.match(run.diagnostic, /"reused":true/);
  assert.equal(readFileSync(run.readLog, 'utf8').trim().split('\n').length, 1);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('concurrent contexts queue one notice and reuse its returned item', async (t) => {
  const directory = scratch(t);
  const first = await runRelay(t, 'consume', { directory });
  const second = await runRelay(t, 'consume', { directory });
  await Promise.all([until(first, 'codexRootMessageReceived'), until(second, 'codexRootMessageReceived')]);
  const queues = readFileSync(join(directory, 'queues.jsonl'), 'utf8').trim().split('\n');
  assert.equal(queues.length, 1, 'Concurrent relay contexts queued the notice more than once.');
  const reads = readFileSync(first.readLog, 'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(reads.length, 2, 'Each context must complete its normal receipt callback.');
  assert.ok(first.diagnostic.includes('"reused":true') || second.diagnostic.includes('"reused":true')
    || first.diagnostic.includes('"alreadyQueued":true') || second.diagnostic.includes('"alreadyQueued":true'),
    `Neither context reported reusing the queued notice. first=${first.diagnostic} second=${second.diagnostic}`);
  for (const run of [first, second]) {
    run.child.stdin.end();
    const [code] = await run.closed;
    assert.equal(code, 0, run.diagnostic);
  }
});

test('a waiting context reuses the queued item while its owner waits without the lock', async (t) => {
  const directory = scratch(t);
  const owner = await runRelay(t, 'owner-waits', { directory });
  await until(owner, 'codexRootMessageQueued');
  // The owner's wait for the returned message runs outside the thread lock, so
  // another context can scan and record the read while the owner keeps waiting.
  const lockPath = join(directory, 'codex-home', 'root-channel-delivery-locks',
    createHash('sha256').update('thread-1').digest('hex') + '.lock');
  await new Promise(resolve => setTimeout(resolve, 300));
  assert.equal(rootThreadLockIsBusy(lockPath), false, 'The waiting owner must not hold the thread lock.');
  const waiter = await runRelay(t, 'consume', { directory });
  await until(waiter, 'codexRootMessageReceived');
  assert.equal(readFileSync(join(directory, 'queues.jsonl'), 'utf8').trim().split('\n').length, 1,
    `A second context queued while the owner was active. owner=${owner.diagnostic} waiter=${waiter.diagnostic}`);
  assert.match(waiter.diagnostic, /"reused":true|"alreadyQueued":true/);
  assert.equal(readFileSync(waiter.readLog, 'utf8').trim().split('\n').length, 1);
  waiter.child.stdin.end();
  const [waiterCode] = await waiter.closed;
  assert.equal(waiterCode, 0, waiter.diagnostic);

  owner.child.stdin.end();
  const [ownerCode] = await owner.closed;
  assert.equal(ownerCode, 0, owner.diagnostic);
  assert.match(owner.diagnostic, /codexRootMessageUnread/);
});

async function runRelay(t, mode, { env = {}, args = ['--thread', 'thread-1'], directory = null, hosts = ['database-host'] } = {}) {
  directory ||= scratch(t);
  const ssh = join(directory, 'ssh');
  const codex = join(directory, 'codex');
  if (!existsSync(ssh)) fakeSsh(ssh);
  if (!existsSync(codex)) fakeCodex(codex);
  const readLog = join(directory, 'read.jsonl');
  const child = spawn(process.execPath, [RELAY, ...hosts.flatMap(host => ['--ssh', host]),
    '--database', '/scratch/orchestra.db',
    '--coordinator', '/scratch/bin/baton', '--conductor', '/scratch/lib/mcp-conductor.mjs',
    '--session', 'operator', ...args, '--codex', codex], {
    env: { ...process.env, ...env, CODEX_HOME: join(directory, 'codex-home'), PATH: `${directory}:${process.env.PATH}`, ROOT_RELAY_SSH_LOG: join(directory, 'ssh.json'),
      ROOT_RELAY_CODEX_LOG: join(directory, 'queue.json'), ROOT_RELAY_READ_LOG: readLog,
      ROOT_RELAY_APP_DIR: directory, ROOT_RELAY_APP_MODE: mode,
      ...(mode === 'read-refused' ? { ROOT_RELAY_REFUSE_READ: '1' } : {}),
      ROOT_RELAY_ITEM_LOG: join(directory, 'item.jsonl') },
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  t.after(() => { if (child.exitCode === null && child.signalCode === null) child.kill('SIGTERM'); });
  const run = { directory, child, readLog, diagnostic: '', closed: once(child, 'close') };
  child.stdout.resume();
  child.stderr.on('data', chunk => { run.diagnostic += chunk; });
  child.stdin.write([
    { jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2024-11-05', capabilities: {},
      clientInfo: { name: 'fixture', version: '1' } } },
    { jsonrpc: '2.0', method: 'notifications/initialized' },
  ].map(JSON.stringify).join('\n') + '\n');
  return run;
}

async function until(run, text) {
  const deadline = Date.now() + 30000;
  while (!run.diagnostic.includes(text)) {
    if (Date.now() > deadline) assert.fail(`timed out waiting for ${text}: ${run.diagnostic}`);
    await Promise.race([once(run.child.stderr, 'data').catch(() => {}), run.closed.then(() => {}), new Promise(resolve => setTimeout(resolve, 250))]);
    if (run.child.exitCode !== null && !run.diagnostic.includes(text)) assert.fail(`closed before ${text}: ${run.diagnostic}`);
  }
}

test('a queued notice that the root thread has not returned stays unread', async (t) => {
  const run = await runRelay(t, 'never');
  await until(run, 'codexRootMessageQueued');
  await new Promise(resolve => setTimeout(resolve, 3500));
  assert.ok(existsSync(join(run.directory, 'queue.json')), 'The notice was not queued.');
  assert.ok(readFileSync(join(run.directory, 'history-reads-thread-1'), 'utf8').length >= 3, 'The thread history was not read repeatedly.');
  assert.equal(existsSync(run.readLog), false, 'A read was recorded from queue acceptance alone.');
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
  assert.equal(existsSync(run.readLog), false);
  assert.match(run.diagnostic, /codexRootMessageUnread/);
});

test('an admitted notice with delayed history is submitted once', async (t) => {
  const run = await runRelay(t, 'slow-dispatched');
  await until(run, 'codexRootMessageReceived');
  const queues = readFileSync(join(run.directory, 'queues.jsonl'), 'utf8').trim().split('\n');
  assert.equal(queues.length, 1);
  const reads = readFileSync(run.readLog, 'utf8').trim().split('\n');
  assert.equal(reads.length, 1);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('two waiting relays share one pending submission through delayed acceptance', async (t) => {
  const directory = scratch(t);
  const first = await runRelay(t, 'slow-accepted', { directory });
  await until(first, 'codexRootMessageQueued');
  const second = await runRelay(t, 'slow-accepted', { directory });
  await Promise.all([until(first, 'codexRootMessageReceived'), until(second, 'codexRootMessageReceived')]);
  const queues = readFileSync(join(directory, 'queues.jsonl'), 'utf8').trim().split('\n');
  assert.equal(queues.length, 1);
  const reads = readFileSync(first.readLog, 'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(reads.length, 2);
  assert.equal(reads[0].item, reads[1].item);
  for (const run of [first, second]) {
    run.child.stdin.end();
    const [code] = await run.closed;
    assert.equal(code, 0, run.diagnostic);
  }
});

test('a missing provider submission on an idle thread is queued again and read', async (t) => {
  const directory = scratch(t);
  // A previous relay accepted the notice through `codex queue` and recorded
  // the queue, but the app-server restarted before the input appeared in the
  // thread history: the queued file is gone while the record survives.
  const stateDirectory = join(directory, 'codex-home', 'root-channel-delivery-locks');
  mkdirSync(stateDirectory, { recursive: true });
  writeFileSync(join(stateDirectory,
    createHash('sha256').update('/scratch/orchestra.db\nthread-1').digest('hex') + '.json'),
    JSON.stringify({ lastReadTurn: null, queued: { id: 'request-1', content: NOTICE } }));
  const run = await runRelay(t, 'consume', { directory });
  await until(run, 'codexRootMessageQueued');
  // The queue is empty and the thread is idle, so the relay can recover the
  // accepted notice whose item never appeared.
  await until(run, 'codexRootMessageReceived');
  assert.ok(existsSync(join(directory, 'queue.json')), 'The lost queue was not queued again.');
  assert.ok(existsSync(join(directory, 'queues.jsonl')), 'The lost queue was not queued again.');
  const reads = readFileSync(run.readLog, 'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(reads.length, 1);
  assert.equal(reads[0].id, 'request-1');
  assert.equal(reads[0].thread, 'thread-1');
  assert.ok(reads[0].content.includes('Full body'));
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('a refused thread read stops later queued notices before closing SSH', async (t) => {
  const run = await runRelay(t, 'read-refused');
  const [code] = await run.closed;
  assert.equal(code, 1, run.diagnostic);
  assert.match(run.diagnostic, /read was not recorded/);
  assert.equal((run.diagnostic.match(/codexRootMessageQueued/g) || []).length, 1, run.diagnostic);
  assert.ok(JSON.parse(readFileSync(join(run.directory, 'queue.json'), 'utf8')).at(-1).includes('request-1'));
  assert.equal(readFileSync(run.readLog, 'utf8').trim().split('\n').length, 1);
});

test('a lost app-server session during the locked scan releases the lock and retries the unread message', async (t) => {
  const directory = scratch(t);
  const owner = await runRelay(t, 'drop-scan-once', { directory });
  await until(owner, 'codexAppServerScanInterrupted');
  // The interrupted delivery released the thread lock, so a second context can
  // complete the scan and queue while the first delivery retries.
  const waiter = await runRelay(t, 'consume', { directory });
  await Promise.all([until(owner, 'codexRootMessageReceived'), until(waiter, 'codexRootMessageReceived')]);
  assert.equal(readFileSync(join(directory, 'queues.jsonl'), 'utf8').trim().split('\n').length, 1,
    `The notice was queued twice. owner=${owner.diagnostic} waiter=${waiter.diagnostic}`);
  assert.equal(readFileSync(owner.readLog, 'utf8').trim().split('\n').length, 2);
  for (const run of [owner, waiter]) {
    run.child.stdin.end();
    const [code] = await run.closed;
    assert.equal(code, 0, run.diagnostic);
  }
});

test('the leftover-message scan stops at the turn of the last recorded read', async (t) => {
  const directory = scratch(t);
  const stateDirectory = join(directory, 'codex-home', 'root-channel-delivery-locks');
  mkdirSync(stateDirectory, { recursive: true });
  const statePath = join(stateDirectory,
    createHash('sha256').update('/scratch/orchestra.db\nthread-1').digest('hex') + '.json');
  writeFileSync(statePath, JSON.stringify({ lastReadTurn: 'turn-0', queued: null }));
  const run = await runRelay(t, 'old-copy', { directory, env: { ROOT_RELAY_HISTORY_TURNS: '30' } });
  await until(run, 'codexRootMessageQueued');
  await new Promise(resolve => setTimeout(resolve, 2500));
  // The only copy of the notice sits in the oldest archive turn, older than the
  // recorded read, so the scan stops at turn-0 and the relay queues again.
  assert.ok(existsSync(join(directory, 'queue.json')), 'The notice was not queued.');
  const pages = readFileSync(join(directory, 'history-pages-thread-1'), 'utf8').trim().split('\n').map(JSON.parse);
  assert.ok(pages.length >= 3, 'The thread history was not polled.');
  // A page fetch is eight turns wide, so the page holding turn-0 also holds the
  // seven archive turns after it; the bound is proven by no later page fetch.
  for (const page of pages) {
    assert.ok(page.oldest === 'turn-0' || page.oldest === 'turn-archive-7',
      `The scan read past the recorded read turn: ${JSON.stringify(pages)}`);
  }
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
  assert.match(run.diagnostic, /codexRootMessageUnread/);
});

test('a leftover copy newer than the recorded read turn is reused without queueing', async (t) => {
  const directory = scratch(t);
  const stateDirectory = join(directory, 'codex-home', 'root-channel-delivery-locks');
  mkdirSync(stateDirectory, { recursive: true });
  const statePath = join(stateDirectory,
    createHash('sha256').update('/scratch/orchestra.db\nthread-1').digest('hex') + '.json');
  writeFileSync(statePath, JSON.stringify({ lastReadTurn: 'turn-0', queued: null }));
  const run = await runRelay(t, 'preexisting', { directory, env: { ROOT_RELAY_HISTORY_TURNS: '30' } });
  await until(run, 'codexRootMessageReceived');
  assert.equal(existsSync(join(run.directory, 'queue.json')), false, 'The retry queued a duplicate notice.');
  assert.match(run.diagnostic, /"reused":true/);
  const reads = readFileSync(run.readLog, 'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(reads[0].turn, 'turn-existing');
  const state = JSON.parse(readFileSync(statePath, 'utf8'));
  assert.equal(state.lastReadTurn, 'turn-existing', 'The recorded read position did not advance.');
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('an unreachable first SSH host fails over to the next host at startup', async (t) => {
  const directory = scratch(t);
  const failFile = join(directory, 'failing-hosts');
  writeFileSync(failFile, 'lan-host\n');
  const hostsLog = join(directory, 'ssh-hosts');
  const run = await runRelay(t, 'consume', { directory,
    hosts: ['lan-host', 'tailscale-host'],
    env: { ROOT_RELAY_SSH_FAIL_FILE: failFile, ROOT_RELAY_SSH_HOSTS_LOG: hostsLog } });
  await until(run, 'codexRelayConductorUnreachable');
  await until(run, 'codexRootMessageReceived');
  assert.deepEqual(readFileSync(hostsLog, 'utf8').trim().split('\n'), ['lan-host', 'tailscale-host']);
  assert.match(run.diagnostic, /"host":"lan-host"/);
  assert.equal(readFileSync(run.readLog, 'utf8').trim().split('\n').length, 1);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('a lost connection is reopened on the next host when the first stays unreachable', async (t) => {
  const directory = scratch(t);
  const failFile = join(directory, 'failing-hosts');
  const hostsLog = join(directory, 'ssh-hosts');
  const run = await runRelay(t, 'consume', { directory,
    hosts: ['lan-host', 'tailscale-host'],
    env: { ROOT_RELAY_SSH_DROP: '1', ROOT_RELAY_SSH_FAIL_FILE: failFile, ROOT_RELAY_SSH_HOSTS_LOG: hostsLog } });
  await until(run, 'codexRelayConductorLost');
  writeFileSync(failFile, 'lan-host\n');
  await until(run, 'codexRelayConductorUnreachable');
  await until(run, 'codexRootMessageReceived');
  assert.deepEqual(readFileSync(hostsLog, 'utf8').trim().split('\n'), ['lan-host', 'lan-host', 'tailscale-host']);
  assert.equal(readFileSync(run.readLog, 'utf8').trim().split('\n').length, 1);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('a root thread that the app-server has not loaded yet receives its notice once loaded', async (t) => {
  const run = await runRelay(t, 'loads-late');
  await until(run, 'codexRootThreadNotLoaded');
  assert.equal(existsSync(join(run.directory, 'queue.json')), false, 'The notice was queued before the thread loaded.');
  await until(run, 'codexRootMessageReceived');
  assert.ok(existsSync(join(run.directory, 'queue.json')));
  assert.equal(readFileSync(run.readLog, 'utf8').trim().split('\n').length, 1);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('a lost app-server connection is reopened and the queued notice is still matched', async (t) => {
  const run = await runRelay(t, 'drop-once');
  await until(run, 'codexRootMessageReceived');
  assert.ok(readFileSync(join(run.directory, 'proxy-launches'), 'utf8').length >= 2, 'The proxy was not reopened.');
  assert.equal(readFileSync(join(run.directory, 'queue.json'), 'utf8').includes('request-1'), true);
  assert.equal(readFileSync(run.readLog, 'utf8').trim().split('\n').length, 1);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('a proxy that closes without upgrading is reported and nothing is queued', async (t) => {
  const run = await runRelay(t, 'no-upgrade');
  await until(run, 'codexAppServerUnavailable');
  assert.match(run.diagnostic, /closed before the WebSocket upgrade/);
  assert.equal(existsSync(join(run.directory, 'queue.json')), false);
  assert.equal(existsSync(run.readLog), false);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('a lost SSH conductor connection is opened again and the unread notice is delivered', async (t) => {
  const run = await runRelay(t, 'consume', { env: { ROOT_RELAY_SSH_DROP: '1' } });
  await until(run, 'codexRelayConductorLost');
  await until(run, 'codexRootMessageReceived');
  assert.equal(readFileSync(join(run.directory, 'ssh-launches'), 'utf8').length, 2);
  assert.equal(readFileSync(run.readLog, 'utf8').trim().split('\n').length, 1);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('the conversation named by CODEX_THREAD_ID is passed to the conductor and registration is requested on demand', async (t) => {
  const run = await runRelay(t, 'consume', { env: { CODEX_THREAD_ID: 'thread-1' }, args: ['--register'] });
  await until(run, 'codexRootMessageReceived');
  assert.match(run.diagnostic, /"threadSource":"environment"/);
  const remote = JSON.parse(readFileSync(join(run.directory, 'ssh.json'), 'utf8'))[2];
  assert.ok(remote.includes("'--root-harness' 'codex' '--thread' 'thread-1' '--register'"), remote);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('a relay with no named conversation leaves the conductor to use the recorded one', async (t) => {
  const run = await runRelay(t, 'consume', { env: { CODEX_THREAD_ID: '', ROOT_RELAY_META_THREAD: 'thread-1' }, args: [] });
  await until(run, 'codexRootMessageReceived');
  assert.match(run.diagnostic, /"threadSource":"recorded"/);
  const remote = JSON.parse(readFileSync(join(run.directory, 'ssh.json'), 'utf8'))[2];
  assert.equal(remote.includes('--thread'), false, remote);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('a notice for another root conversation replaces a delivery that waits on the previous one', async (t) => {
  const run = await runRelay(t, 'first-never', { args: [], env: { CODEX_THREAD_ID: '', ROOT_RELAY_META_THREAD: 'thread-1',
    ROOT_RELAY_SECOND_THREAD: 'thread-2' } });
  await until(run, 'codexRootMessageSuperseded');
  await until(run, 'codexRootMessageReceived');
  const reads = readFileSync(run.readLog, 'utf8').trim().split('\n').map(JSON.parse);
  assert.deepEqual(reads.map((read) => [read.id, read.thread]), [['request-2', 'thread-2']]);
  const queues = readFileSync(join(run.directory, 'queues.jsonl'), 'utf8').trim().split('\n').map(JSON.parse);
  assert.deepEqual(queues.map((args) => args[2]), ['thread-1', 'thread-2']);
  assert.ok(queues[1].at(-1).includes('Second body'));
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
  assert.doesNotMatch(run.diagnostic, /codex-root-relay: Error/);
});

test('a new conversation cancels an app-server request held by the superseded delivery', async (t) => {
  const run = await runRelay(t, 'hang-first-loaded', { args: [], env: { CODEX_THREAD_ID: '', ROOT_RELAY_META_THREAD: 'thread-1',
    ROOT_RELAY_SECOND_THREAD: 'thread-2' } });
  await until(run, 'codexRootMessageReceived');
  assert.equal(existsSync(join(run.directory, 'hung-proxy')), true,
    'The first app-server request must still be pending when the second notice arrives.');
  assert.match(run.diagnostic, /codexRootMessageSuperseded/);
  const reads = readFileSync(run.readLog, 'utf8').trim().split('\n').map(JSON.parse);
  assert.deepEqual(reads.map((read) => [read.id, read.thread]), [['request-2', 'thread-2']]);
  const queues = readFileSync(join(run.directory, 'queues.jsonl'), 'utf8').trim().split('\n').map(JSON.parse);
  assert.deepEqual(queues.map((args) => args[2]), ['thread-2']);
  assert.equal(readFileSync(join(run.directory, 'loaded-calls'), 'utf8').length, 2,
    'The second delivery must load its thread after the first request is cancelled.');
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('an SSH disconnect cancels a pending app-server request and reconnects the unread notice', async (t) => {
  const run = await runRelay(t, 'hang-first-loaded', { args: [], env: { CODEX_THREAD_ID: '', ROOT_RELAY_META_THREAD: 'thread-1',
    ROOT_RELAY_SSH_DROP_AFTER_HUNG_PROXY: '1' } });
  await until(run, 'codexRootMessageReceived');
  assert.equal(existsSync(join(run.directory, 'hung-proxy')), true);
  assert.match(run.diagnostic, /codexRelayConductorLost/);
  const reads = readFileSync(run.readLog, 'utf8').trim().split('\n').map(JSON.parse);
  assert.deepEqual(reads.map((read) => [read.id, read.thread]), [['request-1', 'thread-1']]);
  const queues = readFileSync(join(run.directory, 'queues.jsonl'), 'utf8').trim().split('\n').map(JSON.parse);
  assert.deepEqual(queues.map((args) => args[2]), ['thread-1']);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('a record change while the conductor verifies a read delivers the new conversation and keeps the relay', async (t) => {
  const run = await runRelay(t, 'consume', { args: [], env: { CODEX_THREAD_ID: '', ROOT_RELAY_META_THREAD: 'thread-1',
    ROOT_RELAY_REBIND_ON_READ: '1' } });
  await until(run, 'codexRootMessageSuperseded');
  await until(run, 'codexRootMessageReceived');
  const reads = readFileSync(run.readLog, 'utf8').trim().split('\n').map(JSON.parse);
  assert.deepEqual(reads.map((read) => [read.id, read.thread]), [['request-1', 'thread-1'], ['request-2', 'thread-2']]);
  assert.doesNotMatch(run.diagnostic, /read was not recorded/);
  assert.equal(run.child.exitCode, null, run.diagnostic);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('an SSH loss during the independent item read leaves the notice unread and reconnects', async (t) => {
  const run = await runRelay(t, 'consume', { env: { ROOT_RELAY_SSH_DROP_ITEM: '1' } });
  await until(run, 'codexRelayConductorLost');
  await until(run, 'codexRootMessageReceived');
  assert.equal(readFileSync(join(run.directory, 'ssh-launches'), 'utf8').length, 2);
  assert.doesNotMatch(run.diagnostic, /SSH conductor input is closed/);
  assert.doesNotMatch(run.diagnostic, /codex-root-relay: Error/);
  run.child.stdin.end();
  const [code] = await run.closed;
  assert.equal(code, 0, run.diagnostic);
});

test('a missing remote conductor preserves its SSH failure when the client closes', async (t) => {
  const directory = scratch(t);
  const missing = 'fixture remote conductor is missing';
  executable(join(directory, 'ssh'), `#!${process.execPath}
process.stderr.write(${JSON.stringify(missing + '\n')});
process.exit(127);
`);
  const child = spawn(process.execPath, [RELAY, '--ssh', 'database-host',
    '--database', '/scratch/orchestra.db', '--coordinator', '/scratch/bin/baton',
    '--conductor', '/scratch/missing/mcp-conductor.mjs', '--session', 'operator',
    '--thread', 'thread-1'], {
    env: { ...process.env, PATH: `${directory}:${process.env.PATH}` },
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  const closed = once(child, 'close');
  let diagnostic = '';
  let observed;
  const failed = new Promise(resolve => { observed = resolve; });
  child.stderr.on('data', chunk => {
    diagnostic += chunk;
    if (diagnostic.includes(missing)) observed();
  });
  child.stdout.resume();
  child.stdin.write([
    { jsonrpc: '2.0', id: 1, method: 'initialize', params: {
      protocolVersion: '2024-11-05', capabilities: {},
      clientInfo: { name: 'missing-conductor', version: '1' },
    } },
    { jsonrpc: '2.0', method: 'notifications/initialized' },
  ].map(JSON.stringify).join('\n') + '\n');
  await Promise.race([failed, closed]);
  child.stdin.end();
  const [code, signal] = await closed;
  assert.equal(code, 1, `${signal || ''} ${diagnostic}`);
  assert.match(diagnostic, /fixture remote conductor is missing/);
  assert.match(diagnostic, /127/);
});
