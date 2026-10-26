"""Check recovery's stored-report selection through its source SQL builders.

RETAINED_REPORT_SOURCE selects the target checkout for the same contract.
These tests execute SQLite statements and do not invoke a native runtime.
"""
import ast
import os
import pathlib
import re
import sqlite3
import types
import unittest

ROOT = pathlib.Path(os.environ.get(
    'RETAINED_REPORT_SOURCE', pathlib.Path(__file__).resolve().parents[2]))
PLAYER = 'flip-myflip-k3-lead-20261020'
REPORT = ('receive:' + PLAYER + ':2438360:1c42a8d0e219561292af7558884b92d2')
ORIGINAL = 'Player process ended without a native result (exit 0).'
FALLBACK = ('Player process ended without a native result (unknown after keeper loss). '
            'Output: retained/native.log. Stderr: retained/native.stderr')


class SqlBuilders(dict):
    """Evaluate the string concatenations used by the selected SQL builders."""
    def __init__(self, source):
        super().__init__()
        self.source = source
        self['q'] = lambda value: "'" + value.replace("'", "''") + "'"
        self['C'] = types.SimpleNamespace(
            q=self['q'], report_recipient=lambda value: self['report_recipient'](value))

    def __missing__(self, name):
        match = re.search(r'^def ' + re.escape(name) + r'\((.*?)\) -> String:\n'
                          r'((?:  .*(?:\n|$))+)', self.source, re.M)
        if match is None:
            raise KeyError(name)
        arguments = [part.split(':', 1)[0].strip().lstrip('+')
                     for part in match[1].split(',')]
        expression = ' '.join(line.strip() for line in match[2].splitlines())

        def build(*values):
            return self.evaluate(expression, dict(zip(arguments, values)))
        self[name] = build
        return build

    def evaluate(self, expression, arguments):
        # Preserve string literal contents while translating Bend concatenation.
        parts = re.split(r'("(?:[^"\\]|\\.)*")', expression)
        expression = ''.join(part if index % 2 else part.replace('++', '+')
                             for index, part in enumerate(parts))
        tree = ast.parse(expression, mode='eval')
        allowed = (ast.Expression, ast.Constant, ast.Name, ast.Load, ast.Call,
                   ast.Attribute, ast.BinOp, ast.Add)
        if any(not isinstance(node, allowed) for node in ast.walk(tree)):
            raise ValueError('unsupported SQL builder expression')
        scope = SqlBuilders(self.source)
        scope.update(self)
        scope.update(arguments)
        return eval(compile(tree, '<SQL builder>', 'eval'), {'__builtins__': {}}, scope)


class RetainedReportReplay(unittest.TestCase):
    def setUp(self):
        turn = (ROOT / 'bend2/src/coordinator/turn.bend').read_text()
        commands = (ROOT / 'bend2/src/coordinator/commands.bend').read_text()
        self.builders = SqlBuilders(turn + '\n' + commands)
        # Read the actual preparation call on both target and candidate.
        prepare = turn.split('def prepare_finished(', 1)[1].split('\ndef ', 1)[0]
        expression = re.search(r'DB.Sql.query\(db,(.*)\)\)', prepare)[1]
        self.present_sql = self.builders.evaluate(expression, {'id': REPORT, 'player': PLAYER})
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE sessions(id TEXT PRIMARY KEY, parent TEXT);
            CREATE TABLE session_roles(session TEXT PRIMARY KEY, role TEXT);
            CREATE TABLE messages(id TEXT PRIMARY KEY, sender TEXT, recipient TEXT,
                                  kind TEXT, body TEXT, receipt TEXT);
            CREATE TABLE turns(id TEXT PRIMARY KEY);
        ''')
        self.db.executemany('INSERT INTO sessions VALUES(?,?)',
                            [(PLAYER, 'operator'), ('operator', None)])

    def stored(self, sender=PLAYER, recipient='operator', kind='report',
               body=ORIGINAL, receipt=None):
        self.db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?)',
                        (REPORT, sender, recipient, kind, body, receipt))

    def present(self):
        return str(self.db.execute(self.present_sql).fetchone()[0]) == '1'

    def test_stored_fallback_is_reused_without_a_native_turn(self):
        self.stored()
        self.assertTrue(self.present())
        self.assertEqual(self.db.execute('SELECT body,receipt FROM messages').fetchone(),
                         (ORIGINAL, None))
        self.assertEqual(self.db.execute('SELECT * FROM turns').fetchall(), [])

    def test_read_stored_report_keeps_its_receipt(self):
        self.stored(receipt='native-reviewed')
        self.assertTrue(self.present())
        self.assertEqual(self.db.execute('SELECT body,receipt FROM messages').fetchone(),
                         (ORIGINAL, 'native-reviewed'))

    def test_empty_report_body_is_still_a_stored_report(self):
        self.stored(body='')
        self.assertTrue(self.present())

    def test_parentless_conductor_reuses_its_operator_report(self):
        self.db.execute('UPDATE sessions SET parent=NULL WHERE id=?', (PLAYER,))
        self.db.executemany('INSERT INTO session_roles VALUES(?,?)',
                            [(PLAYER, 'conductor'), ('operator', 'operator')])
        self.stored()
        self.assertTrue(self.present())

    def test_other_message_id_does_not_supply_the_result(self):
        self.stored()
        self.db.execute('UPDATE messages SET id=?', (REPORT + ':observation',))
        self.assertFalse(self.present())

    def test_absent_report_still_needs_a_fallback(self):
        self.assertFalse(self.present())

    def test_native_turn_keeps_the_existing_result_path(self):
        self.db.execute('INSERT INTO turns VALUES(?)', (REPORT,))
        self.assertTrue(self.present())

    def test_wrong_identity_keeps_typed_message_conflicts(self):
        q = self.builders['q']
        conflict = self.builders['message_conflict_sql'](
            q(REPORT), q(PLAYER), self.builders['report_recipient'](q(PLAYER)),
            q('report'), q(FALLBACK), '1')
        for difference in ({'sender': 'operator'}, {'recipient': PLAYER}, {'kind': 'guidance'}):
            with self.subTest(difference=difference):
                self.db.execute('DELETE FROM messages')
                self.stored(**difference)
                self.assertFalse(self.present())
                row = self.db.execute(conflict).fetchone()
                self.assertIn('"error":"message-id-conflict"', row[0])
                self.assertEqual(self.db.execute('SELECT body FROM messages').fetchone()[0],
                                 ORIGINAL)


if __name__ == '__main__':
    unittest.main()
