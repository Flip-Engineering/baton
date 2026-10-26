"""Exercise retained Codex EOF projection through the source SQL builders.

CODEX_EOF_SOURCE selects a target checkout for the same SQLite contract.
This fixture does not execute Bend or a native recovery process.
"""
import ast
import json
import os
import pathlib
import re
import sqlite3
import types
import unittest


ROOT = pathlib.Path(os.environ.get(
    'CODEX_EOF_SOURCE', pathlib.Path(__file__).resolve().parents[2]))
PLAYER = 'consol-1008-sonnet-20261022'
PARENT = 'runtime-ds-rescue-coordinator-20261019'
REPORT = 'receive:' + PLAYER + ':1138351:5551a488ae561f9b9664e47516faf746'
FALLBACK = 'Player process ended without a native result (exit 0).'


class CommandBuilders:
    def __init__(self, builders):
        self.builders = builders

    def __getattr__(self, name):
        return self.builders[name]


class Builders(dict):
    """Evaluate selected pure string builders and their scalar arguments."""

    def __init__(self, source):
        super().__init__()
        self.source = source
        self['C'] = CommandBuilders(self)
        self.update(
            q=lambda value: "'" + value.replace("'", "''") + "'",
            Bool=types.SimpleNamespace(
                pick=lambda _type, condition, yes, no: yes if condition else no,
                **{'or': lambda left, right: left or right}),
            String=types.SimpleNamespace(eq=lambda left, right: left == right))

    def body(self, name, result=r'[^\n]+'):
        match = re.search(r'^def ' + re.escape(name) + r'\((.*?)\) -> ' + result + r':\n'
                          r'((?:  .*(?:\n|$))+)', self.source, re.M)
        if match is None:
            raise KeyError(name)
        return match[1], match[2]

    def __missing__(self, name):
        signature, body = self.body(name, 'String')
        arguments = [part.split(':', 1)[0].strip().lstrip('+')
                     for part in signature.split(',') if part]

        def build(*values):
            scope = dict(zip(arguments, values))
            statements = []
            for line in body.splitlines():
                line = line.strip()
                if line.startswith('++'):
                    statements[-1] += ' ' + line
                else:
                    statements.append(line)
            for statement in statements[:-1]:
                binding = re.fullmatch(r'\+(\w+)\s*=\s*(.*)', statement)
                if binding is None:
                    raise ValueError('unsupported builder binding: ' + statement)
                scope[binding[1]] = self.evaluate(binding[2], scope)
            return self.evaluate(statements[-1], scope)
        self[name] = build
        return build

    def evaluate(self, expression, arguments):
        parts = re.split(r'("(?:[^"\\]|\\.)*")', expression)
        expression = ''.join(
            part if index % 2 else part.replace('++', '+').replace('Bool.or(', 'either(')
            for index, part in enumerate(parts))
        tree = ast.parse(expression, mode='eval')
        allowed = (ast.Expression, ast.Constant, ast.Name, ast.Load, ast.Call,
                   ast.Attribute, ast.BinOp, ast.Add)
        if any(not isinstance(node, allowed) for node in ast.walk(tree)):
            raise ValueError('unsupported builder expression')
        scope = Builders(self.source)
        scope.update(self)
        scope.update(arguments)
        scope['either'] = getattr(self['Bool'], 'or')
        return eval(compile(tree, '<source SQL builder>', 'eval'),
                    {'__builtins__': {}}, scope)


class CodexEofFallback(unittest.TestCase):
    def setUp(self):
        self.turn = (ROOT / 'bend2/src/coordinator/turn.bend').read_text()
        commands = (ROOT / 'bend2/src/coordinator/commands.bend').read_text()
        self.builders = Builders(self.turn + '\n' + commands)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE sessions(id TEXT PRIMARY KEY, parent TEXT, native TEXT,
                                  observed_model TEXT);
            CREATE TABLE session_roles(session TEXT PRIMARY KEY, role TEXT);
            CREATE TABLE session_stops(session TEXT PRIMARY KEY);
            CREATE TABLE messages(seq INTEGER PRIMARY KEY, id TEXT UNIQUE,
                                  sender TEXT, recipient TEXT, kind TEXT,
                                  body TEXT, receipt TEXT);
            CREATE TABLE turns(id TEXT PRIMARY KEY, worker TEXT, event TEXT);
        ''')
        self.db.executemany('INSERT INTO sessions VALUES(?,?,?,?)',
                            [(PLAYER, PARENT, 'retained-thread', None),
                             (PARENT, None, None, None), ('operator', None, None, None)])
        self.db.execute('INSERT INTO messages(id,sender,recipient,kind,body) '
                        'VALUES(?,?,?,?,?)', ('guidance', PARENT, PLAYER, 'guidance', 'Continue.'))
        self.message = {'type': 'item.completed', 'item': {
            'id': 'final', 'type': 'agent_message', 'text': 'Complete final: 雪 🌍'}}
        self.terminal = {'type': 'turn.completed', 'usage': {
            'input_tokens': 47, 'output_tokens': 11}}

    def stored(self, body=FALLBACK, receipt=None, **coordinates):
        self.db.execute('INSERT INTO messages(id,sender,recipient,kind,body,receipt) '
                        'VALUES(?,?,?,?,?,?)',
                        (REPORT, coordinates.get('sender', PLAYER),
                         coordinates.get('recipient', PARENT),
                         coordinates.get('kind', 'report'), body, receipt))

    def report_row(self):
        return self.db.execute('SELECT id,sender,recipient,kind,body,receipt '
                               'FROM messages WHERE id=?', (REPORT,)).fetchone()

    def script(self, sql, bindings=None):
        rows = []
        statement = ''
        for character in sql:
            statement += character
            if character == ';' and sqlite3.complete_statement(statement):
                cursor = self.db.execute(statement, bindings or {})
                if cursor.description:
                    rows.extend(cursor.fetchall())
                statement = ''
        if statement.strip():
            raise ValueError('incomplete SQL: ' + statement)
        return rows

    def event(self, mode):
        message = json.dumps(self.message, ensure_ascii=False)
        terminal = json.dumps(self.terminal, ensure_ascii=False)
        if mode == 'legacy':
            sql = self.builders['codex_result_sql'](message + '\n' + terminal)
            bindings = {}
        else:
            sql = self.builders['codex_span_result_sql'](
                'NULL' if mode == 'terminal-span' else '?1',
                '?1' if mode == 'terminal-span' else self.builders['q'](terminal))
            bindings = {'1': terminal if mode == 'terminal-span' else message}
        event = self.db.execute(sql, bindings).fetchone()[0]
        expected = {'type': 'result', 'is_error': int(self.terminal['type'] == 'turn.failed'),
                    'nativeEvent': self.terminal,
                    'result': (self.terminal['error']['message']
                               if self.terminal['type'] == 'turn.failed'
                               else self.message['item']['text'])}
        self.assertEqual(json.loads(event), expected)
        return event, message, terminal, bindings

    def project(self, mode, sealed=False):
        event, message, terminal, bindings = self.event(mode)
        function = 'codex_report' if mode == 'legacy' else 'codex_span_observe_fields'
        _, body = self.builders.body(function)
        query = re.search(r'recorded : String <- IO.try\(String,DB.Sql.query\(db,(.*)\)\)', body)[1]
        recorded = str(self.db.execute(self.builders.evaluate(
            query, {'id': REPORT, 'player': PLAYER})).fetchone()[0]) + '\n'
        if mode == 'legacy':
            seal = re.search(r'C.Observe\{id,player,event,(.*)\}', body)[1]
        else:
            seal = re.search(r'effective_seal : Bool <- IO.pure\(Bool,(.*)\)', body)[1]
        effective = self.builders.evaluate(seal, {'sealed': sealed, 'recorded': recorded})
        if mode == 'legacy':
            sql = self.builders['observe_sql'](REPORT, PLAYER, event, effective)
        else:
            sql = self.builders['codex_span_observe_sql'](
                REPORT, PLAYER, 'NULL' if mode == 'terminal-span' else '?1',
                '?1' if mode == 'terminal-span' else self.builders['q'](terminal), effective)
            # The maintained span transaction owns BEGIN/COMMIT.
            self.db.commit()
        return event, self.script(sql, bindings)

    def assert_no_conflict(self, rows):
        for row in rows:
            if row and isinstance(row[0], str) and row[0].startswith('{'):
                self.assertNotEqual(json.loads(row[0]).get('error'), 'message-id-conflict')

    def failed_terminal(self):
        self.terminal = {'type': 'turn.failed', 'error': {
            'message': 'Provider failure 雪 🌍 "complete"\n' * 400, 'code': 'retained-error'},
            'usage': {'input_tokens': 83, 'output_tokens': 17}, 'extra': {'diagnostic': 'keep'}}

    def test_fallback_then_successful_eof_preserves_original_report(self):
        self.stored(receipt='already-read')
        original = self.report_row()
        for mode in ('legacy', 'message-span'):
            with self.subTest(mode=mode):
                _, rows = self.project(mode)
                self.assert_no_conflict(rows)
                self.assertEqual(self.report_row(), original)
                self.assertEqual(self.db.execute('SELECT * FROM turns').fetchall(), [])

    def test_fallback_then_failed_eof_keeps_complete_native_error(self):
        self.failed_terminal()
        self.stored()
        original = self.report_row()
        for mode in ('legacy', 'message-span', 'terminal-span'):
            with self.subTest(mode=mode):
                event, rows = self.project(mode)
                self.assert_no_conflict(rows)
                self.assertEqual(json.loads(event)['nativeEvent'], self.terminal)
                self.assertEqual(self.report_row(), original)
                self.assertEqual(self.db.execute('SELECT * FROM turns').fetchall(), [])

    def test_fresh_success_records_final_text_and_native_turn(self):
        for mode in ('legacy', 'message-span'):
            with self.subTest(mode=mode):
                self.db.execute('DELETE FROM messages WHERE id=?', (REPORT,))
                self.db.execute('DELETE FROM turns')
                event, rows = self.project(mode)
                self.assert_no_conflict(rows)
                self.assertEqual(self.report_row()[4:], (self.message['item']['text'], None))
                turn = self.db.execute('SELECT id,worker,event FROM turns').fetchone()
                self.assertEqual(turn[:2], (REPORT, PLAYER))
                self.assertEqual(json.loads(turn[2]), json.loads(event))

    def test_fresh_failure_records_the_whole_structured_error(self):
        self.failed_terminal()
        for mode in ('legacy', 'message-span', 'terminal-span'):
            with self.subTest(mode=mode):
                self.db.execute('DELETE FROM messages WHERE id=?', (REPORT,))
                self.db.execute('DELETE FROM turns')
                event, rows = self.project(mode)
                self.assert_no_conflict(rows)
                self.assertEqual(json.loads(self.report_row()[4]), json.loads(event))
                self.assertEqual(json.loads(self.db.execute('SELECT event FROM turns').fetchone()[0]),
                                 json.loads(event))

    def test_repeated_eof_keeps_fallback_receipt_and_pending_guidance(self):
        self.stored(receipt='already-read')
        original = self.report_row()
        for mode in ('legacy', 'message-span', 'legacy'):
            _, rows = self.project(mode)
            self.assert_no_conflict(rows)
            self.assertEqual(self.report_row(), original)
            self.assertEqual(self.db.execute('SELECT receipt FROM messages WHERE id="guidance"').fetchone(),
                             (None,))

    def test_existing_native_turn_keeps_its_report_and_event(self):
        self.stored('Earlier final', 'already-read')
        self.db.execute('INSERT INTO turns VALUES(?,?,?)', (REPORT, PLAYER, '{"original":1}'))
        original = self.report_row()
        for mode in ('legacy', 'message-span'):
            _, rows = self.project(mode)
            self.assert_no_conflict(rows)
            self.assertEqual(self.report_row(), original)
            self.assertEqual(self.db.execute('SELECT event FROM turns').fetchone(), ('{"original":1}',))

    def test_wrong_message_coordinates_keep_the_typed_conflict(self):
        for difference in ({'sender': PARENT}, {'recipient': PLAYER}, {'kind': 'guidance'}):
            for mode in ('legacy', 'message-span'):
                with self.subTest(difference=difference, mode=mode):
                    self.db.execute('DELETE FROM messages WHERE id=?', (REPORT,))
                    self.stored(**difference)
                    original = self.report_row()
                    _, rows = self.project(mode)
                    conflicts = [json.loads(row[0]) for row in rows
                                 if row[0] and row[0].startswith('{"error":')]
                    self.assertEqual([row['error'] for row in conflicts], ['message-id-conflict'])
                    self.assertEqual(self.report_row(), original)
                    self.assertEqual(self.db.execute('SELECT * FROM turns').fetchall(), [])

    def test_other_turn_worker_does_not_seal_the_report(self):
        self.stored()
        self.db.execute('INSERT INTO turns VALUES(?,?,?)', (REPORT, PARENT, '{}'))
        recorded = self.db.execute(self.builders['codex_report_recorded_sql'](PLAYER, REPORT)).fetchone()
        self.assertEqual(recorded, (0,))

    def test_empty_fallback_is_still_preserved(self):
        self.stored('', 'already-read')
        for mode in ('legacy', 'message-span'):
            _, rows = self.project(mode)
            self.assert_no_conflict(rows)
            self.assertEqual(self.report_row()[4:], ('', 'already-read'))

    def test_parentless_conductor_preserves_its_operator_report(self):
        self.db.execute('UPDATE sessions SET parent=NULL WHERE id=?', (PLAYER,))
        self.db.executemany('INSERT INTO session_roles VALUES(?,?)',
                            [(PLAYER, 'conductor'), ('operator', 'operator')])
        self.stored(recipient='operator')
        _, rows = self.project('legacy')
        self.assert_no_conflict(rows)
        self.assertEqual(self.report_row()[2:5], ('operator', 'report', FALLBACK))

    def test_finalization_reuses_a_fallback_without_a_turn(self):
        self.stored()
        _, body = self.builders.body('prepare_finished')
        expression = re.search(r'result : String <- IO.try\(String,DB.Sql.query\(db,(.*)\)\)', body)[1]
        sql = self.builders.evaluate(expression, {'id': REPORT, 'player': PLAYER})
        self.assertEqual(str(self.db.execute(sql).fetchone()[0]), '1')
        self.assertEqual(self.db.execute('SELECT * FROM turns').fetchall(), [])

    def test_existing_conflict_note_selection_preserves_its_identity(self):
        self.stored()
        event, _, _, _ = self.event('legacy')
        state = self.db.execute(self.builders['completion_state_sql'](REPORT, PLAYER, event)).fetchone()
        note = self.db.execute(self.builders['completion_note_id_sql'](REPORT, event)).fetchone()
        self.assertEqual(state, ('conflict',))
        self.assertEqual(note, (REPORT + ':observation-conflict:unknown',))
        self.assertEqual(self.report_row()[4:], (FALLBACK, None))


if __name__ == '__main__':
    unittest.main()
