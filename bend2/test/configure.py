"""A configured provider-route change keeps an existing Player's assignment, work and pending input."""
import importlib.util
import fcntl
import json
import os
import pathlib
import shutil
import sqlite3
import unittest
from contextlib import closing

ROOT = pathlib.Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'),
                                                  pathlib.Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


identity = load('control-identity')


class Configure(unittest.TestCase):
    # The shared fixture harness is reused without inheriting its own cases.
    read_count = identity.ControlIdentity.read_count
    git = identity.ControlIdentity.git
    call = identity.ControlIdentity.call
    initialize_empty_accounts = identity.controls.Control.initialize_empty_accounts
    dispatch = identity.ControlIdentity.dispatch
    accept = identity.ControlIdentity.accept
    owned_processes = identity.ControlIdentity.owned_processes
    process_names = identity.ControlIdentity.process_names
    producers = identity.ControlIdentity.producers
    accept_any = identity.ControlIdentity.accept_any
    capture_child_output = identity.ControlIdentity.capture_child_output
    child_communication = identity.ControlIdentity.child_communication
    action = identity.ControlIdentity.action
    finish = identity.ControlIdentity.finish
    rows = identity.ControlIdentity.rows
    eventually = identity.ControlIdentity.eventually
    process_rows = identity.ControlIdentity.process_rows
    exited = identity.ControlIdentity.exited
    close_fixtures = identity.ControlIdentity.close_fixtures

    def setUp(self):
        identity.ControlIdentity.setUp(self)
        # Native receivers resolve these assets from the installed package.
        for name in ('dsh-worker.mjs', 'omp-completion.mjs'):
            shutil.copy2(ROOT / 'bend2/scripts' / name, self.helper.parent / name)
        shutil.copy2(ROOT / 'bend2/harness/native-history.mjs',
                     self.helper.parent / 'native-history.mjs')
        # The fixture resolves the session it serves from the model it was launched with, so
        # both routes this file configures name the same Player.
        config = self.directory / 'fixture.json'
        settings = json.loads(config.read_text())
        settings['sessions'] = {'kimi-code/k3': 'leaf', 'gpt-6-astra': 'leaf'}
        config.write_text(json.dumps(settings))

    def root(self):
        identity.ControlIdentity.root(self)
        self.initialize_empty_accounts()

    def recruit(self, session, harness='omp', model='kimi-code/k3', effort='low'):
        """Recruit a Player and disconnect the default receiver of its recruitment.

        recruit registers a receiver that runs the harness command found on PATH, which is an
        installed client on a runner. These cases record their receiver with configure or
        receiver, so input sent before that step stays pending.
        """
        self.call('recruit', session, 'root', harness, model, effort, self.repo,
                  session + '-branch', self.checkouts / session, self.base)
        return self.call('connect', session, '', '')

    def receiver_endpoint(self, session, model, log):
        return ['node', str(self.helper.resolve()), 'launch', '--registry', str(self.registry.resolve()),
                '--model-key', model, '--repository', 'Flip-Engineering/baton',
                '--', str(self.binary.resolve()), str(self.db.resolve()),
                'receive', session, str(self.fixture.resolve()), '', '', '', str(log.resolve())]

    def route(self, session, harness, model, effort, expected, log=None, ok=True):
        log = log if log is not None else self.directory / (session + '-configure.jsonl')
        return self.call('configure', session, harness, model, effort, self.fixture, log,
                         *expected, ok=ok)

    def assignment(self, session):
        row = self.call('session', session)
        return {key: row[key] for key in ('id', 'parent', 'harness', 'model', 'effort', 'native',
                                          'endpoint', 'endpointArgv', 'workspace', 'branch', 'base')}

    def native_recorded(self, session, native):
        """Wait until the session records the started native's identity.

        The fixture reads its prompt's input with `read`, and a read by a native whose identity
        the session does not record yet is refused (#1412).
        """
        self.eventually(lambda: self.call('session', session)['native'] == native['native'])

    def input_index(self, session):
        """The session's input of every state by sequence, ID, sender and kind.

        The index records no read. inbox with bodies records the session's reads, and the
        native that the new route starts would then find no task.
        """
        return [(row['seq'], row['id'], row['sender'], row['kind'])
                for row in self.call('inbox', session, '--index', '--state', 'all')]

    def messages(self):
        with closing(sqlite3.connect(self.db)) as db:
            return db.execute('SELECT id, sender, recipient, kind, body, receipt '
                              'FROM messages ORDER BY seq').fetchall()

    def ended(self, pid):
        """Wait for the end of a process that is not a child of this test."""
        def absent():
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            return False
        self.eventually(absent)

    def session_lock_path(self, session):
        info = os.stat(self.db)
        key = 'owner-%x-%x' % (info.st_dev, info.st_ino)
        return pathlib.Path('/tmp/baton2-%u' % os.geteuid()) / (
            key + '.lock-' + session.encode().hex())

    def hold_session_lock(self, session):
        path = self.session_lock_path(session)
        path.parent.mkdir(parents=True, exist_ok=True)
        held = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.addCleanup(lambda: (fcntl.flock(held, fcntl.LOCK_UN), os.close(held)))
        return held

    def receiver_released(self, session):
        with self.session_lock_path(session).open('rb') as guard:
            try:
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
        return True

    def test_route_change_rebuilds_the_endpoint_and_preserves_the_assignment(self):
        self.root()
        self.recruit('leaf')
        self.call('message', 'retained-task', 'root', 'leaf', 'task', self.task.read_text())
        log = self.directory / 'leaf.jsonl'
        before = self.assignment('leaf')
        inbox = self.input_index('leaf')
        messages = self.messages()
        changed = self.route('leaf', 'omp', 'gpt-6-astra', 'high',
                             ('omp', 'kimi-code/k3', 'low'), log=log)
        self.assertEqual((changed['harness'], changed['model'], changed['effort']),
                         ('omp', 'gpt-6-astra', 'high'))
        self.assertEqual(changed['endpointArgv'], self.receiver_endpoint('leaf', 'gpt-6-astra', log))
        self.assertIn('gpt-6-astra', changed['endpoint'])
        self.assertNotIn('kimi-code/k3', changed['endpoint'])
        for field in ('id', 'parent', 'native', 'workspace', 'branch', 'base'):
            self.assertEqual(changed[field], before[field], field)
        self.assertEqual(self.input_index('leaf'), inbox)
        self.assertEqual(self.messages(), messages)
        stream, native = self.accept('leaf')
        self.assertEqual(native['args'][native['args'].index('--model') + 1], 'gpt-6-astra')
        self.assertEqual(native['cwd'], before['workspace'])
        self.assertIn('[id: retained-task]', native['prompt'])
        self.native_recorded('leaf', native)
        self.assertIsNone(self.call('delivery', 'retained-task')['receipt'])
        self.finish(stream)
        self.exited('leaf')
        self.assertGreater(self.read_count('retained-task'), 0)

    def test_connect_preserves_the_latest_native_across_multiple_route_changes(self):
        self.root()
        self.recruit('leaf')
        self.call('connect', 'leaf', 'first-native', '')
        changed = self.route('leaf', 'omp', 'gpt-6-astra', 'low',
                             ('omp', 'kimi-code/k3', 'low'))
        self.assertEqual(changed['native'], '')
        self.call('connect', 'leaf', 'second-native', changed['endpoint'])
        changed = self.route('leaf', 'omp', 'kimi-code/k3', 'low',
                             ('omp', 'gpt-6-astra', 'low'))
        self.assertEqual(changed['native'], '')
        for retired in ('first-native', 'second-native'):
            self.assertEqual(self.call('connect', 'leaf', retired, changed['endpoint'])['native'], '')
        self.call('connect', 'leaf', 'current-native', changed['endpoint'])
        for retired in ('first-native', 'second-native'):
            self.assertEqual(self.call('connect', 'leaf', retired, changed['endpoint'])['native'],
                             'current-native')
        self.assertEqual(self.call('connect', 'leaf', '', '')['native'], '')

    def test_the_first_model_of_an_attached_conversation_keeps_the_conversation(self):
        self.root()
        self.call('attach', 'leaf', 'omp', 'running-native', '')
        named = self.route('leaf', 'omp', 'kimi-code/k3', 'low', ('omp', '', ''))
        self.assertEqual((named['model'], named['native']), ('kimi-code/k3', 'running-native'))
        moved = self.route('leaf', 'omp', 'gpt-6-astra', 'low', ('omp', 'kimi-code/k3', 'low'))
        self.assertEqual((moved['model'], moved['native']), ('gpt-6-astra', ''))

    def test_same_route_command_and_log_rebinds_the_endpoint(self):
        self.root()
        self.recruit('leaf')
        log = self.directory / 'rebound.jsonl'
        changed = self.route('leaf', 'omp', 'kimi-code/k3', 'low',
                             ('omp', 'kimi-code/k3', 'low'), log=log)
        self.assertEqual(changed['endpointArgv'], self.receiver_endpoint('leaf', 'kimi-code/k3', log))


    def test_same_route_command_without_log_is_refused(self):
        self.root()
        self.recruit('leaf')
        before = self.assignment('leaf')
        refused = self.call('configure', 'leaf', 'omp', 'kimi-code/k3', 'low',
                            self.fixture, '', 'omp', 'kimi-code/k3', 'low', ok=False)
        self.assertEqual(refused['code'], 2)
        self.assertIn('requires both --command and --output-log', refused['stderr'])
        self.assertEqual(self.assignment('leaf'), before)

    def test_route_change_fences_a_delayed_expected_route_and_leaves_the_row_alone(self):
        self.root()
        self.recruit('leaf')
        before = self.assignment('leaf')
        messages = self.messages()
        refused = self.route('leaf', 'omp', 'gpt-6-astra', 'high',
                             ('omp', 'kimi-code/k3', 'max'), ok=False)
        self.assertEqual(refused['code'], 2)
        self.assertIn('configure-refused', refused['stderr'])
        self.assertEqual(self.assignment('leaf'), before)
        self.assertEqual(self.messages(), messages)
        changed = self.route('leaf', 'omp', 'gpt-6-astra', 'high', ('omp', 'kimi-code/k3', 'low'))
        self.assertEqual(changed['model'], 'gpt-6-astra')
        moved = self.assignment('leaf')
        delayed = self.route('leaf', 'omp', 'gpt-6-astra', 'high',
                             ('omp', 'kimi-code/k3', 'low'), ok=False)
        self.assertEqual(delayed['code'], 2)
        self.assertIn('configure-refused', delayed['stderr'])
        self.assertEqual(self.assignment('leaf'), moved)

    def test_route_change_refuses_an_owned_attempt_a_stop_and_a_missing_session(self):
        self.root()
        self.recruit('leaf')
        before = self.assignment('leaf')
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO executions(session,id,mode,directory,phase,status) "
                       "VALUES('leaf','attempt-1','retained','','running','')")
            db.commit()
        active = self.route('leaf', 'omp', 'gpt-6-astra', 'high',
                            ('omp', 'kimi-code/k3', 'low'), ok=False)
        self.assertEqual(active['code'], 2)
        self.assertIn('configure-refused', active['stderr'])
        self.assertEqual(self.assignment('leaf'), before)
        execution = self.rows("SELECT * FROM executions WHERE session='leaf'")
        changed = self.call('configure', 'leaf', 'omp', 'kimi-code/k3', 'max', '',
                            self.directory / 'unused-log.jsonl', 'omp', 'kimi-code/k3', 'low')
        self.assertEqual(changed['effort'], 'max')
        self.assertEqual(self.assignment('leaf'), dict(before, effort='max'))
        self.assertEqual(self.rows("SELECT * FROM executions WHERE session='leaf'"), execution)
        before = self.assignment('leaf')
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("DELETE FROM executions WHERE session='leaf'")
            db.commit()
        self.call('stop', 'leaf', 'idle-stop', 'Controlled idle stop.')
        stopped = self.route('leaf', 'omp', 'gpt-6-astra', 'high',
                             ('omp', 'kimi-code/k3', 'max'), ok=False)
        self.assertEqual(stopped['code'], 2)
        self.assertIn('configure-refused', stopped['stderr'])
        self.assertEqual(self.assignment('leaf'), before)
        missing = self.route('missing', 'omp', 'gpt-6-astra', 'high',
                             ('omp', 'kimi-code/k3', 'low'), ok=False)
        self.assertEqual(missing['code'], 2)
        self.assertIn('not registered', missing['stderr'])

    def test_route_change_keeps_a_starting_attempt_without_its_recorded_directory(self):
        """A missing directory is no evidence that the attempt's native is absent."""
        self.root()
        self.recruit('leaf')
        before = self.assignment('leaf')
        missing = self.directory / 'missing-attempt'
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO executions(session,id,mode,directory,phase,status) "
                       "VALUES('leaf','attempt-missing','retained',?,'starting','')",
                       (str(missing),))
            db.commit()
        refused = self.route('leaf', 'omp', 'gpt-6-astra', 'high',
                             ('omp', 'kimi-code/k3', 'low'), ok=False)
        self.assertEqual(refused['code'], 2)
        self.assertIn('configure-refused', refused['stderr'])
        self.assertEqual(self.assignment('leaf'), before)
        self.assertFalse(missing.exists())
        execution = self.rows("SELECT * FROM executions WHERE session='leaf'")
        self.assertEqual([(row['id'], row['phase'], row['status']) for row in execution],
                         [('attempt-missing', 'starting', '')])

    def test_route_change_retires_a_held_starting_attempt_without_a_launch(self):
        self.root()
        self.recruit('leaf')
        held = self.directory / 'held-attempt'
        held.mkdir()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO executions(session,id,mode,directory,phase,status) "
                       "VALUES('leaf','attempt-held','retained',?,'starting','')",
                       (str(held),))
            db.commit()
        changed = self.route('leaf', 'omp', 'gpt-6-astra', 'high',
                             ('omp', 'kimi-code/k3', 'low'))
        self.assertEqual(changed['model'], 'gpt-6-astra')
        execution = self.rows("SELECT * FROM executions WHERE session='leaf'")
        self.assertEqual([(row['id'], row['phase'], row['status']) for row in execution],
                         [('attempt-held', 'exited', 'start failed')])

    def test_route_change_preserves_a_locked_prelaunch_attempt(self):
        self.root()
        self.recruit('leaf')
        attempt = self.directory / 'prelaunch-attempt'
        attempt.mkdir()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO executions(session,id,mode,directory,phase,status) "
                       "VALUES('leaf','attempt-prelaunch','retained',?,'starting','')",
                       (str(attempt),))
            db.commit()
        self.hold_session_lock('leaf')
        before = self.assignment('leaf')
        refused = self.route('leaf', 'omp', 'gpt-6-astra', 'high',
                             ('omp', 'kimi-code/k3', 'low'), ok=False)
        self.assertEqual(refused['code'], 2)
        self.assertIn('configure-refused', refused['stderr'])
        self.assertEqual(self.assignment('leaf'), before)
        execution = self.rows("SELECT * FROM executions WHERE session='leaf'")
        self.assertEqual([(row['id'], row['phase'], row['status']) for row in execution],
                         [('attempt-prelaunch', 'starting', '')])

    def test_same_route_effort_change_preserves_a_stranded_attempt(self):
        self.root()
        self.recruit('leaf')
        missing = self.directory / 'effort-missing-attempt'
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO executions(session,id,mode,directory,phase,status) "
                       "VALUES('leaf','attempt-effort','retained',?,'starting','')",
                       (str(missing),))
            db.commit()
        changed = self.route('leaf', 'omp', 'kimi-code/k3', 'max',
                             ('omp', 'kimi-code/k3', 'low'))
        self.assertEqual(changed['effort'], 'max')
        execution = self.rows("SELECT * FROM executions WHERE session='leaf'")
        self.assertEqual([(row['id'], row['phase'], row['status']) for row in execution],
                         [('attempt-effort', 'starting', '')])

    def seed_claim(self, session):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT OR REPLACE INTO wake_claims(session,state,owner,generation) "
                       "VALUES(?,?,?,?)", (session, 'claimed', 'old-driver', 3))
            db.execute("INSERT OR REPLACE INTO wake_claim_tickets(session,directory,owner,generation) "
                       "VALUES(?,?,?,?)", (session, str(self.directory / 'old-attempt'), 'old-driver', 3))
            db.commit()

    def claim_rows(self, session):
        with closing(sqlite3.connect(self.db)) as db:
            return (db.execute("SELECT session,state,owner,generation FROM wake_claims "
                               "WHERE session=?", (session,)).fetchall(),
                    db.execute("SELECT session,directory,owner,generation FROM wake_claim_tickets "
                               "WHERE session=?", (session,)).fetchall())

    def test_route_change_retires_the_claim_and_ticket_of_the_replaced_attempt(self):
        self.root()
        self.recruit('leaf')
        self.seed_claim('leaf')
        seeded = self.claim_rows('leaf')
        self.assertEqual((len(seeded[0]), len(seeded[1])), (1, 1))
        self.route('leaf', 'omp', 'gpt-6-astra', 'high', ('omp', 'kimi-code/k3', 'low'))
        self.assertEqual(self.claim_rows('leaf'), ([], []))

    def test_refused_stale_expected_route_keeps_the_claim_and_ticket(self):
        self.root()
        self.recruit('leaf')
        self.route('leaf', 'omp', 'gpt-6-astra', 'high', ('omp', 'kimi-code/k3', 'low'))
        self.seed_claim('leaf')
        seeded = self.claim_rows('leaf')
        # The request names the route the session already records, but the expected route is
        # stale, so the update is refused. The recorded route equals the requested route; the
        # claim must still stay.
        stale = self.route('leaf', 'omp', 'gpt-6-astra', 'high',
                           ('omp', 'kimi-code/k3', 'low'), ok=False)
        self.assertEqual(stale['code'], 2)
        self.assertIn('configure-refused', stale['stderr'])
        self.assertEqual(self.claim_rows('leaf'), seeded)

    def test_refused_route_change_with_a_live_attempt_keeps_the_claim_and_ticket(self):
        self.root()
        self.recruit('leaf')
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO executions(session,id,mode,directory,phase,status) "
                       "VALUES('leaf','attempt-live','retained','','running','')")
            db.commit()
        self.seed_claim('leaf')
        seeded = self.claim_rows('leaf')
        refused = self.route('leaf', 'omp', 'gpt-6-astra', 'high',
                             ('omp', 'kimi-code/k3', 'low'), ok=False)
        self.assertEqual(refused['code'], 2)
        self.assertIn('configure-refused', refused['stderr'])
        self.assertEqual(self.claim_rows('leaf'), seeded)

    def test_same_route_save_with_a_live_attempt_keeps_the_claim_and_ticket(self):
        self.root()
        self.recruit('leaf')
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO executions(session,id,mode,directory,phase,status) "
                       "VALUES('leaf','attempt-live','retained','','running','')")
            db.commit()
        self.seed_claim('leaf')
        seeded = self.claim_rows('leaf')
        changed = self.route('leaf', 'omp', 'kimi-code/k3', 'max', ('omp', 'kimi-code/k3', 'low'))
        self.assertEqual(changed['effort'], 'max')
        self.assertEqual(self.claim_rows('leaf'), seeded)
        self.assertEqual([row['phase'] for row in
                          self.rows("SELECT phase FROM executions WHERE session='leaf'")],
                         ['running'])

    @unittest.skipIf(os.geteuid() == 0, 'requires an unprivileged owner')
    def test_route_change_keeps_an_attempt_with_unreadable_status(self):
        self.root()
        self.recruit('leaf')
        attempt = self.directory / 'unreadable-attempt'
        attempt.mkdir()
        (attempt / 'status').write_text('')
        attempt.chmod(0)
        self.addCleanup(attempt.chmod, 0o700)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO executions(session,id,mode,directory,phase,status) "
                       "VALUES('leaf','attempt-unreadable','retained',?,'starting','')",
                       (str(attempt),))
            db.commit()
        before = self.assignment('leaf')
        refused = self.route('leaf', 'omp', 'gpt-6-astra', 'high',
                             ('omp', 'kimi-code/k3', 'low'), ok=False)
        self.assertEqual(refused['code'], 2)
        self.assertIn('configure-refused', refused['stderr'])
        self.assertEqual(self.assignment('leaf'), before)
        execution = self.rows("SELECT * FROM executions WHERE session='leaf'")
        self.assertEqual([(row['id'], row['phase'], row['status']) for row in execution],
                         [('attempt-unreadable', 'starting', '')])

    def test_effort_change_keeps_the_running_turn_and_launches_the_next_turn_with_max(self):
        self.root()
        self.recruit('leaf', effort='high')
        log = self.directory / 'original-receiver.jsonl'
        self.call('receiver', 'leaf', self.fixture, log)
        self.dispatch('dispatch-file', 'current-task', 'root', 'leaf', 'task', self.task)
        stream, native = self.accept('leaf')
        self.assertEqual(native['args'][native['args'].index('--thinking') + 1], 'high')

        def observed_session():
            session = self.call('session', 'leaf')
            return session if session['native'] else None

        before = self.eventually(observed_session)
        execution = self.rows("SELECT * FROM executions WHERE session='leaf'")
        self.assertEqual(execution[0]['phase'], 'running')
        manifest = pathlib.Path(execution[0]['directory']) / 'manifest'
        retained = manifest.read_bytes()
        messages = self.messages()
        changed = self.call('configure', 'leaf', 'omp', 'kimi-code/k3', 'max', '',
                            self.directory / 'unused-future-log.jsonl',
                            'omp', 'kimi-code/k3', 'high')
        self.assertEqual(changed['effort'], 'max')
        for field in ('id', 'parent', 'harness', 'model', 'native', 'endpoint', 'endpointArgv',
                      'workspace', 'branch', 'base', 'observedHarness', 'observedModel', 'observedEffort'):
            self.assertEqual(changed[field], before[field], field)
        self.assertEqual(self.rows("SELECT * FROM executions WHERE session='leaf'"), execution)
        self.assertEqual(manifest.read_bytes(), retained)
        self.assertEqual(self.messages(), messages)
        self.finish(stream)
        self.exited('leaf')

        self.dispatch('dispatch-file', 'next-task', 'root', 'leaf', 'task', self.task)
        next_stream, next_native = self.accept('leaf')
        self.assertEqual(next_native['args'][next_native['args'].index('--thinking') + 1], 'max')
        self.assertEqual(next_native['native'], native['native'])
        self.assertEqual(next_native['cwd'], before['workspace'])
        self.assertIn('[id: next-task]', next_native['prompt'])
        self.finish(next_stream)
        self.exited('leaf')
        self.assertGreater(self.read_count('next-task'), 0)

    def test_effort_change_on_a_stopped_session_preserves_its_stop_and_pending_input(self):
        self.root()
        self.recruit('leaf', harness='muse', model='gpt-6-astra', effort='high')
        self.call('receiver', 'leaf', self.fixture, self.directory / 'original-receiver.jsonl')
        self.call('bind', 'leaf', 'saved-native', 'muse', 'gpt-6-astra', 'high')
        self.call('message', 'pending-task', 'root', 'leaf', 'task', self.task.read_text())
        self.call('stop', 'leaf', 'explicit-stop', 'Retain the stopped session.')
        before = self.call('session', 'leaf')
        stops = self.rows("SELECT * FROM session_stops WHERE session='leaf'")
        messages = self.messages()
        changed = self.call('configure', 'leaf', 'muse', 'gpt-6-astra', 'max', '',
                            self.directory / 'unused-future-log.jsonl',
                            'muse', 'gpt-6-astra', 'high')
        self.assertEqual(changed, dict(before, effort='max'))
        self.assertEqual(self.rows("SELECT * FROM session_stops WHERE session='leaf'"), stops)
        self.assertEqual(self.messages(), messages)
        self.assertEqual(self.rows("SELECT * FROM executions WHERE session='leaf'"), [])
        self.assertEqual(self.controls, [])

    def test_route_change_refuses_an_unmapped_model_an_unsupported_harness_and_an_empty_model(self):
        self.root()
        self.recruit('leaf')
        before = self.assignment('leaf')
        unmapped = self.route('leaf', 'omp', 'zai/glm-5.3-flash', 'high',
                              ('omp', 'kimi-code/k3', 'low'), ok=False)
        self.assertEqual(unmapped['code'], 2)
        self.assertIn('identity check failed for recorded model zai/glm-5.3-flash', unmapped['stderr'])
        self.assertEqual(self.assignment('leaf'), before)
        unsupported = self.route('leaf', 'minimax', 'gpt-6-astra', 'high',
                                 ('omp', 'kimi-code/k3', 'low'), ok=False)
        self.assertEqual(unsupported['code'], 2)
        self.assertIn('configure-refused', unsupported['stderr'])
        self.assertEqual(self.assignment('leaf'), before)
        empty = self.route('leaf', 'omp', '', 'high', ('omp', 'kimi-code/k3', 'low'), ok=False)
        self.assertEqual(empty['code'], 2)
        self.assertIn('identity check failed for recorded model  for repository Flip-Engineering/baton:',
                      empty['stderr'])
        self.assertEqual(self.assignment('leaf'), before)

    def test_route_change_to_muse_and_claude_keeps_delivery_available(self):
        self.root()
        self.recruit('leaf')
        expected = ('omp', 'kimi-code/k3', 'low')
        fixture = self.directory / 'fixture.json'
        for harness in ('muse', 'claude-code'):
            with self.subTest(harness=harness):
                # Each harness opens a conversation of its own; the previous one is retired.
                fixture.write_text(json.dumps({**json.loads(fixture.read_text()),
                                               'native': harness + '-conversation'}))
                log = self.directory / (harness + '-configured.jsonl')
                changed = self.route('leaf', harness, 'gpt-6-astra', 'high', expected, log=log)
                self.assertEqual((changed['harness'], changed['model'], changed['effort']),
                                 (harness, 'gpt-6-astra', 'high'))
                self.assertEqual(changed['endpointArgv'],
                                 self.receiver_endpoint('leaf', 'gpt-6-astra', log))
                self.assertEqual(changed['parent'], 'root')
                self.assertEqual(changed['branch'], 'leaf-branch')
                message = harness + '-configured-task'
                delivery = self.dispatch('dispatch-file', message, 'root', 'leaf', 'task', self.task)
                stream, native = self.accept('leaf')
                if harness == 'claude-code':
                    intro = next(line for line in native['prompt'].splitlines()
                                 if line.startswith('Continue your Baton assignment from the history file '))
                    history = pathlib.Path(intro.split('history file ', 1)[1].split('. Open the file', 1)[0])
                    snapshot = json.loads(history.read_text())
                    self.assertEqual(snapshot['brief'], message)
                    self.assertEqual(snapshot['previous']['harness'], 'muse')
                    self.assertNotIn(self.task.read_text(), native['prompt'])
                    self.call('as', 'leaf', 'read', message)
                else:
                    self.assertIn('[id: ' + message + ']', native['prompt'])
                self.assertEqual(native['args'][native['args'].index('--model') + 1], 'gpt-6-astra')
                self.native_recorded('leaf', native)
                self.finish(stream)
                self.exited('leaf')
                self.eventually(lambda: self.receiver_released('leaf'))
                self.assertGreater(self.read_count(message), 0)
                # The delivery process holds the session lock until it ends, and a route change is
                # refused while the lock is held.
                self.ended(delivery['deliveryPid'])
                expected = (harness, 'gpt-6-astra', 'high')

    def test_the_configured_route_launches_its_next_receive_with_the_new_model(self):
        self.root()
        self.recruit('leaf')
        self.call('message', 'retained-task', 'root', 'leaf', 'task', self.task.read_text())
        log = self.directory / 'leaf.jsonl'
        changed = self.route('leaf', 'omp', 'gpt-6-astra', 'high',
                             ('omp', 'kimi-code/k3', 'low'), log=log)
        self.assertEqual(changed['model'], 'gpt-6-astra')
        stream, native = self.accept('leaf')
        self.assertEqual(native['args'][native['args'].index('--model') + 1], 'gpt-6-astra')
        self.assertEqual(native['args'][native['args'].index('--thinking') + 1], 'high')
        self.assertEqual(native['cwd'], changed['workspace'])
        self.assertIn('retained-task', native['prompt'])
        self.native_recorded('leaf', native)
        self.assertEqual(self.action(stream, read_prompt=True), {'read': True})
        body = 'The selected provider executed the retained input.'
        self.finish(stream, body)
        self.exited('leaf')
        self.eventually(lambda: any(row['reportBody'] == body for row in self.call('turns', 'leaf')))
        self.assertGreater(self.read_count('retained-task'), 0)


if __name__ == '__main__':
    unittest.main()
