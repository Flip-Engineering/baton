"""Exercise the sealed Ensemble policy and the phase schedule through the Baton CLI.

Three Players of one Conductor form an Ensemble. While it is sealed and one
member has sent no completion request, the members exchange no direct message
and read no finding or relation another member recorded since the phase began,
and no relation of such a finding. The last
completion request sends each member the other members' requests and findings,
wakes each member through its endpoint and begins the next phase. Every call is
its own process.
"""
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

import fixture_teardown

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = pathlib.Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).absolute()
MEMBERS = ('a', 'b', 'c')
# Appends the delivered message ID, the endpoint's last argument, to a file.
ENDPOINT = ('import pathlib,sys\n'
            'with pathlib.Path(sys.argv[1]).open("a") as stream:\n'
            '    stream.write(sys.argv[-1] + "\\n")\n')
OLD_ENSEMBLES = ("CREATE TABLE ensembles (id TEXT PRIMARY KEY NOT NULL,owner TEXT NOT NULL "
                 "REFERENCES sessions(id),coupling TEXT NOT NULL DEFAULT 'tight' "
                 "CHECK(coupling IN ('loose','tight')))")


class Sealed(unittest.TestCase):
    def setUp(self):
        work = ROOT / '.scratch/bend2'
        work.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=work, prefix='sealed-')
        self.addCleanup(self.temp.cleanup)
        self.home = pathlib.Path(self.temp.name)
        self.db = self.home / 'state.db'
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith('BATON')}
        self.addCleanup(self.shutdown)
        script = self.home / 'endpoint.py'
        script.write_text(ENDPOINT)
        for session in ('root',) + MEMBERS:
            endpoint = json.dumps([sys.executable, str(script), str(self.deliveries_path(session))])
            self.call('attach', session, 'native-test', session + '-native', endpoint)
        with sqlite3.connect(self.db) as db:
            for member in MEMBERS:
                db.execute('UPDATE sessions SET parent=? WHERE id=?', ('root', member))
        self.call('role', 'root', 'principal-conductor')
        for member in MEMBERS:
            self.call('message', 'task-' + member, 'root', member, 'task', 'Judge the proposal.')

    def run_coord(self, *args):
        argv = [str(EXE), *map(str, args)]
        try:
            return subprocess.run(argv, env=self.env, text=True, capture_output=True, timeout=120)
        except subprocess.TimeoutExpired as expired:
            self.fail('command timed out: %r stdout=%r stderr=%r'
                      % (argv, expired.stdout, expired.stderr))

    def call(self, *args):
        result = self.run_coord(self.db, *args)
        self.assertEqual(result.returncode, 0, (args, result.stdout + result.stderr))
        return json.loads(result.stdout)

    def refused(self, *args):
        result = self.run_coord(self.db, *args)
        self.assertNotEqual(result.returncode, 0, (args, result.stdout))
        return result.stdout + result.stderr

    def shutdown(self):
        fixture_teardown.shut_down(EXE, self.db, self.home, self.env)

    def rows(self, sql, *params):
        with sqlite3.connect(self.db) as db:
            return db.execute(sql, params).fetchall()

    def deliveries_path(self, session):
        return self.home / (session + '.deliveries')

    def deliveries(self, session):
        path = self.deliveries_path(session)
        return path.read_text().splitlines() if path.exists() else []

    def delivered(self, session, ident, seconds=60):
        """Whether the endpoint of the session received the message. A wake runs the
        delivery as a detached process, which can finish after the command returns."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if ident in self.deliveries(session):
                return True
            time.sleep(0.2)
        return ident in self.deliveries(session)

    def team(self, coupling):
        self.call('ensemble', 'team', 'root', coupling)
        for member in MEMBERS:
            self.call('ensemble-member', 'team', 'root', member, 'add')

    def finding(self, ident, author):
        self.call('report', ident + '-evidence', author, 'Measured on the fixture.')
        return self.call('record', ident, author, 'Claim of ' + author + '.',
                         'message:' + ident + '-evidence', 'One fixture run.')

    def knowledge_ids(self, reader):
        return sorted(row['id'] for row in self.call('knowledge', reader))

    def send(self, ident, sender, recipient):
        return self.call('message', ident, sender, recipient, 'question', 'What do you conclude?')

    def send_refused(self, ident, sender, recipient):
        output = self.refused('message', ident, sender, recipient, 'question', 'What do you conclude?')
        self.assertIn('message-route-denied', output)

    def record(self, member, summary):
        return self.call('message', 'request-' + member, member, 'root', 'completion-request', summary)

    def phase(self, *args, session='root'):
        return self.call('as', session, 'phase', 'team', *args)

    def sealed_records(self):
        rows = self.rows("SELECT id,sender,recipient,body FROM messages WHERE kind='sealed-records' ORDER BY seq")
        return [(ident, sender, recipient, json.loads(body)) for ident, sender, recipient, body in rows]

    def test_a_sealed_member_neither_messages_nor_reads_another_members_new_finding(self):
        self.finding('before-seal', 'b')
        self.send('open-route', 'a', 'b')
        self.team('sealed')
        self.finding('b-sealed', 'b')
        self.finding('a-sealed', 'a')

        self.send_refused('sealed-a-b', 'a', 'b')
        self.send_refused('sealed-b-a', 'b', 'a')
        self.send_refused('sealed-a-c', 'a', 'c')
        self.send('to-parent', 'a', 'root')
        self.send('from-parent', 'root', 'b')

        self.assertEqual(self.knowledge_ids('a'), ['a-sealed', 'before-seal'])
        self.assertEqual(self.knowledge_ids('c'), ['before-seal'])
        self.assertEqual(self.knowledge_ids('b'), ['b-sealed', 'before-seal'])
        self.assertEqual(self.knowledge_ids('root'), ['a-sealed', 'b-sealed', 'before-seal'])
        scoped = sorted(row['id'] for row in self.call('knowledge-scope', 'a', 'all', ''))
        self.assertEqual(scoped, ['a-sealed', 'before-seal'])
        self.assertEqual(self.call('knowledge-scope', 'a', 'all', '', '--id', 'b-sealed'), [])
        searched = self.call('knowledge-search', 'a', 'all', '', 'Claim')
        self.assertNotIn('b-sealed', json.dumps(searched))
        self.assertIn('a-sealed', json.dumps(searched))

        self.record('a', 'A accepts the proposal.')
        self.record('b', 'B rejects the proposal.')
        self.send_refused('sealed-after-two', 'a', 'b')
        self.assertEqual(self.knowledge_ids('a'), ['a-sealed', 'before-seal'])
        self.assertEqual(self.sealed_records(), [])

    def relation_ids(self, reader):
        return sorted(row['id'] for row in self.call('knowledge-relations', reader, 'all', ''))

    def test_a_sealed_member_reads_no_relation_of_another_member_or_of_a_hidden_finding(self):
        self.finding('before-seal', 'b')
        self.call('relate', 'before-relation', 'b', 'message:before-seal-evidence', 'Supports',
                  'finding:before-seal')
        self.team('sealed')
        self.finding('a-sealed', 'a')
        self.finding('b-sealed', 'b')
        self.call('relate', 'a-relation', 'a', 'finding:a-sealed', 'Supports', 'finding:before-seal')
        self.call('relate', 'b-relation', 'b', 'finding:before-seal', 'Refines', 'message:b-sealed-evidence')
        self.call('relate', 'root-relation', 'root', 'message:a-sealed-evidence', 'Questions',
                  'finding:b-sealed')

        self.assertEqual(self.relation_ids('a'), ['a-relation', 'before-relation'])
        self.assertEqual(self.relation_ids('b'), ['b-relation', 'before-relation', 'root-relation'])
        self.assertEqual(self.relation_ids('c'), ['before-relation'])
        self.assertEqual(self.relation_ids('root'),
                         ['a-relation', 'b-relation', 'before-relation', 'root-relation'])
        found = {row['id']: row for row in self.call('knowledge', 'a')}
        self.assertEqual(sorted(row['id'] for row in found['before-seal']['relations']),
                         ['a-relation', 'before-relation'])
        index = {row['id']: row for row in self.call('knowledge-scope', 'a', 'all', '', '--index')}
        self.assertEqual(index['before-seal']['relationCount'], 2)
        walked = self.call('knowledge-traverse', 'a', 'all', '', 'finding:before-seal', 'both', '',
                           'neighbors')
        self.assertEqual(sorted(edge['id'] for edge in walked['edges']
                                if edge.get('provenance') == 'authored'),
                         ['a-relation', 'before-relation'])
        searched = self.call('knowledge-search', 'c', 'all', '', 'Claim')
        self.assertNotIn('b-relation', json.dumps(searched))
        self.assertNotIn('root-relation', json.dumps(searched))

        for member in MEMBERS:
            self.record(member, member.upper() + ' concludes.')
        self.assertEqual(self.relation_ids('a'),
                         ['a-relation', 'b-relation', 'before-relation', 'root-relation'])

    def test_the_last_record_delivers_every_record_to_every_other_member_and_wakes_them(self):
        self.team('sealed')
        self.finding('a-finding', 'a')
        self.finding('c-finding', 'c')
        self.record('a', 'A accepts the proposal.')
        self.record('b', 'B rejects the proposal.')
        self.assertEqual(self.sealed_records(), [])
        self.record('c', 'C accepts with one change.')

        records = self.sealed_records()
        self.assertEqual([(ident, sender, recipient) for ident, sender, recipient, _ in records],
                         [('sealed:team:1:1:' + member, 'root', member) for member in MEMBERS])
        summaries = {'a': ('request-a', 'A accepts the proposal.', ['a-finding']),
                     'b': ('request-b', 'B rejects the proposal.', []),
                     'c': ('request-c', 'C accepts with one change.', ['c-finding'])}
        for _, _, recipient, body in records:
            self.assertEqual((body['type'], body['ensemble'], body['schedule'], body['phase']),
                             ('sealed-records', 'team', 1, 1))
            others = [member for member in MEMBERS if member != recipient]
            self.assertEqual([row['member'] for row in body['records']], others)
            for row in body['records']:
                request, summary, findings = summaries[row['member']]
                self.assertEqual((row['request'], row['summary']), (request, summary))
                self.assertEqual([finding['id'] for finding in row['findings']], findings)
        for member in MEMBERS:
            ident = 'sealed:team:1:1:' + member
            self.assertTrue(self.delivered(member, ident), (ident, self.deliveries(member)))

        view = self.phase()
        self.assertEqual((view['coupling'], view['schedule'], view['phase']), ('tight', 1, 2))
        self.send('after-release', 'a', 'b')
        self.assertEqual(self.knowledge_ids('b'), ['a-finding', 'c-finding'])

    def test_the_phase_read_shows_the_schedule_and_the_time_each_phase_began(self):
        self.team('tight')
        stated = self.phase('loose', 'sealed', 'tight')
        self.assertEqual((stated['coupling'], stated['schedule'], stated['phase']), ('loose', 2, 1))
        self.assertEqual([(row['position'], row['policy']) for row in stated['phases']],
                         [(1, 'loose'), (2, 'sealed'), (3, 'tight')])
        first = stated['phases'][0]['beganAt']
        self.assertRegex(first, r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$')
        self.assertEqual([row['beganAt'] for row in stated['phases'][1:]], [None, None])
        self.assertEqual([(row['schedule'], row['position'], row['policy']) for row in stated['history']],
                         [(1, 1, 'tight'), (2, 1, 'loose')])
        self.assertEqual(self.phase(), stated)
        self.assertEqual(self.phase('loose', 'sealed', 'tight'), stated)

        advanced = self.phase('next')
        self.assertEqual((advanced['coupling'], advanced['phase']), ('sealed', 2))
        self.assertGreaterEqual(advanced['phases'][1]['beganAt'], first)
        self.assertEqual([row['recorded'] for row in advanced['members']], [False, False, False])
        self.record('a', 'A accepts the proposal.')
        members = {row['session']: row for row in self.phase()['members']}
        self.assertEqual((members['a']['recorded'], members['a']['request']), (True, 'request-a'))
        self.assertEqual((members['b']['recorded'], members['b']['request']), (False, None))

        self.assertEqual(self.call('ensemble', 'team')['coupling'], 'sealed')
        refused = self.refused('as', 'a', 'phase', 'team', 'next')
        self.assertIn('phase-refused', refused)
        self.assertIn('loose, tight or sealed', self.refused('as', 'root', 'phase', 'team', 'open'))
        self.assertEqual(self.phase()['phase'], 2)

    def test_next_changes_the_route_at_once(self):
        self.team('tight')
        self.phase('loose', 'tight', 'sealed')
        self.send_refused('loose-a-b', 'a', 'b')
        self.phase('next')
        self.send('tight-a-b', 'a', 'b')
        self.phase('next')
        self.send_refused('sealed-a-b', 'a', 'b')
        self.finding('sealed-finding', 'a')
        self.assertEqual(self.knowledge_ids('b'), [])
        after = self.phase('next')
        self.assertEqual((after['coupling'], after['phase']), ('tight', 4))
        self.assertEqual([row['policy'] for row in after['phases']], ['loose', 'tight', 'sealed', 'tight'])
        self.send('tight-again', 'a', 'b')
        self.assertEqual(self.knowledge_ids('b'), ['sealed-finding'])
        self.assertEqual(self.sealed_records(), [])

    def test_loose_and_tight_ensembles_route_and_read_as_before(self):
        self.finding('shared', 'a')
        self.team('loose')
        self.send_refused('loose-a-b', 'a', 'b')
        self.send('loose-parent', 'a', 'root')
        self.send('loose-child', 'root', 'a')
        self.finding('loose-finding', 'a')
        self.assertEqual(self.knowledge_ids('b'), ['loose-finding', 'shared'])

        self.call('ensemble', 'team', 'root', 'tight')
        self.send('tight-a-b', 'a', 'b')
        self.finding('tight-finding', 'c')
        self.assertEqual(self.knowledge_ids('a'), ['loose-finding', 'shared', 'tight-finding'])
        self.record('a', 'A is done.')
        self.record('b', 'B is done.')
        self.record('c', 'C is done.')
        self.assertEqual(self.sealed_records(), [])
        self.assertEqual(self.call('ensemble', 'team')['coupling'], 'tight')

    def test_an_ensemble_table_without_the_sealed_policy_accepts_it_and_keeps_its_members(self):
        self.team('loose')
        triggers = self.rows("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='ensembles' ORDER BY name")
        with sqlite3.connect(self.db) as db:
            db.execute('PRAGMA foreign_keys=OFF')
            db.execute('PRAGMA legacy_alter_table=ON')
            db.execute(OLD_ENSEMBLES.replace('TABLE ensembles', 'TABLE ensembles_old'))
            db.execute('INSERT INTO ensembles_old SELECT id,owner,coupling FROM ensembles')
            db.execute('DROP TABLE ensembles')
            db.execute('ALTER TABLE ensembles_old RENAME TO ensembles')
        self.assertNotIn("'sealed'", self.rows("SELECT sql FROM sqlite_master WHERE name='ensembles'")[0][0])

        self.call('ensemble', 'team', 'root', 'sealed')
        self.assertIn("'sealed'", self.rows("SELECT sql FROM sqlite_master WHERE name='ensembles'")[0][0])
        self.assertEqual(self.rows("SELECT session FROM ensemble_members WHERE ensemble='team' ORDER BY session"),
                         [(member,) for member in MEMBERS])
        self.assertEqual(self.rows('SELECT id,owner,coupling FROM ensembles'), [('team', 'root', 'sealed')])
        self.send_refused('migrated-a-b', 'a', 'b')
        self.call('ensemble-member', 'team', 'root', 'c', 'remove')
        self.assertEqual(self.rows("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='ensembles' ORDER BY name"),
                         triggers)
        self.assertEqual(self.rows('PRAGMA foreign_key_check'), [])


if __name__ == '__main__':
    unittest.main()
