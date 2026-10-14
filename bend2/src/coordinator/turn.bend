import Base
import ./agent-input.bend as AgentInput
import ../coordinator/commands.bend as C
import ./store.bend as Store
import ./stop.bend as Stop
import ./subscription-fallback.bend as Subs
import ./delivery.bend as Delivery
import ./control.bend as Control
import ../host/session-lock.bend as Lock
import ../host/control.bend as HostControl
import ./guidance.bend as Guidance
import ./native-requests.bend as NativeRequests
import ./observer-checkpoint.bend as Observer
import ./../coordinator/logs.bend as Logs
import ../host/log-checkpoint.bend as Checkpoint
import ../host/sqlite.bend as DB
import ../host/text.bend as T
import ../host/process.bend as P
import ../host/instance.bend as Custody
import ../git/text.bend as Tx
import ../harness/claude-player.bend as Claude
import ../harness/omp-player.bend as Omp
import ../harness/muse-player.bend as Muse
import ../harness/codex-player.bend as Codex
import ../git/process.bend as GitProc
import ../git/types.bend as G
import ../context/request.bend as Req

type Outcome is Data:
  Ended{status: String, event: String, error: String, incomplete: Bool}

type RetainedLaunch is Data:
  Prepared{arguments: String, input: String, keep_stdin: U32, file_input: Bool}

type DirectSetup is Data:
  Ready{launch: RetainedLaunch, recovery: String, level: String}

type DirectSelection is Data:
  SelectedDirect{directory: String, prompt: String, replay: Bool}

type DirectRelaunch is Data:
  PreparedAgain{directory: String, prompt: String, setup: DirectSetup}

type DirectRequest is Data:
  Saved{id: String, harness: String, command: String, model: String, effort: String, workspace: String, task_path: String, task: String, output: String, native: String, directory: String, original_directory: String}

def error_text(error: U32 & String) -> String:
  (code,text)=error
  U32.show(code) ++ ": " ++ text

def remember(+previous: String, result: Result<&1,&1,U32 & String,String>) -> String:
  match result:
    case Fail{error}: append_error(previous,error_text(error))
    case Done{value}: previous

def remember_write(previous: String, result: Result<&1,&1,U32 & String,Unit>) -> String:
  match result:
    case Fail{error}: remember(previous,Fail{error})
    case Done{unit}: previous

# An observer read returns its stored cause and a conservative value. The
# caller keeps draining the owned native and records incomplete observation.
def guarded(-A: Data, label: String, fallback: A, action: IO(A)) -> IO(A & String):
  do IO<A & String>:
    read : Result<&1,&1,U32 & String,A> <- Store.capture(A,action)
    match read:
      case Done{value}: IO.pure(A & String,(value,""))
      case Fail{error}: IO.pure(A & String,(fallback,label ++ ": " ++ error_text(error)))

def append_error(+previous: String, +next: String) -> String:
  Bool.pick(String,String.is_empty(next),previous,Bool.pick(String,String.is_empty(previous),next,previous ++ "\n" ++ next))

def append_write_error(previous: String, result: Result<&1,&1,U32 & String,Unit>) -> String:
  match result:
    case Fail{error}: append_error(previous,error_text(error))
    case Done{unit}: previous

def append_store_error(previous: String, result: Result<&1,&1,U32 & String,String>) -> String:
  match result:
    case Fail{error}: append_error(previous,error_text(error))
    case Done{value}: previous

# The report is committed before its control-output result is propagated.
# Captured callers retain output errors while finishing their owned operations.
def report(db: String, player: String, id: String, body: String) -> IO(Unit):
  do IO<Unit>:
    saved : String <- IO.try(String,Store.apply(db,C.Report{id,player,body}))
    written : Result<&1,&1,U32 & String,Unit> <- T.Text.control_output(saved)
    IO.try(Unit,written)

def diagnostic(db: String, player: String, id: String, text: String, +event: String, empty: Bool) -> IO(Unit):
  match empty:
    case True{}: IO.pure(Unit,Unit{})
    case False{}: report(db,player,id ++ ":observation","Native output observation failed: " ++ text ++ Bool.pick(String,String.is_empty(event),"","\nNative event: " ++ event))

def checkpoint_write_failed(result: Result<&1,&1,U32 & String,Unit>) -> Bool:
  match result:
    case Fail{error}: True{}
    case Done{unit}: False{}

def observation_store_failed(result: Result<&1,&1,U32 & String,String>) -> Bool:
  match result:
    case Fail{error}: True{}
    case Done{value}: False{}

def wait_failed(result: Result<&1,&1,U32 & String,String>) -> Bool:
  observation_store_failed(result)

def checkpoint_failure_notice(db: String, player: String, id: String, attempt: String, enabled: Bool, result: Result<&1,&1,U32 & String,Unit>) -> IO(Unit):
  match enabled:
    case False{}: IO.pure(Unit,Unit{})
    case True{}:
      match result:
        case Fail{error}: report(db,player,id ++ ":checkpoint","Native observer checkpoint commit failed for attempt " ++ attempt ++ ": " ++ error_text(error) ++ ". Raw output remains replayable from the last validated checkpoint.")
        case Done{unit}: IO.pure(Unit,Unit{})

def result_missing(db: String, player: String, id: String, log: String, stderr: String, status: String, found: Bool) -> IO(Unit):
  match found:
    case True{}: IO.pure(Unit,Unit{})
    case False{}: report(db,player,id,"Player process ended without a native result (" ++ status ++ "). Output: " ++ log ++ ". Stderr: " ++ stderr)

def exit_failure(db: String, player: String, id: String, status: String, success: Bool) -> IO(Unit):
  match success:
    case True{}: IO.pure(Unit,Unit{})
    case False{}: report(db,player,id ++ ":exit","Player process ended with " ++ status)

def failed(+status: String, +event: String, error: String) -> Bool:
  Bool.or(Bool.not(String.eq(status,"exit 0")),Bool.or(String.is_empty(event),Bool.not(String.is_empty(error))))

def combine(first: Result<&1,&1,U32 & String,Unit>, second: Result<&1,&1,U32 & String,Unit>) -> Result<&1,&1,U32 & String,Unit>:
  match first:
    case Fail{(code,cause)}:
      match second:
        case Fail{(+next_code,+next_cause)}: Fail{(code,cause ++ "\n" ++ U32.show(next_code) ++ ": " ++ next_cause)}
        case Done{unit}: Fail{(code,cause)}
    case Done{unit}: second

def shared_result(-A: Data, result: Result<&1,&1,U32 & String,A>) -> Result<&2,&2,Sigma<&2,&2,U32,_ => String>,A>:
  match result:
    case Fail{(code,cause)}: Fail{(code,cause)}
    case Done{value}: Done{value}

def unshared_result(-A: Data, result: Result<&2,&2,Sigma<&2,&2,U32,_ => String>,A>) -> Result<&1,&1,U32 & String,A>:
  match result:
    case Fail{(code,cause)}: Fail{(code,cause)}
    case Done{value}: Done{value}

def shared_result_io(-A: Data, action: IO(Result<&1,&1,U32 & String,A>)) -> IO(Result<&2,&2,Sigma<&2,&2,U32,_ => String>,A>):
  do IO<Result<&2,&2,Sigma<&2,&2,U32,_ => String>,A>>:
    result : Result<&1,&1,U32 & String,A> <- action
    IO.pure(Result<&2,&2,Sigma<&2,&2,U32,_ => String>,A>,shared_result(A,result))

def with_frame_step(-R: Type, step: List<String> & String, next: List<String> -> String -> IO(R)) -> IO(R):
  match step:
    case (lines,held): next(lines,held)

def delivery_result(+error: String) -> Result<&1,&1,U32 & String,Unit>:
  Bool.pick(Result<&1,&1,U32 & String,Unit>,String.is_empty(error),Done{Unit{}},Fail{(1,error)})

def prepare_finished(+db: String, +player: String, +id: String, log: String, stderr: String, +error: String, +status: String, +event: String) -> IO(Unit):
  do IO<Unit>:
    result : String <- IO.try(String,DB.Sql.query(db,"SELECT count(*) FROM turns WHERE id=" ++ C.q(id) ++ ";"))
    noted : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,diagnostic(db,player,id,error,event,String.is_empty(error)))
    missing : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,result_missing(db,player,id,log,stderr,status,String.eq(result,"1\n")))
    exited : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,exit_failure(db,player,id,status,String.eq(status,"exit 0")))
    IO.pass(Unit,combine(noted,combine(missing,exited)))

def prepare_player(db: String, player: String, id: String, log: String, stderr: String, error: String, status: String, event: String, early: Bool) -> IO(Unit):
  match early:
    case False{}: prepare_finished(db,player,id,log,stderr,error,status,event)
    case True{}: IO.pure(Unit,Unit{})

def prepare_parent(db: String, player: String, id: String, log: String, stderr: String, outcome: Outcome, parent: Bool) -> IO(Unit):
  match outcome:
    case Ended{+status,event,error,incomplete}:
      match parent:
        case False{}: IO.pure(Unit,Unit{})
        case True{}: prepare_player(db,player,id,log,stderr,error,status,event,Bool.or(String.eq(status,"start failed"),String.eq(status,"input failed")))

def settlement_success(db: String, outcome: Outcome) -> IO(Bool):
  match outcome:
    case Ended{status,+event,error,incomplete}: do IO<Bool>:
      semantic_error : String <- IO.try(String,DB.Sql.query(db,"SELECT CASE WHEN json_valid(" ++ C.q(event) ++ ") THEN coalesce(json_extract(" ++ C.q(event) ++ ",'$.is_error'),0)=1 OR " ++ C.omp_terminal_error_sql(event) ++ " OR (coalesce(json_extract(" ++ C.q(event) ++ ",'$.payload.kind'),'')='run_terminal' AND coalesce(json_extract(" ++ C.q(event) ++ ",'$.payload.terminal'),'')<>'completed') ELSE 1 END;"))
      IO.pure(Bool,Bool.and(Bool.not(incomplete),Bool.and(Bool.not(failed(status,event,error)),String.eq(semantic_error,"0\n"))))

# A failed Direct turn retains its original input for supported recovery.
# Later input still reaches the current receiver through the ordinary wake.
def direct_wake(+db: String, +player: String, id: String, outcome: Outcome) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    success : Bool <- settlement_success(db,outcome)
    cursor : String <- IO.try(String,DB.Sql.query(db,"SELECT coalesce((SELECT CAST(seq AS TEXT) FROM messages WHERE id=" ++ C.q(id ++ ":task-input") ++ " AND recipient=" ++ C.q(player) ++ "),'0');"))
    Delivery.wake_pending(db,player,Bool.pick(String,success,"0",Tx.trim_nl(cursor)))

def task_instructions() -> String:
  "A native turn ending records its result for your coordinator. Report unfinished work and the next action in your turn result. For an external operation, include its actual owner, handle, result location and validation gate; report an unknown result as unknown. Read your inbox when your coordinator sends further task input or guidance. When your work is ready, use the ordinary message command to send kind completion-request from your session to its recorded parent, with your result and remaining work. The coordinator replies with kind completion-confirmed and the request ID alone as its body when the task is complete, or sends guidance for further work. Complete owned inbox and read actions record read status after output succeeds. A successfully settled native turn records routine handling for those exact inputs. Send completion and decisions separately; explicit acknowledgements record a specific handling decision. A new task or guidance begins further work in the recorded native conversation. Explicit operator stops remain effective. A parentless Principal Conductor follows the operator's task.\n"

def knowledge_instructions() -> String:
  "Record authored evidence, finding, hypothesis, experiment, decision and principle items. Link Supports, Contradicts, Produced, Informed, DerivedFrom, TestedBy and Supersedes as appropriate to actual evidence. Keep uncertainty and complete retained evidence. record-linked ID AUTHOR KIND CLAIM EVIDENCE LIMITS LINKS_JSON records the item with an authored array of {id,source,relation,target} links. knowledge-search READER SCOPE SUBJECT QUERY matches all query terms across records and retained evidence messages and returns typed neighbors with detail reads. knowledge-traverse READER SCOPE SUBJECT REFERENCE in|out|both RELATION neighbors|recursive follows scoped holdings and cycles; an empty RELATION includes all links. MCP baton2_knowledge_record accepts links; baton2_knowledge_search and baton2_knowledge_traverse expose the same operations.\n"

def direct_task_prompt(+db: String, +player: String, +id: String, prompt: String) -> IO(String):
  do IO<String>:
    executable : String <- IO.try(String,Lock.SessionLock.executable())
    parent : String <- IO.try(String,DB.Sql.query(db,"SELECT coalesce(parent,'') FROM sessions WHERE id=" ++ C.q(player) ++ ";"))
    header : String <- IO.try(String,DB.Sql.query(db,"SELECT CASE WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id ++ ":task-input") ++ " AND recipient=" ++ C.q(player) ++ " AND kind='task-assignment') THEN 'Message (task-assignment) from ' || " ++ C.q(player) ++ " || ' [id: ' || " ++ C.q(id ++ ":task-input") ++ " || ']:' ELSE '' END;"))
    IO.pure(String,task_instructions() ++ knowledge_instructions() ++ "Coordinator executable, database and session argv: " ++ P.argv([executable,db,player]) ++ ". Recorded parent: " ++ Tx.trim_nl(parent) ++ ".\nRead your inbox with baton inbox. Use baton read MESSAGE_ID... for complete stored messages and receipts. Complete owned reads record native read status after output succeeds. A successfully settled native turn records routine handling for those exact messages. Send task completion and decisions separately; use baton send PARENT --kind completion-request --id REQUEST_ID --text SUMMARY for the complete report. Explicit acknowledgements remain available for a specific handling decision.\n" ++ Tx.trim_nl(header) ++ "\n" ++ prompt)

def generation_log(+log: String, +id: String) -> String:
  Logs.attempt_log(log,id)

# Failure reports are committed while this invocation still owns the session.
def prepare(+db: String, +player: String, +id: String, log: String, stderr: String, +outcome: Outcome) -> IO(Unit):
  match outcome:
    case Ended{+status,+event,+error,+incomplete}: do IO<Unit>:
      +generation : String <- IO.pure(String,generation_log(log,id))
      recipient : String <- IO.try(String,DB.Sql.query(db,"SELECT " ++ C.report_recipient(C.q(player)) ++ " IS NOT NULL;"))
      +early : Bool <- IO.pure(Bool,Bool.or(String.eq(status,"setup failed"),Bool.or(String.eq(status,"start failed"),String.eq(status,"input failed"))))
      +body : String <- IO.pure(String,Bool.pick(String,early,error,"Player process ended without a native result (" ++ status ++ "). Output: " ++ generation ++ ". Stderr: " ++ stderr))
      sealed : String <- IO.try(String,DB.Sql.query(db,C.missing_terminal_boundary_sql(id,player,status,event,error,incomplete,body,generation,stderr)))
      exact : Unit <- Stop.error_result("Observer outcome " ++ id ++ " could not be bound to its exact message, turn and boundary.",String.eq(sealed,"1\n"))
      prepared : Unit <- prepare_parent(db,player,id,generation,stderr,Ended{status,event,error,incomplete},String.eq(recipient,"1\n"))
      success : Bool <- settlement_success(db,Ended{status,event,error,incomplete})
      AgentInput.settle_if(db,player,id,success)

# The attempt manifest and native birth are written once by the host owner and
# remain available to a later observer. A missing witness records an unbound
# observation with a null invocation.
def physical_invocation(+db: String, +directory: String) -> IO(String & String):
  do IO<String & String>:
    job : Result<&1,&1,U32 & String,String> <- Custody.Instance.job(db,directory)
    match job:
      case Fail{error}: IO.pure(String & String,("","Invocation witness for " ++ directory ++ " could not be read: " ++ error_text(error)))
      case Done{+facts}: do IO<String & String>:
        key : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT CASE WHEN json_valid(" ++ C.q(facts) ++ ") AND json_extract(" ++ C.q(facts) ++ ",'$.manifestKnown')=1 AND json_extract(" ++ C.q(facts) ++ ",'$.birthKnown')=1 THEN " ++ C.q(directory ++ "#manifest:") ++ " || json_extract(" ++ C.q(facts) ++ ",'$.attemptManifest') || ':birth:' || json_extract(" ++ C.q(facts) ++ ",'$.nativeBirth') ELSE '' END;")
        match key:
          case Fail{error}: IO.pure(String & String,("","Invocation witness for " ++ directory ++ " could not be decoded: " ++ error_text(error)))
          case Done{+value}:
            Bool.pick(String & String,String.is_empty(Tx.trim_nl(value)),("","Invocation witness for " ++ directory ++ " is unavailable. Host facts: " ++ facts),(Tx.trim_nl(value),""))

def outcome_exact(id: String, retained: Result<&1,&1,U32 & String,String>) -> Result<&1,&1,U32 & String,Unit>:
  match retained:
    case Fail{error}: Fail{error}
    case Done{row}: Bool.pick(Result<&1,&1,U32 & String,Unit>,String.eq(row,"1\n"),Done{Unit{}},Fail{(2,"Physical outcome " ++ id ++ " conflicts with the retained invocation.")})

def record_exit(db: String, player: String, +id: String, log: String, invocation: String, stderr: String, outcome: Outcome) -> IO(Unit):
  match outcome:
    case Ended{status,event,error,incomplete}: do IO<Unit>:
      ensured : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,Store.ensure_before_begin(db))
      witness : String & String <- Bool.pick(IO(String & String),String.is_empty(invocation),IO.pure(String & String,("","No native attempt directory was recorded.")),physical_invocation(db,invocation))
      (actual,invocation_cause)=witness
      retained : Result<&1,&1,U32 & String,String> <- Store.capture(String,IO.try(String,DB.Sql.query(db,C.outcome_sql(id,player,actual,invocation_cause,status,error,incomplete,generation_log(log,id),stderr))))
      stopped : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,Stop.exited(db,player,id,status,event,error,generation_log(log,id)))
      IO.pass(Unit,combine(ensured,combine(outcome_exact(id,retained),stopped)))

def player_finished(+db: String, player: String, +id: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    +saved : String <- IO.try(String,Store.commit(db,C.Delivery{id}))
    diagnostic_delivery : Result<&1,&1,U32 & String,String> <- Delivery.optional_notice(db,id ++ ":observation")
    delivered : Result<&1,&1,U32 & String,String> <- Delivery.turn_report(db,id,saved)
    exit_delivery : Result<&1,&1,U32 & String,String> <- Delivery.optional_notice(db,id ++ ":exit")
    stopped : Result<&1,&1,U32 & String,Unit> <- Stop.deliver(db,player,id)
    written : Result<&1,&1,U32 & String,Unit> <- T.Text.control_output(saved)
    IO.pure(Result<&1,&1,U32 & String,Unit>,combine(delivery_result(remember(remember(remember("",diagnostic_delivery),delivered),exit_delivery)),combine(stopped,written)))

# The managed Codex watcher calls this after committing an actual completed
# turn frame. The stored boundary supplies the original report recipient.
def notify_historical(+db: String, +id: String) -> IO(Unit):
  do IO<Unit>:
    historical : String <- IO.try(String,DB.Sql.query(db,"SELECT count(*) FROM historical_turns h JOIN turns t ON t.id=h.report_id JOIN messages m ON m.id=t.id WHERE h.report_id=" ++ C.q(id) ++ " AND h.worker=t.worker AND h.event=t.event AND h.body=m.body AND h.recipient=m.recipient AND m.sender=t.worker AND m.kind='report';"))
    exact : Unit <- Stop.error_result("Turn boundary " ++ id ++ " is absent and no exact historical report is retained.",String.eq(historical,"1\n"))
    old : String <- IO.try(String,Store.read(db,C.Delivery{id}))
    delivered : String <- IO.try(String,Delivery.turn_report_replay(db,id,old))
    fresh : String <- IO.try(String,Store.read(db,C.Delivery{id}))
    IO.try(Unit,T.Text.control_output(fresh))

def notify_report(+db: String, +id: String) -> IO(Unit):
  do IO<Unit>:
    upgraded : Unit <- Store.ensure_before_begin(db)
    saved : String <- IO.try(String,Store.read(db,C.TurnBoundary{id}))
    match String.is_empty(saved):
      case True{}: notify_historical(db,id)
      case False{}: do IO<Unit>:
        delivered : String <- IO.try(String,Delivery.turn_report_replay(db,id,saved))
        fresh : Result<&1,&1,U32 & String,String> <- Store.read(db,C.TurnBoundary{id})
        match fresh:
          case Fail{(code,cause)}: IO.die(Unit,code,"Report notification completed, but the current boundary could not be read: " ++ cause)
          case Done{state}: IO.try(Unit,T.Text.control_output(state))

def finish_parent(db: String, player: String, id: String, log: String, outcome: Outcome, parent: Bool) -> IO(Result<&1,&1,U32 & String,Unit>):
  match outcome:
    case Ended{+status,+event,error,incomplete}:
      match parent:
        case True{}: player_finished(db,player,id)
        case False{}: do IO<Result<&1,&1,U32 & String,Unit>>:
          output : String <- IO.try(String,DB.Sql.query(db,"WITH frame(value) AS (VALUES(" ++ C.q(event) ++ ")) SELECT json_object('session'," ++ C.q(player) ++ ",'status'," ++ C.q(status) ++ ",'event',CASE WHEN json_valid(value) THEN json(value) ELSE NULL END,'error'," ++ C.q(error) ++ ") FROM frame;"))
          written : Result<&1,&1,U32 & String,Unit> <- T.Text.control_output(output)
          refused : Result<&1,&1,U32 & String,String> <- Delivery.turn_report(db,id,output)
          IO.pure(Result<&1,&1,U32 & String,Unit>,combine(written,Delivery.wake_result(refused)))

def finish(+db: String, +player: String, id: String, log: String, outcome: Outcome) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    recipient : String <- IO.try(String,DB.Sql.query(db,"SELECT CASE WHEN EXISTS(SELECT 1 FROM messages m JOIN turns t ON t.id=m.id AND t.worker=m.sender JOIN turn_boundaries b ON b.report_id=t.id WHERE m.id=" ++ C.q(id) ++ " AND m.sender=" ++ C.q(player) ++ " AND m.recipient=json_extract(b.snapshot,'$.recipient') AND json_extract(b.snapshot,'$.routeStatus')='recorded') THEN 1 ELSE 0 END;"))
    finish_parent(db,player,id,log,outcome,String.eq(recipient,"1\n"))

def status_text(result: Result<&1,&1,U32 & String,String>) -> String:
  match result:
    case Fail{error}: "wait failed: " ++ error_text(error)
    case Done{status}: status

def send_result(first: Result<&1,&1,U32 & String,Unit>, closed: Result<&1,&1,U32 & String,Unit>) -> Result<&1,&1,U32 & String,Unit>:
  combine(first,closed)

def policy_level(policy: Logs.Policy) -> String:
  match policy:
    case Logs.Policy{level}: level

def input(+handle: U32, +prompt: String, +harness: String, level: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  Bool.pick(IO(Result<&1,&1,U32 & String,Unit>), String.eq(harness,"omp\n"),
    Omp.input(handle,prompt,level),
  Bool.pick(IO(Result<&1,&1,U32 & String,Unit>), String.eq(harness,"muse\n"),
    Muse.input(handle,prompt),
  Bool.pick(IO(Result<&1,&1,U32 & String,Unit>), String.eq(harness,"codex\n"),
    Codex.input(handle,prompt),
    Claude.input(handle,prompt))))

def close_input(handle: U32, open: Bool) -> IO(Result<&1,&1,U32 & String,Unit>):
  match open:
    case True{}: IO.pure(Result<&1,&1,U32 & String,Unit>,Done{Unit{}})
    case False{}: P.ProcessChild.close_stdin(handle)

def send_prompt(+handle: U32,prompt: String,+harness: String,level: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    sent : Result<&1,&1,U32 & String,Unit> <- input(handle,prompt,harness,level)
    closed : Result<&1,&1,U32 & String,Unit> <- close_input(handle,String.eq(harness,"omp\n"))
    IO.pure(Result<&1,&1,U32 & String,Unit>,send_result(sent,closed))

def prompt_sent(result: Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit>>) -> Result<&1,&1,U32 & String,Unit>:
  match result:
    case Fail{error}: Fail{error}
    case Done{sent}: sent

def captured_prompt(handle: U32, prompt: String, harness: String, level: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    sent : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit>> <- Store.capture(Result<&1,&1,U32 & String,Unit>,send_prompt(handle,prompt,harness,level))
    IO.pure(Result<&1,&1,U32 & String,Unit>,prompt_sent(sent))

def sender_prepared(result: Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Unit>)>) -> Maybe<Chan(Result<&1,&1,U32 & String,Unit>)> & String & Bool:
  match result:
    case Fail{error}: (None{},("Native input writer could not start: " ++ error_text(error),True{}))
    case Done{task}: (Some{task},("",False{}))

def join_sender(sender: Maybe<Chan(Result<&1,&1,U32 & String,Unit>)>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match sender:
    case None{}: IO.pure(Result<&1,&1,U32 & String,Unit>,Done{Unit{}})
    case Some{task}: do IO<Result<&1,&1,U32 & String,Unit>>:
      joined : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit>> <- Store.capture(Result<&1,&1,U32 & String,Unit>,IO.join(Result<&1,&1,U32 & String,Unit>,task))
      IO.pure(Result<&1,&1,U32 & String,Unit>,prompt_sent(joined))

def codex_report(db: String, player: String, id: String, event: String, empty: Bool, sealed: Bool) -> IO(Unit):
  match empty:
    case True{}: IO.pure(Unit,Unit{})
    case False{}: do IO<Unit>:
      saved : String <- IO.try(String,Store.apply(db,C.Observe{id,player,event,sealed}))
      IO.pure(Unit,Unit{})

def codex_result_sql(source: String) -> String:
  +events = "'[' || replace(trim(" ++ C.q(source) ++ ",char(10)),char(10),',') || ']'"
  "WITH frames(value) AS (SELECT " ++ events ++ ") SELECT json_object('type','result','is_error',json_extract(e.value,'$.type')='turn.failed','nativeEvent',json(e.value),'result',CASE WHEN json_extract(e.value,'$.type')='turn.failed' THEN json_extract(e.value,'$.error.message') ELSE (SELECT json_extract(m.value,'$.item.text') FROM json_each(frames.value) m WHERE m.key<e.key AND json_extract(m.value,'$.type')='item.completed' AND json_extract(m.value,'$.item.type')='agent_message' ORDER BY m.key DESC LIMIT 1) END) FROM frames,json_each(frames.value) e WHERE json_extract(e.value,'$.type') IN ('turn.completed','turn.failed') ORDER BY e.key DESC LIMIT 1;"

# Keep this invocation's latest Codex assistant message and terminal event.
def codex_finished(+db: String, player: String, id: String, +source: String, previous: String, codex: Bool, sealed: Bool) -> IO(String):
  match codex:
    case False{}: IO.pure(String,previous)
    case True{}: do IO<String>:
      +bounded_source : String <- IO.pure(String,Bool.pick(String,String.is_empty(source),previous,source))
      +event : String <- IO.try(String,DB.Sql.query(db,codex_result_sql(bounded_source)))
      saved : Unit <- codex_report(db,player,id,event,String.is_empty(event),sealed)
      IO.pure(String,event)

# The live issue-608-reclaim turn emitted its report in message_end, then an
# agent_end with messages=[] and messageCount=352. Keep the latest assistant
# message in this reader and use it when the terminal envelope omits messages.
# The message_end frame is written as received; the agent_end frame reaches the
# log as the compact projection, and the raw record stays in the attempt stdout
# spool of a retained receive until acknowledgement and in the provider's own
# journal.
def omp_message(db: String, +event: String, previous: String, enabled: Bool) -> IO(String):
  match enabled:
    case False{}: IO.pure(String,previous)
    case True{}: do IO<String>:
      message : String <- IO.try(String,DB.Sql.query(db,"WITH frame(value,previous) AS (VALUES(" ++ C.q(event) ++ "," ++ C.q(previous) ++ ")) SELECT CASE WHEN json_extract(value,'$.type')='message_end' AND json_extract(value,'$.message.role')='assistant' THEN json_extract(value,'$.message') ELSE previous END FROM frame;"))
      IO.pure(String,Tx.trim_nl(message))

# A completed provider error's response identity establishes when an elided
# terminal repeats observed history. Any later assistant start or completion
# updates the activity that the stream reached last.
def omp_activity_sql(+event: String, +previous: String) -> String:
  "WITH frame(value,previous) AS (VALUES(" ++ C.q(event) ++ "," ++ C.q(previous) ++ ")),activity(value) AS (SELECT CASE WHEN json_valid(previous) THEN previous ELSE json_object('kind','','id','','errors',json_array()) END FROM frame) SELECT CASE WHEN json_extract(frame.value,'$.message.role')='assistant' AND json_extract(frame.value,'$.type') IN ('message_start','message_end') THEN json_set(CASE WHEN json_extract(frame.value,'$.type')='message_end' AND json_extract(frame.value,'$.message.stopReason')='error' AND coalesce(json_extract(frame.value,'$.message.responseId'),'')<>'' AND NOT EXISTS(SELECT 1 FROM json_each(activity.value,'$.errors') e WHERE e.value=json_extract(frame.value,'$.message.responseId')) THEN json_insert(activity.value,'$.errors[#]',json_extract(frame.value,'$.message.responseId')) ELSE activity.value END,'$.kind',json_extract(frame.value,'$.type'),'$.id',coalesce(json_extract(frame.value,'$.message.responseId'),'')) ELSE activity.value END FROM frame,activity;"

def omp_activity(db: String, event: String, previous: String, enabled: Bool) -> IO(String):
  match enabled:
    case False{}: IO.pure(String,previous)
    case True{}: do IO<String>:
      activity : String <- IO.try(String,DB.Sql.query(db,omp_activity_sql(event,previous)))
      IO.pure(String,Tx.trim_nl(activity))

# The completion reader calls json_extract for content block fields. Keep
# object blocks on assistant messages in order and give non-array content an
# empty extraction list. Normalization changes nothing retained elsewhere: a
# retained receive keeps the raw frame stream in the attempt stdout spool until
# acknowledgement, and the provider's own journal holds the provider's raw
# record. The public log holds the compact projection of a terminal frame.
def omp_content_sql(+message: String) -> String:
  "CASE WHEN json_extract(" ++ message ++ ",'$.role')='assistant' THEN json_set(" ++ message ++ ",'$.content',json(CASE WHEN json_type(" ++ message ++ ",'$.content')='array' THEN coalesce((SELECT json_group_array(json(content.value)) FROM (SELECT c.value AS value FROM json_each(" ++ message ++ ",'$.content') c WHERE c.type='object' ORDER BY c.key) content),'[]') ELSE '[]' END)) ELSE json(" ++ message ++ ") END"

# Normalize extraction input for agent_end. JSON object messages and content
# blocks retain source order, and the raw frame stream stays in the attempt
# stdout spool of a retained receive until acknowledgement.
def omp_terminal_objects_sql(+source: String) -> String:
  "(SELECT count(*) FROM json_each(" ++ source ++ ",'$.messages') m WHERE m.type='object')"

def omp_terminal_kept_sql(+source: String) -> String:
  "coalesce((SELECT json_group_array(json(message.value)) FROM (SELECT " ++ omp_content_sql("m.value") ++ " AS value,m.key AS key FROM json_each(" ++ source ++ ",'$.messages') m WHERE m.type='object' ORDER BY m.key) message),'[]')"

# An elided terminal can carry earlier tool use or an already observed error.
# The stream's last assistant activity identifies the retained completion.
def omp_elided_completion_sql(+source: String, +message: String, +activity: String) -> String:
  +assistant = C.last_assistant_sql_expr(source)
  "CASE WHEN json_valid(" ++ message ++ ") AND json_valid(" ++ activity ++ ") THEN CASE WHEN (SELECT CASE WHEN tail.type='object' THEN coalesce(json_extract(tail.value,'$.role')='assistant',0) ELSE 0 END FROM json_each(" ++ source ++ ",'$.messages') tail ORDER BY tail.key DESC LIMIT 1)=0 AND coalesce(json_extract(" ++ assistant ++ ",'$.responseId'),'')<>'' AND json_extract(" ++ activity ++ ",'$.kind')='message_end' AND coalesce(json_extract(" ++ activity ++ ",'$.id'),'')<>'' AND json_extract(" ++ activity ++ ",'$.id')=json_extract(" ++ message ++ ",'$.responseId') AND json_extract(" ++ assistant ++ ",'$.responseId')<>json_extract(" ++ activity ++ ",'$.id') AND ((json_extract(" ++ assistant ++ ",'$.stopReason')='toolUse' AND json_extract(" ++ message ++ ",'$.stopReason')='stop') OR (json_extract(" ++ assistant ++ ",'$.stopReason')='error' AND EXISTS(SELECT 1 FROM json_each(" ++ activity ++ ",'$.errors') observed WHERE observed.value=json_extract(" ++ assistant ++ ",'$.responseId')))) THEN 1 ELSE 0 END ELSE 0 END"

# A new assistant start has no completed answer to restore into an empty terminal.
def omp_retained_answer_sql(+message: String, +activity: String) -> String:
  "CASE WHEN json_valid(" ++ message ++ ") THEN CASE WHEN json_valid(" ++ activity ++ ") THEN coalesce(json_extract(" ++ activity ++ ",'$.kind'),'')<>'message_start' ELSE 1 END ELSE 0 END"

def omp_terminal_messages_sql(+source: String, +message: String, +activity: String) -> String:
  +objects = omp_terminal_objects_sql(source)
  +kept = omp_terminal_kept_sql(source)
  "CASE WHEN " ++ objects ++ "=0 AND " ++ omp_retained_answer_sql(message,activity) ++ " THEN json_array(json(" ++ message ++ ")) WHEN " ++ omp_elided_completion_sql(source,message,activity) ++ "=1 THEN json_array(json(" ++ omp_content_sql(message) ++ ")) ELSE " ++ kept ++ " END"

# OMP may return valid terminal envelopes whose messages array contains a
# non-object metadata marker. Keep object messages in their original order for
# result extraction. The value here is the observed event the turns row
# receives. A terminal frame reaches the public log as the compact projection
# built by logs.bend terminal_object_sql. The raw frame stream stays in the
# attempt stdout spool of a retained receive until acknowledgement, and the
# provider's own journal holds the provider's raw record.
# The frame, fallback message and activity each enter the one-row relation once.
# Extraction reads their SQL columns.
def omp_terminal_sql(+event: String, +message: String, +activity: String) -> String:
  +messages = omp_terminal_messages_sql("frame.value","frame.message","frame.activity")
  "WITH frame(value,message,activity) AS (VALUES(" ++ C.q(event) ++ "," ++ C.q(message) ++ "," ++ C.q(activity) ++ ")) SELECT CASE WHEN json_valid(value) THEN CASE WHEN json_extract(value,'$.type')='agent_end' AND coalesce(json_extract(value,'$.isTerminal'),1)=1 THEN CASE WHEN json_type(value,'$.messages')='array' THEN json_set(value,'$.messages',json(" ++ messages ++ ")) WHEN " ++ omp_retained_answer_sql("frame.message","frame.activity") ++ " THEN json_set(value,'$.messages',json_array(json(frame.message))) ELSE value END ELSE value END ELSE value END FROM frame;"

def omp_terminal(db: String, +event: String, +message: String, activity: String, enabled: Bool) -> IO(String):
  match enabled:
    case False{}: IO.pure(String,event)
    case True{}: do IO<String>:
      normalized : String <- IO.try(String,DB.Sql.query(db,omp_terminal_sql(event,message,activity)))
      IO.pure(String,Tx.trim_nl(normalized))

# The root turn input identifies the admitted Muse invocation. Nested task
# streams can complete while that invocation is still running.
def primary_command_sql(+event: String) -> String:
  "WITH frame(value) AS (VALUES(" ++ C.q(event) ++ ")) SELECT CASE WHEN json_valid(value) THEN CASE WHEN json_extract(value,'$.payload_type')='turn.input.user' AND json_extract(value,'$.payload.kind')='turn_input_user' THEN coalesce(json_extract(value,'$.payload.command_id'),'') ELSE '' END ELSE '' END FROM frame;"

def primary_command(db: String, +event: String, +previous: String, muse: Bool) -> IO(String):
  match muse:
    case False{}: IO.pure(String,previous)
    case True{}: do IO<String>:
      found : String <- IO.try(String,DB.Sql.query(db,primary_command_sql(event)))
      selected : String <- IO.pure(String,Tx.trim_nl(found))
      IO.pure(String,Bool.pick(String,String.is_empty(previous),selected,previous))

def current_command(db: String, +event: String, +previous: String, muse: Bool) -> IO(String):
  match muse:
    case False{}: IO.pure(String,previous)
    case True{}: do IO<String>:
      found : String <- IO.try(String,DB.Sql.query(db,primary_command_sql(event)))
      +selected : String <- IO.pure(String,Tx.trim_nl(found))
      IO.pure(String,Bool.pick(String,String.is_empty(selected),previous,selected))

def primary_terminal_expr(+event: String, +primary: String) -> String:
  "CASE WHEN json_valid(" ++ event ++ ") THEN CASE WHEN json_extract(" ++ event ++ ",'$.payload.kind')='run_terminal' AND " ++ C.q(primary) ++ "<>'' AND json_extract(" ++ event ++ ",'$.payload.command_id')=" ++ C.q(primary) ++ " THEN 1 ELSE 0 END ELSE 0 END"

def primary_terminal_sql(+event: String, +primary: String) -> String:
  "WITH frame(value) AS (VALUES(" ++ C.q(event) ++ ")) SELECT " ++ primary_terminal_expr("frame.value",primary) ++ " FROM frame;"

def primary_terminal(db: String, +event: String, +primary: String, muse: Bool) -> IO(Bool):
  match muse:
    case False{}: do IO<Bool>:
      found : String <- IO.try(String,DB.Sql.query(db,"WITH frame(value) AS (VALUES(" ++ C.q(event) ++ ")) SELECT CASE WHEN json_valid(value) THEN " ++ C.terminal_expr("frame.value") ++ " ELSE 0 END FROM frame;"))
      IO.pure(Bool,String.eq(Tx.trim_nl(found),"1"))
    case True{}: do IO<Bool>:
      found : String <- IO.try(String,DB.Sql.query(db,primary_terminal_sql(event,primary)))
      IO.pure(Bool,String.eq(Tx.trim_nl(found),"1"))

# The generic terminal predicate is read once for each frame. Muse also binds
# an admitted terminal to the primary command of this receive.
def terminal_admitted(db: String, event: String, primary: String, candidate: Bool, muse: Bool) -> IO(Bool):
  match candidate muse:
    case False{} False{}: IO.pure(Bool,False{})
    case False{} True{}: IO.pure(Bool,False{})
    case True{} False{}: IO.pure(Bool,True{})
    case True{} True{}: primary_terminal(db,event,primary,True{})

# A completion identity may already name a delivered report or a different
# terminal. Compare the report body before committing so the upsert guard never
# turns a changed observation into a NOT NULL failure.
def completion_state_expr(+id: String, +player: String, +event: String) -> String:
  "CASE WHEN EXISTS(SELECT 1 FROM turns t JOIN messages m ON m.id=t.id JOIN turn_boundaries b ON b.report_id=t.id WHERE t.id=" ++ C.q(id) ++ " AND t.worker=" ++ C.q(player) ++ " AND t.event=" ++ event ++ " AND m.sender=t.worker AND m.kind='report' AND m.body=" ++ C.terminal_body_expr(event) ++ " AND m.recipient=coalesce(json_extract(b.snapshot,'$.recipient'),t.worker) AND coalesce(json_extract(b.snapshot,'$.native'),'')=coalesce(" ++ C.observed_native_expr(event) ++ ",json_extract(b.snapshot,'$.native'),'') AND coalesce(json_extract(b.snapshot,'$.directRequest'),'')=coalesce(" ++ C.direct_request_expr(id) ++ ",'')) THEN 'same' WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ " AND sender=" ++ C.q(player) ++ " AND kind='report' AND body=" ++ C.terminal_body_expr(event) ++ ") AND NOT EXISTS(SELECT 1 FROM turns WHERE id=" ++ C.q(id) ++ ") THEN '' WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ ") OR EXISTS(SELECT 1 FROM turns WHERE id=" ++ C.q(id) ++ ") THEN 'conflict' ELSE '' END"

def completion_state_sql(+id: String, +player: String, +event: String) -> String:
  "WITH frame(value) AS (VALUES(" ++ C.q(event) ++ ")) SELECT " ++ completion_state_expr(id,player,"frame.value") ++ " FROM frame;"

def completion_state(db: String, +id: String, +player: String, +event: String) -> IO(String):
  do IO<String>:
    state : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,completion_state_sql(id,player,event))
    match state:
      case Fail{error}: IO.pure(String,"read-error: " ++ error_text(error))
      case Done{value}: IO.pure(String,Tx.trim_nl(value))

def completion_state_event(db: String, id: String, player: String, event: String, admitted: Bool) -> IO(String):
  match admitted:
    case False{}: IO.pure(String,"")
    case True{}: completion_state(db,id,player,event)

def completion_note_id_sql(+id: String, +event: String) -> String:
  "WITH frame(value) AS (VALUES(" ++ C.q(event) ++ ")) SELECT " ++ C.q(id ++ ":observation-conflict:") ++ " || coalesce(json_extract(value,'$.id'),json_extract(value,'$.payload.command_id'),json_extract(value,'$.command_id'),'unknown') FROM frame;"

def completion_conflict_note(+db: String, player: String, +id: String, +event: String, conflict: Bool) -> IO(String):
  match conflict:
    case False{}: IO.pure(String,"")
    case True{}: do IO<String>:
      note_id : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,completion_note_id_sql(id,event))
      match note_id:
        case Fail{error}: IO.pure(String,"Terminal conflict identity could not be read: " ++ error_text(error))
        case Done{value}: do IO<String>:
          saved : Result<&1,&1,U32 & String,String> <- Store.apply(db,C.Report{Tx.trim_nl(value),player,"A native terminal produced output for report ID " ++ id ++ " after a different report already used that ID. The original report is preserved; this terminal event remains in the native log."})
          IO.pure(String,remember("",saved))

def terminal_observation_sealed(sealed: Bool, terminal: Bool, admitted: Bool, +state: String) -> Bool:
  match sealed:
    case True{}: True{}
    case False{}: Bool.and(terminal,Bool.or(Bool.not(admitted),Bool.not(String.is_empty(state))))

def observe_event(db: String, player: String, id: String, line: String, relevant: Bool, sealed: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  match relevant:
    case True{}: Store.apply(db,C.Observe{id,player,line,sealed})
    case False{}: IO.pure(Result<&1,&1,U32 & String,String>,Done{""})

# Later native episodes keep the first report and publish their own reports.
def deferred_terminal_sql(+event: String, +terminal: String) -> String:
  "WITH frame(value,terminal) AS (VALUES(" ++ C.q(event) ++ "," ++ C.q(terminal) ++ ")) SELECT CASE WHEN json_valid(value) THEN CASE WHEN value='' THEN 0 WHEN terminal='' THEN 0 WHEN value=terminal THEN 0 WHEN " ++ C.terminal_expr("frame.value") ++ " THEN 1 ELSE 0 END ELSE 0 END FROM frame;"

def muse_deferred_terminal_sql(+event: String, +terminal: String, +primary: String, +current: String) -> String:
  +candidate = primary_terminal_expr("frame.value",current)
  "WITH frame(value,terminal) AS (VALUES(" ++ C.q(event) ++ "," ++ C.q(terminal) ++ ")) SELECT CASE WHEN json_valid(value) THEN CASE WHEN value='' THEN 0 WHEN terminal='' THEN 0 WHEN value=terminal THEN 0 WHEN " ++ candidate ++ " THEN 1 ELSE 0 END ELSE 0 END FROM frame;"

# The note is written once: a later terminal frame must not try a second body
# under the same identity, which the same-identity store guard would refuse.
# The presence decision reads the note identity alone, so no message identity
# can name it.
def deferred_recorded_sql(+id: String) -> String:
  "SELECT CASE WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id ++ ":deferred") ++ ") THEN 1 ELSE 0 END;"

def deferred_pending_sql(+player: String) -> String:
  "SELECT " ++ Guidance.outstanding_sql(player) ++ ";"

def deferred_pending(+pending: String) -> String:
  Bool.pick(String,String.is_empty(pending),""," and the deferred guidance " ++ pending ++ " stays pending for the next receive")

def deferred_text(id: String, pending: String) -> String:
  "A later native terminal was observed after the report " ++ id ++ " was sealed; the episode is retained in the native log" ++ deferred_pending(pending) ++ "."

# A later OMP failure sends its observed status and diagnostic to the parent.
def deferred_failure_text(+id: String, +failure: String, +pending: String) -> String:
  "A later native terminal failed after the report " ++ id ++ " was sealed: " ++ failure ++ "; the episode is retained in the native log" ++ deferred_pending(pending) ++ "."

def write_deferred(+db: String, +player: String, +id: String, +failure: String, +pending: String, recorded: Bool) -> IO(String):
  match recorded:
    case True{}: IO.pure(String,"")
    case False{}: do IO<String>:
      noted : Result<&1,&1,U32 & String,String> <- Store.apply(db,C.Report{id ++ ":deferred",player,Bool.pick(String,String.is_empty(failure),deferred_text(id,pending),deferred_failure_text(id,failure,pending))})
      match noted:
        case Fail{error}: IO.pure(String,"Deferred report could not be stored: " ++ error_text(error))
        case Done{saved}: do IO<String>:
          written : Result<&1,&1,U32 & String,Unit> <- T.Text.control_output(saved)
          delivered : Result<&1,&1,U32 & String,String> <- Delivery.strict_notice(db,id ++ ":deferred","")
          IO.pure(String,append_write_error(remember("",delivered),written))

# The episode sequence names later terminal positions across raw-spool replay.
def deferred_report_id_sql(+id: String, +event: String, +episode: String) -> String:
  +text = "CASE WHEN json_type(frame.value,'$.result')='text' THEN json_extract(frame.value,'$.result') WHEN json_extract(frame.value,'$.payload.kind')='run_terminal' AND json_type(frame.value,'$.payload.text')='text' THEN json_extract(frame.value,'$.payload.text') ELSE " ++ C.assistant_text_sql_expr("frame.value") ++ " END"
  +failed = "coalesce(json_extract(frame.value,'$.is_error'),0)=1 OR (json_extract(frame.value,'$.payload.kind')='run_terminal' AND json_extract(frame.value,'$.payload.terminal')<>'completed') OR " ++ C.omp_terminal_error_sql_expr("frame.value")
  "WITH frame(value) AS (VALUES(" ++ C.q(event) ++ ")) SELECT CASE WHEN coalesce(" ++ text ++ ",'')<>'' OR " ++ failed ++ " THEN " ++ C.q(id ++ ":episode:" ++ episode) ++ " ELSE '' END FROM frame;"

def publish_deferred(+db: String, +player: String, +id: String, +event: String, +report_id: String, substantive: Bool) -> IO(String):
  match substantive:
    case False{}: do IO<String>:
      presence : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,deferred_recorded_sql(id))
      match presence:
        case Fail{error}: IO.pure(String,"Deferred note state could not be read: " ++ error_text(error))
        case Done{present}: do IO<String>:
          pending : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,deferred_pending_sql(player))
          match pending:
            case Fail{error}: IO.pure(String,"Deferred guidance could not be read: " ++ error_text(error))
            case Done{owed}: do IO<String>:
              failure : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT coalesce(" ++ C.omp_terminal_error_text_sql(event) ++ ",'');")
              match failure:
                case Fail{error}: IO.pure(String,"Deferred failure could not be read: " ++ error_text(error))
                case Done{cause}: write_deferred(db,player,id,Tx.trim_nl(cause),Tx.trim_nl(owed),String.eq(present,"1\n"))
    case True{}: do IO<String>:
      observed : Result<&1,&1,U32 & String,String> <- Store.apply(db,C.Observe{report_id,player,event,False{}})
      match observed:
        case Fail{error}: IO.pure(String,"Deferred terminal could not be stored: " ++ error_text(error))
        case Done{saved}: do IO<String>:
          delivered : Result<&1,&1,U32 & String,String> <- Delivery.turn_report(db,report_id,saved)
          written : Result<&1,&1,U32 & String,Unit> <- T.Text.control_output(saved)
          IO.pure(String,append_write_error(remember("",delivered),written))

def deferred_result(+db: String, +player: String, +id: String, +event: String, +report_id: String, substantive: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    published : Result<&1,&1,U32 & String,String> <- Store.capture(String,publish_deferred(db,player,id,event,report_id,substantive))
    match published:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
      case Done{failure}: IO.pure(Result<&1,&1,U32 & String,String>,Bool.pick(Result<&1,&1,U32 & String,String>,String.is_empty(failure),Done{""},Fail{(1,failure)}))

def deferred_link_sql(+id: String, +report_id: String, +invocation: String, +invocation_cause: String) -> String:
  "INSERT INTO turn_episode_links(report_id,root_report_id,invocation,invocation_cause) VALUES(" ++ C.q(report_id) ++ "," ++ C.q(id) ++ ",NULLIF(" ++ C.q(invocation) ++ ",'')," ++ C.q(invocation_cause) ++ ") ON CONFLICT(report_id) DO UPDATE SET later_invocation=excluded.invocation,later_cause=excluded.invocation_cause WHERE turn_episode_links.root_report_id=excluded.root_report_id AND turn_episode_links.invocation IS NULL AND turn_episode_links.later_invocation IS NULL AND excluded.invocation IS NOT NULL;"
  ++ "SELECT CASE WHEN EXISTS(SELECT 1 FROM turn_episode_links WHERE report_id=" ++ C.q(report_id) ++ " AND root_report_id=" ++ C.q(id) ++ " AND ((invocation IS NULLIF(" ++ C.q(invocation) ++ ",'') AND invocation_cause=" ++ C.q(invocation_cause) ++ ") OR (invocation IS NULL AND later_invocation=" ++ C.q(invocation) ++ " AND later_cause=" ++ C.q(invocation_cause) ++ "))) THEN 1 ELSE 0 END;"

# The native reader continues while a parent endpoint is held. Its owner joins
# delivery after collecting native output and the owned process result.
def record_deferred(+db: String, +player: String, +id: String, +event: String, +episode: String, +invocation: String, +invocation_cause: String, tasks: List<Chan(Result<&1,&1,U32 & String,String>)>, later: Bool) -> IO(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>):
  match later:
    case False{}: IO.pure(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>,(episode,("",tasks)))
    case True{}: do IO<String & String & List<Chan(Result<&1,&1,U32 & String,String>)>>:
      incremented : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT CAST(CAST(" ++ C.q(episode) ++ " AS INTEGER)+1 AS TEXT);")
      match incremented:
        case Fail{error}: IO.pure(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>,(episode,("Deferred episode could not be numbered: " ++ error_text(error),tasks)))
        case Done{increment}: do IO<String & String & List<Chan(Result<&1,&1,U32 & String,String>)>>:
          +next_episode : String <- IO.pure(String,Tx.trim_nl(increment))
          found : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,deferred_report_id_sql(id,event,next_episode))
          match found:
            case Fail{error}: IO.pure(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>,(next_episode,("Deferred report identity could not be read: " ++ error_text(error),tasks)))
            case Done{found_id}: do IO<String & String & List<Chan(Result<&1,&1,U32 & String,String>)>>:
              +report_id : String <- IO.pure(String,Tx.trim_nl(found_id))
              match String.is_empty(report_id):
                case True{}: do IO<String & String & List<Chan(Result<&1,&1,U32 & String,String>)>>:
                  launched : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,String>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,String>),IO.fork(Result<&1,&1,U32 & String,String>,deferred_result(db,player,id,event,report_id,False{})))
                  match launched:
                    case Fail{error}: IO.pure(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>,(next_episode,("Deferred note could not start: " ++ error_text(error),tasks)))
                    case Done{task}: IO.pure(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>,(next_episode,("",task <> tasks)))
                case False{}: do IO<String & String & List<Chan(Result<&1,&1,U32 & String,String>)>>:
                  linked : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,deferred_link_sql(id,report_id,invocation,invocation_cause))
                  match linked:
                    case Fail{error}: IO.pure(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>,(next_episode,("Deferred invocation link could not be stored: " ++ error_text(error),tasks)))
                    case Done{row}: Bool.pick(IO(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>),String.eq(row,"1\n"),
                      do IO<String & String & List<Chan(Result<&1,&1,U32 & String,String>)>>:
                        launched : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,String>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,String>),IO.fork(Result<&1,&1,U32 & String,String>,deferred_result(db,player,id,event,report_id,True{})))
                        match launched:
                          case Fail{error}: IO.pure(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>,(next_episode,("Deferred report could not start: " ++ error_text(error),tasks)))
                          case Done{task}: IO.pure(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>,(next_episode,("",task <> tasks))),
                      IO.pure(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>,(next_episode,("Deferred invocation link conflicts with its retained report.",tasks))))

def deferred_query(event: String, terminal: String, primary: String, current: String, muse: Bool) -> String:
  match muse:
    case False{}: deferred_terminal_sql(event,terminal)
    case True{}: muse_deferred_terminal_sql(event,terminal,primary,current)

# Only a later terminal can produce this note. Progress frames keep draining
# without constructing a query that embeds the saved terminal.
def deferred_note(+db: String, player: String, id: String, +event: String, terminal: String, primary: String, current: String, episode: String, invocation: String, invocation_cause: String, tasks: List<Chan(Result<&1,&1,U32 & String,String>)>, enabled: Bool, muse: Bool) -> IO(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>):
  match enabled:
    case False{}: IO.pure(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>,(episode,("",tasks)))
    case True{}: do IO<String & String & List<Chan(Result<&1,&1,U32 & String,String>)>>:
      query : String <- IO.pure(String,deferred_query(event,terminal,primary,current,muse))
      later : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,query)
      match later:
        case Fail{error}: IO.pure(String & String & List<Chan(Result<&1,&1,U32 & String,String>)>,(episode,("Deferred terminal state could not be read: " ++ error_text(error),tasks)))
        case Done{row}: record_deferred(db,player,id,event,episode,invocation,invocation_cause,tasks,String.eq(row,"1\n"))

# Read the OMP frame type once for level filtering and event observation.
def omp_frame_kind(db: String, line: String, omp: Bool) -> IO(String):
  match omp:
    case False{}: IO.pure(String,"")
    case True{}: IO.try(String,DB.Sql.query(db,"WITH frame(value) AS (VALUES(" ++ C.q(line) ++ ")) SELECT CASE WHEN json_valid(value) THEN CASE json_extract(value,'$.type') WHEN 'message_update' THEN 'message_update' WHEN 'tool_execution_update' THEN 'tool_execution_update' WHEN 'message_start' THEN 'message_start' WHEN 'response' THEN 'response' WHEN 'message_end' THEN 'message_end' WHEN 'tool_execution_start' THEN 'tool_execution_start' WHEN 'tool_execution_end' THEN 'tool_execution_end' WHEN 'turn_end' THEN 'turn_end' WHEN 'agent_end' THEN 'agent_end' WHEN 'extension_ui_request' THEN 'extension_ui_request' ELSE '' END ELSE '' END FROM frame;"))

# Codex command pairs use the text identifier at item.id. Unidentified and
# unrelated frames keep an empty kind and remain at every level.
def codex_frame_kind(db: String, line: String) -> IO(String):
  IO.try(String,DB.Sql.query(db,"WITH frame(value) AS (VALUES(" ++ C.q(line) ++ ")) SELECT CASE WHEN json_valid(value) THEN CASE WHEN json_extract(value,'$.item.type')='command_execution' AND json_type(value,'$.item.id')='text' AND json_extract(value,'$.item.id')<>'' THEN CASE json_extract(value,'$.type') WHEN 'item.started' THEN 'codex_command_start' WHEN 'item.completed' THEN 'codex_command_end' ELSE '' END ELSE '' END ELSE '' END FROM frame;"))

def frame_kind_selected(db: String, line: String, harness: String, codex: Bool) -> IO(String):
  match codex:
    case True{}: codex_frame_kind(db,line)
    case False{}: omp_frame_kind(db,line,String.eq(harness,"omp\n"))

def frame_kind(db: String, line: String, +harness: String) -> IO(String):
  frame_kind_selected(db,line,harness,String.eq(harness,"codex\n"))

# The requested selection is active only when the server answered the
# set_event_filter request successfully with that exact selection: the echoed
# events value must equal the requested events JSON and the echoed
# messageUpdates value must match it, null with full and the array with delta.
# A successful answer without that selection is unconfirmed, an unsuccessful
# answer is refused, and a response for another command or any other line
# leaves the turn's mode unchanged. The nested CASE keeps json extraction
# behind the validity check, so unrelated non-JSON native output never becomes
# an observer error. The requested selection is captured when the turn starts.
def filter_mode_sql(+line: String, +requested: String) -> String:
  "SELECT CASE WHEN json_valid(" ++ C.q(line) ++ ") THEN CASE WHEN json_extract(" ++ C.q(line) ++ ",'$.type')='response' AND json_extract(" ++ C.q(line) ++ ",'$.id')='baton:filter' AND json_extract(" ++ C.q(line) ++ ",'$.command')='set_event_filter' THEN CASE WHEN json_extract(" ++ C.q(line) ++ ",'$.success')=1 THEN CASE WHEN CASE WHEN " ++ C.q(requested) ++ "='unknown' THEN 0 WHEN " ++ C.q(requested) ++ "='null' THEN json_type(" ++ C.q(line) ++ ",'$.data.events')='null' AND json_extract(" ++ C.q(line) ++ ",'$.data.messageUpdates')='full' ELSE CASE WHEN json_type(" ++ C.q(line) ++ ",'$.data.events')='array' THEN json(json_extract(" ++ C.q(line) ++ ",'$.data.events'))=json(" ++ C.q(requested) ++ ") AND json_extract(" ++ C.q(line) ++ ",'$.data.messageUpdates')='delta' ELSE 0 END END THEN CASE WHEN " ++ C.q(requested) ++ "='null' THEN 'null+full' ELSE 'array+delta' END ELSE 'unconfirmed' END ELSE 'refused' END ELSE '' END ELSE '' END;"

def filter_mode(db: String, +line: String, omp: Bool, +requested: String) -> IO(String):
  match omp:
    case False{}: IO.pure(String,"")
    case True{}: IO.try(String,DB.Sql.query(db,filter_mode_sql(line,requested)))

def filter_lines(+state: String, +requested: String, omp: Bool) -> List<String>:
  match omp:
    case False{}: Nil{}
    case True{}: [Omp.filter_note(state,requested)]

def terminal_event(event: String, previous: String, selected: Bool) -> IO(String):
  match selected:
    case False{}: IO.pure(String,previous)
    case True{}: IO.pure(String,event)

def codex_frames(db: String, +previous: String, +line: String, codex: Bool) -> IO(String):
  match codex:
    case False{}: IO.pure(String,previous)
    case True{}: do IO<String>:
      value : String <- IO.try(String,DB.Sql.query(db,"SELECT CASE WHEN json_valid(" ++ C.q(line) ++ ") THEN CASE WHEN json_extract(" ++ C.q(line) ++ ",'$.type')='item.completed' AND json_extract(" ++ C.q(line) ++ ",'$.item.type')='agent_message' THEN " ++ C.q(line) ++ " WHEN json_extract(" ++ C.q(line) ++ ",'$.type') IN ('turn.completed','turn.failed') THEN CASE WHEN " ++ C.q(previous) ++ "='' THEN " ++ C.q(line) ++ " ELSE " ++ C.q(previous) ++ " || char(10) || " ++ C.q(line) ++ " END ELSE " ++ C.q(previous) ++ " END ELSE " ++ C.q(previous) ++ " END;"))
      IO.pure(String,Tx.trim_nl(value))

# The checkpoint contains each incomplete identity's newest frame and stays
# available when the native observer exits before its EOF handler runs.
def checkpoint(enabled: Bool, +log: String, held: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  Bool.pick(IO(Result<&1,&1,U32 & String,Unit>),Bool.or(Bool.not(enabled),String.is_empty(log)),
    IO.pure(Result<&1,&1,U32 & String,Unit>,Done{Unit{}}),
    Checkpoint.LogCheckpoint.save(log ++ ".pending",Tx.join("\n",Logs.flush(held))))

def checkpoint_written(written: Result<&1,&1,U32 & String,Unit>, enabled: Bool, log: String, held: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  match written:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{error})
    case Done{unit}: checkpoint(enabled,log,held)

# A later direct turn appends an earlier observer's incomplete checkpoint
# before producing new frames. Removal follows the successful append.
def checkpoint_restore_read(found: Result<&1,&1,U32 & String,String>, +log: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  match found:
    case Fail{(+code,text)}:
      IO.pure(Result<&1,&1,U32 & String,Unit>,Bool.pick(Result<&1,&1,U32 & String,Unit>,U32.is_eq(code,2),Done{Unit{}},Fail{(code,text)}))
    case Done{text}:
      do IO<Result<&1,&1,U32 & String,Unit>>:
        written : Result<&1,&1,U32 & String,Unit> <- T.Text.append(log,text ++ "\n")
        cleared : Result<&1,&1,U32 & String,Unit> <- checkpoint_written(written,True{},log,"")
        IO.pure(Result<&1,&1,U32 & String,Unit>,cleared)

def checkpoint_restore_file(+log: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    found : Result<&1,&1,U32 & String,String> <- T.Text.read(log ++ ".pending")
    checkpoint_restore_read(found,log)

def checkpoint_restore(+log: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  Bool.pick(IO(Result<&1,&1,U32 & String,Unit>),String.is_empty(log),
    IO.pure(Result<&1,&1,U32 & String,Unit>,Done{Unit{}}),checkpoint_restore_file(log))

def with_restore_result(-A: Type, result: Result<&1,&1,U32 & String,Unit>, next: String -> Bool -> IO(A)) -> IO(A):
  match result:
    case Fail{error}: next(error_text(error),True{})
    case Done{unit}: next("",False{})

# The host returns a right-nested line, notice and subscription status.
type WakeRead is Data:
  AwakeEnd{notice: String, active: Bool, readError: String}
  AwakeLine{line: String, notice: String, active: Bool, readError: String}

def wake_read(line: Maybe<String>, notice: String, active: Bool, read_error: String) -> WakeRead:
  match line:
    case None{}: AwakeEnd{notice,active,read_error}
    case Some{text}: AwakeLine{text,notice,active,read_error}

def subscribe_fields(opened: Result<&1,&1,U32 & String,U32 & String>) -> Sigma<&2,&2,U32,_ => Bool>:
  match opened:
    case Fail{error}: (0,False{})
    case Done{(sub,readiness)}: (sub,True{})

def subscribe_handle(opened: Sigma<&2,&2,U32,_ => Bool>) -> U32:
  match opened:
    case (sub,active): sub

def subscribe_active(opened: Sigma<&2,&2,U32,_ => Bool>) -> Bool:
  match opened:
    case (sub,active): active

def wake_close(sub: U32, active: Bool) -> IO(Result<&1,&1,U32 & String,Unit>):
  Bool.pick(IO(Result<&1,&1,U32 & String,Unit>),active,Custody.Instance.unsubscribe(sub),IO.pure(Result<&1,&1,U32 & String,Unit>,Done{Unit{}}))

def plain_wake_result(result: Result<&1,&1,U32 & String,Maybe<String>>) -> Result<&1,&1,U32 & String,WakeRead>:
  match result:
    case Fail{error}: Fail{error}
    case Done{line}: Done{wake_read(line,"",False{},"")}

def plain_wake_line(read: U32) -> IO(Result<&1,&1,U32 & String,WakeRead>):
  do IO<Result<&1,&1,U32 & String,WakeRead>>:
    line : Result<&1,&1,U32 & String,Maybe<String>> <- P.ProcessChild.read_line(read)
    IO.pure(Result<&1,&1,U32 & String,WakeRead>,plain_wake_result(line))

def notice_wake_value(sub: U32, value: Maybe<String> & (String & U32)) -> IO(Result<&1,&1,U32 & String,WakeRead>):
  (line,(notice,health))=value
  +active=U32.is_eq(health,1)
  do IO<Result<&1,&1,U32 & String,WakeRead>>:
    closed : Result<&1,&1,U32 & String,Unit> <- wake_close(sub,Bool.not(active))
    match closed:
      case Done{unit}: IO.pure(Result<&1,&1,U32 & String,WakeRead>,Done{wake_read(line,notice,active,"")})
      case Fail{cause}: IO.pure(Result<&1,&1,U32 & String,WakeRead>,Done{wake_read(line,notice,True{},"Guidance subscription close failed: " ++ error_text(cause))})

def plain_after_notice_error(read: U32, original: U32 & String, closed: Result<&1,&1,U32 & String,Unit>) -> IO(Result<&1,&1,U32 & String,WakeRead>):
  do IO<Result<&1,&1,U32 & String,WakeRead>>:
    line : Result<&1,&1,U32 & String,Maybe<String>> <- P.ProcessChild.read_line(read)
    +cause : String <- IO.pure(String,append_write_error("Guidance awake read failed: " ++ error_text(original),closed))
    match line:
      case Fail{later}: IO.pure(Result<&1,&1,U32 & String,WakeRead>,Fail{(1,cause ++ "; plain read failed: " ++ error_text(later))})
      case Done{value}: IO.pure(Result<&1,&1,U32 & String,WakeRead>,Done{wake_read(value,"",False{},cause)})

def notice_wake_result(+read: U32, sub: U32, result: Result<&1,&1,U32 & String,Maybe<String> & (String & U32)>) -> IO(Result<&1,&1,U32 & String,WakeRead>):
  match result:
    case Fail{error}: do IO<Result<&1,&1,U32 & String,WakeRead>>:
      closed : Result<&1,&1,U32 & String,Unit> <- Custody.Instance.unsubscribe(sub)
      plain_after_notice_error(read,error,closed)
    case Done{value}: notice_wake_value(sub,value)

def notice_wake_line(+read: U32, +sub: U32) -> IO(Result<&1,&1,U32 & String,WakeRead>):
  do IO<Result<&1,&1,U32 & String,WakeRead>>:
    result : Result<&1,&1,U32 & String,Maybe<String> & (String & U32)> <- P.ProcessChild.read_awake(read,sub)
    notice_wake_result(read,sub,result)

def wake_line(+read: U32, sub: U32, active: Bool) -> IO(Result<&1,&1,U32 & String,WakeRead>):
  Bool.pick(IO(Result<&1,&1,U32 & String,WakeRead>),active,notice_wake_line(read,sub),plain_wake_line(read))

@unsafe
def consume_exhausted(+db: String, +player: String, +id: String, +log: String, held: String, +log_failed: Bool, +handle: U32, +harness: String, codex_log: String, terminal: String, filter: String, requested: String, first_error: String, sender: Maybe<Chan(Result<&1,&1,U32 & String,Unit>)>, +attempt: String, +checkpoint_state: Observer.State, +incomplete_observation: Bool, deliveries: List<Chan(Result<&1,&1,U32 & String,String>)>, wake_sub: U32, wake_on: Bool) -> IO(Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>):
  do IO<Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>>:
    +wake_closed : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,Unit> <- shared_result_io(Unit,wake_close(wake_sub,wake_on))
    +sent : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,Unit> <- shared_result_io(Unit,join_sender(sender))
    +status : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,String> <- shared_result_io(String,Store.capture(String,IO.try(String,P.ProcessChild.wait(handle))))
    output_lines : List<String> <- IO.pure(List<String>,List.append(&1,String,Logs.flush(held),filter_lines(filter,requested,String.eq(harness,"omp\n"))))
    +positioned : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,String> <- shared_result_io(String,Store.capture(String,IO.try(String,Logs.write_positioned(log,output_lines,Observer.output(checkpoint_state),Bool.or(log_failed,Observer.output_done(checkpoint_state)),Bool.not(String.is_empty(attempt)),True{}))))
    +flushed : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,Unit> <- shared_result_io(Unit,IO.pure(Result<&1,&1,U32 & String,Unit>,Logs.position_write(log,unshared_result(String,positioned))))
    +write_failed : Bool <- IO.pure(Bool,Logs.failed_now(log_failed,unshared_result(Unit,flushed)))
    event_status : String & String <- guarded(String,"Codex final observation",terminal,codex_finished(db,player,id,codex_log,terminal,String.eq(harness,"codex\n"),write_failed))
    (+event,+event_error)=event_status
    +checkpoint_done : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,Unit> <- shared_result_io(Unit,Store.capture(Unit,IO.try(Unit,checkpoint(Bool.and(String.is_empty(attempt),Bool.not(write_failed)),log,""))))
    +closed : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,String> <- shared_result_io(String,Store.capture(String,IO.try(String,NativeRequests.closed(db,attempt,Bool.not(String.is_empty(attempt))))))
    +checkpoint_enabled : Bool <- IO.pure(Bool,Bool.and(Bool.not(String.is_empty(attempt)),Bool.and(Bool.not(incomplete_observation),Bool.and(Bool.not(write_failed),Bool.and(Bool.not(Observer.output_done(checkpoint_state)),Bool.not(observation_store_failed(unshared_result(String,closed))))))))
    +checkpointed : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,Unit> <- shared_result_io(Unit,Store.capture(Unit,IO.try(Unit,Observer.commit(db,handle,Observer.finish_output(checkpoint_state,Logs.position(Observer.output(checkpoint_state),unshared_result(String,positioned))),checkpoint_enabled))))
    checkpoint_notice : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,checkpoint_failure_notice(db,player,id,attempt,checkpoint_enabled,unshared_result(Unit,checkpointed)))
    sent_error : String <- IO.pure(String,append_write_error(append_write_error(first_error,unshared_result(Unit,wake_closed)),unshared_result(Unit,sent)))
    waited_error : String <- IO.pure(String,append_store_error(sent_error,unshared_result(String,status)))
    log_error : String <- IO.pure(String,append_write_error(append_write_error(append_write_error(waited_error,unshared_result(Unit,flushed)),unshared_result(Unit,checkpoint_done)),unshared_result(Unit,checkpointed)))
    +error : String <- IO.pure(String,append_write_error(append_error(append_store_error(log_error,unshared_result(String,closed)),event_error),checkpoint_notice))
    +incomplete : Bool <- IO.pure(Bool,Bool.or(incomplete_observation,Bool.or(Bool.not(String.is_empty(event_error)),Bool.or(checkpoint_write_failed(checkpoint_notice),Bool.or(checkpoint_write_failed(unshared_result(Unit,wake_closed)),Bool.or(wait_failed(unshared_result(String,status)),Bool.or(checkpoint_write_failed(unshared_result(Unit,sent)),Bool.or(checkpoint_write_failed(unshared_result(Unit,flushed)),Bool.or(checkpoint_write_failed(unshared_result(Unit,checkpoint_done)),Bool.or(checkpoint_write_failed(unshared_result(Unit,checkpointed)),observation_store_failed(unshared_result(String,closed))))))))))))
    IO.pure(Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>,(Ended{status_text(unshared_result(String,status)),event,error,incomplete},deliveries))

@unsafe
def consume(+db: String, +player: String, +id: String, +log: String, +policy: Logs.Policy, +held: String, +log_failed: Bool, +handle: U32, +harness: String, +cursor: String, +last_message: String, +primary: String, +current: String, +terminal: String, +filter: String, +requested: String, +codex_log: String, +first_error: String, +sender: Maybe<Chan(Result<&1,&1,U32 & String,Unit>)>, +attempt: String, +checkpoint_state: Observer.State, +incomplete_observation: Bool, +wake_sub: U32, wake_on: Bool, deliveries: List<Chan(Result<&1,&1,U32 & String,String>)>, result: Result<&1,&1,U32 & String,WakeRead>) -> IO(Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>):
  match result:
    case Fail{error}: do IO<Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>>:
      wake_closed : Result<&1,&1,U32 & String,Unit> <- wake_close(wake_sub,wake_on)
      closed : Result<&1,&1,U32 & String,Unit> <- P.ProcessChild.close_stdin(handle)
      sent : Result<&1,&1,U32 & String,Unit> <- join_sender(sender)
      +waited : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,String> <- shared_result_io(String,Store.capture(String,IO.try(String,P.ProcessChild.wait(handle))))
      +positioned : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,String> <- shared_result_io(String,Store.capture(String,IO.try(String,Logs.write_positioned(log,Logs.flush(held),Observer.output(checkpoint_state),log_failed,Bool.not(String.is_empty(attempt)),False{}))))
      +flushed : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,Unit> <- shared_result_io(Unit,IO.pure(Result<&1,&1,U32 & String,Unit>,Logs.position_write(log,unshared_result(String,positioned))))
      +write_failed : Bool <- IO.pure(Bool,Logs.failed_now(log_failed,unshared_result(Unit,flushed)))
      checkpoint_done : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.try(Unit,checkpoint(Bool.and(String.is_empty(attempt),Bool.not(write_failed)),log,"")))
      named_position : Result<&1,&1,U32 & String,String> <- Store.capture(String,IO.try(String,Logs.write_positioned(log,Logs.interrupted(held),Logs.position(Observer.output(checkpoint_state),unshared_result(String,positioned)),write_failed,Bool.not(String.is_empty(attempt)),True{})))
      named : Result<&1,&1,U32 & String,Unit> <- IO.pure(Result<&1,&1,U32 & String,Unit>,Logs.position_write(log,named_position))
      read_error : String <- IO.pure(String,append_error(first_error,"Native output read failed: " ++ error_text(error)))
      sent_error : String <- IO.pure(String,append_write_error(append_write_error(append_write_error(read_error,wake_closed),closed),sent))
      waited_error : String <- IO.pure(String,append_store_error(sent_error,unshared_result(String,waited)))
      error : String <- IO.pure(String,append_write_error(append_write_error(append_write_error(waited_error,unshared_result(Unit,flushed)),checkpoint_done),named))
      IO.pure(Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>,(Ended{status_text(unshared_result(String,waited)),terminal,error,True{}},deliveries))
    case Done{AwakeEnd{+notice,+alive,+readError}}: do IO<Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>>:
      drain_status : String & String <- guarded(String,"Pending guidance",cursor,Guidance.awake_pending(db,player,handle,cursor,Bool.and(String.eq(harness,"omp\n"),Bool.and(Bool.not(String.is_empty(notice)),String.is_empty(terminal)))))
      (+drained,+drain_error)=drain_status
      continuation : (List<Chan(Result<&1,&1,U32 & String,String>)> -> IO(Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>)) <- IO.pure(List<Chan(Result<&1,&1,U32 & String,String>)> -> IO(Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>),Bool.pick(List<Chan(Result<&1,&1,U32 & String,String>)> -> IO(Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>),String.is_empty(notice),
        pending => consume_exhausted(db,player,id,log,held,log_failed,handle,harness,codex_log,terminal,filter,requested,append_error(append_error(first_error,readError),drain_error),sender,attempt,checkpoint_state,Bool.or(incomplete_observation,Bool.or(Bool.not(String.is_empty(readError)),Bool.not(String.is_empty(drain_error)))),pending,wake_sub,alive),
        pending => do IO<Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>>:
          next : Result<&1,&1,U32 & String,WakeRead> <- wake_line(handle,wake_sub,alive)
          consume(db,player,id,log,policy,held,log_failed,handle,harness,drained,last_message,primary,current,terminal,filter,requested,codex_log,append_error(append_error(first_error,readError),drain_error),sender,attempt,checkpoint_state,Bool.or(incomplete_observation,Bool.or(Bool.not(String.is_empty(readError)),Bool.not(String.is_empty(drain_error)))),wake_sub,alive,pending,next)))
      continuation(deliveries)
    case Done{AwakeLine{+line,notice,+alive,+readError}}:
      do IO<Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>>:
        drain_status : String & String <- guarded(String,"Pending guidance",cursor,Guidance.awake_pending(db,player,handle,cursor,Bool.and(String.eq(harness,"omp\n"),Bool.and(Bool.not(String.is_empty(notice)),String.is_empty(terminal)))))
        (+drained,+drain_error)=drain_status
        policy_status : Logs.Policy & String <- guarded(Logs.Policy,"Log policy",policy,Logs.level_open(db,player))
        (+current_policy,+policy_error)=policy_status
        kind_status : String & String <- guarded(String,"Native frame kind","",frame_kind(db,line,harness))
        (+kind,+kind_error)=kind_status
        identity_status : String & String <- guarded(String,"Native frame identity","",Logs.frame_identity(db,line,Tx.trim_nl(kind),String.eq(harness,"omp\n")))
        (+frame_key,+identity_error)=identity_status
        +message_frame : Bool <- IO.pure(Bool,Bool.and(String.eq(harness,"omp\n"),String.eq(Tx.trim_nl(kind),"message_end")))
        message_status : String & String <- guarded(String,"OMP message",last_message,omp_message(db,line,last_message,message_frame))
        (+message,+message_error)=message_status
        +activity_frame : Bool <- IO.pure(Bool,Bool.and(String.eq(harness,"omp\n"),Bool.or(String.eq(Tx.trim_nl(kind),"message_start"),String.eq(Tx.trim_nl(kind),"message_end"))))
        activity_status : String & String <- guarded(String,"OMP activity",Observer.omp_activity(checkpoint_state),omp_activity(db,line,Observer.omp_activity(checkpoint_state),activity_frame))
        (+activity,+activity_error)=activity_status
        event_status : String & String <- guarded(String,"OMP terminal","",omp_terminal(db,line,message,activity,Bool.and(String.eq(harness,"omp\n"),String.eq(Tx.trim_nl(kind),"agent_end"))))
        (+event,+event_error)=event_status
        retained_status : String & String <- guarded(String,"Native log projection",line,Logs.retained(db,current_policy,Tx.trim_nl(kind),line,event,log))
        (+kept,+retained_error)=retained_status
        +frame_error : String <- IO.pure(String,append_error(append_error(append_error(append_error(drain_error,policy_error),kind_error),identity_error),append_error(append_error(message_error,activity_error),append_error(event_error,retained_error))))
        step : List<String> & String <- IO.pure(List<String> & String,Logs.frame_step(current_policy,Tx.trim_nl(kind),frame_key,kept,held))
        with_frame_step(Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>,step,lines => next_held_value => do IO<Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>>:
          +next_held : String <- IO.pure(String,next_held_value)
          +positioned : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,String> <- shared_result_io(String,Store.capture(String,IO.try(String,Logs.write_positioned(log,lines,Observer.output(checkpoint_state),log_failed,Bool.not(String.is_empty(attempt)),False{}))))
          +logged : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,Unit> <- shared_result_io(Unit,IO.pure(Result<&1,&1,U32 & String,Unit>,Logs.position_write(log,unshared_result(String,positioned))))
          +saved_checkpoint : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,Unit> <- shared_result_io(Unit,Store.capture(Unit,IO.try(Unit,checkpoint_written(unshared_result(Unit,logged),Bool.and(String.is_empty(attempt),Bool.and(Bool.not(log_failed),Bool.not(String.eq(held,next_held)))),log,next_held))))
          +written : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,Unit> <- shared_result_io(Unit,IO.pure(Result<&1,&1,U32 & String,Unit>,Logs.first_failure(unshared_result(Unit,saved_checkpoint),unshared_result(Unit,logged))))
          +failed : Bool <- IO.pure(Bool,Logs.failed_now(log_failed,unshared_result(Unit,written)))
          +relevant : Bool <- IO.pure(Bool,Guidance.relevant(kind,String.eq(harness,"omp\n")))
          +sealed : Bool <- IO.pure(Bool,Bool.not(String.is_empty(terminal)))
          cursor_status : String & String <- guarded(String,"Guidance observation",drained,Guidance.observe(db,player,handle,line,drained,Bool.and(String.eq(harness,"omp\n"),relevant)))
          (+next_cursor,+cursor_error)=cursor_status
          primary_status : String & String <- guarded(String,"Primary command",primary,primary_command(db,event,primary,String.eq(harness,"muse\n")))
          (+next_primary,+primary_error)=primary_status
          current_status : String & String <- guarded(String,"Current command",current,current_command(db,event,current,String.eq(harness,"muse\n")))
          (+next_current,+current_error)=current_status
          terminal_status : Bool & String <- guarded(Bool,"Terminal classification",False{},primary_terminal(db,event,"",False{}))
          (+terminal_frame,+terminal_error)=terminal_status
          admitted_status : Bool & String <- guarded(Bool,"Terminal admission",False{},terminal_admitted(db,event,next_primary,terminal_frame,String.eq(harness,"muse\n")))
          (+admitted,+admitted_error)=admitted_status
          state_status : String & String <- guarded(String,"Completion state","read-error: unavailable",completion_state_event(db,id,player,event,Bool.and(admitted,Bool.not(sealed))))
          (+state,+state_read_error)=state_status
          +state_error : String <- IO.pure(String,Bool.pick(String,String.eq(state,"conflict"),"Terminal observation conflicts with sealed report " ++ id ++ ".",Bool.pick(String,Tx.starts_with(state,"read-error: "),state,"")))
          +observation_sealed : Bool <- IO.pure(Bool,terminal_observation_sealed(sealed,terminal_frame,admitted,state))
          conflict_status : String & String <- guarded(String,"Conflict notice","",completion_conflict_note(db,player,id,event,String.eq(state,"conflict")))
          (+conflict_note,+conflict_error)=conflict_status
          +codex_frame : Bool <- IO.pure(Bool,String.eq(harness,"codex\n"))
          codex_status : String & String <- guarded(String,"Codex frame",codex_log,codex_frames(db,codex_log,line,codex_frame))
          (+codex_state,+codex_error)=codex_status
          mode_status : String & String <- guarded(String,"Event filter","",filter_mode(db,line,Bool.and(String.eq(harness,"omp\n"),String.eq(Tx.trim_nl(kind),"response")),requested))
          (+mode,+mode_error)=mode_status
          +pre_error : String <- IO.pure(String,append_error(append_error(append_error(append_error(frame_error,cursor_error),primary_error),current_error),append_error(append_error(append_error(terminal_error,admitted_error),state_read_error),append_error(conflict_error,append_error(codex_error,mode_error)))))
          +next_filter : String <- IO.pure(String,Omp.filter_next(filter,Tx.trim_nl(mode)))
          witness : String & String <- Bool.pick(IO(String & String),Bool.and(Bool.and(sealed,terminal_frame),Bool.not(String.is_empty(attempt))),physical_invocation(db,attempt),IO.pure(String & String,("","No later physical attempt was selected.")))
          (invocation,invocation_cause)=witness
          +observed : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,String> <- shared_result_io(String,Store.capture(String,IO.try(String,observe_event(db,player,id,event,relevant,Bool.or(observation_sealed,failed)))))
          +terminal_selected : Bool <- IO.pure(Bool,Bool.and(relevant,Bool.and(admitted,Bool.not(sealed))))
          +ended : String <- terminal_event(event,terminal,terminal_selected)
          +closed_input : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,Unit> <- shared_result_io(Unit,Store.capture(Unit,IO.try(Unit,close_input(handle,Bool.not(Bool.and(String.eq(harness,"omp\n"),Bool.and(String.is_empty(terminal),Bool.not(String.is_empty(ended))))))))
          questions : List<Chan(Result<&1,&1,U32 & String,String>)> & String & Bool <- NativeRequests.observe(db,player,id,attempt,line,deliveries,Bool.and(Bool.not(String.is_empty(attempt)),String.eq(kind,"extension_ui_request\n")))
          NativeRequests.with_observation(Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>,questions,wakes => question_error => question_incomplete => do IO<Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>>:
            deferred : String & String & List<Chan(Result<&1,&1,U32 & String,String>)> <- deferred_note(db,player,id,event,terminal,next_primary,next_current,Observer.episode(checkpoint_state),invocation,invocation_cause,wakes,Bool.and(sealed,terminal_frame),String.eq(harness,"muse\n"))
            (+episode,(+deferred_error,+deferred_tasks)) = deferred
            +next_checkpoint : Observer.State <- IO.pure(Observer.State,Observer.with_episode(Observer.with_output(Observer.with_omp_activity(Observer.make(next_cursor,message,next_primary,next_current,ended,next_filter,codex_state,next_held),activity),Logs.position(Observer.output(checkpoint_state),unshared_result(String,positioned))),episode))
            +question_text : String <- IO.pure(String,question_error)
            +request_incomplete : Bool <- IO.pure(Bool,question_incomplete)
            +checkpoint_enabled : Bool <- IO.pure(Bool,Bool.and(Bool.not(incomplete_observation),Bool.and(String.is_empty(readError),Bool.and(Bool.not(failed),Bool.and(Bool.not(request_incomplete),Bool.and(Bool.not(String.is_empty(attempt)),Observer.checkpoint_due_fields(checkpoint_state,next_checkpoint,message_frame,terminal_selected,codex_frame)))))))
            +checkpointed : Result<&2,&2,Sigma<&2,&2,U32,_ => String>,Unit> <- shared_result_io(Unit,Store.capture(Unit,IO.try(Unit,Observer.after_observation(db,handle,next_checkpoint,checkpoint_enabled,unshared_result(String,observed)))))
            checkpoint_notice : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,checkpoint_failure_notice(db,player,id,attempt,checkpoint_enabled,unshared_result(Unit,checkpointed)))
            +notice_error : String <- IO.pure(String,append_error(append_error(state_error,conflict_note),deferred_error))
            +observed_error : String <- IO.pure(String,append_store_error(append_write_error(append_error(append_error(append_error(append_error(first_error,readError),pre_error),notice_error),question_text),unshared_result(Unit,written)),unshared_result(String,observed)))
            +next_error : String <- IO.pure(String,append_write_error(append_write_error(append_write_error(observed_error,unshared_result(Unit,closed_input)),unshared_result(Unit,checkpointed)),checkpoint_notice))
            +notice_incomplete : Bool <- IO.pure(Bool,Bool.not(String.is_empty(notice_error)))
            +write_incomplete : Bool <- IO.pure(Bool,Bool.or(checkpoint_write_failed(unshared_result(Unit,closed_input)),Bool.or(checkpoint_write_failed(unshared_result(Unit,checkpointed)),Bool.or(checkpoint_write_failed(checkpoint_notice),failed))))
            +next_incomplete : Bool <- IO.pure(Bool,Bool.or(incomplete_observation,Bool.or(Bool.not(String.is_empty(readError)),Bool.or(Bool.not(String.is_empty(pre_error)),Bool.or(notice_incomplete,Bool.or(request_incomplete,Bool.or(observation_store_failed(unshared_result(String,observed)),write_incomplete)))))))
            next : Result<&1,&1,U32 & String,WakeRead> <- wake_line(handle,wake_sub,alive)
            consume(db,player,id,log,current_policy,next_held,failed,handle,harness,next_cursor,message,next_primary,next_current,ended,next_filter,requested,codex_state,next_error,sender,attempt,next_checkpoint,next_incomplete,wake_sub,alive,deferred_tasks,next)))

def direct_observed(observation: Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>) -> IO(Outcome):
  (outcome,deliveries)=observation
  do IO<Outcome>:
    settled : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.try(Unit,NativeRequests.settle(deliveries)))
    match settled:
      case Done{unit}: IO.pure(Outcome,outcome)
      case Fail{cause}:
        match outcome:
          case Ended{status,event,error,incomplete}: IO.pure(Outcome,Ended{status,event,append_error(error,"Native request settlement: " ++ error_text(cause)),True{}})

def started(+db: String, +player: String, +id: String, +log: String, prompt: String, +harness: String, result: Result<&1,&1,U32 & String,U32>) -> IO(Outcome):
  match result:
    case Fail{error}: IO.pure(Outcome,Ended{"start failed","","Player process could not start: " ++ error_text(error),True{}})
    case Done{+handle}:
      do IO<Outcome>:
        +generation : String <- IO.pure(String,generation_log(log,id))
        policy_status : Logs.Policy & String <- guarded(Logs.Policy,"Direct log policy",Logs.Policy{Logs.default_level()},Logs.open_attempt(db,player,log,id))
        (+policy,+policy_error)=policy_status
        +level : String <- IO.pure(String,policy_level(policy))
        +requested : String <- IO.pure(String,Omp.filter_events(level))
        restored : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.try(Unit,checkpoint_restore(generation)))
        with_restore_result(Outcome,restored,restore_error => restore_failed => do IO<Outcome>:
          sender_start : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Unit>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,Unit>),IO.fork(Result<&1,&1,U32 & String,Unit>,captured_prompt(handle,prompt,harness,level)))
          (sender,(sender_error,sender_failed))=sender_prepared(sender_start)
          closed_on_failure : Result<&1,&1,U32 & String,Unit> <- close_input(handle,Bool.not(sender_failed))
          +first_error : String <- IO.pure(String,append_write_error(append_error(append_error(policy_error,restore_error),sender_error),closed_on_failure))
          first : Result<&1,&1,U32 & String,WakeRead> <- plain_wake_line(handle)
          observation : Outcome & List<Chan(Result<&1,&1,U32 & String,String>)> <- consume(db,player,id,generation,policy,"",False{},handle,harness,"0\n","","","","","",requested,"",first_error,sender,"",Observer.empty(),Bool.or(Bool.not(String.is_empty(first_error)),restore_failed),0,False{},Nil{},first)
          direct_observed(observation))

# The retained process sends its initial input once. Reattachment reads the same
# attempt from its first frame so native completion can be reconstructed.
def retained_policy(value: Result<&1,&1,U32 & String,Logs.Policy>) -> Logs.Policy:
  match value:
    case Done{policy}: policy
    case Fail{error}: Logs.Policy{Logs.default_level()}

def retained_state(value: Result<&1,&1,U32 & String,Observer.State>) -> Observer.State:
  match value:
    case Done{state}: state
    case Fail{error}: Observer.empty()

def retained_setup_error(-A: Type, label: String, value: Result<&1,&1,U32 & String,A>) -> String:
  match value:
    case Done{found}: ""
    case Fail{error}: label ++ ": " ++ error_text(error)

def with_start_record(recorded: Result<&1,&1,U32 & String,Unit>, observation: Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>) -> Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>:
  (outcome,deliveries)=observation
  match recorded:
    case Done{unit}: (outcome,deliveries)
    case Fail{cause}:
      match outcome:
        case Ended{status,event,error,incomplete}: (Ended{status,event,append_error(error,"Native start state: " ++ error_text(cause)),True{}},deliveries)

def with_direct_read_error(outcome: Outcome, label: String, cause: U32 & String) -> Outcome:
  match outcome:
    case Ended{status,event,error,incomplete}: Ended{status,event,append_error(error,label ++ ": " ++ error_text(cause)),True{}}

@unsafe
def retained_output(+db: String, +player: String, +id: String, +log: String, +harness: String, attempt: String, +handle: U32, +supplied_requested: String) -> IO(Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>):
  do IO<Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>>:
    +generation : String <- IO.pure(String,generation_log(log,id))
    +policy_result : Result<&1,&1,U32 & String,Logs.Policy> <- Store.capture(Logs.Policy,Logs.open_attempt(db,player,log,id))
    +policy : Logs.Policy <- IO.pure(Logs.Policy,retained_policy(policy_result))
    +restore_result : Result<&1,&1,U32 & String,Observer.State> <- Store.capture(Observer.State,Observer.restore(db,handle))
    +checkpoint_state : Observer.State <- IO.pure(Observer.State,retained_state(restore_result))
    +opened : Result<&1,&1,U32 & String,U32 & String> <- Store.capture(U32 & String,IO.try(U32 & String,Custody.Instance.subscribe(db,"0","0")))
    +setup_error : String <- IO.pure(String,append_error(append_error(retained_setup_error(Logs.Policy,"Retained log policy",policy_result),retained_setup_error(Observer.State,"Retained checkpoint",restore_result)),retained_setup_error(U32 & String,"Retained change subscription",opened)))
    +subscription : Sigma<&2,&2,U32,_ => Bool> <- IO.pure(Sigma<&2,&2,U32,_ => Bool>,subscribe_fields(opened))
    +wake_sub : U32 <- IO.pure(U32,subscribe_handle(subscription))
    +wake_on : Bool <- IO.pure(Bool,subscribe_active(subscription))
    first : Result<&1,&1,U32 & String,WakeRead> <- wake_line(handle,wake_sub,wake_on)
    cursor : String <- IO.pure(String,Observer.cursor(checkpoint_state))
    last_message : String <- IO.pure(String,Observer.last_message(checkpoint_state))
    primary : String <- IO.pure(String,Observer.muse_primary(checkpoint_state))
    current : String <- IO.pure(String,Observer.muse_current(checkpoint_state))
    terminal : String <- IO.pure(String,Observer.terminal(checkpoint_state))
    filter : String <- IO.pure(String,Observer.filter_mode(checkpoint_state))
    +requested : String <- IO.pure(String,Bool.pick(String,String.eq(supplied_requested,"unknown"),Omp.filter_requested(Observer.filter_mode(checkpoint_state)),supplied_requested))
    codex_log : String <- IO.pure(String,Observer.codex_log(checkpoint_state))
    held : String <- IO.pure(String,Observer.held(checkpoint_state))
    consume(db,player,id,generation,policy,held,False{},handle,harness,cursor,last_message,primary,current,terminal,filter,requested,codex_log,setup_error,None{},attempt,checkpoint_state,Bool.not(String.is_empty(setup_error)),wake_sub,wake_on,Nil{},first)

def muse_retained_arguments(cmd: String, model: String, effort: String, prompt_file: String, +session: String) -> List<String>:
  Muse.resume_arguments(cmd,model,effort,prompt_file,session)

def retained_arguments(omp: Bool, claude: Bool, +cmd: String, +model: String, +effort: String, sessions: String, +native: String) -> String:
  Bool.pick(String,claude,
    Claude.argv(cmd,model,effort,native,String.is_empty(native)),
  Bool.pick(String,omp,Omp.argv(cmd,model,effort,sessions,native,String.is_empty(native)),Codex.argv(cmd,model,effort,native,String.is_empty(native))))

def profile_path(+db: String, player: String) -> IO(String):
  do IO<String>:
    saved : String <- IO.try(String,DB.Sql.query(db,Subs.profile_record_sql(db,player)))
    IO.pure(String,Tx.trim_nl(saved))

# The profile in use is the last line of the session's append-only record. A missing
# record keeps the harness's default store. A record written under another harness
# binds nothing, so a Codex store never becomes CLAUDE_CONFIG_DIR after a route
# switch; legacy harness-less records keep today's binding. Other read failures stop
# the launch with the filesystem's code and detail.
def current_store(db: String, player: String, +harness: String) -> IO(String):
  do IO<String>:
    path : String <- profile_path(db,player)
    read : Result<&1,&1,U32 & String,String> <- T.Text.read(path)
    text : String <- IO.pass(String,Subs.optional_text(read))
    +last : String <- IO.pure(String,Subs.last_line(Tx.split_lines(text)))
    +recorded : String <- IO.pure(String,Subs.record_harness(last))
    IO.pure(String,Bool.pick(String,Bool.or(String.is_empty(recorded),String.eq(recorded,Tx.trim_nl(harness))),Subs.record_store(last),""))

def history_path(+db: String, player: String) -> IO(String):
  do IO<String>:
    saved : String <- IO.try(String,DB.Sql.query(db,Subs.history_record_sql(db,player)))
    IO.pure(String,Tx.trim_nl(saved))

# The preserved provider history home recorded at the last handoff, or "" when the
# session has no such record: an empty home adds no argument, so a session that never
# switched store spawns with the environment and configuration it has today. The last
# non-empty line is the handoff in force; the home is read through the database's
# JSON reader, which retains a malformed JSON failure.
def current_history(+db: String, player: String) -> IO(String):
  do IO<String>:
    path : String <- history_path(db,player)
    read : Result<&1,&1,U32 & String,String> <- T.Text.read(path)
    text : String <- IO.pass(String,Subs.optional_text(read))
    +line : String <- IO.pure(String,Subs.last_line(Tx.split_lines(text)))
    home : String <- Bool.pick(IO(String),String.is_empty(line),IO.pure(String,""),IO.try(String,DB.Sql.query(db,Subs.history_home_sql(line))))
    IO.pure(String,Tx.trim_nl(home))

# The recorded route with the profile's credential store bound into the spawn argv and
# the preserved provider history home carried as an ordinary config argument; an empty
# binding keeps today's argv through retained_arguments, so a session with no record
# spawns exactly as before.
def retained_profile_other(omp: Bool, binding: List<String>, override: List<String>, cmd: String, model: String, effort: String, sessions: String, +native: String) -> String:
  match omp:
    case True{}: Omp.argv(cmd,model,effort,sessions,native,String.is_empty(native))
    case False{}: Codex.argv_profile(binding,override,cmd,model,effort,native,String.is_empty(native))

def retained_profile_arguments(omp: Bool, claude: Bool, binding: List<String>, override: List<String>, cmd: String, model: String, effort: String, sessions: String, +native: String) -> String:
  match claude:
    case True{}: Claude.argv_profile(binding,cmd,model,effort,native,String.is_empty(native))
    case False{}: retained_profile_other(omp,binding,override,cmd,model,effort,sessions,native)

def retained_identity_prefix(model: String, identity: String & String) -> String:
  (registry,helper)=identity
  +configured=registry
  P.argv(Bool.pick(List<String>,String.is_empty(configured),Nil{},["node",helper,"launch","--registry",configured,"--model-key",model,"--"]))

# Claude reads one user frame from its input; OMP reads its prompt frames there.
# The OMP frames carry the filter request for the session log level read
# before admission, so the provider receives the selection before get_state.
def retained_input(muse: Bool, omp: Bool, claude: Bool, +prompt: String, level: String) -> String:
  Bool.pick(String,muse,"",Bool.pick(String,claude,Claude.user_frame(prompt),Bool.pick(String,omp,Omp.prompt(prompt,level),prompt)))

# The Muse task file, Claude's single frame and Codex's stdin all close the child's
# input; OMP keeps it open for steer frames.
def retained_keep_stdin(muse: Bool, omp: Bool, claude: Bool) -> U32:
  Bool.pick(U32,muse,0,Bool.pick(U32,claude,0,Bool.pick(U32,omp,1,0)))

# Legacy Node OMP adapters stored custom parentless IDs in the per-session directory.
def retained_native(+db: String, +player: String, +sessions: String, +session: String, +harness: String) -> IO(String):
  do IO<String>:
    alternate : String <- IO.try(String,DB.Sql.query(db,"SELECT CASE WHEN " ++ C.q(sessions) ++ "=" ++ C.q(db ++ ".sessions") ++ " THEN CASE WHEN parent IS NULL THEN " ++ C.q(db ++ ".root-sessions") ++ " ELSE " ++ C.q(db ++ ".session-") ++ " || lower(hex(id)) END ELSE " ++ C.q(db ++ ".sessions") ++ " END FROM sessions WHERE id=" ++ C.q(player) ++ ";"))
    +enabled : Bool <- IO.pure(Bool,Bool.and(String.eq(harness,"omp\n"),Bool.not(String.is_empty(session))))
    +selected : String <- Omp.resume_file(sessions,Tx.trim_nl(alternate),session,enabled)
    legacy : String <- IO.try(String,DB.Sql.query(db,"SELECT " ++ C.q(db ++ ".session-") ++ " || lower(hex(id)) FROM sessions WHERE id=" ++ C.q(player) ++ ";"))
    Omp.resume_file(Tx.trim_nl(legacy),sessions,selected,Bool.and(enabled,String.eq(selected,session)))

def retained_prepare(+db: String, +player: String, +directory: String, +cmd: String, +model: String, +effort: String, +session: String, +harness: String, +sessions: String, +prompt: String, +level: String, seal_prompt: Bool) -> IO(Result<&1,&1,U32 & String,RetainedLaunch>):
  do IO<Result<&1,&1,U32 & String,RetainedLaunch>>:
    +native : String <- retained_native(db,player,sessions,session,harness)
    +prompt_file : String <- IO.pure(String,directory ++ "/prompt.txt")
    +executable : String <- IO.try(String,Lock.SessionLock.executable())
    identity : String & String <- IO.try(String & String,HostControl.Control.identity(executable))
    absolute_db : String <- IO.try(String,Lock.SessionLock.canonical(db))
    +prefix : String <- IO.pure(String,P.argv(["/usr/bin/env","BATON_DATABASE=" ++ absolute_db,"BATON_SESSION=" ++ player,"BATON_ATTEMPT_DIRECTORY=" ++ directory]) ++ retained_identity_prefix(model,identity))
    muse_args : String <- IO.pure(String,prefix ++ P.argv(muse_retained_arguments(cmd,model,effort,prompt_file,session)))
    +omp : Bool <- IO.pure(Bool,String.eq(harness,"omp\n"))
    +claude : Bool <- IO.pure(Bool,String.eq(harness,"claude-code\n"))
    +store : String <- current_store(db,player,harness)
    history : String <- current_history(db,player)
    +args : String <- IO.pure(String,prefix ++ Bool.pick(String,String.is_empty(store),retained_arguments(omp,claude,cmd,model,effort,sessions,native),retained_profile_arguments(omp,claude,Subs.store_binding(Tx.trim_nl(harness),store),Subs.history_override(Tx.trim_nl(harness),history),cmd,model,effort,sessions,native)))
    +muse : Bool <- IO.pure(Bool,String.eq(harness,"muse\n"))
    IO.pure(Result<&1,&1,U32 & String,RetainedLaunch>,Done{Prepared{Bool.pick(String,muse,muse_args,args),retained_input(muse,omp,claude,prompt,level),retained_keep_stdin(muse,omp,claude),Bool.or(muse,seal_prompt)}})

def retained_admit(+db: String, +directory: String, +cwd: String, +prompt: String, +lock: U32, +recovery: String, launch: RetainedLaunch) -> IO(Result<&1,&1,U32 & String,P.RetainedStart>):
  match launch:
    case Prepared{+arguments,+input,+keep_stdin,file_input}:
      Bool.pick(IO(Result<&1,&1,U32 & String,P.RetainedStart>),file_input,Custody.Instance.admit_with_file(db,directory,arguments,cwd,directory ++ "/native.stderr","prompt.txt",prompt,input,keep_stdin,Some{lock},recovery),Custody.Instance.admit(db,directory,arguments,cwd,directory ++ "/native.stderr",input,keep_stdin,Some{lock},recovery))

def retained_mode(+db: String, player: String, +directory: String, cmd: String, model: String, effort: String, cwd: String, session: String, harness: String, sessions: String, +prompt: String, lock: U32, recovery: String, level: String, seal_prompt: Bool) -> IO(Result<&1,&1,U32 & String,P.RetainedStart>):
  do IO<Result<&1,&1,U32 & String,P.RetainedStart>>:
    prepared : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,RetainedLaunch>> <- Store.capture(Result<&1,&1,U32 & String,RetainedLaunch>,retained_prepare(db,player,directory,cmd,model,effort,session,harness,sessions,prompt,level,seal_prompt))
    match prepared:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,P.RetainedStart>,Fail{error})
      case Done{inner}:
        match inner:
          case Fail{error}: IO.pure(Result<&1,&1,U32 & String,P.RetainedStart>,Fail{error})
          case Done{launch}: retained_admit(db,directory,cwd,prompt,lock,recovery,launch)

def retained(+db: String, +player: String, +directory: String, +cmd: String, +model: String, +effort: String, +cwd: String, +session: String, +harness: String, +sessions: String, +prompt: String, +lock: U32, +recovery: String, +level: String) -> IO(Result<&1,&1,U32 & String,P.RetainedStart>):
  retained_mode(db,player,directory,cmd,model,effort,cwd,session,harness,sessions,prompt,lock,recovery,level,False{})

def direct_join_owned(start: Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Unit>)>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match start:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{error})
    case Done{task}: do IO<Result<&1,&1,U32 & String,Unit>>:
      joined : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit>> <- Store.capture(Result<&1,&1,U32 & String,Unit>,IO.join(Result<&1,&1,U32 & String,Unit>,task))
      match joined:
        case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{error})
        case Done{settled}: IO.pure(Result<&1,&1,U32 & String,Unit>,settled)

def direct_join_report(start: Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,String>)>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match start:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{error})
    case Done{task}: do IO<Result<&1,&1,U32 & String,Unit>>:
      joined : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,String>> <- Store.capture(Result<&1,&1,U32 & String,String>,IO.join(Result<&1,&1,U32 & String,String>,task))
      match joined:
        case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{error})
        case Done{settled}: IO.pure(Result<&1,&1,U32 & String,Unit>,Delivery.wake_result(settled))

def direct_setup_note(+db: String, +player: String, +id: String, +log: String, +cause: String) -> IO(Result<&1,&1,U32 & String,Unit> & String):
  do IO<Result<&1,&1,U32 & String,Unit> & String>:
    raw_setup_id : String <- IO.try(String,DB.Sql.query(db,"SELECT CASE WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id ++ ":setup") ++ ") THEN " ++ C.q(id ++ ":setup:") ++ " || lower(hex(randomblob(16))) ELSE " ++ C.q(id ++ ":setup") ++ " END;"))
    +setup_id : String <- IO.pure(String,Tx.trim_nl(raw_setup_id))
    +outcome : Outcome <- IO.pure(Outcome,Ended{"setup failed","","Direct turn setup failed: " ++ id ++ ": " ++ cause,True{}})
    +directory : String <- direct_directory(db,id)
    exited : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,record_exit(db,player,setup_id,log,"",directory ++ "/native.stderr",outcome))
    settled : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,Stop.exited(db,player,id,"setup failed","","Direct turn setup failed: " ++ id ++ ": " ++ cause,generation_log(log,id)))
    prepared : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,prepare(db,player,setup_id,log,directory ++ "/native.stderr",outcome))
    IO.pure(Result<&1,&1,U32 & String,Unit> & String,(combine(exited,combine(settled,prepared)),setup_id))

def direct_setup_start(+db: String, note: Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit> & String>) -> IO(Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit> & Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,String>)>>):
  match note:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit> & Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,String>)>>,Fail{error})
    case Done{(recorded,setup_id)}: do IO<Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit> & Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,String>)>>>:
      delivery : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,String>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,String>),IO.fork(Result<&1,&1,U32 & String,String>,Store.capture(String,IO.try(String,Delivery.turn_report(db,setup_id,"")))))
      IO.pure(Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit> & Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,String>)>>,Done{(recorded,delivery)})

def direct_setup_join(note: Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit> & Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,String>)>>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match note:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{error})
    case Done{(recorded,delivery)}: do IO<Result<&1,&1,U32 & String,Unit>>:
      reported : Result<&1,&1,U32 & String,Unit> <- direct_join_report(delivery)
      IO.pure(Result<&1,&1,U32 & String,Unit>,combine(recorded,reported))

def direct_setup_failure(-A: Type, +db: String, +player: String, +id: String, log: String, lock: U32, error: U32 & String) -> IO(A):
  (+code,+cause)=error
  do IO<A>:
    noted : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit> & String> <- Store.capture(Result<&1,&1,U32 & String,Unit> & String,direct_setup_note(db,player,id,log,U32.show(code) ++ ": " ++ cause))
    released : Result<&1,&1,U32 & String,Unit> <- Lock.SessionLock.release(lock)
    dispatched : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit> & Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,String>)>> <- direct_setup_start(db,noted)
    +outcome : Outcome <- IO.pure(Outcome,Ended{"setup failed","","Direct turn setup failed: " ++ id ++ ": " ++ U32.show(code) ++ ": " ++ cause,True{}})
    worker_task : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Unit>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,Unit>),IO.fork(Result<&1,&1,U32 & String,Unit>,Store.capture(Unit,IO.try(Unit,direct_wake(db,player,id,outcome)))))
    report : Result<&1,&1,U32 & String,Unit> <- direct_setup_join(dispatched)
    worker : Result<&1,&1,U32 & String,Unit> <- direct_join_owned(worker_task)
    IO.die(A,code,append_write_error(cause,combine(released,combine(report,worker))))

def claude_launch(cmd: String, model: String, effort: String, cwd: String, stderr: String, session: String, fresh: Bool) -> IO(Result<&1,&1,U32 & String,U32>):
  match fresh:
    case True{}: Claude.start_player(cmd,model,effort,cwd,stderr)
    case False{}: Claude.resume_player(cmd,model,effort,cwd,stderr,session)

def muse_launch(cmd: String, model: String, effort: String, cwd: String, stderr: String, session: String, task: String, fresh: Bool) -> IO(Result<&1,&1,U32 & String,U32>):
  match fresh:
    case True{}: Muse.start_player(cmd,model,effort,cwd,stderr,task)
    case False{}: Muse.resume_player(cmd,model,effort,cwd,stderr,session,task)

def launch(sessions: String, +cmd: String, +model: String, +effort: String, +cwd: String, +stderr: String, +session: String, +harness: String, task: String) -> IO(Result<&1,&1,U32 & String,U32>):
  Bool.pick(IO(Result<&1,&1,U32 & String,U32>), String.eq(harness,"omp\n"),
    Omp.start_player(cmd,model,effort,cwd,sessions,session,String.is_empty(session),stderr),
  Bool.pick(IO(Result<&1,&1,U32 & String,U32>), String.eq(harness,"muse\n"),
    muse_launch(cmd,model,effort,cwd,stderr,session,task,String.is_empty(session)),
  Bool.pick(IO(Result<&1,&1,U32 & String,U32>), String.eq(harness,"codex\n"),
    Codex.start_player(cmd,model,effort,cwd,stderr,session,String.is_empty(session)),
    claude_launch(cmd,model,effort,cwd,stderr,session,String.is_empty(session)))))

# The state the workspace holds when a turn restarts: the work an interrupted
# turn had already written.
def state_note_go(g: G.GitOut, +cwd: String) -> String:
  match g:
    case G.GRun{code, out}:
      +o2 = out
      Bool.pick(String, Tx.non_empty(o2),
        "The workspace at " ++ cwd ++ " holds uncommitted changes:\n" ++ Tx.trim_nl(o2),
        "The workspace at " ++ cwd ++ " holds no uncommitted changes.")
    case G.GBroken{detail}: "The workspace at " ++ cwd ++ " could not be read for its changes: " ++ detail

def state_note(cwd: String) -> IO(String):
  +c2 = cwd
  do IO<String>:
    g : G.GitOut <- GitProc.runGit(c2, ["status", "--porcelain"])
    IO.pure(String, state_note_go(g, c2))

# The prompt a restarted turn delivers: the pending input plus the state the
# interrupted turn left, so the work continues instead of repeating.
def refused_note(cwd: String, prompt: String) -> IO(String):
  do IO<String>:
    note : String <- state_note(cwd)
    IO.pure(String, prompt ++ "\n\nThe conversation this session had before was not saved, so this is a fresh conversation. " ++ note ++ "\nContinue the task and keep the work the workspace already holds.")

# A resume value this host no longer holds: the harness refuses the identity
# before any turn runs, and its stderr says so.
def refusal_body(resumable: Bool, event: String, text: String) -> Bool:
  Bool.and(resumable,
    Bool.and(String.is_empty(event), Tx.starts_with(Tx.trim_nl(text), "Error: Session")))

def refusal_read(resumable: Bool, event: String, text: Result<&1,&1,U32 & String,String>) -> IO(Bool):
  match text:
    case Fail{error}: IO.pure(Bool,False{})
    case Done{value}: IO.pure(Bool,refusal_body(resumable,event,value))

def refusal(+log: String, resumable: Bool, +outcome: Outcome) -> IO(Bool):
  match outcome:
    case Ended{status,event,error,incomplete}:
      do IO<Bool>:
        text : Result<&1,&1,U32 & String,String> <- T.Text.read(log)
        refusal_read(resumable,event,text)

# The refused conversation is gone, so the pending input runs fresh and names
# the state the workspace holds; the fresh turn records its own identity.
def restart(+db: String, +player: String, +id: String, +log: String, +note: String, +harness: String, child: Result<&1,&1,U32 & String,U32>) -> IO(Outcome):
  do IO<Outcome>:
    noted : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,report(db,player,id ++ ":recovery","The recorded conversation could not be resumed; the turn restarted in a fresh conversation that names the workspace's current state."))
    observed : Result<&1,&1,U32 & String,Outcome> <- Store.capture(Outcome,started(db,player,id,log,note,harness,child))
    match observed:
      case Fail{(code,cause)}:
        match noted:
          case Done{unit}: IO.die(Outcome,code,cause)
          case Fail{(notice_code,notice_cause)}: IO.die(Outcome,code,cause ++ "\nRecovery report control output failed (" ++ U32.show(notice_code) ++ "): " ++ notice_cause)
      case Done{outcome}:
        match noted:
          case Done{unit}: IO.pure(Outcome,outcome)
          case Fail{cause}: IO.pure(Outcome,with_direct_read_error(outcome,"Recovery report",cause))

def supervise_gone(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +sessions: String, +prompt: String, +first: Outcome, gone: Bool) -> IO(Outcome):
  match gone:
    case False{}: IO.pure(Outcome,first)
    case True{}: do IO<Outcome>:
      note : String <- refused_note(cwd,prompt)
      stderr : String <- Logs.open_stderr_run(db,player,id,generation_log(log,id))
      child : Result<&1,&1,U32 & String,U32> <- launch(sessions,cmd,model,effort,cwd,stderr,"",harness,task)
      restart(db,player,id,log,note,harness,child)

def supervise_retry(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +sessions: String, +native: String, +stderr: String, +prompt: String, +first: Outcome) -> IO(Outcome):
  do IO<Outcome>:
    resumable : Bool <- IO.pure(Bool, Bool.not(String.is_empty(native)))
    gone : Bool <- refusal(stderr,resumable,first)
    supervise_gone(db,player,id,cmd,model,effort,cwd,task,log,harness,sessions,prompt,first,gone)

def supervise(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +session: String, +harness: String, +sessions: String, +prompt: String) -> IO(Outcome):
  do IO<Outcome>:
    alternate : String <- IO.try(String,DB.Sql.query(db,"SELECT CASE WHEN " ++ C.q(sessions) ++ "=" ++ C.q(db ++ ".sessions") ++ " THEN CASE WHEN parent IS NULL THEN " ++ C.q(db ++ ".root-sessions") ++ " ELSE " ++ C.q(db ++ ".session-") ++ " || lower(hex(id)) END ELSE " ++ C.q(db ++ ".sessions") ++ " END FROM sessions WHERE id=" ++ C.q(player) ++ ";"))
    +native : String <- Omp.resume_file(sessions,Tx.trim_nl(alternate),session,Bool.and(String.eq(harness,"omp\n"),Bool.not(String.is_empty(session))))
    +stderr : String <- Logs.open_stderr_run(db,player,id,generation_log(log,id))
    child : Result<&1,&1,U32 & String,U32> <- launch(sessions,cmd,model,effort,cwd,stderr,native,harness,task)
    first : Outcome <- started(db,player,id,log,prompt,harness,child)
    supervise_retry(db,player,id,cmd,model,effort,cwd,task,log,harness,sessions,native,stderr,prompt,first)

def task_read(db: String, player: String, id: String, cmd: String, model: String, effort: String, cwd: String, task: String, log: String, session: String, harness: String, sessions: String, result: Result<&1,&1,U32 & String,String>) -> IO(Outcome):
  match result:
    case Fail{error}: IO.pure(Outcome,Ended{"input failed","","Player task could not be read: " ++ error_text(error),True{}})
    case Done{prompt}: supervise(db,player,id,cmd,model,effort,cwd,task,log,session,harness,sessions,prompt)

def replay_result(result: Result<&1,&1,U32 & String,Unit>) -> Result<&1,&1,U32 & String,Maybe<Outcome>>:
  match result:
    case Fail{error}: Fail{error}
    case Done{unit}: Done{None{}}

# A public direct ID is bound to the bytes and launch fields that first used it.
# This table is the durable input for replay; the completion message remains the
# durable result. Existing reports without this input record stay readable by
# delivery ID and cannot be rebound by a later invocation.
def direct_request_schema() -> String:
  "CREATE TABLE IF NOT EXISTS direct_turn_requests(id TEXT PRIMARY KEY NOT NULL,session TEXT NOT NULL,harness TEXT NOT NULL,command TEXT NOT NULL,model TEXT NOT NULL,effort TEXT NOT NULL,workspace TEXT NOT NULL,task_path TEXT NOT NULL,task TEXT NOT NULL,output TEXT NOT NULL,native TEXT NOT NULL,directory TEXT NOT NULL);"

def direct_request_match(+id: String, +player: String, +harness: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +prompt: String, +log: String, +session: String, +directory: String) -> String:
  "id=" ++ C.q(id) ++ " AND session=" ++ C.q(player) ++ " AND harness=" ++ C.q(harness) ++ " AND command=" ++ C.q(cmd) ++ " AND model=" ++ C.q(model) ++ " AND effort=" ++ C.q(effort) ++ " AND workspace=" ++ C.q(cwd) ++ " AND task_path=" ++ C.q(task) ++ " AND task=" ++ C.q(prompt) ++ " AND output=" ++ C.q(log) ++ " AND native=" ++ C.q(session) ++ " AND directory=" ++ C.q(directory)

def direct_request_sql(+id: String, +player: String, +harness: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +prompt: String, +log: String, +session: String, +directory: String) -> String:
  "BEGIN IMMEDIATE;" ++ direct_request_schema()
  ++ "INSERT INTO direct_turn_requests(id,session,harness,command,model,effort,workspace,task_path,task,output,native,directory) SELECT " ++ C.q(id) ++ "," ++ C.q(player) ++ "," ++ C.q(harness) ++ "," ++ C.q(cmd) ++ "," ++ C.q(model) ++ "," ++ C.q(effort) ++ "," ++ C.q(cwd) ++ "," ++ C.q(task) ++ "," ++ C.q(prompt) ++ "," ++ C.q(log) ++ "," ++ C.q(session) ++ "," ++ C.q(directory) ++ " WHERE NOT EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ ") ON CONFLICT(id) DO NOTHING;"
  ++ "INSERT OR IGNORE INTO messages(id,sender,recipient,kind,body) SELECT " ++ C.q(id ++ ":task-input") ++ ",worker.id,worker.id,'task-assignment'," ++ C.q(prompt) ++ " FROM sessions worker WHERE worker.id=" ++ C.q(player) ++ " AND worker.parent IS NOT NULL AND NOT EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ ") AND EXISTS(SELECT 1 FROM direct_turn_requests WHERE " ++ direct_request_match(id,player,harness,cmd,model,effort,cwd,task,prompt,log,session,directory) ++ ");"
  ++ "SELECT CASE WHEN EXISTS(SELECT 1 FROM direct_turn_requests WHERE " ++ direct_request_match(id,player,harness,cmd,model,effort,cwd,task,prompt,log,session,directory) ++ ") THEN '' WHEN EXISTS(SELECT 1 FROM direct_turn_requests WHERE id=" ++ C.q(id) ++ ") THEN 'The direct turn ID belongs to a different retained request; use a new turn ID.' WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ ") THEN 'The direct turn ID has a stored result without retained request input; use delivery to read that result and a new ID for new work.' ELSE 'The direct turn request could not be retained.' END;COMMIT;"

def direct_request_checked(+db: String, +id: String, +player: String, +harness: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +prompt: String, +log: String, +session: String, +directory: String) -> IO(Unit):
  do IO<Unit>:
    +error : String <- IO.try(String,DB.Sql.query(db,direct_request_sql(id,player,harness,cmd,model,effort,cwd,task,prompt,log,session,directory)))
    Stop.error_result(Tx.trim_nl(error),String.is_empty(Tx.trim_nl(error)))

# Recovery accepts the original, fresh, account-continuation, and same-account
# retry directories: a provider continuation appends .retry to its own attempt, so the
# check names both the plain and the fresh-prefixed retry forms.
def direct_recovery_checked(+db: String, +player: String, +id: String, +harness: String, +directory: String) -> IO(Unit):
  do IO<Unit>:
    found : String <- IO.try(String,DB.Sql.query(db,"SELECT count(*) FROM direct_turn_requests WHERE id=" ++ C.q(id) ++ " AND session=" ++ C.q(player) ++ " AND harness=" ++ C.q(harness) ++ " AND (directory=" ++ C.q(directory) ++ " OR directory || '.fresh'=" ++ C.q(directory) ++ " OR substr(" ++ C.q(directory) ++ ",1,length(directory)+11)=directory || '.continued-' OR substr(" ++ C.q(directory) ++ ",1,length(directory)+17)=directory || '.fresh.continued-' OR substr(" ++ C.q(directory) ++ ",1,length(directory)+6)=directory || '.retry' OR substr(" ++ C.q(directory) ++ ",1,length(directory)+12)=directory || '.fresh.retry');"))
    Stop.error_result("Recorded direct recovery arguments differ from the retained request; preserve the attempt and inspect its manifest.",String.eq(found,"1\n"))

# Continue the requested conversation or the conversation recorded by the attempt.
def direct_conversation(+db: String, +player: String, +session: String) -> IO(String):
  do IO<String>:
    recorded : String <- IO.try(String,DB.Sql.query(db,"SELECT native FROM sessions WHERE id=" ++ C.q(player) ++ ";"))
    IO.pure(String,Bool.pick(String,String.is_empty(Tx.trim_nl(session)),Tx.trim_nl(recorded),Tx.trim_nl(session)))

# Each account continuation uses a separate retained attempt directory.
def direct_continued_directory(+db: String, +player: String, +directory: String) -> IO(String):
  do IO<String>:
    record_path : String <- profile_path(db,player)
    read : Result<&1,&1,U32 & String,String> <- T.Text.read(record_path)
    text : String <- IO.pass(String,Subs.optional_text(read))
    +label : String <- IO.pure(String,Subs.record_label(Subs.last_line(Tx.split_lines(text))))
    IO.pure(String,directory ++ ".continued-" ++ label)

def direct_directory(+db: String, id: String) -> IO(String):
  do IO<String>:
    value : String <- IO.try(String,DB.Sql.query(db,"SELECT " ++ C.q(db ++ ".direct-") ++ " || lower(hex(" ++ C.q(id) ++ "));"))
    IO.pure(String,Tx.trim_nl(value))

def direct_recovery_argv(+executable: String, +db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +log: String, +harness: String, +directory: String, +session: String) -> String:
  P.argv([executable,"--recover-direct",db,player,id,cmd,model,effort,cwd,log,Tx.trim_nl(harness),directory,session])

def direct_release_lock(lock: Maybe<U32>) -> IO(Unit):
  match lock:
    case None{}: IO.pure(Unit,Unit{})
    case Some{handle}: IO.try(Unit,Lock.SessionLock.release(handle))

def direct_acknowledge(+handle: U32) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    acknowledged : Result<&1,&1,U32 & String,Unit> <- P.ProcessChild.acknowledge(handle)
    retired : Result<&1,&1,U32 & String,Unit> <- Custody.Instance.retire(handle)
    IO.pure(Result<&1,&1,U32 & String,Unit>,combine(acknowledged,retired))

def direct_cleanup(+handle: U32, deliveries: List<Chan(Result<&1,&1,U32 & String,String>)>) -> IO(Unit):
  do IO<Unit>:
    released : Result<&1,&1,U32 & String,Unit> <- P.ProcessChild.release(handle)
    questions : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.try(Unit,NativeRequests.settle(deliveries)))
    acknowledged : Result<&1,&1,U32 & String,Unit> <- direct_acknowledge(handle)
    IO.pass(Unit,combine(released,combine(questions,acknowledged)))

def direct_recorded_cleanup(+db: String, +player: String, +id: String, +log: String, +directory: String, +handle: U32, deliveries: List<Chan(Result<&1,&1,U32 & String,String>)>, outcome: Outcome) -> IO(Unit):
  do IO<Unit>:
    exited : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,record_exit(db,player,id,log,directory,directory ++ "/native.stderr",outcome))
    cleaned : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,direct_cleanup(handle,deliveries))
    IO.pass(Unit,combine(exited,cleaned))

# A failed attempt record or cleanup still releases the held session and
# serves already queued input. The original cleanup cause remains first.
def direct_cleanup_failed(+db: String, +player: String, +id: String, outcome: Outcome, lock: Maybe<U32>, cause: U32 & String) -> IO(Unit):
  do IO<Unit>:
    released : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,direct_release_lock(lock))
    woke : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.try(Unit,direct_wake(db,player,id,outcome)))
    IO.pass(Unit,combine(Fail{cause},combine(released,woke)))

# The terminal event carried by an Ended outcome, for the direct route decision.
def direct_event(outcome: Outcome) -> String:
  match outcome:
    case Ended{status,event,error,incomplete}: event

# The recovery guidance for a direct route switch names the original turn, the old
# native lineage and the complete saved direct task. It is written even when other
# reports are owed, so the continuation carries its provenance on a busy session too.
# Parentless turns keep no :task-input row; the saved request row carries the task.
def direct_route_guidance(+db: String, +player: String, +id: String, conversation: String, harness: String, model: String) -> IO(Unit):
  do IO<Unit>:
    task : String <- IO.try(String,DB.Sql.query(db,"SELECT coalesce((SELECT task FROM direct_turn_requests WHERE id=" ++ C.q(id) ++ " AND session=" ++ C.q(player) ++ "),'');"))
    noted : String <- IO.try(String,DB.Sql.query(db,"INSERT OR IGNORE INTO messages(id,sender,recipient,kind,body) SELECT " ++ C.q(id ++ ":route-guidance") ++ ",id,id,'guidance'," ++ C.q("All subscription accounts refused with provider-reported usage exhaustion and the task continues on another operator-listed route: harness=" ++ harness ++ " model=" ++ model ++ ". Continue the original direct turn from its assignment and context; the previous native conversation lineage is " ++ conversation ++ "; the failed turn stays recorded with the provider cause; the complete saved direct task: " ++ Tx.trim_nl(task)) ++ " FROM sessions WHERE id=" ++ C.q(player) ++ " AND NOT " ++ C.stopped_session_sql(C.q(player)) ++ ";"))
    IO.pure(Unit,Unit{})

# A route switch runs only on a complete, clean exhaustion terminal that recorded the
# all-accounts-refused outcome on an unstopped session. An incomplete observation or
# a recorded observation error keeps the ordinary wake; a provider-exhaustion report
# alone does not clear it. History and lineage append IO failures and stops also keep
# the ordinary wake. Receive shares this decision through route_observed so both
# paths require the same completely observed availability episode.
def route_reported(+db: String, +player: String, +id: String, event: String, error_clear: Bool) -> IO(Bool):
  match error_clear:
    case True{}: do IO<Bool>:
      closed : Bool <- Stop.stopped(db,player)
      triggered : Bool <- Subs.route_trigger(db,id,event)
      IO.pure(Bool,Bool.and(Bool.not(closed),triggered))
    case False{}: IO.pure(Bool,False{})

def route_observed(+db: String, +player: String, +id: String, event: String, error: String, incomplete: Bool) -> IO(Bool):
  match incomplete:
    case True{}: IO.pure(Bool,False{})
    case False{}: route_reported(db,player,id,event,String.is_empty(error))

def direct_route_decided(+db: String, +player: String, +id: String, outcome: Outcome) -> IO(Bool):
  match outcome:
    case Ended{status,event,error,incomplete}: route_observed(db,player,id,event,error,incomplete)

def direct_route_applied(+db: String, +player: String, +id: String, +log: String, +cause: String, +old_harness: String, old_model: String, +effort: String, +conversation: String, outcome: Outcome, chosen: Maybe<&2,Subs.Route>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match chosen:
    case None{}: do IO<Result<&1,&1,U32 & String,Unit>>:
      noted : Unit <- Subs.report_route_unavailable(db,player,id,old_harness,cause)
      wake : Result<&1,&1,U32 & String,Unit> <- direct_wake(db,player,id,outcome)
      IO.pure(Result<&1,&1,U32 & String,Unit>,wake)
    case Some{+route}: do IO<Result<&1,&1,U32 & String,Unit>>:
      noted : Unit <- Subs.report_route_chosen(db,player,id,route,cause)
      configured : String <- Control.configure(db,player,Subs.route_harness(route),Subs.route_model(route),effort,Subs.route_cmd(route),log,old_harness,old_model,effort)
      cleared : Unit <- Subs.clear_incompatible_native(db,player,old_harness,Subs.route_harness(route))
      guided : Unit <- direct_route_guidance(db,player,id,conversation,Subs.route_harness(route),Subs.route_model(route))
      wake : Result<&1,&1,U32 & String,Unit> <- direct_wake(db,player,id,outcome)
      IO.pure(Result<&1,&1,U32 & String,Unit>,wake)

def direct_route_continue(+db: String, +player: String, +id: String, +log: String, +outcome: Outcome) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    +cause : String <- Subs.exhaustion_cause(db,direct_event(outcome))
    +old_harness : String <- IO.try(String,DB.Sql.query(db,Subs.session_route_sql(db,player)))
    +old_model : String <- IO.try(String,DB.Sql.query(db,Subs.session_model_sql(db,player)))
    +effort : String <- IO.try(String,DB.Sql.query(db,"SELECT effort FROM sessions WHERE id=" ++ C.q(player) ++ ";"))
    +conversation : String <- direct_conversation(db,player,"")
    chosen : Maybe<&2,Subs.Route> <- Subs.select_route(db,player,id)
    direct_route_applied(db,player,id,log,cause,Tx.trim_nl(old_harness),Tx.trim_nl(old_model),Tx.trim_nl(effort),Tx.trim_nl(conversation),outcome,chosen)

def direct_route_wake(+db: String, +player: String, +id: String, +log: String, outcome: Outcome, routed: Bool) -> IO(Result<&1,&1,U32 & String,Unit>):
  match routed:
    case False{}: direct_wake(db,player,id,outcome)
    case True{}: direct_route_continue(db,player,id,log,outcome)

# A route launches only on clean settlement: any native release, finish, question or
# acknowledgment failure keeps its own failed result and wakes ordinarily, matching
# the receive route_after_advance gate.
def direct_settled_wake(+db: String, +player: String, +id: String, +log: String, +outcome: Outcome, settled: Result<&1,&1,U32 & String,Unit>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match settled:
    case Fail{error}: do IO<Result<&1,&1,U32 & String,Unit>>:
      wake : Result<&1,&1,U32 & String,Unit> <- direct_wake(db,player,id,outcome)
      IO.pure(Result<&1,&1,U32 & String,Unit>,combine(Fail{error},wake))
    case Done{unit}: do IO<Result<&1,&1,U32 & String,Unit>>:
      routed : Bool <- direct_route_decided(db,player,id,outcome)
      wake : Result<&1,&1,U32 & String,Unit> <- direct_route_wake(db,player,id,log,outcome,routed)
      IO.pure(Result<&1,&1,U32 & String,Unit>,combine(Done{unit},wake))

# The parent report and already owed worker input hold separate child handles.
# Both children settle before their results are combined.
def direct_parallel_finish_wake(+db: String, +player: String, +id: String, +log: String, +outcome: Outcome, prior: Result<&1,&1,U32 & String,Unit>) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    parent_task : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Unit>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,Unit>),IO.fork(Result<&1,&1,U32 & String,Unit>,Store.capture(Unit,IO.try(Unit,finish(db,player,id,log,outcome)))))
    worker_task : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Unit>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,Unit>),IO.fork(Result<&1,&1,U32 & String,Unit>,Store.capture(Unit,IO.try(Unit,direct_wake(db,player,id,outcome)))))
    parent : Result<&1,&1,U32 & String,Unit> <- direct_join_owned(parent_task)
    worker : Result<&1,&1,U32 & String,Unit> <- direct_join_owned(worker_task)
    IO.pure(Result<&1,&1,U32 & String,Unit>,combine(prior,combine(parent,worker)))

# Already owed input starts before the owner joins deferred notification children.
# Route continuation requires all owned settlement results.
def direct_route_after_due(+db: String, +player: String, +id: String, +log: String, +outcome: Outcome, settled: Result<&1,&1,U32 & String,Unit>, route: Result<&1,&1,U32 & String,Bool>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match route:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Unit>,combine(settled,Fail{error}))
    case Done{routed}: match routed:
      case False{}: IO.pure(Result<&1,&1,U32 & String,Unit>,settled)
      case True{}: direct_settled_wake(db,player,id,log,outcome,settled)

def direct_completed(+db: String, +player: String, +id: String, +log: String, +directory: String, +handle: U32, lock: Maybe<U32>, observation: Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>) -> IO(Unit):
  (+outcome,deliveries)=observation
  do IO<Unit>:
    exited : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,record_exit(db,player,id,log,directory,directory ++ "/native.stderr",outcome))
    prepared : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,prepare(db,player,id,log,directory ++ "/native.stderr",outcome))
    observer_released : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,direct_release_lock(lock))
    native_released : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.try(Unit,P.ProcessChild.release(handle)))
    worker_task : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Unit>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,Unit>),IO.fork(Result<&1,&1,U32 & String,Unit>,Store.capture(Unit,IO.try(Unit,direct_wake(db,player,id,outcome)))))
    questions : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.try(Unit,NativeRequests.settle(deliveries)))
    acknowledged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.try(Unit,direct_acknowledge(handle)))
    route : Result<&1,&1,U32 & String,Bool> <- Store.capture(Bool,direct_route_decided(db,player,id,outcome))
    parent : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.try(Unit,finish(db,player,id,log,outcome)))
    worker : Result<&1,&1,U32 & String,Unit> <- direct_join_owned(worker_task)
    settled : Result<&1,&1,U32 & String,Unit> <- direct_route_after_due(db,player,id,log,outcome,combine(exited,combine(prepared,combine(observer_released,combine(native_released,combine(questions,combine(acknowledged,combine(parent,worker))))))),route)
    IO.pass(Unit,settled)

def direct_unstarted(+db: String, +player: String, +id: String, +log: String, +directory: String, lock: Maybe<U32>, error: String) -> IO(Unit):
  do IO<Unit>:
    +outcome : Outcome <- IO.pure(Outcome,Ended{"start failed","","Player process could not start: " ++ error,True{}})
    exited : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,record_exit(db,player,id,log,"",directory ++ "/native.stderr",outcome))
    prepared : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,prepare(db,player,id,log,directory ++ "/native.stderr",outcome))
    released : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,direct_release_lock(lock))
    settled : Result<&1,&1,U32 & String,Unit> <- direct_parallel_finish_wake(db,player,id,log,outcome,combine(exited,combine(prepared,released)))
    IO.pass(Unit,settled)

# Pass the delivery channels and lock to the selected continuation: the verdict is the
# account-handoff decision on the outer call and the same-account rate-retry decision
# on the nested call.
def direct_handoff_decided(advanced: Bool, deliveries: List<Chan(Result<&1,&1,U32 & String,String>)>, lock: Maybe<U32>, otherwise: List<Chan(Result<&1,&1,U32 & String,String>)> -> Maybe<U32> -> IO(Unit), proceed: List<Chan(Result<&1,&1,U32 & String,String>)> -> Maybe<U32> -> IO(Unit)) -> IO(Unit):
  match advanced:
    case False{}: otherwise(deliveries,lock)
    case True{}: proceed(deliveries,lock)

# Match a retained terminal observation as a signature parameter and run the
# locked continuation with its Ended fields.
def with_retained_outcome(held: U32, outcome: Outcome, deliveries: List<Chan(Result<&1,&1,U32 & String,String>)>, locked: U32 -> String -> String -> String -> Bool -> List<Chan(Result<&1,&1,U32 & String,String>)> -> IO(Unit)) -> IO(Unit):
  match outcome:
    case Ended{status,event,error,incomplete}: locked(held,status,event,error,incomplete,deliveries)

# Dispatch a retained observation through unlocked and locked continuations.
def with_retained_observation(observation: Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>, lock: Maybe<U32>, unlocked: Outcome -> List<Chan(Result<&1,&1,U32 & String,String>)> -> IO(Unit), locked: U32 -> String -> String -> String -> Bool -> List<Chan(Result<&1,&1,U32 & String,String>)> -> IO(Unit)) -> IO(Unit):
  (outcome,deliveries)=observation
  match lock:
    case None{}: unlocked(outcome,deliveries)
    case Some{held}: with_retained_outcome(held,outcome,deliveries,locked)

# Self-recursive across successive handoffs, like the consume IO loops above.
@unsafe
def direct_second_started(+db: String, +player: String, +id: String, +log: String, +directory: String, +harness: String, +requested: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +prompt: String, +session: String, lock: Maybe<U32>, start: P.RetainedStart) -> IO(Unit):
  match start:
    case P.Retained{+handle}: do IO<Unit>:
      reconciled : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,Stop.started(db,player,id,directory))
      observation : Outcome & List<Chan(Result<&1,&1,U32 & String,String>)> <- retained_output(db,player,id,log,harness,directory,handle,requested)
      with_retained_observation(with_start_record(reconciled,observation),lock,
        +outcome => deliveries => direct_completed(db,player,id,log,directory,handle,None{},(outcome,deliveries)),
        +held => status => +event => +error => +incomplete => deliveries => do IO<Unit>:
          conversation_read : Result<&1,&1,U32 & String,String> <- Store.capture(String,direct_conversation(db,player,session))
          match conversation_read:
            case Fail{cause}: direct_completed(db,player,id,log,directory,handle,Some{held},(with_direct_read_error(Ended{status,event,error,incomplete},"Direct conversation",cause),deliveries))
            case Done{+conversation}: do IO<Unit>:
              advanced_read : Result<&1,&1,U32 & String,Bool> <- Store.capture(Bool,Subs.profile_handoff(db,player,id,event,conversation,cmd,cwd))
              match advanced_read:
                case Fail{cause}: direct_completed(db,player,id,log,directory,handle,Some{held},(with_direct_read_error(Ended{status,event,error,incomplete},"Profile handoff",cause),deliveries))
                case Done{advanced}: direct_handoff_decided(advanced, deliveries, Some{held},
                  moved_deliveries => moved_lock => do IO<Unit>:
                    transient_read : Result<&1,&1,U32 & String,Bool> <- Store.capture(Bool,Subs.transient_provider_error(db,event))
                    match transient_read:
                      case Fail{cause}: direct_completed(db,player,id,log,directory,handle,moved_lock,(with_direct_read_error(Ended{status,event,error,incomplete},"Provider classification",cause),moved_deliveries))
                      case Done{transient}: direct_handoff_decided(Bool.and(transient,Bool.and(Bool.not(incomplete),String.is_empty(error))), moved_deliveries, moved_lock,
                        inner_deliveries => inner_lock => direct_completed(db,player,id,log,directory,handle,inner_lock,(Ended{status,event,error,incomplete},inner_deliveries)),
                        inner_deliveries => inner_lock => do IO<Unit>:
                          cleaned : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,direct_recorded_cleanup(db,player,id,log,directory,handle,inner_deliveries,Ended{status,event,error,incomplete}))
                          match cleaned:
                            case Fail{cause}: direct_cleanup_failed(db,player,id,Ended{status,event,error,incomplete},inner_lock,cause)
                            case Done{unit}: direct_transient_relaunch_locked(db,player,id,cmd,model,effort,cwd,task,log,harness,directory ++ ".retry",prompt,conversation,held)),
                  moved_deliveries => moved_lock => do IO<Unit>:
                    cleaned : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,direct_recorded_cleanup(db,player,id,log,directory,handle,moved_deliveries,Ended{status,event,error,incomplete}))
                    match cleaned:
                      case Fail{cause}: direct_cleanup_failed(db,player,id,Ended{status,event,error,incomplete},moved_lock,cause)
                      case Done{unit}: direct_handoff_relaunch_locked(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,conversation,held)))
    case P.Unstarted{error}: direct_unstarted(db,player,id,log,directory,lock,error)


# Every fallible relaunch preparation step completes under capture before host admission.
def direct_relaunch_prepare(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +log: String, +harness: String, +directory: String, +prompt: String, +conversation: String, +mode: String) -> IO(DirectRelaunch):
  do IO<DirectRelaunch>:
    +next_directory : String <- Bool.pick(IO(String),String.eq(mode,"continued"),direct_continued_directory(db,player,directory),IO.pure(String,Bool.pick(String,String.eq(mode,"fresh"),directory ++ ".fresh",directory)))
    +next_prompt : String <- Bool.pick(IO(String),String.eq(mode,"fresh"),refused_note(cwd,prompt),IO.pure(String,prompt))
    noted : Unit <- Bool.pick(IO(Unit),String.eq(mode,"fresh"),report(db,player,id ++ ":recovery","The recorded conversation could not be resumed; the turn restarted in a fresh conversation that names the workspace's current state."),IO.pure(Unit,Unit{}))
    allowed : Bool <- Stop.admit(db,player,id,"direct",next_directory)
    admitted : Unit <- Stop.admitted(allowed)
    executable : String <- IO.try(String,Lock.SessionLock.executable())
    recovery : String <- IO.pure(String,direct_recovery_argv(executable,db,player,id,cmd,model,effort,cwd,log,harness,next_directory,conversation))
    policy : Logs.Policy <- Logs.policy(db,player)
    +level : String <- IO.pure(String,policy_level(policy))
    launch : RetainedLaunch <- IO.try(RetainedLaunch,retained_prepare(db,player,next_directory,cmd,model,effort,conversation,harness,db ++ ".sessions",next_prompt,level,True{}))
    IO.pure(DirectRelaunch,PreparedAgain{next_directory,next_prompt,Ready{launch,recovery,level}})

def direct_relaunch_locked(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +directory: String, +prompt: String, +conversation: String, +lock: U32, mode: String) -> IO(Unit):
  do IO<Unit>:
    prepared : Result<&1,&1,U32 & String,DirectRelaunch> <- Store.capture(DirectRelaunch,direct_relaunch_prepare(db,player,id,cmd,model,effort,cwd,log,harness,directory,prompt,conversation,mode))
    match prepared:
      case Fail{error}: direct_setup_failure(Unit,db,player,id,log,lock,error)
      case Done{PreparedAgain{+next_directory,+next_prompt,Ready{launch,recovery,level}}}: do IO<Unit>:
        admitted : Result<&1,&1,U32 & String,P.RetainedStart> <- Store.capture(P.RetainedStart,IO.try(P.RetainedStart,retained_admit(db,next_directory,cwd,next_prompt,lock,recovery,launch)))
        match admitted:
          case Fail{error}: direct_setup_failure(Unit,db,player,id,log,lock,error)
          case Done{start}: direct_second_started(db,player,id,log,next_directory,harness,Omp.filter_events(level),cmd,model,effort,cwd,task,prompt,conversation,Some{lock},start)

def direct_restart_with_lock(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +directory: String, +prompt: String, outcome: Outcome, +lock: U32) -> IO(Unit):
  direct_relaunch_locked(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,"",lock,"fresh")

def direct_restart_acquired(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +directory: String, +prompt: String, +outcome: Outcome, lock: Maybe<U32>) -> IO(Unit):
  match lock:
    case None{}: IO.die(Unit,2,"The retained direct attempt ended before its recovery observer reacquired the session; inspect the attempt and retry its pending input.")
    case Some{handle}: direct_restart_with_lock(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,outcome,handle)

def direct_restart_cleaned(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +directory: String, +prompt: String, +outcome: Outcome, lock: Maybe<U32>) -> IO(Unit):
  match lock:
    case Some{held}: direct_restart_with_lock(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,outcome,held)
    case None{}: Lock.SessionLock.acquire_session(Unit,db,player,+database => next => direct_restart_acquired(database,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,outcome,next))

# Start the next account on the same conversation while holding the session lock.
def direct_handoff_relaunch_locked(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +directory: String, +prompt: String, +conversation: String, +lock: U32) -> IO(Unit):
  direct_relaunch_locked(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,conversation,lock,"continued")

# Keeper recovery reacquires the session lock before starting the next account.
def direct_handoff_acquired(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +directory: String, +prompt: String, +conversation: String, lock: Maybe<U32>) -> IO(Unit):
  match lock:
    case None{}: IO.die(Unit,2,"The retained direct attempt ended before its handoff continuation reacquired the session; inspect the attempt and retry its pending input.")
    case Some{held}: direct_handoff_relaunch_locked(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,conversation,held)

# Continue a settled handoff with the held or reacquired session lock.
def direct_handoff_settled(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +directory: String, +prompt: String, +conversation: String, lock: Maybe<U32>) -> IO(Unit):
  match lock:
    case Some{held}: direct_handoff_relaunch_locked(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,conversation,held)
    case None{}: Lock.SessionLock.acquire_session(Unit,db,player,+database => next => direct_handoff_acquired(database,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,conversation,next))

# Retry a terminal request-rate refusal on the same conversation and subscription:
# the record is not advanced, so the retry takes a distinct retry directory while the
# spawn rebinds the unchanged profile. The held lock is already in hand on the observed
# path; keeper recovery reacquires it the same way a handoff does.
def direct_transient_relaunch_locked(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +retry: String, +prompt: String, +conversation: String, +lock: U32) -> IO(Unit):
  direct_relaunch_locked(db,player,id,cmd,model,effort,cwd,task,log,harness,retry,prompt,conversation,lock,"retry")

# Keeper recovery reacquires the session lock before retrying the same account.
def direct_transient_acquired(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +retry: String, +prompt: String, +conversation: String, lock: Maybe<U32>) -> IO(Unit):
  match lock:
    case None{}: IO.die(Unit,2,"The retained direct attempt ended before its provider continuation reacquired the session; inspect the attempt and retry its pending input.")
    case Some{held}: direct_transient_relaunch_locked(db,player,id,cmd,model,effort,cwd,task,log,harness,retry,prompt,conversation,held)

# Continue a settled provider failure with the held or reacquired session lock.
def direct_transient_settled(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +retry: String, +prompt: String, +conversation: String, lock: Maybe<U32>) -> IO(Unit):
  match lock:
    case Some{held}: direct_transient_relaunch_locked(db,player,id,cmd,model,effort,cwd,task,log,harness,retry,prompt,conversation,held)
    case None{}: Lock.SessionLock.acquire_session(Unit,db,player,+database => next => direct_transient_acquired(database,player,id,cmd,model,effort,cwd,task,log,harness,retry,prompt,conversation,next))

# Provider-reported exhaustion advances through the operator's account list.
# Settle the completed attempt and continue its task and conversation.
def direct_handoff_checked(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +directory: String, +prompt: String, +session: String, +handle: U32, lock: Maybe<U32>, deliveries: List<Chan(Result<&1,&1,U32 & String,String>)>, outcome: Outcome) -> IO(Unit):
  match outcome:
    case Ended{status,+event,+error,+incomplete}: do IO<Unit>:
      conversation_read : Result<&1,&1,U32 & String,String> <- Store.capture(String,direct_conversation(db,player,session))
      match conversation_read:
        case Fail{cause}: direct_completed(db,player,id,log,directory,handle,lock,(with_direct_read_error(Ended{status,event,error,incomplete},"Direct conversation",cause),deliveries))
        case Done{+conversation}: do IO<Unit>:
          advanced_read : Result<&1,&1,U32 & String,Bool> <- Store.capture(Bool,Subs.profile_handoff(db,player,id,event,conversation,cmd,cwd))
          match advanced_read:
            case Fail{cause}: direct_completed(db,player,id,log,directory,handle,lock,(with_direct_read_error(Ended{status,event,error,incomplete},"Profile handoff",cause),deliveries))
            case Done{advanced}: direct_handoff_decided(advanced, deliveries, lock,
              moved_deliveries => moved_lock => do IO<Unit>:
                transient_read : Result<&1,&1,U32 & String,Bool> <- Store.capture(Bool,Subs.transient_provider_error(db,event))
                match transient_read:
                  case Fail{cause}: direct_completed(db,player,id,log,directory,handle,moved_lock,(with_direct_read_error(Ended{status,event,error,incomplete},"Provider classification",cause),moved_deliveries))
                  case Done{transient}: direct_handoff_decided(Bool.and(transient,Bool.and(Bool.not(incomplete),String.is_empty(error))), moved_deliveries, moved_lock,
                    inner_deliveries => inner_lock => direct_completed(db,player,id,log,directory,handle,inner_lock,(Ended{status,event,error,incomplete},inner_deliveries)),
                    inner_deliveries => inner_lock => do IO<Unit>:
                      cleaned : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,direct_recorded_cleanup(db,player,id,log,directory,handle,inner_deliveries,Ended{status,event,error,incomplete}))
                      match cleaned:
                        case Fail{cause}: direct_cleanup_failed(db,player,id,Ended{status,event,error,incomplete},inner_lock,cause)
                        case Done{unit}: do IO<Unit>:
                          +retry : String <- IO.pure(String,directory ++ ".retry")
                          direct_transient_settled(db,player,id,cmd,model,effort,cwd,task,log,harness,retry,prompt,conversation,inner_lock)),
              moved_deliveries => moved_lock => do IO<Unit>:
                cleaned : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,direct_recorded_cleanup(db,player,id,log,directory,handle,moved_deliveries,Ended{status,event,error,incomplete}))
                match cleaned:
                  case Fail{cause}: direct_cleanup_failed(db,player,id,Ended{status,event,error,incomplete},moved_lock,cause)
                  case Done{unit}: direct_handoff_settled(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,conversation,moved_lock))

def direct_restart(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +directory: String, +prompt: String, +handle: U32, lock: Maybe<U32>, deliveries: List<Chan(Result<&1,&1,U32 & String,String>)>, +outcome: Outcome) -> IO(Unit):
  do IO<Unit>:
    cleaned : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,direct_recorded_cleanup(db,player,id,log,directory,handle,deliveries,outcome))
    match cleaned:
      case Fail{cause}: direct_cleanup_failed(db,player,id,outcome,lock,cause)
      case Done{unit}: direct_restart_cleaned(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,outcome,lock)

def direct_first_checked(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +directory: String, +prompt: String, +session: String, +handle: U32, lock: Maybe<U32>, deliveries: List<Chan(Result<&1,&1,U32 & String,String>)>, outcome: Outcome, gone: Bool) -> IO(Unit):
  match gone:
    case True{}: direct_restart(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,handle,lock,deliveries,outcome)
    case False{}: direct_handoff_checked(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,session,handle,lock,deliveries,outcome)

def direct_first_observed(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +directory: String, +session: String, +prompt: String, +handle: U32, lock: Maybe<U32>, observation: Outcome & List<Chan(Result<&1,&1,U32 & String,String>)>) -> IO(Unit):
  (+outcome,deliveries)=observation
  do IO<Unit>:
    refused : Result<&1,&1,U32 & String,Bool> <- Store.capture(Bool,refusal(directory ++ "/native.stderr",Bool.not(String.is_empty(session)),outcome))
    match refused:
      case Fail{cause}: direct_completed(db,player,id,log,directory,handle,lock,(with_direct_read_error(outcome,"Conversation refusal",cause),deliveries))
      case Done{gone}: direct_first_checked(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,prompt,session,handle,lock,deliveries,outcome,gone)

def direct_first_started(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +harness: String, +directory: String, +session: String, +prompt: String, +requested: String, lock: Maybe<U32>, start: P.RetainedStart) -> IO(Unit):
  match start:
    case P.Retained{+handle}: do IO<Unit>:
      reconciled : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,Stop.started(db,player,id,directory))
      observation : Outcome & List<Chan(Result<&1,&1,U32 & String,String>)> <- retained_output(db,player,id,log,harness,directory,handle,requested)
      direct_first_observed(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,session,prompt,handle,lock,with_start_record(reconciled,observation))
    case P.Unstarted{error}: direct_unstarted(db,player,id,log,directory,lock,error)

# Setup completes before the request enters native custody. Its failures keep
# the saved input available for an explicit resume of the same turn.
def direct_setup(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +log: String, +session: String, +harness: String, +directory: String, prompt: String) -> IO(Result<&1,&1,U32 & String,DirectSetup>):
  do IO<Result<&1,&1,U32 & String,DirectSetup>>:
    receiver : Unit <- Control.default_receiver(db,player,cmd,model,effort,cwd,log)
    executable : String <- IO.try(String,Lock.SessionLock.executable())
    recovery : String <- IO.pure(String,direct_recovery_argv(executable,db,player,id,cmd,model,effort,cwd,log,harness,directory,session))
    policy : Logs.Policy <- Logs.policy(db,player)
    +level : String <- IO.pure(String,policy_level(policy))
    launch : RetainedLaunch <- IO.try(RetainedLaunch,retained_prepare(db,player,directory,cmd,model,effort,session,harness,db ++ ".sessions",prompt,level,True{}))
    IO.pure(Result<&1,&1,U32 & String,DirectSetup>,Done{Ready{launch,recovery,level}})

def direct_setup_result(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, task: String, +log: String, session: String, +harness: String, +directory: String, +prompt: String, +lock: U32, setup: Result<&1,&1,U32 & String,DirectSetup>) -> IO(Unit):
  match setup:
    case Fail{error}: direct_setup_failure(Unit,db,player,id,log,lock,error)
    case Done{Ready{launch,recovery,+level}}: do IO<Unit>:
      start : Result<&1,&1,U32 & String,P.RetainedStart> <- Store.capture(P.RetainedStart,IO.try(P.RetainedStart,retained_admit(db,directory,cwd,prompt,lock,recovery,launch)))
      match start:
        case Fail{error}: direct_setup_failure(Unit,db,player,id,log,lock,error)
        case Done{owned}: direct_first_started(db,player,id,cmd,model,effort,cwd,task,log,harness,directory,session,prompt,Omp.filter_events(level),Some{lock},owned)

def direct_replay_output(+db: String, +player: String, +id: String, cmd: String, model: String, effort: String, cwd: String, log: String) -> IO(Unit):
  do IO<Unit>:
    receiver : Unit <- Control.default_receiver(db,player,cmd,model,effort,cwd,log)
    +saved : String <- IO.try(String,Store.commit(db,C.Delivery{id}))
    notified : Result<&1,&1,U32 & String,String> <- Delivery.turn_report_replay(db,id,saved)
    written : Result<&1,&1,U32 & String,Unit> <- T.Text.control_output(saved)
    IO.pass(Unit,combine(Delivery.wake_result(notified),written))

def direct_admission_setup(+db: String, +player: String, +id: String, cmd: String, model: String, effort: String, cwd: String, log: String, session: String, harness: String, +directory: String, prompt: String) -> IO(DirectSetup):
  do IO<DirectSetup>:
    allowed : Bool <- Stop.admit(db,player,id,"direct",directory)
    admitted : Unit <- Stop.admitted(allowed)
    IO.try(DirectSetup,direct_setup(db,player,id,cmd,model,effort,cwd,log,session,harness,directory,prompt))

def choose(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +session: String, +harness: String, +directory: String, +prompt: String, +lock: U32, replay: Bool) -> IO(Unit):
  match replay:
    case True{}: do IO<Unit>:
      output : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,direct_replay_output(db,player,id,cmd,model,effort,cwd,log))
      replay_finished(db,player,lock,output)
    case False{}: do IO<Unit>:
      setup : Result<&1,&1,U32 & String,DirectSetup> <- Store.capture(DirectSetup,direct_admission_setup(db,player,id,cmd,model,effort,cwd,log,session,harness,directory,prompt))
      direct_setup_result(db,player,id,cmd,model,effort,cwd,task,log,session,harness,directory,prompt,lock,setup)

def supported_harness(supported: Bool) -> IO(Unit):
  match supported:
    case True{}: IO.pure(Unit,Unit{})
    case False{}: IO.die(Unit,2,"No turn adapter for the player's recorded harness.")

def matching_turn(matches: Bool) -> IO(Unit):
  match matches:
    case True{}: IO.pure(Unit,Unit{})
    case False{}: IO.die(Unit,2,"The turn ID already belongs to a different player or message kind.")

# The turn identity is admitted only when the message it names was sent by this
# player as a report: the count is zero for every other sender or kind.
def id_owner_sql(id: String, player: String) -> String:
  "SELECT count(*) FROM messages WHERE id=" ++ C.q(id) ++ " AND (sender<>" ++ C.q(player) ++ " OR kind<>'report');"

# The turn identity is admitted only when the store already holds that message.
def turn_present_sql(id: String) -> String:
  "SELECT count(*) FROM messages WHERE id=" ++ C.q(id) ++ ";"

def player_preflight(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +session: String, +harness: String, missing: Bool) -> IO(DirectSelection):
  match missing:
    case True{}: IO.die(DirectSelection,2,"Player is not registered; register it before starting a turn.")
    case False{}: do IO<DirectSelection>:
      supported : Unit <- supported_harness(Bool.or(String.eq(harness,"omp\n"),Bool.or(String.eq(harness,"codex\n"),Bool.or(String.eq(harness,"claude-code\n"),String.eq(harness,"muse\n")))))
      foreign : String <- IO.try(String,DB.Sql.query(db,id_owner_sql(id,player)))
      identity : Unit <- matching_turn(String.eq(foreign,"0\n"))
      +prompt : String <- IO.try(String,T.Text.read(task))
      +directory : String <- direct_directory(db,id)
      request : Unit <- direct_request_checked(db,id,player,Tx.trim_nl(harness),cmd,model,effort,cwd,task,prompt,log,session,directory)
      found : String <- IO.try(String,DB.Sql.query(db,turn_present_sql(id)))
      launched_prompt : String <- direct_task_prompt(db,player,id,prompt)
      IO.pure(DirectSelection,SelectedDirect{directory,launched_prompt,String.eq(found,"1\n")})

def player_checked(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +task: String, +log: String, +session: String, +harness: String, +lock: U32, missing: Bool) -> IO(Unit):
  do IO<Unit>:
    prepared : Result<&1,&1,U32 & String,DirectSelection> <- Store.capture(DirectSelection,player_preflight(db,player,id,cmd,model,effort,cwd,task,log,session,harness,missing))
    match prepared:
      case Fail{error}: replay_finished(db,player,lock,Fail{error})
      case Done{SelectedDirect{directory,prompt,replay}}: choose(db,player,id,cmd,model,effort,cwd,task,log,session,harness,directory,prompt,lock,replay)

def replay_finished(db: String, player: String, lock: U32, output: Result<&1,&1,U32 & String,Unit>) -> IO(Unit):
  do IO<Unit>:
    released : Result<&1,&1,U32 & String,Unit> <- Lock.SessionLock.release(lock)
    wake : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.try(Unit,Delivery.wake_pending(db,player,"0")))
    IO.pass(Unit,combine(output,combine(released,wake)))

def captured_finish(db: String, player: String, id: String, log: String, outcome: Outcome) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    finished : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit>> <- Store.capture(Result<&1,&1,U32 & String,Unit>,finish(db,player,id,log,outcome))
    IO.pure(Result<&1,&1,U32 & String,Unit>,prompt_sent(finished))

def complete_outcome_locked(+db: String, +player: String, +id: String, +log: String, lock: U32, result: Maybe<Outcome>) -> IO(Unit):
  match result:
    case None{}: replay_finished(db,player,lock,Done{Unit{}})
    case Some{+outcome}: do IO<Unit>:
      exited : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,record_exit(db,player,id,log,log,log ++ ".stderr",outcome))
      prepared : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,prepare(db,player,id,log,log ++ ".stderr",outcome))
      released : Result<&1,&1,U32 & String,Unit> <- Lock.SessionLock.release(lock)
      delivery_task : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Unit>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,Unit>),IO.fork(Result<&1,&1,U32 & String,Unit>,captured_finish(db,player,id,log,outcome)))
      wake : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.try(Unit,direct_wake(db,player,id,outcome)))
      match delivery_task:
        case Fail{error}: do IO<Unit>:
          finished : Result<&1,&1,U32 & String,Unit> <- captured_finish(db,player,id,log,outcome)
          IO.pass(Unit,combine(exited,combine(prepared,combine(released,combine(wake,combine(Fail{error},finished))))))
        case Done{task}: do IO<Unit>:
          finished : Result<&1,&1,U32 & String,Unit> <- join_sender(Some{task})
          IO.pass(Unit,combine(exited,combine(prepared,combine(released,combine(wake,finished)))))

def complete_locked(db: String, player: String, id: String, log: String, lock: U32, result: Result<&1,&1,U32 & String,Maybe<Outcome>>) -> IO(Unit):
  match result:
    case Fail{error}: replay_finished(db,player,lock,Fail{error})
    case Done{outcome}: complete_outcome_locked(db,player,id,log,lock,outcome)

def retained_receive_admitted(recovery: Maybe<String>) -> IO(Unit):
  match recovery:
    case None{}: IO.pure(Unit,Unit{})
    case Some{args}: IO.die(Unit,2,"Session retains an interrupted native receive; run receive to observe its output and completion before starting a direct turn.")

# The acquired canonical guard protects this check before direct admission.
# An exited execution can still retain an unfinished receive checkpoint.
def retained_receive_guard(+db: String, player: String) -> IO(Unit):
  do IO<Unit>:
    directory : String <- IO.try(String,DB.Sql.query(db,"SELECT coalesce((SELECT directory FROM executions WHERE session=" ++ C.q(player) ++ " AND mode='retained'),'');"))
    recovery : Maybe<String> <- IO.try(Maybe<String>,P.ProcessChild.recovery_argv(Tx.trim_nl(directory)))
    retained_receive_admitted(recovery)

def unresolved_direct_execution_guard(+db: String, player: String) -> IO(Unit):
  do IO<Unit>:
    active : String <- IO.try(String,DB.Sql.query(db,"SELECT count(*) FROM executions WHERE session=" ++ C.q(player) ++ " AND mode='direct' AND phase<>'exited';"))
    Stop.error_result("Session retains an unresolved native attempt; observe its recorded receive or direct recovery before starting another turn.",String.eq(active,"0\n"))

def acquired_harness(+db: String, +player: String) -> IO(String):
  do IO<String>:
    retained : Unit <- retained_receive_guard(db,player)
    direct : Unit <- unresolved_direct_execution_guard(db,player)
    IO.try(String,DB.Sql.query(db,"SELECT harness FROM sessions WHERE id=" ++ C.q(player) ++ ";"))

def acquired(+db: String, +player: String, +id: String, cmd: String, model: String, effort: String, cwd: String, task: String, +log: String, session: String, missing: Bool, lock: Maybe<U32>) -> IO(Unit):
  match lock:
    case None{}: IO.die(Unit,2,"Session already has an active native turn; send a message to queue input.")
    case Some{handle}: do IO<Unit>:
      checked : Result<&1,&1,U32 & String,String> <- Store.capture(String,acquired_harness(db,player))
      match checked:
        case Fail{error}: replay_finished(db,player,handle,Fail{error})
        case Done{harness}: player_checked(db,player,id,cmd,model,effort,cwd,task,log,session,harness,handle,missing)

def direct_decoded(decoded: Req.Scalar) -> IO(String):
  match decoded:
    case Req.ScalarText{value}: IO.pure(String,value)
    case other: IO.die(String,22,"Retained direct request text could not be decoded: " ++ Req.scalar_reason(other))

def direct_field(encoded: String) -> IO(String):
  direct_decoded(Req.decode_scalar_utf8(Tx.hex_decode(encoded)))

def direct_request_fields(fields: List<&2,String>) -> IO(DirectRequest):
  match fields:
    case id <> harness <> command <> model <> effort <> workspace <> task_path <> task <> output <> native <> directory <> original_directory <> Nil{}: do IO<DirectRequest>:
      saved_id : String <- direct_field(id)
      saved_harness : String <- direct_field(harness)
      saved_command : String <- direct_field(command)
      saved_model : String <- direct_field(model)
      saved_effort : String <- direct_field(effort)
      saved_workspace : String <- direct_field(workspace)
      saved_task_path : String <- direct_field(task_path)
      saved_task : String <- direct_field(task)
      saved_output : String <- direct_field(output)
      saved_native : String <- direct_field(native)
      saved_directory : String <- direct_field(directory)
      saved_original_directory : String <- direct_field(original_directory)
      IO.pure(DirectRequest,Saved{saved_id,saved_harness,saved_command,saved_model,saved_effort,saved_workspace,saved_task_path,saved_task,saved_output,saved_native,saved_directory,saved_original_directory})
    case other: IO.die(DirectRequest,22,"Retained direct request fields could not be decoded.")

def direct_pending_sql(session: String, +id: String) -> String:
  "SELECT hex(r.id)||'|'||hex(r.harness)||'|'||hex(r.command)||'|'||hex(r.model)||'|'||hex(r.effort)||'|'||hex(r.workspace)||'|'||hex(r.task_path)||'|'||hex(r.task)||'|'||hex(r.output)||'|'||hex(CASE WHEN e.directory=r.directory THEN r.native WHEN e.directory=r.directory||'.fresh' THEN '' ELSE coalesce(nullif(s.native,''),r.native) END)||'|'||hex(e.directory)||'|'||hex(r.directory) FROM direct_turn_requests r JOIN executions e ON e.id=r.id AND e.session=r.session JOIN sessions s ON s.id=r.session WHERE r.session=" ++ C.q(session) ++ " AND (" ++ C.q(id) ++ "='' OR r.id=" ++ C.q(id) ++ ") AND e.mode='direct' AND (e.phase='starting' OR e.status='setup failed') AND NOT " ++ C.stopped_session_sql("r.session") ++ ";"

def direct_pending_value(value: String, empty: Bool) -> IO(Maybe<DirectRequest>):
  match empty:
    case True{}: IO.pure(Maybe<DirectRequest>,None{})
    case False{}: do IO<Maybe<DirectRequest>>:
      request : DirectRequest <- direct_request_fields(String.split(value,Char.from_u32(124)))
      IO.pure(Maybe<DirectRequest>,Some{request})

def direct_pending_table(+db: String, session: String, id: String, present: Bool) -> IO(Maybe<DirectRequest>):
  match present:
    case False{}: IO.pure(Maybe<DirectRequest>,None{})
    case True{}: do IO<Maybe<DirectRequest>>:
      row : String <- IO.try(String,DB.Sql.read(db,direct_pending_sql(session,id)))
      +value : String <- IO.pure(String,Tx.trim_nl(row))
      direct_pending_value(value,String.is_empty(value))

def direct_pending(+db: String, session: String, id: String) -> IO(Maybe<DirectRequest>):
  do IO<Maybe<DirectRequest>>:
    table : String <- IO.try(String,DB.Sql.read(db,"SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='direct_turn_requests');"))
    direct_pending_table(db,session,id,String.eq(table,"1\n"))

def direct_resume_dispatch(+db: String, +player: String, request: Maybe<DirectRequest>) -> IO(Result<&1,&1,U32 & String,Maybe<String>>):
  match request:
    case None{}: IO.pure(Result<&1,&1,U32 & String,Maybe<String>>,Done{None{}})
    case Some{Saved{+id,harness,command,model,effort,workspace,task_path,task,output,native,directory,original_directory}}: do IO<Result<&1,&1,U32 & String,Maybe<String>>>:
      executable : String <- IO.try(String,Lock.SessionLock.executable())
      launched : String <- IO.try(String,HostControl.Control.launch(Tx.enc_argv([executable,"--recover-direct",db,player,id,command,model,effort,workspace,output,harness,directory,native]),db,id))
      answer : String <- IO.try(String,DB.Sql.read(db,"SELECT json_object('session'," ++ C.q(player) ++ ",'attempt'," ++ C.q(id) ++ ",'launch',json(" ++ C.q(launched) ++ "),'latestReportId',(SELECT id FROM messages WHERE sender=" ++ C.q(player) ++ " AND kind='report' ORDER BY seq DESC LIMIT 1),'latestReport',(SELECT body FROM messages WHERE sender=" ++ C.q(player) ++ " AND kind='report' ORDER BY seq DESC LIMIT 1));"))
      IO.pure(Result<&1,&1,U32 & String,Maybe<String>>,Done{Some{answer}})

def direct_resume_released(dispatched: Result<&1,&1,U32 & String,Maybe<String>>, released: Result<&1,&1,U32 & String,Unit>) -> IO(Maybe<String>):
  match dispatched:
    case Fail{(+code,cause)}: IO.die(Maybe<String>,code,append_write_error(cause,released))
    case Done{answer}: do IO<Maybe<String>>:
      closed : Unit <- IO.pass(Unit,released)
      IO.pure(Maybe<String>,answer)

def direct_resume_acquired(+db: String, +player: String, lock: Maybe<U32>) -> IO(Maybe<String>):
  match lock:
    case None{}: IO.pure(Maybe<String>,None{})
    case Some{handle}: do IO<Maybe<String>>:
      request : Result<&1,&1,U32 & String,Maybe<DirectRequest>> <- Store.capture(Maybe<DirectRequest>,direct_pending(db,player,""))
      dispatched : Result<&1,&1,U32 & String,Maybe<String>> <- direct_resume_selected(db,player,request)
      released : Result<&1,&1,U32 & String,Unit> <- Lock.SessionLock.release(handle)
      direct_resume_released(dispatched,released)

def direct_resume_selected(db: String, player: String, request: Result<&1,&1,U32 & String,Maybe<DirectRequest>>) -> IO(Result<&1,&1,U32 & String,Maybe<String>>):
  match request:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Maybe<String>>,Fail{error})
    case Done{saved}: do IO<Result<&1,&1,U32 & String,Maybe<String>>>:
      dispatched : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Maybe<String>>> <- Store.capture(Result<&1,&1,U32 & String,Maybe<String>>,direct_resume_dispatch(db,player,saved))
      match dispatched:
        case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Maybe<String>>,Fail{error})
        case Done{result}: IO.pure(Result<&1,&1,U32 & String,Maybe<String>>,result)

# Public resume dispatches the saved request; native custody still owns any
# launched attempt. The recovery child acquires the session guard before setup.
def resume_pending_request(db: String, +player: String, request: Maybe<DirectRequest>) -> IO(Maybe<String>):
  match request:
    case None{}: IO.pure(Maybe<String>,None{})
    case Some{saved}: Lock.SessionLock.acquire_session(Maybe<String>,db,player,+database => lock => direct_resume_acquired(database,player,lock))

def resume_pending(+db: String, +player: String) -> IO(Maybe<String>):
  do IO<Maybe<String>>:
    request : Maybe<DirectRequest> <- direct_pending(db,player,"")
    resume_pending_request(db,player,request)

def direct_missing_prompt(db: String, player: String, id: String, directory: String, original_directory: String, cwd: String, +saved: String) -> IO(String):
  do IO<String>:
    prompt : String <- Bool.pick(IO(String),String.eq(directory,original_directory ++ ".fresh"),refused_note(cwd,saved),IO.pure(String,saved))
    direct_task_prompt(db,player,id,prompt)

def direct_saved_prompt(db: String, player: String, id: String, directory: String, original_directory: String, cwd: String, saved: String, read: Result<&1,&1,U32 & String,String>) -> IO(String):
  match read:
    case Done{prompt}: IO.pure(String,prompt)
    case Fail{(+code,cause)}:
      Bool.pick(IO(String),U32.is_eq(code,2),direct_missing_prompt(db,player,id,directory,original_directory,cwd,saved),IO.die(String,code,cause))

def direct_prelaunch_request(+db: String, +player: String, +lock: U32, request: Maybe<DirectRequest>) -> IO(Unit):
  match request:
    case None{}: replay_finished(db,player,lock,Fail{(2,"The session has no interrupted direct setup to resume; inspect its current execution and input.")})
    case Some{Saved{+id,+harness,+command,+model,+effort,+workspace,task_path,+task,+output,+native,+directory,original_directory}}: do IO<Unit>:
      retained : Result<&1,&1,U32 & String,String> <- T.Text.read(directory ++ "/prompt.txt")
      prepared : Result<&1,&1,U32 & String,String> <- Store.capture(String,direct_saved_prompt(db,player,id,directory,original_directory,workspace,task,retained))
      match prepared:
        case Fail{error}: direct_setup_failure(Unit,db,player,id,output,lock,error)
        case Done{prompt}: choose(db,player,id,command,model,effort,workspace,task_path,output,native,harness ++ "\n",directory,prompt,lock,False{})

def direct_prelaunch(+db: String, +player: String, +id: String, +log: String) -> IO(Unit):
  do IO<Unit>:
    +database : String <- IO.try(String,Lock.SessionLock.canonical(db))
    +handle : U32 <- IO.try(U32,Lock.SessionLock.wait_acquire(database,player))
    request : Result<&1,&1,U32 & String,Maybe<DirectRequest>> <- Store.capture(Maybe<DirectRequest>,direct_pending(database,player,id))
    match request:
      case Fail{error}: direct_setup_failure(Unit,database,player,id,log,handle,error)
      case Done{saved}: direct_prelaunch_request(database,player,handle,saved)

# The retained owner invokes this entry after the original observer exits. It
# attaches to the same native process and completes the same public turn ID.
def recover_retained(+db: String, +player: String, +id: String, +cmd: String, +model: String, +effort: String, +cwd: String, +log: String, +harness: String, +directory: String, +session: String) -> IO(Unit):
  do IO<Unit>:
    +recorded_harness : String <- IO.try(String,DB.Sql.query(db,"SELECT harness FROM sessions WHERE id=" ++ C.q(player) ++ ";"))
    valid_harness : Unit <- Stop.error_result("Recorded direct recovery harness differs from the current session; preserve the attempt and inspect its manifest.",String.eq(Tx.trim_nl(recorded_harness),harness))
    prompt : String <- IO.try(String,T.Text.read(directory ++ "/prompt.txt"))
    +handle : U32 <- IO.try(U32,Custody.Instance.attach(db,directory))
    reconciled : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,Stop.observing(db,player,id,directory))
    observation : Outcome & List<Chan(Result<&1,&1,U32 & String,String>)> <- retained_output(db,player,id,log,recorded_harness,directory,handle,"unknown")
    direct_first_observed(db,player,id,cmd,model,effort,cwd,"",log,recorded_harness,directory,session,prompt,handle,None{},with_start_record(reconciled,observation))

def recover_launch(+db: String, +player: String, +id: String, cmd: String, model: String, effort: String, cwd: String, log: String, harness: String, directory: String, session: String, launch: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  match launch:
    case Done{marker}: recover_retained(db,player,id,cmd,model,effort,cwd,log,harness,directory,session)
    case Fail{(+code,cause)}:
      Bool.pick(IO(Unit),U32.is_eq(code,2),direct_prelaunch(db,player,id,log),IO.die(Unit,code,cause))

def recover(+db: String, +player: String, +id: String, cmd: String, model: String, effort: String, cwd: String, log: String, +harness: String, +directory: String, session: String) -> IO(Unit):
  do IO<Unit>:
    checked : Unit <- direct_recovery_checked(db,player,id,harness,directory)
    launch : Result<&1,&1,U32 & String,String> <- T.Text.read(directory ++ "/launch")
    recover_launch(db,player,id,cmd,model,effort,cwd,log,harness,directory,session,launch)

def run(+db: String, +player: String, id: String, cmd: String, model: String, effort: String, cwd: String, task: String, log: String, session: String) -> IO(Unit):
  do IO<Unit>:
    recorded : String <- IO.try(String,Store.commit(db,C.Session{player}))
    Lock.SessionLock.acquire_session(Unit,db,player,
      +database => lock => acquired(database,player,id,cmd,model,effort,cwd,task,log,session,String.is_empty(recorded),lock))
