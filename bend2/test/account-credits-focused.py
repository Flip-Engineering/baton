"""Focused native account/fallback behavior tests.

These drive the focused native account-credits-entry, which imports the same
accounts.bend functions the coordinator uses. They run without a full Main.
"""
import json
import os
import pathlib
import sqlite3
import subprocess
import tempfile
import unittest
from decimal import Decimal

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENTRY = pathlib.Path(os.environ.get('BATON2_ACCOUNT_ENTRY', ROOT / '.scratch/bend2/account-credits-entry'))
CREDIT_EVENT = json.dumps({
    'type': 'result', 'is_error': True,
    'result': 'Your credit balance is too low to access the Anthropic API.',
    'api_error_status': 402,
})
# The terminal every Claude Code attempt on claude-max-incognito returned after
# its organization disabled subscription access (issue #1420).
DISABLED_ORG_EVENT = json.dumps({
    'type': 'result', 'is_error': True,
    'result': '403 Your organization has disabled Claude subscription access for Claude Code',
})


class FocusedAccountCredits(unittest.TestCase):
    def setUp(self):
        self.directory = pathlib.Path(tempfile.mkdtemp(prefix='account-focused-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(self.directory, ignore_errors=True))
        self.db = self.directory / 'test.db'
        sqlite3.connect(self.db).close()
        # First account read installs the coordinator schema.
        self.assertEqual(self.account('read').returncode, 0)
        self.execute("INSERT INTO sessions(id,parent,harness) VALUES('root',NULL,'claude-code')")
        self.execute("INSERT INTO sessions(id,parent,harness) VALUES('leaf','root','claude-code')")
        self.execute("INSERT INTO sessions(id,parent,harness) VALUES('other','root','claude-code')")
        self.execute("INSERT INTO messages(id,sender,recipient,kind,body) VALUES('task-1','root','leaf','task','original task')")

    def execute(self, sql, parameters=()):
        with sqlite3.connect(self.db) as database:
            database.execute(sql, parameters)
            database.commit()

    def query(self, sql, parameters=()):
        with sqlite3.connect(self.db) as database:
            return database.execute(sql, parameters).fetchall()

    def entry(self, *arguments):
        return subprocess.run([str(ENTRY), str(self.db), *arguments], capture_output=True, text=True)

    def account(self, action, label='', provider='', harness='', funding='', secret='', organization='', detail='', session=''):
        completed = self.entry('account', action, label, provider, harness, funding, secret, organization, detail, session)
        return completed

    def json_account(self, action, **fields):
        completed = self.account(action, **fields)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    def record(self, label, harness='claude-code', funding='subscription', secret='/fixture/store', provider='anthropic'):
        return self.account('record', label, provider, harness, funding, secret)

    def legacy_credit_account(self, primary_secret=None):
        self.execute("INSERT INTO accounts(id,provider,harness,funding,secret_ref,organization,priority) "
                     "VALUES('claude-credit-normal','anthropic','claude-code','api_key','file:/fixture/legacy','org-legacy','7')")
        if primary_secret is not None:
            self.execute("INSERT INTO accounts(id,provider,harness,funding,secret_ref,organization) "
                         "VALUES('claude-credit-primary','anthropic','claude-code','api_key',?,'org-legacy')",
                         (primary_secret,))
        self.execute("INSERT INTO account_attempts(attempt,session,account,funding,secret_ref) "
                     "VALUES('legacy-attempt','leaf','claude-credit-normal','api_key','file:/fixture/legacy')")
        self.execute("INSERT INTO credit_reservations(request,account,organization) "
                     "VALUES('legacy-request','claude-credit-normal','org-legacy')")
        self.execute("INSERT INTO credit_authorizations(attempt,account) VALUES('legacy-auth','claude-credit-normal')")
        self.execute("INSERT INTO credit_observations(id,organization,fact,state,source,observed_at,authority) "
                     "VALUES('claude-credit-normal:legacy','org-legacy','promotional_credit','unavailable','fixture','0','operator')")
        sidecar = pathlib.Path(str(self.db) + '.account-' + 'leaf'.encode().hex())
        sidecar.write_text('previous-account\nclaude-credit-normal\n')
        recorded = self.record('unrelated', secret='/fixture/unrelated')
        self.assertEqual(recorded.returncode, 0, recorded.stderr)
        return sidecar

    def test_credit_rename_preserves_session_binding_and_lineage(self):
        sidecar = self.legacy_credit_account()
        self.assertEqual(self.current('leaf'), 'claude-credit-primary')
        self.assertEqual(sidecar.read_text(), 'previous-account\nclaude-credit-normal\nclaude-credit-primary\n')
        self.assertEqual(self.query("SELECT id,secret_ref,priority FROM accounts WHERE id LIKE 'claude-credit-%'"),
                         [('claude-credit-primary', 'file:/fixture/legacy', '7')])
        for table in ('account_attempts', 'credit_reservations', 'credit_authorizations'):
            self.assertEqual(self.query('SELECT account FROM ' + table), [('claude-credit-primary',)])
        self.assertEqual(self.query('SELECT id FROM credit_observations'), [('claude-credit-primary:legacy',)])
        self.assertEqual(self.current('leaf'), 'claude-credit-primary')
        self.assertEqual(sidecar.read_text().splitlines()[-2:], ['claude-credit-normal', 'claude-credit-primary'])

    def test_credit_rename_preserves_conflicting_credentials_and_history(self):
        sidecar = self.legacy_credit_account('file:/fixture/different')
        self.json_account('read')
        self.assertEqual(self.current('leaf'), 'claude-credit-normal')
        self.assertEqual(sidecar.read_text(), 'previous-account\nclaude-credit-normal\n')
        self.assertEqual(self.query("SELECT secret_ref FROM accounts WHERE id='claude-credit-primary'"),
                         [('file:/fixture/different',)])
        for table in ('account_attempts', 'credit_reservations', 'credit_authorizations'):
            self.assertEqual(self.query('SELECT account FROM ' + table), [('claude-credit-normal',)])

    def test_credit_rename_merges_matching_credentials(self):
        self.legacy_credit_account('file:/fixture/legacy')
        self.assertEqual(self.current('leaf'), 'claude-credit-primary')
        self.assertEqual(self.query("SELECT account,secret_ref FROM account_attempts"),
                         [('claude-credit-primary', 'file:/fixture/legacy')])

    def current(self, session, harness='claude-code'):
        completed = self.entry('current', session, harness)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def bind(self, label, session):
        completed = self.account('bind', label, session=session)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def handoff(self, session, event=CREDIT_EVENT):
        completed = self.entry('handoff', session, 'turn-' + session, event)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def history_needed(self, first, second, harness='claude-code'):
        completed = self.entry('history-needed', first, second, harness)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def test_record_and_read_keep_the_funding_route_and_leave_the_organization_unknown(self):
        row = self.json_account('record', label='claude-max', provider='anthropic', harness='claude-code', funding='subscription', secret='/fixture/store')['accounts'][0]
        self.assertEqual((row['id'], row['funding'], row['organization'], row['organizationKnown']),
                         ('claude-max', 'subscription', '', 0))
        self.assertEqual(self.json_account('read', label='claude-max')['accounts'][0], row)

    def test_record_refuses_a_label_a_route_or_a_reference_it_cannot_use(self):
        for label, provider, harness, funding, secret in (
                ('two words', 'anthropic', 'claude-code', 'subscription', '/fixture/store'),
                ('claude-max', '', 'claude-code', 'subscription', '/fixture/store'),
                ('claude-max', 'anthropic', 'gemini', 'subscription', '/fixture/store'),
                ('claude-max', 'anthropic', 'claude-code', 'trial', '/fixture/store'),
                ('claude-max', 'anthropic', 'claude-code', 'subscription', '')):
            refused = self.record(label, harness, funding, secret, provider)
            self.assertEqual(refused.returncode, 2, refused.stderr)
        self.assertEqual(self.json_account('read')['accounts'], [])

    def test_omp_api_account_launches_with_its_native_provider_store(self):
        self.execute("INSERT INTO sessions(id,parent,harness) VALUES('omp-leaf','root','omp')")
        recorded = self.record('omp-key', harness='omp', funding='api_key',
                               provider='openai', secret='/fixture/omp agent')
        self.assertEqual(recorded.returncode, 0, recorded.stderr)
        self.observe('omp-key', 'org-openai')
        self.bind('omp-key', 'omp-leaf')
        gate = self.entry('gate', 'omp-leaf', 'omp', 'omp-attempt')
        self.assertEqual(gate.returncode, 0, gate.stderr)
        self.assertEqual(gate.stdout.strip(), 'PI_CODING_AGENT_DIR=/fixture/omp agent')
        self.entry('attempt', 'omp-leaf', 'omp', 'omp-attempt', '')
        self.assertEqual(self.query("SELECT account,funding,organization,secret_ref,workload FROM account_attempts"),
                         [('omp-key', 'api_key', 'org-openai', '/fixture/omp agent', 'omp')])

    def test_omp_organization_refusal_retains_its_account_and_notifies_the_parent(self):
        self.execute("INSERT INTO sessions(id,parent,harness) VALUES('omp-leaf','root','omp')")
        self.assertEqual(self.record('omp-key', harness='omp', funding='api_key', provider='openai').returncode, 0)
        self.record('omp-sub', harness='omp', provider='openai', secret='/fixture/personal')
        self.bind('omp-key', 'omp-leaf')
        event = json.dumps({'type': 'agent_end', 'messages': [
            {'role': 'assistant', 'stopReason': 'error', 'errorMessage': '402 Insufficient Balance'}]})
        ended = self.entry('handoff', 'omp-leaf', 'turn-omp', event)
        self.assertEqual(ended.returncode, 0, ended.stderr)
        self.assertEqual(ended.stdout.strip(), 'exhausted')
        self.assertEqual(self.current('omp-leaf', 'omp'), 'omp-key')
        reports = self.query("SELECT recipient,body FROM messages WHERE sender='omp-leaf' AND kind='report'")
        self.assertTrue(any(recipient == 'root' and 'organization API account refused' in body
                            and 'Provider: openai. Account: omp-key.' in body
                            and '402 Insufficient Balance' in body
                            for recipient, body in reports), reports)
        self.assertEqual(self.query("SELECT body FROM messages WHERE id LIKE '%:account-exhausted'"), [])
        self.assertEqual(self.query("SELECT body FROM messages WHERE id='task-1'"), [('original task',)])

    def test_omp_api_funding_selection_keeps_its_route(self):
        self.record('omp-sub', harness='omp', provider='openai')
        self.assertEqual(self.record('omp-key', harness='omp', funding='api_key', provider='openai').returncode, 0)
        self.assertEqual(self.json_account('select', harness='omp', funding='api_key')['selected'], 'omp-key')

    def test_codex_and_muse_api_key_routes_are_refused(self):
        for harness in ('codex', 'muse'):
            refused = self.record(harness + '-key', harness=harness, funding='api_key', provider='openai')
            self.assertEqual(refused.returncode, 2, refused.stderr)
        self.assertEqual(self.json_account('read')['accounts'], [])

    def test_rerecording_a_label_with_different_fields_is_refused(self):
        self.record('claude-api', funding='api_key', secret='file:/fixture/one')
        same = self.record('claude-api', funding='api_key', secret='file:/fixture/one')
        self.assertEqual(same.returncode, 0, same.stderr)
        refused = self.record('claude-api', funding='api_key', secret='file:/fixture/rotated')
        self.assertEqual(refused.returncode, 2, refused.stderr)
        self.assertEqual(self.json_account('read', label='claude-api')['accounts'][0]['secretRef'], 'file:/fixture/one')

    def test_the_pool_names_a_chronological_decrease_without_a_conflict(self):
        self.record('claude-max')
        self.record('claude-api', funding='api_key', secret='file:/fixture/api')
        self.observe('claude-max', 'org-fixture')
        self.observe('claude-api', 'org-fixture')
        pooled = self.json_account('pool', organization='org-fixture')['organizations'][0]
        self.assertEqual(pooled['observationState'], 'unknown')
        self.import_credit('claude-max', 'org-fixture', '200.00', 1760000001000)
        self.import_credit('claude-api', 'org-fixture', '184.32', 1760000002000)
        pooled = self.json_account('pool', organization='org-fixture')['organizations'][0]
        fact = {row['fact']: row for row in pooled['facts']}['promotional_credit']
        self.assertFalse(fact['conflict'])
        self.assertEqual(fact['balance'], '184.32')
        self.assertEqual(sorted(row['balance'] for row in fact['readings']), ['184.32', '200.00'])
        chosen = self.json_account('select', harness='claude-code', funding='api_key')
        self.assertEqual((chosen['selected'], chosen['creditEligible'], chosen['observationState']),
                         ('claude-api', True, 'reported'))

    def test_the_pool_names_conflicting_balances_at_the_same_observation_time(self):
        self.record('claude-max')
        self.record('claude-api', funding='api_key', secret='file:/fixture/api')
        self.observe('claude-max', 'org-fixture')
        self.observe('claude-api', 'org-fixture')
        self.import_credit('claude-max', 'org-fixture', '200.00', 1760000002000)
        self.import_credit('claude-api', 'org-fixture', '184.32', 1760000002000)
        pooled = self.json_account('pool', organization='org-fixture')['organizations'][0]
        fact = {row['fact']: row for row in pooled['facts']}['promotional_credit']
        self.assertTrue(fact['conflict'])
        self.assertEqual(sorted(row['balance'] for row in fact['readings']), ['184.32', '200.00'])

    def test_bind_requires_a_session_whose_harness_the_account_records(self):
        self.execute("INSERT INTO sessions(id,parent,harness) VALUES('omp-leaf','root','omp')")
        self.record('claude-max')
        refused = self.account('bind', 'claude-max', session='omp-leaf')
        self.assertEqual(refused.returncode, 2, refused.stderr)
        self.record('omp-main', harness='omp', secret='/fixture/omp')
        self.bind('omp-main', 'omp-leaf')

    def test_an_observation_verifies_the_organization_and_records_its_source(self):
        self.record('claude-api', funding='api_key', secret='file:/fixture/api')
        saved = self.observe('claude-api', 'org-fixture')
        row = saved['accounts'][0]
        self.assertEqual((row['organization'], row['verifiedAt']), ('org-fixture', '1760000000000'))
        self.assertEqual((saved['observation']['state'], saved['observation']['authority']), ('reported', 'operator'))

    def test_an_unavailable_observation_keeps_the_condition_and_leaves_the_amount_unknown(self):
        self.record('claude-max')
        self.observe('claude-max', 'org-fixture')
        saved = self.observe_detail('claude-max', json.dumps({
            'operation': 'cost', 'state': 'unavailable', 'observedAt': 1760000002000,
            'source': 'anthropic-admin-api:/v1/organizations/cost_report',
            'condition': 'httpError', 'detail': '403 Forbidden'}))
        self.assertEqual((saved['observation']['fact'], saved['observation']['state'], saved['observation']['balance']),
                         ('external_spend', 'unavailable', ''))
        pooled = self.json_account('pool', organization='org-fixture')['organizations'][0]
        facts = {row['fact']: row for row in pooled['facts']}
        self.assertEqual(facts['external_spend']['state'], 'unavailable')

    def test_a_credit_import_requires_a_verified_organization_and_a_canonical_decimal(self):
        self.record('claude-max')
        refused = self.import_credit('claude-max', 'org-fixture', '200.00')
        self.assertEqual(refused.returncode, 2, refused.stderr)
        self.observe('claude-max', 'org-fixture')
        for balance in ('two hundred', '-200', '1e3', '1.2.3', ''):
            refused = self.import_credit('claude-max', 'org-fixture', balance)
            self.assertEqual(refused.returncode, 2, refused.stderr)
        saved = self.import_credit('claude-max', 'org-fixture', '200.00')
        self.assertEqual((saved['observation']['fact'], saved['observation']['balance']), ('promotional_credit', '200.00'))

    def test_the_pool_counts_two_accounts_of_one_organization_once(self):
        self.record('claude-max')
        self.record('claude-api', funding='api_key', secret='file:/fixture/api')
        self.observe('claude-max', 'org-fixture')
        self.observe('claude-api', 'org-fixture')
        self.import_credit('claude-max', 'org-fixture', '200.00')
        pooled = self.json_account('pool')['organizations']
        self.assertEqual(len(pooled), 1)
        self.assertEqual(sorted((row['id'], row['state']) for row in pooled[0]['accounts']),
                         [('claude-api', 'active'), ('claude-max', 'active')])

    def test_selection_prefers_an_unavailable_free_organization_and_never_gates_on_a_balance(self):
        self.record('claude-max')
        self.record('claude-api', funding='api_key', secret='file:/fixture/api')
        self.observe('claude-max', 'org-max')
        self.observe('claude-api', 'org-api')
        self.import_credit('claude-max', 'org-max', '0.00', 1760000001000)
        self.assertEqual(self.json_account('select', harness='claude-code')['selected'], 'claude-max')
        self.import_credit('claude-max', 'org-max', '', 1760000004000, state='unavailable')
        chosen = self.json_account('select', harness='claude-code', funding='subscription')
        self.assertEqual((chosen['selected'], chosen['preferredByObservation']), ('claude-max', False))

    def test_the_launch_records_the_funding_route_for_the_attempt(self):
        self.record('claude-max')
        self.bind('claude-max', 'leaf')
        self.execute("INSERT INTO executions(session,id,mode,directory,phase,status) VALUES('leaf','exec-1','direct','attempt-1','running','')")
        completed = self.entry('attempt', 'leaf', 'claude-code', 'attempt-1', '')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        attempts = self.json_account('attempts', session='leaf')['attempts']
        self.assertEqual((attempts[0]['account'], attempts[0]['funding'], attempts[0]['turn']),
                         ('claude-max', 'subscription', 'exec-1'))

    def test_exhaustion_advances_the_bound_account_and_records_the_next_attempt(self):
        self.record('claude-a')
        self.record('claude-b')
        self.bind('claude-a', 'leaf')
        self.assertEqual(self.handoff('leaf'), 'advanced')
        self.assertEqual(self.current('leaf'), 'claude-b')

    def test_the_last_account_exhaustion_records_the_fact_and_wakes_the_conductor(self):
        self.record('claude-only')
        self.bind('claude-only', 'leaf')
        self.assertEqual(self.handoff('leaf'), 'exhausted')
        bodies = [row[0] for row in self.query("SELECT body FROM messages WHERE kind='report' AND sender='leaf'")]
        self.assertTrue(any(body.startswith('account order held: seat leaf (claude-code)')
                            and '1 claude-only refused' in body and 'Owed input stays queued' in body
                            for body in bodies), bodies)
        self.assertEqual(self.query("SELECT DISTINCT recipient FROM messages WHERE body LIKE 'account order held:%'"),
                         [('root',)])

    def test_exhaustion_on_one_session_leaves_another_sessions_binding_untouched(self):
        for label in ('claude-a', 'claude-b', 'claude-c'):
            self.record(label)
        self.bind('claude-a', 'leaf')
        self.bind('claude-c', 'other')
        self.assertEqual(self.handoff('leaf'), 'advanced')
        self.assertEqual(self.current('leaf'), 'claude-b')
        self.assertEqual(self.current('other'), 'claude-c')

    def test_exhaustion_preserves_the_owed_task_input(self):
        self.record('claude-a')
        self.record('claude-b')
        self.bind('claude-a', 'leaf')
        self.handoff('leaf')
        self.assertEqual(self.query("SELECT body FROM messages WHERE id='task-1'"), [('original task',)])
        self.assertEqual(self.query("SELECT count(*) FROM messages WHERE kind='guidance' AND recipient='leaf'"), [(0,)])

    def test_deactivate_records_the_state_the_operator_and_the_time(self):
        self.record('claude-a')
        self.record('claude-b')
        saved = self.json_account('deactivate', label='claude-a')
        row = saved['accounts'][0]
        self.assertEqual((row['id'], row['state'], row['stateAuthority']), ('claude-a', 'inactive', 'operator'))
        self.assertTrue(row['stateAt'])
        kept = self.json_account('read', label='claude-b')['accounts'][0]
        self.assertEqual((kept['state'], kept['stateAuthority'], kept['stateAt']), ('active', '', ''))

    def test_deactivate_of_an_unrecorded_label_is_refused(self):
        refused = self.account('deactivate', 'missing')
        self.assertEqual(refused.returncode, 2, refused.stderr)

    def test_deactivate_keeps_the_first_actor_and_time(self):
        self.record('claude-a')
        first = self.json_account('deactivate', label='claude-a')['accounts'][0]
        again = self.json_account('deactivate', label='claude-a')['accounts'][0]
        self.assertEqual((again['state'], again['stateAuthority'], again['stateAt']),
                         ('inactive', first['stateAuthority'], first['stateAt']))

    def test_selection_skips_a_deactivated_account(self):
        self.record('claude-a')
        self.record('claude-b')
        self.json_account('deactivate', label='claude-a')
        self.assertEqual(self.json_account('select', harness='claude-code')['selected'], 'claude-b')
        self.json_account('deactivate', label='claude-b')
        refused = self.account('select', harness='claude-code')
        self.assertEqual(refused.returncode, 2, refused.stderr)

    def test_the_pool_shows_each_accounts_state(self):
        self.record('claude-a')
        self.record('claude-b')
        self.observe('claude-a', 'org-fixture')
        self.observe('claude-b', 'org-fixture')
        pooled = self.json_account('pool', organization='org-fixture')['organizations'][0]
        self.assertEqual({row['id']: row['state'] for row in pooled['accounts']},
                         {'claude-a': 'active', 'claude-b': 'active'})
        self.json_account('deactivate', label='claude-a')
        pooled = self.json_account('pool', organization='org-fixture')['organizations'][0]
        self.assertEqual({row['id']: row['state'] for row in pooled['accounts']},
                         {'claude-a': 'inactive', 'claude-b': 'active'})

    def test_an_advance_skips_a_deactivated_account(self):
        self.record('claude-a')
        self.record('claude-b')
        self.record('claude-c')
        self.bind('claude-a', 'leaf')
        self.json_account('deactivate', label='claude-b')
        self.assertEqual(self.handoff('leaf'), 'advanced')
        self.assertEqual(self.current('leaf'), 'claude-c')

    def test_a_disabled_organization_403_is_recorded_on_the_account_and_advances(self):
        self.record('claude-a')
        self.record('claude-b')
        self.bind('claude-a', 'leaf')
        self.assertEqual(self.handoff('leaf', DISABLED_ORG_EVENT), 'advanced')
        self.assertEqual(self.current('leaf'), 'claude-b')
        rows = self.query("SELECT account,window,reset_source,receipt FROM usage_windows WHERE account='claude-a'")
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual((rows[0][1], rows[0][2]), ('', 'provider-message'))
        self.assertIn('provider-reported subscription access disabled', rows[0][3])
        self.assertIn('organization has disabled', rows[0][3])

    def test_a_disabled_organization_403_on_the_last_account_reports_exhaustion(self):
        self.record('claude-only')
        self.bind('claude-only', 'leaf')
        self.assertEqual(self.handoff('leaf', DISABLED_ORG_EVENT), 'exhausted')
        bodies = [row[0] for row in self.query("SELECT body FROM messages WHERE kind='report' AND sender='leaf'")]
        self.assertTrue(any('provider-reported subscription access disabled' in body for body in bodies), bodies)

    def test_an_unrelated_disabled_wording_does_not_advance(self):
        self.record('claude-a')
        self.bind('claude-a', 'leaf')
        unrelated = json.dumps({
            'type': 'result', 'is_error': True, 'api_error_status': 403,
            'result': '403 access to this resource was disabled by an administrator',
        })
        self.assertEqual(self.handoff('leaf', unrelated), 'exhausted')
        self.assertEqual(self.current('leaf'), 'claude-a')
        self.assertEqual(self.query("SELECT count(*) FROM usage_windows WHERE account='claude-a'"), [(0,)])

    def test_account_history_transport_is_needed_only_for_distinct_subscription_stores(self):
        self.record('claude-a', secret='/fixture/store-a')
        self.record('claude-b', secret='/fixture/store-b')
        self.record('claude-c', secret='/fixture/store-a')
        self.record('api-a', funding='api_key', secret='file:/fixture/api-a')
        self.record('api-b', funding='api_key', secret='file:/fixture/api-b')
        self.assertEqual(self.history_needed('claude-a', 'claude-b'), 'yes')
        self.assertEqual(self.history_needed('claude-a', 'claude-c'), 'no')
        self.assertEqual(self.history_needed('api-a', 'api-b'), 'no')

    def test_a_subscription_usage_fact_is_not_a_credit_import(self):
        self.record('claude-max')
        self.observe('claude-max', 'org-fixture')
        refused = self.import_credit('claude-max', 'org-fixture', '200.00', fact='subscription_usage')
        self.assertEqual(refused.returncode, 2, refused.stderr)

    # Helpers for observations and imports.
    def observation_document(self, organization, observed_at=1760000000000):
        return json.dumps({'operation': 'organization', 'state': 'reported', 'observedAt': observed_at,
                           'source': 'anthropic-admin-api:/v1/organizations/me',
                           'document': {'type': 'organization', 'id': organization, 'name': 'Fixture'}})

    def gate(self, attempt, session='leaf'):
        completed = self.entry('gate', session, 'claude-code', attempt)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def complete(self, attempt, outcome='completed'):
        completed = self.entry('complete', attempt, outcome, '')
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def credit_account(self, balance='200.00'):
        self.record('claude-api', funding='api_key', secret='file:/fixture/api')
        self.bind('claude-api', 'leaf')
        self.observe('claude-api', 'org-fixture')
        if balance is not None:
            self.import_credit('claude-api', 'org-fixture', balance)

    def test_gate_holds_an_eligible_credit_account_and_records_no_reservation(self):
        self.credit_account()
        self.assertIn('credit-only routing is not proven', self.gate('attempt-1'))
        self.assertEqual(self.query("SELECT count(*) FROM credit_reservations"), [(0,)])

    def test_gate_refuses_a_reported_zero_balance(self):
        self.credit_account(balance='0.00')
        self.assertIn('promotionalCreditExhausted', self.gate('attempt-1'))

    def test_gate_refuses_an_unverified_organization(self):
        self.record('claude-api', funding='api_key', secret='file:/fixture/api')
        self.bind('claude-api', 'leaf')
        self.assertIn('organizationUnverified', self.gate('attempt-1'))

    def test_gate_refuses_without_a_reported_credit_observation(self):
        self.credit_account(balance=None)
        self.assertIn('creditObservationUnavailable', self.gate('attempt-1'))

    def reserve(self, attempt, session='leaf', cap='2026-10'):
        completed = self.entry('reserve', session, 'claude-code', attempt, cap)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip().split('|')

    def reserve_bound(self, attempt, bound, session='leaf', period='2026-10'):
        completed = self.entry('reserve-bound', session, 'claude-code', attempt, period, bound)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip().split('|')

    def gate_priced(self, attempt, model='claude-opus-5-5', input='1', output='1', cache5='0', cache1='0', cachehit='0', geo='global', fast='0', server='0', tools='0', qualified='1', session='leaf'):
        completed = self.entry('gate-priced', session, 'claude-code', attempt, model, input, output, cache5, cache1, cachehit, geo, fast, server, tools, qualified)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip().split('|')

    def facts(self, body):
        completed = self.entry('facts', body)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip().split('|')

    def gate_body(self, attempt, body, qualified='1', session='leaf'):
        completed = self.entry('gate-body', session, 'claude-code', attempt, body, qualified)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip().split('|')

    def settle(self, request, outcome='completed', cost=''):
        completed = self.entry('settle', request, outcome, cost)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def reconcile(self, request, cost):
        completed = self.entry('reconcile', request, cost)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def gate_qualified(self, attempt, session='leaf'):
        completed = self.entry('gate-qualified', session, 'claude-code', attempt)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip().split('|')

    def gate_held(self, attempt, session='leaf'):
        completed = self.entry('gate-held', session, 'claude-code', attempt)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip().split('|')

    def import_spend(self, label, organization, balance, cycle='2026-10', unit='USD'):
        detail = json.dumps({'fact': 'external_spend', 'state': 'reported', 'balance': balance,
                             'unit': unit, 'cycle': cycle,
                             'source': 'anthropic-admin-api:/v1/organizations/cost_report',
                             'observedAt': 1760000005000})
        completed = self.account('import-spend', label, organization=organization, detail=detail, session='')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    def test_reservation_reserves_the_lower_bound_and_admits_concurrent_requests(self):
        self.credit_account('200.00')
        first = self.reserve('attempt-1')
        self.assertEqual(first[:3], ['admitted', 'org-fixture', 'grant:2026-10-11'])
        self.assertEqual(first[3:], ['200', '0', '0'])
        second = self.reserve('attempt-2')
        self.assertEqual(second[:3], ['admitted', 'org-fixture', 'grant:2026-10-11'])
        self.assertEqual(sorted(state for _, state, _ in self.query(
            "SELECT request,state,max_charge FROM credit_reservations")), ['reserved', 'reserved'])

    def test_reservation_uses_the_observed_balance_when_lower(self):
        self.credit_account('150.00')
        admitted = self.reserve('attempt-1')
        self.assertEqual(admitted[:3], ['admitted', 'org-fixture', 'grant:2026-10-11'])
        self.assertEqual(admitted[3:], ['150', '0', '50'])

    def test_a_bounded_reservation_reserves_only_the_request_charge(self):
        self.credit_account('200.00')
        first = self.reserve_bound('attempt-1', '1.25')
        self.assertEqual(first[:3], ['admitted', 'org-fixture', 'grant:2026-10-11'])
        self.assertEqual(first[3:], ['1.25', '198.75', '198.75'])
        self.assertEqual(self.settle('attempt-1', 'completed', '1.25'), 'settled')
        second = self.reserve_bound('attempt-2', '198.75')
        self.assertEqual(second[:3], ['admitted', 'org-fixture', 'grant:2026-10-11'])
        self.assertEqual(second[3:], ['198.75', '0', '0'])

    def test_the_priced_gate_reserves_the_request_bound_before_binding(self):
        self.credit_account('200.00')
        bound = self.gate_priced('attempt-1')
        self.assertEqual(bound[0], 'binding')
        (request, state, charge), = self.query("SELECT request,state,max_charge FROM credit_reservations")
        self.assertEqual((request, state, Decimal(charge)), ('attempt-1', 'reserved', Decimal('0.000024')))
        again = self.gate_priced('attempt-2')
        self.assertEqual(again[0], 'binding')

    def test_the_priced_gate_refuses_an_unpriced_request(self):
        self.credit_account('200.00')
        refused = self.gate_priced('attempt-1', model='claude-unknown')
        self.assertEqual(refused[0], 'refused')
        self.assertIn('creditModelUnpriced', refused[1])
        self.assertEqual(self.query("SELECT count(*) FROM credit_reservations"), [(0,)])

    def test_request_facts_read_the_actual_body(self):
        body = '{"model":"claude-opus-5-5","max_tokens":1024,"messages":[{"role":"user","content":"hi"}]}'
        facts = self.facts(body)
        self.assertEqual(facts[0], 'claude-opus-5-5')
        self.assertEqual(facts[1], str(len(body.encode())))
        self.assertEqual(facts[2], '1024')
        self.assertEqual(facts[3:6], ['0', '0', '0'])
        self.assertEqual(facts[6:], ['global', '0', '0', '0'])

    def test_body_price_keeps_input_and_output_bounds_in_order(self):
        body = '{"model":"claude-opus-5-5","max_tokens":1024,"messages":[{"role":"user","content":"hi"}]}'
        completed = self.entry('price-body', body)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), 'priced|0.020836000')

    def test_qualified_gate_admits_unverified_and_unreadable_funding(self):
        self.record('claude-api', funding='api_key', secret='file:/fixture/api')
        self.bind('claude-api', 'leaf')
        self.assertEqual(self.gate_qualified('unverified')[0], 'binding')
        self.observe('claude-api', 'org-fixture')
        self.import_credit('claude-api', 'org-fixture', '', state='unavailable')
        self.assertEqual(self.gate_priced('unreadable')[0], 'binding')
        self.assertEqual(self.query("SELECT cycle,balance,unit FROM credit_authorizations ORDER BY attempt"),
                         [('', '', ''), ('', '', '')])

    def test_qualified_gate_admits_unknown_and_expired_funding(self):
        self.credit_account(balance=None)
        self.assertEqual(self.gate_qualified('unknown')[0], 'binding')
        self.import_credit('claude-api', 'org-fixture', '200.00', expires='1000000000000')
        self.assertEqual(self.gate_priced('expired')[0], 'binding')
        self.assertEqual(self.query("SELECT cycle,balance,unit FROM credit_authorizations ORDER BY attempt"),
                         [('', '', ''), ('', '', '')])
        self.assertEqual(self.query('SELECT request FROM credit_reservations'), [])

    def test_request_facts_mark_cache_fast_and_server_tools(self):
        body = '{"model":"claude-opus-5-5","max_tokens":100,"speed":"fast","system":[{"type":"text","text":"x","cache_control":{"type":"ephemeral","ttl":"1h"}}],"tools":[{"type":"web_search_20250305","name":"web_search"}],"messages":[]}'
        facts = self.facts(body)
        self.assertEqual(facts[0], 'claude-opus-5-5')
        self.assertEqual(facts[1], str(len(body.encode())))
        self.assertEqual(facts[2], '100')
        self.assertEqual(facts[3], str(len(body.encode())))
        self.assertEqual(facts[4], str(len(body.encode())))
        self.assertEqual(facts[5:], ['0', 'global', '1', '1', '1'])

    def test_the_gate_prices_the_actual_request_body(self):
        self.credit_account('200.00')
        body = '{"model":"claude-opus-5-5","max_tokens":1,"messages":[{"role":"user","content":"hi"}]}'
        result = self.gate_body('attempt-1', body)
        self.assertEqual(result[0], 'binding')
        nanos = len(body.encode()) * 4000 + 20000
        rows = self.query("SELECT request,state,max_charge FROM credit_reservations")
        self.assertEqual([(request, state) for request, state, charge in rows], [('attempt-1', 'reserved')])
        self.assertEqual(Decimal(rows[0][2]), Decimal(nanos) / Decimal(10 ** 9))

    def test_reservation_uses_provider_spend_reconciliation(self):
        self.credit_account('200.00')
        self.import_spend('claude-api', 'org-fixture', '50.00')
        admitted = self.reserve('attempt-1')
        self.assertEqual(admitted[3:], ['150', '50', '0'])

    def test_reservation_refuses_conflicting_readings(self):
        self.credit_account('200.00')
        self.import_credit('claude-api', 'org-fixture', '199.00', 1760000000000)
        self.assertEqual(self.reserve('attempt-1'), ['refused', 'creditReadingsConflict'])

    def test_reservation_accepts_chronological_balance_decrease(self):
        self.credit_account('200.00')
        self.import_credit('claude-api', 'org-fixture', '199.52', 1760000009000)
        admitted = self.reserve('attempt-1')
        self.assertEqual(admitted[:3], ['admitted', 'org-fixture', 'grant:2026-10-11'])
        self.assertEqual(admitted[3], '199.52')

    def test_reservation_refuses_non_usd_and_unverified_expiry(self):
        self.credit_account('200.00')
        self.import_credit('claude-api', 'org-fixture', '200.00', 1760000010000, unit='EUR')
        self.assertEqual(self.reserve('attempt-1'), ['refused', 'creditUnitNotUSD'])
        self.import_credit('claude-api', 'org-fixture', '200.00', 1760000011000,
                           unit='USD', expires='1000000000000')
        self.assertEqual(self.reserve('attempt-1'), ['refused', 'creditObservationExpired'])
        self.import_credit('claude-api', 'org-fixture', '200.00', 1760000012000,
                           unit='USD', expires='2026-11-14')
        self.assertEqual(self.reserve('attempt-1'), ['refused', 'creditObservationExpiryUnverified'])
        self.import_credit('claude-api', 'org-fixture', '200.00', 1760000013000,
                           unit='USD', expires='soon')
        self.assertEqual(self.reserve('attempt-1'), ['refused', 'creditObservationExpiryUnverified'])
        self.import_credit('claude-api', 'org-fixture', '200.00', 1760000014000,
                           unit='USD', expires='4102444800000')
        self.assertEqual(self.reserve('attempt-1')[:2], ['admitted', 'org-fixture'])

    def test_reservation_settles_missing_cost_and_reconciles(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.assertEqual(self.settle('attempt-1', 'completed', ''), 'failed')
        self.assertEqual(self.reserve('attempt-2')[3:], ['0', '0', '0'])
        self.assertEqual(self.reconcile('attempt-1', '12.50'), 'settled')
        admitted = self.reserve('attempt-3')
        self.assertEqual(admitted[:2], ['admitted', 'org-fixture'])
        self.assertEqual(admitted[3], '187.5')

    def test_reservation_duplicate_request_is_idempotent(self):
        self.credit_account('200.00')
        first = self.reserve('attempt-1')
        self.assertEqual(first, self.reserve('attempt-1'))
        self.assertEqual(self.query("SELECT count(*) FROM credit_reservations WHERE request='attempt-1'"), [(1,)])

    def test_reservation_binding_is_real_when_qualified_and_held(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        qualified = self.gate_qualified('attempt-1')
        self.assertEqual(qualified[0], 'binding')
        self.assertEqual(qualified[1], '/fixture/api-key-exec')
        self.assertEqual(self.query("SELECT state FROM credit_authorizations WHERE attempt='attempt-1'"),
                         [('authorized',)])
        held = self.gate_held('attempt-1')
        self.assertEqual(held[0], 'refused')
        self.assertIn('held', held[1])

    def test_reservation_refuses_missing_observation_and_expired_grant(self):
        self.record('claude-api', funding='api_key', secret='file:/fixture/api')
        self.bind('claude-api', 'leaf')
        self.assertEqual(self.reserve('attempt-1'), ['refused', 'organizationUnverified'])
        self.observe('claude-api', 'org-fixture')
        self.import_credit('claude-api', 'org-fixture', '200.00', 1760000000000,
                           expires='1000000000000', cycle='grant:2026-09-01')
        self.assertEqual(self.reserve('attempt-1'), ['refused', 'creditObservationExpired'])
        self.import_credit('claude-api', 'org-fixture', '200.00', 1760000001000,
                           expires='4102444800000', cycle='grant:2026-10-11')
        self.assertEqual(self.reserve('attempt-1')[:2], ['admitted', 'org-fixture'])

    def test_reservation_process_failure_keeps_the_bound(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.assertEqual(self.settle('attempt-1', 'failed', ''), 'failed')
        self.assertEqual(self.reserve('attempt-2')[3:], ['0', '0', '0'])
        self.assertEqual(self.reconcile('attempt-1', '5.00'), 'settled')
        self.assertEqual(self.reserve('attempt-3')[3], '195')

    def test_account_reconcile_dispatches(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.assertEqual(self.settle('attempt-1', 'completed', ''), 'failed')
        completed = self.account('reconcile', 'attempt-1',
                                 detail=json.dumps({'cost': '12.50'}), session='')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), 'settled')

    def complete_event(self, attempt, event, outcome='completed'):
        completed = self.entry('complete-event', attempt, outcome, '', event)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def test_attempt_completion_settles_the_result_cost_once(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        event = json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False,
                            'total_cost_usd': 0.4875489})
        self.assertEqual(self.complete_event('attempt-1', event), 'attempt-completed')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('settled', '0.4875489')])
        self.assertEqual(self.complete_event('attempt-1', event), 'attempt-completed')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('settled', '0.4875489')])
        self.assertEqual(self.reserve('attempt-2')[3], '199.5124511')

    def test_attempt_completion_without_result_cost_keeps_the_bound(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.assertEqual(self.complete_event('attempt-1', '{"type":"result","is_error":true}', 'failed'),
                         'attempt-completed')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('failed', '')])
        self.assertEqual(self.reserve('attempt-2')[3:], ['0', '0', '0'])

    def test_result_cost_rejects_an_exponent(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', '{"type":"result","total_cost_usd":1e2}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('failed', '')])

    def test_result_cost_reads_the_root_field_past_a_nested_field(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', '{"type":"result","usage":{"total_cost_usd":0.01},"total_cost_usd":1.25}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('settled', '1.25')])

    def test_result_cost_preserves_the_exact_root_decimal_past_a_nested_field(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', '{"type":"result","usage":{"total_cost_usd":0.100000000000000001},"total_cost_usd":0.100000000000000002}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('settled', '0.100000000000000002')])

    def test_result_cost_ignores_a_nested_exponent_field(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', '{"type":"result","usage":{"total_cost_usd":1e2},"total_cost_usd":1.25}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('settled', '1.25')])

    def test_result_cost_refuses_duplicate_root_fields(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', '{"type":"result","total_cost_usd":0.1,"total_cost_usd":100}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('failed', '')])

    def test_result_cost_refuses_duplicate_root_fields_with_equal_values(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', '{"type":"result","total_cost_usd":0.1,"total_cost_usd":0.1}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('failed', '')])

    def test_result_cost_settles_past_an_escaped_newline(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', r'{"type":"result","result":"line\nbreak","total_cost_usd":1.25}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('settled', '1.25')])

    def test_result_cost_settles_past_an_escaped_quote(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', r'{"type":"result","result":"quote\"inside","total_cost_usd":1.25}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('settled', '1.25')])

    def test_result_cost_settles_past_an_escaped_backslash(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', r'{"type":"result","result":"slash\\inside","total_cost_usd":1.25}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('settled', '1.25')])

    def test_result_cost_settles_past_an_escaped_tab(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', r'{"type":"result","result":"tab\tinside","total_cost_usd":1.25}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('settled', '1.25')])

    def test_result_cost_rejects_malformed_json(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', '{"type":"result","total_cost_usd":0.1garbage}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('failed', '')])

    def test_result_cost_rejects_a_non_result_frame(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', '{"type":"message","total_cost_usd":0.1}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('failed', '')])

    def test_result_cost_accepts_whitespace_before_the_colon(self):
        self.credit_account('200.00')
        self.assertEqual(self.reserve('attempt-1')[0], 'admitted')
        self.complete_event('attempt-1', '{"type":"result","total_cost_usd" : 1.25}')
        self.assertEqual(self.query("SELECT state,actual_cost FROM credit_reservations WHERE request='attempt-1'"),
                         [('settled', '1.25')])

    def price(self, model, input='0', output='0', cache5='0', cache1='0', cachehit='0', geo='global', fast='0', server='0', tools='0'):
        completed = self.entry('price', model, input, output, cache5, cache1, cachehit, geo, fast, server, tools)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def test_request_price_uses_the_verified_opus_rates(self):
        self.assertEqual(self.price('claude-opus-5-5', '1000000', '1000000'), 'priced|24.000000000')
        self.assertEqual(self.price('claude-opus-5-5', cache5='1000000'), 'priced|5.000000000')
        self.assertEqual(self.price('claude-opus-5-5', cache1='1000000'), 'priced|8.000000000')
        self.assertEqual(self.price('claude-opus-5-5', cachehit='1000000'), 'priced|0.200000000')

    def test_request_price_uses_the_verified_sonnet_rates(self):
        self.assertEqual(self.price('claude-sonnet-5-5', '1000000', '1000000'), 'priced|12.000000000')

    def test_request_price_applies_the_haiku_long_context_tier(self):
        self.assertEqual(self.price('claude-haiku-5-5', '100000', '100000'), 'priced|0.060000000')
        self.assertEqual(self.price('claude-haiku-5-5', '100001', '100001'), 'priced|0.300003000')

    def test_request_price_applies_fast_mode_residency_and_tools(self):
        self.assertEqual(self.price('claude-opus-5-5', '1000000', '1000000', fast='1'), 'priced|48.000000000')
        self.assertEqual(self.price('claude-opus-5-5', '1000000', '1000000', geo='us'), 'priced|26.400000000')
        self.assertEqual(self.price('claude-opus-5-5', tools='1'), 'priced|0.001624000')

    def test_request_price_refuses_unpriced_actions(self):
        self.assertEqual(self.price('claude-opus-5-5', server='1'), 'refused|creditServerToolUnpriced')
        self.assertEqual(self.price('claude-unknown'), 'refused|creditModelUnpriced')
        self.assertEqual(self.price('claude-sonnet-5-5', fast='1'), 'refused|creditFastModeUnpriced')
        self.assertEqual(self.price('claude-opus-5-5', geo='eu'), 'refused|creditResidencyUnpriced')
    def authorize(self, attempt, session='leaf'):
        completed = self.entry('authorize', session, 'claude-code', attempt)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def test_authorization_records_actual_reported_balance_only_when_eligible(self):
        self.credit_account()
        self.assertEqual(self.authorize('attempt-1'), 'authorized')
        rows = self.query("SELECT attempt,account,organization,balance,unit FROM credit_authorizations")
        self.assertEqual(rows, [('attempt-1', 'claude-api', 'org-fixture', '200.00', 'USD')])

    def test_authorization_records_the_route_for_a_reported_zero_balance(self):
        self.credit_account(balance='0.00')
        self.assertEqual(self.authorize('attempt-1'), 'authorized')
        self.assertEqual(self.query("SELECT account,balance FROM credit_authorizations"), [('claude-api', '0.00')])

    def test_a_date_only_expiry_keeps_authorization_balance_unknown(self):
        self.record('claude-api', funding='api_key', secret='file:/fixture/api')
        self.bind('claude-api', 'leaf')
        self.observe('claude-api', 'org-fixture')
        saved = self.import_credit('claude-api', 'org-fixture', '200.00',
                                   expires='2026-11-01', cycle='2026-10')
        self.assertEqual((saved['observation']['expires'], saved['observation']['cycle']),
                         ('2026-11-01', '2026-10'))
        self.assertEqual(self.authorize('attempt-1'), 'authorized')
        self.assertEqual(self.query("SELECT cycle,balance,unit FROM credit_authorizations WHERE attempt='attempt-1'"),
                         [('', '', '')])
    def test_helper_runs_only_with_marker_and_durable_authorization(self):
        helper = os.environ.get('BATON2_API_KEY_EXEC')
        if not helper:
            self.skipTest('BATON2_API_KEY_EXEC not set')
        directory = self.directory
        secret = directory / 'secret'
        secret.write_text('fixture-secret\n')
        secret.chmod(0o600)
        self.record('claude-api', funding='api_key', secret='file:' + str(secret))
        self.bind('claude-api', 'leaf')
        self.observe('claude-api', 'org-fixture')
        self.import_credit('claude-api', 'org-fixture', '200.00')
        self.assertEqual(self.authorize('attempt-1'), 'authorized')
        child = directory / 'child.sh'
        child.write_text('#!/bin/sh\nprintf "KEY=${ANTHROPIC_API_KEY:+set}\n"\n')
        child.chmod(0o755)
        base = {'BATON2_CREDIT_RESERVATION': 'attempt-1', 'BATON_ATTEMPT_DIRECTORY': 'attempt-1',
                'BATON_DATABASE': str(self.db), 'PATH': os.environ['PATH']}
        admitted = subprocess.run([helper, 'file:' + str(secret), str(child)],
                                  capture_output=True, text=True, env=base)
        self.assertEqual((admitted.returncode, admitted.stdout.strip()), (0, 'KEY=set'), admitted.stderr)
        replay = subprocess.run([helper, 'file:' + str(secret), str(child)],
                                capture_output=True, text=True, env=base)
        self.assertEqual(replay.returncode, 2, replay.stdout)
        self.assertIn('creditAuthorizationConsumed', replay.stderr)
        self.assertEqual(self.query("SELECT state,consumed<>'' FROM credit_authorizations WHERE attempt='attempt-1'"),
                         [('consumed', 1)])
        refused = subprocess.run([helper, 'file:' + str(secret), str(child)],
                                 capture_output=True, text=True,
                                 env={**base, 'BATON_ATTEMPT_DIRECTORY': 'attempt-2'})
        self.assertEqual(refused.returncode, 2, refused.stdout)
        self.assertIn('creditAdmissionUnavailable', refused.stderr)
        wrong_reference = subprocess.run([helper, 'file:/fixture/other-secret', str(child)],
                                         capture_output=True, text=True, env=base)
        self.assertEqual(wrong_reference.returncode, 2, wrong_reference.stdout)
        self.assertIn('creditAuthorizationMismatch', wrong_reference.stderr)

    def test_one_authorization_admits_exactly_one_concurrent_launch(self):
        helper = os.environ.get('BATON2_API_KEY_EXEC')
        if not helper:
            self.skipTest('BATON2_API_KEY_EXEC not set')
        directory = self.directory
        secret = directory / 'secret'
        secret.write_text('fixture-secret\n')
        secret.chmod(0o600)
        self.record('claude-api', funding='api_key', secret='file:' + str(secret))
        self.bind('claude-api', 'leaf')
        self.observe('claude-api', 'org-fixture')
        self.import_credit('claude-api', 'org-fixture', '200.00')
        self.assertEqual(self.authorize('attempt-1'), 'authorized')
        child = directory / 'child.sh'
        child.write_text('#!/bin/sh\nprintf "KEY=${ANTHROPIC_API_KEY:+set}\\n"\n')
        child.chmod(0o755)
        environment = {'BATON2_CREDIT_RESERVATION': 'attempt-1', 'BATON_ATTEMPT_DIRECTORY': 'attempt-1',
                       'BATON_DATABASE': str(self.db), 'PATH': os.environ['PATH']}
        commands = [helper, 'file:' + str(secret), str(child)]
        first = subprocess.Popen(commands, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
        second = subprocess.Popen(commands, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
        outputs = [first.communicate(), second.communicate()]
        codes = sorted([first.returncode, second.returncode])
        self.assertEqual(codes, [0, 2], outputs)
        self.assertEqual(self.query("SELECT count(*) FROM credit_authorizations WHERE attempt='attempt-1' AND state='consumed'"),
                         [(1,)])
        refused = [error for code, (out, error) in zip([first.returncode, second.returncode], outputs) if code != 0]
        self.assertIn('creditAuthorizationConsumed', refused[0])

    def test_an_unauthorized_attempt_refuses_before_a_child_runs(self):
        helper = os.environ.get('BATON2_API_KEY_EXEC')
        if not helper:
            self.skipTest('BATON2_API_KEY_EXEC not set')
        self.credit_account(balance='0.00')
        directory = self.directory
        secret = directory / 'secret'
        secret.write_text('fixture-secret\n')
        secret.chmod(0o600)
        marker = directory / 'child-started'
        child = directory / 'child.sh'
        child.write_text('#!/bin/sh\nprintf started > "' + str(marker) + '"\n')
        child.chmod(0o755)
        refused = subprocess.run([helper, 'file:' + str(secret), str(child)],
                                 capture_output=True, text=True,
                                 env={'BATON2_CREDIT_RESERVATION': 'attempt-1',
                                      'BATON_ATTEMPT_DIRECTORY': 'attempt-1',
                                      'BATON_DATABASE': str(self.db), 'PATH': os.environ['PATH']})
        self.assertEqual(refused.returncode, 2, refused.stdout)
        self.assertIn('creditAdmissionUnavailable', refused.stderr)
        self.assertFalse(marker.exists())

    def test_a_zero_change_consume_refuses_and_starts_no_child(self):
        helper = os.environ.get('BATON2_API_KEY_EXEC')
        if not helper:
            self.skipTest('BATON2_API_KEY_EXEC not set')
        directory = self.directory
        secret = directory / 'secret'
        secret.write_text('fixture-secret\n')
        secret.chmod(0o600)
        self.record('claude-api', funding='api_key', secret='file:' + str(secret))
        self.bind('claude-api', 'leaf')
        self.observe('claude-api', 'org-fixture')
        self.import_credit('claude-api', 'org-fixture', '200.00')
        self.assertEqual(self.authorize('attempt-1'), 'authorized')
        marker = directory / 'child-started'
        child = directory / 'child.sh'
        child.write_text('#!/bin/sh\nprintf started > "' + str(marker) + '"\n')
        child.chmod(0o755)
        # The trigger aborts the guarded UPDATE without changing the row, so
        # changes() is zero while the row still reads authorized. Admission
        # must follow changes(), never the post-failure read.
        self.execute("CREATE TRIGGER ignore_consume BEFORE UPDATE ON credit_authorizations "
                     "WHEN OLD.attempt='attempt-1' AND OLD.state='authorized' "
                     "BEGIN SELECT RAISE(IGNORE); END")
        refused = subprocess.run([helper, 'file:' + str(secret), str(child)],
                                 capture_output=True, text=True,
                                 env={'BATON2_CREDIT_RESERVATION': 'attempt-1',
                                      'BATON_ATTEMPT_DIRECTORY': 'attempt-1',
                                      'BATON_DATABASE': str(self.db), 'PATH': os.environ['PATH']})
        self.assertEqual(refused.returncode, 2, refused.stdout)
        self.assertIn('creditAdmissionUnavailable', refused.stderr)
        self.assertFalse(marker.exists())
        self.assertEqual(self.query("SELECT state,consumed FROM credit_authorizations WHERE attempt='attempt-1'"),
                         [('authorized', '')])

    def test_an_aborted_consume_refuses_and_starts_no_child(self):
        helper = os.environ.get('BATON2_API_KEY_EXEC')
        if not helper:
            self.skipTest('BATON2_API_KEY_EXEC not set')
        directory = self.directory
        secret = directory / 'secret'
        secret.write_text('fixture-secret\n')
        secret.chmod(0o600)
        self.record('claude-api', funding='api_key', secret='file:' + str(secret))
        self.bind('claude-api', 'leaf')
        self.observe('claude-api', 'org-fixture')
        self.import_credit('claude-api', 'org-fixture', '200.00')
        self.assertEqual(self.authorize('attempt-1'), 'authorized')
        marker = directory / 'child-started'
        child = directory / 'child.sh'
        child.write_text('#!/bin/sh\nprintf started > "' + str(marker) + '"\n')
        child.chmod(0o755)
        # The update itself fails rather than changing zero rows. A failed
        # consume must refuse and must not admit from the post-failure read.
        self.execute("CREATE TRIGGER abort_consume BEFORE UPDATE ON credit_authorizations "
                     "WHEN OLD.attempt='attempt-1' AND OLD.state='authorized' "
                     "BEGIN SELECT RAISE(ABORT,'fixture abort'); END")
        refused = subprocess.run([helper, 'file:' + str(secret), str(child)],
                                 capture_output=True, text=True,
                                 env={'BATON2_CREDIT_RESERVATION': 'attempt-1',
                                      'BATON_ATTEMPT_DIRECTORY': 'attempt-1',
                                      'BATON_DATABASE': str(self.db), 'PATH': os.environ['PATH']})
        self.assertEqual(refused.returncode, 2, refused.stdout)
        self.assertIn('creditAdmissionUnavailable', refused.stderr)
        self.assertFalse(marker.exists())
        self.assertEqual(self.query("SELECT state,consumed FROM credit_authorizations WHERE attempt='attempt-1'"),
                         [('authorized', '')])

    def test_a_fresh_wrong_reference_refuses_and_leaves_the_row_authorized(self):
        helper = os.environ.get('BATON2_API_KEY_EXEC')
        if not helper:
            self.skipTest('BATON2_API_KEY_EXEC not set')
        directory = self.directory
        secret = directory / 'secret'
        secret.write_text('fixture-secret\n')
        secret.chmod(0o600)
        self.record('claude-api', funding='api_key', secret='file:' + str(secret))
        self.bind('claude-api', 'leaf')
        self.observe('claude-api', 'org-fixture')
        self.import_credit('claude-api', 'org-fixture', '200.00')
        self.assertEqual(self.authorize('attempt-1'), 'authorized')
        marker = directory / 'child-started'
        child = directory / 'child.sh'
        child.write_text('#!/bin/sh\nprintf started > "' + str(marker) + '"\n')
        child.chmod(0o755)
        # A different reference against an unconsumed row names the mismatch and
        # leaves the authorization available for the account it was written for.
        refused = subprocess.run([helper, 'file:/fixture/other-secret', str(child)],
                                 capture_output=True, text=True,
                                 env={'BATON2_CREDIT_RESERVATION': 'attempt-1',
                                      'BATON_ATTEMPT_DIRECTORY': 'attempt-1',
                                      'BATON_DATABASE': str(self.db), 'PATH': os.environ['PATH']})
        self.assertEqual(refused.returncode, 2, refused.stdout)
        self.assertIn('creditAuthorizationMismatch', refused.stderr)
        self.assertFalse(marker.exists())
        self.assertEqual(self.query("SELECT state,consumed FROM credit_authorizations WHERE attempt='attempt-1'"),
                         [('authorized', '')])

    def test_an_aborted_child_keeps_the_authorization_consumed(self):
        helper = os.environ.get('BATON2_API_KEY_EXEC')
        if not helper:
            self.skipTest('BATON2_API_KEY_EXEC not set')
        directory = self.directory
        secret = directory / 'secret'
        secret.write_text('fixture-secret\n')
        secret.chmod(0o600)
        self.record('claude-api', funding='api_key', secret='file:' + str(secret))
        self.bind('claude-api', 'leaf')
        self.observe('claude-api', 'org-fixture')
        self.import_credit('claude-api', 'org-fixture', '200.00')
        self.assertEqual(self.authorize('attempt-1'), 'authorized')
        child = directory / 'child.sh'
        child.write_text('#!/bin/sh\nexit 7\n')
        child.chmod(0o755)
        environment = {'BATON2_CREDIT_RESERVATION': 'attempt-1', 'BATON_ATTEMPT_DIRECTORY': 'attempt-1',
                       'BATON_DATABASE': str(self.db), 'PATH': os.environ['PATH']}
        aborted = subprocess.run([helper, 'file:' + str(secret), str(child)],
                                 capture_output=True, text=True, env=environment)
        self.assertEqual(aborted.returncode, 7, aborted.stderr)
        replay = subprocess.run([helper, 'file:' + str(secret), str(child)],
                                capture_output=True, text=True, env=environment)
        self.assertEqual(replay.returncode, 2, replay.stdout)
        self.assertIn('creditAuthorizationConsumed', replay.stderr)
        self.assertEqual(self.query("SELECT state FROM credit_authorizations WHERE attempt='attempt-1'"),
                         [('consumed',)])

    def test_a_long_secret_reference_consumes_once(self):
        helper = os.environ.get('BATON2_API_KEY_EXEC')
        if not helper:
            self.skipTest('BATON2_API_KEY_EXEC not set')
        directory = self.directory
        secret = directory / ('secret-' + 'a' * 120)
        secret.write_text('fixture-secret\n')
        secret.chmod(0o600)
        self.record('claude-api', funding='api_key', secret='file:' + str(secret))
        self.bind('claude-api', 'leaf')
        self.observe('claude-api', 'org-fixture')
        self.import_credit('claude-api', 'org-fixture', '200.00')
        self.assertEqual(self.authorize('attempt-1'), 'authorized')
        child = directory / 'child.sh'
        child.write_text('#!/bin/sh\nprintf "KEY=${ANTHROPIC_API_KEY:+set}\n"\n')
        child.chmod(0o755)
        environment = {'BATON2_CREDIT_RESERVATION': 'attempt-1', 'BATON_ATTEMPT_DIRECTORY': 'attempt-1',
                       'BATON_DATABASE': str(self.db), 'PATH': os.environ['PATH']}
        admitted = subprocess.run([helper, 'file:' + str(secret), str(child)],
                                  capture_output=True, text=True, env=environment)
        self.assertEqual((admitted.returncode, admitted.stdout.strip()), (0, 'KEY=set'), admitted.stderr)
        self.assertEqual(self.query("SELECT state FROM credit_authorizations WHERE attempt='attempt-1'"),
                         [('consumed',)])

    def test_a_quoted_secret_reference_is_escaped(self):
        helper = os.environ.get('BATON2_API_KEY_EXEC')
        if not helper:
            self.skipTest('BATON2_API_KEY_EXEC not set')
        directory = self.directory
        secret = directory / "sec'ret"
        secret.write_text('fixture-secret\n')
        secret.chmod(0o600)
        self.record('claude-api', funding='api_key', secret='file:' + str(secret))
        self.bind('claude-api', 'leaf')
        self.observe('claude-api', 'org-fixture')
        self.import_credit('claude-api', 'org-fixture', '200.00')
        self.assertEqual(self.authorize('attempt-1'), 'authorized')
        child = directory / 'child.sh'
        child.write_text('#!/bin/sh\nprintf "KEY=${ANTHROPIC_API_KEY:+set}\n"\n')
        child.chmod(0o755)
        environment = {'BATON2_CREDIT_RESERVATION': 'attempt-1', 'BATON_ATTEMPT_DIRECTORY': 'attempt-1',
                       'BATON_DATABASE': str(self.db), 'PATH': os.environ['PATH']}
        admitted = subprocess.run([helper, 'file:' + str(secret), str(child)],
                                  capture_output=True, text=True, env=environment)
        self.assertEqual((admitted.returncode, admitted.stdout.strip()), (0, 'KEY=set'), admitted.stderr)
        replay = subprocess.run([helper, 'file:' + str(secret), str(child)],
                                capture_output=True, text=True, env=environment)
        self.assertEqual(replay.returncode, 2, replay.stdout)
        self.assertIn('creditAuthorizationConsumed', replay.stderr)
        self.assertEqual(self.query("SELECT state FROM credit_authorizations WHERE attempt='attempt-1'"),
                         [('consumed',)])

    def test_gate_keeps_the_subscription_binding(self):
        self.record('claude-max')
        self.bind('claude-max', 'leaf')
        self.assertEqual(self.gate('attempt-1'), 'CLAUDE_CONFIG_DIR=/fixture/store')

    def observe(self, label, organization, observed_at=1760000000000):
        return self.observe_detail(label, self.observation_document(organization, observed_at))

    def observe_detail(self, label, detail):
        completed = self.account('observe', label, detail=detail, session='')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    def import_credit(self, label, organization, balance, observed_at=1760000000000, state='reported', fact='promotional_credit', unit='USD', expires='4102444800000', cycle='grant:2026-10-11'):
        detail = json.dumps({'fact': fact, 'state': state, 'balance': balance, 'unit': unit,
                             'cycle': cycle, 'expires': expires, 'source': 'console-billing-display', 'observedAt': observed_at})
        completed = self.account('import-credit', label, organization=organization, detail=detail, session='')
        if completed.returncode != 0:
            return completed
        return json.loads(completed.stdout)


if __name__ == '__main__':
    unittest.main()
