import { spawn } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

const [operation, command = 'vibe', first = '', effort = '', resume = ''] = process.argv.slice(2);
const emit = (value) => process.stdout.write(JSON.stringify(value) + '\n');
const actorContext = ['BATON_DATABASE', 'BATON_SESSION', 'BATON_ATTEMPT_DIRECTORY', 'BATON_COORDINATOR'];
const hasWorker = operation === 'turn' && actorContext.every(key => process.env[key]);
const usage = {
  schema: 'baton2-usage-read-v1', provider: 'mistral', source: 'Vibe account/read',
  observedAt: first ? Number(first) : Date.now(),
};

// A seat's recorded executable selects its own installation, including a PATH symlink.
const server = basename(command) === 'vibe-app-server' ? command
  : command.includes('/') ? join(dirname(command), 'vibe-app-server') : 'vibe-app-server';
const child = spawn(server, [], { stdio: ['pipe', 'pipe', operation === 'turn' ? 'inherit' : 'ignore'] });
const lines = createInterface({ input: child.stdout, crlfDelay: Infinity })[Symbol.asyncIterator]();
let childError;
child.on('error', error => { childError = error; });
child.stdin.on('error', error => { childError = error; });
for (const signal of ['SIGHUP', 'SIGINT', 'SIGTERM']) {
  process.once(signal, () => { child.kill(signal); process.exit(128 + { SIGHUP: 1, SIGINT: 2, SIGTERM: 15 }[signal]); });
}

let nextId = 0;
let sessionId;
let waitingForTurn = false;
const completed = new Map();
const callbackResults = new Set();

function send(frame) {
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...frame }) + '\n');
}

function answerCallback(frame) {
  const { callbackId, sessionId: owner, detail } = frame.params.callback;
  const accepted = Boolean(hasWorker && owner === sessionId && detail?.kind === 'approval' &&
    detail.effect?.kind === 'tool' && detail.effect.toolName?.startsWith('mcp_baton.') &&
    detail.choices?.includes('approve'));
  send({ id: frame.id, result: { callbackId, accepted } });
  if (accepted) {
    // Acknowledging the callback and authorizing this one tool call are separate protocol operations.
    const id = ++nextId;
    callbackResults.add(id);
    send({ id, method: 'callback/result', params: { sessionId, result: { callbackId,
      output: { type: 'approval', decision: { type: 'approve' } } } } });
  }
}

async function frame() {
  const line = await lines.next();
  if (line.done) throw childError ?? new Error('Vibe closed the app-server connection');
  const data = JSON.parse(line.value);
  if (data.method === 'turn/completed' && waitingForTurn && data.params.sessionId === sessionId) {
    completed.set(data.params.turn.id, data.params.turn);
  } else if (data.method && data.id != null) {
    if (data.method === 'callback/call') {
      answerCallback(data);
    } else {
      send({ id: data.id, error: { code: -32601, message: 'Unsupported client method' } });
    }
  } else if (callbackResults.delete(data.id) && data.error) {
    throw Object.assign(new Error(data.error.message), { code: data.error.code });
  }
  return data;
}

async function request(method, params) {
  const id = ++nextId;
  send({ id, method, params });
  for (;;) {
    const data = await frame();
    if (data.id !== id || data.method) continue;
    if (data.error) throw Object.assign(new Error(data.error.message), {
      method, code: data.error.code, detail: data.error.data,
    });
    return data.result;
  }
}

function setupRequired(error) {
  return error.method === 'session/start' && error.code === 'unauthorized' &&
    error.detail?.provider === 'mistral' && error.detail.env_key === 'MISTRAL_API_KEY';
}

function accountAllowance(account) {
  if (account.status === 'missing_key') {
    return { state: 'unreadable', cause: 'credentialSetupRequired',
      reason: 'Vibe requires credentials for the Mistral provider' };
  }
  if (account.status !== 'ready') {
    return { state: 'unreadable', reason: 'Vibe could not read the selected account' };
  }

  const { plan, budget } = account;
  if (plan?.kind === 'api' || plan?.kind === 'mistral_code') {
    return { state: 'unreadable', cause: 'noSubscriptionAllowance',
      ...(plan.kind === 'api' ? { funding: 'api' } : {}),
      reason: 'The selected Vibe plan does not report a monthly subscription allowance' };
  }
  if (plan?.kind !== 'chat') {
    return { state: 'unreadable', reason: 'Vibe did not identify the selected account plan' };
  }
  if (!Number.isFinite(budget?.usagePercentage)) {
    return { state: 'unreadable', funding: 'subscription',
      reason: 'The selected account did not report its monthly Vibe allowance' };
  }

  const { usagePercentage, resetAt, paygEnabled } = budget;
  return { state: 'read', funding: 'subscription',
    windows: [{ window: 'monthly', usedPercent: usagePercentage,
      resetsAt: resetAt == null || !Number.isFinite(Date.parse(resetAt)) ? null : Date.parse(resetAt),
      exhausted: usagePercentage >= 100 && paygEnabled === false }],
    rawResponse: { plan: plan.title ?? null, budget: { usagePercentage, resetAt, paygEnabled } } };
}

async function run() {
  const agentConfig = { cwd: process.cwd(), headless: true };
  if (hasWorker) {
    agentConfig.mcpServers = [{ name: 'baton', transport: 'stdio', command: process.execPath,
      args: [fileURLToPath(new URL('./dsh-worker.mjs', import.meta.url))],
      env: Object.fromEntries(actorContext.map(key => [key, process.env[key]])) }];
  }
  await request('initialize', { clientInfo: { name: 'baton', version: '1' },
    capabilities: { callbackKinds: hasWorker ? ['approval'] : [] } });
  send({ method: 'initialized', params: {} });
  const isTurn = operation === 'turn';
  const start = { agentConfig, kind: isTurn ? 'normal' : 'ephemeral', sessionOnly: true };
  if (isTurn && first) start.model = first;
  if (isTurn && effort) start.reasoningEffort = effort;
  const { state } = isTurn && resume
    ? await request('session/resume', { sessionId: resume, agentConfig })
    : await request('session/start', start);
  let session = state.session;
  sessionId = session.id;
  if (operation === 'models') {
    const { config } = await request('config/read', { sessionId });
    emit({ models: config.models.map(({ name, alias, displayName, thinkingLevels, maxContextLength, supportsImages }) =>
      ({ name, alias, displayName, thinkingLevels, maxContextLength, supportsImages })) });
    return;
  }
  if (operation === 'quota') {
    const { account } = await request('account/read', { sessionId });
    emit({ ...usage, ...accountAllowance(account) });
    return;
  }
  if (!isTurn) throw new Error('Expected turn, models, or quota');
  if (resume && ((first && first !== session.model) || (effort && effort !== session.reasoningEffort))) {
    await request('config/model/write', { sessionId, modelAlias: first || session.model,
      ...(effort ? { reasoningEffort: effort } : {}), sessionOnly: true });
    session = (await request('session/read', { sessionId, history: null, turns: null })).state.session;
  }
  emit({ type: 'session', id: sessionId, model: session.model, effort: session.reasoningEffort, cwd: session.cwd });
  await request('session/ready/wait', { sessionId, integrations: true });
  const prompt = readFileSync(0, 'utf8');
  waitingForTurn = true;
  const { turn: opened } = await request('turn/start', { sessionId, message: [{ type: 'text', text: prompt }] });
  while (!completed.has(opened.id)) await frame();
  const turn = completed.get(opened.id);
  if (turn.status !== 'completed' || turn.stopReason || turn.rejectReason != null || turn.skipReason != null) {
    throw Object.assign(new Error(turn.error?.message || turn.rejectReason || turn.skipReason || turn.stopReason || turn.status), { code: turn.error?.code });
  }
  let answer = turn.finalAnswer;
  const snapshot = await request('session/read', { sessionId, history: answer == null ? {} : null, turns: null });
  if (answer == null) {
    const message = snapshot.state.history.findLast(entry => entry.turnId === turn.id &&
      entry.type === 'message' && entry.role === 'assistant' && entry.outcome?.type !== 'discarded');
    answer = message?.content.filter(block => block.type === 'text').map(block => block.text).join('\n\n');
  }
  if (answer == null) throw new Error('Vibe completed the turn without an assistant answer');
  const settled = snapshot.state.session;
  emit({ type: 'result', is_error: false, result: answer, model: settled.model,
    effort: settled.reasoningEffort, session_id: sessionId, usage: settled.tokenUsage });
}

try {
  await run();
} catch (error) {
  if (operation === 'quota') {
    emit({ ...usage, state: 'unreadable', ...(setupRequired(error)
      ? { cause: 'credentialSetupRequired', reason: 'Vibe requires credentials for the Mistral provider' }
      : { reason: error.message }) });
  } else {
    if (operation === 'turn') emit({ type: 'result', subtype: 'vibe_error', is_error: true, result: error.message, code: error.code });
    else process.stderr.write('Vibe model discovery failed: ' + error.message + '\n');
    process.exitCode = 1;
  }
} finally {
  child.stdin.end();
}
