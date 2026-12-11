#!/usr/bin/env node
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { EventEmitter } from 'node:events';
import { closeSync, fstatSync, lstatSync, openSync, readSync, realpathSync, unlinkSync, watch } from 'node:fs';
import { createConnection, createServer } from 'node:net';
import { basename, dirname, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { StringDecoder } from 'node:string_decoder';
import { fileURLToPath } from 'node:url';

const script = fileURLToPath(import.meta.url);
const channelMethod = 'notifications/claude/channel';
const channelName = 'baton-seats';
const actionName = 'baton2_seat_action';

function send(stream, value) {
  stream.write(JSON.stringify(value) + '\n');
}

function listen(stream, receive) {
  return createInterface({ input: stream, crlfDelay: Infinity })
    .on('line', line => receive(JSON.parse(line)));
}

function eventId(event) {
  return createHash('sha256').update(JSON.stringify([event.database, event.key])).digest('hex');
}

function channelContent(event) {
  const from = `${basename(dirname(dirname(dirname(event.database))))} / ${event.seat}`;
  const lines = [`Baton ${event.kind ?? event.event} from ${from}`, `Database: ${event.database}`];
  if (!event.body) lines.push(JSON.stringify(event, null, 2));
  else if (event.knowledge) {
    const { claim, evidence, limits } = event.knowledge;
    lines.push(`Claim:\n${claim}\n\nEvidence:\n${evidence}\n\nLimits:\n${limits}`);
  } else lines.push(event.body);
  if (event.body && event.roster) lines.push(event.roster);
  if (event.outputPath) lines.push(`Native output: ${event.outputPath}`);
  return lines.join('\n\n');
}

function coordinatorCall(coordinator, database, session, args, input) {
  return new Promise((resolve, reject) => {
    const env = { ...process.env, BATON_SESSION: session, BATON_DATABASE: database };
    delete env.BATON_ATTEMPT_DIRECTORY;
    delete env.BATON_MCP_INPUT;
    const child = spawn(coordinator, [database, ...args], { env, stdio: ['pipe', 'pipe', 'pipe'] });
    let stdout = '', stderr = '';
    child.stdout.setEncoding('utf8').on('data', chunk => { stdout += chunk; });
    child.stderr.setEncoding('utf8').on('data', chunk => { stderr += chunk; });
    child.stdin.on('error', error => { if (error.code !== 'EPIPE') reject(error); });
    child.stdin.end(input);
    child.on('error', reject);
    child.on('close', (code, signal) => {
      if (code === 0) resolve(stdout);
      else reject(new Error(`Baton exited ${signal ?? code}\n${stdout}${stderr}`));
    });
  });
}

const actions = ['status', 'assignment', 'inbox', 'read', 'guide', 'confirm', 'native-reply'];

async function follow(root, coordinator, session, cursor, socketPath) {
  const { DatabaseSync } = await import('node:sqlite');
  const { seatDatabases } = await import('./seats.mjs');
  const { seatEvents } = await import('./seat-events.mjs');
  const channel = new EventEmitter();
  const pending = new Map();
  let connection;
  const databases = () => seatDatabases([root]);
  const run = (database, args, input) => coordinatorCall(coordinator, database, session, args, input);

  async function action({ database, verb, text, message, player }) {
    if (!databases().includes(database)) throw new Error('Select a database reported by this Baton seat home.');
    if (verb === 'status') return run(database, ['status']);
    if (verb === 'inbox') return run(database, ['as', session, 'inbox']);
    if (verb === 'read' && typeof message === 'string' && message) return run(database, ['as', session, 'read', message]);
    if (!['assignment', 'guide', 'confirm', 'native-reply'].includes(verb)) throw new Error('Select a supported Baton action and its required fields.');
    const rows = JSON.parse(await run(database, ['status']));
    const db = new DatabaseSync(database, { readOnly: true });
    let target;
    try {
      const sessions = db.prepare(`SELECT s.id FROM sessions s JOIN native_changes c ON
        c.entity='player' AND c.entity_id=s.id AND c.operation='insert'
        WHERE s.native<>'' AND NOT EXISTS (SELECT 1 FROM session_stops x WHERE x.session=s.id)
        ORDER BY c.change_id DESC`).all();
      target = player ?? sessions.find(({ id }) => rows.some(row => row.id === id && row.role !== 'operator'
        && row.taskCompletion?.open && row.taskCompletion.coordinator === session))?.id;
      if (verb !== 'assignment' && !sessions.some(({ id }) => id === target)) {
        throw new Error('This seat database has no matching live Player conversation.');
      }
    } finally { db.close(); }
    if (!target) throw new Error('This seat database has no live Player assignment for this operator.');
    if (verb === 'assignment') return run(database, ['session', target]);
    const args = [verb === 'confirm' ? 'completion-confirmed' : verb, '--to', target];
    if (verb !== 'confirm') {
      if (typeof text !== 'string' || !text || !text.isWellFormed() || text.includes('\0')) {
        throw new Error('Provide complete UTF-8 reply text.');
      }
      args.push('--text', text);
    }
    return run(database, ['agent-contextual-input', session], JSON.stringify(args));
  }

  const server = createServer(socket => {
    if (connection) { socket.destroy(); return; }
    connection = socket;
    socket.on('error', error => process.stderr.write(`Baton seat socket: ${error.code ?? error.message}\n`));
    socket.on('close', () => { connection = undefined; });
    listen(socket, frame => {
      if (frame.receipt) {
        const event = pending.get(frame.receipt);
        if (!event) return;
        channel.emit('receipt', event.database, event.key);
        pending.delete(frame.receipt);
      } else if (frame.action) {
        action(frame.action).then(
          text => { if (socket.writable) send(socket, { id: frame.id, text }); },
          error => { if (socket.writable) send(socket, { id: frame.id, text: error.message, isError: true }); },
        );
      }
    });
    for (const [id, event] of pending) send(socket, { event, id });
  });
  channel.on('event', event => {
    const id = eventId(event);
    if (pending.has(id)) return;
    pending.set(id, event);
    if (connection?.writable) send(connection, { event, id });
  });
  // Keep the socket name relative so a seat home can live under a long path.
  // The follower's lock is held by the launcher before removing a stale socket.
  process.chdir(dirname(socketPath));
  const name = basename(socketPath);
  const previous = lstatSync(name, { throwIfNoEntry: false });
  if (previous?.isSocket()) unlinkSync(name);
  await new Promise((done, fail) => {
    server.once('error', fail);
    server.listen(name, done);
  });
  try {
    await seatEvents({ roots: [root], databases: databases(), coordinator, session, cursor,
      follow: true, fresh: true, channel }, process.stderr);
  } finally {
    connection?.destroy();
    server.close();
  }
}

function connect(socketPath) {
  process.chdir(dirname(socketPath));
  const socket = createConnection(basename(socketPath));
  socket.on('error', error => {
    if (!['ENOENT', 'ECONNREFUSED'].includes(error.code)) {
      process.stderr.write(`Baton seat socket: ${error.code ?? error.message}\n`);
    }
  });
  return new Promise(done => {
    socket.once('close', () => {
      process.stdin.unpipe(socket);
      process.stdin.pause();
      done();
    });
    process.stdin.pipe(socket);
    socket.pipe(process.stdout, { end: false });
  });
}

function watchTranscript(path, onReceipt) {
  const ids = new Set();
  const tag = /^<channel source="baton-seats" baton_event="([a-f0-9]{64})">/;
  let offset = 0, inode, partial = '', decoder = new StringDecoder('utf8');
  const buffer = Buffer.alloc(65536);
  function accept(line) {
    if (!line.includes('baton_event=')) return;
    let row;
    try { row = JSON.parse(line); } catch { return; }
    if (row.type !== 'user' || row.isMeta !== true || row.origin?.kind !== 'channel'
        || row.origin.server !== channelName || row.isSidechain) return;
    const content = row.message?.content;
    const texts = typeof content === 'string' ? [content]
      : Array.isArray(content) ? content.filter(part => part.type === 'text').map(part => part.text) : [];
    for (const value of texts) {
      const match = tag.exec(value);
      if (match && !ids.has(match[1])) {
        ids.add(match[1]);
        onReceipt(match[1]);
      }
    }
  }
  function refresh() {
    let fd;
    try { fd = openSync(path, 'r'); }
    catch (error) { if (error.code === 'ENOENT') return; throw error; }
    try {
      const file = fstatSync(fd);
      if (file.ino !== inode || file.size < offset) {
        inode = file.ino;
        offset = 0;
        partial = '';
        decoder = new StringDecoder('utf8');
      }
      while (offset < file.size) {
        const bytes = readSync(fd, buffer, 0, Math.min(buffer.length, file.size - offset), offset);
        if (!bytes) break;
        offset += bytes;
        const lines = (partial + decoder.write(buffer.subarray(0, bytes))).split('\n');
        partial = lines.pop();
        lines.forEach(accept);
      }
    } finally { closeSync(fd); }
  }
  const watcher = watch(dirname(path), (_event, name) => {
    if (!name || name === basename(path)) refresh();
  });
  refresh();
  return { ids, watcher };
}

function bridge(transcript, command, argv) {
  const offered = new Set();
  const requests = new Set();
  let child, retry, ready, closed;
  const { ids: seen, watcher } = watchTranscript(transcript, id => {
    if (offered.delete(id) && child?.stdin.writable) send(child.stdin, { receipt: id });
  });
  const mcp = value => send(process.stdout, { jsonrpc: '2.0', ...value });
  const answer = (id, text, isError = false) => mcp({ id, result: { content: [{ type: 'text', text }], isError } });
  const start = () => {
    child = spawn(command, argv, { stdio: ['pipe', 'pipe', 'inherit'] });
    child.stdin.on('error', () => {});
    child.on('error', error => process.stderr.write(`Baton seat connection: ${error.message}\n`));
    listen(child.stdout, frame => {
      if (frame.event) {
        if (seen.has(frame.id)) send(child.stdin, { receipt: frame.id });
        else if (!offered.has(frame.id)) {
          offered.add(frame.id);
          mcp({ method: channelMethod, params: { content: channelContent(frame.event),
            meta: { baton_event: frame.id } } });
        }
      } else if (requests.delete(frame.id)) answer(frame.id, frame.text, frame.isError);
    });
    child.once('close', () => {
      for (const id of requests) answer(id, 'The Baton connection closed during the action. Inspect the seat state before repeating the action.', true);
      requests.clear();
      if (!closed) retry = setTimeout(start, 1000);
    });
  };
  const input = listen(process.stdin, frame => {
    const { id, method, params } = frame;
    if (method === 'initialize') mcp({ id, result: {
      protocolVersion: params.protocolVersion, serverInfo: { name: channelName, version: '2.0.0' },
      capabilities: { tools: {}, experimental: { 'claude/channel': {} } },
      instructions: 'Baton pushes full seat events. Use baton2_seat_action for status, assignment, guide, native-reply and confirm. Use the database named by the event. Use inbox and read for deliberate inspection.',
    } });
    else if (method === 'tools/list') {
      mcp({ id, result: { tools: [{
        name: actionName, description: 'Run a Baton operator action for a seat database. Guide and confirm select the newest active assignment when player is omitted. Confirm after reviewing the latest assignment and evidence.',
        inputSchema: { type: 'object', additionalProperties: false, required: ['database', 'verb'],
          properties: { database: { type: 'string' }, verb: { enum: actions }, player: { type: 'string' },
            text: { type: 'string' }, message: { type: 'string' } } },
      }] } });
      if (!ready) mcp({ id: 'baton-seat-channel-ready', method: 'ping' });
    } else if (id === 'baton-seat-channel-ready' && frame.result && !ready) {
      ready = true;
      start();
    } else if (method === 'ping') mcp({ id, result: {} });
    else if (method === 'tools/call' && params.name === actionName) {
      if (!child || child.exitCode !== null || child.signalCode !== null) answer(id, 'The Baton seat connection is unavailable.', true);
      else {
        requests.add(id);
        send(child.stdin, { id, action: params.arguments });
      }
    } else if (method && id !== undefined) mcp({ id, error: { code: -32601, message: 'Method not found.' } });
  });
  input.once('close', () => {
    closed = true;
    clearTimeout(retry);
    watcher.close();
    child?.stdin.end();
    if (child && child.exitCode === null && child.signalCode === null) child.kill();
  });
}

const [mode, ...args] = process.argv.slice(2);
if (process.argv[1] && realpathSync(process.argv[1]) === script) {
  try {
    if (mode === '--follow' && args.length === 5) {
      // Message-bearing cursor files are private even when the seat user has a shared default umask.
      process.umask(0o077);
      const [root, coordinator, session, cursor, socket] = args;
      await follow(resolve(root), resolve(coordinator), session, resolve(cursor), resolve(socket));
    } else if (mode === '--connect' && args.length === 1) {
      await connect(resolve(args[0]));
    } else if (mode === '--bridge' && args.length >= 2) {
      const [transcript, command, ...argv] = args;
      bridge(transcript, command, argv);
    } else {
      throw new Error('Usage: mcp-seat-home.mjs --bridge TRANSCRIPT COMMAND [ARG ...] | --follow SEAT_HOME COORDINATOR OPERATOR CURSOR SOCKET | --connect SOCKET');
    }
  } catch (error) {
    process.stderr.write(`Baton seat home: ${error.message}\n`);
    process.exitCode = 1;
  }
}
