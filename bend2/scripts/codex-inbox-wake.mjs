#!/usr/bin/env node
// Deliver a committed inbox pointer through the public managed Codex lifecycle.
import { spawn } from 'node:child_process';
import { randomBytes, createHash } from 'node:crypto';
import { createInterface } from 'node:readline';

function record(value) {
  process.stdout.write(JSON.stringify(value) + '\n');
}

class PublicProxy {
  constructor() {
    this.child = spawn('codex', ['app-server', 'proxy'], { stdio: ['pipe', 'pipe', 'inherit'] });
    this.buffer = Buffer.alloc(0);
    this.stream = this.child.stdout[Symbol.asyncIterator]();
    this.sequence = 0;
    this.upgraded = false;
    this.spawnError = null;
    this.writeError = null;
    this.child.once('error', error => { this.spawnError = error; });
    this.child.stdin.on('error', error => { this.writeError = error; });
    this.closed = new Promise(resolve => this.child.once('close', (code, signal) => resolve({ code, signal })));
    this.responses = new Map();
    this.onNotification = () => {};
  }

  async bytes(length) {
    while (this.buffer.length < length) {
      const next = await this.stream.next();
      if (next.done) throw this.spawnError || this.writeError || new Error('Public Codex proxy closed before its response; incomplete bytes: ' + this.buffer.toString('hex'));
      this.buffer = Buffer.concat([this.buffer, next.value]);
    }
    const result = this.buffer.subarray(0, length);
    this.buffer = this.buffer.subarray(length);
    return result;
  }

  write(bytes) {
    if (this.writeError) throw this.writeError;
    this.child.stdin.write(bytes);
  }

  async connect() {
    const key = randomBytes(16).toString('base64');
    this.write(Buffer.from('GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: ' + key + '\r\n\r\n'));
    let header = Buffer.alloc(0);
    while (!header.subarray(-4).equals(Buffer.from('\r\n\r\n'))) header = Buffer.concat([header, await this.bytes(1)]);
    const text = header.toString('utf8');
    const fields = text.split('\r\n');
    const accept = fields.find(field => /^sec-websocket-accept:/i.test(field))?.split(':').slice(1).join(':').trim();
    const expected = createHash('sha1').update(key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
    if (!/^HTTP\/1\.1 101(?: |\r|$)/.test(text) || accept !== expected) throw new Error('Public Codex proxy did not complete its WebSocket upgrade: ' + text);
    this.upgraded = true;
    this.reader = this.readMessages();
    await this.rpc('initialize', {
      clientInfo: { name: 'baton_inbox_wake', title: 'Baton inbox wake', version: '1' },
      capabilities: { experimentalApi: true, optOutNotificationMethods: [
        'item/started', 'item/completed', 'item/agentMessage/delta', 'item/plan/delta',
        'item/reasoning/summaryTextDelta', 'item/reasoning/summaryPartAdded',
        'item/reasoning/textDelta', 'item/commandExecution/outputDelta',
        'turn/diff/updated', 'turn/plan/updated', 'thread/tokenUsage/updated',
      ] },
    });
    this.send({ method: 'initialized', params: {} });
  }

  frame(bytes, opcode = 1) {
    const mask = randomBytes(4);
    let header;
    if (bytes.length < 126) header = Buffer.from([0x80 | opcode, 0x80 | bytes.length]);
    else if (bytes.length <= 0xffff) {
      header = Buffer.alloc(4);
      header[0] = 0x80 | opcode;
      header[1] = 0x80 | 126;
      header.writeUInt16BE(bytes.length, 2);
    } else {
      header = Buffer.alloc(10);
      header[0] = 0x80 | opcode;
      header[1] = 0x80 | 127;
      header.writeBigUInt64BE(BigInt(bytes.length), 2);
    }
    const payload = Buffer.from(bytes);
    for (let index = 0; index < payload.length; index++) payload[index] ^= mask[index % 4];
    this.write(Buffer.concat([header, mask, payload]));
  }

  send(message) {
    const raw = JSON.stringify(message);
    this.frame(Buffer.from(raw));
  }

  async message() {
    const fragments = [];
    let messageOpcode = null;
    for (;;) {
      const header = await this.bytes(2);
      const opcode = header[0] & 15;
      let length = header[1] & 127;
      if (length === 126) length = (await this.bytes(2)).readUInt16BE();
      else if (length === 127) {
        length = Number((await this.bytes(8)).readBigUInt64BE());
        if (!Number.isSafeInteger(length)) throw new Error('WebSocket length cannot be represented by the native buffer API');
      }
      const mask = header[1] & 128 ? await this.bytes(4) : null;
      const payload = Buffer.from(await this.bytes(length));
      if (mask) for (let index = 0; index < payload.length; index++) payload[index] ^= mask[index % 4];
      if (opcode === 8) {
        throw new Error('Public Codex proxy closed before RPC completion: ' + payload.toString('hex'));
      }
      if (opcode === 9) { this.frame(payload, 10); continue; }
      if (opcode === 10) continue;
      if (opcode !== 0) messageOpcode = opcode;
      fragments.push(payload);
      if (!(header[0] & 128)) continue;
      const bytes = Buffer.concat(fragments);
      if (messageOpcode !== 1) throw new Error('Public Codex proxy returned a non-text RPC frame: ' + bytes.toString('hex'));
      let raw;
      try { raw = new TextDecoder('utf-8', { fatal: true }).decode(bytes); }
      catch (error) { throw new Error('Public Codex proxy returned invalid UTF-8: ' + bytes.toString('hex'), { cause: error }); }
      try { return JSON.parse(raw); }
      catch (error) { throw new Error('Public Codex proxy returned invalid JSON: ' + raw, { cause: error }); }
    }
  }

  async rpc(method, params) {
    if (this.readerError) throw this.readerError;
    const id = ++this.sequence;
    const response = new Promise((resolve, reject) => this.responses.set(id, { resolve, reject }));
    try { this.send({ id, method, params }); }
    catch (error) { this.responses.delete(id); throw error; }
    const message = await response;
    if (message.error) throw new Error('Public Codex ' + method + ' refused input: ' + JSON.stringify(message));
    if (!Object.hasOwn(message, 'result')) throw new Error('Public Codex ' + method + ' returned no result: ' + JSON.stringify(message));
    return message.result;
  }

  async readMessages() {
    try {
      for (;;) {
        const message = await this.message();
        if (message.method) this.onNotification(message);
        else {
          const response = this.responses.get(message.id);
          if (response) {
            this.responses.delete(message.id);
            response.resolve(message);
          }
        }
      }
    } catch (error) {
      if (!this.closing) {
        this.readerError = error;
        this.onNotification({ error });
      }
      for (const response of this.responses.values()) response.reject(error);
      this.responses.clear();
    }
  }

  async close() {
    let closeError;
    this.closing = true;
    try {
      try {
        if (this.upgraded && !this.child.stdin.destroyed) this.frame(Buffer.alloc(0), 8);
      } finally {
        this.child.stdin.end();
      }
      if (this.reader) await this.reader;
      else for (;;) { if ((await this.stream.next()).done) break; }
    } catch (error) {
      closeError = error;
    }
    const exit = await this.closed;
    record({ type: 'codexProxyExit', ...exit });
    const causes = [closeError, this.spawnError, this.writeError, this.readerError].filter(Boolean).map(error => String(error.stack || error));
    if (exit.code !== 0 || exit.signal) causes.push('Public Codex proxy exited: ' + JSON.stringify(exit));
    if (causes.length) throw new Error(causes.join('\n'));
  }
}

async function currentTurn(proxy, threadId) {
  let cursor, page;
  do {
    const params = { threadId, sortDirection: 'desc', itemsView: 'notLoaded' };
    if (cursor) params.cursor = cursor;
    page = await proxy.rpc('thread/turns/list', params);
    const current = page.data.find(turn => turn.status === 'inProgress');
    if (current) return current;
    cursor = page.nextCursor;
  } while (cursor);
  throw new Error('Public Codex active thread ' + threadId + ' returned no in-progress turn identity after cursor exhaustion: ' + JSON.stringify(page));
}

async function deliver(proxy, threadId, text, admissionStarted = () => {}) {
  let { thread } = await proxy.rpc('thread/read', { threadId, includeTurns: false });
  if (thread.status.type === 'notLoaded') ({ thread } = await proxy.rpc('thread/resume', { threadId }));
  const input = [{ type: 'text', text }];
  let method, result;
  if (thread.status.type === 'active') {
    const current = await currentTurn(proxy, threadId);
    method = 'turn/steer';
    admissionStarted({ method, turnId: current.id });
    result = await proxy.rpc(method, { threadId, input, expectedTurnId: current.id });
  } else {
    method = 'turn/start';
    admissionStarted({ method, turnId: null });
    result = await proxy.rpc(method, { threadId, input });
  }
  record({ type: 'codexInboxAdmission', threadId, method, result });
  return result;
}

class Events {
  constructor() { this.values = []; }
  push(value) {
    if (this.waiter) { const resolve = this.waiter; this.waiter = null; resolve(value); }
    else if (!value.change || !this.values.some(event => event.change)) this.values.push(value);
  }
  next() {
    if (this.values.length) return Promise.resolve(this.values.shift());
    return new Promise(resolve => { this.waiter = resolve; });
  }
  async committed() {
    const deferred = [];
    try {
      for (;;) {
        const event = await this.next();
        if (event.error) throw event.error;
        if (event.change) return;
        deferred.push(event);
      }
    } finally {
      this.values = deferred.concat(this.values);
    }
  }
}

async function reportFailure(executable, database, session, threadId, error) {
  const body = { type: 'codex-inbox-continuation-failed', session, threadId, cause: String(error.stack || error) };
  record(body);
  const child = spawn(executable, [database, 'report-file', 'codex-inbox-failure:' + randomBytes(16).toString('hex'), session, '-'],
    { stdio: ['pipe', 'pipe', 'inherit'] });
  let output = '', writeError;
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', text => { output += text; });
  child.stdin.on('error', error => { writeError = error; });
  const exit = await new Promise((resolve, reject) => {
    child.once('error', reject);
    child.once('close', (code, signal) => resolve({ code, signal }));
    child.stdin.end(JSON.stringify(body));
  });
  record({ type: 'codexInboxFailureReport', session, threadId, ...exit, output, ...(writeError ? { writeError: String(writeError) } : {}) });
  if (writeError || exit.code !== 0 || exit.signal) {
    throw new Error(body.cause + '\nBaton parent/operator failure notification failed: ' + JSON.stringify({ ...exit, output }), { cause: writeError });
  }
  return { ...exit, output };
}

async function openInbox(executable, database, session, threadId) {
  const { DatabaseSync } = await import('node:sqlite');
  const db = new DatabaseSync(database, { readOnly: true });
  const query = `SELECT s.native,s.parent,
    EXISTS(SELECT 1 FROM session_stops WHERE session=s.id) AS stopped
    FROM sessions s WHERE s.id=?`;
  let state;
  return {
    async read() {
      state ??= db.prepare(query);
      const row = state.get(session);
      if (!row) throw new Error('Baton session is not recorded: ' + session);
      if (row.native !== threadId) throw new Error('Baton session now records another native conversation: ' + JSON.stringify({ session, native: row.native }));
      // The public inbox index applies the coordinator's owed-input predicate.
      // It excludes retained terminal placeholders while preserving actual input.
      const owed = await coordinatorCommand(executable, database, ['inbox', session, '--index']);
      const after = state.get(session);
      if (!after || after.native !== threadId || after.stopped !== row.stopped)
        throw new Error('Baton session changed while its owed input was read: ' + JSON.stringify({ session, before: row, after }));
      return { ...after, pendingCount: owed.length, inputSeq: owed.at(-1)?.seq ?? null,
        inputIds: owed.map(message => message.id), inputKey: JSON.stringify(owed.map(message => message.id)),
        message: owed[0]?.id ?? null };
    },
    close() { db.close(); },
    pointer(row) {
      return 'Baton input is pending.\n' + JSON.stringify({ database, recipient: session, message: row.message, pendingCount: row.pendingCount }) +
        '\nRead all owed input with baton2 DATABASE inbox RECIPIENT. Read complete stored bodies with baton2 DATABASE delivery MESSAGE. ' +
        'Handle the work in this continuation. Acknowledge each handled own message with baton2 DATABASE ack MESSAGE RECIPIENT RECEIPT. ' +
        'Read your inbox again before ending the turn. Admission records the queued input. The recipient-owned receipt records handling and acknowledgement. ' +
        'A native turn records its result for your coordinator. Report unfinished work and the next action in your turn result. For an external operation, include its actual owner, handle, result location and validation gate; report an unknown result as unknown. Further task input or guidance starts another turn in this native conversation. ' +
        (row.parent ? 'When the task is ready, send one completion-request message from ' + session + ' to ' + row.parent +
          ' with your result and remaining work. The coordinator sends guidance or completion-confirmed with the request ID as its body. ' :
          'This parentless session follows the operator task. ') +
        'Coordinator executable/database argv: ' + JSON.stringify([executable, database]) +
        '. Use message REQUEST_ID SESSION PARENT completion-request SUMMARY and acknowledge each handled own input separately. Explicit operator stops remain effective.';
    },
  };
}

function databaseBusy(error) {
  return Number.isInteger(error?.errcode) && (error.errcode & 255) === 5;
}

function recoverableTurn(turn) {
  if (turn?.status !== 'failed') return false;
  const info = turn.error?.codexErrorInfo;
  if (info === 'serverOverloaded' || info === 'internalServerError') return true;
  for (const kind of ['httpConnectionFailed', 'responseStreamConnectionFailed',
    'responseStreamDisconnected', 'responseTooManyFailedAttempts']) {
    if (info && Object.hasOwn(info, kind)) {
      const status = info[kind]?.httpStatusCode;
      return status == null || status === 429 || (status >= 500 && status <= 599);
    }
  }
  return false;
}

async function readCommittedInbox(inbox, events, session, threadId) {
  let waiting = false;
  for (;;) {
    try {
      const row = await inbox.read();
      if (waiting) record({ type: 'codexInboxDatabaseReady', session, threadId });
      return row;
    } catch (error) {
      if (!databaseBusy(error)) throw error;
      if (!waiting) record({ type: 'codexInboxDatabaseBusy', session, threadId,
        errcode: error.errcode, cause: error.message });
      waiting = true;
      await events.committed();
    }
  }
}
// One committed-change notification source for a committed inbox read. The
// first line confirms the subscription started; every later line is one
// committed database change. close() tears the child down and reports an
// abnormal exit, prefixing the failure that was already being propagated.
function committedChanges(executable, database, events) {
  const changes = spawn(executable, [database, 'ui-subscribe', '0', '0'], { stdio: ['ignore', 'pipe', 'inherit'] });
  const exited = new Promise(resolve => changes.once('close', (code, signal) => resolve({ code, signal })));
  const lines = createInterface({ input: changes.stdout });
  let ready = false, closing = false;
  const readiness = new Promise((resolve, reject) => {
    changes.once('error', error => { reject(error); events.push({ error }); });
    lines.on('line', line => {
      try {
        const notice = JSON.parse(line);
        if (!ready) { ready = true; resolve(); }
        else events.push({ change: notice });
      } catch (error) { reject(error); events.push({ error }); }
    });
    changes.once('close', (code, signal) => {
      if (!closing) {
        const error = new Error('Baton inbox change subscription ended: ' + JSON.stringify({ code, signal }));
        reject(error); events.push({ error });
      }
    });
  });
  const close = async failure => {
    closing = true;
    lines.close();
    changes.kill('SIGTERM');
    const exit = await exited;
    if (exit.code !== 0 && exit.signal !== 'SIGTERM') {
      throw new Error((failure ? String(failure.stack || failure) + '\n' : '') + 'Baton inbox change subscription exit: ' + JSON.stringify(exit));
    }
  };
  return { readiness, close };
}

// The one-shot read waits out database contention through the coordinator's
// ordinary session read: main.bend dispatches it through read_command to
// host SQLite opened read-only with the existing busy handler, which waits
// through lock contention without an attempt or time cap and performs no
// schema installation or data mutation. A writer holding the lock - also one
// committing an empty transaction - releases before that read returns; the
// Node inbox read then rereads the current native, stop and pending state.
// A missing session or a genuine command error remains an error.
async function readOneShotInbox(inbox, executable, database, session, threadId) {
  let waiting = false;
  for (;;) {
    try {
      const row = await inbox.read();
      if (waiting) record({ type: 'codexInboxDatabaseReady', session, threadId });
      return row;
    } catch (error) {
      if (!databaseBusy(error)) throw error;
      if (!waiting) record({ type: 'codexInboxDatabaseBusy', session, threadId,
        errcode: error.errcode, cause: error.message });
      waiting = true;
      await coordinatorCommand(executable, database, ['session', session]);
    }
  }
}


async function coordinatorCommand(executable, database, args) {
  const child = spawn(executable, [database, ...args], { stdio: ['ignore', 'pipe', 'pipe'] });
  let output = '', diagnostic = '';
  child.stdout.setEncoding('utf8');
  child.stderr.setEncoding('utf8');
  child.stdout.on('data', part => { output += part; });
  child.stderr.on('data', part => { diagnostic += part; });
  const exit = await new Promise((resolve, reject) => {
    child.once('error', reject);
    child.once('close', (code, signal) => resolve({ code, signal }));
  });
  if (exit.code !== 0 || exit.signal) throw new Error('Baton coordinator command failed: ' + JSON.stringify({ args, ...exit, output, diagnostic }));
  return JSON.parse(output);
}

async function coordinatorCommandInput(executable, database, args, body) {
  const child = spawn(executable, [database, ...args], { stdio: ['pipe', 'pipe', 'pipe'] });
  let output = '', diagnostic = '', writeError;
  child.stdout.setEncoding('utf8');
  child.stderr.setEncoding('utf8');
  child.stdout.on('data', part => { output += part; });
  child.stderr.on('data', part => { diagnostic += part; });
  child.stdin.on('error', error => { writeError = error; });
  const exit = await new Promise((resolve, reject) => {
    child.once('error', reject);
    child.once('close', (code, signal) => resolve({ code, signal }));
    child.stdin.end(JSON.stringify(body));
  });
  if (writeError || exit.code !== 0 || exit.signal)
    throw new Error('Baton coordinator input command failed: ' + JSON.stringify({ args, ...exit, output, diagnostic, writeError: String(writeError || '') }));
  return JSON.parse(output);
}

async function terminalTurn(proxy, threadId, turnId) {
  let cursor, turn;
  do {
    const params = { threadId, sortDirection: 'desc', itemsView: 'full' };
    if (cursor) params.cursor = cursor;
    const response = await proxy.rpc('thread/turns/list', params);
    turn = response.data?.find(item => item.id === turnId);
    if (turn) break;
    cursor = response.nextCursor;
  } while (cursor);
  if (!turn || !['completed', 'failed', 'interrupted'].includes(turn.status) || !Array.isArray(turn.items))
    throw new Error('Managed Codex settled turn has no exact full item record: ' + turnId);
  const messages = turn.items.filter(item => item.type === 'agentMessage' && typeof item.text === 'string');
  if (turn.status === 'completed' && !messages.length)
    throw new Error('Managed Codex completed turn has no authored agent message: ' + turnId);
  return { turn, result: messages.map(item => item.text).join('\n') };
}

async function follow(proxy, executable, database, session, threadId, inbox) {
  const events = new Events();
  let notificationFailure;
  const notifyFailure = async error => {
    try { return await reportFailure(executable, database, session, threadId, error); }
    catch (error) { notificationFailure = error; throw error; }
  };
  let taskInput, taskOpen;
  const unconfirmedTask = async row => {
    if (taskInput !== row.inputKey || taskOpen === undefined) {
      const state = await coordinatorCommand(executable, database, ['session', session]);
      taskOpen = Boolean(state.taskCompletion?.open);
      taskInput = row.inputKey;
      if (taskOpen && !row.pendingCount) record({ type: 'codexInboxTaskAwaitingConfirmation',
        session, threadId, taskCompletion: state.taskCompletion });
    }
    return taskOpen;
  };
  proxy.onNotification = message => {
    if (message.error) events.push(message);
    else if (message.params?.threadId === threadId && message.method === 'turn/completed') {
      const { id, status, error } = message.params.turn;
      events.push({ method: message.method, params: { threadId, turn: { id, status, ...(error ? { error } : {}) } } });
    } else if (message.params?.threadId === threadId && message.method === 'thread/status/changed' &&
      message.params.status.type !== 'active') events.push({ method: message.method, params: message.params });
  };
  const historyFailures = [];
  const turnReportOperations = new Map();
  const pendingTurnReports = new Set();
  const retainTurn = async turnId => {
    const { turn, result } = await terminalTurn(proxy, threadId, turnId);
    const reportId = 'codex-managed:' + session + ':' + turn.id;
    const frame = { type: 'result', result, is_error: turn.status !== 'completed', codexTurn: turn, native: threadId };
    const history = await coordinatorCommand(executable, database, ['turns', session]);
    let observationFailure, sealed;
    if (history.some(item => item.id === reportId)) {
      sealed = await coordinatorCommand(executable, database, ['turn-boundary', reportId]);
      if (JSON.stringify(sealed.event) !== JSON.stringify(frame) || sealed.snapshot.player !== session ||
        sealed.snapshot.native !== threadId)
        throw new Error('Managed Codex turn conflicts with its sealed boundary: ' + reportId);
    } else {
      try { await coordinatorCommandInput(executable, database, ['observe-file', reportId, session, '-'], frame); }
      catch (error) { observationFailure = error; }
      // observe-file commits the boundary before its ordinary wake. A wake
      // refusal still requires the strict canonical notification below.
      sealed = await coordinatorCommand(executable, database, ['turn-boundary', reportId]);
      if (JSON.stringify(sealed.event) !== JSON.stringify(frame) || sealed.snapshot.player !== session ||
        sealed.snapshot.native !== threadId)
        throw observationFailure || new Error('Managed Codex observation did not retain its exact frame: ' + reportId);
    }
    // A successful earlier admission can still await the parent's receipt.
    // Reconcile a failed or absent attempt using the same sealed report.
    const notified = sealed.notificationAttempts?.some(attempt => attempt.code === 0);
    const boundary = notified ? sealed : await coordinatorCommand(executable, database, ['notify-turn', reportId]);
    record({ type: 'codexInboxTurnReported', session, threadId, reportId, status: turn.status,
      recipient: boundary.snapshot.recipient, receipt: boundary.receipt, outcome: boundary.outcome });
    if (observationFailure) await notifyFailure(observationFailure);
    return boundary;
  };
  const ownTurnReport = turnId => {
    if (turnReportOperations.has(turnId)) return turnReportOperations.get(turnId);
    let operation;
    operation = retainTurn(turnId).then(
      boundary => ({ boundary }),
      error => {
        historyFailures.push(error);
        record({ type: 'codexInboxTerminalNotificationRefused', session, threadId, turnId,
          reportId: 'codex-managed:' + session + ':' + turnId,
          cause: String(error.stack || error) });
        return { error };
      },
    );
    turnReportOperations.set(turnId, operation);
    pendingTurnReports.add(operation);
    operation.then(() => {
      pendingTurnReports.delete(operation);
      if (turnReportOperations.get(turnId) === operation) turnReportOperations.delete(turnId);
      events.push({ turnReportReconciled: turnId });
    });
    return operation;
  };
  const reconcileHistory = async () => {
    let cursor, failures = [];
    do {
      const params = { threadId, sortDirection: 'desc', itemsView: 'full' };
      if (cursor) params.cursor = cursor;
      const page = await proxy.rpc('thread/turns/list', params);
      for (const turn of page.data || []) {
        if (['completed', 'failed', 'interrupted'].includes(turn.status)) {
          const outcome = await ownTurnReport(turn.id);
          if (outcome.error) failures.push({ turnId: turn.id, error: String(outcome.error.stack || outcome.error) });
        }
      }
      cursor = page.nextCursor;
    } while (cursor);
    if (failures.length) throw new Error('Managed Codex turn history has unnotified outcomes: ' + JSON.stringify(failures));
  };
  const subscription = committedChanges(executable, database, events);
  let failure;
  const attemptedInputs = new Map();
  const reportedUncertain = new Set();
  const pendingFailureNotices = new Set();
  const failureNoticeFailures = [];
  const failureNoticeInputKeys = new Set();
  const historyCause = () => new Error('Managed Codex turn history has unnotified outcomes: ' +
    JSON.stringify(historyFailures.map(error => String(error.stack || error))));
  let historyReconciliation;
  const startHistoryReconciliation = () => {
    if (historyReconciliation) return historyReconciliation;
    let operation;
    operation = reconcileHistory().catch(error => {
      historyFailures.push(error);
      record({ type: 'codexInboxHistoryReconciliationRefused', session, threadId,
        cause: String(error.stack || error) });
    }).finally(() => {
      if (historyReconciliation === operation) historyReconciliation = null;
      events.push({ historyReconciled: true });
    });
    historyReconciliation = operation;
    return operation;
  };
  const settleHistoryReconciliation = async () => {
    while (historyReconciliation) await historyReconciliation;
  };
  const settleTurnReports = async () => {
    while (pendingTurnReports.size) await Promise.all([...pendingTurnReports]);
  };
  const ownFailureNotice = (error, inputKey) => {
    if (inputKey) failureNoticeInputKeys.add(inputKey);
    const cause = String(error.stack || error);
    let operation;
    operation = notifyFailure(error).then(result => {
      record({ type: 'codexInboxFailureNoticeSettled', session, threadId,
        cause, result, ...(inputKey ? { inputKey } : {}) });
      return result;
    }, noticeError => {
      failureNoticeFailures.push(noticeError);
      record({ type: 'codexInboxFailureNoticeRefused', session, threadId,
        cause, noticeCause: String(noticeError.stack || noticeError), ...(inputKey ? { inputKey } : {}) });
    }).finally(() => {
      pendingFailureNotices.delete(operation);
      events.push({ failureNoticeSettled: true });
    });
    pendingFailureNotices.add(operation);
  };
  const settleFailureNotices = async () => {
    while (pendingFailureNotices.size) await Promise.all([...pendingFailureNotices]);
    if (failureNoticeFailures.length) {
      const causes = failureNoticeFailures.map(error => String(error.stack || error));
      const error = new Error('Managed Codex failure notifications were refused: ' + JSON.stringify(causes),
        { cause: failureNoticeFailures[0] });
      error.causes = [...failureNoticeFailures];
      throw error;
    }
  };
  const settleKnownAdmission = async (turn, reportId) => {
    const matching = [...attemptedInputs].filter(([, attempted]) =>
      attempted.status === 'admitted' && attempted.turnId === turn.id);
    for (const [key, attempted] of matching)
      attemptedInputs.set(key, { ...attempted, status: 'settled' });
    let after, readFailure;
    try { after = await readCommittedInbox(inbox, events, session, threadId); }
    catch (error) { readFailure = error; }
    const terminalSettles = turn.status === 'completed' || recoverableTurn(turn);
    for (const [key, attempted] of matching) {
      const stillOwed = after?.inputIds.some(id => attempted.ids.includes(id));
      if (terminalSettles || (after && !stillOwed)) {
        attemptedInputs.delete(key);
        if (stillOwed) record({ type: 'codexInboxSettledInputStillOwed', session, threadId,
          turnId: turn.id, messageIds: attempted.ids, reportId });
      }
    }
    if (readFailure) {
      record({ type: 'codexInboxTerminalSettlementReadRefused', session, threadId,
        turnId: turn.id, reportId, settledKnownAdmission: terminalSettles,
        cause: String(readFailure.stack || readFailure) });
      throw readFailure;
    }
  };
  const admitOwed = async row => {
    const key = row.inputKey;
    const overlapping = [...attemptedInputs.values()].find(attempted =>
      (attempted.status === 'uncertain' || attempted.status === 'admitted-unbound') &&
      attempted.ids.some(id => row.inputIds.includes(id)));
    if (overlapping) {
      const error = new Error('Managed Codex input overlaps an unresolved public admission. Inspect its exact retained turn and select an explicit handling path: ' +
        JSON.stringify({ session, threadId, owedIds: row.inputIds, admission: overlapping }));
      error.blockedUncertain = true;
      throw error;
    }
    let result;
    try {
      result = await deliver(proxy, threadId, inbox.pointer(row), started => {
        attemptedInputs.set(key, { status: 'uncertain', ids: row.inputIds, ...started });
        record({ type: 'codexInboxAdmissionStarted', session, threadId, ids: row.inputIds, ...started });
      });
    } catch (error) {
      const attempted = attemptedInputs.get(key);
      throw new Error('Managed Codex input admission requires coordinator inspection: ' +
        JSON.stringify({ session, threadId, ids: row.inputIds, admission: attempted ?? 'not-started' }) +
        '\n' + String(error.stack || error), { cause: error });
    }
    const started = attemptedInputs.get(key);
    if (started) {
      const turnId = result?.turn?.id ?? result?.turnId ?? started.turnId;
      attemptedInputs.set(key, {
        ...started, status: turnId ? 'admitted' : 'admitted-unbound', turnId,
      });
      if (!turnId) throw new Error('Managed Codex accepted input without a turn identity. Inspect the exact retained admission before any overlapping input: ' +
        JSON.stringify({ session, threadId, ids: row.inputIds, result }));
    }
    return result;
  };
  try {
    await subscription.readiness;
    await proxy.connect();
    let row = await readCommittedInbox(inbox, events, session, threadId);
    if (row.stopped) return;
    await proxy.rpc('thread/resume', { threadId });
    record({ type: 'codexInboxSubscribed', session, threadId });
    startHistoryReconciliation();
    row = await readCommittedInbox(inbox, events, session, threadId);
    let event = { initial: true };
    for (;;) {
      if (event.error) throw event.error;
      row = await readCommittedInbox(inbox, events, session, threadId);
      if (event.method === 'turn/completed') {
        record({ type: 'codexInboxTurnSettled', session, threadId, turnId: event.params.turn.id,
          status: event.params.turn.status, ...(event.params.turn.error ? { error: event.params.turn.error } : {}) });
        if (['completed', 'failed', 'interrupted'].includes(event.params.turn.status)) {
          const reportId = 'codex-managed:' + session + ':' + event.params.turn.id;
          ownTurnReport(event.params.turn.id);
          await settleKnownAdmission(event.params.turn, reportId);
          if (event.params.turn.status !== 'completed' && !recoverableTurn(event.params.turn)) {
            record({ type: 'codexInboxTurnRetained', session, threadId, turn: event.params.turn,
              reportId });
          }
        }
      }
      if (row.stopped) {
        record({ type: 'codexInboxReleased', session, threadId, stopped: true, pendingCount: row.pendingCount });
        await settleHistoryReconciliation();
        await settleTurnReports();
        await settleFailureNotices();
        if (historyFailures.length) throw historyCause();
        return;
      }
      if (!row.pendingCount && !await unconfirmedTask(row)) {
        if (historyReconciliation || pendingTurnReports.size || pendingFailureNotices.size) {
          event = await events.next();
          continue;
        }
        await settleHistoryReconciliation();
        await settleTurnReports();
        await settleFailureNotices();
        row = await readCommittedInbox(inbox, events, session, threadId);
        if (row.stopped) {
          record({ type: 'codexInboxReleased', session, threadId, stopped: true, pendingCount: row.pendingCount });
          if (historyFailures.length) throw historyCause();
          return;
        }
        if (row.pendingCount || await unconfirmedTask(row)) {
          event = { initial: true };
          continue;
        }
        record({ type: 'codexInboxReleased', session, threadId, stopped: false, pendingCount: 0 });
        if (historyFailures.length) throw historyCause();
        return;
      }
      if (!row.pendingCount) {
        event = await events.next();
        continue;
      }
      const { thread } = await proxy.rpc('thread/read', { threadId, includeTurns: false });
      if (thread.status.type === 'idle') {
        const turns = await proxy.rpc('thread/turns/list', { threadId, sortDirection: 'desc', itemsView: 'notLoaded' });
        const latest = turns.data[0];
        if (event.initial && (latest?.status === 'interrupted' ||
          (latest?.status === 'failed' && !recoverableTurn(latest)))) {
          record({ type: 'codexInboxTurnRetained', session, threadId, turn: latest });
          ownFailureNotice(new Error('Managed Codex retained historical terminal requires coordinator review: ' +
            JSON.stringify({ session, threadId, turnId: latest.id, status: latest.status, messageIds: row.inputIds })));
        }
        if (!attemptedInputs.has(row.inputKey) && !failureNoticeInputKeys.has(row.inputKey)) {
          row = await readCommittedInbox(inbox, events, session, threadId);
          if (!row.stopped && row.pendingCount) {
            try { await admitOwed(row); }
            catch (error) {
              if (proxy.readerError) {
                if (!attemptedInputs.has(row.inputKey)) failureNoticeInputKeys.add(row.inputKey);
                throw error;
              }
              if (!error.blockedUncertain || !reportedUncertain.has(row.inputKey)) {
                ownFailureNotice(error, error.blockedUncertain || attemptedInputs.has(row.inputKey) ? null : row.inputKey);
                if (error.blockedUncertain) reportedUncertain.add(row.inputKey);
              }
            }
          }
        }
      } else if (thread.status.type === 'active' && !attemptedInputs.has(row.inputKey) &&
        !failureNoticeInputKeys.has(row.inputKey)) {
        row = await readCommittedInbox(inbox, events, session, threadId);
        if (!row.stopped && row.pendingCount) {
          try { await admitOwed(row); }
          catch (error) {
            if (proxy.readerError) {
              if (!attemptedInputs.has(row.inputKey)) failureNoticeInputKeys.add(row.inputKey);
              throw error;
            }
            if (!error.blockedUncertain || !reportedUncertain.has(row.inputKey)) {
              ownFailureNotice(error, error.blockedUncertain || attemptedInputs.has(row.inputKey) ? null : row.inputKey);
              if (error.blockedUncertain) reportedUncertain.add(row.inputKey);
            }
          }
        }
      } else if (thread.status.type === 'systemError' || thread.status.type === 'notLoaded') {
        throw new Error('Managed Codex inbox continuation cannot run: ' + JSON.stringify(thread.status));
      }
      event = await events.next();
    }
  } catch (error) {
    failure = historyFailures.length ? new Error(String(error.stack || error) + '\n' + historyCause().message, { cause: error }) : error;
    if (error !== notificationFailure) ownFailureNotice(failure);
    try {
      let recoveryHistoryStarted = false;
      for (;;) {
        const owed = await readCommittedInbox(inbox, events, session, threadId);
        if (owed.stopped) break;
        const { thread } = await proxy.rpc('thread/read', { threadId, includeTurns: false });
        if (thread.status.type === 'idle' && !recoveryHistoryStarted) {
          recoveryHistoryStarted = true;
          startHistoryReconciliation();
        }
        if (owed.pendingCount && !attemptedInputs.has(owed.inputKey) && !failureNoticeInputKeys.has(owed.inputKey) &&
          (thread.status.type === 'idle' || thread.status.type === 'active')) {
          const admitted = await admitOwed(owed);
          record({ type: 'codexInboxOwedInputContinuedAfterNoticeFailure',
            session, threadId, message: owed.message, admission: admitted });
          continue;
        }
        if (thread.status.type === 'idle') {
          if (!owed.pendingCount) {
            if (historyReconciliation || pendingTurnReports.size || pendingFailureNotices.size) {
              record({ type: 'codexInboxRecoveryWaitingForOwnedOperations', session, threadId,
                pendingInputIds: owed.inputIds, pendingTurnIds: [...turnReportOperations.keys()],
                historyReconciliation: Boolean(historyReconciliation),
                pendingFailureNotices: pendingFailureNotices.size });
              const next = await events.next();
              if (next.error) throw next.error;
              if (next.method === 'turn/completed') {
                const turn = next.params?.turn;
                if (turn?.id && ['completed', 'failed', 'interrupted'].includes(turn.status)) {
                  const reportId = 'codex-managed:' + session + ':' + turn.id;
                  ownTurnReport(turn.id);
                  await settleKnownAdmission(turn, reportId);
                }
              }
              continue;
            }
            const finalOwed = await readCommittedInbox(inbox, events, session, threadId);
            if (finalOwed.stopped) break;
            if (finalOwed.pendingCount) continue;
            break;
          }
          if (attemptedInputs.has(owed.inputKey))
            throw new Error('Managed Codex input remains unacknowledged after its attempted admission: ' +
              JSON.stringify({ session, threadId, messageIds: owed.inputIds,
                admission: attemptedInputs.get(owed.inputKey) }) +
              '. The coordinator must inspect the retained turn and choose an explicit continuation.');
        }
        if (thread.status.type !== 'idle' && thread.status.type !== 'active')
          throw new Error('Managed Codex continuation lost its terminal observer: ' + JSON.stringify(thread.status));
        const next = await events.next();
        if (next.error) throw next.error;
        if (next.method === 'turn/completed') {
          const turn = next.params?.turn;
          if (turn?.id && ['completed', 'failed', 'interrupted'].includes(turn.status)) {
            const reportId = 'codex-managed:' + session + ':' + turn.id;
            ownTurnReport(turn.id);
            await settleKnownAdmission(turn, reportId);
          }
        }
      }
    } catch (continuationError) {
      record({ type: 'codexInboxOwedInputContinuationRefused',
        session, threadId, cause: String(continuationError.stack || continuationError) });
      failure = new Error(String(failure.stack || failure) +
        '\nOwed input continuation also failed: ' + String(continuationError.stack || continuationError));
    }
    try { await settleHistoryReconciliation(); await settleTurnReports(); }
    catch (historyError) {
      failure = new Error(String(failure.stack || failure) +
        '\nManaged turn history also failed: ' + String(historyError.stack || historyError));
    }
    if (historyFailures.length && !String(failure.stack || failure).includes(historyCause().message))
      failure = new Error(String(failure.stack || failure) + '\n' + historyCause().message, { cause: failure });
    try { await settleFailureNotices(); }
    catch (noticeError) {
      failure = new Error(String(failure.stack || failure) +
        '\nFailure notification also failed: ' + String(noticeError.stack || noticeError));
    }
    throw failure;
  } finally {
    await subscription.close(failure);
  }
}

const args = process.argv.slice(2);
const managed = args[0] === '--session' || args[0] === '--follow';
const [mode, executable, database, session, native, message] = managed ? args : [];
const [threadId, pointer] = managed ? [native, undefined] : args;
if (!threadId || (managed ? !executable || !database || !session || (mode === '--session' && message === undefined) : pointer === undefined)) {
  process.stderr.write('usage: codex-inbox-wake.mjs THREAD INBOX_POINTER\n       codex-inbox-wake.mjs --session EXE DATABASE PLAYER THREAD MESSAGE\n       codex-inbox-wake.mjs --follow EXE DATABASE PLAYER THREAD\n');
  process.exitCode = 2;
} else {
  let proxy;
  let inbox;
  const cancel = signal => {
    record({ type: 'codexProxyCancellation', signal });
    proxy?.child.kill(signal);
  };
  const interrupt = () => cancel('SIGINT');
  const terminate = () => cancel('SIGTERM');
  process.once('SIGINT', interrupt);
  process.once('SIGTERM', terminate);
  try {
    if (managed) {
      inbox = await openInbox(executable, database, session, threadId);
      if (mode === '--follow') {
        proxy = new PublicProxy();
        await follow(proxy, executable, database, session, threadId, inbox);
      } else {
        // The one-shot delivery keeps the local read as its fast path and
        // rereads through the coordinator on database contention: the native
        // reads wait through the lock in the host busy handler, so a writer
        // that releases its lock without a committed-change notification
        // still unblocks the delivery, which then admits the exact committed
        // input. Explicit stops, an empty inbox, a changed native conversation
        // and command failures keep their recorded outcomes.
        const row = await readOneShotInbox(inbox, executable, database, session, threadId);
        if (row.stopped || !row.pendingCount) {
          record({ type: 'codexInboxRetained', session, threadId, stopped: Boolean(row.stopped), pendingCount: row.pendingCount });
        } else {
          proxy = new PublicProxy();
          await proxy.connect();
          await deliver(proxy, threadId, inbox.pointer(row));
        }
      }
    } else {
      proxy = new PublicProxy();
      await proxy.connect();
      await deliver(proxy, threadId, pointer);
    }
  } catch (error) {
    process.stderr.write(String(error.stack || error) + '\n');
    process.exitCode = 1;
  } finally {
    inbox?.close();
    try { if (proxy) await proxy.close(); }
    catch (error) { process.stderr.write(String(error.stack || error) + '\n'); process.exitCode = 1; }
    process.removeListener('SIGINT', interrupt);
    process.removeListener('SIGTERM', terminate);
  }
}
