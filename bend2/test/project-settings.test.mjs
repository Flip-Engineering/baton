import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import {
  decodeSettings,
  readEffective,
  resolveProjectKey,
  routeByName,
  saveSettings,
  settingsPathFor,
  subscriptionLines,
} from '../scripts/project-settings.mjs';

const FIXTURE = {
  schema: 'baton2-project-settings-v1',
  routes: [
    { name: 'implementer', harness: 'muse', model: 'muse-spark-1.3-contributor', effort: 'high' },
    { name: 'conductor', harness: 'muse', model: 'muse-wonder-full', effort: 'high' },
    { name: 'review', harness: 'codex', model: 'openai-sol-6.1', effort: 'high' },
    { name: 'luna-review', harness: 'codex', model: 'luna', effort: 'high' },
    { name: 'astra-conductor', harness: 'codex', model: 'astra', effort: 'high', profile: 'astra-main' },
  ],
  context: { disabled: ['example.disabled'], preferred: ['example.preferred'] },
  subscriptions: [
    { harness: 'muse', label: 'primary', store: '/stores/muse-primary' },
    { harness: 'muse', label: 'fallback', store: '/stores/muse fallback' },
    { harness: 'codex', label: 'astra-main', store: '/stores/codex-astra' },
  ],
};

function scratch(t) {
  const root = mkdtempSync(join(tmpdir(), 'baton-project-settings-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  return root;
}

function repository(t) {
  const root = scratch(t);
  execFileSync('git', ['init', '--quiet', '-b', 'main', root]);
  execFileSync('git', ['-C', root, 'config', 'user.email', 'fixture@example.invalid']);
  execFileSync('git', ['-C', root, 'config', 'user.name', 'Settings fixture']);
  writeFileSync(join(root, 'seed.txt'), 'seed\n');
  execFileSync('git', ['-C', root, 'add', 'seed.txt']);
  execFileSync('git', ['-C', root, 'commit', '--quiet', '-m', 'seed']);
  return root;
}

test('stored project preferences decode verbatim with no availability fields', () => {
  const decoded = decodeSettings(JSON.stringify(FIXTURE));
  assert.equal(decoded.status, 'decoded');
  assert.deepEqual(decoded.value, FIXTURE);
  assert.equal(routeByName(decoded.value, 'implementer').model, 'muse-spark-1.3-contributor');
  assert.equal(routeByName(decoded.value, 'conductor').model, 'muse-wonder-full');
  assert.equal(routeByName(decoded.value, 'review').model, 'openai-sol-6.1');
  assert.equal(routeByName(decoded.value, 'luna-review').model, 'luna');
  assert.equal(routeByName(decoded.value, 'astra-conductor').model, 'astra');
  for (const route of decoded.value.routes) {
    for (const key of Object.keys(route)) {
      assert.match(key, /^(name|harness|model|effort|profile)$/);
    }
  }
});

test('strict schema rejects malformed, duplicate and invalid values', () => {
  const valid = JSON.stringify(FIXTURE);
  const cases = [
    '{',
    JSON.stringify({ ...FIXTURE, schema: 'other' }),
    JSON.stringify({ ...FIXTURE, extra: true }),
    JSON.stringify({ routes: FIXTURE.routes, context: FIXTURE.context, subscriptions: FIXTURE.subscriptions }),
    JSON.stringify({ ...FIXTURE, routes: [{ name: 'a', harness: 'muse', model: 'm', effort: 'high', token: 'secret' }] }),
    JSON.stringify({ ...FIXTURE, routes: [{ name: 'a', harness: 'muse', model: '', effort: 'high' }] }),
    JSON.stringify({ ...FIXTURE, routes: [{ name: 'a', harness: 'unknown', model: 'm', effort: 'high' }] }),
    JSON.stringify({ ...FIXTURE, routes: [
      { name: 'same', harness: 'muse', model: 'm', effort: 'high' },
      { name: 'same', harness: 'codex', model: 'm', effort: 'high' },
    ] }),
    JSON.stringify({ ...FIXTURE, context: { disabled: ['a', 'a'], preferred: [] } }),
    JSON.stringify({ ...FIXTURE, context: { disabled: [], preferred: [''] } }),
    JSON.stringify({ ...FIXTURE, subscriptions: [{ harness: 'muse', label: 'x' }] }),
    JSON.stringify({ ...FIXTURE, subscriptions: [
      { harness: 'muse', label: 'x', store: '/a' },
      { harness: 'muse', label: 'x', store: '/b' },
    ] }),
    JSON.stringify({ ...FIXTURE, subscriptions: [{ harness: 'muse', label: 'x', store: '/a', credential: 'c' }] }),
  ];
  for (const text of cases) {
    assert.equal(decodeSettings(text).status, 'refused', text);
  }
  assert.equal(decodeSettings(valid).status, 'decoded');
});

test('duplicate object keys refuse at any depth', () => {
  const nested = '{"schema":"baton2-project-settings-v1","routes":[],"context":{"disabled":[],"preferred":[],"preferred":[]},"subscriptions":[]}';
  assert.equal(decodeSettings(nested).reason, 'projectSettingsMalformed');
  const top = '{"schema":"baton2-project-settings-v1","schema":"baton2-project-settings-v1","routes":[],"context":{"disabled":[],"preferred":[]},"subscriptions":[]}';
  assert.equal(decodeSettings(top).reason, 'projectSettingsMalformed');
});

test('an explicit empty subscriptions list decodes', () => {
  const decoded = decodeSettings(JSON.stringify({ ...FIXTURE, subscriptions: [] }));
  assert.equal(decoded.status, 'decoded');
  assert.deepEqual(decoded.value.subscriptions, []);
});

test('subscription lines keep operator order in legacy shape', () => {
  const decoded = decodeSettings(JSON.stringify(FIXTURE));
  assert.deepEqual(subscriptionLines(decoded.value), [
    'muse primary /stores/muse-primary',
    'muse fallback /stores/muse fallback',
    'codex astra-main /stores/codex-astra',
  ]);
});

test('failed saves leave the prior file byte-for-byte intact', (t) => {
  const root = scratch(t);
  const path = join(root, 'baton2', 'settings.json');
  const saved = saveSettings(path, JSON.stringify(FIXTURE));
  assert.equal(saved.status, 'saved');
  assert.equal(saved.path, path);
  const before = readFileSync(path);
  for (const text of ['{', JSON.stringify({ ...FIXTURE, schema: 'other' })]) {
    const result = saveSettings(path, text);
    assert.equal(result.status, 'refused');
    assert.deepEqual(readFileSync(path), before);
  }
  assert.equal(readFileSync(path, 'utf8'), JSON.stringify(FIXTURE));
});

test('a refused save creates no document', (t) => {
  const root = scratch(t);
  const path = join(root, 'fresh', 'baton2', 'settings.json');
  assert.equal(saveSettings(path, '{').status, 'refused');
  assert.throws(() => readFileSync(path));
});

test('linked worktrees share one project key and path', (t) => {
  const repo = repository(t);
  const linked = join(scratch(t), 'linked');
  execFileSync('git', ['-C', repo, 'worktree', 'add', '--quiet', linked, '-b', 'linked-branch']);
  const first = resolveProjectKey(repo);
  assert.equal(resolveProjectKey(linked), first);
  assert.equal(settingsPathFor(first), join(first, 'baton2', 'settings.json'));
});

test('separate projects and non-git directories keep independent keys', (t) => {
  const first = repository(t);
  const second = repository(t);
  assert.notEqual(resolveProjectKey(first), resolveProjectKey(second));
  const plain = scratch(t);
  assert.equal(resolveProjectKey(plain), resolveProjectKey(plain));
});

test('read reports saved, effective and session overrides', (t) => {
  const root = scratch(t);
  const settingsPath = join(root, 'baton2', 'settings.json');
  const read = readEffective({
    settingsPath,
    profilesPath: join(root, 'state.db.profiles'),
    contextPath: join(root, '.baton', 'context.json'),
    session: { id: 'leaf', harness: 'muse', model: 'muse-spark-1.3-contributor',
      effort: 'high', label: 'primary', store: '/stores/muse-primary' },
  });
  assert.equal(read.present, false);
  assert.equal(read.saved, null);
  assert.deepEqual(read.effective.subscriptions, []);
  assert.ok(read.compat);
  saveSettings(settingsPath, JSON.stringify(FIXTURE));
  const reread = readEffective({
    settingsPath,
    profilesPath: join(root, 'state.db.profiles'),
    contextPath: join(root, '.baton', 'context.json'),
    session: { id: 'leaf', harness: 'muse', model: 'muse-spark-1.3-contributor',
      effort: 'high', label: 'primary', store: '/stores/muse-primary' },
  });
  assert.equal(reread.present, true);
  assert.deepEqual(reread.saved, FIXTURE);
  assert.deepEqual(reread.effective.subscriptions, FIXTURE.subscriptions);
  assert.equal(reread.compat, null);
  assert.deepEqual(reread.sessionOverrides, {
    session: 'leaf',
    route: { harness: 'muse', model: 'muse-spark-1.3-contributor', effort: 'high' },
    profile: { label: 'primary', store: '/stores/muse-primary' },
  });
});

test('absent settings activate legacy compatibility readers', (t) => {
  const root = scratch(t);
  const profilesPath = join(root, 'state.db.profiles');
  const contextPath = join(root, '.baton', 'context.json');
  mkdirSync(join(root, '.baton'), { recursive: true });
  writeFileSync(profilesPath, 'muse primary /stores/muse-primary\ncodex main /stores/codex\n');
  writeFileSync(contextPath, JSON.stringify({ schema: 'baton2-context-project-v1',
    disabled: ['legacy.disabled'], preferred: [] }));
  const read = readEffective({
    settingsPath: join(root, 'baton2', 'settings.json'),
    profilesPath, contextPath, session: null,
  });
  assert.equal(read.present, false);
  assert.deepEqual(read.effective.subscriptions, [
    { harness: 'muse', label: 'primary', store: '/stores/muse-primary' },
    { harness: 'codex', label: 'main', store: '/stores/codex' },
  ]);
  assert.deepEqual(read.effective.context.disabled, ['legacy.disabled']);
  assert.equal(read.sessionOverrides, null);
});

test('malformed settings refuse reads instead of legacy fallback', (t) => {
  const root = scratch(t);
  const settingsPath = join(root, 'baton2', 'settings.json');
  mkdirSync(join(root, 'baton2'), { recursive: true });
  writeFileSync(settingsPath, '{');
  const read = readEffective({
    settingsPath,
    profilesPath: join(root, 'state.db.profiles'),
    contextPath: join(root, '.baton', 'context.json'),
    session: null,
  });
  assert.equal(read.status, 'refused');
});
