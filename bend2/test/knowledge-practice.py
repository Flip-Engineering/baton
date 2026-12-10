"""Each finding a knowledge read prints carries its practice record.

The record holds the author's stated probability or unknown, the counted
verification (the first verification by a session other than the author) and
the number of verification runs by other sessions and by the author, by result.
Every expected record below is written by hand from that definition and the
order of the verifications in the fixture.
"""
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


def runs(others_holds=0, others_fails=0, author_holds=0, author_fails=0):
    return {'others': {'holds': others_holds, 'fails': others_fails},
            'author': {'holds': author_holds, 'fails': author_fails}}


NO_RECORD = {'probability': None, 'unknown': None, 'counted': None, 'runs': runs()}


class PracticeRecord(unittest.TestCase):
    def setUp(self):
        work = ROOT / '.scratch/bend2'
        work.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='practice-')
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / 'state.db'
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith('BATON')}
        self.env.update(BATON_DATABASE=str(self.db), BATON_SESSION='lead')
        self.addCleanup(self.shutdown)
        for actor in ('operator', 'lead', 'worker', 'checker', 'other'):
            self.call('attach', actor, 'claude-code', '', '')
        with sqlite3.connect(self.db) as db:
            for player in ('worker', 'checker', 'other'):
                db.execute('UPDATE sessions SET parent=? WHERE id=?', ('lead', player))
        self.call('role', 'operator', 'operator')
        self.call('role', 'lead', 'principal-conductor')

    def call(self, *args):
        result = subprocess.run([str(EXE), str(self.db), *map(str, args)], env=self.env,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def shutdown(self):
        fixture_teardown.shut_down(EXE, self.db, self.db.parent, self.env)

    def claim(self, finding, probability='', unknown=''):
        self.call('record-claim', finding, 'worker', 'finding', f'Claim {finding} holds.',
                  f'run:{finding}', 'One run.', '', probability, unknown)

    def plain(self, finding):
        self.call('record-typed', finding, 'worker', 'finding', f'Finding {finding}.',
                  f'run:{finding}', 'One run.')

    def verify(self, verifier, finding, result, *evidence):
        return self.call('as', verifier, 'verify', finding, result, *evidence)

    def practice(self, item):
        """The item's practice record, with the counted verification's time checked and removed."""
        record = dict(item['practice'])
        if record['counted'] is not None:
            counted = dict(record['counted'])
            self.assertIsInstance(counted.pop('recordedAt'), str)
            record['counted'] = counted
        return record

    def reads(self):
        """Every knowledge read that prints findings, keyed by read and finding id."""
        found = {}
        found['knowledge'] = {item['id']: item for item in self.call('knowledge', 'lead')}
        found['knowledge-scope'] = {
            item['id']: item for item in self.call('knowledge-scope', 'lead', 'all', '')}
        found['index'] = {
            item['id']: item for item in self.call('knowledge-scope', 'lead', 'all', '', '--index')}
        found['detail'] = {}
        for ident in found['knowledge']:
            [item] = self.call('knowledge', 'lead', '--id', ident)
            found['detail'][ident] = item
        search = self.call('knowledge-search', 'lead', 'all', '', 'run')
        found['search'] = {item['id']: item for item in search['matches']}
        found['search-nodes'] = {item['id']: item for item in search['nodes']}
        found['traverse'] = {}
        for ident in found['knowledge']:
            # No finding of these fixtures has a relation: the answer holds the one node.
            [found['traverse'][ident]] = self.call(
                'knowledge-traverse', 'lead', 'all', '', 'finding:' + ident,
                'both', '', 'neighbors')['nodes']
        return found

    def test_each_read_prints_the_practice_record_of_each_state(self):
        self.plain('none')                        # no probability row, no verification
        self.claim('stated', probability='0.7')   # probability only
        self.claim('settles', unknown='The rate under load.')
        self.claim('held', probability='0.9')
        self.claim('failed', probability='0.6')
        self.claim('own', probability='0.8')
        self.claim('several', probability='0.5')
        # Verification sequence numbers are 1, 2, ... in the order of these calls.
        self.verify('checker', 'held', 'holds', 'pytest', 'passed')    # 1: first by another
        self.verify('checker', 'failed', 'fails', 'file:a.py:12')      # 2: first by another
        self.verify('worker', 'own', 'holds', 'own run')               # 3: the author's own
        self.verify('worker', 'several', 'fails', 'own run')           # 4: the author's own
        self.verify('checker', 'several', 'holds', 'replay')           # 5: first by another
        self.verify('other', 'several', 'fails', 'second replay')      # 6: later, by another
        self.verify('checker', 'several', 'fails', 'third replay')     # 7: later, by another
        self.verify('other', 'settles', 'holds', 'measured')           # 8: first by another
        expected = {
            # No row in either claims table names the finding.
            'none': NO_RECORD,
            # One probability row (0.7), no verification.
            'stated': {'probability': 0.7, 'unknown': None, 'counted': None, 'runs': runs()},
            # The unknown is stated and the probability is absent; run 8 counts.
            'settles': {'probability': None, 'unknown': 'The rate under load.',
                        'counted': {'sequence': 8, 'result': 'holds', 'verifier': 'other',
                                    'evidence': 'measured'},
                        'runs': runs(others_holds=1)},
            # Run 1 is the only run and is by another session.
            'held': {'probability': 0.9, 'unknown': None,
                     'counted': {'sequence': 1, 'result': 'holds', 'verifier': 'checker',
                                 'evidence': 'pytest passed'},
                     'runs': runs(others_holds=1)},
            # Run 2 is the only run and is by another session.
            'failed': {'probability': 0.6, 'unknown': None,
                       'counted': {'sequence': 2, 'result': 'fails', 'verifier': 'checker',
                                   'evidence': 'file:a.py:12'},
                       'runs': runs(others_fails=1)},
            # Run 3 is the author's own, so nothing counts.
            'own': {'probability': 0.8, 'unknown': None, 'counted': None,
                    'runs': runs(author_holds=1)},
            # Runs 4 (own, fails), 5 (holds), 6 (fails), 7 (fails); run 5 is the
            # first by another session; others: 1 holds and 2 fails; author: 1 fails.
            'several': {'probability': 0.5, 'unknown': None,
                        'counted': {'sequence': 5, 'result': 'holds', 'verifier': 'checker',
                                    'evidence': 'replay'},
                        'runs': runs(others_holds=1, others_fails=2, author_fails=1)},
        }
        for read, items in self.reads().items():
            with self.subTest(read=read):
                self.assertEqual(set(items), set(expected))
                for ident, record in expected.items():
                    self.assertEqual(self.practice(items[ident]), record, (read, ident))
                    keys = list(items[ident])
                    if read == 'search':
                        # A match carries its score after the record.
                        self.assertEqual(keys[-2:], ['practice', 'matchScore'], (read, ident))
                    else:
                        self.assertEqual(keys[-1], 'practice', (read, ident))

    def test_the_verifications_of_a_finding_are_found_through_an_index(self):
        # A knowledge read derives the record of every finding it prints from
        # finding_verifications by finding, by own and by sequence; without an
        # index on those columns each finding scans the whole table.
        self.claim('stated', probability='0.7')
        self.verify('checker', 'stated', 'holds', 'replay')
        with sqlite3.connect(self.db) as db:
            indexes = {name: [row[2] for row in db.execute(f'PRAGMA index_info({name})')]
                       for _, name, *rest in db.execute('PRAGMA index_list(finding_verifications)')}
            plan = ' '.join(row[3] for row in db.execute(
                "EXPLAIN QUERY PLAN SELECT count(*) FROM finding_verifications v "
                "WHERE v.finding='stated' AND v.own=0 AND v.seq<10"))
        self.assertIn(['finding', 'own', 'seq'], indexes.values(), indexes)
        self.assertIn('USING COVERING INDEX', plan, plan)

    def test_the_record_follows_the_fields_in_their_order(self):
        self.claim('stated', probability='0.7')
        [item] = self.call('knowledge', 'lead')
        self.assertEqual(list(item), ['id', 'author', 'kind', 'claim', 'evidence',
                                      'evidenceReference', 'evidenceMessage', 'limits',
                                      'destinations', 'promotions', 'relations', 'practice'])

    def test_a_database_without_the_claims_tables_reads_no_record(self):
        self.plain('older-one')
        self.plain('older-two')
        with sqlite3.connect(self.db) as db:
            db.execute('DROP TABLE IF EXISTS finding_probabilities')
            db.execute('DROP TABLE IF EXISTS finding_verifications')
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn('finding_verifications', tables)
        for read, items in self.reads().items():
            with self.subTest(read=read):
                self.assertEqual(set(items), {'older-one', 'older-two'})
                for item in items.values():
                    self.assertEqual(item['practice'], NO_RECORD)


if __name__ == '__main__':
    unittest.main()
