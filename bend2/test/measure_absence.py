"""Exercise `measure absence` through the Baton CLI on a fixture derived by hand."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest

import fixture_teardown


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).absolute()
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def stamp(offset):
    return (T0 + timedelta(seconds=offset)).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


class AbsenceMeasure(unittest.TestCase):
    """Every expected number below is derived on paper from MESSAGES."""

    # (offset in seconds, sender, recipient, kind, id), committed in this order.
    MESSAGES = [
        # operator: each wait is longer after a longer silence.
        (100, 'operator', 'lead', 'task', 'o-task'),
        (110, 'lead', 'operator', 'completion-request', 'o1'),
        (115, 'operator', 'lead', 'guidance', 'o1-answer'),
        (135, 'lead', 'operator', 'question', 'o2'),
        (150, 'operator', 'lead', 'guidance', 'o2-answer'),
        (190, 'lead', 'operator', 'blocked', 'o3'),
        (220, 'operator', 'lead', 'guidance', 'o3-answer'),
        (300, 'lead', 'operator', 'question', 'o4'),
        (360, 'operator', 'lead', 'guidance', 'o4-answer'),
        (480, 'lead', 'operator', 'completion-request', 'o5'),
        (600, 'operator', 'lead', 'guidance', 'o5-answer'),
        (700, 'lead', 'operator', 'question', 'o6-open'),
        # lead: two requests with the same silence; waits do not follow silence.
        (1000, 'lead', 'w1', 'task', 'a1'),
        (1010, 'lead', 'w2', 'task', 'b1'),
        (1040, 'w1', 'lead', 'question', 'l1'),
        (1140, 'lead', 'w1', 'guidance', 'l1-answer'),
        (1170, 'w2', 'lead', 'blocked', 'l2'),
        (1180, 'lead', 'w2', 'guidance', 'l2-answer'),
        (1240, 'w1', 'lead', 'completion-request', 'l3'),
        (1290, 'lead', 'w1', 'completion-confirmed', 'l3-answer'),
        (1390, 'w2', 'lead', 'question', 'l4'),
        (1410, 'lead', 'w2', 'guidance', 'l4-answer'),
        # w2: two answered requests, too few for a correlation.
        (1420, 'lead', 'w2', 'question', 'm1'),
        (1450, 'w2', 'lead', 'report', 'm1-answer'),
        (1470, 'lead', 'w2', 'question', 'm2'),
        (1475, 'w2', 'lead', 'report', 'm2-answer'),
        # w3: answered, but asked before w3 had sent anything.
        (1500, 'lead', 'w3', 'question', 'n1'),
        (1530, 'w3', 'lead', 'report', 'n1-answer'),
        # A question to oneself is not a request.
        (1600, 'w1', 'w1', 'question', 'self'),
        (1610, 'w1', 'w1', 'report', 'self-answer'),
    ]

    def setUp(self):
        work = ROOT / '.scratch/bend2'
        work.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='measure-absence-')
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
            for worker in ('w1', 'w2', 'w3'):
                db.execute('UPDATE sessions SET parent=? WHERE id=?', ('lead', worker))
            db.execute("DELETE FROM native_changes WHERE entity='message'")
            for offset, sender, recipient, kind, ident in self.MESSAGES:
                db.execute('INSERT INTO messages(id,sender,recipient,kind,body) VALUES(?,?,?,?,?)',
                           (ident, sender, recipient, kind, f'{kind} {ident}'))
                db.execute("UPDATE native_changes SET recorded_at=? WHERE entity='message' "
                           "AND operation='insert' AND entity_id=?", (stamp(offset), ident))

    def run_coord(self, *args, **kwargs):
        return subprocess.run([str(EXE), *map(str, args)], env=self.env,
                              text=True, capture_output=True, **kwargs)

    def call(self, *args, **kwargs):
        result = self.run_coord(self.db, *args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def shutdown(self):
        fixture_teardown.shut_down(EXE, self.db, self.db.parent, self.env)

    def recipients(self):
        view = self.call('as', 'lead', 'measure', 'absence')
        return {row['recipient']: row for row in view['recipients']}

    def test_waits_that_rise_with_silence_correlate_fully(self):
        row = self.recipients()['operator']
        # o1..o6 are six requests; o6 at 700 has no later operator message.
        self.assertEqual((row['requests'], row['answered'], row['open']), (6, 5, 1))
        # operator sent o-task at 100, before its first request at 110.
        self.assertEqual((row['withoutSilence'], row['answeredWithSilence']), (0, 5))
        # Waits 115-110, 150-135, 220-190, 360-300, 600-480 = 5, 15, 30, 60, 120;
        # n=5 gives positions ceil(1.25)=2, ceil(2.5)=3, ceil(3.75)=4.
        self.assertEqual(row['waitSeconds'], {'q1': 15, 'median': 30, 'q3': 60})
        # Silences 110-100, 135-115, 190-150, 300-220, 480-360 = 10, 20, 40, 80, 120;
        # the open o6 (silence 700-600) enters no statistic.
        self.assertEqual(row['silenceSeconds'], {'q1': 20, 'median': 40, 'q3': 80})
        # Silence and wait have the same order, so every rank pair is equal.
        self.assertEqual(row['spearman'], 1)
        # Silence at most 40: o1, o2, o3 with waits 5, 15, 30, median at ceil(1.5)=2 is 15.
        self.assertEqual(row['atOrBelowMedianSilence'], {'requests': 3, 'waitSecondsMedian': 15})
        # Silence above 40: o4, o5 with waits 60, 120, median at ceil(1)=1 is 60.
        self.assertEqual(row['aboveMedianSilence'], {'requests': 2, 'waitSecondsMedian': 60})

    def test_tied_silences_take_average_ranks(self):
        row = self.recipients()['lead']
        # l1..l4 are all answered; lead last sent b1 at 1010 before l1 at 1040.
        self.assertEqual((row['requests'], row['answered'], row['open']), (4, 4, 0))
        self.assertEqual((row['withoutSilence'], row['answeredWithSilence']), (0, 4))
        # Waits 1140-1040, 1180-1170, 1290-1240, 1410-1390 = 100, 10, 50, 20;
        # sorted 10, 20, 50, 100 at positions 1, 2, 3.
        self.assertEqual(row['waitSeconds'], {'q1': 10, 'median': 20, 'q3': 50})
        # Silences 1040-1010, 1170-1140, 1240-1180, 1390-1290 = 30, 30, 60, 100.
        self.assertEqual(row['silenceSeconds'], {'q1': 30, 'median': 30, 'q3': 60})
        # Ranks (silence, wait): (1.5,4), (1.5,1), (3,3), (4,2), both means 2.5;
        # sums of products -0.5, of squares 4.5 and 5: -0.5/sqrt(22.5) = -0.1054.
        self.assertEqual(row['spearman'], -0.1054)
        # Silence at most 30: l1, l2 with waits 100, 10, median at position 1 is 10.
        self.assertEqual(row['atOrBelowMedianSilence'], {'requests': 2, 'waitSecondsMedian': 10})
        # Silence above 30: l3, l4 with waits 50, 20, median at position 1 is 20.
        self.assertEqual(row['aboveMedianSilence'], {'requests': 2, 'waitSecondsMedian': 20})

    def test_two_requests_give_no_correlation(self):
        row = self.recipients()['w2']
        # m1 and m2 are answered by the reports at 1450 and 1475.
        self.assertEqual((row['requests'], row['answered'], row['open']), (2, 2, 0))
        self.assertEqual((row['withoutSilence'], row['answeredWithSilence']), (0, 2))
        # Waits 1450-1420, 1475-1470 = 30, 5; n=2 gives positions 1, 1, 2.
        self.assertEqual(row['waitSeconds'], {'q1': 5, 'median': 5, 'q3': 30})
        # Silences 1420-1390 (l4), 1470-1450 (m1-answer) = 30, 20.
        self.assertEqual(row['silenceSeconds'], {'q1': 20, 'median': 20, 'q3': 30})
        # Fewer than three requests.
        self.assertIsNone(row['spearman'])
        # m2 (silence 20) is at the median; m1 (silence 30) is above it.
        self.assertEqual(row['atOrBelowMedianSilence'], {'requests': 1, 'waitSecondsMedian': 5})
        self.assertEqual(row['aboveMedianSilence'], {'requests': 1, 'waitSecondsMedian': 30})

    def test_a_request_before_any_sent_message_has_no_silence(self):
        recipients = self.recipients()
        row = recipients['w3']
        # n1 at 1500 is answered at 1530, and w3 sent nothing before 1500.
        self.assertEqual((row['requests'], row['answered'], row['open']), (1, 1, 0))
        self.assertEqual((row['withoutSilence'], row['answeredWithSilence']), (1, 0))
        self.assertEqual(row['waitSeconds'], {'q1': None, 'median': None, 'q3': None})
        self.assertEqual(row['silenceSeconds'], {'q1': None, 'median': None, 'q3': None})
        self.assertIsNone(row['spearman'])
        self.assertEqual(row['atOrBelowMedianSilence'], {'requests': 0, 'waitSecondsMedian': None})
        self.assertEqual(row['aboveMedianSilence'], {'requests': 0, 'waitSecondsMedian': None})
        # w1 receives only its own question, which is not a request.
        self.assertEqual(sorted(recipients), ['lead', 'operator', 'w2', 'w3'])

    def test_the_read_changes_no_record(self):
        before = self.rows('SELECT count(*), max(change_id) FROM native_changes')
        self.call('as', 'lead', 'measure', 'absence')
        self.assertEqual(self.rows('SELECT count(*), max(change_id) FROM native_changes'), before)

    def rows(self, sql):
        with sqlite3.connect(self.db) as db:
            return db.execute(sql).fetchall()


if __name__ == '__main__':
    unittest.main()
