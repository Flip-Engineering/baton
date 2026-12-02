// Read the same assignment projection that the coordinator adds to native input.
import { execFileSync } from 'node:child_process';

export function childRoster(database, coordinator, session, db) {
  if (!db.prepare("SELECT EXISTS(SELECT 1 FROM sessions WHERE parent=?) OR EXISTS(SELECT 1 FROM messages WHERE sender=? AND kind='succession') AS possible").get(session, session).possible) return [];
  return JSON.parse(execFileSync(coordinator, [database, 'child-roster', session], { encoding: 'utf8', maxBuffer: Infinity }));
}

export function rosterText(rows, previous = []) {
  const before = new Map(previous.map(row => [row.seat, row]));
  const visible = rows.map(row => {
    const last = before.get(row.seat);
    return row.assignment == null || (last && last.state === row.state && last.assignment === row.assignment && last.summary === row.summary)
      ? {seat: row.seat, state: row.state} : row;
  });
  return visible.length ? 'Direct child seats (use baton DATABASE child-roster SESSION for current assignments): ' + JSON.stringify(visible) : '';
}
