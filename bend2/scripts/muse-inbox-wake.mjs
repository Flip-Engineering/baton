#!/usr/bin/env node
// Deliver a committed inbox pointer into a live headless Muse session
// through the public `muse session-message` peer channel.
//
// Admission stays in the coordinator database: this helper only attempts
// transport. A provider refusal exits non-zero so the queued input keeps its
// pending receipt for the recipient's own inbox read, acknowledgement, and
// the ordinary post-settlement continuation. Transport acceptance never
// records handling; only the recipient-owned ack does.
import { spawn } from 'node:child_process';

function record(value) {
  process.stdout.write(JSON.stringify(value) + '\n');
}

function run(museCmd, nativeSession, pointer) {
  return new Promise(resolve => {
    const child = spawn(museCmd, ['session-message', 'send', '--target', nativeSession, '--json'],
      { stdio: ['pipe', 'pipe', 'pipe'] });
    let output = '', diagnostic = '', writeError = null;
    child.stdout.setEncoding('utf8');
    child.stderr.setEncoding('utf8');
    child.stdout.on('data', part => { output += part; });
    child.stderr.on('data', part => { diagnostic += part; });
    child.once('error', error => resolve({ spawnError: String(error.stack || error) }));
    child.stdin.on('error', error => { writeError = error; });
    child.once('close', (code, signal) => resolve({ code, signal, output, diagnostic, writeError }));
    child.stdin.end(pointer);
  });
}

const [nativeSession, ...pointerParts] = process.argv.slice(2);
const pointer = pointerParts.join(' ');
if (!nativeSession || !pointer) {
  process.stderr.write('usage: muse-inbox-wake.mjs NATIVE_SESSION INBOX_POINTER\n');
  process.exitCode = 2;
} else {
  const museCmd = process.env.MUSE_CMD || 'muse';
  try {
    const result = await run(museCmd, nativeSession, pointer);
    if (result.spawnError) throw new Error('Muse peer-message spawn failed: ' + result.spawnError);
    record({ type: 'museInboxAdmission', nativeSession, method: 'session-message', ...result,
      ...(result.writeError ? { writeError: String(result.writeError) } : {}) });
    if (result.writeError || result.code !== 0 || result.signal) {
      process.stderr.write('Muse peer-message transport refused input: ' +
        JSON.stringify({ code: result.code, signal: result.signal, output: result.output,
          diagnostic: result.diagnostic }) + '\n');
      process.exitCode = 1;
    }
  } catch (error) {
    process.stderr.write(String(error.stack || error) + '\n');
    process.exitCode = 1;
  }
}
