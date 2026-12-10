import { execFileSync } from 'node:child_process';
import { mkdirSync, realpathSync, rmSync } from 'node:fs';
import { resolve } from 'node:path';
import { repository_path } from '../harness/git-series.mjs';

const args = process.argv.slice(2);
if (args.length !== 5) {
  console.error('Usage: node create-flip-seat.mjs MIRROR BASE HTTPS_ORIGIN BRANCH DIRECTORY');
  process.exit(2);
}

const [mirrorPath, base, origin, branch, destination] = args;
const directory = resolve(destination);
const env = {
  PATH: process.env.PATH,
  GIT_CONFIG_NOSYSTEM: '1',
  GIT_CONFIG_GLOBAL: '/dev/null',
  GIT_TERMINAL_PROMPT: '0',
};

function git(...args) {
  return execFileSync('git', args, { env, encoding: 'utf8', stdio: ['ignore', 'pipe', 'inherit'] }).trim();
}

try {
  const repository = /^https:\/\/github\.com\/(.+)\.git$/.exec(origin);
  if (!repository) throw new Error('Supply a credential-free https://github.com/OWNER/REPO.git origin.');
  repository_path(repository[1]);

  const mirror = realpathSync(mirrorPath);
  const mirrorGit = ['-c', `safe.directory=${mirror}`];
  if (git(...mirrorGit, '-C', mirror, 'rev-parse', '--is-bare-repository') !== 'true') {
    throw new Error('The mirror must be a bare Git repository.');
  }
  if (git(...mirrorGit, '-C', mirror, 'config', '--local', '--get', 'remote.origin.url') !== origin) {
    throw new Error('The mirror origin does not match the approved HTTPS origin.');
  }
  if (git(...mirrorGit, '-C', mirror, 'rev-parse', '--verify', 'refs/heads/main^{commit}') !== base) {
    throw new Error('Supply the full commit ID at the approved mirror main.');
  }
  git('check-ref-format', `refs/heads/${branch}`);

  mkdirSync(directory);
  try {
    // Local Git transport transfers a self-contained pack from the operator-owned mirror.
    git(...mirrorGit, 'clone', '--quiet', '--no-local', '--no-checkout', '--single-branch',
      '--branch', 'main', '--no-tags', '--template=', '--', mirror, directory);
    const seatGit = ['-C', directory];
    if (git(...seatGit, 'rev-parse', '--verify', 'refs/remotes/origin/main^{commit}') !== base) {
      throw new Error('The mirror main changed during cloning. Reconfirm the approved commit.');
    }
    git(...seatGit, 'remote', 'set-url', 'origin', origin);
    git(...seatGit, 'config', 'remote.origin.fetch', '+refs/heads/*:refs/remotes/origin/*');
    git(...seatGit, 'config', '--unset', 'remote.origin.tagOpt');
    git(...seatGit, 'branch', '--move', '--', branch);
    git(...seatGit, 'reset', '--hard', '--quiet', base);
  } catch (error) {
    rmSync(directory, { force: true, recursive: true });
    throw error;
  }
  console.log(JSON.stringify({ directory, branch, base, origin }));
} catch (error) {
  console.error(error.status ? 'Git failed while creating the Flip seat.' : error.message);
  process.exitCode = 1;
}
