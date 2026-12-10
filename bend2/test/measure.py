"""Exercise the coordination measurement read through the Baton CLI."""
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest

import fixture_teardown


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).absolute()


class Measure(unittest.TestCase):
    def setUp(self):
        work = ROOT / '.scratch/bend2'
        work.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='measure-')
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / 'state.db'
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith('BATON')}
        self.env.update(BATON_DATABASE=str(self.db), BATON_SESSION='lead')
        self.addCleanup(self.shutdown)
        for actor in ('operator', 'lead', 'worker'):
            self.call('attach', actor, 'claude-code', '', '')
        with sqlite3.connect(self.db) as db:
            db.execute('UPDATE sessions SET parent=? WHERE id=?', ('lead', 'worker'))
        self.call('role', 'operator', 'operator')
        self.call('role', 'lead', 'principal-conductor')
        self.call('message', 'task', 'lead', 'worker', 'task', 'Build the selected change.')

    def run_coord(self, *args, **kwargs):
        return subprocess.run([str(EXE), *map(str, args)], env=self.env,
                              text=True, capture_output=True, **kwargs)

    def call(self, *args, **kwargs):
        result = self.run_coord(self.db, *args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def shutdown(self):
        fixture_teardown.shut_down(EXE, self.db, self.db.parent, self.env)

    def rows(self, sql):
        with sqlite3.connect(self.db) as db:
            return db.execute(sql).fetchall()

    def test_answered_and_open_requests_follow_the_retained_messages(self):
        self.call('as', 'worker', 'ask', '--text', 'Which runner?')
        self.call('message', 'guide', 'lead', 'worker', 'guidance', 'Use the Linux runner.')
        self.call('message', 'stuck', 'worker', 'lead', 'blocked', 'The runner refuses the login.')
        self.call('as', 'worker', 'finish', 'Candidate A passed check B.')

        view = self.call('as', 'lead', 'measure')
        total, = self.rows('SELECT count(*) FROM messages')[0]
        self.assertEqual(view['messages'], total)

        answers = {(row['recipient'], row['kind']): row for row in view['answers']}
        question = answers[('lead', 'question')]
        self.assertEqual((question['asked'], question['answered'], question['open']), (1, 1, 0))
        self.assertGreaterEqual(question['answerSecondsMedian'], 0)
        for kind in ('blocked', 'completion-request'):
            row = answers[('lead', kind)]
            self.assertEqual((row['asked'], row['answered'], row['open']), (1, 0, 1))
            self.assertIsNone(row['answerSecondsMedian'])

        open_kinds = [(row['sender'], row['recipient'], row['kind']) for row in view['open']]
        self.assertEqual(open_kinds, [('worker', 'lead', 'blocked'),
                                      ('worker', 'lead', 'completion-request')])
        for row in view['open']:
            self.assertGreaterEqual(row['ageSeconds'], 0)
        self.assertEqual(view['open'][0]['id'], 'stuck')

        # Baton itself may report to the coordinator (an unreadable usage read,
        # input for a session without a receiver), so the expected counts come
        # from the retained messages.
        received = dict(self.rows('SELECT recipient, count(*) FROM messages GROUP BY recipient'))
        senders = dict(self.rows('SELECT recipient, count(DISTINCT sender) FROM messages GROUP BY recipient'))
        self.assertGreaterEqual(received['lead'], 3)
        recipients = {row['id']: row for row in view['recipients']}
        self.assertEqual({key: row['received'] for key, row in recipients.items()}, received)
        self.assertEqual({key: row['senders'] for key, row in recipients.items()}, senders)
        self.assertEqual(recipients['worker']['received'], 2)
        self.assertEqual(view['largestRecipientShare'], round(max(received.values()) / total, 4))

    def test_a_later_message_from_the_recipient_answers_an_open_request(self):
        self.call('message', 'stuck', 'worker', 'lead', 'blocked', 'The runner refuses the login.')
        before = self.call('as', 'lead', 'measure')
        self.assertEqual([row['id'] for row in before['open']], ['stuck'])
        self.call('message', 'reply', 'lead', 'worker', 'guidance', 'Use the second account.')
        after = self.call('as', 'lead', 'measure')
        self.assertEqual(after['open'], [])
        row, = [r for r in after['answers'] if r['kind'] == 'blocked']
        self.assertEqual((row['answered'], row['open']), (1, 0))

    def test_read_seconds_are_present_exactly_when_a_read_is_recorded(self):
        self.call('as', 'worker', 'read', 'task')
        view = self.call('as', 'lead', 'measure')
        reads, = self.rows("SELECT count(*) FROM native_changes WHERE entity='message' "
                           "AND operation='update' AND kind='read'")[0]
        worker, = [row for row in view['recipients'] if row['id'] == 'worker']
        self.assertEqual(worker['readSecondsMedian'] is not None, reads > 0)

    def test_runs_are_empty_without_recorded_executions(self):
        view = self.call('as', 'lead', 'measure')
        self.assertEqual(view['runs']['count'], 0)
        self.assertEqual(view['runs']['abnormalEnds'], 0)
        self.assertEqual(view['ends'], {})

    def test_the_contextual_input_form_reads_the_same_measurements(self):
        self.call('as', 'worker', 'ask', '--text', 'Which runner?')
        direct = self.call('as', 'lead', 'measure')
        contextual = self.call('agent-contextual-input', 'lead', input=json.dumps(['measure']))
        for view in (direct, contextual):
            for row in view['open']:
                row.pop('ageSeconds')
        self.assertEqual(contextual, direct)

    def test_the_read_changes_no_record(self):
        self.call('as', 'worker', 'ask', '--text', 'Which runner?')
        before = self.rows('SELECT count(*), max(change_id) FROM native_changes')
        self.call('as', 'lead', 'measure')
        self.assertEqual(self.rows('SELECT count(*), max(change_id) FROM native_changes'), before)

    def test_arguments_are_refused(self):
        result = self.run_coord(self.db, 'as', 'lead', 'measure', 'extra')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)



T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
WINDOW = 600


def stamp(offset):
    return (T0 + timedelta(seconds=offset)).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def seconds(text):
    return datetime.strptime(text, '%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc).timestamp()


def median(values):
    ordered = sorted(values)
    return ordered[(len(ordered) + 1) // 2 - 1] if ordered else None


def mean(values):
    return sum(values) / len(values) if values else None


class FlowMeasure(unittest.TestCase):
    """Recompute every flow measurement from the raw records in Python."""

    # (offset, sender, recipient, kind, name); a completion-confirmed body
    # names the request by its name.
    MESSAGES = [
        (1, 'operator', 'lead', 'task', 'lead-task'),
        (5, 'lead', 'w1', 'task', 'a1'),
        (120, 'w1', 'lead', 'question', 'q1'),
        (180, 'lead', 'w1', 'guidance', 'g1'),
        (400, 'w1', 'lead', 'completion-request', 'r1'),
        (500, 'lead', 'w1', 'completion-confirmed', 'r1'),
        (595, 'lead', 'w1', 'task', 'a2'),
        (605, 'lead', 'w2', 'task', 'b1'),
        (700, 'w2', 'lead', 'report', 'p1'),
        (900, 'w1', 'lead', 'completion-request', 'r2'),
        (950, 'w2', 'lead', 'completion-request', 'r3'),
        (1000, 'lead', 'w1', 'completion-confirmed', 'r2'),
        (1100, 'lead', 'w2', 'completion-confirmed', 'r3'),
        (1195, 'lead', 'w1', 'task', 'a3'),
        (1205, 'lead', 'w1', 'task', 'a4'),
        (1207, 'lead', 'w2', 'task', 'b2'),
        (1215, 'lead', 'w3', 'task', 'c1'),
        (1250, 'w1', 'lead', 'blocked', 'k1'),
        (1300, 'lead', 'w1', 'guidance', 'g2'),
        (1400, 'w1', 'lead', 'completion-request', 'r4'),
        (1450, 'w3', 'lead', 'completion-request', 'r5'),
        (1500, 'lead', 'w1', 'completion-confirmed', 'r4'),
        (1520, 'w2', 'lead', 'question', 'q2'),
        (1560, 'lead', 'w2', 'guidance', 'g3'),
        (1650, 'w2', 'lead', 'completion-request', 'r6'),
        (1700, 'lead', 'w3', 'completion-confirmed', 'r5'),
        (1720, 'lead', 'w2', 'completion-confirmed', 'r6'),
        (1805, 'lead', 'w1', 'task', 'a5'),
        (1806, 'lead', 'w2', 'task', 'b3'),
        (1808, 'lead', 'w3', 'task', 'c2'),
        (1850, 'w1', 'lead', 'completion-request', 'r7'),
        (1880, 'w2', 'lead', 'completion-request', 'r8'),
        (1900, 'lead', 'w1', 'completion-confirmed', 'r7'),
        (2000, 'lead', 'w2', 'completion-confirmed', 'r8'),
        (2100, 'w3', 'lead', 'report', 'p2'),
        (2300, 'lead', 'operator', 'completion-request', 'r9'),
        (2385, 'w3', 'lead', 'question', 'q3'),
        (2386, 'w2', 'lead', 'blocked', 'k2'),
        (2394, 'lead', 'w1', 'guidance', 'g4'),
    ]
    # Instants at which lead reads every message committed before it.
    LEAD_READS = [130, 410, 720, 960, 1260, 1460, 1530, 1660, 1860, 1890, 2110]
    RUNS = [
        ('w1', 10, 590, 'exit 0'), ('w1', 600, 1190, 'exit 0'), ('w1', 1200, 1790, 'exit 1'),
        ('w1', 1800, 2390, 'exit 0'), ('w2', 610, 1180, 'exit 0'), ('w2', 1210, 1780, 'exit 0'),
        ('w2', 1810, 2380, 'exit 0'), ('w3', 1220, 1770, 'exit 0'), ('w3', 1820, 2370, 'exit 1'),
        ('lead', 1830, 2390, 'exit 0'),
    ]
    # Runs with a `running` change and no later change: (session, start).
    LIVE = [('w1', 2392)]
    ROUTES = {'operator': 'model-o', 'lead': 'model-a', 'w1': 'model-a', 'w2': 'model-a', 'w3': 'model-b'}
    # w1's phase is that of its LIVE run.
    PHASES = {'lead': 'exited', 'w1': 'running', 'w2': 'running', 'w3': 'exited'}

    def setUp(self):
        work = ROOT / '.scratch/bend2'
        work.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='measure-flow-')
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / 'state.db'
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith('BATON')}
        self.env.update(BATON_DATABASE=str(self.db), BATON_SESSION='lead')
        self.addCleanup(self.shutdown)
        for actor in ('operator', 'lead', 'w1', 'w2', 'w3'):
            self.call('attach', actor, 'claude-code', '', '')
        self.call('role', 'operator', 'operator')
        self.call('role', 'lead', 'principal-conductor')
        with sqlite3.connect(self.db) as db:
            self.record(db)

    def record(self, db):
        for session, model in self.ROUTES.items():
            db.execute('UPDATE sessions SET model=? WHERE id=?', (model, session))
        for worker in ('w1', 'w2', 'w3'):
            db.execute('UPDATE sessions SET parent=? WHERE id=?', ('lead', worker))
        for session, phase in self.PHASES.items():
            db.execute("INSERT INTO executions(session,id,mode,directory,phase,status) "
                       "VALUES(?,?,'retained','/work',?,'')", (session, 'x-' + session, phase))
        db.execute("DELETE FROM native_changes WHERE entity IN ('execution','message')")
        self.ids = {}
        for offset, sender, recipient, kind, name in self.MESSAGES:
            ident = f'{name}:{kind}' if kind == 'completion-confirmed' else name
            body = self.ids[name] if kind == 'completion-confirmed' else f'{kind} {name}'
            if kind != 'completion-confirmed':
                self.ids[name] = ident
            db.execute('INSERT INTO messages(id,sender,recipient,kind,body) VALUES(?,?,?,?,?)',
                       (ident, sender, recipient, kind, body))
            db.execute("UPDATE native_changes SET recorded_at=? WHERE entity='message' "
                       "AND operation='insert' AND entity_id=?", (stamp(offset), ident))
        reads = []
        for offset, sender, recipient, kind, name in self.MESSAGES:
            ident = f'{name}:{kind}' if kind == 'completion-confirmed' else name
            if recipient == 'lead':
                instant = next((r for r in self.LEAD_READS if r > offset), None)
                if instant is not None:
                    reads.append((instant, ident, recipient))
            elif recipient != 'operator':
                reads.append((offset + 3, ident, recipient))
        changes = [(t0, 'execution', s, 'update', 'execution', 'running ') for s, t0, t1, end in self.RUNS]
        changes += [(t1, 'execution', s, 'update', 'execution', 'exited ' + end) for s, t0, t1, end in self.RUNS]
        changes += [(t0, 'execution', s, 'update', 'execution', 'running ') for s, t0 in self.LIVE]
        changes += [(t, 'message', ident, 'update', 'read', 'read') for t, ident, recipient in reads]
        for offset, entity, entity_id, operation, kind, summary in sorted(changes, key=lambda c: c[0]):
            session = next((r for t, i, r in reads if i == entity_id), entity_id)
            db.execute('INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary) '
                       'VALUES(?,?,?,?,?,?,?)', (stamp(offset), entity, entity_id, session, operation, kind, summary))

    def run_coord(self, *args, **kwargs):
        return subprocess.run([str(EXE), *map(str, args)], env=self.env,
                              text=True, capture_output=True, **kwargs)

    def call(self, *args, **kwargs):
        result = self.run_coord(self.db, *args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def shutdown(self):
        fixture_teardown.shut_down(EXE, self.db, self.db.parent, self.env)

    def close(self, got, want, places):
        if want is None:
            self.assertIsNone(got)
            return
        self.assertIsNotNone(got)
        self.assertLessEqual(abs(got - want), 10 ** -places + 1e-9 * max(1, abs(want)), (got, want))

    # Independent pass over the raw records.
    def records(self):
        with sqlite3.connect(self.db) as db:
            messages = db.execute('SELECT seq,id,sender,recipient,kind,body FROM messages ORDER BY seq').fetchall()
            changes = db.execute('SELECT change_id,recorded_at,entity,entity_id,operation,kind,summary '
                                 'FROM native_changes ORDER BY change_id').fetchall()
            sessions = db.execute('SELECT id,parent,harness,model FROM sessions').fetchall()
            phases = dict(db.execute('SELECT session,phase FROM executions').fetchall())
        commit, read = {}, {}
        for cid, at, entity, ident, operation, kind, summary in changes:
            if entity == 'message' and operation == 'insert' and ident not in commit:
                commit[ident] = seconds(at)
            if entity == 'message' and operation == 'update' and kind == 'read':
                read[ident] = min(read.get(ident, seconds(at)), seconds(at))
        msgs = [dict(seq=q, id=i, sender=s, recipient=r, kind=k, body=b, t=commit.get(i))
                for q, i, s, r, k, b in messages]
        runs, last = [], {}
        for cid, at, entity, ident, operation, kind, summary in changes:
            if entity != 'execution':
                continue
            prev = last.get(ident)
            if prev and summary.startswith('exited ') and prev[1].startswith('running'):
                runs.append(dict(cid=cid, session=ident, t0=prev[0], t1=seconds(at),
                                 status=summary[7:].strip()))
            last[ident] = (seconds(at), summary)
        byid = {m['id']: m for m in msgs}
        confs = []
        for c in msgs:
            r = byid.get(c['body'])
            if (c['kind'] == 'completion-confirmed' and c['sender'] != c['recipient'] and c['t'] is not None
                    and r and r['kind'] == 'completion-request' and r['sender'] == c['recipient']
                    and r['t'] is not None):
                confs.append(dict(session=r['sender'], seq=c['seq'], t=c['t'], d=c['t'] - r['t']))
        route = {i: (h, m) for i, p, h, m in sessions}
        parent = {i: p for i, p, h, m in sessions}
        return msgs, read, runs, confs, route, parent, phases

    def services(self, msgs, read, runs):
        got = [dict(station=m['recipient'], id=m['id'], t=m['t'], r=read[m['id']], wait=read[m['id']] - m['t'])
               for m in msgs if m['t'] is not None and m['id'] in read and read[m['id']] >= m['t']]
        batches = {}
        for g in got:
            batches.setdefault((g['station'], g['r']), []).append(g)
        service = {}
        for (station, r), members in batches.items():
            ends = [m['t'] for m in msgs if m['sender'] == station and m['t'] is not None and m['t'] > r]
            ends += [r2 for (s2, r2) in batches if s2 == station and r2 > r]
            ends += [run['t1'] for run in runs if run['session'] == station and run['t0'] <= r < run['t1']]
            if ends:
                for g in members:
                    service[(station, g['id'])] = (min(ends) - r) / len(members)
        return got, service

    # Sessions whose latest execution change is `running`: (session, start).
    def live_runs(self):
        with sqlite3.connect(self.db) as db:
            changes = db.execute("SELECT entity_id,recorded_at,summary FROM native_changes "
                                 "WHERE entity='execution' ORDER BY change_id").fetchall()
        last = {}
        for session, at, summary in changes:
            last[session] = (seconds(at), summary)
        return [(session, t) for session, (t, summary) in last.items() if summary.startswith('running')]

    def test_stations_give_utilization_read_cycle_and_wait_by_run_state(self):
        view = self.call('as', 'lead', 'measure', 'stations')
        msgs, read, runs, confs, route, parent, phases = self.records()
        got, service = self.services(msgs, read, runs)
        live = self.live_runs()
        self.assertEqual(live, [(s, float(seconds(stamp(t0)))) for s, t0 in self.LIVE])
        stations = {row['station']: row for row in view['stations']}
        expected = sorted({m['recipient'] for m in msgs if m['t'] is not None})
        self.assertEqual(sorted(stations), expected)
        lead = stations['lead']
        self.assertGreater(lead['served'], 0)
        self.assertGreater(lead['arrivalsInRun'], 0)
        self.assertGreater(lead['arrivalsOutsideRun'], 0)
        self.assertGreater(lead['unread'], 0)
        self.assertIsNotNone(lead['readCycleWaitSeconds'])
        for station in expected:
            row = stations[station]
            times = sorted(m['t'] for m in msgs if m['recipient'] == station and m['t'] is not None)
            gaps = [b - a for a, b in zip(times, times[1:])]
            ea = mean(gaps)
            ca2 = mean([g * g for g in gaps]) / (ea * ea) - 1 if ea else None
            svc = [v for (s, i), v in service.items() if s == station]
            es = mean(svc)
            cs2 = mean([v * v for v in svc]) / (es * es) - 1 if es else None
            mine = [g for g in got if g['station'] == station]
            spans = {}
            for g in mine:
                if (station, g['id']) in service:
                    spans[g['r']] = spans.get(g['r'], 0) + service[(station, g['id'])]
            until = max([times[-1]] + [r + span for r, span in spans.items()])
            rho = sum(spans.values()) / (until - times[0]) if until > times[0] else None
            reads = sorted({g['r'] for g in mine})
            cycles = [b - a for a, b in zip(reads, reads[1:])]
            eg = mean(cycles)
            cycle_wait = mean([c * c for c in cycles]) / (2 * eg) if eg else None

            def in_run(t):
                return (any(r['session'] == station and r['t0'] <= t < r['t1'] for r in runs)
                        or any(s == station and t0 <= t for s, t0 in live))
            inside = [g['wait'] for g in mine if in_run(g['t'])]
            outside = [g['wait'] for g in mine if not in_run(g['t'])]
            waits = [g['wait'] for g in mine]
            self.assertEqual(row['arrivals'], len(times))
            self.assertEqual(row['served'], len(svc))
            self.close(row['arrivalsPerHour'], 3600 / ea if ea else None, 3)
            self.close(row['interarrivalSecondsMean'], ea, 1)
            self.close(row['interarrivalScv'], ca2, 4)
            self.close(row['serviceSecondsMean'], es, 1)
            self.close(row['serviceScv'], cs2, 4)
            self.close(row['utilization'], rho, 4)
            if rho is not None:
                self.assertLessEqual(row['utilization'], 1)
            self.assertEqual(row['read'], len(mine))
            self.assertEqual(row['unread'], len(times) - len(mine))
            self.assertEqual(row['readBatches'], len(reads))
            self.close(row['readCycleSecondsMean'], eg, 1)
            self.close(row['readCycleWaitSeconds'], cycle_wait, 1)
            self.assertEqual(row['arrivalsInRun'], len(inside))
            self.assertEqual(row['arrivalsOutsideRun'], len(outside))
            self.close(row['waitSecondsMeanInRun'], mean(inside), 1)
            self.close(row['waitSecondsMeanOutsideRun'], mean(outside), 1)
            self.close(row['waitSecondsMean'], mean(waits), 1)
            self.close(row['waitSecondsMedian'], median(waits), 1)

    def fit(self, window):
        msgs, read, runs, confs, route, parent, phases = self.records()
        lo = min(r['t0'] for r in runs)
        hi = max(max(r['t1'] for r in runs), max(c['t'] for c in confs))
        points, i = [], 0
        while True:
            start, end = lo + i * window, lo + (i + 1) * window
            n = len({r['session'] for r in runs if r['t0'] < end and r['t1'] > start})
            done = sum(1 for c in confs if start <= c['t'] < end)
            points.append((start, n, done))
            if lo + (i + 1) * window > hi:
                break
            i += 1
        rows = [(n, n / (done * 3600 / window)) for start, n, done in points if n > 0 and done > 0]
        return points, rows

    @staticmethod
    def solve(rows):
        # Normal equations of y = a + b(N-1) + cN(N-1), by Gaussian elimination.
        xs = [(1.0, n - 1.0, n * (n - 1.0), y) for n, y in rows]
        a = [[sum(x[i] * x[j] for x in xs) for j in range(3)] + [sum(x[i] * x[3] for x in xs)]
             for i in range(3)]
        for col in range(3):
            pivot = max(range(col, 3), key=lambda r: abs(a[r][col]))
            a[col], a[pivot] = a[pivot], a[col]
            for r in range(3):
                if r != col:
                    f = a[r][col] / a[col][col]
                    a[r] = [v - f * w for v, w in zip(a[r], a[col])]
        return [a[i][3] / a[i][i] for i in range(3)]

    def test_a_message_committed_in_a_run_without_an_end_counts_in_the_run(self):
        view = self.call('as', 'lead', 'measure', 'stations')
        msgs, read, runs, confs, route, parent, phases = self.records()
        row = next(r for r in view['stations'] if r['station'] == 'w1')
        ended = sum(1 for m in msgs if m['recipient'] == 'w1' and m['id'] in read
                    and any(r['session'] == 'w1' and r['t0'] <= m['t'] < r['t1'] for r in runs))
        self.assertEqual(row['arrivalsInRun'], ended + 1)

    def test_scalability_fits_the_universal_law_on_accepted_work(self):
        view = self.call('as', 'lead', 'measure', 'scalability', str(WINDOW))
        points, rows = self.fit(WINDOW)
        self.assertEqual(view['windowSeconds'], WINDOW)
        self.assertEqual([(p['sessions'], p['accepted']) for p in view['points']],
                         [(n, done) for start, n, done in points])
        self.assertEqual([p['start'] for p in view['points']],
                         [stamp(start - T0.timestamp()) for start, n, done in points])
        self.assertEqual(view['fitted'], len(rows))
        self.assertEqual(view['sessionCounts'], len({n for n, y in rows}))
        self.assertGreaterEqual(view['sessionCounts'], 3)
        self.assertTrue(view['identified'])
        self.assertIsNone(view['reason'])
        a, b, c = self.solve(rows)
        alpha, beta = b / a, c / a
        self.close(view['lambdaPerHour'], 1 / a, 4)
        self.close(view['alpha'], alpha, 6)
        self.close(view['beta'], beta, 6)
        self.close(view['maxThroughputSessions'],
                   ((1 - alpha) / beta) ** 0.5 if beta > 0 and alpha < 1 else None, 2)
        n = [p[1] for p in points if p[1] > 0][-1]
        x = lambda k: k / (a + b * (k - 1) + c * k * (k - 1))
        self.assertEqual(view['atSessions'], n)
        self.close(view['throughputPerHour'], x(n), 4)
        self.close(view['gainPerHour'], x(n + 1) - x(n), 4)
        rms = (sum((y - (a + b * (k - 1) + c * k * (k - 1))) ** 2 for k, y in rows) / len(rows)) ** 0.5
        self.close(view['residualRms'], rms, 4)

    def test_scalability_states_when_the_fit_is_not_identified(self):
        view = self.call('as', 'lead', 'measure', 'scalability')
        points, rows = self.fit(3600)
        self.assertEqual(view['windowSeconds'], 3600)
        self.assertEqual(view['sessionCounts'], len({n for n, y in rows}))
        self.assertLess(view['sessionCounts'], 3)
        self.assertFalse(view['identified'])
        self.assertIn('three distinct session counts', view['reason'])
        for key in ('lambdaPerHour', 'alpha', 'beta', 'maxThroughputSessions', 'gainPerHour'):
            self.assertIsNone(view[key], key)

    def test_checkpoint_interval_follows_young_per_route(self):
        view = self.call('as', 'lead', 'measure', 'checkpoint')
        msgs, read, runs, confs, route, parent, phases = self.records()
        ended = []
        for a in msgs:
            if a['kind'] not in ('task', 'task-assignment') or a['t'] is None:
                continue
            later = [n for n in msgs if n['recipient'] == a['recipient'] and n['kind'] in ('task', 'task-assignment')
                     and n['seq'] > a['seq']]
            limit = min((n['seq'] for n in later), default=None)
            ok = [c['t'] for c in msgs if c['recipient'] == a['recipient'] and c['sender'] != c['recipient']
                  and c['kind'] == 'completion-confirmed' and c['seq'] > a['seq']
                  and (limit is None or c['seq'] < limit)]
            lost = [n['t'] for n in later]
            if ok:
                ended.append((a['recipient'], 1, min(ok) - a['t']))
            elif lost:
                ended.append((a['recipient'], 0, min(lost) - a['t']))
        self.assertIn(0, [s for r, s, d in ended])

        def expect(keep):
            rs = [r for r in runs if keep(r['session'])]
            bad = sum(1 for r in rs if r['status'] != 'exit 0')
            secs = sum(r['t1'] - r['t0'] for r in rs)
            ds = [c['d'] for c in confs if keep(c['session'])]
            m = secs / bad if bad else None
            delta = mean(ds)
            buckets = {}
            for session, success, d in ended:
                if keep(session):
                    k = math.floor(math.log2(max(d, 1.0)))
                    buckets.setdefault(k, []).append(success)
            return dict(runs=len(rs), runSeconds=round(secs), abnormalEnds=bad, M=m, confirmations=len(ds),
                        delta=delta, tau=(2 * delta * m) ** 0.5 if m and delta is not None else None,
                        assignments=[dict(fromSeconds=2 ** k, toSeconds=2 ** (k + 1), ended=len(v),
                                          confirmed=sum(v), share=round(sum(v) / len(v), 4))
                                     for k, v in sorted(buckets.items())])

        def check(row, want):
            for key in ('runs', 'abnormalEnds', 'confirmations', 'assignments'):
                self.assertEqual(row[key], want[key], key)
            self.close(row['runSeconds'], want['runSeconds'], 0)
            self.close(row['secondsPerAbnormalEnd'], want['M'], 0)
            self.close(row['confirmSecondsMean'], want['delta'], 1)
            self.close(row['checkpointSeconds'], want['tau'], 0)

        check(view['overall'], expect(lambda s: True))
        routes = {(row['harness'], row['model']): row for row in view['routes']}
        self.assertIn(('claude-code', 'model-a'), routes)
        self.assertIn(('claude-code', 'model-b'), routes)
        for key, row in routes.items():
            check(row, expect(lambda s, key=key: route[s] == key))

    def test_delegation_gives_garicano_span_over_player_demands(self):
        view = self.call('as', 'lead', 'measure', 'delegation')
        msgs, read, runs, confs, route, parent, phases = self.records()
        got, service = self.services(msgs, read, runs)
        conductors = sorted({p for p in parent.values() if p is not None})
        self.assertEqual([row['conductor'] for row in view['conductors']], conductors)
        for row in view['conductors']:
            c = row['conductor']
            players = [s for s, p in parent.items() if p == c]
            hours = sum(r['t1'] - r['t0'] for r in runs if r['session'] in players) / 3600
            esc = [m['id'] for m in msgs if m['sender'] in players and m['recipient'] == c
                   and m['kind'] in ('question', 'blocked', 'completion-request')]
            svc = [service[(c, i)] for i in esc if (c, i) in service]
            q = len(esc) / hours if hours > 0 else None
            h = mean(svc) / 3600 if svc else None
            self.assertEqual(row['players'], len(players))
            self.assertEqual(row['demands'], len(esc))
            self.assertEqual(row['servedDemands'], len(svc))
            self.close(row['playerRunHours'], hours, 4)
            self.close(row['demandsPerPlayerHour'], q, 4)
            self.close(row['hoursPerDemand'], h, 6)
            self.close(row['span'], 1 / (h * q) if h and q else None, 2)
        self.assertIsNotNone(view['conductors'][0]['span'])

    # The order read against an independent pass that states the product's
    # rule for an open assignment.
    def order_matches_the_records(self):
        view = self.call('as', 'lead', 'measure', 'order')
        msgs, read, runs, confs, route, parent, phases = self.records()
        # A session's assignment is its latest task, guidance, recovery or
        # task-assignment from another session. It is open until a confirmation
        # of the session's latest completion request follows that request, when
        # no assignment came after the request. No session is stopped here.
        def open_assignment(s):
            given = [m['seq'] for m in msgs if m['recipient'] == s and m['sender'] != s
                     and m['kind'] in ('task', 'guidance', 'recovery', 'task-assignment')]
            if not given:
                return False
            asked = [m for m in msgs if m['sender'] == s and m['kind'] == 'completion-request']
            if not asked or asked[-1]['seq'] < max(given):
                return True
            return not any(m['recipient'] == s and m['kind'] == 'completion-confirmed'
                           and m['body'] == asked[-1]['id'] and m['seq'] > asked[-1]['seq'] for m in msgs)
        held = lambda s: open_assignment(s) and phases.get(s) not in ('starting', 'running')
        asks = [m for m in msgs if m['kind'] in ('question', 'blocked', 'completion-request')]
        answered = {a['id']: min((b['t'] for b in msgs if b['sender'] == a['recipient']
                                  and b['recipient'] == a['sender'] and b['seq'] > a['seq']
                                  and b['t'] is not None), default=None) for a in asks}
        waits = {}
        for a in asks:
            if answered[a['id']] is not None:
                waits.setdefault((a['recipient'], a['kind']), []).append(answered[a['id']] - a['t'])
        expected = {}
        for a in asks:
            if answered[a['id']] is not None:
                continue
            cost = int(held(a['sender'])) + sum(1 for s, p in parent.items() if p == a['sender'] and held(s))
            es = median(waits.get((a['recipient'], a['kind']), []))
            index = cost / es if es else None
            expected.setdefault(a['recipient'], []).append((a, cost, es, index))
        for rows in expected.values():
            rows.sort(key=lambda e: (e[3] is None, -(e[3] or 0), e[0]['seq']))
        self.assertEqual([row['recipient'] for row in view['recipients']], sorted(expected))
        for row in view['recipients']:
            want = expected[row['recipient']]
            self.assertEqual([r['id'] for r in row['requests']], [e[0]['id'] for e in want])
            for r, (a, cost, es, index) in zip(row['requests'], want):
                self.assertEqual((r['sequence'], r['sender'], r['kind'], r['costOfDelay']),
                                 (a['seq'], a['sender'], a['kind'], cost))
                self.close(r['expectedServiceSeconds'], es, 1)
                self.close(r['index'], index, 6)
                self.assertGreaterEqual(r['ageSeconds'], 0)
        return view

    def test_order_ranks_open_requests_by_cost_of_delay_over_service_time(self):
        # Worked out by hand from MESSAGES and PHASES. r9, lead's request to the
        # operator, holds lead (lead-task is not confirmed; lead has exited) and
        # w3 (c2 has no request after it; w3 has exited). w2's r8 is confirmed.
        # w1's r7 is confirmed, the guidance g4 after it is a new assignment,
        # and w1 is in the run that began before g4: it holds no work.
        view = self.order_matches_the_records()
        lead = [r['id'] for r in next(x for x in view['recipients'] if x['recipient'] == 'lead')['requests']]
        self.assertEqual(lead, ['q3', 'k2'])
        operator = next(x for x in view['recipients'] if x['recipient'] == 'operator')['requests']
        self.assertEqual(operator[0]['costOfDelay'], 2)
        # When that run of w1 has ended, w1 holds the work g4 gave it.
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE executions SET phase='exited' WHERE session='w1'")
        view = self.order_matches_the_records()
        operator = next(x for x in view['recipients'] if x['recipient'] == 'operator')['requests']
        self.assertEqual(operator[0]['costOfDelay'], 3)

    def test_limits_give_page_cumulative_sums_per_route(self):
        view = self.call('as', 'lead', 'measure', 'limits')
        msgs, read, runs, confs, route, parent, phases = self.records()
        k, h = 0.5, 5.0
        self.assertEqual((view['referenceValue'], view['decisionInterval']), (k, h))
        b = h + 1.166
        arl = lambda d: (math.exp(-2 * d * b) + 2 * d * b - 1) / (2 * d * d)
        self.close(view['averageRunLengthInControl'], 1 / (1 / arl(-k) + 1 / arl(-k)), 1)
        self.close(view['averageRunLengthOneSigmaShift'], 1 / (1 / arl(1 - k) + 1 / arl(-1 - k)), 1)
        series = {}
        for r in sorted(runs, key=lambda r: r['cid']):
            series.setdefault((route[r['session']], 'ends'), []).append(1.0 if r['status'] != 'exit 0' else 0.0)
        for c in sorted(confs, key=lambda c: c['seq']):
            series.setdefault((route[c['session']], 'confirmations'), []).append(c['d'])
        routes = {(row['harness'], row['model']): row for row in view['routes']}
        self.assertEqual(sorted(routes), sorted({key for key, name in series}))
        inside = []
        for (key, name), xs in series.items():
            row = routes[key][name]
            mu = mean(xs)
            sd = mean([(x - mu) ** 2 for x in xs]) ** 0.5
            up, lo, ups, los = 0.0, 0.0, [], []
            for x in xs:
                z = (x - mu) / sd if sd > 0 else 0.0
                up, lo = max(0.0, up + z - k), max(0.0, lo - z - k)
                ups.append(up)
                los.append(lo)
            self.assertEqual(row['count'], len(xs))
            self.close(row['mean'], mu, 4)
            self.close(row['sd'], sd, 4)
            self.assertEqual(len(row['upper']), len(xs))
            for got, want in zip(row['upper'] + row['lower'], ups + los):
                self.close(got, want, 4)
            self.close(row['latest']['value'], xs[-1], 4)
            self.assertEqual(row['latest']['inside'], ups[-1] <= h and los[-1] <= h)
            inside.append(row['latest']['inside'])
        self.assertIn(1.0, series[(('claude-code', 'model-b'), 'ends')])
        self.assertTrue(all(inside))

    # A second and a third task of lead, for the path and yield reads.
    # (offset, sender, recipient, kind, name); EXTRA_READS gives first-read offsets.
    EXTRA = [
        (3000, 'operator', 'lead', 'task', 't2'),
        (3010, 'lead', 'w1', 'task', 'd1'),
        (3020, 'lead', 'w2', 'task', 'e1'),
        (3100, 'w1', 'lead', 'question', 'qa'),
        (3150, 'w1', 'lead', 'completion-request', 'ra'),
        (3200, 'lead', 'w1', 'guidance', 'ga'),
        (3250, 'w2', 'lead', 'completion-request', 'rb'),
        (3300, 'w1', 'lead', 'completion-request', 'rc'),
        (3400, 'lead', 'operator', 'completion-request', 'r10'),
        (3500, 'operator', 'lead', 'task', 't3'),
        (3600, 'lead', 'operator', 'completion-request', 'r11'),
    ]
    EXTRA_READS = {'t2': 3005, 'd1': 3013, 'e1': 3023, 'rc': 3340}

    def extend(self):
        recipients = {name: recipient for offset, sender, recipient, kind, name in self.EXTRA}
        with sqlite3.connect(self.db) as db:
            for offset, sender, recipient, kind, name in self.EXTRA:
                db.execute('INSERT INTO messages(id,sender,recipient,kind,body) VALUES(?,?,?,?,?)',
                           (name, sender, recipient, kind, f'{kind} {name}'))
                db.execute("UPDATE native_changes SET recorded_at=? WHERE entity='message' "
                           "AND operation='insert' AND entity_id=?", (stamp(offset), name))
            for name, offset in self.EXTRA_READS.items():
                db.execute('INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary) '
                           "VALUES(?,'message',?,?,'update','read','read')", (stamp(offset), name, recipients[name]))

    # More tasks of lead after EXTRA: (offset, sender, recipient, kind, name, body or None).
    EDGE = [
        # r12: receipts taken from replies, a wait still open at the Player request, millisecond times.
        (4000, 'operator', 'lead', 'task', 't4', None),
        (4004.5, 'lead', 'operator', 'question', 'qo', None),
        (4010.25, 'lead', 'w3', 'task', 'f1', None),
        (4020.125, 'w3', 'lead', 'report', 'pf', None),
        (4030.375, 'w3', 'lead', 'blocked', 'kf', None),
        (4050, 'w3', 'lead', 'completion-request', 'rf', None),
        (4061.5, 'lead', 'w3', 'completion-confirmed', 'cf', 'rf'),
        (4070.001, 'lead', 'operator', 'completion-request', 'r12', None),
        # r13: a task-assignment as the dispatch, a completion request answered with guidance, a commit
        # time (ri) earlier than that of the message before it.
        (4100, 'operator', 'lead', 'task', 't5', None),
        (4102, 'lead', 'w1', 'task-assignment', 'h1', None),
        (4105, 'operator', 'w1', 'task', 'ho', None),
        (4110, 'w1', 'lead', 'completion-request', 'rg', None),
        (4125, 'lead', 'w1', 'guidance', 'gg', None),
        (4121, 'w2', 'lead', 'completion-request', 'ri', None),
        (4140, 'w1', 'lead', 'completion-request', 'rh', None),
        (4150, 'lead', 'operator', 'completion-request', 'r13', None),
        # r14: a Player request with no dispatch of that Player in the span.
        (4200, 'operator', 'lead', 'task', 't6', None),
        (4210, 'w2', 'lead', 'completion-request', 'rj', None),
        (4220, 'lead', 'operator', 'completion-request', 'r14', None),
        # r15: a session with a Player and no assignment.
        (4300, 'c9', 'operator', 'completion-request', 'r15', None),
        # r16: no read record and no reply for the assignment, the dispatch and the Player request.
        (4400, 'operator', 'lead', 'task-assignment', 't7', None),
        (4410, 'lead', 'w2', 'task', 'j1', None),
        (4430, 'w2', 'lead', 'completion-request', 'rk', None),
        (4460, 'lead', 'operator', 'completion-request', 'r16', None),
    ]
    # (name, reader, offset) in the order recorded. f1 has two read records and the later record is earlier.
    # t4 is read after lead's reply to it, t7 after the dispatch and rk after the request r16.
    EDGE_READS = [('f1', 'w3', 4015), ('f1', 'w3', 4012.25), ('t4', 'lead', 4008), ('t5', 'lead', 4101),
                  ('rh', 'lead', 4143), ('t7', 'lead', 4415), ('rk', 'lead', 4470)]

    def insert(self, db, rows, reads=()):
        for offset, sender, recipient, kind, name, body in rows:
            db.execute('INSERT INTO messages(id,sender,recipient,kind,body) VALUES(?,?,?,?,?)',
                       (name, sender, recipient, kind, body or f'{kind} {name}'))
            db.execute("UPDATE native_changes SET recorded_at=? WHERE entity='message' "
                       "AND operation='insert' AND entity_id=?", (stamp(offset), name))
        for name, reader, offset in reads:
            db.execute('INSERT INTO native_changes(recorded_at,entity,entity_id,session_id,operation,kind,summary) '
                       "VALUES(?,'message',?,?,'update','read','read')", (stamp(offset), name, reader))

    def segments(self, row):
        return [row[key] for key in ('assignmentUnreadSeconds', 'beforeDispatchSeconds', 'dispatchUnreadSeconds',
                                     'playerSeconds', 'waitSeconds', 'resultUnreadSeconds',
                                     'afterLastResultSeconds')]

    def counts(self, view):
        return [view[key] for key in ('withoutAssignment', 'withoutPlayerRequest', 'withoutDispatch',
                                      'adjustedInstants')]

    def test_path_splits_a_request_into_seven_segments(self):
        # Expected values are worked out by hand from MESSAGES, LEAD_READS and EXTRA.
        # r9 (2300): assignment lead-task at 1, first read by lead at 130. The latest Player request before r9
        # is r8 (w2, 1880, read by lead at 1890); the latest task to w2 before it is b3 (1806, read at 1809).
        # w2 asked lead nothing between b3 and r8, so there is no wait. Segments: 130-1, 1806-130, 1809-1806,
        # 1880-1809, 0, 1890-1880, 2300-1890. Slack: w1's latest request r7 at 1850 (30 s), w3's r5 at 1450.
        # Lead sent w2 three tasks in the span (b1, b2, b3), so the 1676 s before b3 hold two earlier rounds.
        first = dict(session='lead', request='r9', assignment='lead-task', player='w2', dispatch='b3',
                     dispatches=3, playerRequest='r8', seconds=2299, waits=0,
                     slack=[dict(player='w1', seconds=30), dict(player='w3', seconds=430)])
        view = self.call('as', 'lead', 'measure', 'path')
        self.assertEqual(len(view['paths']), 1)
        self.assertEqual(self.counts(view), [0, 0, 0, 0])
        row = view['paths'][0]
        self.assertEqual(self.segments(row), [129, 1676, 3, 71, 0, 10, 410])
        self.assertEqual({key: row[key] for key in first}, first)
        # r10 (3400): assignment t2 at 3000, read at 3005. The latest Player request is rc (w1, 3300, read
        # at 3340); the dispatch is d1 (3010, read at 3013). w1 asked at 3100 (qa) and 3150 (ra) and lead's
        # next message to it is ga at 3200: one wait of 3200-3100 = 100 s. Player seconds are
        # 3300-3013-100 = 187. Slack: w2's rb at 3250 (50 s). r11 (3600) follows t3 (3500) with no Player
        # request between them.
        self.extend()
        view = self.call('as', 'lead', 'measure', 'path')
        self.assertEqual([row['request'] for row in view['paths']], ['r9', 'r10'])
        self.assertEqual(self.segments(view['paths'][0]), [129, 1676, 3, 71, 0, 10, 410])
        row = view['paths'][1]
        self.assertEqual(self.segments(row), [5, 5, 3, 187, 100, 40, 60])
        second = dict(session='lead', request='r10', assignment='t2', player='w1', dispatch='d1',
                      dispatches=1, playerRequest='rc', seconds=400, waits=1, slack=[dict(player='w2', seconds=50)])
        self.assertEqual({key: row[key] for key in second}, second)
        self.assertEqual(self.counts(view), [0, 1, 0, 0])

    def test_path_receipts_waits_and_requests_counted_apart(self):
        # Expected values are worked out by hand from EDGE and EDGE_READS; the earlier rows stay as above.
        self.extend()
        for actor in ('c9', 'p9'):
            self.call('attach', actor, 'claude-code', '', '')
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE sessions SET parent='c9' WHERE id='p9'")
            self.insert(db, self.EDGE, self.EDGE_READS)
            db.execute("DELETE FROM native_changes WHERE entity='message' AND operation='insert' "
                       "AND entity_id='rj'")
        view = self.call('as', 'lead', 'measure', 'path')
        rows = {row['request']: row for row in view['paths']}
        self.assertEqual(sorted(rows), ['r10', 'r12', 'r13', 'r16', 'r9'])
        self.assertEqual(self.segments(rows['r9']), [129, 1676, 3, 71, 0, 10, 410])
        self.assertEqual(self.segments(rows['r10']), [5, 5, 3, 187, 100, 40, 60])
        # r12 (4070.001): assignment t4 at 4000 is read at 4008, after lead's next message to the operator,
        # qo at 4004.5, so it is received at 4004.5 (4.5 s). Dispatch f1 at 4010.25 (5.75 s later) has read
        # records at 4015 and 4012.25; the earlier one counts (2 s). w3's report pf opens no wait; its
        # blocked notice kf at 4030.375 opens one that lead never answers before the Player request rf at
        # 4050, so it closes there: 19.625 s. Player seconds: 4050-4012.25-19.625 = 18.125. rf has no read
        # record; lead's next message to w3 is the confirmation at 4061.5 (11.5 s). Then 4070.001-4061.5.
        row = rows['r12']
        self.assertEqual(self.segments(row), [4.5, 5.75, 2.0, 18.125, 19.625, 11.5, 8.501])
        third = dict(assignment='t4', player='w3', dispatch='f1', dispatches=1, playerRequest='rf',
                     seconds=70.001, waits=1, slack=[])
        self.assertEqual({key: row[key] for key in third}, third)
        # r13 (4150): t5 at 4100 is read at 4101; the dispatch is the task-assignment h1 at 4102, with no
        # read record; w1's next message to lead is rg at 4110, so h1 is received then (8 s). rg opens a
        # wait that lead's guidance gg closes at 4125 (15 s). The Player request is rh at 4140, read at
        # 4143: Player seconds 4140-4110-15 = 15. The operator's task ho to w1 at 4105 is no dispatch of
        # lead. ri of w2 was committed at 4121, before gg's 4125, and
        # follows gg in sequence, so its instant is 4125 and it is the one adjusted instant; w2's slack is
        # 4140-4125 = 15 s.
        row = rows['r13']
        self.assertEqual(self.segments(row), [1, 1, 8, 15, 15, 3, 7])
        fourth = dict(assignment='t5', player='w1', dispatch='h1', dispatches=1, playerRequest='rh',
                      seconds=50, waits=1, slack=[dict(player='w2', seconds=15)])
        self.assertEqual({key: row[key] for key in fourth}, fourth)
        # r16 (4460): the assignment is the task-assignment t7 (4400). Lead sent the operator nothing
        # before r16 and read t7 at 4415, after the dispatch j1 (4410), so t7 counts as unread until the
        # dispatch (10 s, then 0). j1 has no read record and w2's next message to lead is rk (4430)
        # itself, so j1 is unread until then (20 s, no Player seconds). Lead sent w2 nothing after rk and
        # read it at 4470, after r16, so rk is unread until r16 (30 s, then 0).
        row = rows['r16']
        self.assertEqual(self.segments(row), [10, 0, 20, 0, 0, 30, 0])
        self.assertEqual((row['assignment'], row['seconds'], row['waits'], row['slack']), ('t7', 60, 0, []))
        for row in view['paths']:
            parts = self.segments(row)
            self.assertEqual(sum(round(part * 1000) for part in parts), round(row['seconds'] * 1000))
            self.assertGreaterEqual(min(parts), 0)
        # Counted apart: r15 of c9 has no assignment; r11 has no Player request in its span; r14 follows
        # rj of w2, to which lead sent no task since t6. rj has no commit record: it takes t6's instant and
        # stays the Player request of r14. It and ri are the two adjusted instants.
        self.assertEqual(self.counts(view), [1, 1, 1, 2])

    def test_yield_counts_confirmed_returned_and_open_requests_per_route(self):
        # MESSAGES: r1 to r8 are confirmed (w1 sent four, w2 three, w3 one); r9 (lead) has no confirmation and
        # nothing later, so it is open. Wilson's interval for k of n at z = 1.959963984540054 is
        # (k + z^2/2 -+ z sqrt(k(n-k)/n + z^2/4)) / (n + z^2): 8 of 8 gives 0.6756 to 1, 7 of 7 gives 0.6457
        # to 1, 1 of 1 gives 0.2065 to 1. The first requests of w1, w2 and w3 (r1, r3, r5) were confirmed
        # and lead's (r9) was not.
        def check(row, requests, confirmed, returned, opened, value, low, high, per, senders, first):
            self.assertEqual((row['requests'], row['confirmed'], row['returned'], row['open'], row['senders'],
                              row['firstConfirmed']), (requests, confirmed, returned, opened, senders, first))
            for got, want in ((row['yield'], value), (row['yieldLow'], low), (row['yieldHigh'], high),
                              (row['requestsPerConfirmation'], per)):
                self.close(got, want, 3)
        view = self.call('as', 'lead', 'measure', 'yield')
        routes = {(row['harness'], row['model']): row for row in view['routes']}
        self.assertEqual(sorted(routes), [('claude-code', 'model-a'), ('claude-code', 'model-b')])
        check(view['overall'], 9, 8, 0, 1, 1.0, 0.6756, 1.0, 1.0, 4, 3)
        check(routes['claude-code', 'model-a'], 8, 7, 0, 1, 1.0, 0.6457, 1.0, 1.0, 3, 2)
        check(routes['claude-code', 'model-b'], 1, 1, 0, 0, 1.0, 0.2065, 1.0, 1.0, 1, 1)
        # EXTRA: r9 is followed by lead's r10, ra by w1's rc and r10 by lead's r11: three returned. rb, rc
        # and r11 have no later request of their sender and no guidance after them and are open. 8 of 11 gives 0.7273 with the
        # interval 0.4344 to 0.9025 and 11/8 requests per confirmation; model-a has 7 of 10: 0.7, 0.3968 to
        # 0.8922, 10/7.
        self.extend()
        view = self.call('as', 'lead', 'measure', 'yield')
        routes = {(row['harness'], row['model']): row for row in view['routes']}
        check(view['overall'], 14, 8, 3, 3, 0.7273, 0.4344, 0.9025, 1.375, 4, 3)
        check(routes['claude-code', 'model-a'], 13, 7, 3, 3, 0.7, 0.3968, 0.8922, 1.4286, 3, 2)
        check(routes['claude-code', 'model-b'], 1, 1, 0, 0, 1.0, 0.2065, 1.0, 1.0, 1, 1)

    # One sender per route: (offset, sender, recipient, kind, name, body or None).
    RETURNS = [
        (5000, 'x1', 'lead', 'completion-request', 'y1', None),
        (5010, 'lead', 'x1', 'guidance', 'yg', None),
        (5020, 'x2', 'lead', 'completion-request', 'y2', None),
        (5030, 'lead', 'x2', 'recovery', 'yr', None),
        (5040, 'x3', 'lead', 'completion-request', 'y3', None),
        (5050, 'lead', 'x3', 'task-assignment', 'ya', None),
        (5052, 'x6', 'lead', 'completion-request', 'y7', None),
        (5054, 'lead', 'x6', 'task', 'yt', None),
        (5060, 'x4', 'lead', 'completion-request', 'y4', None),
        (5065, 'lead', 'x1', 'completion-confirmed', 'c4', 'y4'),
        (5070, 'lead', 'x5', 'completion-confirmed', 'c6', 'y6'),
        (5080, 'x5', 'lead', 'completion-request', 'y5', None),
        (5090, 'lead', 'x5', 'completion-confirmed', 'c5', 'y5'),
        (5100, 'x5', 'lead', 'completion-request', 'y6', None),
    ]

    def test_yield_returns_by_guidance_and_confirmations_that_do_not_count(self):
        # Expected values are worked out by hand from MESSAGES and RETURNS.
        models = {'x1': 'model-g', 'x2': 'model-r', 'x3': 'model-t', 'x4': 'model-z', 'x5': 'model-c',
                  'x6': 'model-k'}
        for actor in models:
            self.call('attach', actor, 'claude-code', '', '')
        with sqlite3.connect(self.db) as db:
            for actor, model in models.items():
                db.execute('UPDATE sessions SET model=? WHERE id=?', (model, actor))
            self.insert(db, self.RETURNS)
        view = self.call('as', 'lead', 'measure', 'yield')
        routes = {row['model']: row for row in view['routes']}
        self.assertEqual(sorted(routes), ['model-a', 'model-b', 'model-c', 'model-g', 'model-k', 'model-r',
                                          'model-t', 'model-z'])
        keys = ('requests', 'confirmed', 'returned', 'open', 'yield', 'yieldLow', 'yieldHigh',
                'requestsPerConfirmation', 'senders', 'firstConfirmed')
        # y1 is followed by guidance to x1 and by no later request of x1: returned. 0 of 1 gives the
        # interval 0 to z^2/(1+z^2) = 3.8415/4.8415 = 0.7935, and no requests per confirmation.
        self.assertEqual([routes['model-g'][key] for key in keys], [1, 0, 1, 0, 0.0, 0.0, 0.7935, None, 1, 0])
        # y2 is followed by a recovery message, y3 by a task-assignment and y7 by a task: new work returns
        # no request, so each is open. y4 has no confirmation addressed to x4 (c4 names y4 and goes to x1)
        # and nothing later: open. A route with no confirmed and no returned request has no yield, and its
        # fields are present as null.
        for model in ('model-r', 'model-t', 'model-k', 'model-z'):
            self.assertEqual([routes[model][key] for key in keys], [1, 0, 0, 1, None, None, None, None, 1, 0])
        # x5: y5 is confirmed by c5 after it. c6 names y6 and precedes y6, so y6 is not confirmed and,
        # with nothing later, open. 1 of 1 gives 0.2065 to 1.
        self.assertEqual([routes['model-c'][key] for key in keys], [2, 1, 0, 1, 1.0, 0.2065, 1.0, 1.0, 1, 1])
        # Overall: MESSAGES gave 9 requests, 8 confirmed and r9 open, from 4 senders of which 3 had their
        # first request confirmed. With RETURNS: 16 requests, 9 confirmed, 1 returned (y1), 6 open (r9, y2,
        # y3, y7, y4, y6), 10 senders, 4 first requests confirmed. 9 of 10 gives 0.9 with the interval
        # 0.5958 to 0.9821 and 10/9 requests per confirmation.
        self.assertEqual([view['overall'][key] for key in keys], [16, 9, 1, 6, 0.9, 0.5958, 0.9821, 1.1111, 10, 4])

    def test_topics_change_no_record(self):
        before = sqlite3.connect(self.db).execute('SELECT count(*), max(change_id) FROM native_changes').fetchall()
        for topic in ('stations', 'scalability', 'checkpoint', 'delegation', 'order', 'limits', 'path', 'yield'):
            self.call('as', 'lead', 'measure', topic)
        after = sqlite3.connect(self.db).execute('SELECT count(*), max(change_id) FROM native_changes').fetchall()
        self.assertEqual(after, before)

    def test_unknown_topics_and_misplaced_windows_are_refused(self):
        for args in (('unknown',), ('stations', '60'), ('scalability', '0'), ('scalability', '1x'),
                     ('scalability', '60', '60'), ('path', '60'), ('yield', '60')):
            result = self.run_coord(self.db, 'as', 'lead', 'measure', *args)
            self.assertEqual(result.returncode, 2, (args, result.stdout + result.stderr))

if __name__ == '__main__':
    unittest.main()
