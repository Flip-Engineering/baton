import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync, spawn, spawnSync } from 'node:child_process';
import { chmodSync, existsSync, mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { delimiter, dirname, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { DatabaseSync } from 'node:sqlite';
import { createOrchestraServer } from '../ui/orchestra/server.mjs';

function fixture() {
  const directory = mkdtempSync(join(tmpdir(), 'baton-orchestra-ui-'));
  const databasePath = join(directory, 'orchestra.db');
  const db = new DatabaseSync(databasePath);
  db.exec(`
    CREATE TABLE sessions (
      id TEXT PRIMARY KEY, parent TEXT, harness TEXT NOT NULL, model TEXT NOT NULL,
      effort TEXT NOT NULL, native TEXT NOT NULL DEFAULT '', observed_harness TEXT NOT NULL DEFAULT '',
      observed_model TEXT NOT NULL DEFAULT '', observed_effort TEXT NOT NULL DEFAULT '',
      workspace TEXT NOT NULL DEFAULT '', branch TEXT NOT NULL DEFAULT '', base TEXT NOT NULL DEFAULT '',
      endpoint TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE session_roles (session TEXT PRIMARY KEY, role TEXT NOT NULL);
    CREATE TABLE executions (session TEXT PRIMARY KEY, id TEXT, mode TEXT, phase TEXT, status TEXT);
    CREATE TABLE turns (id TEXT PRIMARY KEY, worker TEXT, event TEXT);
    CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT, sender TEXT, recipient TEXT,
      kind TEXT, body TEXT, receipt TEXT);
    CREATE TABLE message_reads (attempt TEXT, message TEXT, recipient TEXT, native TEXT, identity TEXT,
      handled TEXT, PRIMARY KEY(attempt,identity,message));
    CREATE TABLE session_stops (session TEXT PRIMARY KEY, id TEXT, outcome TEXT, attempt TEXT, report_id TEXT);
    CREATE TABLE ensembles (id TEXT PRIMARY KEY, owner TEXT, coupling TEXT);
    CREATE TABLE ensemble_members (ensemble TEXT, session TEXT);
    CREATE TABLE sections (ensemble TEXT, id TEXT, capability TEXT);
    CREATE TABLE section_members (ensemble TEXT, section TEXT, session TEXT);
    CREATE TABLE native_changes (
      change_id INTEGER PRIMARY KEY AUTOINCREMENT, recorded_at TEXT NOT NULL,
      entity TEXT NOT NULL, entity_id TEXT NOT NULL, session_id TEXT NOT NULL,
      operation TEXT NOT NULL, kind TEXT NOT NULL, summary TEXT NOT NULL
    );
    CREATE TABLE native_requests (
      id TEXT PRIMARY KEY NOT NULL, worker TEXT NOT NULL, parent TEXT NOT NULL, attempt TEXT NOT NULL,
      native_id TEXT NOT NULL, method TEXT NOT NULL, event TEXT NOT NULL, reply TEXT,
      written INTEGER NOT NULL DEFAULT 0, closed TEXT, UNIQUE(attempt, native_id)
    );
    CREATE TRIGGER ui_request_insert AFTER INSERT ON native_requests
    BEGIN
      INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
      VALUES (strftime('%Y-%m-%dT%H:%M:%fZ','now'),'native-request',NEW.id,NEW.worker,'insert',
        'native-request',NEW.method || ' request recorded');
    END;
    CREATE TRIGGER ui_request_update AFTER UPDATE ON native_requests
    WHEN OLD.reply IS NOT NEW.reply OR OLD.written IS NOT NEW.written OR OLD.closed IS NOT NEW.closed
    BEGIN
      INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
      VALUES (strftime('%Y-%m-%dT%H:%M:%fZ','now'),'native-request',NEW.id,NEW.worker,'update',
        'native-request',NEW.method || CASE WHEN NEW.reply IS NOT OLD.reply THEN ' response stored'
          WHEN NEW.written IS NOT OLD.written THEN ' response written' ELSE ' request closed' END);
    END;
    CREATE TRIGGER ui_request_delete AFTER DELETE ON native_requests
    BEGIN
      INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
      VALUES (strftime('%Y-%m-%dT%H:%M:%fZ','now'),'native-request',OLD.id,OLD.worker,'delete',
        'native-request',OLD.method || ' request removed');
    END;
    CREATE TRIGGER ui_execution_change AFTER UPDATE ON executions
    BEGIN
      INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
      VALUES (strftime('%Y-%m-%dT%H:%M:%fZ','now'),'execution',NEW.session,NEW.session,'update',
        'execution',NEW.phase || ' ' || NEW.status);
    END;
    CREATE TRIGGER ui_message_change AFTER INSERT ON messages
    BEGIN
      INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
      VALUES (strftime('%Y-%m-%dT%H:%M:%fZ','now'),'message',NEW.id,NEW.recipient,'insert',
        'message:' || NEW.kind,NEW.kind || ' from ' || NEW.sender);
    END;
    CREATE TRIGGER ui_read_change AFTER INSERT ON message_reads
    BEGIN
      INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
      VALUES (strftime('%Y-%m-%dT%H:%M:%fZ','now'),'message',NEW.message,NEW.recipient,'update',
        'read','read');
    END;
    CREATE TRIGGER ui_ensemble_update AFTER UPDATE OF coupling ON ensembles
    WHEN OLD.coupling IS NOT NEW.coupling
    BEGIN
      INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
      VALUES (strftime('%Y-%m-%dT%H:%M:%fZ','now'),'ensemble',NEW.id,NEW.owner,'update',
        'ensemble',NEW.coupling);
    END;
    CREATE TRIGGER ui_membership_delete AFTER DELETE ON ensemble_members
    BEGIN
      INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
      VALUES (strftime('%Y-%m-%dT%H:%M:%fZ','now'),'membership',OLD.ensemble,OLD.session,'delete',
        'membership',OLD.ensemble);
    END;
    CREATE TRIGGER ui_ensemble_delete AFTER DELETE ON ensembles
    BEGIN
      INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
      VALUES (strftime('%Y-%m-%dT%H:%M:%fZ','now'),'ensemble',OLD.id,OLD.owner,'delete',
        'ensemble','deleted');
    END;
    INSERT INTO sessions(id,parent,harness,model,effort,workspace,branch,base,endpoint)
      VALUES ('root',NULL,'codex','configured/root','high','/root','main','base',''),
             ('child','root','muse','configured/child','medium','/child','work','base','["node","endpoint"]'),
             ('grandchild','child','omp','configured/grandchild','high','/grandchild','nested','base',''),
             ('sibling','root','codex','configured/sibling','low','/sibling','other','base',''),
             ('external','sibling','codex','configured/external','low','/external','other','base','');
    INSERT INTO session_roles VALUES ('root','conductor'),('child','conductor'),('grandchild','player'),('sibling','player');
    INSERT INTO executions VALUES ('child','attempt-1','direct','running','');
    INSERT INTO native_requests(id,worker,parent,attempt,native_id,method,event)
      VALUES ('req-1','grandchild','child','attempt-1','native-req-1','input','{"id":"native-req-1","method":"input"}');
    INSERT INTO messages(id,sender,recipient,kind,body) VALUES
      ('pending-1','root','child','task','pending input body');
    INSERT INTO ensembles VALUES ('shared-ensemble','external','tight');
    INSERT INTO ensemble_members VALUES ('shared-ensemble','child'),('shared-ensemble','external');
    INSERT INTO sections VALUES ('shared-ensemble','shared-section','fixture capability');
    INSERT INTO section_members VALUES ('shared-ensemble','shared-section','child'),
      ('shared-ensemble','shared-section','external'),
      ('shared-ensemble','shared-section','orphan');
    INSERT INTO ensemble_members VALUES ('shared-ensemble','orphan');
  `);
  db.close();
  return { directory, databasePath };
}

function commitNotifications(generation = 'owner-1') {
  const subscribers = new Set();
  return {
    subscribeCommittedChanges: async ({ afterCursor, onNotice }) => {
      const subscriber = { onNotice };
      subscribers.add(subscriber);
      return {
        ready: true,
        generation,
        cursor: afterCursor,
        close: () => subscribers.delete(subscriber),
      };
    },
    committed: (cursor = '') => {
      for (const subscriber of subscribers) subscriber.onNotice({ kind: 'commit', cursor });
    },
    generationChanged: (next) => {
      for (const subscriber of subscribers) {
        subscriber.onNotice({ kind: 'generation', generation: next });
      }
    },
    lost: () => {
      for (const subscriber of subscribers) subscriber.onNotice({ kind: 'lost' });
    },
  };
}

function listen(server) {
  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.once('listening', async () => {
      const address = server.address();
      resolve(`http://127.0.0.1:${address.port}`);
    });
  });
}

function close(server) {
  return new Promise((resolve) => {
    server.close(resolve);
    server.closeAllConnections();
  });
}

test('scientific overview and actor reads preserve authored numeric source text', async (t) => {
  const f = fixture();
  const db = new DatabaseSync(f.databasePath);
  db.exec('CREATE TABLE knowledge_v1 (id TEXT PRIMARY KEY)');
  db.close();
  const quantityText = '{"integer":9007199254740993,"decimal":0.123456789012345678901234567890,"array":[1e3,-0]}';
  const recordsText = '[{"schemaVersion":1,"schemaId":"urn:baton:knowledge:schema:1",'
    + '"id":"measured-quantity","kind":"observation","author":"child",'
    + '"statement":"Measured quantities retain their recorded precision.","details":' + quantityText + '}]';
  const answer = join(f.directory, 'scientific-answer.json');
  writeFileSync(answer, recordsText);
  const coordinator = join(f.directory, 'scientific-coordinator');
  writeFileSync(coordinator, '#!' + process.execPath + '\n'
    + 'const fs = require("node:fs");\n'
    + 'if (process.argv[3] !== "knowledge-scope") process.exit(1);\n'
    + 'process.stdout.write(fs.readFileSync(' + JSON.stringify(answer) + ', "utf8"));\n');
  chmodSync(coordinator, 0o755);
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root',
    baton2Executable: coordinator });
  t.after(async () => { await close(server); rmSync(f.directory, { recursive: true, force: true }); });
  const base = await listen(server);
  for (const path of ['/orchestra/knowledge/overview?scope=all', '/orchestra/knowledge?actor=child']) {
    const response = await fetch(base + path);
    assert.equal(response.status, 200);
    const text = await response.text();
    assert.ok(text.includes(quantityText), text);
    const parsed = KnowledgeJSON.parse(text);
    const record = parsed.scientific.nodes[0];
    assert.equal(typeof record.details.integer, 'number');
    assert.equal(typeof record.details.decimal, 'number');
    assert.equal(KnowledgeJSON.numberSource(record.details, 'integer', record.details.integer), '9007199254740993');
    assert.equal(KnowledgeJSON.numberSource(record.details, 'decimal', record.details.decimal), '0.123456789012345678901234567890');
    if (path.includes('?actor=')) assert.equal(parsed.scientific.authored[0].id, record.id);
  }
});

test('snapshot binds a selected subtree to the reader and preserves recorded unknowns', async (t) => {
  const f = fixture();
  const notifications = commitNotifications();
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root',
    subscribeCommittedChanges: notifications.subscribeCommittedChanges });
  t.after(async () => { await close(server); rmSync(f.directory, { recursive: true, force: true }); });
  const base = await listen(server);

  const page = await fetch(base, { redirect: 'manual' });
  assert.equal(page.status, 302);
  assert.match(page.headers.get('location'), /^\/?\?api=http%3A%2F%2F127\.0\.0\.1%3A/);

  const response = await fetch(`${base}/orchestra/snapshot?subject=child&since=0`);
  assert.equal(response.status, 200);
  const snapshot = await response.json();
  assert.equal(snapshot.contractVersion, 1);
  assert.equal(snapshot.selection.rule, 'parent-owner-member-routes-v1');
  assert.deepEqual(snapshot.players.map((player) => player.id), ['child', 'grandchild']);
  assert.equal(snapshot.players[0].model, 'configured/child');
  assert.equal(snapshot.players[0].observedModel, '');
  assert.equal(snapshot.players[0].actualProcess, 'unknown');
  assert.equal(snapshot.players[0].liveReceiver, null);
  assert.equal(snapshot.players[0].endpointRegistered, true);
  assert.equal(snapshot.players[0].pendingCount, 1);
  assert.deepEqual(snapshot.ensembles[0].members, ['child']);
  assert.equal(snapshot.ensembles[0].owner, null);
  assert.deepEqual(snapshot.ensembles[0].sections[0].members, ['child']);

  const denied = await fetch(`${base}/orchestra/snapshot?subject=external&since=0`);
  assert.equal(denied.status, 403);
});

test('snapshot serves ordinary databases before native requests are recorded', async (t) => {
  const f = fixture();
  const db = new DatabaseSync(f.databasePath);
  db.exec('DROP TABLE native_requests');
  db.close();
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root' });
  t.after(async () => { await close(server); rmSync(f.directory, { recursive: true, force: true }); });
  const base = await listen(server);

  const response = await fetch(`${base}/orchestra/snapshot?subject=child`);
  assert.equal(response.status, 200);
  const snapshot = await response.json();
  const byId = new Map(snapshot.players.map((player) => [player.id, player]));
  assert.deepEqual([...byId.keys()], ['child', 'grandchild']);
  assert.equal(byId.get('child').currentAction.kind, 'execution');
  assert.equal(byId.get('child').currentAction.label, 'running');
  assert.equal(byId.get('child').pendingSample[0].id, 'pending-1');
  assert.equal(byId.get('grandchild').currentAction, null);
});

test('event endpoint stays unavailable when the canonical owner has no subscription source', async (t) => {
  const f = fixture();
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root' });
  t.after(async () => { await close(server); rmSync(f.directory, { recursive: true, force: true }); });
  const base = await listen(server);
  const response = await fetch(`${base}/orchestra/events?subject=root&since=0`);
  assert.equal(response.status, 503);
  assert.deepEqual(await response.json(), { error: 'native-owner-subscription-unavailable' });
});

test('project resume retains a spawn failure and leaves the recorded input available', async (t) => {
  const space = fixture();
  const server = createOrchestraServer({ databasePath: space.databasePath, reader: 'root',
    baton2Executable: join(space.directory, 'missing-coordinator') });
  t.after(async () => { await close(server); rmSync(space.directory, { recursive: true, force: true }); });
  const base = await listen(server);
  const form = await fetch(`${base}/orchestra/resume`, {
    method: 'POST', headers: { 'content-type': 'text/plain' },
    body: JSON.stringify({ session: 'child' }),
  });
  assert.equal(form.status, 415);
  const response = await fetch(`${base}/orchestra/resume`, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ session: 'child' }),
  });
  assert.equal(response.status, 503);
  const failed = await response.json();
  assert.equal(failed.execution.error.code, 'ENOENT');
  assert.equal(failed.execution.signal, null);
  const snapshot = await fetch(`${base}/orchestra/snapshot?subject=child`);
  assert.equal(snapshot.status, 200);
  assert.equal((await snapshot.json()).players[0].pendingCount, 1);
  const input = new DatabaseSync(space.databasePath, { readOnly: true });
  assert.equal(input.prepare('SELECT receipt FROM messages WHERE id=?').get('pending-1').receipt, null);
  input.close();
});

test('event endpoint requires a ready owner subscription with a durable cursor', async (t) => {
  const f = fixture();
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root',
    subscribeCommittedChanges: async () => ({ generation: 'owner-1', close() {} }) });
  t.after(async () => { await close(server); rmSync(f.directory, { recursive: true, force: true }); });
  const base = await listen(server);
  const response = await fetch(`${base}/orchestra/events?subject=child&since=0`);
  assert.equal(response.status, 503);
  assert.deepEqual(await response.json(), { error: 'native-owner-subscription-unavailable' });
});

test('a stale owner gap flag does not close a stream with a valid durable position', async (t) => {
  const f = fixture();
  const notifications = commitNotifications();
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root',
    subscribeCommittedChanges: async (args) => ({
      ...await notifications.subscribeCommittedChanges(args), gap: true,
    }) });
  t.after(async () => { await close(server); rmSync(f.directory, { recursive: true, force: true }); });
  const base = await listen(server);
  const snapshot = await (await fetch(`${base}/orchestra/snapshot?subject=child&since=0`)).json();
  const response = await fetch(`${base}/orchestra/events?subject=child&since=${snapshot.cursor}`);
  assert.equal(response.status, 200);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let frames = decoder.decode((await reader.read()).value);
  const writer = new DatabaseSync(f.databasePath);
  writer.exec("UPDATE executions SET phase='exited',status='exit 0' WHERE session='child';");
  writer.close();
  notifications.committed();
  while (!frames.includes('exited exit 0')) {
    const { done, value } = await reader.read();
    if (done) break;
    frames += decoder.decode(value, { stream: true });
  }
  assert.match(frames, /event: hello/);
  assert.match(frames, /event: player/);
  assert.match(frames, /event: transition[\s\S]*exited exit 0/);
  assert.match(frames, /"status":"exit 0"/);
  assert.doesNotMatch(frames, /event: gap/);
  await reader.cancel();
});

test('an out-of-scope knowledge change still invalidates the shared overview', async (t) => {
  const f = fixture();
  const notifications = commitNotifications();
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root',
    subscribeCommittedChanges: notifications.subscribeCommittedChanges });
  t.after(async () => { await close(server); rmSync(f.directory, { recursive: true, force: true }); });
  const base = await listen(server);
  const snapshot = await (await fetch(`${base}/orchestra/snapshot?subject=child&since=0`)).json();
  const response = await fetch(`${base}/orchestra/events?subject=child&since=${snapshot.cursor}`);
  assert.equal(response.status, 200);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  await reader.read();
  const writer = new DatabaseSync(f.databasePath);
  writer.exec(`
    CREATE TABLE knowledge (id TEXT PRIMARY KEY, author TEXT, claim TEXT, evidence TEXT, limits TEXT);
    CREATE TABLE knowledge_promotions (id TEXT PRIMARY KEY, finding TEXT, author TEXT,
      source TEXT, destination TEXT, promoted_by TEXT);
    BEGIN;
    INSERT INTO knowledge VALUES ('finding-outside','sibling','Shared outside finding','Observed source','Recorded limits');
    INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
      VALUES (strftime('%Y-%m-%dT%H:%M:%fZ','now'),'knowledge','finding-outside','sibling','insert','knowledge','finding recorded');
    COMMIT;
  `);
  writer.close();
  notifications.committed();
  const readEntity = async (entity) => {
    let frames = '';
    while (!frames.includes(`"entity":"${entity}"`)) {
      const { done, value } = await reader.read();
      if (done) break;
      frames += decoder.decode(value, { stream: true });
    }
    assert.match(frames, /event: transition/);
    assert.ok(frames.includes(`"entity":"${entity}"`));
    assert.match(frames, /"session":""/);
    assert.doesNotMatch(frames, /sibling|external|Shared outside finding/);
  };
  await readEntity('knowledge');
  const overview = await (await fetch(`${base}/orchestra/knowledge/overview?scope=all`)).json();
  assert.deepEqual(overview.findings, [{ id: 'finding-outside', author: 'sibling', kind: 'finding', claim: 'Shared outside finding', evidence: 'Observed source', limits: 'Recorded limits', evidenceMessage: null }]);
  const promotionWriter = new DatabaseSync(f.databasePath);
  promotionWriter.exec(`
    BEGIN;
    INSERT INTO knowledge_promotions VALUES ('promotion-outside','finding-outside','sibling','sibling','external','root');
    INSERT INTO ensembles VALUES ('legacy-group','external','loose');
    INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
      VALUES (strftime('%Y-%m-%dT%H:%M:%fZ','now'),'promotion','promotion-outside','external','insert','promotion','finding shared');
    COMMIT;
  `);
  promotionWriter.close();
  notifications.committed();
  await readEntity('promotion');
  const promoted = await (await fetch(`${base}/orchestra/knowledge/overview?scope=all`)).json();
  assert.equal(promoted.promotions[0].destination, 'external');
  assert.equal(promoted.actors.external.received, 1);
  assert.equal(promoted.promotions[0].sourceKind, 'session');
  assert.equal(promoted.promotions[0].destinationKind, 'session');
  const legacyGroup = await (await fetch(`${base}/orchestra/knowledge/overview?group=legacy-group`)).json();
  assert.deepEqual(legacyGroup.findings, []);
  assert.equal(legacyGroup.groups['legacy-group'].owner, 'external');
  await reader.cancel();
});

test('knowledge graphs expose authored types, cited messages and scoped shared holdings', async (t) => {
  const f = fixture();
  const writer = new DatabaseSync(f.databasePath);
  writer.exec(`
    CREATE TABLE knowledge (id TEXT PRIMARY KEY, author TEXT, claim TEXT, evidence TEXT,
      limits TEXT, kind TEXT DEFAULT 'finding');
    CREATE TABLE knowledge_promotions (id TEXT PRIMARY KEY, finding TEXT, author TEXT,
      source TEXT, destination TEXT, promoted_by TEXT,
      source_kind TEXT DEFAULT 'session', destination_kind TEXT DEFAULT 'session');
    CREATE TABLE knowledge_relations (id TEXT PRIMARY KEY, author TEXT, source TEXT,
      relation TEXT, target TEXT);
    INSERT INTO ensembles VALUES ('review-group','child','tight'),('other-group','child','loose'),('child','root','loose');
    INSERT INTO ensemble_members VALUES ('review-group','child'),('review-group','grandchild');
    INSERT INTO messages(id,sender,recipient,kind,body)
      VALUES ('quota-report','grandchild','child','report','Retained provider quota error.');
    INSERT INTO knowledge VALUES
      ('quota-observation','grandchild','Provider quota error','message:quota-report','One turn','observation'),
      ('quota-correction','grandchild','Process exit differs from provider outcome','run:correction','One run','correction'),
      ('root-decision','root','Use another available account','finding:quota-correction','The observed account','decision'),
      ('outside-local','external','Unshared local finding','run:outside','One run','finding');
    INSERT INTO knowledge_promotions VALUES
      ('to-worker','quota-observation','grandchild','grandchild','child','child','session','session'),
      ('to-group','quota-observation','grandchild','grandchild','review-group','child','session','group'),
      ('to-other','quota-correction','grandchild','grandchild','other-group','child','session','group'),
      ('to-collision','outside-local','external','external','child','root','session','group'),
      ('to-root','quota-observation','grandchild','review-group','root','root','group','session');
    INSERT INTO knowledge_relations VALUES
      ('quota-source','grandchild','message:quota-report','Supports','finding:quota-observation'),
      ('quota-revision','grandchild','quota-correction','Supersedes','finding:quota-observation'),
      ('quota-cause','root','finding:root-decision','BecauseOf','finding:quota-observation');
  `);
  writer.close();
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root' });
  t.after(async () => { await close(server); rmSync(f.directory, { recursive: true, force: true }); });
  const base = await listen(server);
  const read = async (query = '') => (await fetch(`${base}/orchestra/knowledge/overview${query}`)).json();
  const universal = await read();
  assert.deepEqual(universal.scope, { kind: 'universal', id: null, holders: ['root'] });
  assert.deepEqual(universal.findings.map((item) => item.id), ['quota-observation', 'root-decision']);
  assert.equal(universal.findings[0].kind, 'observation');
  assert.deepEqual(universal.findings[0].evidenceMessage, {
    id: 'quota-report', sender: 'grandchild', recipient: 'child', body: 'Retained provider quota error.',
  });
  assert.equal(universal.relations.find((relation) => relation.id === 'quota-source').relation, 'Supports');
  const support = universal.edges.find((edge) => edge.id === 'quota-source');
  assert.equal(support.sourceKind, 'message');
  assert.equal(support.targetKind, 'observation');
  const cited = universal.edges.find((edge) => edge.id === 'citation:quota-observation');
  assert.equal(cited.relation, 'Cited');
  assert.equal(cited.provenance, 'recorded-evidence');
  const observation = universal.nodes.find((node) => node.reference === 'finding:quota-observation');
  assert.equal(observation.evidenceMessage.body, 'Retained provider quota error.');
  const source = universal.nodes.find((node) => node.reference === 'message:quota-report');
  assert.deepEqual(source.deliveryRead, ['delivery', 'quota-report']);
  const unheld = universal.nodes.find((node) => node.reference === 'finding:quota-correction');
  assert.equal(unheld.kind, 'correction');
  assert.equal(unheld.referenceOnly, true);
  assert.equal(unheld.claim, undefined);
  assert.equal(universal.relations.find((edge) => edge.id === 'quota-revision').source, 'quota-correction');
  assert.equal(universal.edges.find((edge) => edge.id === 'quota-revision').source, 'finding:quota-correction');
  assert.equal(universal.edges.find((edge) => edge.id === 'citation:root-decision').targetKind, 'correction');
  const group = await read('?group=review-group');
  assert.deepEqual(group.scope, { kind: 'group', id: 'review-group', holders: ['child'] });
  assert.deepEqual(group.findings.map((item) => item.id), ['quota-observation']);
  assert.deepEqual(group.groups['review-group'], { owner: 'child', coupling: 'tight', received: 1 });
  assert.equal(group.promotions.find((item) => item.id === 'to-group').destinationKind, 'group');
  assert.equal(group.promotions.find((item) => item.id === 'to-root').sourceKind, 'group');
  assert.equal(group.actors['review-group'], undefined);
  const other = await read('?group=other-group');
  assert.deepEqual(other.findings.map((item) => item.id), ['quota-correction']);
  const collision = await read('?group=child');
  assert.deepEqual(collision.findings.map((item) => item.id), ['outside-local']);
  assert.equal(collision.groups.child.owner, 'root');
  const child = await read('?actor=child');
  assert.deepEqual(child.findings.map((item) => item.id), ['quota-observation']);
  assert.equal(child.actors.child.received, 1);
  const worker = await read('?actor=grandchild');
  assert.deepEqual(worker.findings.map((item) => item.kind), ['correction', 'observation']);
  assert.equal(worker.relations.find((relation) => relation.id === 'quota-revision').relation, 'Supersedes');
  const actor = await (await fetch(`${base}/orchestra/knowledge?actor=child`)).json();
  assert.equal(actor.received.length, 1);
  assert.equal(actor.received[0].id, 'to-worker');
  assert.equal(actor.received[0].destinationKind, 'session');
  assert.equal(actor.received[0].kind, 'observation');
  assert.equal(actor.received[0].evidenceMessage.id, 'quota-report');
  assert.deepEqual(actor.nodes.filter((node) => !node.referenceOnly).map((node) => node.reference),
    ['finding:quota-observation']);
  const all = await read('?scope=all');
  assert.deepEqual(all.findings.map((item) => item.id),
    ['outside-local', 'quota-correction', 'quota-observation', 'root-decision']);
});

test('CLI reports its actual URL and exits cleanly when stdin reaches EOF', async (t) => {
  const f = fixture();
  const entry = fileURLToPath(new URL('../ui/orchestra/server.mjs', import.meta.url));
  const child = spawn(process.execPath, [entry, '--database', f.databasePath,
    '--reader', 'root', '--subject', 'child', '--port', '0'],
  { stdio: ['pipe', 'pipe', 'pipe'] });
  const closed = new Promise((resolve) => child.once('close', (code) => resolve(code)));
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  const errors = [];
  child.stderr.on('data', (chunk) => errors.push(String(chunk)));
  t.after(async () => {
    if (child.exitCode === null && child.signalCode === null) child.kill('SIGTERM');
    if (child.exitCode === null && child.signalCode === null) {
      await closed;
    }
    rmSync(f.directory, { recursive: true, force: true });
  });

  const machine = await lines.next();
  assert.equal(machine.done, false, errors.join(''));
  const binding = JSON.parse(machine.value);
  const reportedUrl = await lines.next();
  assert.equal(reportedUrl.done, false, errors.join(''));
  assert.equal(reportedUrl.value, `http://127.0.0.1:${binding.port}/`);
  const page = await fetch(reportedUrl.value, { redirect: 'manual' });
  assert.equal(page.status, 302);
  assert.match(page.headers.get('location'), /subject=child/);

  child.stdin.end();
  const exit = await closed;
  assert.equal(exit, 0, errors.join(''));
});

test('scoped readers receive updates to outside-owned ensembles they can see through membership', async (t) => {
  const f = fixture();
  const notifications = commitNotifications();
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root',
    subscribeCommittedChanges: notifications.subscribeCommittedChanges });
  t.after(async () => { await close(server); rmSync(f.directory, { recursive: true, force: true }); });
  const base = await listen(server);
  const snapshotResponse = await fetch(`${base}/orchestra/snapshot?subject=child&since=0`);
  const snapshot = await snapshotResponse.json();
  const response = await fetch(`${base}/orchestra/events?subject=child&since=${snapshot.cursor}`);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  await reader.read();
  const writer = new DatabaseSync(f.databasePath);
  writer.exec("UPDATE ensembles SET coupling='loose' WHERE id='shared-ensemble';");
  notifications.committed();
  let frame = '';
  while (!frame.includes('event: ensemble')) {
    const chunk = await reader.read();
    if (chunk.done) break;
    frame += decoder.decode(chunk.value);
  }
  assert.match(frame, /event: ensemble/);
  assert.match(frame, /"owner":null/);
  assert.match(frame, /"members":\["child"\]/);
  assert.doesNotMatch(frame, /"owner":"external"/);
  writer.close();
  await reader.cancel();
});

test('membership removal updates the ensemble and the affected player', async (t) => {
  const f = fixture();
  const notifications = commitNotifications();
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root',
    subscribeCommittedChanges: notifications.subscribeCommittedChanges });
  t.after(async () => { await close(server); rmSync(f.directory, { recursive: true, force: true }); });
  const base = await listen(server);
  const snapshot = await (await fetch(`${base}/orchestra/snapshot?subject=child&since=0`)).json();
  const response = await fetch(`${base}/orchestra/events?subject=child&since=${snapshot.cursor}`);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  await reader.read();
  const writer = new DatabaseSync(f.databasePath);
  writer.exec("DELETE FROM ensemble_members WHERE ensemble='shared-ensemble' AND session='child';");
  notifications.committed();
  let frames = '';
  while (!frames.includes('event: transition')) {
    const chunk = await reader.read();
    if (chunk.done) break;
    frames += decoder.decode(chunk.value);
  }
  assert.match(frames, /event: ensemble/);
  assert.match(frames, /"members":\[\]/);
  assert.match(frames, /event: player/);
  assert.match(frames, /"memberEnsembles":\[\]/);
  writer.close();
  await reader.cancel();
});

test('removing a visible ensemble emits a gap for an authoritative snapshot', async (t) => {
  const f = fixture();
  const notifications = commitNotifications();
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root',
    subscribeCommittedChanges: notifications.subscribeCommittedChanges });
  t.after(async () => { await close(server); rmSync(f.directory, { recursive: true, force: true }); });
  const base = await listen(server);
  const snapshot = await (await fetch(`${base}/orchestra/snapshot?subject=child&since=0`)).json();
  const response = await fetch(`${base}/orchestra/events?subject=child&since=${snapshot.cursor}`);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  await reader.read();
  const writer = new DatabaseSync(f.databasePath);
  writer.exec("DELETE FROM ensembles WHERE id='shared-ensemble';");
  notifications.committed();
  const frame = decoder.decode((await reader.read()).value);
  assert.match(frame, /event: gap[\s\S]*ensemble-removed/);
  writer.close();
  await reader.cancel();
});

test('SSE pumps committed rows from owner hints and replays by durable cursor after reconnect', async (t) => {
  const f = fixture();
  const notifications = commitNotifications();
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root',
    subscribeCommittedChanges: notifications.subscribeCommittedChanges });
  t.after(async () => { await close(server); rmSync(f.directory, { recursive: true, force: true }); });
  const base = await listen(server);
  const response = await fetch(`${base}/orchestra/events?subject=root&since=0`);
  assert.equal(response.status, 200);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const first = await reader.read();
  assert.match(decoder.decode(first.value), /event: hello/);
  const hello = decoder.decode(first.value).match(/"generation":"([^"]+)"/);
  assert.equal(hello?.[1], 'owner-1');

  const writer = new DatabaseSync(f.databasePath);
  writer.exec("INSERT INTO messages(id,sender,recipient,kind,body) VALUES ('outside-scope','root','orphan','guidance','private sibling input');");
  notifications.committed();
  let cursorOnly = '';
  while (!cursorOnly.includes('event: cursor')) {
    const chunk = await reader.read();
    if (chunk.done) break;
    cursorOnly += decoder.decode(chunk.value);
  }
  assert.match(cursorOnly, /event: cursor/);
  assert.doesNotMatch(cursorOnly, /outside-scope|private sibling input|external/);
  writer.exec("INSERT INTO messages(id,sender,recipient,kind,body) VALUES ('pending-2','root','child','guidance','new input');");
  notifications.committed();
  let messageEvents = '';
  while (!messageEvents.includes('guidance from root')) {
    const chunk = await reader.read();
    if (chunk.done) break;
    messageEvents += decoder.decode(chunk.value);
  }
  assert.match(messageEvents, /event: pending/);
  assert.match(messageEvents, /"unreadCount":2/);
  assert.match(messageEvents, /"at":"\d{4}-\d\d-\d\dT/);
  assert.match(messageEvents, /guidance from root/);
  writer.exec("INSERT INTO message_reads(attempt,message,recipient,native,identity) VALUES('fixture','pending-2','child','native','fixture');");
  notifications.committed();
  let receiptEvents = '';
  while (!receiptEvents.includes('"unreadCount":1')) {
    const chunk = await reader.read();
    if (chunk.done) break;
    receiptEvents += decoder.decode(chunk.value);
  }
  assert.match(receiptEvents, /event: pending/);
  assert.match(receiptEvents, /"unreadCount":1/);
  const beforeRollback = await fetch(`${base}/orchestra/snapshot?subject=root&since=0`);
  const beforeRollbackCursor = (await beforeRollback.json()).cursor;
  writer.exec("BEGIN; UPDATE executions SET phase='exited', status='exit 1' WHERE session='child'; ROLLBACK;");
  const rolledBack = await fetch(`${base}/orchestra/snapshot?subject=root&since=0`);
  assert.equal((await rolledBack.json()).cursor, beforeRollbackCursor);
  writer.exec("UPDATE executions SET phase='exited', status='exit 1' WHERE session='child';");
  notifications.committed();
  writer.close();

  let text = '';
  while (!text.includes('exited exit 1')) {
    const chunk = await reader.read();
    if (chunk.done) break;
    text += decoder.decode(chunk.value);
  }
  assert.match(text, /event: player/);
  assert.match(text, /event: transition/);
  assert.match(text, /exited exit 1/);
  assert.match(text, /"status":"exit 1"/);
  await reader.cancel();

  const replay = await fetch(`${base}/orchestra/events?subject=root&since=${beforeRollbackCursor}&generation=owner-1`);
  assert.equal(replay.status, 200);
  const replayReader = replay.body.getReader();
  let replayText = '';
  while (!replayText.includes('exited exit 1')) {
    const chunk = await replayReader.read();
    if (chunk.done) break;
    replayText += decoder.decode(chunk.value);
  }
  assert.match(replayText, /exited exit 1/);
  await replayReader.cancel();

  const generationResponse = await fetch(`${base}/orchestra/events?subject=root&since=${beforeRollbackCursor}&generation=owner-1`);
  const generationReader = generationResponse.body.getReader();
  await generationReader.read();
  notifications.generationChanged('owner-2');
  const generationFrame = decoder.decode((await generationReader.read()).value);
  assert.match(generationFrame, /event: gap[\s\S]*owner-generation-changed/);
  await generationReader.cancel();

  const lostResponse = await fetch(`${base}/orchestra/events?subject=root&since=${beforeRollbackCursor}&generation=owner-1`);
  const lostReader = lostResponse.body.getReader();
  await lostReader.read();
  notifications.lost();
  const lostFrame = decoder.decode((await lostReader.read()).value);
  assert.match(lostFrame, /event: gap[\s\S]*owner-notification-lost/);
  await lostReader.cancel();

  const prunedWriter = new DatabaseSync(f.databasePath);
  prunedWriter.exec('DELETE FROM native_changes WHERE change_id < (SELECT max(change_id) FROM native_changes);');
  notifications.committed();
  prunedWriter.close();
  const staleSnapshot = await fetch(`${base}/orchestra/snapshot?subject=root&since=1`);
  assert.equal((await staleSnapshot.json()).selection.gap, true);
  const staleStream = await fetch(`${base}/orchestra/events?subject=root&since=1`);
  assert.match(await staleStream.text(), /event: gap[\s\S]*cursor-gap/);

  const gap = await fetch(`${base}/orchestra/snapshot?subject=root&since=99`);
  const gapSnapshot = await gap.json();
  assert.equal(gapSnapshot.selection.gap, true);
  const gapStream = await fetch(`${base}/orchestra/events?subject=root&since=99`);
  assert.match(await gapStream.text(), /event: gap[\s\S]*cursor-gap/);
});

test('old-cursor replay yields to HTTP and SQLite commits and drains every change in order', async (t) => {
  const f = fixture();
  const writer = new DatabaseSync(f.databasePath);
  writer.exec(`
    CREATE TABLE knowledge (id TEXT PRIMARY KEY, author TEXT, claim TEXT, evidence TEXT, limits TEXT);
    CREATE TABLE knowledge_promotions (id TEXT PRIMARY KEY, finding TEXT, author TEXT,
      source TEXT, destination TEXT, promoted_by TEXT);
    WITH RECURSIVE history(n) AS (
      SELECT 1 UNION ALL SELECT n + 1 FROM history WHERE n < 256
    )
    INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
      SELECT '2026-10-09T00:00:00Z','execution','child','child','update','execution',
             'recorded execution ' || n FROM history;
  `);
  const initialIds = writer.prepare('SELECT change_id FROM native_changes ORDER BY change_id')
    .all().map((row) => row.change_id);
  const notifications = commitNotifications();
  const server = createOrchestraServer({ databasePath: f.databasePath, reader: 'root',
    subscribeCommittedChanges: notifications.subscribeCommittedChanges });
  let streamReader;
  t.after(async () => {
    await streamReader?.cancel();
    await close(server);
    writer.close();
    rmSync(f.directory, { recursive: true, force: true });
  });
  const base = await listen(server);
  let emittedCursor = 0;
  let interleaved = false;
  const duringReplay = new Promise((resolve, reject) => {
    server.on('request', (request, response) => {
      if (!request.url.startsWith('/orchestra/events')) return;
      const write = response.write.bind(response);
      response.write = (chunk, ...args) => {
        const frame = String(chunk);
        if (frame.includes('\nevent: transition\n')) {
          emittedCursor = Number(frame.match(/^id: (\d+)/)[1]);
          if (!interleaved) {
            interleaved = true;
            setImmediate(async () => {
              try {
                assert.ok(emittedCursor < initialIds.at(-1), 'replay held the event loop until its final row');
                writer.exec(`
                  BEGIN EXCLUSIVE;
                  UPDATE executions SET phase='exited',status='committed during replay' WHERE session='child';
                  INSERT INTO knowledge VALUES ('during-replay','sibling','Committed shared finding','Source','Limits');
                  INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary)
                    VALUES ('2026-10-09T00:00:01Z','knowledge','during-replay','sibling','insert','knowledge','finding recorded');
                  COMMIT;
                `);
                notifications.committed();
                const [page, knowledge] = await Promise.all([
                  fetch(`${base}/app.js`),
                  fetch(`${base}/orchestra/knowledge/overview?scope=all`),
                ]);
                assert.equal(page.status, 200);
                await page.text();
                assert.equal(knowledge.status, 200);
                assert.equal((await knowledge.json()).findings[0].id, 'during-replay');
                assert.ok(emittedCursor < initialIds.at(-1), 'HTTP completed after the replay drained');
                resolve(writer.prepare('SELECT change_id FROM native_changes ORDER BY change_id')
                  .all().map((row) => row.change_id));
              } catch (error) {
                reject(error);
              }
            });
          }
        }
        return write(chunk, ...args);
      };
    });
  });
  const [response, expectedIds] = await Promise.all([
    fetch(`${base}/orchestra/events?subject=child&since=0`),
    duringReplay,
  ]);
  assert.equal(response.status, 200);
  streamReader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffered = '';
  const transitions = [];
  while (transitions.at(-1)?.id !== expectedIds.at(-1)) {
    const chunk = await streamReader.read();
    assert.equal(chunk.done, false);
    buffered += decoder.decode(chunk.value, { stream: true });
    let boundary;
    while ((boundary = buffered.indexOf('\n\n')) !== -1) {
      const frame = buffered.slice(0, boundary);
      buffered = buffered.slice(boundary + 2);
      if (!frame.includes('\nevent: transition\n')) continue;
      transitions.push({
        id: Number(frame.match(/^id: (\d+)/)[1]),
        data: JSON.parse(frame.split('\ndata: ')[1]),
      });
    }
  }
  assert.deepEqual(transitions.map((transition) => transition.id), expectedIds);
  assert.equal(transitions.at(-2).data.summary, 'exited committed during replay');
  assert.equal(transitions.at(-1).data.entity, 'knowledge');
  assert.equal(transitions.at(-1).data.session, '');
  assert.equal(transitions.at(-1).data.entityId, '');
});

// A delivery that a command started can still write into the fixture.
function removeFixture(binary, databasePath, directory) {
  execFileSync('python3', ['-c', 'import sys, fixture_teardown; fixture_teardown.shut_down(*sys.argv[1:])',
    binary, databasePath, directory], { env: { ...process.env, PYTHONPATH: dirname(fileURLToPath(import.meta.url)) } });
  rmSync(directory, { recursive: true, force: true });
}

test('native coordinator commit is replayed through an injected owner notification contract', async (t) => {
  const directory = mkdtempSync(join(tmpdir(), 'baton-orchestra-native-'));
  const databasePath = join(directory, 'orchestra.db');
  const repository = join(directory, 'repository');
  const workspace = join(directory, 'child-worktree');
  const binary = join(process.cwd(), '.scratch/bend2/baton2');
  const database = new DatabaseSync(databasePath);
  database.close();
  const owner = spawn(binary, ['--instance-owner', databasePath], {
    stdio: ['ignore', 'ignore', 'pipe'],
  });
  const ownerErrors = [];
  owner.on('error', (error) => ownerErrors.push(String(error)));
  owner.stderr.on('data', (chunk) => ownerErrors.push(String(chunk)));
  const ownerClosed = new Promise((resolve) => {
    owner.once('close', (code, signal) => resolve({ code, signal }));
  });
  const notifications = commitNotifications();
  const native = (...args) => {
    const value = execFileSync(binary, [databasePath, ...args], { encoding: 'utf8' });
    notifications.committed();
    return value;
  };
  let reader;
  let server;
  t.after(async () => {
    if (reader) await reader.cancel().catch(() => {});
    if (server) await close(server);
    execFileSync(binary, ['--instance-shutdown', databasePath], { encoding: 'utf8' });
    const stopped = await ownerClosed;
    assert.deepEqual(stopped, { code: 0, signal: null }, ownerErrors.join(''));
    removeFixture(binary, databasePath, directory);
  });
  let ownerReadiness;
  while (!ownerReadiness) {
    const result = spawnSync(binary, [databasePath, 'owner-status'], {
      encoding: 'utf8',
    });
    if (result.error) throw result.error;
    if (result.status === 0 && result.stdout.trim()) ownerReadiness = JSON.parse(result.stdout);
    else if (owner.exitCode !== null || owner.signalCode !== null) {
      assert.fail(`native database owner exited before readiness: ${ownerErrors.join('')}`);
    } else await new Promise((resolve) => setTimeout(resolve, 50));
  }
  mkdirSync(repository);
  execFileSync('git', ['-C', repository, 'init', '-q', '-b', 'main']);
  execFileSync('git', ['-C', repository, 'config', 'user.name', 'Orchestra UI native fixture']);
  execFileSync('git', ['-C', repository, 'config', 'user.email', 'ui-fixture@example.invalid']);
  execFileSync('git', ['-C', repository, 'commit', '-q', '--allow-empty', '-m', 'fixture']);
  native('attach', 'root', 'codex', '', '');
  native('role', 'root', 'principal-conductor');
  native('recruit', 'child', 'root', 'muse', 'configured-model', 'low', repository,
    'child-branch', workspace, 'HEAD');

  server = createOrchestraServer({ databasePath, reader: 'root',
    subscribeCommittedChanges: notifications.subscribeCommittedChanges });
  const base = await listen(server);
  const initial = await fetch(`${base}/orchestra/snapshot?subject=child&since=0`);
  const cursor = (await initial.json()).cursor;
  const response = await fetch(`${base}/orchestra/events?subject=child&since=${cursor}`);
  assert.equal(response.status, 200);
  reader = response.body.getReader();
  const decoder = new TextDecoder();
  await reader.read();

  native('message', 'socket-notify', 'root', 'child', 'guidance', 'private message body');
  let frames = '';
  while (!frames.includes('guidance from root')) {
    const chunk = await reader.read();
    if (chunk.done) break;
    frames += decoder.decode(chunk.value);
  }
  assert.match(frames, /event: pending/);
  assert.match(frames, /"pendingCount":1/);
  assert.match(frames, /guidance from root/);
  assert.doesNotMatch(frames, /private message body/);
  await reader.cancel();
});

test('view CLI streams native commits and returns to the original project session', {
  skip: process.env.BATON2_REQUIRE_NATIVE_VIEW !== '1'
    && !existsSync(process.env.BATON2_NATIVE_BINARY
      || join(process.cwd(), '.scratch/bend2/baton2')),
}, async (t) => {
  const directory = realpathSync(mkdtempSync(join(tmpdir(), 'baton-orchestra-owner-view-')));
  const databasePath = join(directory, 'orchestra.db');
  const repository = join(directory, 'repository');
  const workspace = join(directory, 'child-worktree');
  const binary = process.env.BATON2_NATIVE_BINARY
    || join(process.cwd(), '.scratch/bend2/baton2');
  assert.ok(existsSync(binary), `native Baton2 binary is missing: ${binary}`);
  const packageRoot = process.env.BATON2_PACKAGE_ROOT;
  if (packageRoot) {
    assert.equal(resolve(binary), resolve(packageRoot, 'bin/baton2'),
      'package asset coverage must launch the packaged Baton2 executable');
  }
  const uiRoot = packageRoot
    ? join(packageRoot, 'libexec/baton2/ui')
    : fileURLToPath(new URL('../ui/orchestra', import.meta.url));
  const serverPath = join(uiRoot, 'server.mjs');
  const adapterPath = join(uiRoot, 'native-owner-subscription.mjs');
  assert.ok(existsSync(serverPath), `view server is missing: ${serverPath}`);
  assert.ok(existsSync(adapterPath), `native owner adapter is missing: ${adapterPath}`);
  const binDirectory = join(directory, 'bin');
  mkdirSync(binDirectory);
  for (const command of ['open', 'xdg-open']) {
    const opener = join(binDirectory, command);
    writeFileSync(opener, '#!/bin/sh\nexit 0\n');
    chmodSync(opener, 0o755);
  }

  mkdirSync(repository);
  const native = (...args) => execFileSync(binary, [databasePath, ...args], {
    encoding: 'utf8',
  });
  const git = (...args) => execFileSync('git', ['-C', repository, ...args]);
  git('init', '-q', '-b', 'main');
  git('config', 'user.name', 'Orchestra owner view fixture');
  git('config', 'user.email', 'owner-view@example.invalid');
  git('commit', '-q', '--allow-empty', '-m', 'fixture');
  native('attach', 'root', 'codex', '', '');
  native('role', 'root', 'principal-conductor');
  native('recruit', 'child', 'root', 'fixture', 'configured-model', 'low', repository,
    'child-branch', workspace, 'HEAD');
  // Keep input pending until the project receiver is attached below.
  native('configure', 'child', 'muse', 'configured-model', 'low', process.execPath,
    join(directory, 'child-native.jsonl'), 'fixture', 'configured-model', 'low');
  native('connect', 'child', '', JSON.stringify([process.execPath, '-e', '']));

  const path = [binDirectory, dirname(process.execPath), process.env.PATH || ''].join(delimiter);
  const view = spawn(binary, [databasePath, 'view', 'child', 'root', '0'], {
    env: { ...process.env, PATH: path },
    detached: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  const viewClosed = new Promise((resolve) => view.once('close', (code) => resolve(code)));
  const viewErrors = [];
  view.stderr.on('data', (chunk) => viewErrors.push(String(chunk)));
  const viewLines = createInterface({ input: view.stdout, crlfDelay: Infinity })[Symbol.asyncIterator]();
  let streamReader;
  t.after(async () => {
    if (streamReader) await streamReader.cancel().catch(() => {});
    if (view.exitCode === null && view.signalCode === null) {
      try { process.kill(-view.pid, 'SIGTERM'); } catch {}
      await viewClosed;
    }
    removeFixture(binary, databasePath, directory);
  });

  let ownerReadiness;
  while (!ownerReadiness) {
    const result = spawnSync(binary, [databasePath, 'owner-status'], {
      encoding: 'utf8',
    });
    if (result.error) throw result.error;
    if (result.status === 0 && result.stdout.trim()) ownerReadiness = JSON.parse(result.stdout);
    else if (view.exitCode !== null || view.signalCode !== null) {
      assert.fail(`view command exited before owner readiness: ${viewErrors.join('')}`);
    } else await new Promise((resolve) => setTimeout(resolve, 50));
  }

  let base;
  for await (const line of viewLines) {
    const match = /^Orchestra live view: (https?:\/\/\S+)$/.exec(line);
    if (match) {
      base = match[1];
      break;
    }
  }
  assert.ok(base, `view command exited before printing its URL: ${viewErrors.join('')}`);
  const pageResponse = await fetch(base);
  assert.equal(pageResponse.status, 200);
  const page = await pageResponse.text();
  const assets = [...page.matchAll(/<(?:script|link)\b[^>]*(?:src|href)="([^"]+)"/g)];
  assert.ok(assets.length, 'the installed view references its interface assets');
  for (const [, path] of assets) {
    const asset = await fetch(new URL(path, base));
    assert.equal(asset.status, 200, `installed interface asset ${path}`);
    assert.ok((await asset.text()).length, `installed interface asset ${path} has content`);
  }
  const snapshotResponse = await fetch(`${base}orchestra/snapshot?subject=child&since=0`);
  assert.equal(snapshotResponse.status, 200);
  const initial = await snapshotResponse.json();
  const response = await fetch(`${base}orchestra/events?subject=child&since=${initial.cursor}`
    + `&generation=${ownerReadiness.generation}`);
  assert.equal(response.status, 200, viewErrors.join(''));
  streamReader = response.body.getReader();
  const decoder = new TextDecoder();
  let pending = '';
  async function readStreamChunk() {
    return streamReader.read();
  }
  async function nextFrame() {
    while (!pending.includes('\n\n')) {
      const chunk = await readStreamChunk();
      assert.equal(chunk.done, false, 'native owner event stream closed before the frame arrived');
      pending += decoder.decode(chunk.value, { stream: true });
    }
    const end = pending.indexOf('\n\n');
    const frame = pending.slice(0, end);
    pending = pending.slice(end + 2);
    return frame;
  }
  const hello = await nextFrame();
  assert.match(hello, /event: hello/);
  assert.match(hello, new RegExp(`"generation":"${ownerReadiness.generation}"`));

  const messageId = 'native-owner-view-message';
  native('message', messageId, 'root', 'child', 'guidance', 'private message body');
  const stored = new DatabaseSync(databasePath, { readOnly: true });
  assert.equal(stored.prepare('SELECT body FROM messages WHERE id=?').get(messageId)?.body,
    'private message body');
  stored.close();

  let frames = '';
  while (!frames.includes('guidance from root')) {
    frames += await nextFrame();
  }
  assert.match(frames, /event: pending/);
  assert.match(frames, /"pendingCount":1/);
  assert.match(frames, /guidance from root/);
  assert.doesNotMatch(frames, /private message body/);

  const project = JSON.parse(native('project', repository));
  const receiver = join(directory, 'project-receiver.mjs');
  writeFileSync(receiver, `import { execFileSync } from 'node:child_process';
const command = ${JSON.stringify([binary, databasePath])};
const message = process.argv.at(-1);
execFileSync(command[0], [...command.slice(1), 'as', 'child', 'read', message]);
`);
  native('connect', 'child', 'saved-project-native', JSON.stringify([process.execPath, receiver]));
  native('attach', 'previous-root', 'muse', 'saved-previous-project-native', '');
  native('role', 'previous-root', 'principal-conductor');
  native('configure', 'previous-root', 'muse', 'configured-model', 'low', process.execPath,
    join(directory, 'previous-native.jsonl'), 'muse', '', '');
  native('receiver', 'previous-root', process.execPath, join(directory, 'previous-native.jsonl'), repository);
  const unfinished = join(workspace, 'unfinished.txt');
  writeFileSync(unfinished, 'Retained project source. λ\n');
  const seeded = new DatabaseSync(databasePath);
  seeded.prepare('INSERT INTO messages(id,sender,recipient,kind,body,receipt) VALUES(?,?,?,?,?,?)')
    .run('project-prior-report', 'child', 'root', 'report', 'Original project report.', 'reviewed');
  seeded.prepare('INSERT INTO messages(id,sender,recipient,kind,body,receipt) VALUES(?,?,?,?,?,?)')
    .run('previous-root-report', 'previous-root', 'root', 'report', 'Previous project conversation report.', 'reviewed');
  seeded.close();
  for (const ident of ['project-prior-report', 'previous-root-report']) {
    native('as', 'root', 'read', ident);
  }

  const priorResponse = await fetch(`${base}orchestra/project-sessions?actor=child`);
  assert.equal(priorResponse.status, 200);
  const prior = await priorResponse.json();
  assert.equal(prior.project.project, project.project);
  assert.equal(prior.project.database, realpathSync(databasePath));
  assert.deepEqual(prior.sessions.map((session) => session.id), ['child', 'previous-root']);
  assert.equal(prior.sessions[1].native, 'saved-previous-project-native');
  assert.equal(prior.sessions[0].native, 'saved-project-native');
  assert.equal(prior.sessions[0].pendingCount, 1);
  assert.equal(prior.sessions[0].latestReportId, 'project-prior-report');
  assert.equal(Object.hasOwn(prior.sessions[0], 'latestReport'), false);
  assert.equal(prior.selected.latestReport, 'Original project report.');
  const earlierRoot = await fetch(`${base}orchestra/project-sessions?actor=previous-root`);
  assert.equal(earlierRoot.status, 200);
  assert.equal((await earlierRoot.json()).selected.latestReport, 'Previous project conversation report.');
  const previous = await fetch(`${base}orchestra/message?id=project-prior-report`);
  assert.equal((await previous.json()).message.body, 'Original project report.');

  const resumeResponse = await fetch(`${base}orchestra/resume`, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ session: 'child' }),
  });
  assert.equal(resumeResponse.status, 200);
  const resumed = await resumeResponse.json();
  assert.equal(resumed.message, messageId);
  assert.equal(resumed.delivery.receipt, null);
  { const check = new DatabaseSync(databasePath);
    assert.equal(check.prepare('SELECT count(*) AS n FROM message_reads WHERE message=?').get(messageId).n, 1);
    check.close(); }
  assert.equal(resumed.latestReportId, 'project-prior-report');
  assert.equal(resumed.latestReport, 'Original project report.');
  const retained = JSON.parse(native('session', 'child'));
  assert.equal(retained.native, 'saved-project-native');
  assert.equal(retained.workspace, workspace);
  assert.equal(existsSync(unfinished), true);

  native('connect', 'child', retained.native, '');
  native('message', 'stopped-project-input', 'root', 'child', 'task', 'Continue after an explicit stop.');
  native('connect', 'child', retained.native, JSON.stringify([process.execPath, receiver]));
  native('stop', 'child', 'project-stop', 'User stopped this project session.');
  const stoppedResponse = await fetch(`${base}orchestra/resume`, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ session: 'child' }),
  });
  assert.equal(stoppedResponse.status, 409);
  const stopped = await stoppedResponse.json();
  assert.equal(stopped.execution.code, 2);
  assert.match(stopped.execution.stderr, /terminally stopped/);
  const stoppedDatabase = new DatabaseSync(databasePath, { readOnly: true });
  assert.equal(stoppedDatabase.prepare('SELECT receipt FROM messages WHERE id=?').get('stopped-project-input').receipt, null);
  assert.equal(stoppedDatabase.prepare('SELECT count(*) AS n FROM message_reads WHERE message=?').get('stopped-project-input').n, 0);
  stoppedDatabase.close();
  const liftedResponse = await fetch(`${base}orchestra/resume`, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ session: 'child', liftStop: true }),
  });
  const lifted = await liftedResponse.json();
  assert.equal(liftedResponse.status, 200, JSON.stringify(lifted));
  assert.equal(lifted.delivery.receipt, null);
  { const check = new DatabaseSync(databasePath);
    assert.equal(check.prepare('SELECT count(*) AS n FROM message_reads WHERE message=?').get('stopped-project-input').n, 1);
    check.close(); }
  assert.equal(JSON.parse(native('session', 'child')).native, retained.native);
  execFileSync(binary, ['--instance-shutdown', databasePath]);
  let shutdownEvents = '';
  let streamClosed = false;
  while (!streamClosed) {
    const chunk = await readStreamChunk();
    streamClosed = chunk.done;
    if (chunk.value) shutdownEvents += decoder.decode(chunk.value);
  }
  assert.match(shutdownEvents, /event: gap/);
  assert.match(shutdownEvents, /owner-notification-lost/);
  assert.equal(streamClosed, true, 'owner shutdown did not close the SSE response');
  streamReader = undefined;
  assert.equal(view.exitCode, null, 'view command exited when its owner stopped');
  const afterShutdown = await fetch(`${base}orchestra/snapshot?subject=child&since=0`);
  assert.equal(afterShutdown.status, 200, 'read-only HTTP server stopped with the owner');
});

test('a held write lock answers recoverably and the view keeps serving', async (t) => {
  // An ordinary writer holds the database while an actor commits. Both routes must
  // answer with a state the page already handles, and the process must survive:
  // the page retries the snapshot and resumes the event connection.
  const space = fixture();
  t.after(() => rmSync(space.directory, { recursive: true, force: true }));
  const server = createOrchestraServer({
    databasePath: space.databasePath,
    reader: 'root',
    subscribeCommittedChanges: commitNotifications().subscribeCommittedChanges,
  });
  const base = await listen(server);
  t.after(() => close(server));

  const healthy = await fetch(`${base}/orchestra/snapshot?subject=child`);
  assert.equal(healthy.status, 200);

  const writer = new DatabaseSync(space.databasePath);
  writer.exec('BEGIN EXCLUSIVE');
  let busySnapshot;
  let busyEvents;
  try {
    busySnapshot = await fetch(`${base}/orchestra/snapshot?subject=child`);
    busyEvents = await fetch(`${base}/orchestra/events?subject=child`);
  } finally {
    writer.exec('ROLLBACK');
    writer.close();
  }

  assert.equal(busySnapshot.status, 503);
  assert.deepEqual(await busySnapshot.json(), { error: 'snapshot-unavailable' });
  assert.equal(busyEvents.status, 503);
  assert.deepEqual(await busyEvents.json(), { error: 'database-busy' });

  const recovered = await fetch(`${base}/orchestra/snapshot?subject=child`);
  assert.equal(recovered.status, 200, 'the view stopped serving after a locked read');
  assert.equal((await recovered.json()).players[0].id, 'child');
});

test('the snapshot names the recorded current action and every stored awaiting', async (t) => {
  const space = fixture();
  t.after(() => rmSync(space.directory, { recursive: true, force: true }));
  const server = createOrchestraServer({ databasePath: space.databasePath, reader: 'root' });
  const base = await listen(server);
  t.after(() => close(server));

  const response = await fetch(`${base}/orchestra/snapshot?subject=child`);
  assert.equal(response.status, 200);
  const snapshot = await response.json();
  const byId = new Map(snapshot.players.map((player) => [player.id, player]));

  // An open recorded native request is what that actor waits on.
  const waiting = byId.get('grandchild');
  assert.equal(waiting.currentAction.kind, 'native-request');
  assert.equal(waiting.currentAction.label, 'input request awaiting response');
  assert.match(waiting.currentAction.at, /^\d{4}-\d{2}-\d{2}T/);

  // The running actor records no open request, so its execution phase is its action.
  const running = byId.get('child');
  assert.equal(running.currentAction.kind, 'execution');
  assert.equal(running.currentAction.label, 'running');

  // The awaiting sample names the stored message itself, not a summary of it.
  assert.equal(running.pendingSample.length, 1);
  assert.equal(running.pendingSample[0].id, 'pending-1');
  assert.equal(running.pendingSample[0].kind, 'task');

  // The tasks map carries the recorded task message behind the action label.
  assert.equal(snapshot.tasks.child.id, 'pending-1');
  assert.equal(snapshot.tasks.child.title, 'pending input body');
  assert.equal(snapshot.tasks.child.status, 'pending');
  assert.match(snapshot.tasks.child.updatedAt, /^\d{4}-\d{2}-\d{2}T/);
  assert.deepEqual(snapshot.providers.child, { name: 'configured/child', status: 'configured' });
});

test('an exited attempt exposes its OMP or Muse provider error at exit zero and clears it for a successful retry', async (t) => {
  const space = fixture();
  t.after(() => rmSync(space.directory, { recursive: true, force: true }));
  const server = createOrchestraServer({ databasePath: space.databasePath, reader: 'root' });
  const base = await listen(server);
  t.after(() => close(server));
  const db = new DatabaseSync(space.databasePath);
  t.after(() => db.close());
  const attempt = 'receive:child:15046:2ea5b54983c5ee60f296033626704637';
  const providerError = {
    role: 'assistant', content: [], stopReason: 'error', errorStatus: 403,
    errorMessage: 'Usage limit reached for 5 hour.',
  };
  db.prepare(`INSERT INTO turns(id, worker, event) VALUES (?, 'child', ?)`).run(attempt,
    JSON.stringify({ type: 'agent_end', isTerminal: true,
      messages: [{ role: 'user', content: [] }, providerError, 'terminal', { usage: {} }] }));
  db.prepare(`UPDATE executions SET id = ?, phase = 'exited', status = 'exit 0'
    WHERE session = 'child'`).run(attempt);

  const snapshot = await (await fetch(`${base}/orchestra/snapshot?subject=child`)).json();
  const execution = snapshot.players.find((player) => player.id === 'child').execution;
  assert.equal(execution.attempt, attempt);
  assert.equal(execution.status, 'exit 0');
  assert.deepEqual(execution.failure, {
    cause: 'provider-failure', eventType: 'agent_end', stopReason: 'error',
    errorStatus: 403, errorMessage: providerError.errorMessage,
  });
  const work = await (await fetch(`${base}/orchestra/work?subject=child`)).json();
  assert.deepEqual(work.execution.failure, execution.failure);

  const retry = 'receive:child:15047:retry';
  db.prepare(`UPDATE executions SET id = ?, phase = 'running', status = ''
    WHERE session = 'child'`).run(retry);
  const running = await (await fetch(`${base}/orchestra/snapshot?subject=child`)).json();
  const runningPlayer = running.players.find((player) => player.id === 'child');
  assert.equal(runningPlayer.lastTurnId, attempt);
  assert.equal(runningPlayer.execution.attempt, retry);
  assert.equal(runningPlayer.execution.failure, null);

  db.prepare(`INSERT INTO turns(id, worker, event) VALUES (?, 'child', ?)`).run(retry,
    JSON.stringify({ type: 'agent_end', isTerminal: true, messages: [providerError,
      { role: 'assistant', stopReason: 'stop', content: [{ type: 'text', text: 'Work completed.' }] },
      { usage: {} }, 'terminal'] }));
  db.prepare(`UPDATE executions SET phase = 'exited', status = 'exit 0' WHERE session = 'child'`).run();
  const completed = await (await fetch(`${base}/orchestra/snapshot?subject=child`)).json();
  const completedPlayer = completed.players.find((player) => player.id === 'child');
  assert.equal(completedPlayer.execution.attempt, retry);
  assert.equal(completedPlayer.execution.status, 'exit 0');
  assert.equal(completedPlayer.execution.failure, null);

  const museAttempt = 'receive:child:15048:muse-failure';
  const museError = 'The provider request failed after task acceptance.';
  db.prepare(`UPDATE sessions SET harness = 'muse' WHERE id = 'child'`).run();
  db.prepare(`INSERT INTO turns(id, worker, event) VALUES (?, 'child', ?)`).run(museAttempt,
    JSON.stringify({ stream: { kind: 'session', id: 'original-muse-native' },
      payload_type: 'run.terminal.failed', payload: { kind: 'run_terminal',
        terminal: 'failed', command_id: 'original-command', text: museError } }));
  db.prepare(`UPDATE executions SET id = ?, phase = 'exited', status = 'exit 0'
    WHERE session = 'child'`).run(museAttempt);
  const museSnapshot = await (await fetch(`${base}/orchestra/snapshot?subject=child`)).json();
  const museExecution = museSnapshot.players.find((player) => player.id === 'child').execution;
  assert.equal(museExecution.attempt, museAttempt);
  assert.equal(museExecution.status, 'exit 0');
  assert.deepEqual(museExecution.failure, {
    cause: 'provider-failure', eventType: 'run_terminal', stopReason: 'failed',
    errorStatus: null, errorMessage: museError,
  });
  const museWork = await (await fetch(`${base}/orchestra/work?subject=child`)).json();
  assert.deepEqual(museWork.execution.failure, museExecution.failure);

  const museRetry = 'receive:child:15049:muse-retry';
  db.prepare(`UPDATE executions SET id = ?, phase = 'running', status = ''
    WHERE session = 'child'`).run(museRetry);
  const museRunning = await (await fetch(`${base}/orchestra/snapshot?subject=child`)).json();
  const museRunningPlayer = museRunning.players.find((player) => player.id === 'child');
  assert.equal(museRunningPlayer.lastTurnId, museAttempt);
  assert.equal(museRunningPlayer.execution.failure, null);
  db.prepare(`INSERT INTO turns(id, worker, event) VALUES (?, 'child', ?)`).run(museRetry,
    JSON.stringify({ stream: { kind: 'session', id: 'original-muse-native' },
      payload_type: 'run.terminal.completed', payload: { kind: 'run_terminal',
        terminal: 'completed', command_id: 'continued-command', text: 'Work continued.' } }));
  db.prepare(`UPDATE executions SET phase = 'exited', status = 'exit 0' WHERE session = 'child'`).run();
  const museCompleted = await (await fetch(`${base}/orchestra/snapshot?subject=child`)).json();
  const museCompletedPlayer = museCompleted.players.find((player) => player.id === 'child');
  assert.equal(museCompletedPlayer.execution.attempt, museRetry);
  assert.equal(museCompletedPlayer.execution.failure, null);
});

test('selected work reads the recorded cursors and complete bodies', async (t) => {
  const space = fixture();
  t.after(() => rmSync(space.directory, { recursive: true, force: true }));
  const server = createOrchestraServer({ databasePath: space.databasePath, reader: 'root' });
  const base = await listen(server);
  t.after(() => close(server));
  const db = new DatabaseSync(space.databasePath);
  t.after(() => db.close());

  // The launch input the running attempt actually included, recorded by cursor.
  db.prepare(`INSERT INTO messages(id,sender,recipient,kind,body)
    VALUES ('launch-1','root','child','guidance','Launch the review pass now')`).run();
  const seq = db.prepare(`SELECT seq FROM messages WHERE id = 'launch-1'`).get().seq;
  db.prepare(`UPDATE executions SET id = ?, phase = 'running' WHERE session = 'child'`)
    .run(`receive:child:${seq}`);
  // A newer pending guidance arrives while that input is still running.
  db.prepare(`INSERT INTO messages(id,sender,recipient,kind,body)
    VALUES ('pending-2','root','child','guidance','Newer guidance while running')`).run();
  // The actor reports its own failure in full.
  db.prepare(`INSERT INTO messages(id,sender,recipient,kind,body)
    VALUES ('report-1','child','root','report','Worker failed: missing fixture input.')`).run();

  const snapshot = await (await fetch(`${base}/orchestra/snapshot?subject=child`)).json();
  const child = snapshot.players.find((player) => player.id === 'child');

  // The receive cursor drives the action label, not the newer pending input.
  assert.equal(child.currentAction.kind, 'execution');
  assert.equal(child.currentAction.label, 'running · guidance input: Launch the review pass now');
  assert.equal(child.pendingSample[0].id, 'pending-2');
  assert.equal(snapshot.tasks.child.id, 'pending-1');
  assert.equal(snapshot.tasks.child.status, 'pending');
  assert.equal(child.latestReportId, 'report-1');

  // The selected read carries complete bodies, never excerpts.
  const work = await (await fetch(`${base}/orchestra/work?subject=child`)).json();
  assert.equal(work.actor, 'child');
  assert.equal(work.task.description, 'pending input body');
  assert.equal(work.input.body, 'Launch the review pass now');
  assert.equal(work.report.body, 'Worker failed: missing fixture input.');

  // The open request keeps its recorded method, event, and transport stage.
  const grandchildWork = await (await fetch(`${base}/orchestra/work?subject=grandchild`)).json();
  assert.equal(grandchildWork.request.method, 'input');
  assert.equal(grandchildWork.request.event, '{"id":"native-req-1","method":"input"}');
  assert.equal(grandchildWork.request.reply, null);
  assert.equal(grandchildWork.request.written, 0);
  assert.equal(grandchildWork.request.closed, null);

  // A recorded read flips the task handling state without rewriting history.
  db.prepare(`INSERT INTO message_reads(attempt,message,recipient,native,identity)
    VALUES ('fixture','pending-1','child','native','fixture')`).run();
  const after = await (await fetch(`${base}/orchestra/snapshot?subject=child`)).json();
  assert.equal(after.tasks.child.status, 'read');
  assert.ok(!after.players.find((player) => player.id === 'child')
    .pendingSample.some((row) => row.id === 'pending-1'));
});

test('awaiting report metadata keeps input counts and complete message bodies readable on demand', async (t) => {
  const space = fixture();
  t.after(() => rmSync(space.directory, { recursive: true, force: true }));
  const server = createOrchestraServer({ databasePath: space.databasePath, reader: 'root' });
  const base = await listen(server);
  t.after(() => close(server));
  const db = new DatabaseSync(space.databasePath);
  t.after(() => db.close());
  db.prepare(`INSERT INTO messages(id,sender,recipient,kind,body)
    VALUES ('support-1','child','root','report','Full supporting body with message:trailing reference.')`).run();
  db.prepare(`INSERT INTO messages(id,sender,recipient,kind,body)
    VALUES ('empty-1','child','root','report','')`).run();
  db.prepare(`INSERT INTO messages(id,sender,recipient,kind,body)
    VALUES ('qa-report-owed','grandchild','child','report','Owed report probe.')`).run();

  const snapshot = await (await fetch(`${base}/orchestra/snapshot?subject=root`)).json();
  const child = snapshot.players.find((player) => player.id === 'child');
  assert.equal(child.pendingCount, 1);
  assert.equal(child.unreadCount, 2);
  assert.deepEqual(child.pendingSample.map((message) => [message.id, message.sender, message.kind]),
    [['qa-report-owed', 'grandchild', 'report'], ['pending-1', 'root', 'task']]);
  assert.match(child.pendingSample[0].at, /^\d{4}-\d{2}-\d{2}T/);
  assert.equal(Object.hasOwn(child.pendingSample[0], 'body'), false);
  const root = snapshot.players.find((player) => player.id === 'root');
  assert.equal(root.pendingCount, 0);
  assert.equal(root.unreadCount, 2);
  assert.deepEqual(root.pendingSample.map((message) => message.id), ['empty-1', 'support-1']);

  const found = await (await fetch(`${base}/orchestra/message?id=support-1`)).json();
  assert.equal(found.message.id, 'support-1');
  assert.equal(found.message.sender, 'child');
  assert.equal(found.message.kind, 'report');
  assert.equal(found.message.body, 'Full supporting body with message:trailing reference.');

  // An empty string remains a stored message body.
  const empty = await (await fetch(`${base}/orchestra/message?id=empty-1`)).json();
  assert.ok(empty.message);
  assert.equal(empty.message.body, '');

  const owed = await (await fetch(`${base}/orchestra/message?id=qa-report-owed`)).json();
  assert.equal(owed.message.sender, 'grandchild');
  assert.equal(owed.message.body, 'Owed report probe.');

  db.prepare(`INSERT INTO session_stops(session, id, outcome, attempt, report_id)
    VALUES ('child', 'stop-child', 'stopped', 'attempt-1', NULL)`).run();
  const stoppedSnapshot = await (await fetch(`${base}/orchestra/snapshot?subject=child`)).json();
  const stopped = stoppedSnapshot.players.find((player) => player.id === 'child');
  assert.equal(stopped.pendingCount, 0);
  assert.equal(stopped.unreadCount, 2);
  assert.deepEqual(stopped.pendingSample.map((message) => [message.id, message.sender, message.kind]),
    [['qa-report-owed', 'grandchild', 'report']]);

  const missing = await (await fetch(`${base}/orchestra/message?id=no-such-message`)).json();
  assert.equal(missing.message, null);

  const unnamed = await fetch(`${base}/orchestra/message`);
  assert.equal(unnamed.status, 400);
});
