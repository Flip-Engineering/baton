import Base
import ../coordinator/commands.bend as C
import ../host/instance.bend as Host

# Columns are read structurally by the host. JSON encodes complete stored facts;
# text columns bind the session route and full execution tuple through projection.
def selection(condition: String) -> String:
  "SELECT s.id,e.id,e.mode,e.directory,e.phase,e.status,s.native,s.harness,s.model,s.effort,s.endpoint,s.workspace,s.parent,s.branch,s.base,json_object('session',s.id,'nativeConversation',s.native,'attempt',e.id,'mode',e.mode,'directory',e.directory,'phase',e.phase,'status',e.status,'taskCompletion'," ++ C.task_state_sql("s.id") ++ ",'sessionState'," ++ C.session_state_sql("s.id") ++ ",'inputs',(SELECT coalesce(json_group_array(json_object('id',m.id,'sender',m.sender,'recipient',m.recipient,'kind',m.kind,'body',m.body,'receipt',m.receipt)),json('[]')) FROM messages m WHERE m.recipient=s.id)) FROM sessions s JOIN executions e ON e.session=s.id WHERE " ++ condition ++ " ORDER BY s.id;"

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
  IO.try(String,Host.Instance.observe(db,selection(scope(command)),C.sql_observed(command,"")))

def read(+db: String, +session: String) -> IO(Result<&1,&1,U32 & String,String>):
  Host.Instance.observe(db,selection("s.id=" ++ C.q(session)),"SELECT baton_observation(s.id,e.id) FROM sessions s JOIN executions e ON e.session=s.id WHERE s.id=" ++ C.q(session) ++ ";")
