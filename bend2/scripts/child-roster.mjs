// Read the same assignment projection that the coordinator adds to native input.
import { execFileSync } from 'node:child_process';

export function childRoster(database, coordinator, session, db) {
  if (!db.prepare("SELECT EXISTS(SELECT 1 FROM sessions WHERE parent=?) OR EXISTS(SELECT 1 FROM messages WHERE sender=? AND kind='succession') AS possible").get(session, session).possible) return '';
  const rows = JSON.parse(execFileSync(coordinator, [database, 'child-roster', session], { encoding: 'utf8', maxBuffer: Infinity }));
  return rows.length ? 'Direct child seats (use baton DATABASE input ASSIGNMENT_ID for full details): ' + JSON.stringify(rows) : '';
}
