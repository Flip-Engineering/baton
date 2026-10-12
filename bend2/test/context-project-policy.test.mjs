import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { decodePolicy, observeProjectPolicy } from '../scripts/context-project-policy.mjs';
import { decodeLegacyContext, resolveProjectKey, settingsPathFor } from '../harness/project-settings.mjs';

function repository(t) {
  const root = mkdtempSync(join(tmpdir(), 'baton-project-policy-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  execFileSync('git', ['init', '--quiet', root]);
  return root;
}

function sha256(value) {
  return createHash('sha256').update(value).digest('hex');
}

test('policy observation retains exact bytes and their digest under the query owner', (t) => {
  const worktree = repository(t);
  const bytes = Buffer.from('{"schema":"baton2-context-project-v1","disabled":[],"preferred":[]}\n');
  mkdirSync(join(worktree, '.baton'));
  writeFileSync(join(worktree, '.baton/context.json'), bytes);

  const observed = observeProjectPolicy({ owner: 'query-1', worktree });
  assert.equal(observed.status, 'present');
  assert.equal(observed.owner, 'query-1');
  assert.equal(observed.path, join(worktree, '.baton/context.json'));
  assert.equal(observed.bytes, bytes.toString('utf8'));
  assert.equal(observed.sha256, sha256(bytes));
  assert.deepEqual(observed.retainedReadSet.descriptors, [{
    kind: 'file', path: observed.path, real: observed.path, sha256: sha256(bytes),
  }]);
});

test('only a captured missing policy path produces an absent observation', (t) => {
  const worktree = repository(t);
  const observed = observeProjectPolicy({ owner: 'query-absent', worktree });
  assert.equal(observed.status, 'absent');
  assert.equal(observed.marker, 'absent');
  assert.equal(observed.path, join(worktree, '.baton/context.json'));
  assert.deepEqual(observed.retainedReadSet.descriptors, [{
    kind: 'absent', path: observed.path, real: observed.path,
  }]);
});

test('a policy symlink that resolves outside the owner worktree refuses', (t) => {
  const worktree = repository(t);
  const outside = mkdtempSync(join(tmpdir(), 'baton-project-policy-outside-'));
  t.after(() => rmSync(outside, { recursive: true, force: true }));
  mkdirSync(join(worktree, '.baton'));
  writeFileSync(join(outside, 'context.json'), '{"schema":"baton2-context-project-v1","disabled":[],"preferred":[]}');
  symlinkSync(join(outside, 'context.json'), join(worktree, '.baton/context.json'));

  const observed = observeProjectPolicy({ owner: 'query-escape', worktree });
  assert.equal(observed.status, 'refused');
  assert.equal(observed.reason, 'projectPolicyPathUnavailable');
});

test('present policy bytes must have the exact schema and unique nonempty module IDs', (t) => {
  const worktree = repository(t);
  mkdirSync(join(worktree, '.baton'));
  const path = join(worktree, '.baton/context.json');
  for (const bytes of [
    '{',
    '{"schema":"baton2-context-project-v1","disabled":[],"preferred":[],"extra":true}',
    '{"schema":"baton2-context-project-v1","disabled":["mod","mod"],"preferred":[]}',
    '{"schema":"baton2-context-project-v1","schema":"baton2-context-project-v1","disabled":[],"preferred":[]}',
    '{"schema":"baton2-context-project-v1","disabled":[""],"preferred":[]}',
    '{"schema":"baton2-context-project-v1","disabled":"mod","preferred":[]}',
  ]) {
    writeFileSync(path, bytes);
    assert.equal(observeProjectPolicy({ owner: 'query-invalid', worktree }).reason,
      'projectPolicyMalformed', bytes);
  }
});

test('missing owner or worktree authority refuses before reading policy', () => {
  assert.equal(observeProjectPolicy({ worktree: '/tmp' }).reason, 'projectPolicyAuthorityMissing');
  assert.equal(observeProjectPolicy({ owner: 'query-1' }).reason, 'projectPolicyAuthorityMissing');
});

function settingsDocument(context = { disabled: ['s.disabled'], preferred: ['s.preferred'] }) {
  return JSON.stringify({ schema: 'baton2-project-settings-v1', routes: [], context, subscriptions: [] });
}

function writeSettings(worktree) {
  const path = settingsPathFor(resolveProjectKey(worktree));
  mkdirSync(join(path, '..'), { recursive: true });
  writeFileSync(path, settingsDocument());
  return path;
}

function committedRepository(t) {
  const root = repository(t);
  execFileSync('git', ['-C', root, 'config', 'user.email', 'fixture@example.invalid']);
  execFileSync('git', ['-C', root, 'config', 'user.name', 'Policy fixture']);
  writeFileSync(join(root, 'seed.txt'), 'seed\n');
  execFileSync('git', ['-C', root, 'add', 'seed.txt']);
  execFileSync('git', ['-C', root, 'commit', '--quiet', '-m', 'seed']);
  return root;
}

test('settings observation retains the admitted common settings file in custody', (t) => {
  const worktree = repository(t);
  const path = writeSettings(worktree);
  const bytes = readFileSync(path);

  const observed = observeProjectPolicy({ owner: 'query-settings', worktree });
  assert.equal(observed.status, 'present');
  assert.equal(observed.path, path);
  assert.equal(observed.bytes, bytes.toString('utf8'));
  assert.equal(observed.sha256, sha256(bytes));
  assert.deepEqual(observed.disabled, ['s.disabled']);
  assert.deepEqual(observed.preferred, ['s.preferred']);
  assert.deepEqual(observed.retainedReadSet.descriptors, [{
    kind: 'file', path, real: path, sha256: sha256(bytes),
  }]);
});

test('a linked worktree observes the same common settings file in custody', (t) => {
  const repo = committedRepository(t);
  const path = writeSettings(repo);
  const linked = join(mkdtempSync(join(tmpdir(), 'baton-project-policy-linked-')), 'linked');
  t.after(() => rmSync(join(linked, '..'), { recursive: true, force: true }));
  execFileSync('git', ['-C', repo, 'worktree', 'add', '--quiet', linked, '-b', 'linked-branch']);

  const observed = observeProjectPolicy({ owner: 'query-linked', worktree: linked });
  assert.equal(observed.status, 'present');
  assert.equal(observed.path, path);
  assert.deepEqual(observed.disabled, ['s.disabled']);
  assert.deepEqual(observed.retainedReadSet.descriptors, [{
    kind: 'file', path, real: path, sha256: sha256(readFileSync(path)),
  }]);
});

test('malformed settings refuse without legacy fallback', (t) => {
  const worktree = repository(t);
  mkdirSync(join(worktree, '.baton'));
  writeFileSync(join(worktree, '.baton/context.json'),
    '{"schema":"baton2-context-project-v1","disabled":["legacy"],"preferred":[]}');
  const path = settingsPathFor(resolveProjectKey(worktree));
  mkdirSync(join(path, '..'), { recursive: true });
  writeFileSync(path, '{');

  const observed = observeProjectPolicy({ owner: 'query-malformed', worktree });
  assert.equal(observed.status, 'refused');
  assert.equal(observed.reason, 'projectSettingsMalformed');
  assert.equal(observed.path, path);
});

test('invalid UTF-8 settings refuse with a structured reason', (t) => {
  const worktree = repository(t);
  const path = settingsPathFor(resolveProjectKey(worktree));
  mkdirSync(join(path, '..'), { recursive: true });
  writeFileSync(path, Buffer.from('{"schema":"baton2-project-settings-v1",ÿ}', 'binary'));

  const observed = observeProjectPolicy({ owner: 'query-utf8', worktree });
  assert.equal(observed.status, 'refused');
  assert.equal(observed.reason, 'projectSettingsMalformed');
  assert.equal(observed.path, path);
});

test('malformed legacy context refuses without throwing', (t) => {
  const worktree = repository(t);
  mkdirSync(join(worktree, '.baton'));
  writeFileSync(join(worktree, '.baton/context.json'), '{"schema":"baton2-context-project-v1","disabled":[');

  let observed;
  assert.doesNotThrow(() => {
    observed = observeProjectPolicy({ owner: 'query-legacy-malformed', worktree });
  });
  assert.equal(observed.status, 'refused');
  assert.equal(observed.reason, 'projectPolicyMalformed');
});

test('the helper legacy decoder matches the policy decoder on shared vectors', () => {
  const vectors = [
    JSON.stringify({ schema: 'baton2-context-project-v1', disabled: ['a'], preferred: ['b'] }),
    JSON.stringify({ schema: 'baton2-context-project-v1', disabled: [], preferred: [] }),
    '{',
    '{"schema":"baton2-context-project-v1","disabled":[],"preferred":[]',
    '{"schema":"other","disabled":[],"preferred":[]}',
    '{"schema":"baton2-context-project-v1","disabled":[],"preferred":[],"extra":1}',
    '{"schema":"baton2-context-project-v1","disabled":["a","a"],"preferred":[]}',
    '{"schema":"baton2-context-project-v1","disabled":[""],"preferred":[]}',
    '{"schema":"baton2-context-project-v1","disabled":[1],"preferred":[]}',
    '{"schema":"baton2-context-project-v1","disabled":[],"preferred":[],"disabled":[]}',
  ];
  for (const text of vectors) {
    let policy;
    let helper;
    assert.doesNotThrow(() => { policy = decodePolicy(text); });
    assert.doesNotThrow(() => { helper = decodeLegacyContext(text); });
    assert.equal(helper.status, policy.status === 'decoded' ? 'present' : 'malformed', text);
    if (policy.status === 'decoded') {
      assert.deepEqual(helper.disabled, policy.disabled, text);
      assert.deepEqual(helper.preferred, policy.preferred, text);
    } else {
      assert.equal(helper.reason, policy.reason, text);
    }
  }
});
