"""Execute pre-spawn reconciliation SQL against disposable databases.

The string expressions come from production source. These checks qualify SQL
selection, row fencing and state preservation. Physical session-lock ownership,
filesystem observations and the public configure command require native tests.
"""
import ast
import pathlib
import re
import sqlite3
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
COORD = ROOT / 'bend2/src/coordinator'


def quote(value):
    return "'" + value.replace("'", "''") + "'"


class SqlSource:
    def __init__(self):
        self.definitions = {}
        for path in (COORD / 'commands.bend', COORD / 'pre-spawn.bend'):
            text = path.read_text()
            for match in re.finditer(r'^def (\w+)\(([^\n]*)\) -> String:\n', text, re.M):
                end = re.search(r'^def ', text[match.end():], re.M)
                body = text[match.end():match.end() + end.start()] if end else text[match.end():]
                body = '\n'.join(line for line in body.splitlines() if not line.lstrip().startswith('#')).strip()
                names = re.findall(r'\+?(\w+): String', match[2])
                self.definitions[match[1]] = (names, body)
        control = (COORD / 'control.bend').read_text()
        self.configure_predicate = re.search(
            r'configure_owned\(canonical,id,(C\.configure_(?:eligible|matches)\([^\n]*?\)),lock,', control)[1]

    def call(self, name, *values):
        if name == 'q':
            return quote(*values)
        names, body = self.definitions[name]
        self.assert_arity(name, names, values)
        return self.expression(body, dict(zip(names, values)))

    def expression(self, body, bindings):
        expression = body.replace('++', '+').replace('C.', '')
        tree = ast.parse('(' + expression + ')', mode='eval')
        allowed = (ast.Expression, ast.Constant, ast.BinOp, ast.Add, ast.Call, ast.Name, ast.Load)
        if any(not isinstance(node, allowed) for node in ast.walk(tree)):
            raise AssertionError('SQL fixture expects a pure string expression: ' + body)
        scope = {key: (lambda *args, selected=key: self.call(selected, *args)) for key in self.definitions}
        scope['q'] = quote
        scope.update(bindings)
        return eval(compile(tree, '<production SQL>', 'eval'), {'__builtins__': {}}, scope)

    def configure_expected(self, harness='omp', model='new-model', endpoint='["receiver"]'):
        return self.expression(self.configure_predicate, dict(
            id='film', harness=harness, model=model, endpoint=endpoint,
            expected_harness='omp', expected_model='old-model', expected_effort='high'))

    @staticmethod
    def assert_arity(name, names, values):
        if len(names) != len(values):
            raise AssertionError('SQL argument mismatch: ' + name)


class PreSpawnSql(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SqlSource()

    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
CREATE TABLE sessions(id TEXT PRIMARY KEY,harness TEXT,model TEXT,effort TEXT,native TEXT,workspace TEXT);
CREATE TABLE executions(session TEXT PRIMARY KEY,id TEXT,mode TEXT,directory TEXT,phase TEXT,status TEXT);
CREATE TABLE session_stops(session TEXT PRIMARY KEY);
CREATE TABLE messages(id TEXT PRIMARY KEY,body TEXT,receipt TEXT);
CREATE TABLE turns(id TEXT PRIMARY KEY,event TEXT);
INSERT INTO sessions VALUES('film','omp','old-model','high','retained-native','retained-workspace');
INSERT INTO messages VALUES('owed','Complete retained body. λ🙂',NULL);
INSERT INTO turns VALUES('prior-turn','Provider quota failure');
''')
        self.database = '/retained/orchestra.db'
        self.ident = "receive:film:1:quote'λ"
        self.directory = self.database + '.attempt-' + self.ident.encode().hex()
        self.expected = self.source.configure_expected()
        self.db.execute('INSERT INTO executions VALUES(?,?,?,?,?,?)',
                        ('film', self.ident, 'retained', self.directory, 'starting', ''))
        self.db.commit()

    def sql(self, name, *values):
        return self.source.call(name, *values)

    def release(self, ident=None, directory=None, expected=None):
        return self.sql('release_sql', 'film', ident or self.ident, directory or self.directory,
                        self.expected if expected is None else expected)

    def selected(self, expected=None):
        return self.db.execute(self.sql('selection_sql', self.database, 'film',
            self.expected if expected is None else expected)).fetchall()

    def configuration_allowed(self, model='new-model'):
        predicate = self.sql('configure_admitted', 'film', 'omp', model, '["receiver"]',
                             'omp', 'old-model', 'high')
        return bool(self.db.execute('SELECT ' + predicate).fetchone()[0])

    def snapshot(self):
        return {table: self.db.execute('SELECT * FROM ' + table).fetchall()
                for table in ('sessions', 'messages', 'turns')}

    def test_missing_pre_spawn_reconciliation_releases_the_configuration_guard(self):
        self.assertFalse(self.configuration_allowed())
        self.assertEqual(self.selected(), [(self.ident.encode().hex().upper() + '\t' + self.directory.encode().hex().upper(),)])
        before = self.snapshot()
        self.db.execute(self.release())
        self.assertTrue(self.configuration_allowed())
        self.assertEqual(self.db.execute('SELECT phase,status FROM executions').fetchone(),
                         ('exited', 'not spawned: attempt directory absent'))
        self.assertEqual(self.snapshot(), before)

    def test_reconciliation_preserves_a_replaced_attempt(self):
        self.db.execute("UPDATE executions SET id='replacement'")
        before = self.db.execute('SELECT * FROM executions').fetchall()
        self.db.execute(self.release())
        self.assertEqual(self.db.execute('SELECT * FROM executions').fetchall(), before)

    def test_reconciliation_preserves_a_different_directory(self):
        self.db.execute("UPDATE executions SET directory='/another/attempt'")
        self.assertEqual(self.selected(), [])
        self.db.execute(self.release())
        self.assertFalse(self.configuration_allowed())

    def test_other_modes_and_phases_retain_ownership(self):
        for mode, phase in [('direct', 'starting'), ('retained', 'running')]:
            with self.subTest(mode=mode, phase=phase):
                self.db.execute('UPDATE executions SET mode=?,phase=?', (mode, phase))
                self.assertEqual(self.selected(), [])
                self.db.execute(self.release())
                self.assertEqual(self.db.execute('SELECT mode,phase FROM executions').fetchone(), (mode, phase))
                self.assertFalse(self.configuration_allowed())

    def test_stop_preserves_the_admission(self):
        self.db.execute("INSERT INTO session_stops VALUES('film')")
        self.assertEqual(self.selected(), [])
        self.db.execute(self.release())
        self.assertEqual(self.db.execute('SELECT phase FROM executions').fetchone()[0], 'starting')
        self.assertFalse(self.configuration_allowed())

    def test_mismatched_expected_route_preserves_the_admission(self):
        expected = self.sql('configure_matches', 'film', 'omp', 'old-model', 'low')
        self.assertEqual(self.selected(expected), [])
        self.db.execute(self.release(expected=expected))
        self.assertEqual(self.db.execute('SELECT phase FROM executions').fetchone()[0], 'starting')

    def test_failed_transaction_preserves_the_original_admission(self):
        before = self.db.execute('SELECT * FROM executions').fetchall()
        with self.assertRaises(sqlite3.OperationalError):
            self.db.executescript('BEGIN IMMEDIATE;' + self.release() + 'SELECT * FROM absent;COMMIT;')
        self.db.rollback()
        self.assertEqual(self.db.execute('SELECT * FROM executions').fetchall(), before)

    def test_ineligible_requested_route_preserves_the_admission_and_session(self):
        for harness, model, endpoint in [('minimax', 'new-model', ''),
                                         ('omp', '', '["receiver"]'),
                                         ('omp', 'new-model', 'invalid-json')]:
            with self.subTest(harness=harness, model=model, endpoint=endpoint):
                self.db.execute("UPDATE executions SET phase='starting',status=''")
                before = self.snapshot()
                execution = self.db.execute('SELECT * FROM executions').fetchall()
                predicate = self.sql('configure_admitted', 'film', harness, model, endpoint,
                                     'omp', 'old-model', 'high')
                self.assertFalse(self.db.execute('SELECT ' + predicate).fetchone()[0])
                expected = self.source.configure_expected(harness, model, endpoint)
                self.db.execute(self.release(expected=expected))
                self.assertEqual(self.db.execute('SELECT * FROM executions').fetchall(), execution)
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(self.selected(expected), [])

    def test_same_model_effort_change_keeps_the_owned_attempt(self):
        self.assertTrue(self.configuration_allowed('old-model'))
        self.assertEqual(self.db.execute('SELECT phase FROM executions').fetchone()[0], 'starting')


if __name__ == '__main__':
    unittest.main()
