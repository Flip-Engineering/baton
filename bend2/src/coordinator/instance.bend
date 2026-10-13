import Base
import ../coordinator/commands.bend as C
import ../coordinator/store.bend as Store
import ./receive.bend as Receive
import ../host/session-lock.bend as Lock
import ../host/sqlite.bend as DB
import ../host/instance.bend as Custody
import ../git/text.bend as Tx
import ../harness/codex-player.bend as Codex
import ./delivery.bend as Delivery
import ./wake.bend as Wake

# The fixed coordinator drives every session with actionable pending input as
# concurrent native tasks under the elected database owner. One serve process
# holds the physical coordinator role and one committed-change subscription per
# database; the subscription is opened before the first snapshot, so no
# committed input falls between the snapshot and the subscriber registration.
# The main loop blocks only on one shared event channel. Every native task
# reports TaskDone through its owned child action; one owner-notice waiter
# reports Committed, Gap or Closed. Every
# event replays the full pending snapshot, so
# a late commit starts while older tasks are still held, and older actionable
# IDs replay after any restart. The owner publishes the high-water; this loop
# only reads rows and never publishes.
type Event is Type:
  TaskDone{session: String, startedSeq: String, result: Result<&1,&1,U32 & String,Unit>}
  ReportDone{report_id: String, result: Result<&1,&1,U32 & String,Unit>}
  Committed{}
  Gap{cause: String}
  Closed{cause: String}

type Flight is Type:
  Flight{session: String, kind: String, relay: Chan(Result<&1,&1,U32 & String,Event>)}

type Blocked is Type:
  Blocked{session: String, cursor: String, report: String}

type ForkResult is Type:
  ForkResult{flying: List<Flight>, failures: List<String>, blocked: List<Blocked>}

# The fixed coordinator role tag: one constant 64-hex digest, independent of
# the database path, the query subject and the owner epoch. The lock file also
# names the physical device, file and birth tuple, so hard-link aliases of one
# database contend on the same role while UI subscriptions stay multi-client.
def coordinator_role_key() -> String:
  "676b676b676b676b676b676b676b676b676b676b676b676b676b676b676b676b"

# Sessions holding actionable pending input: unacknowledged messages on live
# sessions with a registered receiver endpoint, excluding terminally stopped
# sessions like the wake path. The harness travels with the session so every
# task keeps its native identity down to the route.
def endpoint_field_sql(+session: String, index: String) -> String:
  "SELECT COALESCE(CASE WHEN json_valid(endpoint) THEN json_extract(endpoint,'$[' || ("
  ++ "CASE WHEN json_extract(endpoint,'$[2]')='receive' THEN 0 ELSE "
  ++ "(SELECT key+1 FROM json_each(endpoint) WHERE value='--' AND json_extract(endpoint,'$[' || (key+3) || ']')='receive' LIMIT 1) END"
  ++ " + " ++ index ++ ") || ']') ELSE '' END,'') FROM sessions WHERE id=" ++ C.q(session) ++ ";"

def recorded_endpoint(+db: String, +session: String, index: String) -> IO(String):
  do IO<String>:
    saved : String <- IO.try(String, DB.Sql.query(db, endpoint_field_sql(session, index)))
    IO.pure(String, Tx.trim_nl(saved))

def managed_receiver_sql() -> String:
  "s.harness='codex' AND s.native<>'' AND CASE WHEN s.endpoint='' THEN 1 WHEN json_valid(s.endpoint) THEN json_type(s.endpoint)='array' AND (json_array_length(s.endpoint)=0 OR (json_extract(s.endpoint,'$[1]') LIKE '%/codex-inbox-wake.mjs' AND json_extract(s.endpoint,'$[#-5]')='--session' AND json_extract(s.endpoint,'$[#-2]')=s.id AND json_extract(s.endpoint,'$[#-1]')=s.native)) ELSE 0 END"

def native_receiver_sql() -> String:
  Delivery.native_receiver_sql()

def dirty_session_sql() -> String:
  "SELECT DISTINCT m.recipient || '|' || s.harness || '|' || CASE WHEN (" ++ native_receiver_sql() ++ ") OR (" ++ managed_receiver_sql() ++ ") THEN 'serve' ELSE 'refuse' END FROM messages m JOIN sessions s ON s.id=m.recipient WHERE m.receipt IS NULL AND " ++ C.owed_input_sql("m") ++ " AND m.recipient <> '' AND NOT " ++ C.stopped_session_sql("m.recipient") ++ " AND s.harness IN ('codex','omp','muse','claude-code') ORDER BY m.recipient;"

def split_triple_parts(parts: List<&2,String>, +line: String) -> (String & String) & String:
  match parts:
    case session <> harness <> route <> Nil{}: ((Tx.trim_nl(session), Tx.trim_nl(harness)), Tx.trim_nl(route))
    case other: ((Tx.trim_nl(line), ""), "refuse")

def split_triple(+line: String) -> (String & String) & String:
  split_triple_parts(String.split(line, Char.from_u32(124)), line)

# Generated receivers use Receive for Codex, OMP, Muse and Claude Code.
# Codex App sessions with an empty receiver or a configured managed helper
# subscribe to their recorded conversation.
# Other routes retain their recorded endpoint and report their required setup.
def parse_fit(fit: Bool, session: String, harness: String, serve: List<(String & String)>, refuse: List<(String & String)>) -> List<(String & String)> & List<(String & String)>:
  match fit:
    case True{}: (Con{(session, harness), serve}, refuse)
    case False{}: (serve, Con{(session, harness), refuse})

def parse_routed(split: List<(String & String)> & List<(String & String)>, session: String, harness: String, fit: Bool) -> List<(String & String)> & List<(String & String)>:
  match split:
    case (serve, refuse): parse_fit(fit, session, harness, serve, refuse)

def parse_cons(triple: (String & String) & String, split: List<(String & String)> & List<(String & String)>) -> List<(String & String)> & List<(String & String)>:
  match triple:
    case ((session, harness), route): parse_routed(split, session, harness, String.eq(route, "serve"))

def parse_split(lines: List<String>) -> List<(String & String)> & List<(String & String)>:
  match lines:
    case Nil{}: (Nil{}, Nil{})
    case line <> rest: parse_cons(split_triple(line), parse_split(rest))

def snapshot(+db: String) -> IO(List<(String & String)> & List<(String & String)>):
  do IO<List<(String & String)> & List<(String & String)>>:
    saved : String <- IO.try(String, DB.Sql.query(db, dirty_session_sql()))
    IO.pure(List<(String & String)> & List<(String & String)>, parse_split(Tx.split_lines(saved)))

def keep_or_drop(same: Bool, session: String, harness: String, tail: List<(String & String)>) -> List<(String & String)>:
  match same:
    case True{}: tail
    case False{}: Con{(session, harness), tail}

def without_session(pairs: List<(String & String)>, +id: String) -> List<(String & String)>:
  match pairs:
    case Nil{}: Nil{}
    case (+session, +harness) <> rest:
      tail = without_session(rest, id)
      keep_or_drop(String.eq(session, id), session, harness, tail)

# Linear strip: each known session is removed by threading the remainder, and
# the known set is returned alongside so no list is ever read twice.
def strip_cons(stripped: List<(String & String)> & List<String>, id: String) -> List<(String & String)> & List<String>:
  match stripped:
    case (fresh, kept): (fresh, Con{id, kept})

def strip_known(known: List<String>, pairs: List<(String & String)>) -> List<(String & String)> & List<String>:
  match known:
    case Nil{}: (pairs, Nil{})
    case +id <> rest: strip_cons(strip_known(rest, without_session(pairs, id)), id)

def strip_flight_cons(stripped: List<(String & String)> & List<Flight>, session: String, kind: String, relay: Chan(Result<&1,&1,U32 & String,Event>)) -> List<(String & String)> & List<Flight>:
  match stripped:
    case (fresh, kept): (fresh, Con{Flight{session,kind,relay},kept})

def strip_flight_known(known: List<Flight>, pairs: List<(String & String)>) -> List<(String & String)> & List<Flight>:
  match known:
    case Nil{}: (pairs, Nil{})
    case Flight{+session,+kind,relay} <> rest:
      match String.eq(kind,"report"):
        case True{}: strip_flight_cons(strip_flight_known(rest,pairs),session,kind,relay)
        case False{}: strip_flight_cons(strip_flight_known(rest,without_session(pairs,session)),session,kind,relay)

def take_flight_rest(found: Maybe<Chan(Result<&1,&1,U32 & String,Event>)> & List<Flight>, session: String, kind: String, relay: Chan(Result<&1,&1,U32 & String,Event>)) -> Maybe<Chan(Result<&1,&1,U32 & String,Event>)> & List<Flight>:
  match found:
    case (selected, kept): (selected, Con{Flight{session,kind,relay},kept})

def take_flight(flights: List<Flight>, +id: String, +kind: String) -> Maybe<Chan(Result<&1,&1,U32 & String,Event>)> & List<Flight>:
  match flights:
    case Nil{}: (None{},Nil{})
    case Flight{+session,+flight_kind,relay} <> rest:
      match Bool.and(String.eq(session,id),String.eq(flight_kind,kind)):
        case True{}: (Some{relay},rest)
        case False{}: take_flight_rest(take_flight(rest,id,kind),session,flight_kind,relay)

def serve_part(split: List<(String & String)> & List<(String & String)>) -> List<(String & String)>:
  match split:
    case (serve, refuse): serve

def refuse_part(split: List<(String & String)> & List<(String & String)>) -> List<(String & String)>:
  match split:
    case (serve, refuse): refuse

def sessions_of(pairs: List<(String & String)>) -> List<String>:
  match pairs:
    case Nil{}: Nil{}
    case (session, harness) <> rest: Con{session, sessions_of(rest)}

def keep_or_drop_id(same: Bool, session: String, tail: List<String>) -> List<String>:
  match same:
    case True{}: tail
    case False{}: Con{session, tail}

def without_id(sessions: List<String>, +id: String) -> List<String>:
  match sessions:
    case Nil{}: Nil{}
    case +session <> rest:
      tail = without_id(rest, id)
      keep_or_drop_id(String.eq(session, id), session, tail)

def blocked_keep(drop: Bool, +session: String, cursor: String, report: String, tail: List<Blocked>) -> List<Blocked>:
  match drop:
    case True{}: tail
    case False{}: Con{Blocked{session,cursor,report},tail}

def without_blocked(blocked: List<Blocked>, +id: String) -> List<Blocked>:
  match blocked:
    case Nil{}: Nil{}
    case Blocked{+session,cursor,report} <> rest:
      tail = without_blocked(rest,id)
      blocked_keep(String.eq(session,id),session,cursor,report,tail)

def strip_blocked_cons(stripped: List<(String & String)> & List<Blocked>, session: String, cursor: String, report: String) -> List<(String & String)> & List<Blocked>:
  match stripped:
    case (fresh,kept): (fresh,Con{Blocked{session,cursor,report},kept})

def strip_blocked_known(known: List<Blocked>, pairs: List<(String & String)>) -> List<(String & String)> & List<Blocked>:
  match known:
    case Nil{}: (pairs,Nil{})
    case Blocked{+session,cursor,report} <> rest:
      strip_blocked_cons(strip_blocked_known(rest,without_session(pairs,session)),session,cursor,report)

def member_or(hit: Bool, found: Bool) -> Bool:
  match hit:
    case True{}: True{}
    case False{}: found

def member(sessions: List<String>, +id: String) -> Bool:
  match sessions:
    case Nil{}: False{}
    case +session <> rest:
      +found = member(rest, id)
      member_or(String.eq(session, id), found)

def stripped_fresh(stripped: List<(String & String)> & List<String>) -> List<(String & String)>:
  match stripped:
    case (fresh, kept): fresh

def stripped_kept(stripped: List<(String & String)> & List<String>) -> List<String>:
  match stripped:
    case (fresh, kept): kept

# Each session task uses its recorded native receiver or managed App helper.
# The coordinator keeps that task in its in-flight set through turn settlement.
def managed_result(result: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match result:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{error})
    case Done{saved}: IO.pure(Result<&1,&1,U32 & String,Unit>,Done{Unit{}})

def serve_managed(+db: String, +session: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    row : String <- IO.try(String,DB.Sql.query(db,"SELECT native FROM sessions WHERE id=" ++ C.q(session) ++ ";"))
    executable : Result<&1,&1,U32 & String,String> <- Lock.SessionLock.executable()
    run : Result<&1,&1,U32 & String,String> <- Codex.inbox_follow(executable,db,session,Tx.trim_nl(row))
    logged : Result<&1,&1,U32 & String,String> <- Delivery.completed(db,"",run)
    managed_result(logged)

def serve_native(+db: String, +session: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    cmd : String <- recorded_endpoint(db, session, "4")
    model : String <- recorded_endpoint(db, session, "5")
    effort : String <- recorded_endpoint(db, session, "6")
    cwd : String <- recorded_endpoint(db, session, "7")
    log : String <- recorded_endpoint(db, session, "8")
    Receive.serve(db, session, cmd, model, effort, cwd, log)

def serve_selected(db: String, session: String, managed: Bool) -> IO(Result<&1,&1,U32 & String,Unit>):
  match managed:
    case True{}: serve_managed(db,session)
    case False{}: serve_native(db,session)

def serve_task(+db: String, +session: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    row : String <- IO.try(String,DB.Sql.query(db,"SELECT " ++ managed_receiver_sql() ++ " FROM sessions s WHERE s.id=" ++ C.q(session) ++ ";"))
    serve_selected(db,session,String.eq(Tx.trim_nl(row),"1"))

def captured_serve_task(+db: String, +session: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    captured : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit>> <- Store.capture(Result<&1,&1,U32 & String,Unit>,serve_task(db,session))
    match captured:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{error})
      case Done{result}: IO.pure(Result<&1,&1,U32 & String,Unit>,result)

def owed_cursor_expr(+session: String) -> String:
  "coalesce((SELECT max(seq) FROM messages m WHERE m.recipient=" ++ C.q(session) ++ " AND m.receipt IS NULL AND " ++ C.owed_input_sql("m") ++ "),0)"

def owed_cursor_sql(+session: String) -> String:
  "SELECT " ++ owed_cursor_expr(session) ++ ";"

def result_detail(+label: String, result: Result<&1,&1,U32 & String,Unit>) -> String:
  match result:
    case Done{unit}: label ++ " completed successfully."
    case Fail{(code,cause)}: label ++ " failed (" ++ U32.show(code) ++ "): " ++ cause

def event_detail(event: Event) -> String:
  match event:
    case TaskDone{session,startedSeq,result}: result_detail("TaskDone for " ++ session ++ " at owed-input cursor " ++ startedSeq,result)
    case ReportDone{report_id,result}: result_detail("ReportDone for " ++ report_id,result)
    case Committed{}: "Committed event."
    case Gap{cause}: "Gap event: " ++ cause
    case Closed{cause}: "Closed event: " ++ cause

def report_send(sent: Bool, +event: Event) -> IO(Event):
  match sent:
    case True{}: IO.pure(Event,event)
    case False{}: do IO<Event>:
      +detail = event_detail(event)
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("The event channel refused " ++ detail ++ "\n"))
      match logged:
        case Done{unit}: IO.die(Event,1,"The event channel refused " ++ detail)
        case Fail{(code,cause)}: IO.die(Event,1,"The event channel refused " ++ detail ++ "; event-send diagnostic write failed (" ++ U32.show(code) ++ "): " ++ cause)

def event_send_failed(+event: Event, +code: U32, +cause: String) -> IO(Event):
  do IO<Event>:
    +detail = event_detail(event)
    logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Sending " ++ detail ++ " failed (" ++ U32.show(code) ++ "): " ++ cause ++ "\n"))
    match logged:
      case Done{unit}: IO.die(Event,code,"Sending " ++ detail ++ " failed: " ++ cause)
      case Fail{(log_code,log_cause)}: IO.die(Event,code,"Sending " ++ detail ++ " failed: " ++ cause ++ "; event-send diagnostic write failed (" ++ U32.show(log_code) ++ "): " ++ log_cause)

def report_delivery_result(read: Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit>>) -> Result<&1,&1,U32 & String,Unit>:
  match read:
    case Fail{error}: Fail{error}
    case Done{result}: result

def deliver_report_and_report(+db: String, +report_id: String, +chan: Chan(Event)) -> IO(Event):
  do IO<Event>:
    captured : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Unit>> <- Store.capture(Result<&1,&1,U32 & String,Unit>,Wake.drive_id(db,report_id))
    delivered : Result<&1,&1,U32 & String,Unit> <- IO.pure(Result<&1,&1,U32 & String,Unit>,report_delivery_result(captured))
    send_or_die(chan,ReportDone{report_id,delivered})

# A failed send means the event loop is gone; the diagnostic stays on the
# serve log and the serve exits instead of dropping a completion silently.
# Unsatisfied work stays in the database for the next serve to replay.
def send_or_die(chan: Chan(Event), +event: Event) -> IO(Event):
  do IO<Event>:
    sent : Result<&1,&1,U32 & String,Bool> <- Store.capture(Bool,Chan.send(Event, chan, event))
    match sent:
      case Fail{(code,cause)}: event_send_failed(event,code,cause)
      case Done{value}: report_send(value,event)

# Each child captures its task and sends its actual result before completing.
# The owner retains the child join handle until it consumes TaskDone.
def serve_and_report(+db: String, +session: String, +startedSeq: String, +chan: Chan(Event)) -> IO(Event):
  do IO<Event>:
    done : Result<&1,&1,U32 & String,Unit> <- captured_serve_task(db,session)
    send_or_die(chan,TaskDone{session,startedSeq,done})

def kind_commit(commit: Bool) -> IO(Event):
  match commit:
    case True{}: IO.pure(Event, Committed{})
    case False{}: IO.pure(Event, Gap{""})

# A notice carries only the cursor high-water, so every notice replays the
# full pending snapshot; a gap notice is served by the same snapshot. An
# unknown kind replays as a gap, the conservative full read.
def classify(db: String, text: String) -> IO(Event):
  do IO<Event>:
    saved : String <- IO.try(String, DB.Sql.query(db, "SELECT json_extract(" ++ C.q(text) ++ ",'$.kind');"))
    kind_commit(String.eq(Tx.trim_nl(saved), "commit"))

# The single owner-notice waiter stays attached to the subscription. Each
# notice sends one event before the next read. A failed notice sends Closed.
@unsafe
def waiter(+db: String, +handle: U32, +chan: Chan(Event)) -> IO(Event):
  do IO<Event>:
    result : Result<&1,&1,U32 & String,String> <- Custody.Instance.notice(handle)
    match result:
      case Fail{(code,cause)}: send_or_die(chan, Closed{"Notice read failed: " ++ U32.show(code) ++ ": " ++ cause})
      case Done{text}: do IO<Event>:
        classified : Result<&1,&1,U32 & String,Event> <- Store.capture(Event,classify(db,text))
        match classified:
          case Fail{(code,cause)}: do IO<Event>:
            sent : Event <- send_or_die(chan, Gap{"Notice classification failed: " ++ U32.show(code) ++ ": " ++ cause})
            waiter(db,handle,chan)
          case Done{event}: do IO<Event>:
            sent : Event <- send_or_die(chan, event)
            waiter(db,handle,chan)

def cursor_result(read: Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,String>>) -> Result<&1,&1,U32 & String,String>:
  match read:
    case Fail{error}: Fail{error}
    case Done{result}: result

def append_failure(+failures: List<String>, +label: String, code: U32, cause: String) -> List<String>:
  Con{label ++ " failed (" ++ U32.show(code) ++ "): " ++ cause, failures}

def append_write_failure(failures: List<String>, label: String, written: Result<&1,&1,U32 & String,Unit>) -> List<String>:
  match written:
    case Done{unit}: failures
    case Fail{(code,cause)}: append_failure(failures,label,code,cause)

def failure_text(failures: List<String>) -> String:
  match failures:
    case Nil{}: ""
    case failure <> rest: failure ++ "\n" ++ failure_text(rest)

def failure_report_id(+session: String, +cursor: String, failures: List<String>) -> String:
  "fixed-serve-failure:" ++ session ++ ":" ++ cursor ++ ":decision:" ++ failure_text(failures)

@unsafe
def start_report_delivery(+db: String, +chan: Chan(Event), +report_id: String, failures: List<String>, flying: List<Flight>) -> IO(List<String> & List<Flight>):
  do IO<List<String> & List<Flight>>:
    started : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Event>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,Event>),IO.fork(Result<&1,&1,U32 & String,Event>,Store.capture(Event,deliver_report_and_report(db,report_id,chan))))
    match started:
      case Fail{(code,cause)}: IO.pure(List<String> & List<Flight>,(append_failure(failures,"Accountable parent report delivery fork",code,cause),flying))
      case Done{delivery}: IO.pure(List<String> & List<Flight>,(failures,Con{Flight{report_id,"report",delivery},flying}))

@unsafe
def failed_parent_report(+db: String, +chan: Chan(Event), +session: String, +startedSeq: String, +failures: List<String>, flying: List<Flight>) -> IO(List<String> & List<Flight>):
  do IO<List<String> & List<Flight>>:
    body = "The fixed coordinator could not resolve the failed native admission for this session at owed-input cursor " ++ startedSeq ++ ". The existing input remains owed and its admission may be uncertain. Review this ordinary report and decide whether to send new guidance: " ++ failure_text(failures)
    report : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,String>> <- Store.capture(Result<&1,&1,U32 & String,String>,Store.apply(db,C.Report{failure_report_id(session,startedSeq,failures),session,body}))
    match report:
      case Fail{(code,cause)}: IO.pure(List<String> & List<Flight>,(append_failure(failures,"Accountable parent failure report operation",code,cause),flying))
      case Done{saved}:
        match saved:
          case Fail{(code,cause)}: IO.pure(List<String> & List<Flight>,(append_failure(failures,"Accountable parent failure report",code,cause),flying))
          case Done{row}: do IO<List<String> & List<Flight>>:
            retained_read : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,String>> <- Store.capture(Result<&1,&1,U32 & String,String>,DB.Sql.query(db,"SELECT count(*) FROM messages WHERE id=" ++ C.q(failure_report_id(session,startedSeq,failures)) ++ " AND sender=" ++ C.q(session) ++ " AND recipient=" ++ C.report_recipient(C.q(session)) ++ " AND kind='report';"))
            retained : Result<&1,&1,U32 & String,String> <- IO.pure(Result<&1,&1,U32 & String,String>,cursor_result(retained_read))
            match retained:
              case Fail{(code,cause)}: IO.pure(List<String> & List<Flight>,(append_failure(failures,"Accountable parent failure report receipt check",code,cause),flying))
              case Done{count}:
                match String.eq(Tx.trim_nl(count),"1"):
                  case True{}: start_report_delivery(db,chan,failure_report_id(session,startedSeq,failures),failures,flying)
                  case False{}: IO.pure(List<String> & List<Flight>,(append_failure(failures,"Accountable parent failure report",1,"The report command returned without retaining its ordinary message."),flying))

@unsafe
def fork_each(+db: String, +chan: Chan(Event), pairs: List<(String & String)>, flying: List<Flight>, failures: List<String>, blocked: List<Blocked>) -> IO(ForkResult):
  match pairs:
    case Nil{}: IO.pure(ForkResult,ForkResult{flying,failures,blocked})
    case (+session, harness) <> rest: do IO<ForkResult>:
      cursor_read : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,String>> <- Store.capture(Result<&1,&1,U32 & String,String>,DB.Sql.query(db,owed_cursor_sql(session)))
      started : Result<&1,&1,U32 & String,String> <- IO.pure(Result<&1,&1,U32 & String,String>,cursor_result(cursor_read))
      match started:
        case Fail{(+code,+cause)}: do IO<ForkResult>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task " ++ session ++ " could not read its owed-input cursor: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
          +recorded = append_write_failure(append_failure(failures,"Serve task " ++ session ++ " owed-input cursor read",code,cause),"Serve task " ++ session ++ " cursor diagnostic write",logged)
          reported_result : List<String> & List<Flight> <- failed_parent_report(db,chan,session,"cursor-unavailable",recorded,flying)
          (reported,flying_now)=reported_result
          next_blocked = without_blocked(blocked,session)
          report_id = failure_report_id(session,"cursor-unavailable",recorded)
          fork_each(db,chan,rest,flying_now,reported,Con{Blocked{session,"",report_id},next_blocked})
        case Done{+cursor}: do IO<ForkResult>:
          task_start : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Event>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,Event>),IO.fork(Result<&1,&1,U32 & String,Event>,Store.capture(Event,serve_and_report(db, session, Tx.trim_nl(cursor), chan))))
          match task_start:
            case Fail{(+code,+cause)}: do IO<ForkResult>:
              logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task " ++ session ++ " could not start: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
              +recorded = append_write_failure(append_failure(failures,"Serve task " ++ session ++ " fork",code,cause),"Serve task " ++ session ++ " fork diagnostic write",logged)
              reported_result : List<String> & List<Flight> <- failed_parent_report(db,chan,session,Tx.trim_nl(cursor),recorded,flying)
              (reported,flying_now)=reported_result
              next_blocked = without_blocked(blocked,session)
              fork_each(db,chan,rest,flying_now,reported,Con{Blocked{session,Tx.trim_nl(cursor),""},next_blocked})
            case Done{task}: fork_each(db,chan,rest,Con{Flight{session,"serve",task},flying},failures,blocked)

# Sessions outside the receive route are refused aloud whenever no native
# holds them: the refusal names the session, its harness and the route that
# serves it. A session with an active native stays quiet because its input is
# being served. Refusals never fork a native and never mark the serve failed;
# TaskDone events do not re-probe them, so an instantly refused session cannot
# spin the loop.
def refusal_route(+session: String, +harness: String, turn: Bool) -> String:
  match turn:
    case True{}: "serve-refused " ++ session ++ " " ++ harness ++ ": register a native receiver or run this session with dispatch-turn.\n"
    case False{}: "serve-refused " ++ session ++ " " ++ harness ++ ": register a native receiver or a managed Codex App helper endpoint for this session.\n"

def refusal_text(+session: String, +harness: String) -> String:
  refusal_route(session, harness, Bool.or(String.eq(harness, "muse"), String.eq(harness, "claude-code")))

def append_all_failures(first: List<String>, second: List<String>) -> List<String>:
  match first:
    case Nil{}: second
    case item <> rest: Con{item,append_all_failures(rest,second)}

def refusal_blocks(pairs: List<(String & String)>, refused: List<Blocked>) -> List<Blocked>:
  match pairs:
    case Nil{}: refused
    case (+session, harness) <> rest: refusal_blocks(rest, Con{Blocked{session,"",""}, refused})

def refuse_loop(+canonical: String, pairs: List<(String & String)>) -> IO(List<String>):
  match pairs:
    case Nil{}: IO.pure(List<String>, Nil{})
    case (+session, +harness) <> rest: do IO<List<String>>:
      acquired : Result<&1,&1,U32 & String,Maybe<U32>> <- Store.capture(Maybe<U32>,IO.try(Maybe<U32>,Lock.SessionLock.try_acquire(canonical,session)))
      match acquired:
        case Fail{(+code,+cause)}: do IO<List<String>>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve refusal lock acquisition failed for " ++ session ++ " (" ++ refusal_text(session,harness) ++ "): " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
          later : List<String> <- refuse_loop(canonical,rest)
          recorded = append_write_failure(append_failure(later,"Refused session " ++ session ++ " (" ++ refusal_text(session,harness) ++ ") lock acquisition",code,cause),"Serve refusal acquisition diagnostic write for " ++ session,logged)
          IO.pure(List<String>,recorded)
        case Done{held}:
          match held:
            case None{}: refuse_loop(canonical,rest)
            case Some{lock}: do IO<List<String>>:
              tail_result : Result<&1,&1,U32 & String,List<String>> <- Store.capture(List<String>,refuse_loop(canonical,rest))
              tail_failures = match tail_result:
                case Fail{(+code,+cause)}: append_failure(Nil{},"Refusal traversal after " ++ session,code,cause)
                case Done{tail}: tail
              logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write(refusal_text(session,harness)))
              diagnostic_failures = match logged:
                case Fail{(+code,+cause)}: append_failure(tail_failures,"Session refusal diagnostic " ++ refusal_text(session,harness),code,cause)
                case Done{unit}: tail_failures
              released : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.try(Unit,Lock.SessionLock.release(lock)))
              release_failures = append_write_failure(diagnostic_failures,"Refused session " ++ session ++ " (" ++ refusal_text(session,harness) ++ ") lock release",released)
              IO.pure(List<String>,release_failures)

def refuse_each(+db: String, +pairs: List<(String & String)>, refused: List<Blocked>) -> IO(List<Blocked> & List<String>):
  do IO<List<Blocked> & List<String>>:
    canonical : String <- IO.try(String, Lock.SessionLock.canonical(db))
    failures : List<String> <- refuse_loop(canonical, pairs)
    IO.pure(List<Blocked> & List<String>,(refusal_blocks(pairs,refused),failures))

def fork_both(+db: String, +chan: Chan(Event), fresh_serve: List<(String & String)>, fresh_refuse: List<(String & String)>, flying: List<Flight>, +refused: List<Blocked>, failures: List<String>, again: List<String> -> List<Flight> -> List<Blocked> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    forked : ForkResult <- fork_each(db, chan, fresh_serve, flying, failures, refused)
    match forked:
      case ForkResult{flying_now,failures_now,+blocked_now}: do IO<Result<&1,&1,U32 & String,Unit>>:
        refused_result : Result<&1,&1,U32 & String,List<Blocked> & List<String>> <- Store.capture(List<Blocked> & List<String>,refuse_each(db,fresh_refuse,blocked_now))
        match refused_result:
          case Fail{(+code,+cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
            logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve refusal inspection failed: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
            recorded = append_write_failure(append_failure(failures_now,"Serve refusal inspection",code,cause),"Serve refusal diagnostic write",logged)
            again(recorded,flying_now,blocked_now)
          case Done{(refused_now,refusal_failures)}: again(append_all_failures(failures_now,refusal_failures),flying_now,refused_now)

def fork_refusing(+db: String, +chan: Chan(Event), fresh_serve: List<(String & String)>, stripped_refuse: List<(String & String)> & List<Blocked>, flying: List<Flight>, failures: List<String>, again: List<String> -> List<Flight> -> List<Blocked> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match stripped_refuse:
    case (fresh_refuse, refused): fork_both(db, chan, fresh_serve, fresh_refuse, flying, refused, failures, again)

def fork_serving(+db: String, +chan: Chan(Event), stripped_serve: List<(String & String)> & List<Flight>, refuse: List<(String & String)>, refused: List<Blocked>, failures: List<String>, again: List<String> -> List<Flight> -> List<Blocked> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match stripped_serve:
    case (fresh_serve, flying): fork_refusing(db, chan, fresh_serve, strip_blocked_known(refused, refuse), flying, failures, again)

def fork_unrefused(+db: String, +chan: Chan(Event), stripped: List<(String & String)> & List<Blocked>, refuse: List<(String & String)>, flying: List<Flight>, failures: List<String>, again: List<String> -> List<Flight> -> List<Blocked> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match stripped:
    case (serve, refused): fork_serving(db, chan, strip_flight_known(flying, serve), refuse, refused, failures, again)

def fork_new(+db: String, +chan: Chan(Event), serve: List<(String & String)>, refuse: List<(String & String)>, flying: List<Flight>, refused: List<Blocked>, failures: List<String>, again: List<String> -> List<Flight> -> List<Blocked> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  fork_unrefused(db, chan, strip_blocked_known(refused, serve), refuse, flying, failures, again)

def fork_fresh(+db: String, +chan: Chan(Event), fresh: List<(String & String)> & List<(String & String)>, flying: List<Flight>, refused: List<Blocked>, failures: List<String>, again: List<String> -> List<Flight> -> List<Blocked> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match fresh:
    case (serve, refuse): fork_new(db, chan, serve, refuse, flying, refused, failures, again)

def close_guarded(handle: U32, guard: U32, failures: List<String>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match failures:
    case Nil{}: IO.pure(Result<&1,&1,U32 & String,Unit>,Done{Unit{}})
    case causes: IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{(1,"The serve retained these owned failures:\n" ++ failure_text(causes))})

@unsafe
def task_completed(+db: String, handle: U32, guard: U32, +chan: Chan(Event), +session: String, +startedSeq: String, result: Result<&1,&1,U32 & String,Unit>, failures: List<String>, flying: List<Flight>, refused: List<Blocked>, again: List<String> -> List<Flight> -> List<Blocked> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match result:
    case Fail{(+code,+cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task " ++ session ++ " failed: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
      task_failures = append_write_failure(append_failure(failures,"Serve task " ++ session,code,cause),"Serve task " ++ session ++ " diagnostic write",logged)
      fresh : Result<&1,&1,U32 & String,List<(String & String)> & List<(String & String)>> <- Store.capture(List<(String & String)> & List<(String & String)>,snapshot(db))
      match fresh:
        case Fail{(+read_code,+read_cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
          noted : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task " ++ session ++ " could not inspect pending input: " ++ U32.show(read_code) ++ ": " ++ read_cause ++ "\n"))
          retained = append_write_failure(append_failure(task_failures,"Failed task pending-input snapshot",read_code,read_cause),"Failed task snapshot diagnostic write",noted)
          reported_result : List<String> & List<Flight> <- failed_parent_report(db,chan,session,startedSeq,retained,flying)
          (reported,flying_now)=reported_result
          again(reported,flying_now,Con{Blocked{session,startedSeq,""},without_blocked(refused,session)})
        case Done{snapshot_now}: do IO<Result<&1,&1,U32 & String,Unit>>:
          latest : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT CASE WHEN " ++ owed_cursor_expr(session) ++ " > CAST(" ++ C.q(startedSeq) ++ " AS INTEGER) THEN 1 ELSE 0 END;")
          match latest:
            case Fail{(+read_code,+read_cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
              noted : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task " ++ session ++ " could not compare pending input: " ++ U32.show(read_code) ++ ": " ++ read_cause ++ "\n"))
              retained = append_write_failure(append_failure(task_failures,"Failed task owed-cursor comparison",read_code,read_cause),"Failed task cursor diagnostic write",noted)
              reported_result : List<String> & List<Flight> <- failed_parent_report(db,chan,session,startedSeq,retained,flying)
              (reported,flying_now)=reported_result
              fork_fresh(db,chan,snapshot_now,flying_now,Con{Blocked{session,startedSeq,""},without_blocked(refused,session)},reported,again)
            case Done{value}:
              match String.eq(Tx.trim_nl(value),"1"):
                case True{}: fork_fresh(db,chan,snapshot_now,flying,without_blocked(refused,session),task_failures,again)
                case False{}: do IO<Result<&1,&1,U32 & String,Unit>>:
                  reported_result : List<String> & List<Flight> <- failed_parent_report(db,chan,session,startedSeq,task_failures,flying)
                  (reported,flying_now)=reported_result
                  fork_fresh(db,chan,snapshot_now,flying_now,Con{Blocked{session,startedSeq,""},without_blocked(refused,session)},reported,again)
    case Done{unit}: do IO<Result<&1,&1,U32 & String,Unit>>:
      fresh : Result<&1,&1,U32 & String,List<(String & String)> & List<(String & String)>> <- Store.capture(List<(String & String)> & List<(String & String)>,snapshot(db))
      match fresh:
        case Fail{(+read_code,+read_cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
          noted : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task " ++ session ++ " could not inspect pending input: " ++ U32.show(read_code) ++ ": " ++ read_cause ++ "\n"))
          retained = append_write_failure(append_failure(failures,"Completed task pending-input snapshot",read_code,read_cause),"Completed task snapshot diagnostic write",noted)
          again(retained,flying,refused)
        case Done{snapshot_now}: fork_fresh(db,chan,snapshot_now,flying,refused,failures,again)

def settled_task_failed(result: Result<&1,&1,U32 & String,Unit>) -> IO(List<String>):
  match result:
    case Done{unit}: IO.pure(List<String>,Nil{})
    case Fail{(+code,+cause)}: do IO<List<String>>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task settled during coordinator close: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
      IO.pure(List<String>,append_write_failure(append_failure(Nil{},"Serve task settled during coordinator close",code,cause),"Serve task close diagnostic write",logged))

def relay_result_failed(result: Result<&1,&1,U32 & String,Event>) -> IO(List<String>):
  match result:
    case Done{event}: IO.pure(List<String>,Nil{})
    case Fail{(+code,+cause)}: do IO<List<String>>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve completion relay failed: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
      IO.pure(List<String>,append_write_failure(append_failure(Nil{},"Serve completion relay",code,cause),"Serve relay diagnostic write",logged))

def settled_relay_failed(result: Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Event>>) -> IO(List<String>):
  match result:
    case Fail{(+code,+cause)}: do IO<List<String>>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve relay join failed: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
      IO.pure(List<String>,append_write_failure(append_failure(Nil{},"Serve relay join",code,cause),"Serve relay join diagnostic write",logged))
    case Done{inner}: relay_result_failed(inner)

def notice_event_failed(+cause: String, failures: List<String>) -> IO(List<String>):
  match String.is_empty(cause):
    case True{}: IO.pure(List<String>,failures)
    case False{}: do IO<List<String>>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Coordinator " ++ cause ++ "\n"))
      recorded = append_failure(failures,"Coordinator notice",1,cause)
      IO.pure(List<String>,append_write_failure(recorded,"Coordinator notice diagnostic write",logged))

def joined_event_failed(inner: Result<&1,&1,U32 & String,Event>) -> IO(List<String>):
  match inner:
    case Fail{error}: IO.pure(List<String>,Nil{})
    case Done{event}: match event:
      case TaskDone{session,startedSeq,result}: settled_task_failed(result)
      case ReportDone{report_id,result}: settled_task_failed(result)
      case Gap{cause}: notice_event_failed(cause,Nil{})
      case Closed{cause}: notice_event_failed(cause,Nil{})
      case Committed{}: IO.pure(List<String>,Nil{})

def joined_flight_failed(joined: Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Event>>) -> IO(List<String>):
  match joined:
    case Fail{error}: settled_relay_failed(Fail{error})
    case Done{+inner}: do IO<List<String>>:
      relay_failures : List<String> <- relay_result_failed(inner)
      event_failures : List<String> <- joined_event_failed(inner)
      IO.pure(List<String>,append_all_failures(relay_failures,event_failures))

def settled_report_delivery(+report_id: String, result: Result<&1,&1,U32 & String,Unit>, flying: List<Flight>, failures: List<String>) -> IO(List<Flight> & List<String>):
  do IO<List<Flight> & List<String>>:
    delivery_failures : List<String> <- settled_task_failed(result)
    match take_flight(flying,report_id,"report"):
      case (None{},remaining):
        missing = append_failure(append_all_failures(failures,delivery_failures),"Report delivery completed without its owned Flight relay " ++ report_id,1,"No delivery Flight relay was retained.")
        IO.pure(List<Flight> & List<String>,(remaining,missing))
      case (Some{relay_task},remaining): do IO<List<Flight> & List<String>>:
        joined : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Event>> <- Store.capture(Result<&1,&1,U32 & String,Event>,IO.join(Result<&1,&1,U32 & String,Event>,relay_task))
        relay_failures : List<String> <- settled_relay_failed(joined)
        IO.pure(List<Flight> & List<String>,(remaining,append_all_failures(failures,append_all_failures(delivery_failures,relay_failures))))

def join_flights(flying: List<Flight>, failures: List<String>) -> IO(List<String>):
  match flying:
    case Nil{}: IO.pure(List<String>,failures)
    case Flight{session,kind,relay_task} <> rest: do IO<List<String>>:
      joined : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Event>> <- Store.capture(Result<&1,&1,U32 & String,Event>,IO.join(Result<&1,&1,U32 & String,Event>,relay_task))
      relay_failures : List<String> <- joined_flight_failed(joined)
      join_flights(rest,append_all_failures(failures,relay_failures))

def refresh_blocked(+db: String, blocked: List<Blocked>, failures: List<String>) -> IO(List<Blocked> & List<String>):
  match blocked:
    case Nil{}: IO.pure(List<Blocked> & List<String>,(Nil{},failures))
    case Blocked{+session,+cursor,+report} <> rest:
      match String.is_empty(cursor):
        case True{}: match String.is_empty(report):
          case True{}: refresh_blocked(db,rest,failures)
          case False{}: do IO<List<Blocked> & List<String>>:
            read_result : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,String>> <- Store.capture(Result<&1,&1,U32 & String,String>,DB.Sql.query(db,"SELECT CASE WHEN EXISTS(SELECT 1 FROM messages WHERE id=" ++ C.q(report) ++ ") AND " ++ owed_cursor_expr(session) ++ " > coalesce((SELECT seq FROM messages WHERE id=" ++ C.q(report) ++ "),0) THEN 1 ELSE 0 END;"))
            read : Result<&1,&1,U32 & String,String> <- IO.pure(Result<&1,&1,U32 & String,String>,cursor_result(read_result))
            tail : List<Blocked> & List<String> <- refresh_blocked(db,rest,failures)
            match (read,tail):
              case (Fail{(code,cause)},(kept,causes)): IO.pure(List<Blocked> & List<String>,(Con{Blocked{session,cursor,report},kept},append_failure(causes,"Refused session " ++ session ++ " report cursor refresh",code,cause)))
              case (Done{value},(kept,causes)):
                match String.eq(Tx.trim_nl(value),"1"):
                  case True{}: IO.pure(List<Blocked> & List<String>,(kept,causes))
                  case False{}: IO.pure(List<Blocked> & List<String>,(Con{Blocked{session,cursor,report},kept},causes))
        case False{}: do IO<List<Blocked> & List<String>>:
            read_result : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,String>> <- Store.capture(Result<&1,&1,U32 & String,String>,DB.Sql.query(db,"SELECT CASE WHEN " ++ owed_cursor_expr(session) ++ " > CAST(" ++ C.q(cursor) ++ " AS INTEGER) THEN 1 ELSE 0 END;"))
            read : Result<&1,&1,U32 & String,String> <- IO.pure(Result<&1,&1,U32 & String,String>,cursor_result(read_result))
            tail : List<Blocked> & List<String> <- refresh_blocked(db,rest,failures)
            match (read,tail):
              case (Fail{(code,cause)},(kept,causes)): IO.pure(List<Blocked> & List<String>,(Con{Blocked{session,cursor,report},kept},append_failure(causes,"Refused session " ++ session ++ " cursor refresh",code,cause)))
              case (Done{value},(kept,causes)):
                match String.eq(Tx.trim_nl(value),"1"):
                  case True{}: IO.pure(List<Blocked> & List<String>,(kept,causes))
                  case False{}: IO.pure(List<Blocked> & List<String>,(Con{Blocked{session,cursor,report},kept},causes))

@unsafe
def drain_received(handle: U32, guard: U32, chan: Chan(Event), flying: List<Flight>, failures: List<String>, received: Maybe<&1,Event>, again: List<Flight> -> List<String> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match flying:
    case Nil{}: close_guarded(handle,guard,failures)
    case current <> rest:
      match received:
        case None{}: do IO<Result<&1,&1,U32 & String,Unit>>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("The coordinator event channel closed before its owned tasks reported completion.\n"))
          closed_failures : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,Chan.close(Event,chan))
          notice_failures = append_write_failure(append_failure(failures,"Coordinator event channel closed before task completion",1,"The event channel closed before owned tasks reported completion."),"Coordinator drain diagnostic write",logged)
          all_failures = append_write_failure(notice_failures,"Coordinator event channel close",closed_failures)
          joined_failures : List<String> <- join_flights(Con{current,rest},all_failures)
          close_guarded(handle,guard,joined_failures)
        case Some{event}:
          match event:
            case TaskDone{+session,startedSeq,result}: do IO<Result<&1,&1,U32 & String,Unit>>:
              task_failures : List<String> <- settled_task_failed(result)
              match take_flight(Con{current,rest},session,"serve"):
                case (None{},remaining): again(remaining,append_all_failures(failures,append_all_failures(task_failures,Con{"TaskDone arrived without an owned Flight relay for " ++ session,Nil{}})))
                case (Some{relay_task},remaining): do IO<Result<&1,&1,U32 & String,Unit>>:
                  joined : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Event>> <- Store.capture(Result<&1,&1,U32 & String,Event>,IO.join(Result<&1,&1,U32 & String,Event>,relay_task))
                  relay_failures : List<String> <- settled_relay_failed(joined)
                  again(remaining,append_all_failures(failures,append_all_failures(task_failures,relay_failures)))
            case ReportDone{report_id,result}: do IO<Result<&1,&1,U32 & String,Unit>>:
              settled : List<Flight> & List<String> <- settled_report_delivery(report_id,result,Con{current,rest},failures)
              (remaining,reported)=settled
              again(remaining,reported)
            case Committed{}: again(Con{current,rest},failures)
            case Gap{cause}: do IO<Result<&1,&1,U32 & String,Unit>>:
              notice_failures : List<String> <- notice_event_failed(cause,failures)
              again(Con{current,rest},notice_failures)
            case Closed{cause}: do IO<Result<&1,&1,U32 & String,Unit>>:
              notice_failures : List<String> <- notice_event_failed(cause,failures)
              again(Con{current,rest},notice_failures)


@unsafe
def drain_flying(+handle: U32, +guard: U32, +chan: Chan(Event), flying: List<Flight>, failures: List<String>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match flying:
    case Nil{}: close_guarded(handle,guard,failures)
    case current <> rest: do IO<Result<&1,&1,U32 & String,Unit>>:
      observed : Result<&1,&1,U32 & String,Maybe<&1,Event>> <- Store.capture(Maybe<&1,Event>,Chan.recv(Event,chan))
      match observed:
        case Fail{(+code,+cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("The coordinator could not read its owned completion: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
          recorded = append_write_failure(append_failure(failures,"Coordinator completion read",code,cause),"Coordinator completion diagnostic write",logged)
          closed_failures : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,Chan.close(Event,chan))
          recorded_close = append_write_failure(recorded,"Coordinator event channel close",closed_failures)
          joined_failures : List<String> <- join_flights(Con{current,rest},recorded_close)
          close_guarded(handle,guard,joined_failures)
        case Done{received}:
          drain_received(handle,guard,chan,Con{current,rest},failures,received,flying_next => failures_next => drain_flying(handle,guard,chan,flying_next,failures_next))

# TaskDone releases the in-flight entry and replays pending input. A failed
# task with a newer owed cursor replays the current snapshot. A failed task
# with the same cursor retains the input and sends its failure to the recorded
# parent for an ordinary continuation decision. Committed and Gap replay the
# current snapshot.
# Closed releases the coordinator role and closes its subscription.
@unsafe
def on_event(+db: String, handle: U32, guard: U32, +chan: Chan(Event), event: Event, failures: List<String>, flying: List<Flight>, refused: List<Blocked>, again: List<String> -> List<Flight> -> List<Blocked> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match event:
    case TaskDone{+session, startedSeq, result}:
      match take_flight(flying,session,"serve"):
        case (None{},remaining): do IO<Result<&1,&1,U32 & String,Unit>>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve received a completion without an owned relay for " ++ session ++ ".\n"))
          missing = append_write_failure(append_failure(failures,"TaskDone without owned relay for " ++ session,1,"No Flight relay was retained."),"Missing relay diagnostic write",logged)
          task_completed(db,handle,guard,chan,session,startedSeq,result,missing,remaining,refused,again)
        case (Some{relay_task},remaining): do IO<Result<&1,&1,U32 & String,Unit>>:
          joined : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Event>> <- Store.capture(Result<&1,&1,U32 & String,Event>,IO.join(Result<&1,&1,U32 & String,Event>,relay_task))
          relay_failures : List<String> <- settled_relay_failed(joined)
          task_completed(db,handle,guard,chan,session,startedSeq,result,append_all_failures(failures,relay_failures),remaining,refused,again)
    case ReportDone{report_id,result}: do IO<Result<&1,&1,U32 & String,Unit>>:
      settled : List<Flight> & List<String> <- settled_report_delivery(report_id,result,flying,failures)
      (remaining,reported)=settled
      again(reported,remaining,refused)
    case Committed{}: do IO<Result<&1,&1,U32 & String,Unit>>:
      fresh : Result<&1,&1,U32 & String,List<(String & String)> & List<(String & String)>> <- Store.capture(List<(String & String)> & List<(String & String)>,snapshot(db))
      match fresh:
        case Fail{(+code,+cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve could not inspect committed input: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
          recorded = append_write_failure(append_failure(failures,"Committed-input snapshot",code,cause),"Committed-input snapshot diagnostic write",logged)
          again(recorded,flying,refused)
        case Done{rows}: do IO<Result<&1,&1,U32 & String,Unit>>:
          refreshed : List<Blocked> & List<String> <- refresh_blocked(db,refused,failures)
          (blocked_now,failures_now)=refreshed
          fork_fresh(db,chan,rows,flying,blocked_now,failures_now,again)
    case Gap{cause}: do IO<Result<&1,&1,U32 & String,Unit>>:
      notice_failures : List<String> <- notice_event_failed(cause,failures)
      fresh : Result<&1,&1,U32 & String,List<(String & String)> & List<(String & String)>> <- Store.capture(List<(String & String)> & List<(String & String)>,snapshot(db))
      match fresh:
        case Fail{(+code,+cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve could not inspect changed input: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
          recorded = append_write_failure(append_failure(notice_failures,"Changed-input snapshot",code,cause),"Changed-input snapshot diagnostic write",logged)
          again(recorded,flying,refused)
        case Done{rows}: do IO<Result<&1,&1,U32 & String,Unit>>:
          refreshed : List<Blocked> & List<String> <- refresh_blocked(db,refused,notice_failures)
          (blocked_now,failures_now)=refreshed
          fork_fresh(db,chan,rows,flying,blocked_now,failures_now,again)
    case Closed{cause}: do IO<Result<&1,&1,U32 & String,Unit>>:
      notice_failures : List<String> <- notice_event_failed(cause,failures)
      drain_flying(handle, guard, chan, flying, notice_failures)

def dispatch_maybe(db: String, handle: U32, guard: U32, chan: Chan(Event), failures: List<String>, flying: List<Flight>, refused: List<Blocked>, event: Maybe<&1,Event>, again: List<String> -> List<Flight> -> List<Blocked> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match event:
    case None{}: do IO<Result<&1,&1,U32 & String,Unit>>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("The serve event channel closed; the serve exits.\n"))
      recorded = append_write_failure(append_failure(failures,"Coordinator event channel",1,"The serve event channel closed; the serve exits."),"Event channel diagnostic write",logged)
      drain_flying(handle, guard, chan, flying, recorded)
    case Some{ev}: on_event(db, handle, guard, chan, ev, failures, flying, refused, again)

# The main loop blocks only on the shared event channel. Native work and
# failure-report delivery retain their child handles until TaskDone or
# ReportDone arrives. The drive itself is the only self-recursive definition;
# the loop state travels as separate values through one affine continuation.
@unsafe
def drive(+db: String, +handle: U32, +guard: U32, +chan: Chan(Event), failures: List<String>, flying: List<Flight>, refused: List<Blocked>) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    observed : Result<&1,&1,U32 & String,Maybe<&1,Event>> <- Store.capture(Maybe<&1,Event>,Chan.recv(Event,chan))
    match observed:
      case Fail{(+code,+cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
        logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("The coordinator could not read an event: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
        closed : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,Chan.close(Event,chan))
        recorded = append_write_failure(append_write_failure(append_failure(failures,"Coordinator event read",code,cause),"Coordinator event-read diagnostic write",logged),"Coordinator event channel close",closed)
        drain_flying(handle,guard,chan,flying,recorded)
      case Done{event}:
        dispatch_maybe(db, handle, guard, chan, failures, flying, refused, event, failures_next => flying_next => refused_next => drive(db, handle, guard, chan, failures_next, flying_next, refused_next))

def arm(db: String, handle: U32, chan: Chan(Event)) -> IO(Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Event>)>):
  do IO<Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Event>)>>:
    started : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Event>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,Event>),IO.fork(Result<&1,&1,U32 & String,Event>,Store.capture(Event,waiter(db, handle, chan))))
    match started:
      case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Event>)>,Fail{error})
      case Done{waiter_task}: IO.pure(Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Event>)>,Done{waiter_task})

def initial_failure_cause(code: U32, cause: String, label: String, result: Result<&1,&1,U32 & String,Unit>) -> U32 & String:
  match result:
    case Done{unit}: (code,cause)
    case Fail{(other_code,other_cause)}: (code,cause ++ " " ++ label ++ " failed: " ++ U32.show(other_code) ++ ": " ++ other_cause)

def close_initial(handle: U32, guard: U32, code: U32, cause: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    closed : Result<&1,&1,U32 & String,Unit> <- Custody.Instance.unsubscribe(handle)
    released : Result<&1,&1,U32 & String,Unit> <- Lock.SessionLock.release(guard)
    +first : U32 & String <- IO.pure(U32 & String,initial_failure_cause(code,cause,"Coordinator subscription close",closed))
    match first:
      case (original_code,original_cause): IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{initial_failure_cause(original_code,original_cause,"Coordinator guard release",released)})

def close_initial_channel(handle: U32, guard: U32, chan: Chan(Event), code: U32, cause: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    closed : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,Chan.close(Event,chan))
    match closed:
      case Done{unit}: close_initial(handle,guard,code,cause)
      case Fail{(close_code,close_cause)}: close_initial(handle,guard,code,cause ++ "; coordinator event channel close failed: " ++ U32.show(close_code) ++ ": " ++ close_cause)

def close_effect_result(+label: String, result: Result<&1,&1,U32 & String,Unit>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match result:
    case Done{unit}: IO.pure(Result<&1,&1,U32 & String,Unit>,Done{Unit{}})
    case Fail{(+code,+cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Coordinator " ++ label ++ " failed: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
      match logged:
        case Done{unit}: IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{(code,"Coordinator " ++ label ++ " failed: " ++ cause)})
        case Fail{(log_code,log_cause)}: IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{(code,"Coordinator " ++ label ++ " failed: " ++ cause ++ "; close diagnostic write failed " ++ U32.show(log_code) ++ ": " ++ log_cause)})

def close_combine(first: Result<&1,&1,U32 & String,Unit>, second: Result<&1,&1,U32 & String,Unit>) -> Result<&1,&1,U32 & String,Unit>:
  match first:
    case Done{unit}: second
    case Fail{(code,cause)}:
      match second:
        case Done{unit}: Fail{(code,cause)}
        case Fail{(later_code,later_cause)}: Fail{(code,cause ++ "; additional close failure " ++ U32.show(later_code) ++ ": " ++ later_cause)}

def close_waiter_result(joined: Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Event>>) -> Result<&1,&1,U32 & String,Unit>:
  match joined:
    case Fail{error}: Fail{error}
    case Done{inner}:
      match inner:
        case Fail{error}: Fail{error}
        case Done{event}: Done{Unit{}}

def close_owned(+handle: U32, guard: U32, chan: Chan(Event), waiter_task: Chan(Result<&1,&1,U32 & String,Event>), settled: Result<&1,&1,U32 & String,Unit>) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    interrupted : Result<&1,&1,U32 & String,Unit> <- Custody.Instance.interrupt_notice(handle)
    interrupted_result : Result<&1,&1,U32 & String,Unit> <- close_effect_result("notice interrupt",interrupted)
    channel_closed : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,Chan.close(Event,chan))
    channel_result : Result<&1,&1,U32 & String,Unit> <- close_effect_result("event channel close",channel_closed)
    waiter_joined : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Event>> <- Store.capture(Result<&1,&1,U32 & String,Event>,IO.join(Result<&1,&1,U32 & String,Event>,waiter_task))
    waiter_result : Result<&1,&1,U32 & String,Unit> <- close_effect_result("notice waiter",close_waiter_result(waiter_joined))
    closed : Result<&1,&1,U32 & String,Unit> <- Custody.Instance.unsubscribe(handle)
    closed_result : Result<&1,&1,U32 & String,Unit> <- close_effect_result("notice unsubscribe",closed)
    released : Result<&1,&1,U32 & String,Unit> <- Lock.SessionLock.release(guard)
    released_result : Result<&1,&1,U32 & String,Unit> <- close_effect_result("guard release",released)
    IO.pure(Result<&1,&1,U32 & String,Unit>,close_combine(settled,close_combine(interrupted_result,close_combine(channel_result,close_combine(waiter_result,close_combine(closed_result,released_result))))))

def drive_new(+db: String, +handle: U32, +guard: U32, +chan: Chan(Event), failures: List<String>, fresh: List<(String & String)> & List<(String & String)>) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    armed : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Event>)> <- arm(db, handle, chan)
    match armed:
      case Fail{(code,cause)}: close_initial_channel(handle,guard,chan,code,"Coordinator notice waiter failed to start: " ++ cause)
      case Done{waiter_task}: do IO<Result<&1,&1,U32 & String,Unit>>:
        driven : Result<&1,&1,U32 & String,Unit> <- fork_fresh(db, chan, fresh, Nil{}, Nil{}, failures, failures_next => flying_next => refused_next => drive(db, handle, guard, chan, failures_next, flying_next, refused_next))
        close_owned(handle,guard,chan,waiter_task,driven)

def admitted(+db: String, guard: U32, subscribed: Result<&1,&1,U32 & String,U32 & String>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match subscribed:
    case Fail{(code,cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
      released : Result<&1,&1,U32 & String,Unit> <- Lock.SessionLock.release(guard)
      IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{initial_failure_cause(code,cause,"Coordinator guard release",released)})
    case Done{(handle, readiness)}: do IO<Result<&1,&1,U32 & String,Unit>>:
      ready : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write(readiness ++ "\n"))
      match ready:
        case Fail{(code,cause)}: close_initial(handle,guard,code,"Coordinator readiness output failed: " ++ cause)
        case Done{unit}: do IO<Result<&1,&1,U32 & String,Unit>>:
          channel : Result<&1,&1,U32 & String,Chan(Event)> <- Store.capture(Chan(Event),Chan.new(Event,1024))
          match channel:
            case Fail{(code,cause)}: close_initial(handle,guard,code,"Coordinator event channel failed: " ++ cause)
            case Done{chan}: do IO<Result<&1,&1,U32 & String,Unit>>:
              fresh : Result<&1,&1,U32 & String,List<(String & String)> & List<(String & String)>> <- Store.capture(List<(String & String)> & List<(String & String)>,snapshot(db))
              match fresh:
                case Fail{(code,cause)}: close_initial_channel(handle,guard,chan,code,"The initial coordinator snapshot failed: " ++ cause)
                case Done{rows}: drive_new(db,handle,guard,chan,Nil{},rows)

def enter(+db: String, guarded: Result<&1,&1,U32 & String,U32>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match guarded:
    case Fail{(code, text)}: IO.die(Result<&1,&1,U32 & String,Unit>, 2, "coordinator-held " ++ db ++ ": another serve holds the fixed coordinator role for this database (" ++ text ++ "); join it or stop it first.")
    case Done{guard}: do IO<Result<&1,&1,U32 & String,Unit>>:
      subscribed : Result<&1,&1,U32 & String,U32 & String> <- Custody.Instance.subscribe(db, "0", "0")
      admitted(db, guard, subscribed)

# The coordinator role is acquired before the subscription: the guard names
# the physical database tuple, so a second serve on the same database or one
# of its hard-link aliases is refused here and exits short-lived. Ordinary
# status and UI subscriptions take no role and stay multi-client.
def serve(+db: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    bound : String <- IO.try(String, DB.Sql.binding(db))
    guarded : Result<&1,&1,U32 & String,U32> <- DB.Sql.role_guard(db, bound, coordinator_role_key())
    enter(db, guarded)

def status_read(+db: String, subscribed: Result<&1,&1,U32 & String,U32 & String>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match subscribed:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Unit>, Fail{error})
    case Done{(handle, readiness)}: do IO<Result<&1,&1,U32 & String,Unit>>:
      ready : Unit <- IO.write(readiness ++ "\n")
      Custody.Instance.unsubscribe(handle)

# One-shot owner readiness for admission and discovery: the generation, the
# committed cursor and the gap flag, then the subscription closes.
def owner_status(+db: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    subscribed : Result<&1,&1,U32 & String,U32 & String> <- Custody.Instance.subscribe(db, "0", "0")
    status_read(db, subscribed)
