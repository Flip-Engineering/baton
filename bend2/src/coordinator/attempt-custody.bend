import Base
import ../coordinator/commands.bend as C
import ../host/instance.bend as Host
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx

# Columns are read structurally by the host. The complete selection keeps
# full stored input bodies for the selected complete read; the metadata
# selection carries input identifiers without bodies for collection reads.
# Both selections use the one physical producer below.
def recorded_inputs_full() -> String:
  "(SELECT coalesce(json_group_array(json_object('id',m.id,'sender',m.sender,'recipient',m.recipient,'kind',m.kind,'body',m.body,'receipt',m.receipt)),json('[]')) FROM messages m WHERE m.recipient=s.id)"

def recorded_inputs_meta() -> String:
  "(SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_patch(json_object('seq',m.seq,'id',m.id,'sender',m.sender,'recipient',m.recipient,'kind',m.kind,'receiptState',CASE WHEN m.receipt IS NULL THEN 'unacknowledged' ELSE 'acknowledged' END,'bodyBytes',length(CAST(m.body AS BLOB)),'deliveryRead',json_array('delivery',m.id))," ++ C.input_state_sql("m") ++ ") AS item FROM messages m WHERE m.recipient=s.id ORDER BY m.seq))"

def recorded_execution(detail: Bool) -> String:
  "json_object('session',s.id,'nativeConversation',s.native,'attempt',e.id,'mode',e.mode,'directory',e.directory,'phase',e.phase,'status',e.status,'taskCompletion'," ++ C.task_state_sql("s.id") ++ ",'sessionState'," ++ C.session_state_sql("s.id") ++ ",'inputs'," ++ Bool.pick(String,detail,recorded_inputs_full(),recorded_inputs_meta()) ++ ")"

def selection_where(condition: String, detail: Bool) -> String:
  "SELECT s.id,e.id,e.mode,e.directory,e.phase,e.status,s.native,s.harness,s.model,s.effort,s.endpoint,s.workspace,s.parent,s.branch,s.base," ++ recorded_execution(detail) ++ " FROM sessions s JOIN executions e ON e.session=s.id WHERE " ++ condition ++ " ORDER BY s.id;"

def selection(condition: String) -> String:
  selection_where(condition,True{})

def selection_meta(condition: String) -> String:
  selection_where(condition,False{})

def scope(command: C.Command) -> String:
  match command:
    case C.Session{id}: "s.id=" ++ C.q(id)
    case C.PlayerRead{id}: "s.id=" ++ C.q(id) ++ " AND " ++ C.assigned_role("s.id") ++ "<>'operator'"
    case C.Players{}: C.assigned_role("s.id") ++ "<>'operator'"
    case C.Orchestra{}: "1"
    case C.Status{}: "1"
    case C.AttemptCustody{session}: "s.id=" ++ C.q(session)
    case other: "0"

# Ordinary reads carry no reader/subject admission: the session capture is
# empty and the projection never invokes the session check.
def no_session_capture() -> String:
  "SELECT 0 AS rowid,'' AS id,NULL AS parent,'' AS harness,'' AS model,'' AS effort,'' AS native WHERE 0;"

def read_command(+db: String, +command: C.Command) -> IO(String):
  match command:
    case C.AttemptCustody{session}: IO.try(String,read(db,session))
    case C.Session{id}: IO.try(String,Host.Instance.observe(db,selection(scope(C.Session{id})),no_session_capture(),C.sql_observed(command,"")))
    case C.PlayerRead{id}: IO.try(String,Host.Instance.observe(db,selection(scope(C.PlayerRead{id})),no_session_capture(),C.sql_observed(command,"")))
    case other: IO.try(String,Host.Instance.observe(db,selection_meta(scope(other)),no_session_capture(),C.sql_observed(other,"")))

def read(+db: String, +session: String) -> IO(Result<&1,&1,U32 & String,String>):
  Host.Instance.observe(db,selection("s.id=" ++ C.q(session)),no_session_capture(),"SELECT baton_observation(s.id,e.id) FROM sessions s JOIN executions e ON e.session=s.id WHERE s.id=" ++ C.q(session) ++ ";")

# The selected scoped view admits the reader for the subject on the same
# read-only connection the physical producer uses. The reader is a
# registered session, and the subject equals the reader or records the
# reader as its direct parent. The admission predicate is embedded in the
# snapshot selection, so a denied scope captures no rows and runs no probes;
# the same predicate plus membership and exact-set equality guards the view
# projection: the admitted branch renders the view object while the denied
# branch calls the producer-owned scope_admission_denied function, so a
# denied or changed scope fails the statement instead of disclosing
# anything. The
# id-list precheck carries the same admission predicate and only feeds the
# exact-set tripwire; a scope that changes between the precheck, the
# snapshot and the projection fails shut. Collection covers the subject
# transitive subtree; detail covers exactly the actor, which must sit
# inside it.
def scope_admitted_cte(+subject: String) -> String:
  "WITH RECURSIVE admitted(id) AS (SELECT " ++ C.q(subject) ++ " UNION SELECT s.id FROM sessions s JOIN admitted a ON s.parent=a.id)"

def scope_disclosed_cte(+subject: String, +actor: String) -> String:
  scope_admitted_cte(subject) ++ ", disclosed(id) AS (SELECT id FROM admitted WHERE " ++ C.q(actor) ++ "='' OR id=" ++ C.q(actor) ++ ")"

def scope_admission(+reader: String, +subject: String) -> String:
  "EXISTS(SELECT 1 FROM sessions WHERE id=" ++ C.q(reader) ++ ") AND EXISTS(SELECT 1 FROM sessions WHERE id=" ++ C.q(subject) ++ " AND (" ++ C.q(subject) ++ "=" ++ C.q(reader) ++ " OR parent=" ++ C.q(reader) ++ "))"

def scope_membership(+actor: String) -> String:
  "(" ++ C.q(actor) ++ "='' OR " ++ C.q(actor) ++ " IN (SELECT id FROM admitted))"

def scope_set_equal(ids_json: String) -> String:
  "(SELECT json_group_array(id) FROM (SELECT id FROM disclosed ORDER BY id))=" ++ C.q(ids_json)

def scope_ids_sql(+reader: String, +subject: String) -> String:
  scope_admitted_cte(subject) ++ " SELECT coalesce((SELECT json_group_array(id) FROM (SELECT id FROM admitted ORDER BY id) WHERE " ++ scope_admission(reader,subject) ++ "),'[]');"

def view_selection(+reader: String, +subject: String, +actor: String, detail: Bool) -> String:
  scope_disclosed_cte(subject,actor) ++ " " ++ selection_where(scope_admission(reader,subject) ++ " AND s.id IN (SELECT id FROM disclosed) AND " ++ scope_membership(actor),detail)

# The admitted session capture runs in the snapshot transaction: every
# disclosed session plus the reader, with the rowid incarnation witness and
# route identity. Task, message and other activity facts stay
# live-rendered; only identity is fenced, so normal concurrent activity
# never fails the read while deletion, recreation, reparenting or route
# changes refuse the whole command.
def session_capture(+reader: String, +subject: String, +actor: String) -> String:
  scope_disclosed_cte(subject,actor) ++ " SELECT s.rowid,s.id,s.parent,s.harness,s.model,s.effort,s.native FROM sessions s WHERE (" ++ scope_admission(reader,subject) ++ " AND s.id IN (SELECT id FROM disclosed)) OR s.id=" ++ C.q(reader) ++ ";"

def view_message_item(detail: Bool) -> String:
  "json_object('id',m.id,'sender',m.sender,'recipient',m.recipient,'kind',m.kind,'receipt',m.receipt,'pending',json(CASE WHEN m.receipt IS NULL AND NOT (" ++ C.stopped_session_sql("s.id") ++ " AND " ++ C.execution_input_sql("m.kind") ++ ") THEN 'true' ELSE 'false' END)" ++ Bool.pick(String,detail,",'body',m.body","") ++ ")"

def view_messages(detail: Bool) -> String:
  "(SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT " ++ view_message_item(detail) ++ " AS item FROM messages m WHERE m.recipient=s.id ORDER BY m.seq))"

def view_player_item(detail: Bool) -> String:
  "json_object('id',s.id,'parent',s.parent,'harness',s.harness,'model',s.model,'effort',s.effort,'native',s.native,'execution',(SELECT json_object('id',e.id,'mode',e.mode,'directory',e.directory,'phase',e.phase,'status',e.status,'observation',json(baton_observation(e.session,e.id))) FROM executions AS e WHERE e.session=s.id),'taskCompletion'," ++ C.task_state_sql("s.id") ++ ",'input',json_object('pending',(SELECT count(*) FROM messages WHERE recipient=s.id AND receipt IS NULL AND NOT (" ++ C.stopped_session_sql("s.id") ++ " AND " ++ C.execution_input_sql("messages.kind") ++ ")),'messages'," ++ view_messages(detail) ++ "))"

def view_object(+reader: String, +subject: String, detail: Bool) -> String:
  "json_object('schema','baton.attempt-observation-view.v1','reader'," ++ C.q(reader) ++ ",'subject'," ++ C.q(subject) ++ ",'mode'," ++ C.q(Bool.pick(String,detail,"detail","collection")) ++ ",'players',(SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT " ++ view_player_item(detail) ++ " AS item FROM sessions s WHERE s.id IN (SELECT id FROM disclosed) ORDER BY s.id)))"

def sessions_stable(+reader: String) -> String:
  "(SELECT count(*) FROM (SELECT id FROM disclosed WHERE baton_session_check(id)!=1))=0 AND baton_session_check(" ++ C.q(reader) ++ ")=1"

def view_projection(+reader: String, +subject: String, +actor: String, detail: Bool, ids_json: String) -> String:
  scope_disclosed_cte(subject,actor) ++ " SELECT CASE WHEN NOT(" ++ scope_admission(reader,subject) ++ " AND " ++ scope_membership(actor) ++ " AND " ++ scope_set_equal(ids_json) ++ " AND " ++ sessions_stable(reader) ++ ") THEN scope_admission_denied() ELSE " ++ view_object(reader,subject,detail) ++ " END;"

def read_view(+db: String, +reader: String, +subject: String, +actor: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    detail : Bool <- IO.pure(Bool,Bool.not(String.is_empty(actor)))
    ids : String <- IO.try(String,DB.Sql.read(db,Bool.pick(String,detail,"SELECT json_array(" ++ C.q(actor) ++ ");",scope_ids_sql(reader,subject))))
    +kept = Tx.trim_nl(ids)
    Host.Instance.observe(db,view_selection(reader,subject,actor,detail),session_capture(reader,subject,actor),view_projection(reader,subject,actor,detail,kept))
