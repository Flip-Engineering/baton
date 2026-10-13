import Base
import ./message-status.bend as InputStatus
import ./log-schema.bend as LogSchema

type Command is Data:
  Join{id: String, parent: String, harness: String, model: String, effort: String, path: String}
  Recruit{id: String, parent: String, harness: String, model: String, effort: String, repo: String, branch: String, path: String, base: String}
  Worktree{id: String}
  Receive{session: String, cmd: String, model: String, effort: String, cwd: String, log: String, message: String}
  RecoverObserver{session: String, observer: String}
  Start{session: String, harness: String, cmd: String, model: String, effort: String, cwd: String, log: String, id: String, task: String}
  Receiver{session: String, cmd: String, log: String, cwd: String}
  Configure{id: String, harness: String, model: String, effort: String, cmd: String, log: String, expected_harness: String, expected_model: String, expected_effort: String}
  DispatchFile{id: String, sender: String, recipient: String, kind: String, path: String}
  DispatchTurn{player: String, id: String, cmd: String, log: String, task: String}
  StatusPretty{}
  Pretty{read: Command}
  Stop{session: String, id: String, reason: String}
  ForceStop{session: String, id: String}
  RunTurn{player: String, id: String, cmd: String, model: String, effort: String, cwd: String, task: String, log: String, session: String}
  Attach{id: String, harness: String, native: String, endpoint: String}
  Player{id: String, parent: String, harness: String, model: String, effort: String, workspace: String, branch: String, base: String}
  Connect{id: String, native: String, endpoint: String}
  Bind{id: String, native: String, harness: String, model: String, effort: String}
  Role{session: String, role: String}
  RoleRead{session: String}
  Ensemble{id: String, owner: String, coupling: String}
  EnsembleEnsure{id: String, owner: String}
  EnsembleRead{id: String}
  EnsembleMember{id: String, owner: String, session: String, action: String}
  Message{id: String, sender: String, recipient: String, kind: String, body: String}
  MessageFile{id: String, sender: String, recipient: String, kind: String, path: String}
  MessageBatch{sender: String, input: String}
  MessageBatchFile{sender: String, path: String}
  TaskContinue{session: String, id: String}
  TurnBoundary{id: String}
  NotifyTurn{id: String}
  Observe{id: String, player: String, event: String, sealed: Bool}
  ObserveFile{id: String, player: String, path: String}
  Report{id: String, sender: String, body: String}
  ReportFile{id: String, sender: String, path: String}
  Ask{id: String, player: String, body: String}
  AskFile{id: String, player: String, path: String}
  NativeReply{parent: String, id: String, response: String}
  NativeReplyFile{parent: String, id: String, path: String}
  Ack{id: String, recipient: String, receipt: String}
  Session{id: String}
  Delivery{id: String}
  InputDetail{id: String}
  QueueAttempt{id: String}
  QueueTransfer{id: String, token: String}
  QueueAttemptAbsent{id: String}
  DeliveryBatch{input: String}
  DeliveryBatchFile{path: String}
  Pending{}
  PendingIndex{}
  Inbox{id: String}
  InboxIndex{id: String}
  Outbox{id: String}
  MessageIndex{inbox: Bool, condition: String, state: String}
  Land{player: String, repo: String, target: String}
  LandAt{player: String, repo: String, target: String, commit: String}
  LandCheckedAt{player: String, repo: String, target: String, check: String, files: String, commit: String}
  LandChecked{player: String, repo: String, target: String, check: String, files: String}
  Push{repo: String, branch: String, remote: String}
  RemoteTip{repo: String, branch: String, remote: String}
  ObservedUsage{session: String}
  Models{session: String}
  Logs{session: String, level: String}
  LogsStorage{}
  LogsClean{session: String}
  Status{}
  Players{}
  LegacySubordinates{}
  PlayerRead{id: String}
  Section{ensemble: String, id: String, owner: String, capability: String}
  SectionRead{ensemble: String, id: String}
  SectionMember{ensemble: String, id: String, owner: String, player: String, action: String}
  Orchestra{}
  Turns{id: String}
  Project{path: String}
  ProjectSessions{path: String}
  Resume{session: String, lift_stop: Bool}
  KnowledgeRecord{id: String, author: String, claim: String, evidence: String, limits: String}
  KnowledgeRecordTyped{id: String, author: String, kind: String, claim: String, evidence: String, limits: String}
  KnowledgeRecordLinked{id: String, author: String, kind: String, claim: String, evidence: String, limits: String, links: String}
  KnowledgeSearch{reader: String, scope: String, subject: String, query: String}
  KnowledgeTraverse{reader: String, scope: String, subject: String, reference: String, direction: String, relation: String, recursive: Bool}
  KnowledgeRelate{id: String, author: String, source: String, relation: String, target: String}
  KnowledgeRecordV1{json: String}
  KnowledgeRelateV1{json: String}
  KnowledgeRequestEvaluation{record_id: String, destination_kind: String, destination: String, requester: String}
  KnowledgeDecideEvaluation{request_id: String, decider: String, decision: String, rationale: String}
  KnowledgeRead{reader: String}
  KnowledgeReadScope{reader: String, scope: String, subject: String}
  KnowledgeRelations{reader: String, scope: String, subject: String}
  KnowledgeIndex{reader: String}
  KnowledgeDetail{reader: String, id: String}
  KnowledgeScopeIndex{reader: String, scope: String, subject: String}
  KnowledgeScopeDetail{reader: String, scope: String, subject: String, id: String}
  KnowledgePromote{id: String, promoter: String, source: String, destination: String, finding: String}
  KnowledgePromoteScoped{id: String, promoter: String, source_kind: String, source: String, destination_kind: String, destination: String, finding: String}
  View{subject: String, reader: String, port: String}
  UiSubscribe{after_cursor: String, generation: String}
  ContextEngines{session: String}
  ContextInstall{module_id: String, source: String}
  ContextQueryFile{owner: String, query: String, path: String}
  ContextResult{query: String}
  Serve{}
  OwnerStatus{}
  Help{}
  Invalid{}

def escape_char(+head: Char, tail: String, quote: Bool) -> String:
  match quote:
    case True{}: SCon{head,SCon{head,tail}}
    case False{}: SCon{head,tail}

def escaped(s: String) -> String:
  match s:
    case SNil{}: ""
    case SCon{+h, tail}:
      escape_char(h,escaped(tail),Char.is_eq(h,Char.from_u32(39)))

def q(s: String) -> String:
  "'" ++ escaped(s) ++ "'"

def section_schema() -> String:
  "CREATE TABLE IF NOT EXISTS sections (ensemble TEXT NOT NULL REFERENCES ensembles(id),id TEXT NOT NULL,capability TEXT NOT NULL CHECK(length(capability)>0),PRIMARY KEY(ensemble,id));"
  ++ "CREATE TABLE IF NOT EXISTS section_members (ensemble TEXT NOT NULL,section TEXT NOT NULL,session TEXT NOT NULL,PRIMARY KEY(ensemble,section,session),FOREIGN KEY(ensemble,section) REFERENCES sections(ensemble,id),FOREIGN KEY(ensemble,session) REFERENCES ensemble_members(ensemble,session) ON DELETE CASCADE);"

def messaging_schema() -> String:
  "CREATE TABLE IF NOT EXISTS session_roles (session TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id),role TEXT NOT NULL CHECK(role IN ('player','conductor','operator')));"
  ++ "CREATE TABLE IF NOT EXISTS ensembles (id TEXT PRIMARY KEY NOT NULL,owner TEXT NOT NULL REFERENCES sessions(id),coupling TEXT NOT NULL DEFAULT 'loose' CHECK(coupling IN ('loose','tight')));"
  ++ "CREATE TABLE IF NOT EXISTS ensemble_members (ensemble TEXT NOT NULL REFERENCES ensembles(id),session TEXT NOT NULL REFERENCES sessions(id),PRIMARY KEY(ensemble,session));"
  ++ section_schema()

def log_schema() -> String:
  LogSchema.tables()

# Stored role families and turn columns retain their existing names. Section
# membership references the existing Ensemble membership of each Player.

# Wake-claim table for issue #685. The claim records which driver holds a
# session while it evaluates the pending obligation, so two drivers cannot
# satisfy one obligation at once and an exit during evaluation does not lose
# it. States are claimed and unclaimed; the row is deleted when
# acknowledgement clears the obligation. A separate table keeps existing
# databases upgrade-safe: every commit runs schema(), so the table
# self-creates on first commit after upgrade, and readers tolerate absence.
def wake_claim_schema() -> String:
  "CREATE TABLE IF NOT EXISTS wake_claims (session TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id), state TEXT NOT NULL DEFAULT 'claimed', owner TEXT NOT NULL DEFAULT '', generation INTEGER NOT NULL DEFAULT 0);"

def schema() -> String:
  wake_claim_schema()
  ++ "CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY NOT NULL, parent TEXT REFERENCES sessions(id), harness TEXT NOT NULL, model TEXT NOT NULL DEFAULT '', effort TEXT NOT NULL DEFAULT '', native TEXT NOT NULL DEFAULT '', observed_harness TEXT NOT NULL DEFAULT '', observed_model TEXT NOT NULL DEFAULT '', observed_effort TEXT NOT NULL DEFAULT '', endpoint TEXT NOT NULL DEFAULT '', workspace TEXT NOT NULL DEFAULT '', branch TEXT NOT NULL DEFAULT '', base TEXT NOT NULL DEFAULT '');"
  ++ "CREATE TABLE IF NOT EXISTS messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, sender TEXT NOT NULL REFERENCES sessions(id), recipient TEXT NOT NULL REFERENCES sessions(id), kind TEXT NOT NULL, body TEXT NOT NULL, receipt TEXT);"
  ++ "CREATE TABLE IF NOT EXISTS turns (id TEXT PRIMARY KEY NOT NULL REFERENCES messages(id), worker TEXT NOT NULL REFERENCES sessions(id), event TEXT NOT NULL);"
  ++ "CREATE TABLE IF NOT EXISTS turn_boundaries (report_id TEXT PRIMARY KEY NOT NULL REFERENCES turns(id), snapshot TEXT NOT NULL);"
  ++ "CREATE TABLE IF NOT EXISTS turn_outcomes (id INTEGER PRIMARY KEY AUTOINCREMENT, report_id TEXT NOT NULL, player TEXT NOT NULL, invocation TEXT, invocation_cause TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, error TEXT NOT NULL, incomplete INTEGER NOT NULL, output TEXT NOT NULL, stderr TEXT NOT NULL);"
  ++ "CREATE TABLE IF NOT EXISTS turn_episode_links(report_id TEXT PRIMARY KEY NOT NULL,root_report_id TEXT NOT NULL,invocation TEXT,invocation_cause TEXT NOT NULL DEFAULT '',later_invocation TEXT,later_cause TEXT NOT NULL DEFAULT '');"
  ++ "CREATE TABLE IF NOT EXISTS turn_notification_attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, report_id TEXT NOT NULL REFERENCES messages(id), recipient TEXT NOT NULL, stage TEXT NOT NULL, code INTEGER NOT NULL, cause TEXT NOT NULL, route TEXT NOT NULL DEFAULT '', log TEXT NOT NULL DEFAULT '', host_result TEXT NOT NULL DEFAULT '');"
  ++ "CREATE TABLE IF NOT EXISTS direct_turn_requests(id TEXT PRIMARY KEY NOT NULL,session TEXT NOT NULL,harness TEXT NOT NULL,command TEXT NOT NULL,model TEXT NOT NULL,effort TEXT NOT NULL,workspace TEXT NOT NULL,task_path TEXT NOT NULL,task TEXT NOT NULL,output TEXT NOT NULL,native TEXT NOT NULL,directory TEXT NOT NULL);"
  ++ "CREATE TABLE IF NOT EXISTS executions (session TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id), id TEXT NOT NULL, mode TEXT NOT NULL, directory TEXT NOT NULL, phase TEXT NOT NULL, status TEXT NOT NULL DEFAULT '');"
  ++ "CREATE TABLE IF NOT EXISTS session_stops (session TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id), id TEXT UNIQUE NOT NULL, reason TEXT NOT NULL, attempt TEXT NOT NULL DEFAULT '', directory TEXT NOT NULL DEFAULT '', signal INTEGER NOT NULL DEFAULT 15, applied_signal INTEGER NOT NULL DEFAULT 0, control_error TEXT NOT NULL DEFAULT '', outcome TEXT NOT NULL, native_status TEXT NOT NULL DEFAULT '', report_id TEXT NOT NULL DEFAULT '');"
  ++ InputStatus.schema()
  ++ "CREATE TABLE IF NOT EXISTS session_stop_routes (session TEXT PRIMARY KEY NOT NULL REFERENCES session_stops(session),stop_id TEXT NOT NULL,upstream TEXT);"
  ++ messaging_schema()
  ++ log_schema()
  ++ "CREATE TABLE IF NOT EXISTS coordinator_upgrade(version INTEGER PRIMARY KEY NOT NULL);"
  ++ "CREATE TABLE IF NOT EXISTS historical_turns(report_id TEXT PRIMARY KEY NOT NULL,worker TEXT NOT NULL,event TEXT NOT NULL,body TEXT NOT NULL,recipient TEXT NOT NULL);"
  ++ "INSERT INTO historical_turns(report_id,worker,event,body,recipient) SELECT t.id,t.worker,t.event,m.body,m.recipient FROM turns t JOIN messages m ON m.id=t.id WHERE m.kind='report' AND m.sender=t.worker AND NOT EXISTS(SELECT 1 FROM coordinator_upgrade WHERE version=1);"
  ++ "INSERT OR IGNORE INTO coordinator_upgrade(version) VALUES(1);"

def stopped_session_sql(session: String) -> String:
  "EXISTS(SELECT 1 FROM session_stops WHERE session=" ++ session ++ ")"

def execution_input_sql(kind: String) -> String:
  kind ++ " IN ('task','guidance','recovery','task-assignment','task-continuation','completion-confirmed')"

# An observer outcome without a recorded recipient stays in the turn ledger.
# Its message row supplies the turn foreign key and carries no worker input.
def owed_input_sql(row: String) -> String:
  "NOT (" ++ row ++ ".kind='report' AND " ++ row ++ ".sender=" ++ row ++ ".recipient AND EXISTS(SELECT 1 FROM turns retained WHERE retained.id=" ++ row ++ ".id AND retained.worker=" ++ row ++ ".sender))"

def input_state_sql(+row: String) -> String:
  "CASE WHEN NOT " ++ owed_input_sql(row) ++ " THEN json_object('routeStatus','missing-recipient','executionDisposition','retained-boundary') WHEN " ++ stopped_session_sql(row ++ ".recipient") ++ " THEN json_object('stopId',(SELECT id FROM session_stops WHERE session=" ++ row ++ ".recipient),'executionDisposition',CASE WHEN " ++ row ++ ".receipt IS NOT NULL THEN 'accepted' WHEN " ++ execution_input_sql(row ++ ".kind") ++ " THEN 'stopped' ELSE 'retained-for-stopped-session' END) ELSE json('{}') END"

# Session-state cause for a terminal stop, unsupported route, absent receiver,
# or failed provider attempt.
def blocked_endpoint_absent_sql(+session: String) -> String:
  "(" ++ "(SELECT route.endpoint FROM sessions AS route WHERE route.id=" ++ session ++ ")=''"
  ++ " OR NOT (json_valid((SELECT route.endpoint FROM sessions AS route WHERE route.id=" ++ session ++ "))"
  ++ " AND json_type((SELECT route.endpoint FROM sessions AS route WHERE route.id=" ++ session ++ "))='array'"
  ++ " AND json_array_length((SELECT route.endpoint FROM sessions AS route WHERE route.id=" ++ session ++ "))>0"
  ++ " AND NOT EXISTS(SELECT 1 FROM json_each((SELECT route.endpoint FROM sessions AS route WHERE route.id=" ++ session ++ ")) WHERE type<>'text' OR instr(value,char(0))>0)"
  ++ " AND coalesce(json_extract((SELECT route.endpoint FROM sessions AS route WHERE route.id=" ++ session ++ "),'$[0]'),'')<>''))"

# A Codex thread with a native identity can receive committed input through the
# public App queue even when it has no command-line receiver configuration.
def direct_app_route_sql(+session: String) -> String:
  "EXISTS(SELECT 1 FROM sessions AS route WHERE route.id=" ++ session ++ " AND route.harness='codex' AND route.native<>'' AND route.endpoint='')"

# OMP terminal arrays can contain scalar markers and metadata objects.
def last_assistant_sql_expr(+event: String) -> String:
  "(SELECT m.value FROM json_each(CASE WHEN json_type(" ++ event ++ ",'$.messages')='array' THEN json_extract(" ++ event ++ ",'$.messages') ELSE '[]' END) m WHERE CASE WHEN m.type='object' THEN json_extract(m.value,'$.role') END='assistant' ORDER BY m.key DESC LIMIT 1)"

# OMP records provider failure on the terminal's latest assistant message.
def omp_terminal_error_sql_expr(+event: String) -> String:
  "CASE WHEN json_extract(" ++ event ++ ",'$.type')='agent_end' THEN coalesce(json_extract(" ++ last_assistant_sql_expr(event) ++ ",'$.stopReason')='error',0) ELSE 0 END"

def blocked_cause_sql(+session: String) -> String:
  "CASE WHEN " ++ stopped_session_sql(session) ++ " THEN 'terminal-stop'"
  ++ " WHEN (SELECT route.harness FROM sessions AS route WHERE route.id=" ++ session ++ ") NOT IN ('codex','omp','muse','claude-code') THEN 'harness-unsupported'"
  ++ " WHEN " ++ blocked_endpoint_absent_sql(session) ++ " AND NOT " ++ direct_app_route_sql(session) ++ " THEN 'endpoint-absent'"
  ++ " WHEN EXISTS(SELECT 1 FROM executions e WHERE e.session=" ++ session ++ " AND e.phase='exited' AND (e.status<>'exit 0' OR EXISTS(SELECT 1 FROM turns t WHERE t.id=e.id AND t.worker=e.session AND (coalesce(json_extract(t.event,'$.is_error'),0)=1 OR " ++ omp_terminal_error_sql_expr("t.event") ++ " OR (json_extract(t.event,'$.payload.kind')='run_terminal' AND json_extract(t.event,'$.payload.terminal')<>'completed'))))) THEN 'provider-failure'"
  ++ " ELSE '' END"

# Wake and ownership projection shared by every session surface. Pending input
# uses the continuation count: unacknowledged input on an unstopped session.
# The claim reads the wake_claims table, which every commit creates through
# schema() before any surface query runs in the same transaction.
def wake_state_sql(+session: String) -> String:
  "json_object('pending',(SELECT count(*) FROM messages WHERE recipient=" ++ session ++ " AND receipt IS NULL AND " ++ owed_input_sql("messages") ++ " AND NOT " ++ stopped_session_sql(session) ++ "),'claim',coalesce((SELECT state FROM wake_claims WHERE session=" ++ session ++ "),'') )"

# The accountable owner for blocked input: the recorded parent, else the
# registered operator. This mirrors report_recipient without naming it, which
# is defined below; the SQL shape is the same parent-first fallback.
def blocked_owner_sql(+session: String) -> String:
  "(SELECT CASE WHEN report_sender.parent IS NOT NULL THEN report_sender.parent WHEN coalesce((SELECT role FROM session_roles WHERE session=report_sender.id),'player')='conductor' THEN (SELECT report_owner.id FROM sessions report_owner WHERE report_owner.id='operator' AND report_owner.parent IS NULL AND coalesce((SELECT role FROM session_roles WHERE session=report_owner.id),'player')='operator') END FROM sessions report_sender WHERE report_sender.id=" ++ session ++ ")"

# An assignment remains open across native turns. Its worker explicitly asks
# the recorded parent to confirm completion through ordinary messages.
# A direct child task uses its request ID plus :task-input and stores the full
# prompt in that self-authored task-assignment message.
def task_assignment_sql(+session: String) -> String:
  "(SELECT a.seq FROM messages a JOIN sessions assigned_worker ON assigned_worker.id=a.recipient WHERE a.recipient=" ++ session
  ++ " AND ((assigned_worker.parent IS NULL AND ((a.sender<>a.recipient AND a.kind IN ('task','guidance','recovery')) OR a.kind='task-assignment'))"
  ++ " OR (assigned_worker.parent IS NOT NULL AND ((a.sender=assigned_worker.parent AND a.kind IN ('task','guidance','recovery','task-assignment'))"
  ++ " OR (a.sender=a.recipient AND a.kind='task-assignment' AND substr(a.id,-11)=':task-input'))))"
  ++ " ORDER BY a.seq DESC LIMIT 1)"

def task_request_sql(+session: String) -> String:
  "(SELECT r.id FROM messages r WHERE r.sender=" ++ session ++ " AND r.recipient=(SELECT task_parent.parent FROM sessions task_parent WHERE task_parent.id=" ++ session ++ ") AND r.kind='completion-request' AND r.seq>coalesce(" ++ task_assignment_sql(session) ++ ",0) ORDER BY r.seq DESC LIMIT 1)"

def task_confirmed_sql(+session: String) -> String:
  "EXISTS(SELECT 1 FROM messages c WHERE c.recipient=" ++ session ++ " AND c.sender=(SELECT task_parent.parent FROM sessions task_parent WHERE task_parent.id=" ++ session ++ ") AND c.kind='completion-confirmed' AND c.body=" ++ task_request_sql(session) ++ " AND c.seq>(SELECT seq FROM messages WHERE id=c.body))"

def task_open_sql(+session: String) -> String:
  "((SELECT task_parent.parent FROM sessions task_parent WHERE task_parent.id=" ++ session ++ ") IS NOT NULL AND " ++ task_assignment_sql(session) ++ " IS NOT NULL AND NOT " ++ task_confirmed_sql(session) ++ " AND NOT " ++ stopped_session_sql(session) ++ ")"

def task_state_sql(+session: String) -> String:
  "json_object('assignmentId',(SELECT id FROM messages WHERE seq=" ++ task_assignment_sql(session) ++ "),'coordinator',(SELECT task_parent.parent FROM sessions task_parent WHERE task_parent.id=" ++ session ++ "),'requestId'," ++ task_request_sql(session) ++ ",'confirmed',json(CASE WHEN " ++ task_confirmed_sql(session) ++ " THEN 'true' ELSE 'false' END),'open',json(CASE WHEN " ++ task_open_sql(session) ++ " THEN 'true' ELSE 'false' END))"

def session_state_sql(+session: String) -> String:
  "json_patch(coalesce((SELECT json_object('stop',json_object('id',id,'reason',reason,'status',outcome,'attempt',nullif(attempt,''),'requestedSignal',CASE WHEN attempt='' THEN NULL ELSE signal END,'submittedSignal',nullif(applied_signal,0),'controlError',nullif(control_error,''),'nativeStatus',nullif(native_status,''),'reportId',nullif(report_id,''))) FROM session_stops WHERE session=" ++ session ++ "),json('{}'))"
  ++ ",json_object('blockedCause'," ++ blocked_cause_sql(session) ++ ",'blockedOwner'," ++ blocked_owner_sql(session) ++ ",'wake'," ++ wake_state_sql(session) ++ "))"

def assigned_role(session: String) -> String:
  "coalesce((SELECT role FROM session_roles WHERE session=" ++ session ++ "),'player')"

def public_role(+session: String) -> String:
  "CASE " ++ assigned_role(session) ++ " WHEN 'conductor' THEN CASE WHEN (SELECT parent FROM sessions hierarchy WHERE hierarchy.id=" ++ session ++ ") IS NULL THEN 'principal-conductor' ELSE 'associate-conductor' END ELSE " ++ assigned_role(session) ++ " END"

def session_kind(session: String) -> String:
  "CASE WHEN " ++ assigned_role(session) ++ "='operator' THEN 'operator' ELSE 'player' END"

def role_family(+role: String) -> String:
  Bool.pick(String,Bool.or(String.eq(role,"principal-conductor"),String.eq(role,"associate-conductor")),"conductor",role)

def role_admitted(+session: String, +role: String) -> String:
  "EXISTS(SELECT 1 FROM sessions WHERE id=" ++ q(session) ++ " AND (" ++ q(role) ++ " IN ('player','conductor') OR (" ++ q(role) ++ " IN ('principal-conductor','operator') AND parent IS NULL) OR (" ++ q(role) ++ "='associate-conductor' AND parent IS NOT NULL)))"

def role_result(session: String) -> String:
  "SELECT json_object('session',id,'kind'," ++ session_kind("sessions.id") ++ ",'role'," ++ public_role("sessions.id") ++ ") FROM sessions WHERE id=" ++ q(session) ++ ";"

# An admitted endpoint is native argv JSON. `endpoint` keeps the stored text for
# existing readers; `endpointArgv` presents the same argv as a real JSON array,
# or null when the session has registered no argv.
def endpoint_argv(+column: String) -> String:
  "CASE WHEN json_valid(" ++ column ++ ") THEN CASE WHEN json_type(" ++ column ++ ")='array' THEN json(" ++ column ++ ") ELSE NULL END ELSE NULL END"

def session_result_where(condition: String) -> String:
  "SELECT json_patch(json_object('id',id,'parent',parent,'harness',harness,'model',model,'effort',effort,'native',native,'observedHarness',observed_harness,'observedModel',observed_model,'observedEffort',observed_effort,'endpoint',endpoint,'endpointArgv'," ++ endpoint_argv("endpoint") ++ ",'workspace',workspace,'branch',branch,'base',base,'kind'," ++ session_kind("sessions.id") ++ ",'role'," ++ public_role("sessions.id") ++ ",'taskCompletion'," ++ task_state_sql("sessions.id") ++ ")," ++ session_state_sql("sessions.id") ++ ") FROM sessions WHERE " ++ condition ++ ";"

def session_result(id: String) -> String:
  session_result_where("id=" ++ q(id))

def player_matches(parent: String, harness: String, model: String, effort: String, workspace: String, branch: String, base: String) -> String:
  "(parent IS " ++ q(parent) ++ " AND harness=" ++ q(harness) ++ " AND model=" ++ q(model) ++ " AND effort=" ++ q(effort) ++ " AND workspace=" ++ q(workspace) ++ " AND branch=" ++ q(branch) ++ " AND base=" ++ q(base) ++ ")"

def player_sql(+id: String, +parent: String, +harness: String, +model: String, +effort: String, +workspace: String, +branch: String, +base: String) -> String:
  "INSERT INTO sessions(id,parent,harness,model,effort,workspace,branch,base) VALUES(" ++ q(id) ++ "," ++ q(parent) ++ "," ++ q(harness) ++ "," ++ q(model) ++ "," ++ q(effort) ++ "," ++ q(workspace) ++ "," ++ q(branch) ++ "," ++ q(base) ++ ") ON CONFLICT(id) DO NOTHING;"
  ++ "SELECT json_object('error','player-assignment-conflict','session',id,'existing',json_object('parent',parent,'harness',harness,'model',model,'effort',effort,'workspace',workspace,'branch',branch,'base',base),'requested',json_object('parent'," ++ q(parent) ++ ",'harness'," ++ q(harness) ++ ",'model'," ++ q(model) ++ ",'effort'," ++ q(effort) ++ ",'workspace'," ++ q(workspace) ++ ",'branch'," ++ q(branch) ++ ",'base'," ++ q(base) ++ "),'condition','The session ID is already registered with a different assignment.','next','Read session ID and worktree ID and retain the original work. Retry with the recorded assignment. Move a finished Player with receiver ID HARNESS_CMD OUTPUT_LOG CWD. Use join for an additional Player in an existing checkout, or recruit when a separate worktree is needed.') FROM sessions WHERE id=" ++ q(id) ++ " AND NOT " ++ player_matches(parent,harness,model,effort,workspace,branch,base) ++ ";"
  ++ session_result_where("id=" ++ q(id) ++ " AND " ++ player_matches(parent,harness,model,effort,workspace,branch,base))

# Empty endpoints disconnect. Other endpoints are native argv JSON, with one
# executable and text arguments representable by the host's process interface.
def endpoint_admitted(+endpoint: String) -> String:
  "(" ++ q(endpoint) ++ "='' OR CASE WHEN json_valid(" ++ q(endpoint) ++ ") THEN json_type(" ++ q(endpoint) ++ ")='array' AND json_array_length(" ++ q(endpoint) ++ ")>0 AND NOT EXISTS(SELECT 1 FROM json_each(" ++ q(endpoint) ++ ") WHERE type<>'text' OR instr(value,char(0))>0) AND coalesce(json_extract(" ++ q(endpoint) ++ ",'$[0]'),'')<>'' ELSE 0 END)"

def connect_sql(+id: String, native: String, +endpoint: String) -> String:
  "UPDATE sessions SET native=" ++ q(native) ++ ",endpoint=" ++ q(endpoint) ++ " WHERE id=" ++ q(id) ++ " AND " ++ endpoint_admitted(endpoint) ++ ";"
  ++ "SELECT json_object('error','invalid-endpoint','session'," ++ q(id) ++ ",'condition','Use an empty endpoint to disconnect, or a nonempty JSON array of text arguments with a nonempty executable and no NUL characters.','next','Pass the JSON argv array itself as one ENDPOINT argument; inspect session and inbox, then retry retained input after connecting.') WHERE NOT " ++ endpoint_admitted(endpoint) ++ ";"
  ++ session_result_where("id=" ++ q(id) ++ " AND " ++ endpoint_admitted(endpoint))

# Configuration records the harness, model and effort for future turns.
# Saving effort on the same harness and model keeps the existing endpoint.
# The expected route identifies the session configuration being changed.
# The predicate is a subquery so it also stands in a SELECT with no FROM clause,
# which is where the refusal answer is built.
def configure_matches(session: String, harness: String, model: String, effort: String) -> String:
  "EXISTS(SELECT 1 FROM sessions WHERE id=" ++ q(session) ++ " AND harness=" ++ q(harness) ++ " AND model=" ++ q(model) ++ " AND effort=" ++ q(effort) ++ ")"

def configure_admitted(+session: String, +harness: String, +model: String, +endpoint: String, +expected_harness: String, +expected_model: String, expected_effort: String) -> String:
  "(" ++ q(harness) ++ " IN ('codex','omp','muse','claude-code') AND " ++ q(model) ++ "<>'' AND " ++ configure_matches(session,expected_harness,expected_model,expected_effort)
  ++ " AND ((" ++ q(harness) ++ "=" ++ q(expected_harness) ++ " AND " ++ q(model) ++ "=" ++ q(expected_model) ++ ") OR (NOT " ++ stopped_session_sql(q(session))
  ++ " AND NOT EXISTS(SELECT 1 FROM executions WHERE session=" ++ q(session) ++ " AND phase<>'exited')"
  ++ " AND " ++ endpoint_admitted(endpoint) ++ ")))"

def configure_update_sql(+session: String, +harness: String, +model: String, +effort: String, +endpoint: String, +expected_harness: String, +expected_model: String, expected_effort: String, +admitted: String) -> String:
  "UPDATE sessions SET harness=" ++ q(harness) ++ ",model=" ++ q(model) ++ ",effort=" ++ q(effort) ++ ",endpoint=CASE WHEN " ++ q(harness) ++ "=" ++ q(expected_harness) ++ " AND " ++ q(model) ++ "=" ++ q(expected_model) ++ " THEN endpoint ELSE " ++ q(endpoint) ++ " END WHERE id=" ++ q(session) ++ " AND " ++ admitted ++ ";"
  ++ "SELECT json_object('error','configure-refused','session'," ++ q(session) ++ ",'expected',json_object('harness'," ++ q(expected_harness) ++ ",'model'," ++ q(expected_model) ++ ",'effort'," ++ q(expected_effort) ++ "),'requested',json_object('harness'," ++ q(harness) ++ ",'model'," ++ q(model) ++ ",'effort'," ++ q(effort) ++ "),'condition','Configuration requires the recorded harness, model and effort to match the expected route. Saving effort on the same harness and model preserves the receiver, current attempt and stop. Changing harness or model requires a launchable receiver, no owned attempt and no stop.','next','Read session ID and pass its recorded harness, model and effort as the expected route. Change provider after the current attempt exits. Resume SESSION --lift-stop explicitly lifts a stop.') WHERE changes()=0;"
  ++ session_result_where("id=" ++ q(session) ++ " AND changes()=1")

def configure_sql(+session: String, +harness: String, +model: String, +effort: String, +endpoint: String, +expected_harness: String, +expected_model: String, +expected_effort: String) -> String:
  configure_update_sql(session,harness,model,effort,endpoint,expected_harness,expected_model,expected_effort,configure_admitted(session,harness,model,endpoint,expected_harness,expected_model,expected_effort))

# A repeated ID preserves the original message fields. Same-body replay is
# ordinary; different input keeps the stored row and is answered with a refusal
# naming that ID, whose full body stays available through delivery.
def message_upsert() -> String:
  " ON CONFLICT(id) DO NOTHING;"

# Conflicts return the ID and stored message coordinates.
# The applicability expression follows the accompanying insert.
def message_conflict_sql(+id: String, +sender: String, +recipient: String, +kind: String, +body: String, +guards: String) -> String:
  "SELECT json_object('error','message-id-conflict','id'," ++ id ++ ",'stored',json_object('sender',sender,'recipient',recipient,'kind',kind),'condition','The message ID is already stored with different content.','next','Read delivery ID for the stored message and retain it; retry the new input under a different ID.') FROM messages WHERE id=" ++ id ++ " AND " ++ guards ++ " AND NOT (sender=" ++ sender ++ " AND recipient=" ++ recipient ++ " AND kind=" ++ kind ++ " AND body=" ++ body ++ ");"

def delivery_row() -> String:
  "json_patch(json_object('id',m.id,'sender',m.sender,'recipient',m.recipient,'kind',m.kind,'body',m.body,'receipt',m.receipt,'harness',s.harness,'native',s.native,'endpoint',s.endpoint,'endpointArgv'," ++ endpoint_argv("s.endpoint") ++ ")," ++ input_state_sql("m") ++ ")"

# An input detail keeps the exact stored message and recipient-owned receipt
# beside current recipient state. Historical wake outcomes and the ordinary
# input-to-attempt relation are not stored, so both remain explicit unknowns.
def input_detail_row() -> String:
  "json_object('message',json_patch(" ++ delivery_row() ++ ",json_object('seq',m.seq))"
  ++ ",'admission',json_object('status','admitted','sequence',m.seq)"
  ++ ",'handling',json_object('status',CASE WHEN NOT " ++ owed_input_sql("m") ++ " THEN 'unrouted-boundary' WHEN m.receipt IS NULL THEN 'pending' ELSE 'acknowledged' END,'owner',m.recipient,'receipt',m.receipt)"
  ++ ",'wake',json_object('historicalStatus','unrecorded','condition','Historical per-input wake outcomes are not stored.','current'," ++ wake_state_sql("s.id") ++ ")"
  ++ ",'recipientCurrent',json_patch(json_object('scope','current','id',s.id,'parent',s.parent,'role'," ++ public_role("s.id") ++ ",'route',json_object('harness',s.harness,'native',s.native,'endpoint',s.endpoint,'endpointArgv'," ++ endpoint_argv("s.endpoint") ++ "),'execution',(SELECT json_object('attempt',id,'mode',mode,'directory',directory,'phase',phase,'status',status,'qualification','recorded') FROM executions WHERE session=s.id),'taskCompletion'," ++ task_state_sql("s.id") ++ ")," ++ session_state_sql("s.id") ++ ")"
  ++ ",'attemptRelation',json_object('status','unrecorded','condition','No durable input-to-attempt relation is stored for ordinary retained input. The recipient current execution is a current-state reference.')"
  ++ ",'reads',json_object('message',json_array('delivery',m.id),'recipient',json_array('player',m.recipient),'roster',json_array('players'),'turns',json_array('turns',m.recipient),'inbox',json_array('inbox',m.recipient,'--index','--state','all')))"

# The selected claim and recorded endpoint outcomes identify one Codex wake.
# Historical claims removed by receipt or an explicit safe retry remain in their
# recorded attempts, with their original message ID and physical result.
def queue_attempt_row(claim: String, selected_route: String) -> String:
  "json_object('message',json_patch(" ++ delivery_row() ++ ",json_object('seq',m.seq)),'claim'," ++ claim
  ++ ",'attempts',json(coalesce((SELECT json_group_array(json_object('id',a.id,'message',a.report_id,'recipient',a.recipient,'stage',a.stage,'code',a.code,'cause',a.cause,'route',a.route,'logPath',a.log,'hostResult',a.host_result)) FROM (SELECT id,report_id,recipient,stage,code,cause,route,log,host_result FROM turn_notification_attempts WHERE report_id=m.id" ++ selected_route ++ " ORDER BY id) a),'[]')),'decision','Inspect the selected attempt and the complete recipient inbox. queue-transfer MESSAGE_ID TOKEN reports the selected host attempt to its recorded parent or operator. That owner makes an explicit handling decision before any new host admission.')"

def queue_attempt_selected_route() -> String:
  " OR (w.token IS NOT NULL AND route='codex-inbox:' || m.recipient || ':' || w.native || ':' || w.token)"

def queue_attempt_claim() -> String:
  "json_object('status',CASE WHEN w.token IS NULL THEN 'unrecorded' ELSE 'selected' END,'session',w.session,'native',w.native,'token',w.token,'cause',w.cause,'sourceMessage',src.id,'sourceBody',src.body)"

def queue_attempt_absent_claim() -> String:
  "json_object('status','unrecorded','condition','No current Codex wake claim table is present.')"

def queue_attempt_absent_row() -> String:
  "json_object('message',json_patch(" ++ delivery_row() ++ ",json_object('seq',m.seq)),'claim'," ++ queue_attempt_absent_claim() ++ ",'attempts',json('[]'),'decision','Inspect the selected attempt and the complete recipient inbox. queue-transfer MESSAGE_ID TOKEN reports the selected host attempt to its recorded parent or operator. That owner makes an explicit handling decision before any new host admission.')"

def queue_transfer_id(token: String) -> String:
  "codex-claim-inspection:" ++ token


def message_index_sql(source: String, condition: String, state: String) -> String:
  "SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_patch(json_object('seq',m.seq,'id',m.id,'sender',m.sender,'recipient',m.recipient,'kind',m.kind,'receipt',m.receipt)," ++ input_state_sql("m") ++ ") AS item FROM " ++ source ++ " WHERE " ++ state ++ " AND " ++ condition ++ " ORDER BY m.seq);"

def terminal_expr(+event: String) -> String:
  "(json_extract(" ++ event ++ ",'$.payload.kind')='run_terminal' OR json_extract(" ++ event ++ ",'$.type')='result' OR (json_extract(" ++ event ++ ",'$.type')='agent_end' AND coalesce(json_extract(" ++ event ++ ",'$.isTerminal'),1)=1))"

def terminal(+event: String) -> String:
  "(SELECT " ++ terminal_expr("native_frame.value") ++ " FROM (SELECT " ++ q(event) ++ " AS value) native_frame)"

# A child reports to its recorded parent. A parentless Conductor reports to the
# registered operator when that session has the explicit operator responsibility.
def report_recipient(+session: String) -> String:
  "(SELECT CASE WHEN report_sender.parent IS NOT NULL THEN report_sender.parent WHEN " ++ assigned_role("report_sender.id") ++ "='conductor' THEN (SELECT report_operator.id FROM sessions report_operator WHERE report_operator.id='operator' AND report_operator.parent IS NULL AND " ++ assigned_role("report_operator.id") ++ "='operator') END FROM sessions report_sender WHERE report_sender.id=" ++ session ++ ")"

# A selected host attempt is transferred as an ordinary complete
# report to the recorded parent or operator. The original claim and receipt
# remain with their recipient. The token and source message are checked in
# the same transaction that inserts the inspection report.
def queue_transfer_sql(+id: String, +token: String) -> String:
  +report_id = q(queue_transfer_id(token))
  +recipient = report_recipient("m.recipient")
  +body = "json_object('type','codex-admission-inspection','inspectionRecipient'," ++ recipient ++ ",'selected'," ++ queue_attempt_row(queue_attempt_claim(),queue_attempt_selected_route()) ++ ")"
  +source = "messages m JOIN sessions s ON s.id=m.recipient JOIN codex_inbox_wakes w ON w.session=m.recipient LEFT JOIN messages src ON w.token IS NOT NULL AND lower(hex(src.id))=substr(w.token,1,instr(w.token,':')-1)"
  +selected = "m.id=" ++ q(id) ++ " AND w.token=" ++ q(token) ++ " AND lower(hex(m.id))=substr(w.token,1,instr(w.token,':')-1) AND src.recipient=w.session AND " ++ recipient ++ " IS NOT NULL AND EXISTS(SELECT 1 FROM turn_notification_attempts a WHERE a.report_id=m.id AND a.route='codex-inbox:' || w.session || ':' || w.native || ':' || w.token AND a.stage IN ('endpoint-started','endpoint-returned','endpoint-refused'))"
  +exact = "t.id=" ++ report_id ++ " AND t.sender=m.recipient AND t.kind='report' AND CASE WHEN json_valid(t.body) THEN json_extract(t.body,'$.type')='codex-admission-inspection' AND json_extract(t.body,'$.selected.message.id')=m.id AND json_extract(t.body,'$.selected.message.sender')=m.sender AND json_extract(t.body,'$.selected.message.recipient')=m.recipient AND json_extract(t.body,'$.selected.message.kind')=m.kind AND json_extract(t.body,'$.selected.message.body')=m.body AND json_extract(t.body,'$.selected.claim.token')=w.token AND json_extract(t.body,'$.selected.claim.session')=w.session AND json_extract(t.body,'$.selected.claim.native')=w.native AND json_extract(t.body,'$.selected.claim.sourceMessage')=src.id AND json_extract(t.body,'$.selected.claim.sourceBody')=src.body AND t.recipient=coalesce(json_extract(t.body,'$.inspectionRecipient')," ++ recipient ++ ") ELSE 0 END"
  +current = "t.body=" ++ body
  "CREATE TABLE IF NOT EXISTS codex_inbox_wakes(session TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id),native TEXT NOT NULL,token TEXT NOT NULL,cause TEXT NOT NULL DEFAULT '');"
  ++ "INSERT INTO messages(id,sender,recipient,kind,body) SELECT " ++ report_id ++ ",m.recipient," ++ recipient ++ ",'report'," ++ body ++ " FROM " ++ source ++ " WHERE " ++ selected ++ message_upsert()
  ++ "SELECT json_object('error','queue-transfer-refused','message'," ++ q(id) ++ ",'token'," ++ q(token) ++ ",'condition','The selected attempt, exact source message, available parent or operator, or inspection report identity did not match. Read queue-attempt MESSAGE and delivery INSPECTION_ID.') WHERE NOT EXISTS(SELECT 1 FROM messages t CROSS JOIN " ++ source ++ " WHERE " ++ selected ++ " AND " ++ exact ++ ");"
  ++ "SELECT json_patch(json_object('id',t.id,'sender',t.sender,'recipient',t.recipient,'kind',t.kind,'body',t.body,'receipt',t.receipt,'inspectionReplay',CASE WHEN " ++ current ++ " THEN 'unchanged' ELSE 'retained-original-current-facts-changed' END)," ++ input_state_sql("t") ++ ") FROM messages t CROSS JOIN " ++ source ++ " WHERE " ++ selected ++ " AND " ++ exact ++ ";"

def last_assistant_sql(+event: String) -> String:
  "(SELECT " ++ last_assistant_sql_expr("native_frame.value") ++ " FROM (SELECT " ++ q(event) ++ " AS value) native_frame)"

def omp_terminal_error_sql(+event: String) -> String:
  "(SELECT " ++ omp_terminal_error_sql_expr("native_frame.value") ++ " FROM (SELECT " ++ q(event) ++ " AS value) native_frame)"

# The report carries the observed provider status and diagnostic. The native
# log retains the complete terminal frame.
def omp_terminal_error_text_sql_expr(+event: String) -> String:
  "CASE WHEN json_extract(" ++ event ++ ",'$.type')='agent_end' THEN (SELECT 'OMP provider failure: stopReason=error, errorStatus=' || coalesce(CAST(json_extract(m.value,'$.errorStatus') AS TEXT),'unknown') || '; ' || coalesce(json_extract(m.value,'$.errorMessage'),'the retained frame carries no provider diagnostic') FROM (SELECT " ++ last_assistant_sql_expr(event) ++ " AS value) m WHERE json_extract(m.value,'$.stopReason')='error') END"

def omp_terminal_error_text_sql(+event: String) -> String:
  "(SELECT " ++ omp_terminal_error_text_sql_expr("native_frame.value") ++ " FROM (SELECT " ++ q(event) ++ " AS value) native_frame)"

def assistant_text_sql_expr(+event: String) -> String:
  "(SELECT group_concat(CASE WHEN c.type='object' THEN json_extract(c.value,'$.text') END,char(10)) FROM json_each(CASE WHEN json_type(" ++ last_assistant_sql_expr(event) ++ ",'$.content')='array' THEN json_extract(" ++ last_assistant_sql_expr(event) ++ ",'$.content') ELSE '[]' END) c WHERE CASE WHEN c.type='object' THEN json_extract(c.value,'$.type') END='text')"

def terminal_body_expr(+event: String) -> String:
  "coalesce(" ++ omp_terminal_error_text_sql_expr(event) ++ ",CASE WHEN json_extract(" ++ event ++ ",'$.is_error')=1 OR (json_extract(" ++ event ++ ",'$.payload.kind')='run_terminal' AND json_extract(" ++ event ++ ",'$.payload.terminal')<>'completed') THEN " ++ event ++ " ELSE coalesce(json_extract(" ++ event ++ ",'$.result'),CASE WHEN json_extract(" ++ event ++ ",'$.payload.kind')='run_terminal' THEN json_extract(" ++ event ++ ",'$.payload.text') END," ++ assistant_text_sql_expr(event) ++ "," ++ event ++ ") END)"

def observe_identity_sql_expr(+player: String, +event: String) -> String:
  "UPDATE sessions SET native=coalesce(CASE WHEN json_extract(" ++ event ++ ",'$.type')='response' AND json_extract(" ++ event ++ ",'$.command')='get_state' AND json_extract(" ++ event ++ ",'$.success')=1 THEN json_extract(" ++ event ++ ",'$.data.sessionId') END,CASE WHEN json_extract(" ++ event ++ ",'$.type')='thread.started' THEN json_extract(" ++ event ++ ",'$.thread_id') END,json_extract(" ++ event ++ ",'$.native'),json_extract(" ++ event ++ ",'$.session_id'),CASE WHEN json_extract(" ++ event ++ ",'$.type')='session' THEN json_extract(" ++ event ++ ",'$.id') END,CASE WHEN json_extract(" ++ event ++ ",'$.stream.kind')='session' THEN json_extract(" ++ event ++ ",'$.stream.id') END,native),observed_model=coalesce(CASE WHEN json_extract(" ++ event ++ ",'$.type')='response' AND json_extract(" ++ event ++ ",'$.command')='get_state' AND json_extract(" ++ event ++ ",'$.success')=1 THEN json_extract(" ++ event ++ ",'$.data.model.provider') || '/' || json_extract(" ++ event ++ ",'$.data.model.id') END,CASE WHEN json_extract(" ++ event ++ ",'$.payload_type')='run.model.configured' THEN json_extract(" ++ event ++ ",'$.payload.model_id') END,CASE WHEN json_extract(" ++ event ++ ",'$.message.provider') IS NOT NULL AND json_extract(" ++ event ++ ",'$.message.model') IS NOT NULL THEN json_extract(" ++ event ++ ",'$.message.provider') || '/' || json_extract(" ++ event ++ ",'$.message.model') END,json_extract(" ++ event ++ ",'$.message.model'),json_extract(" ++ event ++ ",'$.model'),observed_model) WHERE id=" ++ q(player) ++ " AND (SELECT state FROM temp.baton_observation_guard) IN ('new','unrouted','progress');"

# Completion record for issue #685. Every terminal observation records its
# completion report and turn row. The answer carries the pending-input
# reconciliation state, counted over unacknowledged input on unstopped
# sessions.
def completion_pending_sql(+player: String) -> String:
  "(SELECT count(*) FROM messages WHERE recipient=" ++ q(player) ++ " AND receipt IS NULL AND " ++ owed_input_sql("messages") ++ " AND NOT " ++ stopped_session_sql(q(player)) ++ ")"

def completion_oldest_sql(+player: String) -> String:
  "(SELECT id FROM messages WHERE recipient=" ++ q(player) ++ " AND receipt IS NULL AND " ++ owed_input_sql("messages") ++ " AND NOT " ++ stopped_session_sql(q(player)) ++ " ORDER BY seq LIMIT 1)"

def boundary_request_expr(+report: String, +player: String, +harness: String) -> String:
  +source = "(r.id=" ++ report ++ " OR " ++ report ++ "=r.id || ':setup' OR (substr(" ++ report ++ ",1,length(r.id)+7)=r.id || ':setup:' AND length(" ++ report ++ ")=length(r.id)+39 AND substr(" ++ report ++ ",length(r.id)+8) NOT GLOB '*[^0-9a-f]*'))"
  "(SELECT json_object('id',r.id,'session',r.session,'harness',r.harness,'native',r.native,'command',r.command,'model',r.model,'effort',r.effort,'workspace',r.workspace,'taskPath',r.task_path,'task',r.task,'output',r.output,'directory',r.directory) FROM direct_turn_requests r WHERE " ++ source ++ " AND r.session=" ++ player ++ " AND r.harness=" ++ harness ++ " ORDER BY length(r.id) DESC LIMIT 1)"

# A turn boundary captures the facts the coordinator needs at settlement.
# The native frame and authored result remain in turns.event and messages.body.
# The snapshot records references and mutable state once, when the turn is new.
def completion_boundary_sql(+id: String, +player: String) -> String:
  "INSERT INTO turn_boundaries(report_id,snapshot) SELECT " ++ q(id) ++ ",json_object('reportId',m.id,'player',s.id,'recipient',CASE WHEN (SELECT state FROM temp.baton_observation_guard)='unrouted' THEN NULL ELSE m.recipient END,'routeStatus',CASE WHEN (SELECT state FROM temp.baton_observation_guard)='unrouted' THEN 'missing-recipient' ELSE 'recorded' END,'native',(SELECT native FROM temp.baton_observation_guard),'nativeEvidence',CASE WHEN " ++ observed_native_expr("t.event") ++ " IS NOT NULL THEN 'frame' ELSE 'current-at-seal' END,'harness',s.harness,'model',s.model,'effort',s.effort,'workspace',s.workspace,'branch',s.branch,'base',s.base,'taskCompletion',json(" ++ task_state_sql("s.id") ++ "),'stop',(SELECT json_object('id',st.id,'reason',st.reason,'attempt',st.attempt,'outcome',st.outcome,'nativeStatus',st.native_status) FROM session_stops st WHERE st.session=s.id),'inputCursor',(SELECT coalesce(max(seq),0) FROM messages WHERE recipient=s.id AND messages.id<>m.id AND " ++ owed_input_sql("messages") ++ "),'pendingCount',(SELECT count(*) FROM messages WHERE recipient=s.id AND receipt IS NULL AND messages.id<>m.id AND " ++ owed_input_sql("messages") ++ "),'oldestPendingId',(SELECT id FROM messages WHERE recipient=s.id AND receipt IS NULL AND messages.id<>m.id AND " ++ owed_input_sql("messages") ++ " ORDER BY seq LIMIT 1),'owedInput',json(coalesce((SELECT json_group_array(json_object('id',owed.id,'seq',owed.seq,'sender',owed.sender,'kind',owed.kind,'receipt',owed.receipt)) FROM (SELECT id,seq,sender,kind,receipt FROM messages WHERE recipient=s.id AND receipt IS NULL AND messages.id<>m.id AND " ++ owed_input_sql("messages") ++ " ORDER BY seq) owed),'[]')),'execution',(SELECT json_object('id',e.id,'mode',e.mode,'directory',e.directory,'phase',e.phase,'status',e.status,'qualification','current-at-seal') FROM executions e WHERE e.session=s.id AND e.id=m.id),'enclosingInvocation',(SELECT json_object('reportId',l.root_report_id,'invocation',l.invocation,'invocationCause',l.invocation_cause,'invocationQualification',CASE WHEN l.invocation IS NULL OR l.invocation NOT LIKE '%#manifest:%:birth:%' THEN 'unavailable' ELSE 'host-manifest-native-birth' END) FROM turn_episode_links l WHERE l.report_id=m.id),'directRequest'," ++ boundary_request_expr("m.id","s.id","s.harness") ++ ",'authoredOperation',json_extract(t.event,'$.ownedOperation')) FROM turns t JOIN messages m ON m.id=t.id JOIN sessions s ON s.id=t.worker WHERE t.id=" ++ q(id) ++ " AND changes()=1;"

# The owner writes each distinct physical settlement after native collection.
# A direct retry can produce several actual process outcomes for one report.
def outcome_sql(+id: String, +player: String, +invocation: String, +invocation_cause: String, +status: String, +error: String, incomplete: Bool, +output: String, +stderr: String) -> String:
  "BEGIN IMMEDIATE;INSERT INTO turn_outcomes(report_id,player,invocation,invocation_cause,status,error,incomplete,output,stderr) SELECT " ++ q(id) ++ "," ++ q(player) ++ ",NULLIF(" ++ q(invocation) ++ ",'')," ++ q(invocation_cause) ++ "," ++ q(status) ++ "," ++ q(error) ++ "," ++ Bool.pick(String,incomplete,"1","0") ++ "," ++ q(output) ++ "," ++ q(stderr) ++ " WHERE NOT EXISTS(SELECT 1 FROM turn_outcomes WHERE report_id=" ++ q(id) ++ " AND player=" ++ q(player) ++ " AND invocation IS NULLIF(" ++ q(invocation) ++ ",'') AND invocation_cause=" ++ q(invocation_cause) ++ " AND status=" ++ q(status) ++ " AND error=" ++ q(error) ++ " AND incomplete=" ++ Bool.pick(String,incomplete,"1","0") ++ " AND output=" ++ q(output) ++ " AND stderr=" ++ q(stderr) ++ ");"
  ++ "SELECT CASE WHEN changes()=1 OR EXISTS(SELECT 1 FROM turn_outcomes WHERE report_id=" ++ q(id) ++ " AND player=" ++ q(player) ++ " AND invocation IS NULLIF(" ++ q(invocation) ++ ",'') AND invocation_cause=" ++ q(invocation_cause) ++ " AND status=" ++ q(status) ++ " AND error=" ++ q(error) ++ " AND incomplete=" ++ Bool.pick(String,incomplete,"1","0") ++ " AND output=" ++ q(output) ++ " AND stderr=" ++ q(stderr) ++ ") THEN 1 ELSE 0 END;COMMIT;"

# A process that starts unsuccessfully or ends without a native terminal still
# has an actual observer outcome. This adapted frame names that outcome and
# leaves nativeFrame null when none was observed.
def missing_terminal_boundary_sql(+id: String, +player: String, +status: String, +event: String, +error: String, incomplete: Bool, +body: String, +output: String, +stderr: String) -> String:
  +route = report_recipient(q(player))
  +recipient = "coalesce(" ++ route ++ "," ++ q(player) ++ ")"
  +native_frame = "CASE WHEN json_valid(" ++ q(event) ++ ") THEN json(" ++ q(event) ++ ") ELSE NULL END"
  +frame = "json_object('type','observer-outcome','nativeFrame'," ++ native_frame ++ ",'status'," ++ q(status) ++ ",'error'," ++ q(error) ++ ",'incomplete'," ++ Bool.pick(String,incomplete,"1","0") ++ ",'output'," ++ q(output) ++ ",'stderr'," ++ q(stderr) ++ ")"
  +adapted = "json_object('type','observer-outcome','nativeFrame',json_extract(t.event,'$.nativeFrame'),'status',json_extract(t.event,'$.status'),'error',json_extract(t.event,'$.error'),'incomplete',json_extract(t.event,'$.incomplete'),'output',json_extract(t.event,'$.output'),'stderr',json_extract(t.event,'$.stderr'))"
  +adapted_body = "CASE WHEN json_extract(t.event,'$.status') IN ('setup failed','start failed','input failed') THEN json_extract(t.event,'$.error') ELSE 'Player process ended without a native result (' || json_extract(t.event,'$.status') || '). Output: ' || json_extract(t.event,'$.output') || '. Stderr: ' || json_extract(t.event,'$.stderr') END"
  "BEGIN IMMEDIATE;CREATE TEMP TABLE baton_observation_guard(state TEXT NOT NULL,recipient TEXT,native TEXT);"
  ++ "INSERT INTO temp.baton_observation_guard(state,recipient,native) SELECT CASE WHEN " ++ route ++ " IS NULL THEN 'unrouted' ELSE 'new' END," ++ route ++ ",native FROM sessions WHERE id=" ++ q(player) ++ ";"
  ++ "INSERT INTO messages(id,sender,recipient,kind,body) SELECT " ++ q(id) ++ "," ++ q(player) ++ "," ++ recipient ++ ",'report'," ++ q(body) ++ " WHERE NOT EXISTS(SELECT 1 FROM messages WHERE id=" ++ q(id) ++ ") AND NOT EXISTS(SELECT 1 FROM turns WHERE id=" ++ q(id) ++ ");"
  ++ "INSERT INTO turns(id,worker,event) SELECT " ++ q(id) ++ "," ++ q(player) ++ "," ++ frame ++ " WHERE NOT EXISTS(SELECT 1 FROM turns WHERE id=" ++ q(id) ++ ") AND EXISTS(SELECT 1 FROM messages WHERE id=" ++ q(id) ++ " AND sender=" ++ q(player) ++ " AND recipient=" ++ recipient ++ " AND kind='report' AND body=" ++ q(body) ++ ");"
  ++ completion_boundary_sql(id,player)
  ++ "DROP TABLE temp.baton_observation_guard;"
  ++ "SELECT CASE WHEN EXISTS(SELECT 1 FROM turns t JOIN messages m ON m.id=t.id JOIN turn_boundaries b ON b.report_id=t.id WHERE t.id=" ++ q(id) ++ " AND t.worker=" ++ q(player) ++ " AND ((t.event=" ++ adapted ++ " AND m.body=" ++ adapted_body ++ " AND json_type(t.event,'$.status')='text' AND json_type(t.event,'$.error')='text' AND json_type(t.event,'$.output')='text' AND json_type(t.event,'$.stderr')='text') OR (" ++ terminal_expr("t.event") ++ " AND m.body=" ++ terminal_body_expr("t.event") ++ ")) AND m.sender=t.worker AND m.kind='report' AND m.recipient=coalesce(json_extract(b.snapshot,'$.recipient'),t.worker) AND json_extract(b.snapshot,'$.player')=" ++ q(player) ++ " AND coalesce(json_extract(b.snapshot,'$.directRequest'),'')=coalesce(" ++ boundary_request_expr("m.id","t.worker","json_extract(b.snapshot,'$.harness')") ++ ",'') AND json_extract(b.snapshot,'$.routeStatus')=CASE WHEN json_extract(b.snapshot,'$.recipient') IS NULL THEN 'missing-recipient' ELSE 'recorded' END) THEN 1 ELSE 0 END;COMMIT;"

def observed_native_expr(+event: String) -> String:
  "coalesce(json_extract(" ++ event ++ ",'$.native'),json_extract(" ++ event ++ ",'$.session_id'),json_extract(" ++ event ++ ",'$.thread_id'))"

def direct_request_expr(+id: String) -> String:
  "(SELECT json_object('id',r.id,'session',r.session,'harness',r.harness,'native',r.native,'command',r.command,'model',r.model,'effort',r.effort,'workspace',r.workspace,'taskPath',r.task_path,'task',r.task,'output',r.output,'directory',r.directory) FROM direct_turn_requests r WHERE r.id=" ++ q(id) ++ ")"

def direct_request_conflict_expr(+id: String, +player: String) -> String:
  "EXISTS(SELECT 1 FROM direct_turn_requests r WHERE r.id=" ++ q(id) ++ " AND (r.session<>" ++ q(player) ++ " OR r.harness<>s.harness))"

# The frame and its replay classification are fixed before any session identity,
# message or turn write. A replay reads the sealed route and leaves current
# session fields alone. A conflicting full frame cannot modify the first turn.
def observation_guard_sql(+id: String, +player: String, +event: String, sealed: Bool) -> String:
  +native = observed_native_expr("f.value")
  +route = report_recipient("s.id")
  +request = direct_request_expr(id)
  "CREATE TEMP TABLE baton_observation_guard(state TEXT NOT NULL,recipient TEXT,native TEXT);"
  ++ "INSERT INTO temp.baton_observation_guard(state,recipient,native) SELECT CASE WHEN f.valid=0 THEN 'invalid-frame' WHEN s.id IS NULL THEN 'missing-player' WHEN " ++ Bool.pick(String,sealed,"1","0") ++ "=1 THEN 'sealed' WHEN NOT " ++ terminal_expr("f.value") ++ " THEN 'progress' WHEN EXISTS(SELECT 1 FROM turns WHERE id=" ++ q(id) ++ ") THEN CASE WHEN EXISTS(SELECT 1 FROM turns t JOIN messages m ON m.id=t.id JOIN turn_boundaries b ON b.report_id=t.id WHERE t.id=" ++ q(id) ++ " AND t.worker=" ++ q(player) ++ " AND t.event=f.value AND m.sender=t.worker AND m.kind='report' AND m.body=" ++ terminal_body_expr("f.value") ++ " AND m.recipient=coalesce(json_extract(b.snapshot,'$.recipient'),t.worker) AND coalesce(json_extract(b.snapshot,'$.native'),'')=coalesce(" ++ native ++ ",json_extract(b.snapshot,'$.native'),'') AND coalesce(json_extract(b.snapshot,'$.directRequest'),'')=coalesce(" ++ request ++ ",'') AND (json_extract(b.snapshot,'$.recipient') IS NOT NULL OR json_extract(b.snapshot,'$.routeStatus')='missing-recipient')) THEN 'same' WHEN EXISTS(SELECT 1 FROM historical_turns h JOIN turns t ON t.id=h.report_id JOIN messages m ON m.id=t.id WHERE h.report_id=" ++ q(id) ++ " AND h.worker=" ++ q(player) ++ " AND h.event=f.value AND h.body=" ++ terminal_body_expr("f.value") ++ " AND h.recipient=m.recipient AND t.worker=h.worker AND t.event=h.event AND m.sender=t.worker AND m.kind='report' AND m.body=h.body) THEN 'historical-same' ELSE 'conflict' END WHEN " ++ direct_request_conflict_expr(id,player) ++ " THEN 'request-conflict' WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ q(id) ++ ") THEN 'conflict' WHEN EXISTS(SELECT 1 FROM direct_turn_requests r WHERE r.id=" ++ q(id) ++ " AND (r.session<>s.id OR r.harness<>s.harness)) THEN 'request-conflict' WHEN " ++ native ++ " IS NOT NULL AND (EXISTS(SELECT 1 FROM direct_turn_requests r WHERE r.id=" ++ q(id) ++ " AND r.session=s.id AND r.native<>'' AND r.native<>" ++ native ++ ") OR (s.harness='codex' AND s.native<>'' AND s.native<>" ++ native ++ ")) THEN 'native-conflict' WHEN " ++ route ++ " IS NULL THEN 'unrouted' ELSE 'new' END,CASE WHEN EXISTS(SELECT 1 FROM turn_boundaries WHERE report_id=" ++ q(id) ++ ") THEN (SELECT json_extract(snapshot,'$.recipient') FROM turn_boundaries WHERE report_id=" ++ q(id) ++ ") ELSE " ++ route ++ " END,CASE WHEN EXISTS(SELECT 1 FROM turn_boundaries WHERE report_id=" ++ q(id) ++ ") THEN (SELECT json_extract(snapshot,'$.native') FROM turn_boundaries WHERE report_id=" ++ q(id) ++ ") ELSE coalesce(" ++ native ++ ",s.native) END FROM temp.baton_observation_frame f LEFT JOIN sessions s ON s.id=" ++ q(player) ++ ";"

def guard_state() -> String:
  "(SELECT state FROM temp.baton_observation_guard)"

def guard_recipient(+player: String) -> String:
  "coalesce((SELECT recipient FROM temp.baton_observation_guard)," ++ q(player) ++ ")"

def completion_sql_expr(+id: String, +player: String, +event: String) -> String:
  +recipient = guard_recipient(player)
  +new_turn = guard_state() ++ " IN ('new','unrouted')"
  "INSERT INTO messages(id,sender,recipient,kind,body) SELECT " ++ q(id) ++ "," ++ q(player) ++ "," ++ recipient ++ ",'report'," ++ terminal_body_expr(event) ++ " WHERE " ++ new_turn ++ ";"
  ++ "INSERT INTO turns(id,worker,event) SELECT " ++ q(id) ++ "," ++ q(player) ++ "," ++ event ++ " WHERE " ++ new_turn ++ " AND EXISTS(SELECT 1 FROM messages WHERE id=" ++ q(id) ++ " AND sender=" ++ q(player) ++ " AND recipient=" ++ recipient ++ " AND kind='report' AND body=" ++ terminal_body_expr(event) ++ ");"
  ++ completion_boundary_sql(id,player)
  ++ "SELECT CASE WHEN g.state='invalid-frame' THEN json_object('error','turn-boundary-conflict','reportId'," ++ q(id) ++ ",'player'," ++ q(player) ++ ",'condition',g.state,'rawFrame',(SELECT raw FROM temp.baton_observation_frame)) WHEN g.state IN ('conflict','request-conflict','native-conflict','missing-player') THEN json_object('error','turn-boundary-conflict','reportId'," ++ q(id) ++ ",'player'," ++ q(player) ++ ",'condition',g.state) ELSE json_object('player'," ++ q(player) ++ ",'native',g.native,'eventType',coalesce(json_extract(" ++ event ++ ",'$.type'),json_extract(" ++ event ++ ",'$.payload_type')),'reportId',CASE WHEN g.state IN ('new','unrouted','same','historical-same') THEN " ++ q(id) ++ " ELSE NULL END,'recipient',g.recipient,'routeStatus',CASE WHEN g.state='unrouted' THEN 'missing-recipient' ELSE 'recorded' END,'reconciliation',CASE WHEN " ++ completion_pending_sql(player) ++ ">0 THEN json_object('pendingCount'," ++ completion_pending_sql(player) ++ ",'oldestPendingId'," ++ completion_oldest_sql(player) ++ ",'next','Reconcile the pending input before completion; wake the session or record the blocked cause.') ELSE NULL END) END FROM temp.baton_observation_guard g;"

# The SQL query owns these temporary relations for one complete transaction.
def observation_frame_sql(+event: String) -> String:
  "CREATE TEMP TABLE baton_observation_frame(raw TEXT NOT NULL,value TEXT NOT NULL,valid INTEGER NOT NULL);INSERT INTO temp.baton_observation_frame(raw,value,valid) SELECT raw,CASE WHEN json_valid(raw) THEN raw ELSE '{}' END,json_valid(raw) FROM (SELECT " ++ q(event) ++ " AS raw);"

def observation_frame() -> String:
  "(SELECT value FROM temp.baton_observation_frame)"

def completion_sql(+id: String, +player: String, +event: String) -> String:
  observation_frame_sql(event) ++ observation_guard_sql(id,player,observation_frame(),False{}) ++ completion_sql_expr(id,player,observation_frame()) ++ "DROP TABLE temp.baton_observation_guard;DROP TABLE temp.baton_observation_frame;"

def observe_completion_sql(+id: String, +player: String, +event: String, sealed: Bool) -> String:
  Bool.pick(String,sealed,"",completion_sql(id,player,event))

def observe_sql(+id: String, +player: String, +event: String, sealed: Bool) -> String:
  observation_frame_sql(event)
  ++ observation_guard_sql(id,player,observation_frame(),sealed)
  ++ observe_identity_sql_expr(player,observation_frame())
  ++ Bool.pick(String,sealed,"",completion_sql_expr(id,player,observation_frame()))
  ++ "DROP TABLE temp.baton_observation_guard;DROP TABLE temp.baton_observation_frame;"

# UNION makes ancestry finite even if a database has malformed cyclic parentage.
def ancestors(+session: String) -> String:
  "WITH RECURSIVE ancestors(id) AS (SELECT parent FROM sessions WHERE id=" ++ session ++ " AND parent IS NOT NULL UNION SELECT s.parent FROM sessions s JOIN ancestors a ON s.id=a.id WHERE s.parent IS NOT NULL) SELECT id FROM ancestors"

def descendant(+ancestor: String, session: String) -> String:
  "EXISTS(SELECT 1 FROM (" ++ ancestors(session) ++ ") WHERE id=" ++ ancestor ++ ")"

def peers(+left: String, +right: String) -> String:
  "(" ++ left ++ "<>" ++ right ++ " AND NOT " ++ descendant(left,right) ++ " AND NOT " ++ descendant(right,left) ++ ")"

def tight_peers(+sender: String, +recipient: String) -> String:
  "(" ++ peers(sender,recipient) ++ " AND " ++ assigned_role(sender) ++ "<>'operator' AND " ++ assigned_role(recipient) ++ "<>'operator' AND EXISTS(SELECT 1 FROM ensemble_members a JOIN ensemble_members b ON b.ensemble=a.ensemble JOIN ensembles e ON e.id=a.ensemble WHERE a.session=" ++ sender ++ " AND b.session=" ++ recipient ++ " AND e.coupling='tight'))"

def operator_route(+sender: String, +recipient: String) -> String:
  "((" ++ assigned_role(sender) ++ "='operator' AND " ++ assigned_role(recipient) ++ "='conductor' AND EXISTS(SELECT 1 FROM sessions WHERE id=" ++ recipient ++ " AND parent IS NULL)) OR (" ++ assigned_role(recipient) ++ "='operator' AND " ++ assigned_role(sender) ++ "='conductor' AND EXISTS(SELECT 1 FROM sessions WHERE id=" ++ sender ++ " AND parent IS NULL)))"

def message_route(+sender: String, +recipient: String) -> String:
  "(EXISTS(SELECT 1 FROM sessions WHERE id=" ++ sender ++ ") AND EXISTS(SELECT 1 FROM sessions WHERE id=" ++ recipient ++ ") AND " ++ sender ++ "<>" ++ recipient ++ " AND ((" ++ assigned_role(sender) ++ "<>'operator' AND " ++ assigned_role(recipient) ++ "<>'operator' AND (coalesce((SELECT parent FROM sessions WHERE id=" ++ sender ++ ")=" ++ recipient ++ ",0) OR coalesce((SELECT parent FROM sessions WHERE id=" ++ recipient ++ ")=" ++ sender ++ ",0) OR (" ++ assigned_role(sender) ++ "='conductor' AND " ++ descendant(sender,recipient) ++ ") OR " ++ tight_peers(sender,recipient) ++ ")) OR " ++ operator_route(sender,recipient) ++ "))"

def exact_message(+id: String, +sender: String, +recipient: String, +kind: String, +body: String) -> String:
  "EXISTS(SELECT 1 FROM messages WHERE id=" ++ q(id) ++ " AND sender=" ++ q(sender) ++ " AND recipient=" ++ q(recipient) ++ " AND kind=" ++ q(kind) ++ " AND body=" ++ q(body) ++ ")"

def matching_message_result(+id: String, sender: String, recipient: String, kind: String, body: String) -> String:
  "SELECT json_patch(json_object('id',id,'sender',sender,'recipient',recipient,'kind',kind,'body',body,'receipt',receipt)," ++ input_state_sql("messages") ++ ") FROM messages WHERE id=" ++ q(id) ++ " AND " ++ exact_message(id,sender,recipient,kind,body) ++ ";"

# The stored row answers only an exact replay; a derived recipient arrives as an
# SQL expression rather than a value.
def matching_message_result_expr(+id: String, +sender: String, +recipient: String, +kind: String, +body: String) -> String:
  "SELECT json_patch(json_object('id',id,'sender',sender,'recipient',recipient,'kind',kind,'body',body,'receipt',receipt)," ++ input_state_sql("messages") ++ ") FROM messages WHERE id=" ++ id ++ " AND EXISTS(SELECT 1 FROM messages WHERE id=" ++ id ++ " AND sender=" ++ sender ++ " AND recipient=" ++ recipient ++ " AND kind=" ++ kind ++ " AND body=" ++ body ++ ");"

def message_sql(+id: String, +sender: String, +recipient: String, +kind: String, +body: String) -> String:
  "INSERT INTO messages(id,sender,recipient,kind,body) SELECT " ++ q(id) ++ "," ++ q(sender) ++ "," ++ q(recipient) ++ "," ++ q(kind) ++ "," ++ q(body) ++ " WHERE (" ++ message_route(q(sender),q(recipient)) ++ " AND NOT (" ++ stopped_session_sql(q(recipient)) ++ " AND " ++ execution_input_sql(q(kind)) ++ ")) OR " ++ exact_message(id,sender,recipient,kind,body) ++ message_upsert() ++ message_conflict_sql(q(id),q(sender),q(recipient),q(kind),q(body),"1")
  ++ "SELECT json_object('error','message-route-denied','sender'," ++ q(sender) ++ ",'recipient'," ++ q(recipient) ++ ",'condition','Use an immediate parent, a conductor descendant route, an explicitly tight Ensemble peer, or the operator and top-level conductor route.','next','Inspect session roles and Ensemble membership; send through your immediate conductor when a direct route is unavailable.') WHERE NOT " ++ message_route(q(sender),q(recipient)) ++ " AND NOT " ++ exact_message(id,sender,recipient,kind,body) ++ ";"
  ++ "SELECT json_object('error','session-stopped','session'," ++ q(recipient) ++ ") WHERE NOT " ++ exact_message(id,sender,recipient,kind,body) ++ " AND " ++ message_route(q(sender),q(recipient)) ++ " AND " ++ stopped_session_sql(q(recipient)) ++ " AND " ++ execution_input_sql(q(kind)) ++ ";" ++ matching_message_result(id,sender,recipient,kind,body)

def parent_message_sql(+id: String, +sender: String, +kind: String, +body: String) -> String:
  +recipient = report_recipient(q(sender))
  "INSERT INTO messages(id,sender,recipient,kind,body) SELECT " ++ q(id) ++ "," ++ q(sender) ++ "," ++ recipient ++ "," ++ q(kind) ++ "," ++ q(body) ++ " WHERE " ++ recipient ++ " IS NOT NULL" ++ message_upsert()
  ++ message_conflict_sql(q(id),q(sender),recipient,q(kind),q(body),recipient ++ " IS NOT NULL")
  ++ "SELECT json_object('error','report-recipient-missing','sender'," ++ q(sender) ++ ",'kind'," ++ q(kind) ++ ",'condition','The session has no recorded parent or registered operator report recipient.','next','Read session SENDER. Use its recorded parent; a parentless Conductor reports to the registered operator session with the operator role.') WHERE " ++ recipient ++ " IS NULL;"
  ++ matching_message_result_expr(q(id),q(sender),recipient,q(kind),q(body))

def role_sql(+session: String, +role: String) -> String:
  "INSERT INTO session_roles(session,role) SELECT " ++ q(session) ++ "," ++ q(role_family(role)) ++ " WHERE " ++ role_admitted(session,role) ++ " ON CONFLICT(session) DO UPDATE SET role=excluded.role;"
  ++ "SELECT json_object('error','invalid-role','session'," ++ q(session) ++ ",'requested'," ++ q(role) ++ ",'condition','Principal Conductors and operators require no parent; Associate Conductors require a parent.','next','Read session ID. Assign player, principal-conductor, associate-conductor or operator to match its recorded parentage; conductor remains a compatible family declaration.') WHERE NOT " ++ role_admitted(session,role) ++ ";"
  ++ "SELECT json_object('session',id,'kind'," ++ session_kind("sessions.id") ++ ",'role'," ++ public_role("sessions.id") ++ ") FROM sessions WHERE id=" ++ q(session) ++ " AND " ++ role_admitted(session,role) ++ ";"

def member_present(+session: String) -> String:
  "EXISTS(SELECT 1 FROM sessions WHERE sessions.id=" ++ session ++ ")"

def section_row(+row: String) -> String:
  "json_object('ensemble'," ++ row ++ ".ensemble,'id'," ++ row ++ ".id,'capability'," ++ row ++ ".capability,'members',(SELECT json_group_array(session) FROM (SELECT session FROM section_members WHERE ensemble=" ++ row ++ ".ensemble AND section=" ++ row ++ ".id AND " ++ member_present("section_members.session") ++ " ORDER BY session)))"

def ensemble_row(+row: String) -> String:
  "json_object('id'," ++ row ++ ".id,'owner'," ++ row ++ ".owner,'coupling'," ++ row ++ ".coupling,'members',(SELECT json_group_array(session) FROM (SELECT session FROM ensemble_members WHERE ensemble=" ++ row ++ ".id AND " ++ member_present("ensemble_members.session") ++ " ORDER BY session)),'sections',(SELECT json_group_array(json(item)) FROM (SELECT " ++ section_row("sc") ++ " AS item FROM sections sc WHERE sc.ensemble=" ++ row ++ ".id ORDER BY sc.id)))"

def ensemble_owner_refusal(+id: String, +owner: String) -> String:
  "SELECT json_object('error','ensemble-owner-conflict','ensemble',id,'existingOwner',owner,'requestedOwner'," ++ q(owner) ++ ",'condition','The Ensemble ID is already registered to another owner.','next','Read ensemble ID and retain its recorded owner. Use another Ensemble ID for the requested owner.') FROM ensembles WHERE id=" ++ q(id) ++ " AND owner<>" ++ q(owner) ++ ";"

def ensemble_sql(+id: String, +owner: String, +coupling: String) -> String:
  "INSERT INTO ensembles(id,owner,coupling) SELECT " ++ q(id) ++ "," ++ q(owner) ++ "," ++ q(coupling) ++ " WHERE " ++ q(coupling) ++ " IN ('loose','tight') ON CONFLICT(id) DO UPDATE SET coupling=excluded.coupling WHERE ensembles.owner=excluded.owner;"
  ++ ensemble_owner_refusal(id,owner)
  ++ "SELECT " ++ ensemble_row("ensembles") ++ " FROM ensembles WHERE id=" ++ q(id) ++ " AND owner=" ++ q(owner) ++ " AND coupling=" ++ q(coupling) ++ ";"

def ensemble_ensure_sql(+id: String, +owner: String) -> String:
  "INSERT INTO ensembles(id,owner,coupling) VALUES (" ++ q(id) ++ "," ++ q(owner) ++ ",'loose') ON CONFLICT(id) DO NOTHING;"
  ++ ensemble_owner_refusal(id,owner)
  ++ "SELECT " ++ ensemble_row("ensembles") ++ " FROM ensembles WHERE id=" ++ q(id) ++ " AND owner=" ++ q(owner) ++ ";"

def ensemble_member_result_sql(+id: String, +owner: String, +session: String, +action: String) -> String:
  +accepted = "EXISTS(SELECT 1 FROM ensembles WHERE id=" ++ q(id) ++ " AND owner=" ++ q(owner) ++ ") AND ((" ++ q(action) ++ "='add' AND EXISTS(SELECT 1 FROM ensemble_members WHERE ensemble=" ++ q(id) ++ " AND session=" ++ q(session) ++ ")) OR (" ++ q(action) ++ "='remove' AND NOT EXISTS(SELECT 1 FROM ensemble_members WHERE ensemble=" ++ q(id) ++ " AND session=" ++ q(session) ++ ")))"
  "SELECT json_object('error','ensemble-member-refused','ensemble'," ++ q(id) ++ ",'owner'," ++ q(owner) ++ ",'existingOwner',(SELECT owner FROM ensembles WHERE id=" ++ q(id) ++ "),'session'," ++ q(session) ++ ",'action'," ++ q(action) ++ ",'condition','Membership requires the recorded Ensemble owner, add or remove, and an existing non-operator Player when adding.','next','Read ensemble ENSEMBLE and session PLAYER; use the recorded owner and add or remove.') WHERE NOT (" ++ accepted ++ ");"
  ++ "SELECT json_object('ensemble'," ++ q(id) ++ ",'owner'," ++ q(owner) ++ ",'session'," ++ q(session) ++ ",'membership'," ++ q(action) ++ ") WHERE " ++ accepted ++ ";"

def ensemble_member_sql(+id: String, +owner: String, +session: String, +action: String) -> String:
  "DELETE FROM ensemble_members WHERE ensemble=" ++ q(id) ++ " AND session=" ++ q(session) ++ " AND " ++ q(action) ++ "='remove' AND EXISTS(SELECT 1 FROM ensembles WHERE id=" ++ q(id) ++ " AND owner=" ++ q(owner) ++ ");"
  ++ "INSERT OR IGNORE INTO ensemble_members(ensemble,session) SELECT " ++ q(id) ++ "," ++ q(session) ++ " WHERE " ++ q(action) ++ "='add' AND EXISTS(SELECT 1 FROM ensembles WHERE id=" ++ q(id) ++ " AND owner=" ++ q(owner) ++ ") AND " ++ assigned_role(q(session)) ++ "<>'operator' AND EXISTS(SELECT 1 FROM sessions WHERE id=" ++ q(session) ++ ");"
  ++ ensemble_member_result_sql(id,owner,session,action)

def section_owner(+ensemble: String, +owner: String) -> String:
  "EXISTS(SELECT 1 FROM ensembles WHERE id=" ++ q(ensemble) ++ " AND owner=" ++ q(owner) ++ ")"

def section_admitted(ensemble: String, owner: String, capability: String) -> String:
  "(" ++ section_owner(ensemble,owner) ++ " AND " ++ q(capability) ++ "<>'')"

def section_refusal(ensemble: String, id: String, owner: String, admitted: String) -> String:
  "SELECT json_object('error','section-refused','ensemble'," ++ q(ensemble) ++ ",'section'," ++ q(id) ++ ",'owner'," ++ q(owner) ++ ",'condition','Use the named Ensemble owner, a nonempty capability, and an existing Ensemble Player for membership.','next','Read ensemble ID and section ENSEMBLE SECTION. Add the Player to that Ensemble before assigning its Section; use add or remove for membership.') WHERE NOT " ++ admitted ++ ";"

def section_sql(+ensemble: String, +id: String, +owner: String, +capability: String) -> String:
  "INSERT INTO sections(ensemble,id,capability) SELECT " ++ q(ensemble) ++ "," ++ q(id) ++ "," ++ q(capability) ++ " WHERE " ++ section_admitted(ensemble,owner,capability) ++ " ON CONFLICT(ensemble,id) DO UPDATE SET capability=excluded.capability;"
  ++ section_refusal(ensemble,id,owner,section_admitted(ensemble,owner,capability))
  ++ "SELECT " ++ section_row("sections") ++ " FROM sections WHERE ensemble=" ++ q(ensemble) ++ " AND id=" ++ q(id) ++ " AND " ++ section_admitted(ensemble,owner,capability) ++ ";"

def section_member_admitted(+ensemble: String, +id: String, owner: String, +player: String, +action: String) -> String:
  "(" ++ section_owner(ensemble,owner) ++ " AND EXISTS(SELECT 1 FROM sections WHERE ensemble=" ++ q(ensemble) ++ " AND id=" ++ q(id) ++ ") AND (" ++ q(action) ++ "='remove' OR (" ++ q(action) ++ "='add' AND " ++ assigned_role(q(player)) ++ "<>'operator' AND EXISTS(SELECT 1 FROM ensemble_members WHERE ensemble=" ++ q(ensemble) ++ " AND session=" ++ q(player) ++ "))))"

def section_member_sql(+ensemble: String, +id: String, +owner: String, +player: String, +action: String) -> String:
  "DELETE FROM section_members WHERE ensemble=" ++ q(ensemble) ++ " AND section=" ++ q(id) ++ " AND session=" ++ q(player) ++ " AND " ++ q(action) ++ "='remove' AND " ++ section_member_admitted(ensemble,id,owner,player,action) ++ ";"
  ++ "INSERT OR IGNORE INTO section_members(ensemble,section,session) SELECT " ++ q(ensemble) ++ "," ++ q(id) ++ "," ++ q(player) ++ " WHERE " ++ q(action) ++ "='add' AND " ++ section_member_admitted(ensemble,id,owner,player,action) ++ ";"
  ++ section_refusal(ensemble,id,owner,section_member_admitted(ensemble,id,owner,player,action))
  ++ "SELECT json_object('ensemble'," ++ q(ensemble) ++ ",'section'," ++ q(id) ++ ",'player'," ++ q(player) ++ ",'membership'," ++ q(action) ++ ") WHERE " ++ section_member_admitted(ensemble,id,owner,player,action) ++ ";"

def players_json(condition: String) -> String:
  "(SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_patch(json_object('id',s.id,'kind'," ++ session_kind("s.id") ++ ",'role'," ++ public_role("s.id") ++ ",'parent',s.parent,'harness',s.harness,'model',s.model,'effort',s.effort,'workspace',s.workspace,'branch',s.branch,'base',s.base,'native',s.native,'observedHarness',s.observed_harness,'observedModel',s.observed_model,'observedEffort',s.observed_effort,'execution',(SELECT json_object('attempt',id,'mode',mode,'phase',phase,'status',status) FROM executions WHERE session=s.id),'lastTurnId',(SELECT t.id FROM turns t WHERE t.worker=s.id ORDER BY rowid DESC LIMIT 1),'lastTurnEvent',(SELECT coalesce(json_extract(t.event,'$.type'),json_extract(t.event,'$.payload_type')) FROM turns t WHERE t.worker=s.id ORDER BY rowid DESC LIMIT 1),'latestReport',(SELECT m.body FROM messages m WHERE m.sender=s.id AND m.kind='report' ORDER BY m.seq DESC LIMIT 1),'latestReportId',(SELECT m.id FROM messages m WHERE m.sender=s.id AND m.kind='report' ORDER BY m.seq DESC LIMIT 1),'pendingCount',(SELECT count(*) FROM messages WHERE recipient=s.id AND receipt IS NULL AND " ++ owed_input_sql("messages") ++ " AND NOT (" ++ stopped_session_sql("s.id") ++ " AND " ++ execution_input_sql("messages.kind") ++ ")),'taskCompletion'," ++ task_state_sql("s.id") ++ ")," ++ session_state_sql("s.id") ++ ") AS item FROM sessions s WHERE " ++ condition ++ " ORDER BY s.id))"

# The per-session orchestra surface, computed once per row. The item JSON is
# the players surface item over sessions s; role carries the raw assigned
# role for the players/operators split, and id carries the session identity
# for ordering. Both role arrays read this one surface through the WITH
# clause in orchestra_sql, so the enlarged session state is assembled once
# instead of once per role array.
def surface_item() -> String:
  "json_patch(json_object('id',s.id,'kind'," ++ session_kind("s.id") ++ ",'role'," ++ public_role("s.id") ++ ",'parent',s.parent,'harness',s.harness,'model',s.model,'effort',s.effort,'workspace',s.workspace,'branch',s.branch,'base',s.base,'native',s.native,'observedHarness',s.observed_harness,'observedModel',s.observed_model,'observedEffort',s.observed_effort,'execution',(SELECT json_object('attempt',id,'mode',mode,'phase',phase,'status',status) FROM executions WHERE session=s.id),'lastTurnId',(SELECT t.id FROM turns t WHERE t.worker=s.id ORDER BY rowid DESC LIMIT 1),'lastTurnEvent',(SELECT coalesce(json_extract(t.event,'$.type'),json_extract(t.event,'$.payload_type')) FROM turns t WHERE t.worker=s.id ORDER BY rowid DESC LIMIT 1),'latestReport',(SELECT m.body FROM messages m WHERE m.sender=s.id AND m.kind='report' ORDER BY m.seq DESC LIMIT 1),'latestReportId',(SELECT m.id FROM messages m WHERE m.sender=s.id AND m.kind='report' ORDER BY m.seq DESC LIMIT 1),'pendingCount',(SELECT count(*) FROM messages WHERE recipient=s.id AND receipt IS NULL AND " ++ owed_input_sql("messages") ++ " AND NOT (" ++ stopped_session_sql("s.id") ++ " AND " ++ execution_input_sql("messages.kind") ++ ")),'taskCompletion'," ++ task_state_sql("s.id") ++ ")," ++ session_state_sql("s.id") ++ ")"

def orchestra_surface() -> String:
  String.concat(["(SELECT ", surface_item(), " AS item,", assigned_role("s.id"), " AS role,s.id AS id FROM sessions s)"])

def orchestra_role_array(condition: String) -> String:
  String.concat(["(SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT item FROM surface WHERE role", condition, " ORDER BY id))"])

def orchestra_sql() -> String:
  String.concat(["WITH surface AS ", orchestra_surface(), " SELECT json_object('players',", orchestra_role_array("<>'operator'"), ",'operators',", orchestra_role_array("='operator'"), ",'ensembles',(SELECT json_group_array(json(item)) FROM (SELECT ", ensemble_row("e"), " AS item FROM ensembles e ORDER BY e.id)));"])

def sql(command: Command) -> String:
  match command:
    case TaskContinue{+session,+id}:
      "SELECT json_object('error','task-continuation-retired','session'," ++ q(session) ++ ",'turn'," ++ q(id) ++ ",'next','The coordinator reads the retained turn report and sends ordinary task or guidance input when more work is owed.');"
    case TurnBoundary{id}:
      "SELECT json_object('reportId',b.report_id,'snapshot',json(b.snapshot),'event',json(t.event),'body',m.body,'recipient',m.recipient,'receipt',m.receipt,'outcome',(SELECT json_object('id',o.id,'invocation',o.invocation,'invocationCause',o.invocation_cause,'invocationQualification',CASE WHEN o.invocation IS NULL OR o.invocation NOT LIKE '%#manifest:%:birth:%' THEN 'unavailable' ELSE 'host-manifest-native-birth' END,'status',o.status,'error',o.error,'incomplete',json(CASE WHEN o.incomplete=1 THEN 'true' ELSE 'false' END),'outputPath',o.output,'stderrPath',o.stderr,'qualification','latest-recorded-physical-outcome') FROM turn_outcomes o WHERE o.report_id=b.report_id ORDER BY o.id DESC LIMIT 1),'outcomes',json(coalesce((SELECT json_group_array(json_object('id',o.id,'invocation',o.invocation,'invocationCause',o.invocation_cause,'invocationQualification',CASE WHEN o.invocation IS NULL OR o.invocation NOT LIKE '%#manifest:%:birth:%' THEN 'unavailable' ELSE 'host-manifest-native-birth' END,'status',o.status,'error',o.error,'incomplete',json(CASE WHEN o.incomplete=1 THEN 'true' ELSE 'false' END),'outputPath',o.output,'stderrPath',o.stderr)) FROM (SELECT id,invocation,invocation_cause,status,error,incomplete,output,stderr FROM turn_outcomes WHERE report_id=b.report_id ORDER BY id) o),'[]')),'episodeObservation',(SELECT json_object('originalInvocation',l.invocation,'originalCause',l.invocation_cause,'laterInvocation',l.later_invocation,'laterCause',l.later_cause) FROM turn_episode_links l WHERE l.report_id=b.report_id),'notificationAttempts',json(coalesce((SELECT json_group_array(json_object('id',a.id,'recipient',a.recipient,'stage',a.stage,'code',a.code,'cause',a.cause,'route',nullif(a.route,''),'logPath',nullif(a.log,''),'hostResult',nullif(a.host_result,''))) FROM (SELECT id,recipient,stage,code,cause,route,log,host_result FROM turn_notification_attempts WHERE report_id=b.report_id ORDER BY id) a),'[]'))) FROM turn_boundaries b JOIN turns t ON t.id=b.report_id JOIN messages m ON m.id=t.id WHERE b.report_id=" ++ q(id) ++ ";"
    case NotifyTurn{id}: ""
    case Observe{id,player,event,sealed}: observe_sql(id,player,event,sealed)
    case Attach{+id, harness, native, endpoint}:
      "INSERT INTO sessions(id,harness,native,endpoint) VALUES(" ++ q(id) ++ "," ++ q(harness) ++ "," ++ q(native) ++ "," ++ q(endpoint) ++ ") ON CONFLICT(id) DO UPDATE SET harness=excluded.harness,native=excluded.native,endpoint=excluded.endpoint WHERE sessions.parent IS NULL;"
      ++ "SELECT json_object('error','attach-parent-conflict','session',id,'parent',parent,'condition','The session is already registered with a parent.','next','Read session ID and use connect or receiver to update its native endpoint.') FROM sessions WHERE id=" ++ q(id) ++ " AND parent IS NOT NULL;"
      ++ session_result_where("id=" ++ q(id) ++ " AND parent IS NULL")
    case Player{+id, parent, harness, model, effort, workspace, branch, base}:
      player_sql(id,parent,harness,model,effort,workspace,branch,base)
    case Connect{+id,native,endpoint}:
      connect_sql(id,native,endpoint)
    case Bind{+id, native, harness, model, effort}:
      "UPDATE sessions SET native=" ++ q(native) ++ ",observed_harness=" ++ q(harness) ++ ",observed_model=" ++ q(model) ++ ",observed_effort=" ++ q(effort) ++ " WHERE id=" ++ q(id) ++ ";" ++ session_result(id)
    case Role{session,role}: role_sql(session,role)
    case RoleRead{session}: role_result(session)
    case Ensemble{id,owner,coupling}: ensemble_sql(id,owner,coupling)
    case EnsembleEnsure{id,owner}: ensemble_ensure_sql(id,owner)
    case EnsembleRead{id}:
      "SELECT " ++ ensemble_row("ensembles") ++ " FROM ensembles WHERE id=" ++ q(id) ++ ";"
    case EnsembleMember{id,owner,session,action}: ensemble_member_sql(id,owner,session,action)
    case Message{+id, sender, +recipient, +kind, body}:
      message_sql(id,sender,recipient,kind,body)
    case Report{+id, +sender, +body}:
      parent_message_sql(id,sender,"report",body)
    case Ask{+id, +player, +body}:
      parent_message_sql(id,player,"question",body)
    case Ack{+id, +recipient, receipt}:
      "UPDATE messages SET receipt=coalesce(receipt," ++ q(receipt) ++ ") WHERE id=" ++ q(id) ++ " AND recipient=" ++ q(recipient) ++ " AND " ++ owed_input_sql("messages") ++ ";DELETE FROM wake_claims WHERE session=" ++ q(recipient) ++ " AND NOT EXISTS(SELECT 1 FROM messages WHERE recipient=" ++ q(recipient) ++ " AND receipt IS NULL AND " ++ owed_input_sql("messages") ++ ");SELECT CASE WHEN NOT " ++ owed_input_sql("messages") ++ " THEN json_object('error','turn-boundary-conflict','reportId',id,'condition','missing-recipient') ELSE json_object('id',id,'receipt',receipt) END FROM messages WHERE id=" ++ q(id) ++ " AND recipient=" ++ q(recipient) ++ ";"
    case Session{id}: session_result(id)
    case Delivery{id}:
      "SELECT " ++ delivery_row() ++ " FROM messages m JOIN sessions s ON s.id=m.recipient WHERE m.id=" ++ q(id) ++ ";"
    case InputDetail{id}:
      "SELECT " ++ input_detail_row() ++ " FROM messages m JOIN sessions s ON s.id=m.recipient WHERE m.id=" ++ q(id) ++ ";"
    case QueueAttempt{id}:
      "SELECT " ++ queue_attempt_row(queue_attempt_claim(),queue_attempt_selected_route()) ++ " FROM messages m JOIN sessions s ON s.id=m.recipient LEFT JOIN codex_inbox_wakes w ON w.session=m.recipient LEFT JOIN messages src ON w.token IS NOT NULL AND lower(hex(src.id))=substr(w.token,1,instr(w.token,':')-1) WHERE m.id=" ++ q(id) ++ ";"
    case QueueTransfer{id,token}: queue_transfer_sql(id,token)
    case QueueAttemptAbsent{id}:
      "SELECT " ++ queue_attempt_absent_row() ++ " FROM messages m JOIN sessions s ON s.id=m.recipient WHERE m.id=" ++ q(id) ++ ";"
    case Pending{}:
      "SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT " ++ delivery_row() ++ " AS item FROM messages m JOIN sessions s ON s.id=m.recipient WHERE m.receipt IS NULL AND " ++ owed_input_sql("m") ++ " ORDER BY m.seq);"
    case PendingIndex{}: message_index_sql("messages m JOIN sessions s ON s.id=m.recipient","1","m.receipt IS NULL AND " ++ owed_input_sql("m"))
    case Inbox{id}:
      "SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_patch(json_object('id',id,'sender',sender,'recipient',recipient,'kind',kind,'body',body)," ++ input_state_sql("messages") ++ ") AS item FROM messages WHERE recipient=" ++ q(id) ++ " AND receipt IS NULL AND " ++ owed_input_sql("messages") ++ " ORDER BY seq);"
    case InboxIndex{id}: message_index_sql("messages m","m.recipient=" ++ q(id),"m.receipt IS NULL AND " ++ owed_input_sql("m"))
    case Outbox{id}:
      "SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_patch(" ++ delivery_row() ++ ",json_object('detailRead',json_array('delivery',m.id))) AS item FROM messages m JOIN sessions s ON s.id=m.recipient WHERE m.sender=" ++ q(id) ++ " ORDER BY m.seq);"
    case MessageIndex{inbox,condition,state}:
      message_index_sql(Bool.pick(String,inbox,"messages m","messages m JOIN sessions s ON s.id=m.recipient"),condition,state)
    case Status{}:
      "SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_patch(json_object('id',id,'parent',parent,'harness',harness,'model',model,'effort',effort,'native',native,'observedHarness',observed_harness,'observedModel',observed_model,'observedEffort',observed_effort,'endpoint',endpoint,'endpointArgv'," ++ endpoint_argv("endpoint") ++ ",'workspace',workspace,'branch',branch,'base',base,'kind'," ++ session_kind("sessions.id") ++ ",'role'," ++ public_role("sessions.id") ++ ",'pending',(SELECT count(*) FROM messages WHERE recipient=sessions.id AND receipt IS NULL AND " ++ owed_input_sql("messages") ++ " AND NOT (" ++ stopped_session_sql("sessions.id") ++ " AND " ++ execution_input_sql("messages.kind") ++ ")),'taskCompletion'," ++ task_state_sql("sessions.id") ++ ")," ++ session_state_sql("sessions.id") ++ ") AS item FROM sessions ORDER BY id);"
    case Players{}: "SELECT " ++ players_json(assigned_role("s.id") ++ "<>'operator'") ++ ";"
    case LegacySubordinates{}:
      "SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_patch(json_object('id',s.id,'parent',s.parent,'harness',s.harness,'model',s.model,'effort',s.effort,'workspace',s.workspace,'branch',s.branch,'base',s.base,'native',s.native,'lastTurnId',(SELECT t.id FROM turns t WHERE t.worker=s.id ORDER BY rowid DESC LIMIT 1),'lastTurnEvent',(SELECT coalesce(json_extract(t.event,'$.type'),json_extract(t.event,'$.payload_type')) FROM turns t WHERE t.worker=s.id ORDER BY rowid DESC LIMIT 1),'latestReport',(SELECT m.body FROM messages m WHERE m.sender=s.id AND m.kind='report' ORDER BY m.seq DESC LIMIT 1),'latestReportId',(SELECT m.id FROM messages m WHERE m.sender=s.id AND m.kind='report' ORDER BY m.seq DESC LIMIT 1),'pendingCount',(SELECT count(*) FROM messages WHERE recipient=s.id AND receipt IS NULL AND " ++ owed_input_sql("messages") ++ " AND NOT (" ++ stopped_session_sql("s.id") ++ " AND " ++ execution_input_sql("messages.kind") ++ ")),'taskCompletion'," ++ task_state_sql("s.id") ++ ")," ++ session_state_sql("s.id") ++ ") AS item FROM sessions s WHERE s.parent IS NOT NULL ORDER BY s.id);"
    case PlayerRead{id}: session_result_where("id=" ++ q(id) ++ " AND " ++ assigned_role("sessions.id") ++ "<>'operator'")
    case Section{ensemble,id,owner,capability}: section_sql(ensemble,id,owner,capability)
    case SectionRead{ensemble,id}: "SELECT " ++ section_row("sections") ++ " FROM sections WHERE ensemble=" ++ q(ensemble) ++ " AND id=" ++ q(id) ++ ";"
    case SectionMember{ensemble,id,owner,player,action}: section_member_sql(ensemble,id,owner,player,action)
    case Orchestra{}: orchestra_sql()
    case Turns{id}:
      "SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_object('id',t.id,'player',t.worker,'eventType',coalesce(json_extract(t.event,'$.type'),json_extract(t.event,'$.payload_type')),'reportBody',m.body,'receipt',m.receipt) AS item FROM turns t JOIN messages m ON m.id=t.id WHERE t.worker=" ++ q(id) ++ " ORDER BY m.seq);"
    case Project{path}: ""
    case ProjectSessions{path}: ""
    case Resume{session,lift_stop}: ""
    case ObserveFile{id,player,path}: ""
    case ReportFile{id,sender,path}: ""
    case MessageFile{id,sender,recipient,kind,path}: ""
    case MessageBatch{sender,input}: ""
    case MessageBatchFile{sender,path}: ""
    case DeliveryBatch{input}: ""
    case DeliveryBatchFile{path}: ""
    case AskFile{id,player,path}: ""
    case NativeReply{parent,id,response}: ""
    case NativeReplyFile{parent,id,path}: ""
    case Stop{session,id,reason}: ""
    case ForceStop{session,id}: ""
    case RunTurn{player,id,cmd,model,effort,cwd,task,log,session}: ""
    case Receive{session,cmd,model,effort,cwd,log,message}: ""
    case RecoverObserver{session,observer}: ""
    case Start{session,harness,cmd,model,effort,cwd,log,id,task}: ""
    case Receiver{session,cmd,log,cwd}: ""
    case Configure{id,harness,model,effort,cmd,log,expected_harness,expected_model,expected_effort}: ""
    case DispatchFile{id,sender,recipient,kind,path}: ""
    case DispatchTurn{player,id,cmd,log,task}: ""
    case StatusPretty{}: ""
    case Pretty{read}: ""
    case Land{player,repo,target}: ""
    case LandAt{player,repo,target,commit}: ""
    case LandCheckedAt{player,repo,target,check,files,commit}: ""
    case LandChecked{player,repo,target,check,files}: ""
    case Push{repo,branch,remote}: ""
    case RemoteTip{repo,branch,remote}: ""
    case ObservedUsage{session}: ""
    case Models{session}: ""
    case Logs{session,level}: ""
    case LogsStorage{}: ""
    case LogsClean{session}: ""
    case Recruit{id,parent,harness,model,effort,repo,branch,path,base}: ""
    case Join{id,parent,harness,model,effort,path}: ""
    case Worktree{id}: ""
    case KnowledgeRecord{id,author,claim,evidence,limits}: ""
    case KnowledgeRecordTyped{id,author,kind,claim,evidence,limits}: ""
    case KnowledgeRecordLinked{id,author,kind,claim,evidence,limits,links}: ""
    case KnowledgeSearch{reader,scope,subject,query}: ""
    case KnowledgeTraverse{reader,scope,subject,reference,direction,relation,recursive}: ""
    case KnowledgeRelate{id,author,source,relation,target}: ""
    case KnowledgeRecordV1{json}: ""
    case KnowledgeRelateV1{json}: ""
    case KnowledgeRequestEvaluation{record_id,destination_kind,destination,requester}: ""
    case KnowledgeDecideEvaluation{request_id,decider,decision,rationale}: ""
    case KnowledgeRead{reader}: ""
    case KnowledgeReadScope{reader,scope,subject}: ""
    case KnowledgeRelations{reader,scope,subject}: ""
    case KnowledgeIndex{reader}: ""
    case KnowledgeDetail{reader,id}: ""
    case KnowledgeScopeIndex{reader,scope,subject}: ""
    case KnowledgeScopeDetail{reader,scope,subject,id}: ""
    case KnowledgePromote{id,promoter,source,destination,finding}: ""
    case KnowledgePromoteScoped{id,promoter,source_kind,source,destination_kind,destination,finding}: ""
    case View{subject,reader,port}: ""
    case UiSubscribe{after_cursor,generation}: ""
    case ContextEngines{session}: ""
    case ContextInstall{module_id,source}: ""
    case ContextQueryFile{owner,query,path}: ""
    case ContextResult{query}: ""
    case Serve{}: ""
    case OwnerStatus{}: ""
    case Help{}: ""
    case Invalid{}: ""

def parse_verb_only(+verb: String) -> Command:
  match verb:
    case "context-engines": ContextEngines{""}
    case "logs-storage": LogsStorage{}
    case "help": Help{}
    case "--help": Help{}
    case "status": Status{}
    case "workers": LegacySubordinates{}
    case "players": Players{}
    case "orchestra": Orchestra{}
    case "pending": Pending{}
    case "serve": Serve{}
    case "owner-status": OwnerStatus{}
    case _: Invalid{}

def parse_verb_id(+verb: String, +id: String) -> Command:
  match verb:
    case "context-engines": ContextEngines{id}
    case "context-result": ContextResult{id}
    case "logs": Logs{id,""}
    case "logs-clean": LogsClean{id}
    case "players": match id:
      case "--pretty": Pretty{Players{}}
      case _: Invalid{}
    case "orchestra": match id:
      case "--pretty": Pretty{Orchestra{}}
      case _: Invalid{}
    case "pending": match id:
      case "--pretty": Pretty{Pending{}}
      case "--index": PendingIndex{}
      case _: Invalid{}
    case "status": match id:
      case "--pretty": StatusPretty{}
      case _: Invalid{}
    case "player": PlayerRead{id}
    case "role": RoleRead{id}
    case "ensemble": EnsembleRead{id}
    case "inbox": Inbox{id}
    case "outbox": Outbox{id}
    case "session": Session{id}
    case "delivery": Delivery{id}
    case "input": InputDetail{id}
    case "queue-attempt": QueueAttempt{id}
    case "delivery-batch": DeliveryBatch{id}
    case "delivery-batch-file": DeliveryBatchFile{id}
    case "worktree": Worktree{id}
    case "turns": Turns{id}
    case "turn-boundary": TurnBoundary{id}
    case "notify-turn": NotifyTurn{id}
    case "record-v1": KnowledgeRecordV1{id}
    case "relate-v1": KnowledgeRelateV1{id}
    case "project": Project{id}
    case "project-sessions": ProjectSessions{id}
    case "resume": Resume{id,False{}}
    case "knowledge": KnowledgeRead{id}
    case "knowledge-relations": KnowledgeRelations{id,"worker",id}
    case "observed-usage": ObservedUsage{id}
    case "models": Models{id}
    case "view": View{id,id,"7682"}
    case _: Invalid{}

def parse_verb_session_id(+verb: String, +session: String, +id: String) -> Command:
  match verb:
    case "message-batch": MessageBatch{session,id}
    case "message-batch-file": MessageBatchFile{session,id}
    case "context-install": ContextInstall{session,id}
    case "pending": Bool.pick(Command,Bool.or(Bool.and(String.eq(session,"--index"),String.eq(id,"--pretty")),Bool.and(String.eq(session,"--pretty"),String.eq(id,"--index"))),Pretty{PendingIndex{}},Invalid{})
    case "resume": match id:
      case "--lift-stop": Resume{session,True{}}
      case _: Invalid{}
    case "ui-subscribe": UiSubscribe{session,id}
    case "logs": Logs{session,id}
    case "player": match id:
      case "--pretty": Pretty{PlayerRead{session}}
      case _: Invalid{}
    case "session": match id:
      case "--pretty": Pretty{Session{session}}
      case _: Invalid{}
    case "inbox": match id:
      case "--pretty": Pretty{Inbox{session}}
      case "--index": InboxIndex{session}
      case _: Invalid{}
    case "outbox": match id:
      case "--pretty": Pretty{Outbox{session}}
      case _: Invalid{}
    case "delivery": match id:
      case "--pretty": Pretty{Delivery{session}}
      case _: Invalid{}
    case "input": match id:
      case "--pretty": Pretty{InputDetail{session}}
      case _: Invalid{}
    case "queue-attempt": match id:
      case "--pretty": Pretty{QueueAttempt{session}}
      case _: Invalid{}
    case "queue-transfer": QueueTransfer{session,id}
    case "turns": match id:
      case "--pretty": Pretty{Turns{session}}
      case _: Invalid{}
    case "knowledge": match id:
      case "--pretty": Pretty{KnowledgeRead{session}}
      case "--index": KnowledgeIndex{session}
      case _: Invalid{}
    case "knowledge-relations": match id:
      case "--pretty": Pretty{KnowledgeRelations{session,"worker",session}}
      case _: Invalid{}
    case "worktree": match id:
      case "--pretty": Pretty{Worktree{session}}
      case _: Invalid{}
    case "section": SectionRead{session,id}
    case "role": Role{session,id}
    case "ensemble": EnsembleEnsure{session,id}
    case "force-stop": ForceStop{session,id}
    case "recover-observer": RecoverObserver{session,id}
    case "continue-task": TaskContinue{session,id}
    case "view": View{session,id,"7682"}
    case _: Invalid{}

def parse_verb_three_args(+verb: String, +id: String, +one: String, +two: String) -> Command:
  match verb:
    case "inbox": Bool.pick(Command,Bool.or(Bool.and(String.eq(one,"--index"),String.eq(two,"--pretty")),Bool.and(String.eq(one,"--pretty"),String.eq(two,"--index"))),Pretty{InboxIndex{id}},Invalid{})
    case "knowledge":
      Bool.pick(Command,String.eq(one,"--id"),KnowledgeDetail{id,two},
        Bool.pick(Command,Bool.or(Bool.and(String.eq(one,"--index"),String.eq(two,"--pretty")),Bool.and(String.eq(one,"--pretty"),String.eq(two,"--index"))),Pretty{KnowledgeIndex{id}},Invalid{}))
    case "knowledge-scope": KnowledgeReadScope{id,one,two}
    case "knowledge-relations": KnowledgeRelations{id,one,two}
    case "context-query-file": ContextQueryFile{id,one,two}
    case "receiver": Receiver{id,one,two,""}
    case "ensemble": Ensemble{id,one,two}
    case "native-reply": NativeReply{id,one,two}
    case "native-reply-file": NativeReplyFile{id,one,two}
    case "stop": Stop{id,one,two}
    case "report": Report{id,one,two}
    case "report-file": ReportFile{id,one,two}
    case "ack": Ack{id,one,two}
    case "observe-file": ObserveFile{id,one,two}
    case "connect": Connect{id,one,two}
    case "land": Land{id,one,two}
    case "push": Push{id,one,two}
    case "ask": Ask{id,one,two}
    case "ask-file": AskFile{id,one,two}
    case "remote-tip": RemoteTip{id,one,two}
    case "view": View{id,one,two}
    case _: Invalid{}

def parse_verb_four_args(+verb: String, +id: String, +one: String, +two: String, +three: String) -> Command:
  match verb:
    case "request-evaluation": KnowledgeRequestEvaluation{id,one,two,three}
    case "decide-evaluation": KnowledgeDecideEvaluation{id,one,two,three}
    case "knowledge-search": KnowledgeSearch{id,one,two,three}
    case "knowledge":
      Bool.pick(Command,Bool.and(String.eq(one,"--id"),String.eq(three,"--pretty")),Pretty{KnowledgeDetail{id,two}},
        Bool.pick(Command,Bool.and(String.eq(one,"--pretty"),String.eq(two,"--id")),Pretty{KnowledgeDetail{id,three}},Invalid{}))
    case "knowledge-scope":
      Bool.pick(Command,String.eq(three,"--index"),KnowledgeScopeIndex{id,one,two},
        Bool.pick(Command,String.eq(three,"--pretty"),Pretty{KnowledgeReadScope{id,one,two}},Invalid{}))
    case "knowledge-relations":
      Bool.pick(Command,String.eq(three,"--pretty"),Pretty{KnowledgeRelations{id,one,two}},Invalid{})
    case "receiver": Receiver{id,one,two,three}
    case "section": Section{id,one,two,three}
    case "ensemble-member": EnsembleMember{id,one,two,three}
    case "attach": Attach{id,one,two,three}
    case _: Invalid{}

def parse_verb_five_args(+verb: String, +id: String, +one: String, +two: String, +three: String, +four: String) -> Command:
  match verb:
    case "knowledge-search":
      Bool.pick(Command,String.eq(four,"--pretty"),Pretty{KnowledgeSearch{id,one,two,three}},Invalid{})
    case "knowledge-scope":
      Bool.pick(Command,String.eq(three,"--id"),KnowledgeScopeDetail{id,one,two,four},
        Bool.pick(Command,Bool.or(Bool.and(String.eq(three,"--index"),String.eq(four,"--pretty")),Bool.and(String.eq(three,"--pretty"),String.eq(four,"--index"))),Pretty{KnowledgeScopeIndex{id,one,two}},Invalid{}))
    case "dispatch-turn": DispatchTurn{id,one,two,three,four}
    case "dispatch-file": DispatchFile{id,one,two,three,four}
    case "section-member": SectionMember{id,one,two,three,four}
    case "land-checked": LandChecked{id,one,two,three,four}
    case "bind": Bind{id,one,two,three,four}
    case "message": Message{id,one,two,three,four}
    case "message-file": MessageFile{id,one,two,three,four}
    case "record": KnowledgeRecord{id,one,two,three,four}
    case "relate": KnowledgeRelate{id,one,two,three,four}
    case "promote": KnowledgePromote{id,one,two,three,four}
    case _: Invalid{}

def parse_receive(+verb: String, +session: String, +cmd: String, +model: String, +effort: String, +cwd: String, +log: String, +message: String) -> Command:
  match verb:
    case "receive": Receive{session,cmd,model,effort,cwd,log,message}
    case "promote-scoped": KnowledgePromoteScoped{session,cmd,model,effort,cwd,log,message}
    case _: Invalid{}

def parse_verb_nine_args(+verb: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +session: String) -> Command:
  match verb:
    case "configure": Configure{player,id,cmd,model,effort,cwd,task,log,session}
    case "start": Start{player,id,cmd,model,effort,cwd,task,log,session}
    case "turn": RunTurn{player,id,cmd,model,effort,cwd,task,log,session}
    case "recruit": Recruit{player,id,cmd,model,effort,cwd,task,log,session}
    case _: Invalid{}

def parse_basic_seven(+verb: String, +one: String, +two: String, +three: String, +four: String, +five: String, +six: String) -> Command:
  match verb:
    case "knowledge-scope":
      Bool.pick(Command,Bool.and(String.eq(four,"--id"),String.eq(six,"--pretty")),
        Pretty{KnowledgeScopeDetail{one,two,three,five}},
        Bool.pick(Command,Bool.and(String.eq(four,"--pretty"),String.eq(five,"--id")),
          Pretty{KnowledgeScopeDetail{one,two,three,six}},Invalid{}))
    case "record-typed": KnowledgeRecordTyped{one,two,three,four,five,six}
    case "join": Join{one,two,three,four,five,six}
    case _: Invalid{}

def parse_basic_eight(+verb: String, +one: String, +two: String, +three: String, +four: String, +five: String, +six: String, +seven: String) -> Command:
  match verb:
    case "record-linked": KnowledgeRecordLinked{one,two,three,four,five,six,seven}
    case "knowledge-traverse": KnowledgeTraverse{one,two,three,four,five,six,String.eq(seven,"recursive")}
    case "land-checked": Bool.pick(Command,String.eq(six,"--commit"),LandCheckedAt{one,two,three,four,five,seven},Invalid{})
    case other: parse_receive(other,one,two,three,four,five,six,seven)

def parse_basic_nine(+verb: String, +one: String, +two: String, +three: String, +four: String, +five: String, +six: String, +seven: String, +eight: String) -> Command:
  match verb:
    case "knowledge-traverse": Bool.pick(Command,String.eq(eight,"--pretty"),Pretty{KnowledgeTraverse{one,two,three,four,five,six,String.eq(seven,"recursive")}},Invalid{})
    case _: Invalid{}

def parse_basic_9(+verb: String, +one: String, +two: String, +three: String, +four: String, +five: String, +six: String, +seven: String, +eight: String, +nine: String, args: List<String>) -> Command:
  match args:
    case Nil{}: parse_verb_nine_args(verb,one,two,three,four,five,six,seven,eight,nine)
    case _: Invalid{}

def parse_basic_8(+verb: String, +one: String, +two: String, +three: String, +four: String, +five: String, +six: String, +seven: String, +eight: String, args: List<String>) -> Command:
  match args:
    case Nil{}: parse_basic_nine(verb,one,two,three,four,five,six,seven,eight)
    case +nine <> rest: parse_basic_9(verb,one,two,three,four,five,six,seven,eight,nine,rest)

def parse_basic_7(+verb: String, +one: String, +two: String, +three: String, +four: String, +five: String, +six: String, +seven: String, args: List<String>) -> Command:
  match args:
    case Nil{}: parse_basic_eight(verb,one,two,three,four,five,six,seven)
    case +eight <> rest: parse_basic_8(verb,one,two,three,four,five,six,seven,eight,rest)

def parse_basic_6(+verb: String, +one: String, +two: String, +three: String, +four: String, +five: String, +six: String, args: List<String>) -> Command:
  match args:
    case Nil{}: parse_basic_seven(verb,one,two,three,four,five,six)
    case +seven <> rest: parse_basic_7(verb,one,two,three,four,five,six,seven,rest)

def parse_basic_5(+verb: String, +one: String, +two: String, +three: String, +four: String, +five: String, args: List<String>) -> Command:
  match args:
    case Nil{}: Bool.pick(Command,Bool.and(String.eq(verb,"land"),String.eq(four,"--commit")),LandAt{one,two,three,five},parse_verb_five_args(verb,one,two,three,four,five))
    case +six <> rest: parse_basic_6(verb,one,two,three,four,five,six,rest)

def parse_basic_4(+verb: String, +one: String, +two: String, +three: String, +four: String, args: List<String>) -> Command:
  match args:
    case Nil{}: parse_verb_four_args(verb,one,two,three,four)
    case +five <> rest: parse_basic_5(verb,one,two,three,four,five,rest)

def parse_basic_3(+verb: String, +one: String, +two: String, +three: String, args: List<String>) -> Command:
  match args:
    case Nil{}: parse_verb_three_args(verb,one,two,three)
    case +four <> rest: parse_basic_4(verb,one,two,three,four,rest)

def parse_basic_2(+verb: String, +one: String, +two: String, args: List<String>) -> Command:
  match args:
    case Nil{}: parse_verb_session_id(verb,one,two)
    case +three <> rest: parse_basic_3(verb,one,two,three,rest)

def parse_basic_1(+verb: String, +one: String, args: List<String>) -> Command:
  match args:
    case Nil{}: parse_verb_id(verb,one)
    case +two <> rest: parse_basic_2(verb,one,two,rest)

def parse_basic_0(+verb: String, args: List<String>) -> Command:
  match args:
    case Nil{}: parse_verb_only(verb)
    case +one <> rest: parse_basic_1(verb,one,rest)

def parse_basic(args: List<String>) -> Command:
  match args:
    case Nil{}: Invalid{}
    case +verb <> rest: parse_basic_0(verb,rest)

def index_digits(value: String) -> Bool:
  match value:
    case SNil{}: True{}
    case SCon{head,tail}:
      +code = Char.to_u32(head)
      Bool.and(Bool.and(U32.is_lt(47,code),U32.is_lt(code,58)),index_digits(tail))

def index_integer(value: String) -> Bool:
  match value:
    case SNil{}: False{}
    case SCon{+head,+tail}:
      Bool.pick(Bool,Bool.or(Char.is_eq(head,Char.from_u32(43)),Char.is_eq(head,Char.from_u32(45))),
        Bool.and(Bool.not(String.is_empty(tail)),index_digits(tail)),index_digits(SCon{head,tail}))

def index_finish(base: Command, inbox: Bool, condition: String, state: String, +index: Bool, pretty: Bool, filtered: Bool) -> Command:
  +selected = Bool.pick(Command,index,MessageIndex{inbox,condition,state},base)
  Bool.pick(Command,Bool.and(Bool.not(index),filtered),Invalid{},Bool.pick(Command,pretty,Pretty{selected},selected))

def index_sequence_condition(condition: String, +value: String, after: Bool) -> String:
  Bool.pick(String,index_integer(value),
    condition ++ Bool.pick(String,after," AND m.seq>CAST("," AND m.seq<=CAST(") ++ q(value) ++ " AS INTEGER)","")

type IndexOption is Data:
  IndexSelect{}
  IndexPretty{}
  IndexSender{}
  IndexRecipient{}
  IndexKind{}
  IndexState{}
  IndexAfter{}
  IndexThrough{}
  IndexUnknown{}

type IndexVerb is Data:
  PendingVerb{}
  InboxVerb{}
  BasicVerb{}

def index_option_kind(+option: String) -> IndexOption:
  Bool.pick(IndexOption,String.eq(option,"--index"),IndexSelect{},
    Bool.pick(IndexOption,String.eq(option,"--pretty"),IndexPretty{},
      Bool.pick(IndexOption,String.eq(option,"--sender"),IndexSender{},
        Bool.pick(IndexOption,String.eq(option,"--recipient"),IndexRecipient{},
          Bool.pick(IndexOption,String.eq(option,"--kind"),IndexKind{},
            Bool.pick(IndexOption,String.eq(option,"--state"),IndexState{},
              Bool.pick(IndexOption,String.eq(option,"--after-seq"),IndexAfter{},
                Bool.pick(IndexOption,String.eq(option,"--through-seq"),IndexThrough{},IndexUnknown{}))))))))

def index_state_condition(+value: String) -> String:
  Bool.pick(String,String.eq(value,"pending"),"m.receipt IS NULL AND " ++ owed_input_sql("m"),
    Bool.pick(String,String.eq(value,"acknowledged"),"m.receipt IS NOT NULL",
      Bool.pick(String,String.eq(value,"all"),"1","")))

def index_value(option: IndexOption, value: String, args: List<String>, +base: Command, +inbox: Bool, +condition: String, +state: String, +index: Bool, +pretty: Bool, +filtered: Bool) -> Command:
  match option:
    case IndexSender{}:
      index_options(args,base,inbox,condition ++ " AND m.sender=" ++ q(value),state,index,pretty,True{})
    case IndexRecipient{}:
      index_options(args,base,inbox,condition ++ " AND m.recipient=" ++ q(value),state,index,pretty,True{})
    case IndexKind{}:
      index_options(args,base,inbox,condition ++ " AND m.kind=" ++ q(value),state,index,pretty,True{})
    case IndexState{}:
      +next_state = index_state_condition(value)
      Bool.pick(Command,Bool.not(String.is_empty(next_state)),index_options(args,base,inbox,condition,next_state,index,pretty,True{}),Invalid{})
    case IndexAfter{}:
      +next_condition = index_sequence_condition(condition,value,True{})
      Bool.pick(Command,Bool.not(String.is_empty(next_condition)),index_options(args,base,inbox,next_condition,state,index,pretty,True{}),Invalid{})
    case IndexThrough{}:
      +next_condition = index_sequence_condition(condition,value,False{})
      Bool.pick(Command,Bool.not(String.is_empty(next_condition)),index_options(args,base,inbox,next_condition,state,index,pretty,True{}),Invalid{})
    case other: Invalid{}

# Option values are consumed literally, including values that name another option.
def index_value_args(option: IndexOption, args: List<String>, +base: Command, +inbox: Bool, +condition: String, +state: String, +index: Bool, +pretty: Bool, +filtered: Bool) -> Command:
  match args:
    case Nil{}: Invalid{}
    case value <> rest: index_value(option,value,rest,base,inbox,condition,state,index,pretty,filtered)

def index_option(option: IndexOption, args: List<String>, +base: Command, +inbox: Bool, +condition: String, +state: String, +index: Bool, +pretty: Bool, +filtered: Bool) -> Command:
  match option:
    case IndexSelect{}: index_options(args,base,inbox,condition,state,True{},pretty,filtered)
    case IndexPretty{}: index_options(args,base,inbox,condition,state,index,True{},filtered)
    case IndexUnknown{}: Invalid{}
    case other: index_value_args(other,args,base,inbox,condition,state,index,pretty,filtered)

def index_options(args: List<String>, +base: Command, +inbox: Bool, +condition: String, +state: String, +index: Bool, +pretty: Bool, +filtered: Bool) -> Command:
  match args:
    case Nil{}: index_finish(base,inbox,condition,state,index,pretty,filtered)
    case +option <> rest: index_option(index_option_kind(option),rest,base,inbox,condition,state,index,pretty,filtered)

def index_verb(+verb: String) -> IndexVerb:
  Bool.pick(IndexVerb,String.eq(verb,"pending"),PendingVerb{},
    Bool.pick(IndexVerb,String.eq(verb,"inbox"),InboxVerb{},BasicVerb{}))

def parse_index_verb(kind: IndexVerb, verb: String, args: List<String>) -> Command:
  match kind:
    case PendingVerb{}:
      index_options(args,Pending{},False{},"1","m.receipt IS NULL AND " ++ owed_input_sql("m"),False{},False{},False{})
    case InboxVerb{}:
      match args:
        case Nil{}: parse_basic(Con{verb,Nil{}})
        case +id <> rest: index_options(rest,Inbox{id},True{},"m.recipient=" ++ q(id),"m.receipt IS NULL AND " ++ owed_input_sql("m"),False{},False{},False{})
    case BasicVerb{}: parse_basic(Con{verb,args})

def parse(args: List<String>) -> Command:
  match args:
    case Nil{}: parse_basic(Nil{})
    case +verb <> rest: parse_index_verb(index_verb(verb),verb,rest)

law help_word_selects_the_help_command:
  {parse(["help"]) == Help{} : Command}

def help_word_selects_the_help_command():
  {==}

law help_flag_selects_the_help_command:
  {parse(["--help"]) == Help{} : Command}

def help_flag_selects_the_help_command():
  {==}

law context_engines_has_a_single_command_word:
  {parse(["context-engines"]) == ContextEngines{""} : Command}

def context_engines_has_a_single_command_word():
  {==}

law context_query_file_binds_owner_query_and_path:
  for +owner: String
  for +query: String
  for +path: String
  {parse(["context-query-file",owner,query,path]) == ContextQueryFile{owner,query,path} : Command}

def context_query_file_binds_owner_query_and_path(owner,query,path):
  {==}

law queue_attempt_selects_an_exact_message_read:
  for +id: String
  {parse(["queue-attempt",id]) == QueueAttempt{id} : Command}

def queue_attempt_selects_an_exact_message_read(id):
  {==}

law queue_transfer_binds_the_selected_message_and_token:
  for +id: String
  for +token: String
  {parse(["queue-transfer",id,token]) == QueueTransfer{id,token} : Command}

def queue_transfer_binds_the_selected_message_and_token(id,token):
  {==}

law context_result_selects_the_retained_query:
  for +query: String
  {parse(["context-result",query]) == ContextResult{query} : Command}

def context_result_selects_the_retained_query(query):
  {==}

law context_query_rejects_surplus_arguments:
  for +owner: String
  for +query: String
  for +path: String
  {parse(["context-query-file",owner,query,path,"extra"]) == Invalid{} : Command}

def context_query_rejects_surplus_arguments(owner,query,path):
  {==}

law message_parser_preserves_the_complete_body:
  for id: String
  for sender: String
  for recipient: String
  for kind: String
  for body: String
  {parse(["message",id,sender,recipient,kind,body]) == Message{id,sender,recipient,kind,body} : Command}

def message_parser_preserves_the_complete_body(id,sender,recipient,kind,body):
  {==}

# The declared remote read keeps the repository, branch and remote the caller
# supplied, in that order, and reads no default.
law remote_tip_parser_keeps_the_declared_names:
  for +repo: String
  for +branch: String
  for +remote: String
  {parse(["remote-tip",repo,branch,remote]) == RemoteTip{repo,branch,remote} : Command}

def remote_tip_parser_keeps_the_declared_names(repo,branch,remote):
  {==}

# The view command parses its subject, optional reader and optional port. The reader defaults to the subject and the port to 7682.
law view_parser_defaults_reader_and_port:
  for subject: String
  {parse(["view",subject]) == View{subject,subject,"7682"} : Command}

def view_parser_defaults_reader_and_port(subject):
  {==}

law view_parser_keeps_the_declared_reader:
  for subject: String
  for reader: String
  {parse(["view",subject,reader]) == View{subject,reader,"7682"} : Command}

def view_parser_keeps_the_declared_reader(subject,reader):
  {==}

law view_parser_keeps_the_declared_port:
  for subject: String
  for reader: String
  for port: String
  {parse(["view",subject,reader,port]) == View{subject,reader,port} : Command}

def view_parser_keeps_the_declared_port(subject,reader,port):
  {==}

law ui_subscription_parser_keeps_the_cursor_and_generation:
  for +after_cursor: String
  for +generation: String
  {parse(["ui-subscribe",after_cursor,generation]) == UiSubscribe{after_cursor,generation} : Command}

def ui_subscription_parser_keeps_the_cursor_and_generation(after_cursor,generation):
  {==}

law ui_subscription_parser_rejects_missing_generation:
  for +after_cursor: String
  {parse(["ui-subscribe",after_cursor]) == Invalid{} : Command}

def ui_subscription_parser_rejects_missing_generation(after_cursor):
  {==}

law ui_subscription_parser_rejects_extra_arguments:
  for +after_cursor: String
  for +generation: String
  for +extra: String
  {parse(["ui-subscribe",after_cursor,generation,extra]) == Invalid{} : Command}

def ui_subscription_parser_rejects_extra_arguments(after_cursor,generation,extra):
  {==}

law configure_parser_keeps_the_requested_and_expected_route:
  for +id: String
  for +harness: String
  for +model: String
  for +effort: String
  for +cmd: String
  for +log: String
  for +expected_harness: String
  for +expected_model: String
  for +expected_effort: String
  {parse(["configure",id,harness,model,effort,cmd,log,expected_harness,expected_model,expected_effort]) == Configure{id,harness,model,effort,cmd,log,expected_harness,expected_model,expected_effort} : Command}

def configure_parser_keeps_the_requested_and_expected_route(id,harness,model,effort,cmd,log,expected_harness,expected_model,expected_effort):
  {==}

law serve_parser_selects_the_fixed_coordinator:
  {parse(["serve"]) == Serve{} : Command}

def serve_parser_selects_the_fixed_coordinator():
  {==}

law serve_parser_rejects_extra_arguments:
  for +extra: String
  {parse(["serve",extra]) == Invalid{} : Command}

def serve_parser_rejects_extra_arguments(extra):
  {==}

law owner_status_parser_selects_the_readiness_check:
  {parse(["owner-status"]) == OwnerStatus{} : Command}

def owner_status_parser_selects_the_readiness_check():
  {==}

law owner_status_parser_rejects_extra_arguments:
  for +extra: String
  {parse(["owner-status",extra]) == Invalid{} : Command}

def owner_status_parser_rejects_extra_arguments(extra):
  {==}
