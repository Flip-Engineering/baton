import Base
import ./stop.bend as Stop
import ./urgent-climb.bend as UrgentClimb
import ./receive.bend as Receive
import ../coordinator/commands.bend as C
import ../host/process.bend as P
import ../host/session-lock.bend as Lock
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx
import ../context/native-runtime.bend as ContextRuntime

# These equations bind command admission and keeper control effects. SQLite
# transaction isolation and native process lifetime remain host obligations;
# the stop fixtures exercise those boundaries with controlled native processes.
law stopped_receive_cannot_acquire_an_owner:
  for db: String
  for session: String
  for cmd: String
  for model: String
  for effort: String
  for cwd: String
  for log: String
  for again: String -> IO(Result<&1,&1,U32 & String,Unit>)
  for predecessor: String
  for -updates: Chan(String)
  {Receive.available(db,session,cmd,model,effort,cwd,log,again,True{},predecessor,updates) == IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{(2,"Session is terminally stopped; queued input will not execute. Read its session and retained inbox.")}) : IO(Result<&1,&1,U32 & String,Unit>)}

def stopped_receive_cannot_acquire_an_owner(db,session,cmd,model,effort,cwd,log,again,predecessor,updates):
  {==}

def refused_admission_releases(lock: U32) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    released : Unit <- IO.try(Unit,Lock.SessionLock.release(lock))
    IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{(2,"Session is terminally stopped; queued input will not execute. Read its session and retained inbox.")})

law stopped_admission_releases_without_launch:
  for db: String
  for session: String
  for id: String
  for cmd: String
  for route: String
  for thinking: String
  for workspace: String
  for log: String
  for +lock: U32
  for cursor: String
  for native: String
  for attempt: String
  for harness: String
  for storage: String
  for prompt: String
  for recovery: String
  for predecessor: String
  for again: String -> IO(Result<&1,&1,U32 & String,Unit>)
  {Receive.start_admitted(db,session,id,cmd,route,thinking,workspace,log,lock,cursor,native,attempt,harness,storage,prompt,recovery,predecessor,again,False{}) == refused_admission_releases(lock) : IO(Result<&1,&1,U32 & String,Unit>)}

def stopped_admission_releases_without_launch(db,session,id,cmd,route,thinking,workspace,log,lock,cursor,native,attempt,harness,storage,prompt,recovery,predecessor,again):
  {==}

# Both direct turns and retained receives call this transaction while holding
# their session lock. The terminal stop predicate and the derived completion
# closure of the assignment (C.task_closed_sql) also decide the result.
law stop_admission_transaction_preserves_terminal_state:
  for +session: String
  for +id: String
  for +mode: String
  for +directory: String
  {Stop.admit_sql(session,id,mode,directory) == "BEGIN IMMEDIATE;INSERT INTO executions(session,id,mode,directory,phase,status) SELECT " ++ C.q(session) ++ "," ++ C.q(id) ++ "," ++ C.q(mode) ++ "," ++ C.q(directory) ++ ",'starting','' WHERE NOT EXISTS(SELECT 1 FROM session_stops WHERE session=" ++ C.q(session) ++ ") AND NOT " ++ C.task_closed_sql(C.q(session)) ++ " ON CONFLICT(session) DO UPDATE SET id=excluded.id,mode=excluded.mode,directory=excluded.directory,phase=excluded.phase,status='';SELECT NOT EXISTS(SELECT 1 FROM session_stops WHERE session=" ++ C.q(session) ++ ") AND NOT " ++ C.task_closed_sql(C.q(session)) ++ ";COMMIT;" : String}

def stop_admission_transaction_preserves_terminal_state(session,id,mode,directory):
  {==}

law force_stop_keeps_the_recorded_live_attempt:
  for +session: String
  for +id: String
  {Stop.force_sql(session,id) == "BEGIN IMMEDIATE;" ++ C.schema() ++ "UPDATE session_stops SET signal=9 WHERE session=" ++ C.q(session) ++ " AND id=" ++ C.q(id) ++ " AND EXISTS(SELECT 1 FROM executions e WHERE e.session=session_stops.session AND e.id=session_stops.attempt AND e.phase<>'exited');SELECT CASE WHEN EXISTS(SELECT 1 FROM session_stops WHERE session=" ++ C.q(session) ++ " AND id=" ++ C.q(id) ++ ") THEN '' ELSE 'Force requires the exact existing stop ID for this session; read the session before retrying.' END;COMMIT;" : String}

def force_stop_keeps_the_recorded_live_attempt(session,id):
  {==}

def submit_term(+db: String, session: String, attempt: String, directory: String) -> IO(Unit):
  do IO<Unit>:
    result : Result<&1,&1,U32 & String,Unit> <- P.ProcessChild.control_signal(directory,15)
    saved : String <- IO.try(String,DB.Sql.query(db,Stop.control_result_sql(session,attempt,15,result)))
    IO.pure(Unit,Unit{})

law ordinary_stop_submits_term_to_its_attempt:
  for +db: String
  for +session: String
  for +attempt: String
  for +directory: String
  {Stop.send_control(db,session,attempt,directory,15) == submit_term(db,session,attempt,directory) : IO(Unit)}

def ordinary_stop_submits_term_to_its_attempt(db,session,attempt,directory):
  {==}

def submit_force(+db: String, session: String, attempt: String, directory: String) -> IO(Unit):
  do IO<Unit>:
    result : Result<&1,&1,U32 & String,Unit> <- P.ProcessChild.control_signal(directory,9)
    saved : String <- IO.try(String,DB.Sql.query(db,Stop.control_result_sql(session,attempt,9,result)))
    IO.pure(Unit,Unit{})

law explicit_force_submits_kill_to_its_attempt:
  for +db: String
  for +session: String
  for +attempt: String
  for +directory: String
  {Stop.send_control(db,session,attempt,directory,9) == submit_force(db,session,attempt,directory) : IO(Unit)}

def explicit_force_submits_kill_to_its_attempt(db,session,attempt,directory):
  {==}

law idle_stop_submits_no_signal:
  for db: String
  for session: String
  for attempt: String
  for directory: String
  {Stop.send_control(db,session,attempt,directory,0) == IO.pure(Unit,Unit{}) : IO(Unit)}

def idle_stop_submits_no_signal(db,session,attempt,directory):
  {==}

# Stop acceptance writes its current state after control submission and
# evaluates the urgent climb, because a stopped holder cannot run. Native exit
# and parent report delivery are performed by the retained observer.
def accepted_stop(+db: String, +session: String, +id: String, +reason: String, +force: Bool) -> IO(Unit):
  do IO<Unit>:
    error : String <- IO.try(String,Stop.request(db,session,id,reason,force))
    checked : Unit <- Stop.validate(error)
    released : Unit <- Stop.release_starting(db,session)
    reconciled : Unit <- Stop.reconcile_request(db,session)
    announced : Unit <- Stop.announce_ended(db,id,force)
    climbed : Unit <- UrgentClimb.climb(db)
    runtime_stopped : Unit <- ContextRuntime.runtime_stop_owner(db,session)
    result : String <- IO.try(String,DB.Sql.query(db,Stop.result_sql(session)))
    IO.write(result)

law stop_acceptance_does_not_wait_for_completion:
  for +db: String
  for +session: String
  for +id: String
  for +reason: String
  for +force: Bool
  {Stop.run(db,session,id,reason,force) == accepted_stop(db,session,id,reason,force) : IO(Unit)}

def stop_acceptance_does_not_wait_for_completion(db,session,id,reason,force):
  {==}

# Reconciliation reads the attempt and directory from the durable stop row.
# Call arguments may describe a prior owner after retained recovery.
def reconcile_recorded_stop(+db: String, +session: String, +attempt: String, directory: String) -> IO(Unit):
  Stop.reconcile_request(db,session)

law stop_reconcile_uses_the_recorded_attempt_and_directory:
  for +db: String
  for +session: String
  for +attempt: String
  for +directory: String
  {Stop.reconcile(db,session,attempt,directory) == reconcile_recorded_stop(db,session,attempt,directory) : IO(Unit)}

def stop_reconcile_uses_the_recorded_attempt_and_directory(db,session,attempt,directory):
  {==}

# The answer reads the stored operation and distinguishes an idle stop from a
# requested native signal. SQLite rendering is exercised by the idle fixture.
law stop_result_reads_recorded_execution_status:
  for +session: String
  {Stop.result_sql(session) == "SELECT json_object('session',session,'stopId',id,'reason',reason,'status',outcome,'attempt',nullif(attempt,''),'requestedSignal',CASE WHEN attempt='' THEN NULL ELSE signal END,'submittedSignal',nullif(applied_signal,0),'controlError',nullif(control_error,''),'nativeStatus',nullif(native_status,''),'reportId',nullif(report_id,''),'stoppedInputs',(SELECT count(*) FROM messages WHERE recipient=session_stops.session AND NOT EXISTS(SELECT 1 FROM message_reads owed_read WHERE owed_read.message=messages.id AND owed_read.recipient=messages.recipient) AND kind IN ('task','guidance','recovery')),'pendingReports',(SELECT count(*) FROM messages WHERE recipient=session_stops.session AND NOT EXISTS(SELECT 1 FROM message_reads owed_read WHERE owed_read.message=messages.id AND owed_read.recipient=messages.recipient) AND kind IN ('report','question'))) FROM session_stops WHERE session=" ++ C.q(session) ++ ";" : String}

def stop_result_reads_recorded_execution_status(session):
  {==}


law stopped_completion_reports_to_the_recorded_upstream_recipient:
  for +session: String
  for +attempt: String
  for +status: String
  for +event: String
  for +error: String
  for +log: String
  {Stop.exited_sql(session,attempt,status,event,error,log) == (
  "BEGIN IMMEDIATE;UPDATE executions SET phase='exited',status=" ++ C.q(status) ++ " WHERE session=" ++ C.q(session) ++ " AND id=" ++ C.q(attempt) ++ ";"
  ++ "UPDATE session_stops SET outcome='stopped',native_status=" ++ C.q(status) ++ " WHERE session=" ++ C.q(session) ++ " AND attempt=" ++ C.q(attempt) ++ ";"
  ++ "INSERT INTO messages(id,sender,recipient,kind,body) SELECT st.report_id,s.id," ++ C.report_recipient("s.id") ++ ",'report',json_object('type','session-stopped','session',s.id,'stopId',st.id,'reason',st.reason,'attempt',st.attempt,'requestedSignal',st.signal,'nativeStatus',st.native_status,'nativeEvent',CASE WHEN " ++ C.q(event) ++ "='' THEN NULL WHEN json_valid(" ++ C.q(event) ++ ") THEN json(" ++ C.q(event) ++ ") ELSE " ++ C.q(event) ++ " END,'observationError',nullif(" ++ C.q(error) ++ ",''),'output'," ++ C.q(log) ++ ",'workspace',s.workspace,'branch',s.branch,'native',s.native) FROM session_stops st JOIN sessions s ON s.id=st.session WHERE st.session=" ++ C.q(session) ++ " AND st.attempt=" ++ C.q(attempt) ++ " AND st.report_id<>'' AND " ++ C.report_recipient("s.id") ++ " IS NOT NULL" ++ C.message_upsert() ++ "COMMIT;") : String}

def stopped_completion_reports_to_the_recorded_upstream_recipient(session,attempt,status,event,error,log):
  {==}

law admitted_stop_clears_only_its_own_claim:
  for +session: String
  for +id: String
  for +reason: String
  {Stop.stop_claim_sql(session,id,reason) == "DELETE FROM wake_claims WHERE session=" ++ C.q(session) ++ " AND EXISTS(SELECT 1 FROM session_stops WHERE session=" ++ C.q(session) ++ " AND id=" ++ C.q(id) ++ " AND reason=" ++ C.q(reason) ++ ");" : String}

def admitted_stop_clears_only_its_own_claim(session,id,reason):
  {==}
