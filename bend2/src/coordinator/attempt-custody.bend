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
    case C.PlayersScoped{reader}: C.assigned_role("s.id") ++ "<>'operator' AND " ++ C.observe_scope_expr(C.q(reader),"s.id")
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

# Scoped reads admit the reader/subject scope before any physical probe.
# A denied named read returns a typed refusal without observing anything;
# the scoped collection selects admitted subjects only, so hidden subjects
# never reach the producer.
def scope_refusal(+reader: String, +session: String) -> String:
  "json_object('error','observe-scope-denied','reader'," ++ C.q(reader) ++ ",'session'," ++ C.q(session) ++ ",'condition','Read self, an immediate parent, a conductor descendant route, an explicitly tight Ensemble peer, or the operator and top-level conductor route.','next','Read session READER. Use its recorded parent; a parentless Conductor reads through the registered operator session.')"

def read_scoped_session(+db: String, +reader: String, +session: String) -> IO(String):
  do IO<String>:
    admitted : String <- IO.try(String,DB.Sql.read(db,"SELECT " ++ C.observe_scope(reader,session) ++ ";"))
    Bool.pick(IO(String),String.eq(Tx.trim_nl(admitted),"1"),read_command(db,C.Session{session}),IO.pure(String,scope_refusal(reader,session)))

def read_scoped_players(+db: String, +reader: String) -> IO(String):
  read_command(db,C.PlayersScoped{reader})
