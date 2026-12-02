#!/usr/bin/env node
// The status rows of every seat database under one or more seat homes, in one
// call. A seat home is a directory of checkouts (for example the worktrees
// directory of a seat user). Each checkout's project database is found the way
// dispatch finds it: the git common directory's baton2/database pointer, else
// baton2/orchestra.db beside it. Each database is read with the coordinator's
// own status command and the current attempt's retained exit record.
import { spawnSync } from 'node:child_process';
import { existsSync, lstatSync, readdirSync, readFileSync, realpathSync, statSync, watch } from 'node:fs';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const runningInBun = Boolean(process.versions.bun);
const SeatDatabase = runningInBun
  ? (await import('bun:sqlite')).Database
  : (await import('node:sqlite')).DatabaseSync;
const readOnly = runningInBun ? { readonly: true } : { readOnly: true };

export const help = `usage: baton seats [--root SEAT_HOME]... [--database DATABASE]... [--table]
       baton seats retire --database DATABASE
Reads every seat database under each SEAT_HOME (its checkouts' project
databases) and each named DATABASE, and prints their status rows as one JSON
array, each row with its database. --table prints one short line per seat:
database, seat, state, blocked cause, newest message to the operator and since
when operator input waits unread. Operator rows are left out.
Retirement records a stop for each open seat, drains its owner, and keeps the
database and transcripts at their current paths.
`;

function commonDirectory(checkout) {
  const run = spawnSync('git', ['-C', checkout, 'rev-parse', '--path-format=absolute', '--show-toplevel', '--git-common-dir'],
    { encoding: 'utf8' });
  if (run.status !== 0) return null;
  const [worktree, common] = run.stdout.trimEnd().split('\n');
  return worktree === realpathSync(checkout) ? common : null;
}

function projectDatabase(common) {
  const pointer = join(common, 'baton2/database');
  if (existsSync(pointer)) {
    const named = readFileSync(pointer, 'utf8').replace(/\n$/, '');
    if (named) return named;
  }
  const local = join(common, 'baton2/orchestra.db');
  return existsSync(local) ? local : null;
}

export function seatDatabases(roots, databases = []) {
  const found = [];
  const add = (path) => {
    if (!path || !existsSync(path)) return;
    const canonical = realpathSync(path);
    if (!found.includes(canonical)) found.push(canonical);
  };
  for (const database of databases) add(resolve(database));
  for (const root of roots) {
    for (const entry of readdirSync(root, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
      if (!entry.isDirectory()) continue;
      const checkout = join(root, entry.name);
      if (!existsSync(join(checkout, '.git'))) continue;
      const common = commonDirectory(checkout);
      if (common) add(projectDatabase(common));
    }
  }
  return found;
}

// A checkout can exist before its Git directory or Baton database. Follow
// those directory entries so a new seat can subscribe before the next timer.
export function watchSeatHomes(roots, change) {
  const watchers = new Map();
  function refresh() {
    const paths = new Set();
    function observe(path, names) {
      paths.add(path);
      if (watchers.has(path)) return;
      try {
        const watcher = watch(path, (event, name) => {
          if (!names || !name || (event === 'rename' && names.includes(name))
              || (event === 'change' && name === 'database')) change();
        });
        watcher.on('error', () => {
          watcher.close();
          watchers.delete(path);
        });
        watchers.set(path, watcher);
      } catch (error) {
        if (error.code !== 'ENOENT') throw error;
      }
    }
    for (const root of roots) {
      observe(root, null);
      for (const entry of readdirSync(root, { withFileTypes: true })) {
        if (!entry.isDirectory()) continue;
        const checkout = join(root, entry.name);
        // Attach the parent before inspecting the child so a creation during
        // this refresh is either visible now or generates another refresh.
        observe(checkout, ['.git']);
        const dotGit = join(checkout, '.git');
        const marker = statSync(dotGit, { throwIfNoEntry: false });
        const common = marker?.isDirectory() ? dotGit : marker && commonDirectory(checkout);
        if (common) {
          observe(common, ['baton2']);
          observe(join(common, 'baton2'), ['orchestra.db', 'database']);
        }
      }
    }
    for (const [path, watcher] of watchers) {
      if (paths.has(path)) continue;
      watcher.close();
      watchers.delete(path);
    }
  }
  return { refresh, close: () => { for (const watcher of watchers.values()) watcher.close(); } };
}

function coordinatorRun(coordinator, args) {
  const env = { ...process.env };
  for (const name of ['BATON_SESSION', 'BATON_DATABASE', 'BATON_ATTEMPT_DIRECTORY', 'CODEX_THREAD_ID']) delete env[name];
  return spawnSync(coordinator, args, { encoding: 'utf8', env, maxBuffer: Infinity });
}

function errorDetail(run) {
  return (run.stderr || run.stdout || run.error?.message || '').trim();
}

function terminalWait(directory) {
  if (!directory) return false;
  const path = join(directory, 'status');
  let text;
  try {
    const file = lstatSync(path);
    // Custody writes a decimal signed C int followed by one newline.
    if (!file.isFile() || file.size > String(0x7fffffff).length + 1) return false;
    text = readFileSync(path, 'utf8');
  } catch (error) {
    if (error.code === 'ENOENT') return false;
    throw error;
  }
  if (!/^\d+\n$/.test(text)) return false;
  const status = Number(text);
  return status <= 0x7fffffff && (status & 0x7f) !== 0x7f && status !== 0xffff;
}

function showNativeEnds(database, rows) {
  const open = rows.filter((row) => row.role !== 'operator' && row.state !== 'ended');
  if (!open.length) return;
  const stored = new SeatDatabase(database, readOnly);
  try {
    const execution = stored.prepare("SELECT directory FROM executions WHERE session=? AND phase='running'");
    for (const row of open) {
      if (terminalWait(execution.get(row.id)?.directory)) row.state = 'ended';
    }
  } finally { stored.close(); }
}

export function seatRows(coordinator, databases) {
  const rows = [];
  for (const database of databases) {
    const run = coordinatorRun(coordinator, [database, 'status']);
    let listed = null;
    try { listed = run.status === 0 ? JSON.parse(run.stdout) : null; } catch { listed = null; }
    if (!Array.isArray(listed)) {
      rows.push({ database, error: { exitCode: run.status, signal: run.signal,
        detail: errorDetail(run) } });
      continue;
    }
    showNativeEnds(database, listed);
    for (const row of listed) if (row.role !== 'operator') rows.push({ database, ...row });
  }
  return rows;
}

function retireDatabase(coordinator, database) {
  function run(...args) {
    const result = coordinatorRun(coordinator, args);
    if (result.status !== 0) throw new Error(errorDetail(result));
    return JSON.parse(result.stdout);
  }
  const seats = run(database, 'status').filter((row) => row.role !== 'operator');
  for (const seat of seats) {
    if (seat.stop?.status === 'custody-missing') {
      throw new Error(`Could not verify that ${seat.id} stopped. ${seat.stop.controlError}`);
    }
    if (!seat.taskCompletion?.ended && !seat.stop) {
      const [outcome] = run(database, 'as', 'operator', 'stop', '--session', seat.id,
        '--reason', 'Operator retired the seat database.');
      if (outcome.status !== 'completed') throw new Error(`Could not stop ${seat.id}. ${outcome.cause || outcome.stderr}`);
      const stop = JSON.parse(outcome.stdout);
      if (stop.status === 'custody-missing') throw new Error(`Could not verify that ${seat.id} stopped. ${stop.controlError}`);
    }
  }
  let owner = run('--instance-shutdown', database);
  if (owner.state !== 'absent') owner = run('--instance-wait', database);
  if (owner.state !== 'absent') throw new Error(`A successor owns ${database}. ${JSON.stringify(owner)}`);
  return { database, state: 'retired' };
}

function cell(value) {
  return value === null || value === undefined || value === '' ? '-' : String(value);
}

export function seatTable(rows) {
  return rows.map((row) => row.error
    ? [row.database, '-', 'unreadable', cell(row.error.detail.split('\n').pop())].join('  ')
    : [row.database, row.id, cell(row.state), cell(row.blockedCause),
      row.operatorLatest ? row.operatorLatest.kind + '@' + row.operatorLatest.committedAt : '-',
      cell(row.operatorWaitingSince)].join('  ')).join('\n') + (rows.length ? '\n' : '');
}

function parse(argv) {
  const options = { roots: [], databases: [], table: false, coordinator: null };
  for (let i = 0; i < argv.length; i++) {
    const flag = argv[i];
    if (flag === 'retire' && i === 2) options.retire = true;
    else if (flag === '--table') options.table = true;
    else if (flag === '--help') options.help = true;
    else if (['--root', '--database', '--coordinator'].includes(flag)) {
      const value = argv[++i];
      if (!value) throw new Error(flag + ' requires a value.');
      if (flag === '--root') options.roots.push(value);
      else if (flag === '--database') options.databases.push(value);
      else options.coordinator = value;
    } else throw new Error('Unknown option: ' + flag + '\n' + help);
  }
  if (options.retire && !options.help && (options.roots.length || options.table || options.databases.length !== 1)) {
    throw new Error('Retirement requires one --database DATABASE.');
  }
  if (!options.help && !options.roots.length && !options.databases.length) {
    throw new Error('Name at least one --root SEAT_HOME or --database DATABASE.\n' + help);
  }
  if (!options.help && !options.coordinator) throw new Error('--coordinator is required.');
  return options;
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  try {
    const options = parse(process.argv.slice(2));
    if (options.help) process.stdout.write(help);
    else if (options.retire) {
      const database = realpathSync(options.databases[0]);
      process.stdout.write(JSON.stringify(retireDatabase(options.coordinator, database)) + '\n');
    }
    else {
      const rows = seatRows(options.coordinator, seatDatabases(options.roots, options.databases));
      process.stdout.write(options.table ? seatTable(rows) : JSON.stringify(rows) + '\n');
    }
  } catch (error) { process.stderr.write('baton seats: ' + error.message + '\n'); process.exitCode = 2; }
}
