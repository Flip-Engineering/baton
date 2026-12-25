// Read the same assignment projection that the coordinator adds to native input.
import { execFileSync } from 'node:child_process';
import { closeSync, fstatSync, openSync, readSync } from 'node:fs';

export function childRoster(database, coordinator, session, db) {
  const { children, succession } = db.prepare(`SELECT EXISTS(SELECT 1 FROM sessions WHERE parent=?) AS children,
    coalesce((SELECT max(seq) FROM messages WHERE sender=? AND kind='succession'
      AND id='succession:'||recipient||':'||sender),0) AS succession`).get(session, session);
  const rows = children || succession
    ? JSON.parse(execFileSync(coordinator, [database, 'child-roster', session], { encoding: 'utf8', maxBuffer: Infinity }))
    : [];
  return {rows, succession};
}

export function rosterText({rows, succession}, previous) {
  // Existing watcher cursors stored only the rows, before there was a succession marker.
  const previousRows = Array.isArray(previous) ? previous : previous?.rows ?? [];
  const before = new Map();
  if (succession === (previous?.succession ?? 0)) {
    for (const row of previousRows) before.set(row.seat, row);
  }
  const visible = rows.map(row => {
    const last = before.get(row.seat);
    return row.assignment == null || (last && last.state === row.state && last.assignment === row.assignment && last.summary === row.summary)
      ? {seat: row.seat, state: row.state} : row;
  });
  return visible.length ? 'Direct child seats (use baton DATABASE child-roster SESSION for current assignments): ' + JSON.stringify(visible) : '';
}

// Read recent delivery records first. Reconnecting adapters share the database's existing delivery log.
export function* recentRosterReceipts(path, type) {
  let fd;
  try { fd = openSync(path, 'r'); } catch (error) {
    if (error.code === 'ENOENT') return;
    throw error;
  }
  try {
    let end = fstatSync(fd).size;
    let suffix = Buffer.alloc(0);
    while (end > 0) {
      const start = Math.max(0, end - 8192);
      const block = Buffer.allocUnsafe(end - start);
      const size = readSync(fd, block, 0, block.length, start);
      const bytes = Buffer.concat([block.subarray(0, size), suffix]);
      const first = start === 0 ? -1 : bytes.indexOf(10);
      if (first >= 0 || start === 0) {
        const lines = bytes.subarray(first + 1).toString('utf8').split('\n');
        for (let i = lines.length - 1; i >= 0; i--) {
          if (!lines[i].startsWith('{')) continue;
          let record;
          try { record = JSON.parse(lines[i]); } catch { continue; }
          if (record?.type === type) yield record;
        }
        suffix = bytes.subarray(0, Math.max(first, 0));
      } else {
        suffix = bytes;
      }
      end = start;
    }
  } finally {
    closeSync(fd);
  }
}
