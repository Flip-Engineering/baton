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
  Committed{}
  Gap{cause: String}
  Closed{cause: String}

type Flight is Type:
  Flight{session: String, relay: Chan(Result<&1,&1,U32 & String,Event>)}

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

def strip_flight_cons(stripped: List<(String & String)> & List<Flight>, session: String, relay: Chan(Result<&1,&1,U32 & String,Event>)) -> List<(String & String)> & List<Flight>:
  match stripped:
    case (fresh, kept): (fresh, Con{Flight{session,relay},kept})

def strip_flight_known(known: List<Flight>, pairs: List<(String & String)>) -> List<(String & String)> & List<Flight>:
  match known:
    case Nil{}: (pairs, Nil{})
    case Flight{+session,relay} <> rest:
      strip_flight_cons(strip_flight_known(rest, without_session(pairs,session)), session, relay)

def take_flight_rest(found: Maybe<Chan(Result<&1,&1,U32 & String,Event>)> & List<Flight>, session: String, relay: Chan(Result<&1,&1,U32 & String,Event>)) -> Maybe<Chan(Result<&1,&1,U32 & String,Event>)> & List<Flight>:
  match found:
    case (selected, kept): (selected, Con{Flight{session,relay},kept})

def take_flight(flights: List<Flight>, +id: String) -> Maybe<Chan(Result<&1,&1,U32 & String,Event>)> & List<Flight>:
  match flights:
    case Nil{}: (None{},Nil{})
    case Flight{+session,relay} <> rest:
      match String.eq(session,id):
        case True{}: (Some{relay},rest)
        case False{}: take_flight_rest(take_flight(rest,id),session,relay)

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

def report_send(sent: Bool) -> IO(Event):
  match sent:
    case True{}: IO.pure(Event, Committed{})
    case False{}: do IO<Event>:
      logged : Unit <- IO.write("completion relay could not queue its event; the serve exits.\n")
      IO.die(Event, 1, "The event channel refused a completion.")

# A failed send means the event loop is gone; the diagnostic stays on the
# serve log and the serve exits instead of dropping a completion silently.
# Unsatisfied work stays in the database for the next serve to replay.
def send_or_die(chan: Chan(Event), event: Event) -> IO(Event):
  do IO<Event>:
    sent : Bool <- Chan.send(Event, chan, event)
    report_send(sent)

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

@unsafe
def fork_each(+db: String, +chan: Chan(Event), pairs: List<(String & String)>, flying: List<Flight>, failed: Bool) -> IO(List<Flight> & Bool):
  match pairs:
    case Nil{}: IO.pure(List<Flight> & Bool,(flying,failed))
    case (+session, harness) <> rest: do IO<List<Flight> & Bool>:
      cursor_read : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,String>> <- Store.capture(Result<&1,&1,U32 & String,String>,DB.Sql.query(db,owed_cursor_sql(session)))
      started : Result<&1,&1,U32 & String,String> <- IO.pure(Result<&1,&1,U32 & String,String>,cursor_result(cursor_read))
      match started:
        case Fail{(code,cause)}: do IO<List<Flight> & Bool>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task " ++ session ++ " could not read its owed-input cursor: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
          fork_each(db,chan,rest,flying,True{})
        case Done{cursor}: do IO<List<Flight> & Bool>:
          task_start : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Event>)> <- Store.capture(Chan(Result<&1,&1,U32 & String,Event>),IO.fork(Result<&1,&1,U32 & String,Event>,Store.capture(Event,serve_and_report(db, session, Tx.trim_nl(cursor), chan))))
          match task_start:
            case Fail{(code,cause)}: do IO<List<Flight> & Bool>:
              logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task " ++ session ++ " could not start: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
              fork_each(db,chan,rest,flying,True{})
            case Done{task}: fork_each(db,chan,rest,Con{Flight{session,task},flying},failed)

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

def refuse_emit(held: Maybe<U32>, +session: String, +harness: String, tail: List<String>) -> IO(List<String>):
  match held:
    case None{}: IO.pure(List<String>, tail)
    case Some{lock}: do IO<List<String>>:
      released : Result<&1,&1,U32 & String,Unit> <- Lock.SessionLock.release(lock)
      logged : Unit <- IO.write(refusal_text(session, harness))
      IO.pure(List<String>, tail)

def refuse_loop(+canonical: String, pairs: List<(String & String)>, refused: List<String>) -> IO(List<String>):
  match pairs:
    case Nil{}: IO.pure(List<String>, refused)
    case (+session, +harness) <> rest: do IO<List<String>>:
      held : Maybe<U32> <- IO.try(Maybe<U32>, Lock.SessionLock.try_acquire(canonical, session))
      tail : List<String> <- refuse_loop(canonical, rest, Con{session, refused})
      refuse_emit(held, session, harness, tail)

def refuse_each(+db: String, pairs: List<(String & String)>, refused: List<String>) -> IO(List<String>):
  do IO<List<String>>:
    canonical : String <- IO.try(String, Lock.SessionLock.canonical(db))
    refuse_loop(canonical, pairs, refused)

def fork_both(+db: String, +chan: Chan(Event), fresh_serve: List<(String & String)>, fresh_refuse: List<(String & String)>, flying: List<Flight>, +refused: List<String>, failed: Bool, again: Bool -> List<Flight> -> List<String> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    forked : List<Flight> & Bool <- fork_each(db, chan, fresh_serve, flying, failed)
    (flying_now,failed_now)=forked
    refused_result : Result<&1,&1,U32 & String,List<String>> <- Store.capture(List<String>,refuse_each(db,fresh_refuse,refused))
    match refused_result:
      case Fail{(code,cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
        logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve refusal inspection failed: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
        again(True{},flying_now,refused)
      case Done{refused_now}: again(failed_now,flying_now,refused_now)

def fork_refusing(+db: String, +chan: Chan(Event), fresh_serve: List<(String & String)>, stripped_refuse: List<(String & String)> & List<String>, flying: List<Flight>, failed: Bool, again: Bool -> List<Flight> -> List<String> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match stripped_refuse:
    case (fresh_refuse, refused): fork_both(db, chan, fresh_serve, fresh_refuse, flying, refused, failed, again)

def fork_serving(+db: String, +chan: Chan(Event), stripped_serve: List<(String & String)> & List<Flight>, refuse: List<(String & String)>, refused: List<String>, failed: Bool, again: Bool -> List<Flight> -> List<String> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match stripped_serve:
    case (fresh_serve, flying): fork_refusing(db, chan, fresh_serve, strip_known(refused, refuse), flying, failed, again)

def fork_unrefused(+db: String, +chan: Chan(Event), stripped: List<(String & String)> & List<String>, refuse: List<(String & String)>, flying: List<Flight>, failed: Bool, again: Bool -> List<Flight> -> List<String> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match stripped:
    case (serve, refused): fork_serving(db, chan, strip_flight_known(flying, serve), refuse, refused, failed, again)

def fork_new(+db: String, +chan: Chan(Event), serve: List<(String & String)>, refuse: List<(String & String)>, flying: List<Flight>, refused: List<String>, failed: Bool, again: Bool -> List<Flight> -> List<String> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  fork_unrefused(db, chan, strip_known(refused, serve), refuse, flying, failed, again)

def fork_fresh(+db: String, +chan: Chan(Event), fresh: List<(String & String)> & List<(String & String)>, flying: List<Flight>, refused: List<String>, failed: Bool, again: Bool -> List<Flight> -> List<String> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match fresh:
    case (serve, refuse): fork_new(db, chan, serve, refuse, flying, refused, failed, again)

def kept(result: Result<&1,&1,U32 & String,Unit>, failed: Bool) -> IO(Bool):
  match result:
    case Done{unit}: IO.pure(Bool, failed)
    case Fail{error}: IO.pure(Bool, True{})

def release_guard(guard: U32, failed: Bool) -> IO(Bool):
  do IO<Bool>:
    result : Result<&1,&1,U32 & String,Unit> <- Lock.SessionLock.release(guard)
    kept(result, failed)

def close_guarded(handle: U32, guard: U32, failed: Bool) -> IO(Result<&1,&1,U32 & String,Unit>):
  match failed:
    case True{}: IO.pure(Result<&1,&1,U32 & String,Unit>,Fail{(1,"The serve recorded an owned task failure.")})
    case False{}: IO.pure(Result<&1,&1,U32 & String,Unit>,Done{Unit{}})

def task_completed(+db: String, handle: U32, guard: U32, +chan: Chan(Event), +session: String, +startedSeq: String, result: Result<&1,&1,U32 & String,Unit>, failed: Bool, flying: List<Flight>, refused: List<String>, again: Bool -> List<Flight> -> List<String> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match result:
    case Fail{(+code,+cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task " ++ session ++ " failed: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
      fresh : Result<&1,&1,U32 & String,List<(String & String)> & List<(String & String)>> <- Store.capture(List<(String & String)> & List<(String & String)>,snapshot(db))
      match fresh:
        case Fail{(read_code,read_cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
          noted : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task " ++ session ++ " could not inspect pending input: " ++ U32.show(read_code) ++ ": " ++ read_cause ++ "\n"))
          again(True{},flying,Con{session,without_id(refused,session)})
        case Done{snapshot_now}: do IO<Result<&1,&1,U32 & String,Unit>>:
          latest : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,"SELECT CASE WHEN " ++ owed_cursor_expr(session) ++ " > CAST(" ++ C.q(startedSeq) ++ " AS INTEGER) THEN 1 ELSE 0 END;")
          match latest:
            case Fail{(read_code,read_cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
              noted : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task " ++ session ++ " could not compare pending input: " ++ U32.show(read_code) ++ ": " ++ read_cause ++ "\n"))
              fork_fresh(db,chan,snapshot_now,flying,Con{session,without_id(refused,session)},True{},again)
            case Done{value}:
              match String.eq(Tx.trim_nl(value),"1"):
                case True{}: fork_fresh(db,chan,snapshot_now,flying,without_id(refused,session),True{},again)
                case False{}: fork_fresh(db,chan,snapshot_now,flying,Con{session,without_id(refused,session)},True{},again)
    case Done{unit}: do IO<Result<&1,&1,U32 & String,Unit>>:
      fresh : Result<&1,&1,U32 & String,List<(String & String)> & List<(String & String)>> <- Store.capture(List<(String & String)> & List<(String & String)>,snapshot(db))
      match fresh:
        case Fail{(read_code,read_cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
          noted : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task " ++ session ++ " could not inspect pending input: " ++ U32.show(read_code) ++ ": " ++ read_cause ++ "\n"))
          again(True{},flying,refused)
        case Done{snapshot_now}: fork_fresh(db,chan,snapshot_now,flying,refused,failed,again)

def settled_task_failed(result: Result<&1,&1,U32 & String,Unit>) -> IO(Bool):
  match result:
    case Done{unit}: IO.pure(Bool,False{})
    case Fail{(code,cause)}: do IO<Bool>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve task settled during coordinator close: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
      IO.pure(Bool,True{})

def relay_result_failed(result: Result<&1,&1,U32 & String,Event>) -> IO(Bool):
  match result:
    case Done{event}: IO.pure(Bool,False{})
    case Fail{(code,cause)}: do IO<Bool>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve completion relay failed: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
      IO.pure(Bool,True{})

def settled_relay_failed(result: Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Event>>) -> IO(Bool):
  match result:
    case Fail{(code,cause)}: do IO<Bool>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve relay join failed: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
      IO.pure(Bool,True{})
    case Done{inner}: relay_result_failed(inner)

def notice_event_failed(+cause: String, failed: Bool) -> IO(Bool):
  match String.is_empty(cause):
    case True{}: IO.pure(Bool,failed)
    case False{}: do IO<Bool>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Coordinator " ++ cause ++ "\n"))
      IO.pure(Bool,True{})

def join_flights(flying: List<Flight>, failed: Bool) -> IO(Bool):
  match flying:
    case Nil{}: IO.pure(Bool,failed)
    case Flight{session,relay_task} <> rest: do IO<Bool>:
      joined : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Event>> <- Store.capture(Result<&1,&1,U32 & String,Event>,IO.join(Result<&1,&1,U32 & String,Event>,relay_task))
      relay_failed : Bool <- settled_relay_failed(joined)
      join_flights(rest,Bool.or(failed,relay_failed))

@unsafe
def drain_received(handle: U32, guard: U32, chan: Chan(Event), flying: List<Flight>, failed: Bool, received: Maybe<&1,Event>, again: List<Flight> -> Bool -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match flying:
    case Nil{}: close_guarded(handle,guard,failed)
    case current <> rest:
      match received:
        case None{}: do IO<Result<&1,&1,U32 & String,Unit>>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("The coordinator event channel closed before its owned tasks reported completion.\n"))
          joined_failed : Bool <- join_flights(Con{current,rest},True{})
          close_guarded(handle,guard,joined_failed)
        case Some{event}:
          match event:
            case TaskDone{session,startedSeq,result}: do IO<Result<&1,&1,U32 & String,Unit>>:
              task_failed : Bool <- settled_task_failed(result)
              match take_flight(Con{current,rest},session):
                case (None{},remaining): again(remaining,True{})
                case (Some{relay_task},remaining): do IO<Result<&1,&1,U32 & String,Unit>>:
                  joined : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Event>> <- Store.capture(Result<&1,&1,U32 & String,Event>,IO.join(Result<&1,&1,U32 & String,Event>,relay_task))
                  relay_failed : Bool <- settled_relay_failed(joined)
                  again(remaining,Bool.or(Bool.or(failed,task_failed),relay_failed))
            case Committed{}: again(Con{current,rest},failed)
            case Gap{cause}: do IO<Result<&1,&1,U32 & String,Unit>>:
              notice_failed : Bool <- notice_event_failed(cause,failed)
              again(Con{current,rest},notice_failed)
            case Closed{cause}: do IO<Result<&1,&1,U32 & String,Unit>>:
              notice_failed : Bool <- notice_event_failed(cause,failed)
              again(Con{current,rest},notice_failed)


@unsafe
def drain_flying(+handle: U32, +guard: U32, +chan: Chan(Event), flying: List<Flight>, failed: Bool) -> IO(Result<&1,&1,U32 & String,Unit>):
  match flying:
    case Nil{}: close_guarded(handle,guard,failed)
    case current <> rest: do IO<Result<&1,&1,U32 & String,Unit>>:
      observed : Result<&1,&1,U32 & String,Maybe<&1,Event>> <- Store.capture(Maybe<&1,Event>,Chan.recv(Event,chan))
      match observed:
        case Fail{(code,cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("The coordinator could not read its owned completion: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
          closed : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,Chan.close(Event,chan))
          joined_failed : Bool <- join_flights(Con{current,rest},True{})
          close_guarded(handle,guard,joined_failed)
        case Done{received}:
          drain_received(handle,guard,chan,Con{current,rest},failed,received,flying_next => failed_next => drain_flying(handle,guard,chan,flying_next,failed_next))

# TaskDone releases the in-flight entry and replays pending input. A failed
# session prints its actual cause. Input committed while that task was flying
# is reconsidered from its sequence; the same attempted input awaits explicit
# coordinator guidance. Committed and Gap replay the current snapshot.
# Closed releases the coordinator role and closes its subscription.
@unsafe
def on_event(+db: String, handle: U32, guard: U32, +chan: Chan(Event), event: Event, failed: Bool, flying: List<Flight>, refused: List<String>, again: Bool -> List<Flight> -> List<String> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match event:
    case TaskDone{+session, startedSeq, result}:
      match take_flight(flying,session):
        case (None{},remaining): do IO<Result<&1,&1,U32 & String,Unit>>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve received a completion without an owned relay for " ++ session ++ ".\n"))
          task_completed(db,handle,guard,chan,session,startedSeq,result,True{},remaining,refused,again)
        case (Some{relay_task},remaining): do IO<Result<&1,&1,U32 & String,Unit>>:
          joined : Result<&1,&1,U32 & String,Result<&1,&1,U32 & String,Event>> <- Store.capture(Result<&1,&1,U32 & String,Event>,IO.join(Result<&1,&1,U32 & String,Event>,relay_task))
          relay_failed : Bool <- settled_relay_failed(joined)
          task_completed(db,handle,guard,chan,session,startedSeq,result,Bool.or(failed,relay_failed),remaining,refused,again)
    case Committed{}: do IO<Result<&1,&1,U32 & String,Unit>>:
      fresh : Result<&1,&1,U32 & String,List<(String & String)> & List<(String & String)>> <- Store.capture(List<(String & String)> & List<(String & String)>,snapshot(db))
      match fresh:
        case Fail{(code,cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve could not inspect committed input: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
          again(True{},flying,refused)
        case Done{rows}: fork_fresh(db,chan,rows,flying,Nil{},failed,again)
    case Gap{cause}: do IO<Result<&1,&1,U32 & String,Unit>>:
      notice_failed : Bool <- notice_event_failed(cause,failed)
      fresh : Result<&1,&1,U32 & String,List<(String & String)> & List<(String & String)>> <- Store.capture(List<(String & String)> & List<(String & String)>,snapshot(db))
      match fresh:
        case Fail{(code,cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
          logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("Serve could not inspect changed input: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
          again(True{},flying,refused)
        case Done{rows}: fork_fresh(db,chan,rows,flying,Nil{},notice_failed,again)
    case Closed{cause}: do IO<Result<&1,&1,U32 & String,Unit>>:
      notice_failed : Bool <- notice_event_failed(cause,failed)
      drain_flying(handle, guard, chan, flying, notice_failed)

def dispatch_maybe(db: String, handle: U32, guard: U32, chan: Chan(Event), failed: Bool, flying: List<Flight>, refused: List<String>, event: Maybe<&1,Event>, again: Bool -> List<Flight> -> List<String> -> IO(Result<&1,&1,U32 & String,Unit>)) -> IO(Result<&1,&1,U32 & String,Unit>):
  match event:
    case None{}: do IO<Result<&1,&1,U32 & String,Unit>>:
      logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("The serve event channel closed; the serve exits.\n"))
      drain_flying(handle, guard, chan, flying, True{})
    case Some{ev}: on_event(db, handle, guard, chan, ev, failed, flying, refused, again)

# The main loop blocks only on the shared event channel. The drive itself is
# the only self-recursive definition; every handler above is ordered before
# its callers and the loop state travels as three separate values through one
# affine continuation.
@unsafe
def drive(+db: String, +handle: U32, +guard: U32, +chan: Chan(Event), failed: Bool, flying: List<Flight>, refused: List<String>) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    observed : Result<&1,&1,U32 & String,Maybe<&1,Event>> <- Store.capture(Maybe<&1,Event>,Chan.recv(Event,chan))
    match observed:
      case Fail{(code,cause)}: do IO<Result<&1,&1,U32 & String,Unit>>:
        logged : Result<&1,&1,U32 & String,Unit> <- Store.capture(Unit,IO.write("The coordinator could not read an event: " ++ U32.show(code) ++ ": " ++ cause ++ "\n"))
        drain_flying(handle,guard,chan,flying,True{})
      case Done{event}:
        dispatch_maybe(db, handle, guard, chan, failed, flying, refused, event, failed_next => flying_next => refused_next => drive(db, handle, guard, chan, failed_next, flying_next, refused_next))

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

def drive_new(+db: String, +handle: U32, +guard: U32, +chan: Chan(Event), failed: Bool, fresh: List<(String & String)> & List<(String & String)>) -> IO(Result<&1,&1,U32 & String,Unit>):
  do IO<Result<&1,&1,U32 & String,Unit>>:
    armed : Result<&1,&1,U32 & String,Chan(Result<&1,&1,U32 & String,Event>)> <- arm(db, handle, chan)
    match armed:
      case Fail{(code,cause)}: close_initial(handle,guard,code,"Coordinator notice waiter failed to start: " ++ cause)
      case Done{waiter_task}: do IO<Result<&1,&1,U32 & String,Unit>>:
        driven : Result<&1,&1,U32 & String,Unit> <- fork_fresh(db, chan, fresh, Nil{}, Nil{}, failed, failed_next => flying_next => refused_next => drive(db, handle, guard, chan, failed_next, flying_next, refused_next))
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
                case Fail{(code,cause)}: close_initial(handle,guard,code,"The initial coordinator snapshot failed: " ++ cause)
                case Done{rows}: drive_new(db,handle,guard,chan,False{},rows)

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
