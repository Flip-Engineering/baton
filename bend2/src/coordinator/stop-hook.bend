# Native harness hooks invoke this entry at their input and Stop boundaries.
# The launch supplies the seat and database in the environment.
import Base
import ../coordinator/commands.bend as C
import ./native-input.bend as NativeInput
import ../coordinator/message-status.bend as Status
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx
import ./input-hook.bend as InputHook
import ./agy-hook.bend as AgyHook
import ./stop.bend as Stop
import ./claude-input-evidence.bend as ClaudeInputEvidence

def owed_sql() -> String:
  "(SELECT count(*) FROM json_each((SELECT value FROM owed)))"

def owed_lines_sql() -> String:
  "(SELECT group_concat(line,char(10)) FROM (SELECT " ++ Status.complete_message_sql("json_extract(j.value,'$.id')","json_extract(j.value,'$.kind')","json_extract(j.value,'$.sender')","json_extract(j.value,'$.body')") ++ " || char(10) || 'Use inbox or read to record a complete read.' AS line FROM json_each((SELECT value FROM owed)) j ORDER BY CAST(j.key AS INTEGER)))"

# A seat whose blocked report holds has said why it cannot go on; its turn ends
# without a completion request, and the assignment stays open for its
# coordinator's answer.
def blocked_reported_sql(+session: String) -> String:
  "(" ++ C.task_blocked_sql(C.q(session),"blocked_report.seq") ++ " IS NOT NULL)"

# The hook's answer: a JSON block decision, or empty to let the turn end. A seat
# whose own worker holds live work may end its turn with its assignment open:
# it has nothing to do until that worker's next message, which wakes it. The
# hook holds it again once no worker of its holds live work.
def decision_sql(+session: String) -> String:
  "WITH owed(value) AS (" ++ InputHook.selection_sql(session) ++ ") "
  ++ "SELECT CASE WHEN " ++ owed_sql() ++ ">0 THEN json_object('decision','block','reason','Baton holds ' || " ++ owed_sql() ++ " || ' unread inputs for ' || " ++ C.q(session) ++ " || '. Read the complete bodies and continue the work. When the assignment is ready, run completion-request --text SUMMARY:' || char(10) || " ++ owed_lines_sql() ++ ")"
  ++ " WHEN " ++ C.task_open_sql(C.q(session)) ++ " AND " ++ C.task_request_sql(C.q(session)) ++ " IS NULL AND NOT " ++ blocked_reported_sql(session) ++ " AND NOT " ++ C.live_worker_sql(C.q(session)) ++ " THEN json_object('decision','block','reason','Assignment ' || (SELECT id FROM messages WHERE seq=" ++ C.task_assignment_sql(C.q(session)) ++ ") || ' is still open and you have sent no completion request. When the work is ready, run completion-request --text SUMMARY; when it cannot go on, run blocked --text WHAT_IT_NEEDS; otherwise continue the work.')"
  ++ " ELSE '' END;"

def input_text(result: Result<&1,&1,U32 & String,String>) -> String:
  match result:
    case Done{text}: text
    case Fail{error}: ""

def environment(name: String) -> IO(String):
  do IO<String>:
    result : Result<&1,&1,U32 & String,String> <- IO.get_env(name)
    IO.pure(String,input_text(result))

# A database failure lets the turn end; the turn-end continuation and the
# coordinator's turn report still cover owed input.
def answered(result: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  match result:
    case Done{+text}: Bool.pick(IO(Unit),String.is_empty(Tx.trim_nl(text)),IO.pure(Unit,Unit{}),IO.print(Tx.trim_nl(text)))
    case Fail{error}: IO.pure(Unit,Unit{})

def other_routed(+db: String, +session: String, tool: Bool) -> IO(Unit):
  match tool:
    case True{}: InputHook.run(db,session)
    case False{}: do IO<Unit>:
      result : Result<&1,&1,U32 & String,String> <- DB.Sql.read(db,decision_sql(session))
      answered(result)

def claude_routed(+db: String, +session: String, +event: String, +directory: String, +tool: Bool) -> IO(Unit):
  do IO<Unit>:
    evidence : Unit <- ClaudeInputEvidence.run(db,session,directory,event)
    Bool.pick(IO(Unit),tool,InputHook.run_claude(db,session),other_routed(db,session,False{}))

# OMP's Kimi Code diagnostic contains the HTTP status and provider JSON.
def kimi_denial_sql(+event: String) -> String:
  "WITH failure(value) AS (SELECT json_extract(" ++ C.q(event) ++ ",'$.omp_provider_error')), diagnostic(message) AS (SELECT substr(json_extract(value,'$.message'),5) FROM failure WHERE json_extract(value,'$.provider')='kimi-code' AND json_extract(value,'$.status')=403 AND substr(json_extract(value,'$.message'),1,4)='403 ')"
  ++ " SELECT coalesce((SELECT CASE WHEN json_valid(message) THEN CASE WHEN json_extract(message,'$.error.type')='permission_error' AND instr(json_extract(message,'$.error.message'),'Your current subscription does not have access to Kimi Code right now.')=1 THEN json_extract(message,'$.error.message') END END FROM diagnostic),'');"

# Record the denial before the hook can ask OMP to continue unread work.
def omp_routed(+db: String, +session: String, +event: String, +directory: String) -> IO(Unit):
  do IO<Unit>:
    diagnostic : String <- IO.try(String,DB.Sql.read(db,kimi_denial_sql(event)))
    +cause : String = Tx.trim_nl(diagnostic)
    stopped : Unit <- Bool.pick(IO(Unit),String.is_empty(cause),IO.pure(Unit,Unit{}),Stop.provider_denied(db,session,directory,cause))
    other_routed(db,session,False{})

def routed(+db: String, +session: String, +event: String, +directory: String, +tool: Bool, result: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  match result:
    case Fail{error}: IO.pure(Unit,Unit{})
    case Done{harness}:
      +name = Tx.trim_nl(harness)
      Bool.pick(IO(Unit),String.eq(name,"claude-code"),
        claude_routed(db,session,event,directory,tool),
        Bool.pick(IO(Unit),Bool.and(String.eq(name,"omp"),Bool.not(tool)),
          omp_routed(db,session,event,directory),other_routed(db,session,tool)))

def route(+db: String, +session: String, +event: String, tool: Bool) -> IO(Unit):
  do IO<Unit>:
    +directory : String <- environment("BATON_ATTEMPT_DIRECTORY")
    harness : Result<&1,&1,U32 & String,String> <- DB.Sql.read(db,"SELECT coalesce(harness,'') FROM sessions WHERE id=" ++ C.q(session) ++ ";")
    routed(db,session,event,directory,tool,harness)

def route_event(+db: String, +session: String, +input: String, +event: String) -> IO(Unit):
  match event:
    case "agy-pre-invocation": AgyHook.pre_invocation(db,session)
    case "agy-stop": AgyHook.stop(db,session)
    case other: route(db,session,input,String.eq(other,"PostToolUse"))

def decided(+db: String, +session: String, +input: String, unknown: Bool) -> IO(Unit):
  match unknown:
    case True{}: IO.pure(Unit,Unit{})
    case False{}: do IO<Unit>:
      event : Result<&1,&1,U32 & String,String> <- DB.Sql.read(db,"SELECT CASE WHEN json_valid(" ++ C.q(input) ++ ") THEN CASE WHEN json_type(" ++ C.q(input) ++ ",'$.invocationNum')='integer' THEN 'agy-pre-invocation' WHEN json_type(" ++ C.q(input) ++ ",'$.terminationReason')='text' THEN 'agy-stop' ELSE coalesce(json_extract(" ++ C.q(input) ++ ",'$.hook_event_name'),'') END ELSE '' END;")
      route_event(db,session,input,Tx.trim_nl(input_text(event)))

def run() -> IO(Unit):
  do IO<Unit>:
    +session : String <- environment("BATON_SESSION")
    +db : String <- environment("BATON_DATABASE")
    read : Result<&1,&1,U32 & String,String> <- NativeInput.text_value("-")
    decided(db,session,input_text(read),Bool.or(String.is_empty(session),String.is_empty(db)))
