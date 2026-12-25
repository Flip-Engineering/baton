import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const script = fileURLToPath(new URL('../scripts/create-flip-seat.mjs', import.meta.url));
const fixtures = fileURLToPath(new URL('../../.scratch/create-flip-seat/', import.meta.url));
const origin = 'https://github.com/fixture-owner/fixture-repo.git';
const env = {
  PATH: process.env.PATH,
  GIT_CONFIG_GLOBAL: '/dev/null',
  GIT_CONFIG_NOSYSTEM: '1',
  GIT_AUTHOR_NAME: 'Fixture',
  GIT_AUTHOR_EMAIL: 'fixture@example.invalid',
  GIT_COMMITTER_NAME: 'Fixture',
  GIT_COMMITTER_EMAIL: 'fixture@example.invalid',
};

function git(directory, ...args) {
  return execFileSync('git', ['-C', directory, ...args], { env, encoding: 'utf8' }).trim();
}

function createFixture(t) {
  mkdirSync(fixtures, { recursive: true });
  const root = mkdtempSync(join(fixtures, 'repo-'));
  t.after(() => rmSync(root, { force: true, recursive: true }));
  const source = join(root, 'source');
  const mirror = join(root, 'bare mirror');
  mkdirSync(source);
  git(source, 'init', '--quiet', '--initial-branch=main');
  writeFileSync(join(source, 'fixture.txt'), 'fixture source\n');
  git(source, 'add', 'fixture.txt');
  git(source, 'commit', '--quiet', '-m', 'Fixture base');
  const base = git(source, 'rev-parse', 'HEAD');
  git(root, 'clone', '--quiet', '--bare', source, mirror);
  git(mirror, 'remote', 'set-url', 'origin', origin);
  git(mirror, 'config', '--local', 'credential.helper', 'fixture-only');
  return { root, mirror, base };
}

function createSeat(mirror, base, directory, seatOrigin = origin) {
  return spawnSync(process.execPath, [script, mirror, base, seatOrigin, 'seat-change', directory],
    { env, encoding: 'utf8' });
}

test('Flip seats keep their own Git state and read the base after the mirror moves', (t) => {
  const { root, mirror, base } = createFixture(t);
  const first = join(root, 'first seat');
  const second = join(root, 'second seat');
  for (const directory of [first, second]) {
    const result = createSeat(mirror, base, directory);
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(JSON.parse(result.stdout), { directory, branch: 'seat-change', base, origin });
    assert.equal(git(directory, 'rev-parse', 'HEAD', 'origin/main'), `${base}\n${base}`);
    assert.equal(git(directory, 'branch', '--show-current'), 'seat-change');
    assert.equal(git(directory, 'rev-parse', '--path-format=absolute', '--git-common-dir'),
      join(directory, '.git'));
    assert.equal(git(directory, 'remote', 'get-url', 'origin'), origin);
    assert.equal(git(directory, 'remote', 'get-url', '--push', 'origin'), origin);
    assert.doesNotMatch(git(directory, 'config', '--local', '--list'), /^credential\.helper=/m);
    assert.doesNotMatch(git(directory, 'config', '--local', '--list'), /^remote\.origin\.pushurl=/m);
    assert.equal(existsSync(join(directory, '.git/objects/info/alternates')), false);
    const worktree = git(directory, 'worktree', 'list', '--porcelain');
    assert.deepEqual(worktree.split('\n'), [
      `worktree ${directory}`, `HEAD ${base}`, 'branch refs/heads/seat-change',
    ]);
  }

  writeFileSync(join(first, 'fixture.txt'), 'first seat change\n');
  git(first, 'stash', 'push', '--quiet');
  assert.match(git(first, 'stash', 'list'), /^stash@\{0\}:/);
  assert.equal(git(second, 'stash', 'list'), '');

  renameSync(mirror, join(root, 'offline mirror'));
  for (const directory of [first, second]) {
    git(directory, 'fsck', '--full');
    assert.equal(git(directory, 'show', `${base}:fixture.txt`), 'fixture source');
  }
});

test('the Flip seat command requires the full commit at mirror main', (t) => {
  const { root, mirror, base } = createFixture(t);
  const directory = join(root, 'new seat');
  const result = createSeat(mirror, base.slice(0, 12), directory);
  assert.equal(result.status, 1);
  assert.match(result.stderr, /full commit ID at the approved mirror main/);
  assert.equal(existsSync(directory), false);
});

test('the Flip seat command requires the approved HTTPS origin and a new destination', (t) => {
  const { root, mirror, base } = createFixture(t);
  const directory = join(root, 'new seat');
  const wrongOrigin = createSeat(mirror, base, directory, 'https://github.com/fixture-owner/other.git');
  assert.equal(wrongOrigin.status, 1);
  assert.match(wrongOrigin.stderr, /mirror origin does not match/);
  assert.equal(existsSync(directory), false);

  mkdirSync(directory);
  const existingFile = join(directory, 'existing.txt');
  writeFileSync(existingFile, 'existing state\n');
  const existing = createSeat(mirror, base, directory);
  assert.equal(existing.status, 1);
  assert.match(existing.stderr, /EEXIST/);
  assert.equal(readFileSync(existingFile, 'utf8'), 'existing state\n');
  assert.equal(existsSync(join(directory, '.git')), false);
});
