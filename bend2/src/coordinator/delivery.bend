import Base
import ../coordinator/commands.bend as C
import ../host/sqlite.bend as DB
import ../host/text.bend as Text
import ../host/process.bend as Child
import ../host/session-lock.bend as Lock
import ../git/process.bend as Process
import ../git/text.bend as Tx
import ../git/types.bend as T
import ../harness/codex-player.bend as Codex
import ../json/canonical.bend as J
import ../context/request.bend as Req

# The historical .root.log pathname remains the delivery log for existing databases.
# The endpoint is an argv JSON array. The committed message ID is its last argument.
def endpoint_sql(id: String, condition: String) -> String:
  "SELECT coalesce((SELECT (SELECT group_concat(length(CAST(value AS BLOB)) || ':' || value,'') FROM json_each(s.endpoint)) FROM messages m JOIN sessions s ON s.id=m.recipient WHERE m.id=" ++ C.q(id) ++ " AND m.receipt IS NULL AND CASE WHEN json_valid(s.endpoint) THEN json_type(s.endpoint)='array' ELSE 0 END AND " ++ condition ++ "),'');"

def native_receiver_sql() -> String:
  "CASE WHEN json_valid(s.endpoint) THEN s.harness IN ('codex','omp','muse','claude-code') AND json_extract(s.endpoint,'$[#-7]')='receive' AND json_extract(s.endpoint,'$[#-6]')=s.id ELSE 0 END"

def result(saved: String, log: String, run: T.RunRes) -> Result<&1,&1,U32 & String,String>:
  match run:
    case T.RRun{T.SExit{0},out}: Done{saved}
    case T.RRun{T.SExit{code},out}: Fail{(1,"Message committed; session delivery failed (exit " ++ U32.show(code) ++ "): " ++ out ++ "\nRead " ++ log ++ " and retry delivery from the pending inbox.")}
    case T.RRun{T.SSignal{signal},out}: Fail{(1,"Message committed; session delivery failed (signal " ++ U32.show(signal) ++ "): " ++ out ++ "\nRead " ++ log ++ " and retry delivery from the pending inbox.")}
    case T.RSpawn{detail}: Fail{(1,"Message committed; session delivery failed: " ++ detail ++ ". Read " ++ log ++ " and retry delivery from the pending inbox.")}

# A delivery whose log record cannot be written is reported as one that needs
# inspection: the endpoint ran, and the delivery record does not exist.
def logged(saved: String, log: String, output: String, written: Result<&1,&1,U32 & String,Unit>) -> Result<&1,&1,U32 & String,String>:
  match written:
    case Fail{(code,text)}:
      match result(saved,log,Tx.run_res(Done{output})):
        case Done{value}: Fail{(1,"Endpoint admitted the message; delivery log " ++ log ++ " write failed: " ++ U32.show(code) ++ ": " ++ text ++ ". Recipient handling remains unconfirmed.")}
        case Fail{(run_code,run_text)}: Fail{(run_code,run_text ++ " Delivery log " ++ log ++ " write failed: " ++ U32.show(code) ++ ": " ++ text)}
    case Done{unit}: result(saved,log,Tx.run_res(Done{output}))

def failed_record(log: String, +code: U32, +detail: String, written: Result<&1,&1,U32 & String,Unit>) -> Result<&1,&1,U32 & String,String>:
  match written:
    case Done{unit}: Fail{(code,"Message committed; session delivery failed: " ++ U32.show(code) ++ ": " ++ detail ++ ". Read " ++ log ++ " and retry delivery from the pending inbox.")}
    case Fail{(log_code,log_error)}: Fail{(code,"Message committed; session delivery failed: " ++ U32.show(code) ++ ": " ++ detail ++ ". Delivery log " ++ log ++ " could not be written: " ++ U32.show(log_code) ++ ": " ++ log_error)}

def completed(db: String, saved: String, run: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  completed_at(db ++ ".root.log",saved,run)

def completed_at(+log: String, saved: String, run: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match run:
    case Fail{(+code,+detail)}: do IO<Result<&1,&1,U32 & String,String>>:
      written : Result<&1,&1,U32 & String,Unit> <- Text.Text.append(log,"delivery error " ++ U32.show(code) ++ ": " ++ detail ++ "\n")
      IO.pure(Result<&1,&1,U32 & String,String>,failed_record(log,code,detail,written))
    case Done{+output}: do IO<Result<&1,&1,U32 & String,String>>:
      written : Result<&1,&1,U32 & String,Unit> <- Text.Text.append(log,output ++ "\n")
      IO.pure(Result<&1,&1,U32 & String,String>,logged(saved,log,output,written))

# The selected endpoint and its completed host result belong to this one
# retained attempt. Classification and recipient acknowledgement remain separate.
def route_start_sql(+id: String, +argv: String, canonical: Bool) -> String:
  "INSERT INTO turn_notification_attempts(report_id,recipient,stage,code,cause,route) SELECT m.id,m.recipient,'endpoint-started',2,'Awaiting the selected endpoint result.'," ++ C.q(argv) ++ " FROM messages m WHERE m.id=" ++ C.q(id) ++ " AND m.kind='report'" ++ Bool.pick(String,canonical," AND m.receipt IS NULL","") ++ " AND NOT EXISTS(SELECT 1 FROM turn_notification_attempts a WHERE a.report_id=m.id AND a.route<>'');SELECT CASE WHEN changes()=1 THEN CAST(last_insert_rowid() AS TEXT) ELSE '' END;"

def host_result(run: Result<&1,&1,U32 & String,String>) -> String:
  match run:
    case Fail{(code,detail)}: "host-result-unknown-after-invocation: " ++ U32.show(code) ++ ": " ++ detail
    case Done{output}:
      match Tx.run_res(Done{output}):
        case T.RRun{T.SExit{0},text}: "returned"
        case T.RRun{T.SExit{code},text}: "endpoint-returned:exit " ++ U32.show(code)
        case T.RRun{T.SSignal{signal},text}: "endpoint-returned:signal " ++ U32.show(signal)
        case T.RSpawn{detail}: "host-result-unclassified: " ++ detail

def route_finished_sql(+attempt: String, +log: String, +host: String, started: Bool, result: Result<&1,&1,U32 & String,String>) -> String:
  match result:
    case Done{output}: "UPDATE turn_notification_attempts SET stage='endpoint-returned',code=0,cause='The endpoint returned successfully. Recipient handling remains unconfirmed until its receipt is recorded.',log=" ++ C.q(log) ++ ",host_result=" ++ C.q(host) ++ " WHERE id=" ++ attempt ++ " AND stage='endpoint-started';SELECT changes();"
    case Fail{(code,cause)}: "UPDATE turn_notification_attempts SET stage=" ++ C.q(Bool.pick(String,started,"endpoint-started","endpoint-refused")) ++ ",code=" ++ U32.show(code) ++ ",cause=" ++ C.q(cause) ++ ",log=" ++ C.q(log) ++ ",host_result=" ++ C.q(host) ++ " WHERE id=" ++ attempt ++ " AND stage='endpoint-started';SELECT changes();"

def route_record_failure(result: Result<&1,&1,U32 & String,String>, code: U32, cause: String) -> Result<&1,&1,U32 & String,String>:
  match result:
    case Fail{(original_code,original_cause)}: Fail{(original_code,original_cause ++ " Additional delivery operation failed: " ++ U32.show(code) ++ ": " ++ cause)}
    case Done{saved}: Fail{(code,"Recipient handling remains unconfirmed. " ++ cause)}

def failure_context(error: U32 & String, context: String) -> Result<&1,&1,U32 & String,String>:
  (code,cause)=error
  Fail{(code,cause ++ " " ++ context)}

def route_finished(+db: String, +attempt: String, +log: String, +host: String, started: Bool, +result: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match String.is_empty(attempt):
    case True{}: IO.pure(Result<&1,&1,U32 & String,String>,result)
    case False{}: do IO<Result<&1,&1,U32 & String,String>>:
      recorded : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,route_finished_sql(attempt,log,host,started,result))
      match recorded:
        case Fail{(code,cause)}: IO.pure(Result<&1,&1,U32 & String,String>,route_record_failure(result,code,cause ++ " Selected endpoint disposition: " ++ host ++ ". Retained log: " ++ log))
        case Done{row}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(row,"1\n"),IO.pure(Result<&1,&1,U32 & String,String>,result),IO.pure(Result<&1,&1,U32 & String,String>,route_record_failure(result,1,"The selected notification attempt changed before settlement. Selected endpoint disposition: " ++ host ++ ". Retained log: " ++ log)))

def launch_host(+db: String, saved: String, selected: String, +attempt: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    +log : String <- IO.pure(String,Bool.pick(String,String.is_empty(attempt),db ++ ".root.log",db ++ ".notification-" ++ attempt ++ ".log"))
    +run : Result<&1,&1,U32 & String,String> <- Process.Process.run(selected,".")
    +host : String <- IO.pure(String,host_result(run))
    result : Result<&1,&1,U32 & String,String> <- completed_at(log,saved,run)
    route_finished(db,attempt,log,host,True{},result)

def launch(+db: String, +id: String, +saved: String, argv: String, canonical: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    +selected : String <- IO.pure(String,argv ++ Tx.enc_argv(Con{id,Nil{}}))
    started : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,route_start_sql(id,selected,canonical))
    match started:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
      case Done{row}:
        +attempt : String <- IO.pure(String,Tx.trim_nl(row))
        match String.is_empty(attempt):
          case False{}: launch_host(db,saved,selected,attempt)
          case True{}: do IO<Result<&1,&1,U32 & String,String>>:
            disposition : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT CASE WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ " AND kind='report' AND receipt IS NOT NULL) THEN 'handled' WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ " AND kind='report') THEN 'pending-report' ELSE 'other-message' END;")
            match disposition:
              case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
              case Done{state}:
                match Tx.trim_nl(state):
                  case "handled": IO.pure(Result<&1,&1,U32 & String,String>,Done{saved})
                  case "pending-report": IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,"Report " ++ id ++ " has a retained host attempt and no recipient receipt. Inspect the selected attempt before any further endpoint admission.")})
                  case other: launch_host(db,saved,selected,attempt)

# A stopped recipient retains its original message and receipt. Its parent gets
# one ordinary report naming the retained input and work.
def stopped_kind_sql(id: String, condition: String) -> String:
  "SELECT coalesce((SELECT m.kind FROM messages m JOIN session_stops st ON st.session=m.recipient WHERE m.id=" ++ C.q(id) ++ " AND m.receipt IS NULL AND " ++ condition ++ "),'');"

def sealed_handoff_sql(+id: String) -> String:
  "EXISTS(SELECT 1 FROM messages m JOIN session_stops st ON st.session=m.recipient JOIN session_stop_routes sr ON sr.session=st.session AND sr.stop_id=st.id WHERE m.id=" ++ C.q(id) ++ " AND sr.upstream IS NOT NULL)"

def handoff_sql(+id: String) -> String:
  "BEGIN IMMEDIATE;INSERT INTO messages(id,sender,recipient,kind,body) SELECT 'stopped-input:' || lower(hex(m.id)),s.id,sr.upstream,'report',json_object('type','stopped-recipient-input','recipient',s.id,'upstream',sr.upstream,'stopId',st.id,'originalMessage',m.id,'originalSender',m.sender,'originalKind',m.kind,'originalBody',m.body,'retainedWorkSession',m.sender,'disposition','The original message and work remain available. The stopped recipient has not accepted or reviewed this input.') FROM messages m JOIN sessions s ON s.id=m.recipient JOIN session_stops st ON st.session=s.id JOIN session_stop_routes sr ON sr.session=st.session AND sr.stop_id=st.id WHERE m.id=" ++ C.q(id) ++ " AND m.receipt IS NULL AND sr.upstream IS NOT NULL" ++ C.message_upsert()
  ++ "SELECT coalesce((SELECT n.id FROM messages n JOIN messages m ON m.id=" ++ C.q(id) ++ " JOIN session_stops st ON st.session=m.recipient JOIN session_stop_routes sr ON sr.session=st.session AND sr.stop_id=st.id WHERE n.id='stopped-input:' || lower(hex(m.id)) AND n.sender=m.recipient AND n.kind='report' AND n.recipient=sr.upstream AND json_extract(n.body,'$.type')='stopped-recipient-input' AND json_extract(n.body,'$.recipient')=m.recipient AND json_extract(n.body,'$.upstream')=sr.upstream AND json_extract(n.body,'$.originalMessage')=m.id AND json_extract(n.body,'$.originalSender')=m.sender AND json_extract(n.body,'$.originalKind')=m.kind AND json_extract(n.body,'$.originalBody')=m.body AND json_extract(n.body,'$.retainedWorkSession')=m.sender AND json_extract(n.body,'$.stopId')=st.id AND (n.receipt IS NOT NULL OR EXISTS(SELECT 1 FROM sessions p WHERE p.id=n.recipient AND NOT EXISTS(SELECT 1 FROM session_stops WHERE session=p.id) AND (CASE WHEN json_valid(p.endpoint) THEN json_type(p.endpoint)='array' AND json_array_length(p.endpoint)>0 ELSE 0 END OR p.harness='codex')))),'');COMMIT;"

def blocked_chain_sql(+id: String) -> String:
  "WITH RECURSIVE chain(session,stop_id,upstream) AS (SELECT m.recipient,st.id,sr.upstream FROM messages m JOIN sessions s ON s.id=m.recipient JOIN session_stops st ON st.session=s.id LEFT JOIN session_stop_routes sr ON sr.session=st.session AND sr.stop_id=st.id WHERE m.id=" ++ C.q(id) ++ " UNION SELECT s.id,st.id,sr.upstream FROM chain c JOIN sessions s ON s.id=c.upstream JOIN session_stops st ON st.session=s.id LEFT JOIN session_stop_routes sr ON sr.session=st.session AND sr.stop_id=st.id) SELECT json_object('originalMessage'," ++ C.q(id) ++ ",'blockedStops',coalesce((SELECT json_group_array(json_object('session',session,'stopId',stop_id,'upstream',upstream)) FROM chain),'[]'),'accountableOperator',(SELECT id FROM sessions WHERE id='operator' AND parent IS NULL AND " ++ C.assigned_role("sessions.id") ++ "='operator')) ;"

def handoff_conflict_sql(+id: String) -> String:
  "SELECT CASE WHEN EXISTS(SELECT 1 FROM messages n WHERE n.id='stopped-input:' || lower(hex(" ++ C.q(id) ++ "))) AND NOT EXISTS(SELECT 1 FROM messages m JOIN messages n ON n.id='stopped-input:' || lower(hex(m.id)) JOIN session_stops st ON st.session=m.recipient JOIN session_stop_routes sr ON sr.session=st.session AND sr.stop_id=st.id WHERE m.id=" ++ C.q(id) ++ " AND n.sender=m.recipient AND n.kind='report' AND n.recipient=sr.upstream AND json_extract(n.body,'$.type')='stopped-recipient-input' AND json_extract(n.body,'$.recipient')=m.recipient AND json_extract(n.body,'$.upstream')=sr.upstream AND json_extract(n.body,'$.originalMessage')=m.id AND json_extract(n.body,'$.originalSender')=m.sender AND json_extract(n.body,'$.originalKind')=m.kind AND json_extract(n.body,'$.originalBody')=m.body AND json_extract(n.body,'$.retainedWorkSession')=m.sender AND json_extract(n.body,'$.stopId')=st.id) THEN 1 ELSE 0 END;"

def historical_handoff_sql(+id: String) -> String:
  "SELECT CASE WHEN EXISTS(SELECT 1 FROM messages m JOIN session_stops st ON st.session=m.recipient JOIN messages stop_report ON stop_report.id=st.report_id JOIN messages n ON n.id='stopped-input:' || lower(hex(m.id)) WHERE m.id=" ++ C.q(id) ++ " AND m.receipt IS NULL AND n.receipt IS NOT NULL AND n.sender=m.recipient AND n.kind='report' AND NOT EXISTS(SELECT 1 FROM session_stop_routes sr WHERE sr.session=st.session AND sr.stop_id=st.id) AND stop_report.sender=m.recipient AND stop_report.kind='report' AND stop_report.recipient=n.recipient AND json_extract(stop_report.body,'$.type')='session-stopped' AND json_extract(stop_report.body,'$.stopId')=st.id AND (json_extract(n.body,'$.upstream') IS NULL OR n.recipient=json_extract(n.body,'$.upstream')) AND json_extract(n.body,'$.type')='stopped-recipient-input' AND json_extract(n.body,'$.recipient')=m.recipient AND json_extract(n.body,'$.originalMessage')=m.id AND json_extract(n.body,'$.originalSender')=m.sender AND json_extract(n.body,'$.originalKind')=m.kind AND json_extract(n.body,'$.originalBody')=m.body AND json_extract(n.body,'$.retainedWorkSession')=m.sender AND json_extract(n.body,'$.stopId')=st.id) THEN 1 ELSE 0 END;"

def handoff_refused(db: String, id: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    conflict : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,handoff_conflict_sql(id))
    match conflict:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
      case Done{conflict_row}: do IO<Result<&1,&1,U32 & String,String>>:
        chain : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,blocked_chain_sql(id))
        match chain:
          case Fail{(code,cause)}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(code,"Stopped-parent route for " ++ id ++ " could not be read: " ++ cause)})
          case Done{+details}: do IO<Result<&1,&1,U32 & String,String>>:
            +cause : String <- IO.pure(String,Bool.pick(String,String.eq(conflict_row,"1\n"),"Stopped handoff ID conflicts with the original report " ++ id ++ ". Retained obligations and accountable operator: " ++ Tx.trim_nl(details),"Stopped-parent notification is blocked. Retained obligations and accountable operator: " ++ Tx.trim_nl(details)))
            IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,cause)})

def handoff_selected(db: String, id: String, notification: String, next: String -> IO(Result<&1,&1,U32 & String,String>), empty: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  match empty:
    case False{}: next(notification)
    case True{}: do IO<Result<&1,&1,U32 & String,String>>:
      historical : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,historical_handoff_sql(id))
      match historical:
        case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
        case Done{row}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(row,"1\n"),IO.pure(Result<&1,&1,U32 & String,String>,Done{id}),handoff_refused(db,id))

def handoff(db: String, +id: String, next: String -> IO(Result<&1,&1,U32 & String,String>)) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    selected : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,handoff_sql(id))
    match selected:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
      case Done{row}: do IO<Result<&1,&1,U32 & String,String>>:
        +notification : String <- IO.pure(String,Tx.trim_nl(row))
        handoff_selected(db,id,notification,next,String.is_empty(notification))

def stopped_delivery(db: String, id: String, next: String -> IO(Result<&1,&1,U32 & String,String>), retained: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  match retained:
    case True{}: handoff(db,id,next)
    case False{}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,"Session is terminally stopped; the retained input will not execute. Inspect its session and inbox.")})

def endpointless_harness_sql(id: String, condition: String) -> String:
  "SELECT coalesce((SELECT s.harness FROM messages m JOIN sessions s ON s.id=m.recipient WHERE m.id=" ++ C.q(id) ++ " AND m.receipt IS NULL AND " ++ condition ++ "),'');"

def endpointless_native_sql(id: String, condition: String) -> String:
  "SELECT coalesce((SELECT s.native FROM messages m JOIN sessions s ON s.id=m.recipient WHERE m.id=" ++ C.q(id) ++ " AND m.receipt IS NULL AND " ++ condition ++ "),'');"

def endpointless_recipient_sql(id: String, condition: String) -> String:
  "SELECT coalesce((SELECT m.recipient FROM messages m WHERE m.id=" ++ C.q(id) ++ " AND m.receipt IS NULL AND " ++ condition ++ "),'');"

# One notification names the recipient's whole durable inbox. Recipient-owned
# acknowledgement clears its marker so a later admission can notify again.
def queue_retry_sql(recipient: String, id: String, retry: Bool) -> String:
  match retry:
    case False{}: ""
    case True{}: "DELETE FROM codex_inbox_wakes WHERE session=" ++ C.q(recipient) ++ " AND substr(token,1,instr(token,':')-1)=lower(hex(" ++ C.q(id) ++ ")) AND EXISTS(SELECT 1 FROM turn_notification_attempts a WHERE a.report_id=" ++ C.q(id) ++ " AND a.route='codex-inbox:' || codex_inbox_wakes.session || ':' || codex_inbox_wakes.native || ':' || codex_inbox_wakes.token AND a.stage='endpoint-refused' AND coalesce(a.host_result,'')='codex-inbox-prestart') AND NOT EXISTS(SELECT 1 FROM turn_notification_attempts a WHERE a.report_id=" ++ C.q(id) ++ " AND a.route='codex-inbox:' || codex_inbox_wakes.session || ':' || codex_inbox_wakes.native || ':' || codex_inbox_wakes.token AND NOT (a.stage='endpoint-refused' AND coalesce(a.host_result,'')='codex-inbox-prestart'));"

def queue_claim_sql(+id: String, +condition: String, +recipient: String, +native: String, retry: Bool) -> String:
  "BEGIN IMMEDIATE;"
  ++ "CREATE TABLE IF NOT EXISTS codex_inbox_wakes(session TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id),native TEXT NOT NULL,token TEXT NOT NULL,cause TEXT NOT NULL DEFAULT '');"
  ++ "DROP TRIGGER IF EXISTS codex_inbox_wake_receipt;"
  ++ "CREATE TRIGGER codex_inbox_wake_receipt AFTER UPDATE OF receipt ON messages WHEN OLD.receipt IS NULL AND NEW.receipt IS NOT NULL BEGIN DELETE FROM codex_inbox_wakes WHERE session=NEW.recipient AND NOT EXISTS(SELECT 1 FROM messages WHERE recipient=NEW.recipient AND receipt IS NULL AND " ++ C.owed_input_sql("messages") ++ ");END;"
  ++ queue_retry_sql(recipient,id,retry)
  ++ "INSERT INTO codex_inbox_wakes(session,native,token) SELECT s.id,s.native,lower(hex(" ++ C.q(id) ++ ")) || ':' || lower(hex(randomblob(16))) FROM sessions s WHERE s.id=" ++ C.q(recipient) ++ " AND s.harness='codex' AND s.native=" ++ C.q(native) ++ " AND NOT " ++ C.stopped_session_sql("s.id") ++ " AND EXISTS(SELECT 1 FROM messages m WHERE m.id=" ++ C.q(id) ++ " AND m.recipient=s.id AND m.receipt IS NULL AND " ++ condition ++ ") ON CONFLICT(session) DO NOTHING;"
  ++ "SELECT CASE WHEN changes()=1 THEN (SELECT token FROM codex_inbox_wakes WHERE session=" ++ C.q(recipient) ++ ") ELSE '' END;COMMIT;"

def queue_pointer(db: String, id: String, recipient: String, pending: String) -> String:
  "Baton input is pending.\n{\"database\":" ++ J.string_literal(db) ++ ",\"message\":" ++ J.string_literal(id) ++ ",\"recipient\":" ++ J.string_literal(recipient) ++ ",\"pendingCount\":" ++ pending ++ "}\nUse baton inbox for all owed input. Baton resolves your database and session from the agent context. Read complete bodies together with baton read MESSAGE_ID... . Send independent messages together with baton send TARGET --kind KIND --text TEXT and TARGET --kind KIND --file PATH; each clause may supply --id ID. Use baton help ACTION for usage. Handle the work and record handled input with baton acknowledge MESSAGE_ID... --receipt TEXT; each ID receives a separate acknowledgement. Read your inbox again before ending the turn. Admission records queued input; receipts record handling. Explicit stops remain effective."

def queue_waited(output: String, result: Result<&1,&1,U32 & String,String>) -> Result<&1,&1,U32 & String,String>:
  match result:
    case Fail{error}: Fail{error}
    case Done{status}: Done{status ++ "\n" ++ output}

@unsafe
def queue_read_result(line: Result<&1,&1,U32 & String,Maybe<String>>, +handle: U32, output: String) -> IO(Result<&1,&1,U32 & String,String>):
  match line:
    case Fail{error}: do IO<Result<&1,&1,U32 & String,String>>:
      waited : Result<&1,&1,U32 & String,String> <- Child.ProcessChild.wait(handle)
      match waited:
        case Fail{(code,cause)}: IO.pure(Result<&1,&1,U32 & String,String>,route_record_failure(Fail{error},code,"Native queue wait failed after stdout read failed: " ++ cause ++ ". Available stdout: " ++ output))
        case Done{status}: IO.pure(Result<&1,&1,U32 & String,String>,failure_context(error,"Native queue wait returned " ++ status ++ ". Available stdout: " ++ output))
    case Done{None{}}: do IO<Result<&1,&1,U32 & String,String>>:
      waited : Result<&1,&1,U32 & String,String> <- Child.ProcessChild.wait(handle)
      IO.pure(Result<&1,&1,U32 & String,String>,queue_waited(output,waited))
    case Done{Some{text}}: do IO<Result<&1,&1,U32 & String,String>>:
      next : Result<&1,&1,U32 & String,Maybe<String>> <- Child.ProcessChild.read_line(handle)
      queue_read_result(next,handle,output ++ text ++ "\n")

def queue_closed(+handle: U32, closed: Result<&1,&1,U32 & String,Unit>) -> IO(Result<&1,&1,U32 & String,String>):
  match closed:
    case Fail{error}: do IO<Result<&1,&1,U32 & String,String>>:
      waited : Result<&1,&1,U32 & String,String> <- Child.ProcessChild.wait(handle)
      match waited:
        case Fail{(code,cause)}: IO.pure(Result<&1,&1,U32 & String,String>,route_record_failure(Fail{error},code,"Native queue wait also failed: " ++ cause))
        case Done{status}: IO.pure(Result<&1,&1,U32 & String,String>,failure_context(error,"Native queue wait returned " ++ status))
    case Done{unit}: do IO<Result<&1,&1,U32 & String,String>>:
      line : Result<&1,&1,U32 & String,Maybe<String>> <- Child.ProcessChild.read_line(handle)
      queue_read_result(line,handle,"")

def queue_spawned(spawned: Result<&1,&1,U32 & String,U32>) -> IO(Result<&1,&1,U32 & String,String>):
  match spawned:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
    case Done{+handle}: do IO<Result<&1,&1,U32 & String,String>>:
      closed : Result<&1,&1,U32 & String,Unit> <- Child.ProcessChild.close_stdin(handle)
      queue_closed(handle,closed)

def queue_stderr(db: String, saved: String, output: String, error: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match error:
    case Fail{(code,detail)}: completed(db,saved,Fail{(code,output ++ "Queue stderr read failed: " ++ detail)})
    case Done{text}: completed(db,saved,Done{output ++ text})

def queue_captured(+db: String, saved: String, stderr: String, run: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match run:
    case Fail{error}: do IO<Result<&1,&1,U32 & String,String>>:
      retained : Result<&1,&1,U32 & String,String> <- Text.Text.read(stderr)
      match retained:
        case Fail{(code,cause)}: completed(db,saved,route_record_failure(Fail{error},code,"Queue stderr read also failed: " ++ cause))
        case Done{body}: completed(db,saved,failure_context(error,"Retained queue stderr: " ++ body))
    case Done{output}: do IO<Result<&1,&1,U32 & String,String>>:
      error : Result<&1,&1,U32 & String,String> <- Text.Text.read(stderr)
      queue_stderr(db,saved,output,error)

def queue_recorded(+db: String, recipient: String, token: String, result: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Done{output}: IO.pure(Result<&1,&1,U32 & String,String>,Done{output})
    case Fail{(+code,+cause)}: do IO<Result<&1,&1,U32 & String,String>>:
      recorded : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"UPDATE codex_inbox_wakes SET cause=" ++ C.q(cause) ++ " WHERE session=" ++ C.q(recipient) ++ " AND token=" ++ C.q(token) ++ ";SELECT changes();")
      match recorded:
        case Fail{(record_code,record_error)}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(code,cause ++ " Wake failure persistence failed: " ++ U32.show(record_code) ++ ": " ++ record_error)})
        case Done{row}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(code,Bool.pick(String,String.eq(row,"1\n"),cause,cause ++ " Wake failure marker did not match the selected token."))})

def queue_route_start_sql(+id: String, +recipient: String, +native: String, +token: String, +route: String) -> String:
  "INSERT INTO turn_notification_attempts(report_id,recipient,stage,code,cause,route) SELECT m.id,m.recipient,'endpoint-started',2,'Awaiting the selected public Codex admission.'," ++ C.q(route) ++ " FROM messages m JOIN codex_inbox_wakes w ON w.session=m.recipient AND w.native=" ++ C.q(native) ++ " AND w.token=" ++ C.q(token) ++ " AND w.cause='' WHERE m.id=" ++ C.q(id) ++ " AND m.recipient=" ++ C.q(recipient) ++ " AND m.receipt IS NULL;SELECT CASE WHEN changes()=1 THEN CAST(last_insert_rowid() AS TEXT) ELSE '' END;"

type QueueHost is Type:
  BeforeStart{result: Result<&1,&1,U32 & String,String>}
  AfterStart{result: Result<&1,&1,U32 & String,String>}

# Public lifecycle stderr and stdout are retained with the admission result.
# Explicit resume can retry a proven pre-start refusal for this report.
def queue_launch_inner(+db: String, id: String, saved: String, native: String, +recipient: String, +token: String) -> IO(QueueHost):
  do IO<QueueHost>:
    pending : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT count(*) FROM messages WHERE recipient=" ++ C.q(recipient) ++ " AND receipt IS NULL AND " ++ C.owed_input_sql("messages") ++ ";")
    match pending:
      case Fail{error}: do IO<QueueHost>:
        recorded : Result<&1,&1,U32 & String,String> <- queue_recorded(db,recipient,token,Fail{error})
        IO.pure(QueueHost,BeforeStart{recorded})
      case Done{row}: do IO<QueueHost>:
        pointer : String <- IO.pure(String,queue_pointer(db,id,recipient,Tx.trim_nl(row)))
        +stderr : String <- IO.pure(String,db ++ ".queue-" ++ token ++ ".stderr")
        executable : Result<&1,&1,U32 & String,String> <- Lock.SessionLock.executable()
        spawned : Result<&1,&1,U32 & String,U32> <- Codex.inbox_admission(executable,native,pointer,stderr)
        match spawned:
          case Fail{error}: do IO<QueueHost>:
            result : Result<&1,&1,U32 & String,String> <- queue_captured(db,saved,stderr,Fail{error})
            recorded : Result<&1,&1,U32 & String,String> <- queue_recorded(db,recipient,token,result)
            IO.pure(QueueHost,BeforeStart{recorded})
          case Done{handle}: do IO<QueueHost>:
            run : Result<&1,&1,U32 & String,String> <- queue_spawned(Done{handle})
            result : Result<&1,&1,U32 & String,String> <- queue_captured(db,saved,stderr,run)
            recorded : Result<&1,&1,U32 & String,String> <- queue_recorded(db,recipient,token,result)
            IO.pure(QueueHost,AfterStart{recorded})

def queue_launch(+db: String, id: String, saved: String, native: String, +recipient: String, +token: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    +route : String <- IO.pure(String,"codex-inbox:" ++ recipient ++ ":" ++ native ++ ":" ++ token)
    started : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,queue_route_start_sql(id,recipient,native,token,route))
    match started:
      case Fail{error}: queue_recorded(db,recipient,token,Fail{error})
      case Done{row}:
        match String.is_empty(Tx.trim_nl(row)):
          case True{}: queue_recorded(db,recipient,token,Fail{(2,"Codex report " ++ id ++ " has no selected notification attempt; no public admission was started.")})
          case False{}: do IO<Result<&1,&1,U32 & String,String>>:
            +attempt : String <- IO.pure(String,Tx.trim_nl(row))
            host : QueueHost <- queue_launch_inner(db,id,saved,native,recipient,token)
            match host:
              case BeforeStart{result}: do IO<Result<&1,&1,U32 & String,String>>:
                settled : Result<&1,&1,U32 & String,String> <- route_finished(db,attempt,db ++ ".queue-" ++ token ++ ".stderr","codex-inbox-prestart",False{},result)
                queue_recorded(db,recipient,token,settled)
              case AfterStart{result}: do IO<Result<&1,&1,U32 & String,String>>:
                settled : Result<&1,&1,U32 & String,String> <- route_finished(db,attempt,db ++ ".queue-" ++ token ++ ".stderr","codex-inbox-poststart",True{},result)
                queue_recorded(db,recipient,token,settled)

def queue_cause(decoded: Req.Scalar, raw_hex: String) -> IO(String):
  match decoded:
    case Req.ScalarText{value}: IO.pure(String,value)
    case other: IO.pure(String,"Stored Codex wake failure could not be decoded: " ++ Req.scalar_reason(other) ++ ". Retained hex: " ++ raw_hex)

def queue_coalesced_sql(+id: String, +recipient: String, +native: String) -> String:
  "SELECT CASE WHEN m.receipt IS NOT NULL THEN 'handled' WHEN w.token IS NULL THEN 'unclaimed' WHEN w.native<>" ++ C.q(native) ++ " THEN 'native-changed' WHEN w.cause='' AND EXISTS(SELECT 1 FROM turn_notification_attempts a WHERE a.recipient=m.recipient AND a.route='codex-inbox:' || w.session || ':' || w.native || ':' || w.token AND a.stage='endpoint-returned' AND a.code=0) THEN 'admitted' ELSE 'claimed' END,coalesce(hex(w.cause),''),coalesce(w.token,''),'end' FROM messages m LEFT JOIN codex_inbox_wakes w ON w.session=m.recipient WHERE m.id=" ++ C.q(id) ++ " AND m.recipient=" ++ C.q(recipient) ++ ";"

def queue_coalesced_fields(saved: String, +id: String, fields: List<String>) -> IO(Result<&1,&1,U32 & String,String>):
  match fields:
    case +status <> +cause_hex <> token <> marker <> Nil{}:
      match String.eq(marker,"end"):
        case False{}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,"Codex report " ++ id ++ " returned a malformed wake/receipt row.")})
        case True{}:
          match String.eq(status,"handled"):
            case True{}: IO.pure(Result<&1,&1,U32 & String,String>,Done{saved})
            case False{}:
              match String.eq(status,"native-changed"):
                case True{}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,"Codex report " ++ id ++ " retains wake claim " ++ token ++ " for its recorded native. Inspect the exact selected attempt and current session before any new admission.")})
                case False{}:
                  match String.eq(status,"admitted"):
                    case True{}: IO.pure(Result<&1,&1,U32 & String,String>,Done{saved})
                    case False{}:
                      match String.eq(status,"claimed"):
                        case False{}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,"Codex report " ++ id ++ " has no receipt or matching native wake claim after selection.")})
                        case True{}: do IO<Result<&1,&1,U32 & String,String>>:
                          cause : String <- queue_cause(Req.decode_scalar_utf8(Tx.hex_decode(cause_hex)),cause_hex)
                          IO.pure(Result<&1,&1,U32 & String,String>,Fail{(1,Bool.pick(String,String.is_empty(cause),"Codex report " ++ id ++ " has claim " ++ token ++ " without a confirmed public admission. Inspect the exact retained attempt before an explicit retry.",cause))})
    case other: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,"Codex report " ++ id ++ " returned no complete wake/receipt state." )})

def queue_selected(+db: String, id: String, saved: String, native: String, +recipient: String, token: String, coalesced: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  match coalesced:
    case False{}: queue_launch(db,id,saved,native,recipient,token)
    case True{}: do IO<Result<&1,&1,U32 & String,String>>:
      selected : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,queue_coalesced_sql(id,recipient,native))
      match selected:
        case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
        case Done{state}: queue_coalesced_fields(saved,id,Tx.split_tabs(Tx.trim_nl(state)))

def queue_claimed(+db: String, +id: String, condition: String, saved: String, +native: String, +recipient: String, retry: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    row : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,queue_claim_sql(id,condition,recipient,native,retry))
    match row:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
      case Done{value}: do IO<Result<&1,&1,U32 & String,String>>:
        +token : String = Tx.trim_nl(value)
        queue_selected(db,id,saved,native,recipient,token,String.is_empty(token))

def queue_native(db: String, id: String, condition: String, saved: String, native: String, recipient: String, retry: Bool, absent: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  match absent:
    case True{}: do IO<Result<&1,&1,U32 & String,String>>:
      handled : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT CASE WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ " AND receipt IS NOT NULL) THEN 1 ELSE 0 END;")
      match handled:
        case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
        case Done{row}:
          IO.pure(Result<&1,&1,U32 & String,String>,Bool.pick(Result<&1,&1,U32 & String,String>,String.eq(row,"1\n"),Done{saved},Fail{(2,"Message " ++ id ++ " is addressed to a Codex session that records no native session identity. Public Codex input requires that recorded identity. Connect an endpoint or record the session's native identity, then retry delivery from the pending inbox.")}))
    case False{}: queue_claimed(db,id,condition,saved,native,recipient,retry)

def codex_queue_mode(+db: String, +id: String, +condition: String, saved: String, retry: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    native_row : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,endpointless_native_sql(id,condition))
    match native_row:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
      case Done{native_value}: do IO<Result<&1,&1,U32 & String,String>>:
        +native : String <- IO.pure(String,Tx.trim_nl(native_value))
        recipient_row : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,endpointless_recipient_sql(id,condition))
        match recipient_row:
          case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
          case Done{recipient_value}: do IO<Result<&1,&1,U32 & String,String>>:
            recipient : String <- IO.pure(String,Tx.trim_nl(recipient_value))
            queue_native(db,id,condition,saved,native,recipient,retry,String.is_empty(native))

# Explicit resume can retry a proven pre-start refusal. The recipient receipt
# clears the session wake claim after all owed input is handled.
def codex_queue(db: String, id: String, condition: String, saved: String) -> IO(Result<&1,&1,U32 & String,String>):
  codex_queue_mode(db,id,condition,saved,True{})

def endpointless(+db: String, +id: String, +condition: String, +saved: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    harness_row : String <- IO.try(String,DB.Sql.query(db,endpointless_harness_sql(id,condition)))
    +harness : String <- IO.pure(String,Tx.trim_nl(harness_row))
    Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(harness,"codex"),
      codex_queue_mode(db,id,condition,saved,False{}),
      IO.pure(Result<&1,&1,U32 & String,String>,Done{saved}))

def normal_delivery(+db: String, +id: String, +condition: String, +saved: String, canonical: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    encoded : String <- IO.try(String,DB.Sql.query(db,endpoint_sql(id,condition)))
    +argv : String <- IO.pure(String,Tx.trim_nl(encoded))
    Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(argv),
      endpointless(db,id,condition,saved),launch(db,id,saved,argv,canonical))

def routed(+db: String, +id: String, condition: String, +saved: String, +kind: String, ordinary: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  match ordinary:
    case False{}: stopped_delivery(db,id,notification => normal_delivery(db,notification,"1",saved,String.eq(kind,"report")),Bool.or(String.eq(kind,"report"),String.eq(kind,"question")))
    case True{}: normal_delivery(db,id,condition,saved,False{})

# A terminal report uses the recipient's recorded delivery path. General
# messages use endpointless storage when that route is configured.
def turn_endpointless(+db: String, +id: String, +condition: String, +saved: String, retry: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    row : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,endpointless_harness_sql(id,condition))
    match row:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
      case Done{value}: do IO<Result<&1,&1,U32 & String,String>>:
        +harness : String <- IO.pure(String,Tx.trim_nl(value))
        Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(harness,"codex"),
          codex_queue_mode(db,id,condition,saved,retry),
          do IO<Result<&1,&1,U32 & String,String>>:
            handled : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT CASE WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ " AND receipt IS NOT NULL) THEN 1 ELSE 0 END;")
            match handled:
              case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
              case Done{state}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(state,"1\n"),
                IO.pure(Result<&1,&1,U32 & String,String>,Done{saved}),
                IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,"Turn report " ++ id ++ " is committed, but its coordinator has no active delivery endpoint. Inspect the retained report and recipient inbox.")})))

# A recipient can acknowledge a report between the first classification and
# endpoint selection. Recheck the exact report before naming an absent route.
def turn_report_no_endpoint(+db: String, +id: String, condition: String, +saved: String, retry: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    handled : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT CASE WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ " AND receipt IS NOT NULL) THEN 1 ELSE 0 END;")
    match handled:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
      case Done{row}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(row,"1\n"),
        IO.pure(Result<&1,&1,U32 & String,String>,Done{saved}),
        turn_endpointless(db,id,condition,saved,retry))

def normal_turn_report(+db: String, +id: String, +condition: String, +saved: String, retry: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    encoded : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,endpoint_sql(id,condition))
    match encoded:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
      case Done{value}: do IO<Result<&1,&1,U32 & String,String>>:
        +argv : String <- IO.pure(String,Tx.trim_nl(value))
        Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(argv),
          turn_report_no_endpoint(db,id,condition,saved,retry),launch(db,id,saved,argv,True{}))

def turn_report_pending(+db: String, +id: String, saved: String, retry: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    value : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,stopped_kind_sql(id,"1"))
    match value:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
      case Done{row}: do IO<Result<&1,&1,U32 & String,String>>:
        +kind : String <- IO.pure(String,Tx.trim_nl(row))
        Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(kind),
          normal_turn_report(db,id,"1",saved,retry),
          stopped_delivery(db,id,notification => normal_turn_report(db,notification,"1",saved,retry),Bool.or(String.eq(kind,"report"),String.eq(kind,"question"))))

def turn_report_handled_sql(+id: String) -> String:
  "SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM historical_turns h JOIN turns t ON t.id=h.report_id JOIN messages m ON m.id=t.id WHERE h.report_id=" ++ C.q(id) ++ " AND h.worker=t.worker AND h.event=t.event AND h.body=m.body AND h.recipient=m.recipient AND m.sender=t.worker AND m.kind='report') AND NOT EXISTS(SELECT 1 FROM turns t JOIN messages m ON m.id=t.id JOIN turn_boundaries b ON b.report_id=t.id WHERE t.id=" ++ C.q(id) ++ " AND t.worker=m.sender AND m.kind='report' AND m.recipient=coalesce(json_extract(b.snapshot,'$.recipient'),t.worker)) THEN -1 WHEN EXISTS(SELECT 1 FROM turn_boundaries b WHERE b.report_id=" ++ C.q(id) ++ " AND json_extract(b.snapshot,'$.routeStatus')='missing-recipient') THEN -2 WHEN EXISTS(SELECT 1 FROM messages m WHERE m.id=" ++ C.q(id) ++ " AND m.receipt IS NOT NULL) OR EXISTS(SELECT 1 FROM messages m JOIN messages n ON n.id='stopped-input:' || lower(hex(m.id)) JOIN session_stops st ON st.session=m.recipient JOIN session_stop_routes sr ON sr.session=st.session AND sr.stop_id=st.id WHERE m.id=" ++ C.q(id) ++ " AND n.receipt IS NOT NULL AND n.sender=m.recipient AND n.kind='report' AND n.recipient=sr.upstream AND json_extract(n.body,'$.type')='stopped-recipient-input' AND json_extract(n.body,'$.recipient')=m.recipient AND json_extract(n.body,'$.upstream')=sr.upstream AND json_extract(n.body,'$.originalMessage')=m.id AND json_extract(n.body,'$.originalSender')=m.sender AND json_extract(n.body,'$.originalKind')=m.kind AND json_extract(n.body,'$.originalBody')=m.body AND json_extract(n.body,'$.retainedWorkSession')=m.sender AND json_extract(n.body,'$.stopId')=st.id) THEN 1 ELSE 0 END;"

def notification_attempt_sql(+id: String, +stage: String, +code: U32, +cause: String) -> String:
  "INSERT INTO turn_notification_attempts(report_id,recipient,stage,code,cause) SELECT m.id,m.recipient," ++ C.q(stage) ++ "," ++ U32.show(code) ++ "," ++ C.q(cause) ++ " FROM messages m WHERE m.id=" ++ C.q(id) ++ " AND m.kind='report';SELECT changes();"

def recorded_notification(db: String, id: String, stage: String, result: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{(+code,+cause)}: do IO<Result<&1,&1,U32 & String,String>>:
      +refusal : String <- IO.pure(String,Bool.pick(String,Tx.starts_with(cause,"Stopped handoff ID conflicts"),"handoff-id-conflict",Bool.pick(String,Tx.starts_with(cause,"Stopped-parent notification is blocked."),"blocked-stopped-ancestor",stage ++ ":refused")))
      recorded : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,notification_attempt_sql(id,refusal,code,cause))
      match recorded:
        case Done{row}: IO.pure(Result<&1,&1,U32 & String,String>,Bool.pick(Result<&1,&1,U32 & String,String>,String.eq(row,"1\n"),Fail{(code,cause)},Fail{(code,cause ++ " Notification record did not retain an attempt." )}))
        case Fail{(record_code,record_error)}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(code,cause ++ " Notification record failed: " ++ U32.show(record_code) ++ ": " ++ record_error)})
    case Done{+saved}: do IO<Result<&1,&1,U32 & String,String>>:
      recorded : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,notification_attempt_sql(id,stage,0,"Recipient handling is recorded separately by its message receipt."))
      match recorded:
        case Done{row}: IO.pure(Result<&1,&1,U32 & String,String>,Bool.pick(Result<&1,&1,U32 & String,String>,String.eq(row,"1\n"),Done{saved},Fail{(1,"Report delivery returned, but its notification attempt was not retained.")}))
        case Fail{(record_code,record_error)}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(record_code,"Report delivery returned, but its notification record failed: " ++ record_error)})

def turn_report_mode(+db: String, +id: String, saved: String, retry: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    selected : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,turn_report_handled_sql(id))
    match selected:
      case Fail{error}: recorded_notification(db,id,"classification",Fail{error})
      case Done{row}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(row,"-1\n"),
        recorded_notification(db,id,"missing-boundary",Fail{(2,"Turn report " ++ id ++ " has no exact canonical or historical message and turn binding.")}),
        Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(row,"-2\n"),
          recorded_notification(db,id,"missing-recipient",Fail{(2,"Turn report " ++ id ++ " retains an actual boundary with no recorded coordinator or operator recipient.")}),
          do IO<Result<&1,&1,U32 & String,String>>:
            delivered : Result<&1,&1,U32 & String,String> <- Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(row,"1\n"),
              IO.pure(Result<&1,&1,U32 & String,String>,Done{saved}),turn_report_pending(db,id,saved,retry))
            recorded_notification(db,id,Bool.pick(String,String.eq(row,"1\n"),"recipient-handled","delivery-returned"),delivered)))

def deliver(+db: String, +id: String, +condition: String, saved: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    report : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT EXISTS(SELECT 1 FROM turns WHERE id=" ++ C.q(id) ++ ");")
    match report:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
      case Done{row}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(row,"1\n"),
        turn_report_mode(db,id,saved,False{}),
        do IO<Result<&1,&1,U32 & String,String>>:
          value : String <- IO.try(String,DB.Sql.query(db,stopped_kind_sql(id,condition)))
          +kind : String <- IO.pure(String,Tx.trim_nl(value))
          routed(db,id,condition,saved,kind,String.is_empty(kind)))

def turn_report(+db: String, +id: String, saved: String) -> IO(Result<&1,&1,U32 & String,String>):
  turn_report_mode(db,id,saved,False{})

def turn_report_replay(+db: String, +id: String, saved: String) -> IO(Result<&1,&1,U32 & String,String>):
  turn_report_mode(db,id,saved,True{})

def strict_notice(+db: String, +id: String, saved: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    row : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT CASE WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ " AND kind='report') THEN 1 ELSE 0 END;")
    match row:
      case Fail{error}: recorded_notification(db,id,"notice-classification",Fail{error})
      case Done{present}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(present,"1\n"),
        do IO<Result<&1,&1,U32 & String,String>>:
          handled : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT CASE WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ " AND kind='report' AND receipt IS NOT NULL) THEN 1 ELSE 0 END;")
          match handled:
            case Fail{error}: recorded_notification(db,id,"notice-receipt-read",Fail{error})
            case Done{state}: do IO<Result<&1,&1,U32 & String,String>>:
              outcome : Result<&1,&1,U32 & String,String> <- Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(state,"1\n"),IO.pure(Result<&1,&1,U32 & String,String>,Done{saved}),turn_report_pending(db,id,saved,False{}))
              recorded_notification(db,id,Bool.pick(String,String.eq(state,"1\n"),"recipient-handled","report-delivery-returned"),outcome),
        IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,"Report notice " ++ id ++ " was not committed.")}))

def optional_notice(+db: String, +id: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    row : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT CASE WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(id) ++ " AND kind='report') THEN 1 ELSE 0 END;")
    match row:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
      case Done{present}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(present,"1\n"),strict_notice(db,id,""),IO.pure(Result<&1,&1,U32 & String,String>,Done{""}))

def wake_result(result: Result<&1,&1,U32 & String,String>) -> Result<&1,&1,U32 & String,Unit>:
  match result:
    case Fail{error}: Fail{error}
    case Done{output}: Done{Unit{}}

# The first unacknowledged message for a session after the cursor, in the order
# the store accepted them. The wake reads this one message and nothing else.
def wake_sql(+session: String, cursor: String) -> String:
  "SELECT coalesce((SELECT id FROM messages WHERE recipient=" ++ C.q(session) ++ " AND receipt IS NULL AND " ++ C.owed_input_sql("messages") ++ " AND seq>CAST(" ++ C.q(cursor) ++ " AS INTEGER) AND NOT " ++ C.stopped_session_sql(C.q(session)) ++ " ORDER BY seq LIMIT 1),'');"

# The completed native owner has released its session lock before this read.
def wake_pending(+db: String, session: String, cursor: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    +id : String <- IO.try(String,DB.Sql.query(db,wake_sql(session,cursor)))
    delivered : Result<&1,&1,U32 & String,String> <- deliver(db,Tx.trim_nl(id),"1","")
    IO.pure(Result<&1,&1,U32 & String,Unit>,wake_result(delivered))
