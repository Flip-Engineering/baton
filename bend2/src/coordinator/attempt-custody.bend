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

def selection(condition: String) -> String:
  "SELECT s.id,e.id,e.mode,e.directory,e.phase,e.status,s.native,s.harness,s.model,s.effort,s.endpoint,s.workspace,s.parent,s.branch,s.base," ++ recorded_execution(True{}) ++ " FROM sessions s JOIN executions e ON e.session=s.id WHERE " ++ condition ++ " ORDER BY s.id;"

def selection_meta(condition: String) -> String:
  "SELECT s.id,e.id,e.mode,e.directory,e.phase,e.status,s.native,s.harness,s.model,s.effort,s.endpoint,s.workspace,s.parent,s.branch,s.base," ++ recorded_execution(False{}) ++ " FROM sessions s JOIN executions e ON e.session=s.id WHERE " ++ condition ++ " ORDER BY s.id;"

def scope(command: C.Command) -> String:
  match command:
    case C.Session{id}: "s.id=" ++ C.q(id)
    case C.PlayerRead{id}: "s.id=" ++ C.q(id) ++ " AND " ++ C.assigned_role("s.id") ++ "<>'operator'"
    case C.Players{}: C.assigned_role("s.id") ++ "<>'operator'"
    case C.Orchestra{}: "1"
    case C.Status{}: "1"
    case C.AttemptCustody{session}: "s.id=" ++ C.q(session)
    case other: "0"

def read_command(+db: String, +command: C.Command) -> IO(String):
  match command:
    case C.AttemptCustody{session}: IO.try(String,read(db,session))
    case C.Session{id}: IO.try(String,Host.Instance.observe(db,selection(scope(C.Session{id})),C.sql_observed(command,"")))
    case C.PlayerRead{id}: IO.try(String,Host.Instance.observe(db,selection(scope(C.PlayerRead{id})),C.sql_observed(command,"")))
    case other: IO.try(String,Host.Instance.observe(db,selection_meta(scope(other)),C.sql_observed(other,"")))

def read(+db: String, +session: String) -> IO(Result<&1,&1,U32 & String,String>):
  Host.Instance.observe(db,selection("s.id=" ++ C.q(session)),"SELECT baton_observation(s.id,e.id) FROM sessions s JOIN executions e ON e.session=s.id WHERE s.id=" ++ C.q(session) ++ ";")

# The selected scoped view admits the reader for the subject before any
# physical probe: the subject equals the reader or records the reader as
# its direct parent. Collection covers the subject transitive subtree;
# detail covers exactly the actor, which must sit inside that subtree.
# Admission and membership are rechecked after the probe, and the admitted
# set is recounted before disclosure, so scope loss fails instead of
# leaking a stale view.
def scope_admission_sql(+reader: String, +subject: String) -> String:
  "SELECT CASE WHEN EXISTS(SELECT 1 FROM sessions WHERE id=" ++ C.q(subject) ++ ") AND (" ++ C.q(subject) ++ "=" ++ C.q(reader) ++ " OR (SELECT parent FROM sessions WHERE id=" ++ C.q(subject) ++ ")=" ++ C.q(reader) ++ ") THEN 1 ELSE 0 END;"

def scope_member_sql(+subject: String, +actor: String) -> String:
  "WITH RECURSIVE admitted(id) AS (SELECT " ++ C.q(subject) ++ " UNION SELECT s.id FROM sessions s JOIN admitted a ON s.parent=a.id) SELECT CASE WHEN EXISTS(SELECT 1 FROM admitted WHERE id=" ++ C.q(actor) ++ ") THEN 1 ELSE 0 END;"

def scope_ids_sql(+subject: String) -> String:
  "WITH RECURSIVE admitted(id) AS (SELECT " ++ C.q(subject) ++ " UNION SELECT s.id FROM sessions s JOIN admitted a ON s.parent=a.id) SELECT coalesce((SELECT json_group_array(id) FROM (SELECT id FROM admitted ORDER BY id)),'[]');"

def view_condition(ids_json: String) -> String:
  "s.id IN (SELECT value FROM json_each(" ++ C.q(ids_json) ++ "))"

def scope_stable_sql(ids_json: String) -> String:
  "SELECT CASE WHEN (SELECT count(*) FROM sessions s WHERE " ++ view_condition(ids_json) ++ ") = json_array_length(" ++ C.q(ids_json) ++ ") THEN 1 ELSE 0 END;"

def scope_denial_text(+reader: String, +subject: String, +actor: String) -> String:
  "attempt-custody-scope admission refused for reader " ++ reader ++ " subject " ++ subject ++ " actor " ++ actor ++ ": the subject must equal the reader or record the reader as its direct parent, and a detail actor must sit in the subject subtree. Admit the recorded self or direct-parent scope, then retry."

def view_message_item(detail: Bool) -> String:
  "json_object('id',m.id,'sender',m.sender,'recipient',m.recipient,'kind',m.kind,'receipt',m.receipt,'pending',json(CASE WHEN m.receipt IS NULL THEN 'true' ELSE 'false' END)" ++ Bool.pick(String,detail,",'body',m.body","") ++ ")"

def view_messages(detail: Bool) -> String:
  "(SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT " ++ view_message_item(detail) ++ " AS item FROM messages m WHERE m.recipient=s.id ORDER BY m.seq))"

def view_player_item(detail: Bool) -> String:
  "json_object('id',s.id,'parent',s.parent,'harness',s.harness,'model',s.model,'effort',s.effort,'native',s.native,'execution',(SELECT json_object('id',e.id,'mode',e.mode,'directory',e.directory,'phase',e.phase,'status',e.status,'observation',json(baton_observation(e.session,e.id))) FROM executions AS e WHERE e.session=s.id),'taskCompletion'," ++ C.task_state_sql("s.id") ++ ",'input',json_object('pending',(SELECT count(*) FROM messages WHERE recipient=s.id AND receipt IS NULL AND NOT (" ++ C.stopped_session_sql("s.id") ++ " AND " ++ C.execution_input_sql("messages.kind") ++ ")),'messages'," ++ view_messages(detail) ++ "))"

def view_projection(+reader: String, +subject: String, detail: Bool, ids_json: String) -> String:
  "SELECT json_object('schema','baton.attempt-observation-view.v1','reader'," ++ C.q(reader) ++ ",'subject'," ++ C.q(subject) ++ ",'mode'," ++ C.q(Bool.pick(String,detail,"detail","collection")) ++ ",'players',(SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT " ++ view_player_item(detail) ++ " AS item FROM sessions s WHERE " ++ view_condition(ids_json) ++ " ORDER BY s.id)));"

def read_view_ids(+db: String, +actor: String, +subject: String, detail: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  DB.Sql.read(db,Bool.pick(String,detail,"SELECT json_array(" ++ C.q(actor) ++ ");",scope_ids_sql(subject)))

def read_view_admitted(+db: String, +reader: String, +subject: String, +actor: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    detail : Bool <- IO.pure(Bool,Bool.not(String.is_empty(actor)))
    ids : String <- IO.try(String,read_view_ids(db,actor,subject,detail))
    +kept = Tx.trim_nl(ids)
    observed : String <- IO.try(String,Host.Instance.observe(db,Bool.pick(String,detail,selection("s.id=" ++ C.q(actor)),selection_meta(view_condition(kept))),view_projection(reader,subject,detail,kept)))
    admitted : String <- IO.try(String,DB.Sql.read(db,scope_admission_sql(reader,subject)))
    member : String <- IO.try(String,DB.Sql.read(db,Bool.pick(String,String.is_empty(actor),"SELECT 1;",scope_member_sql(subject,actor))))
    stable : String <- IO.try(String,DB.Sql.read(db,scope_stable_sql(kept)))
    Bool.pick(IO(Result<&1,&1,U32 & String,String>),Bool.and(Bool.and(String.eq(Tx.trim_nl(admitted),"1"),String.eq(Tx.trim_nl(member),"1")),String.eq(Tx.trim_nl(stable),"1")),IO.pure(Result<&1,&1,U32 & String,String>,Done{observed}),IO.die(Result<&1,&1,U32 & String,String>,2,"attempt-custody-scope scope changed during observation; retry the admitted read."))

def read_view(+db: String, +reader: String, +subject: String, +actor: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    admitted : String <- IO.try(String,DB.Sql.read(db,scope_admission_sql(reader,subject)))
    member : String <- IO.try(String,DB.Sql.read(db,Bool.pick(String,String.is_empty(actor),"SELECT 1;",scope_member_sql(subject,actor))))
    Bool.pick(IO(Result<&1,&1,U32 & String,String>),Bool.and(String.eq(Tx.trim_nl(admitted),"1"),String.eq(Tx.trim_nl(member),"1")),read_view_admitted(db,reader,subject,actor),IO.die(Result<&1,&1,U32 & String,String>,2,scope_denial_text(reader,subject,actor)))
