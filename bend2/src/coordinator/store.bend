import Base
import ../host/sqlite.bend as DB
import ../host/instance.bend as Custody
import ../coordinator/commands.bend as C
import ../git/text.bend as Tx
import ../coordinator/message-status.bend as MessageStatus

def accepted(saved: String, stopped: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  match stopped:
    case True{}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,"Session is terminally stopped; input was not committed. Read its session and retained inbox, or recruit a new session.")})
    case False{}: IO.pure(Result<&1,&1,U32 & String,String>,Done{saved})

# The caller drives delivery after the committed admission is accepted.
def route_accepted(+saved: String, denied: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  match denied:
    case True{}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,saved)})
    case False{}: accepted(saved,Tx.starts_with(saved,"{\"error\":\"session-stopped\""))

def naming_refused(+saved: String) -> Bool:
  Bool.or(Tx.starts_with(saved,"{\"error\":\"attach-parent-conflict\""),
    Bool.or(Tx.starts_with(saved,"{\"error\":\"native-request-id-conflict\""),
      Bool.or(Tx.starts_with(saved,"{\"error\":\"invalid-role\""),
        Bool.or(Tx.starts_with(saved,"{\"error\":\"section-refused\""),
          Bool.or(Tx.starts_with(saved,"{\"error\":\"ensemble-owner-conflict\""),
            Bool.or(Tx.starts_with(saved,"{\"error\":\"ensemble-member-refused\""),
              Bool.or(Tx.starts_with(saved,"{\"error\":\"succession-refused\""),
                Tx.starts_with(saved,"{\"error\":\"report-recipient-missing\""))))))))

def refused(+saved: String) -> Bool:
  Bool.or(Bool.or(naming_refused(saved),Tx.starts_with(saved,"{\"error\":\"knowledge-promotion-refused\"")),
    Bool.or(Tx.starts_with(saved,"{\"error\":\"player-assignment-conflict\""),
      Bool.or(Tx.starts_with(saved,"{\"error\":\"message-route-denied\""),
        Bool.or(Tx.starts_with(saved,"{\"error\":\"invalid-endpoint\""),
          Bool.or(Tx.starts_with(saved,"{\"error\":\"message-id-conflict\""),
            Bool.or(Tx.starts_with(saved,"{\"error\":\"relation-id-conflict\""),
              Bool.or(Tx.starts_with(saved,"{\"error\":\"finding-id-conflict\""),
                Bool.or(Tx.starts_with(saved,"{\"error\":\"knowledge-notice-conflict\""),
                  Bool.or(Tx.starts_with(saved,"{\"error\":\"promotion-id-conflict\""),
                    Tx.starts_with(saved,"{\"error\":\"promotion-notice-conflict\""))))))))))

# Change-publication contract for the coordinator queue. The projection
# installer runs before the writer's own transaction begins; the committed
# cursor publishes only after that transaction commits. A rolled-back
# transaction never reaches publication, and a publication failure is not a
# transaction rollback: the commit stands and the generation-gap resync
# covers the missed notice.
#
# Preflight installs the app schema and the canonical native_changes
# projection before the writer's own transaction begins. The host installer
# runs the schema text, then its own projection array, in one transaction,
# so a fresh database converges atomically and later commits pay existence
# checks. Installation lives with the host owner; this call site carries
# no copy of the projection text.
def refusal_recovery_sql() -> String:
  "CREATE TABLE IF NOT EXISTS refusal_recoveries("
  ++ "id TEXT PRIMARY KEY,"
  ++ "source TEXT NOT NULL,"
  ++ "conductor TEXT,"
  ++ "instruction TEXT,"
  ++ "harness TEXT,"
  ++ "model TEXT,"
  ++ "initial_turn TEXT,"
  ++ "initial_refusal TEXT,"
  ++ "status TEXT,"
  ++ "cause TEXT,"
  ++ "report TEXT,"
  ++ "created TEXT DEFAULT CURRENT_TIMESTAMP);"

def refusal_attempt_sql() -> String:
  "CREATE TABLE IF NOT EXISTS refusal_attempts("
  ++ "id TEXT PRIMARY KEY,"
  ++ "recovery TEXT NOT NULL,"
  ++ "stage TEXT,"
  ++ "ordinal INTEGER,"
  ++ "session TEXT NOT NULL,"
  ++ "instruction TEXT,"
  ++ "refusal_description TEXT,"
  ++ "status TEXT,"
  ++ "turn TEXT,"
  ++ "round TEXT,"
  ++ "message TEXT,"
  ++ "created TEXT DEFAULT CURRENT_TIMESTAMP);"

def ensure_refusal_schema(+db: String) -> IO(Unit):
  do IO<Unit>:
    empty : String <- IO.try(String,DB.Sql.query(db,refusal_recovery_sql()))
    made : String <- IO.try(String,DB.Sql.query(db,refusal_attempt_sql()))
    IO.pure(Unit,Unit{})

def ensure_before_begin(+db: String) -> IO(Unit):
  do IO<Unit>:
    ensured : String <- IO.try(String,DB.Sql.ensure_projection(db,C.schema()))
    recovery : Unit <- ensure_refusal_schema(db)
    IO.pure(Unit,Unit{})

law ensure_before_begin_installs_through_the_canonical_installer:
  for +db: String
  {ensure_before_begin(db) == (do IO<Unit>:
    ensured : String <- IO.try(String,DB.Sql.ensure_projection(db,C.schema()))
    recovery : Unit <- ensure_refusal_schema(db)
    IO.pure(Unit,Unit{})) : IO(Unit)}

def ensure_before_begin_installs_through_the_canonical_installer(db):
  {==}

def high_water_sql() -> String:
  "SELECT CAST(coalesce(max(change_id),0) AS TEXT) FROM native_changes;"

def read_high_water(db: String) -> IO(Result<&1,&1,U32 & String,String>):
  DB.Sql.query(db,high_water_sql())

def publish_water(db: String, water: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,Unit>):
  match water:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,Unit>,Done{Unit{}})
    case Done{+cursor}: Custody.Instance.publish_commit_mode(db,Tx.trim_nl(cursor),1)

def publish_result(saved: String, published: Result<&1,&1,U32 & String,Unit>) -> Result<&1,&1,U32 & String,String>:
  match published:
    case Fail{error}: Fail{error}
    case Done{unit}: Done{saved}

def publish_committed(+db: String, +saved: String, report_startup: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    water : Result<&1,&1,U32 & String,String> <- read_high_water(db)
    published : Result<&1,&1,U32 & String,Unit> <- publish_water(db,water)
    IO.pure(Result<&1,&1,U32 & String,String>,Bool.pick(Result<&1,&1,U32 & String,String>,report_startup,publish_result(saved,published),Done{saved}))

def publish_after_commit_mode(db: String, committed: Result<&1,&1,U32 & String,String>, report_startup: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  match committed:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
    case Done{+saved}: publish_committed(db,saved,report_startup)

def publish_after_commit(db: String, committed: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  publish_after_commit_mode(db,committed,False{})

# Preflight installation takes BEGIN IMMEDIATE when the projection is stale, so
# it can meet a held write lock too. Its failure reaches the caller's result,
# where a busy answer goes through the same retry as the command (#1054 review,
# item 2).
def transact_ensured_mode(+db: String, sql: String, ensured: Result<&1,&1,U32 & String,String>, report_startup: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  match ensured:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
    case Done{installed}: do IO<Result<&1,&1,U32 & String,String>>:
      committed : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,sql)
      publish_after_commit_mode(db,committed,report_startup)

def transact_ensured(+db: String, sql: String, ensured: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  transact_ensured_mode(db,sql,ensured,False{})

def transact_sql(+db: String, sql: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    ensured : Result<&1,&1,U32 & String,String> <- DB.Sql.ensure_projection(db,C.schema())
    transact_ensured(db,sql,ensured)

law rolled_back_transaction_publishes_nothing:
  for db: String
  {publish_after_commit(db,Fail{(2,"commit failed")}) == IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,"commit failed")}) : IO(Result<&1,&1,U32 & String,String>)}

def rolled_back_transaction_publishes_nothing(db):
  {==}

def committed(result: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
    case Done{+saved}: route_accepted(saved,refused(saved))

# The single statement a commit runs: schema, command SQL, one transaction.
def commit_sql(command: C.Command) -> String:
  "BEGIN IMMEDIATE;" ++ C.schema() ++ C.sql(command) ++ "COMMIT;"

def commit(db: String, command: C.Command) -> IO(Result<&1, &1, U32 & String, String>):
  transact_sql(db,commit_sql(command))

def message_shape(command: C.Command) -> U32:
  match command:
    case C.Pretty{inner}: message_shape(inner)
    case C.Delivery{id}: 2
    case C.InputDetail{id}: 3
    case C.Pending{}: 1
    case C.PendingIndex{}: 1
    case C.Inbox{id}: 1
    case C.InboxIndex{id}: 1
    case C.Outbox{id}: 1
    case C.MessageIndex{inbox,condition,state}: 1
    case other: 0

def message_projection_value(+saved: String, shape: U32, known: Bool, status: String) -> String:
  match shape:
    case 1: "SELECT coalesce(json_group_array(json(item)),'[]') FROM (SELECT json_patch(j.value,json_object('nativeInputStatus'," ++ status ++ ")) AS item FROM json_each(" ++ C.q(saved) ++ ") j ORDER BY CAST(j.key AS INTEGER));"
    case 2: "SELECT json_patch(j.value,json_object('nativeInputStatus'," ++ status ++ ")) FROM (SELECT " ++ C.q(Tx.trim_nl(saved)) ++ " AS value) j;"
    case 3:
      Bool.pick(String,known,MessageStatus.decorate_detail_sql(saved),"SELECT json_set(" ++ C.q(Tx.trim_nl(saved)) ++ ",'$.message.nativeInputStatus',json_object('delivered','unrecorded','read','unrecorded','attempts',json('[]')),'$.attemptRelation',json_object('status','unrecorded','attempts',json('[]')));")
    case other: ""

def message_projection(saved: String, shape: U32, +known: Bool) -> String:
  message_projection_value(saved,shape,known,Bool.pick(String,known,MessageStatus.projection("json_extract(j.value,'$.id')"),"json_object('delivered','unrecorded','read','unrecorded','attempts',json('[]'))"))

def message_read_result(+db: String, +shape: U32, result: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
    case Done{+saved}:
      Bool.pick(IO(Result<&1,&1,U32 & String,String>),Bool.or(U32.is_eq(shape,0),String.is_empty(saved)),IO.pure(Result<&1,&1,U32 & String,String>,Done{saved}),
        (do IO<Result<&1,&1,U32 & String,String>>:
          exists : String <- IO.try(String,DB.Sql.read(db,MessageStatus.present_sql()))
          DB.Sql.read(db,message_projection(saved,shape,String.eq(exists,"1\n")))))

def read(+db: String, +command: C.Command) -> IO(Result<&1, &1, U32 & String, String>):
  do IO<Result<&1, &1, U32 & String, String>>:
    ensured : Unit <- ensure_before_begin(db)
    result : Result<&1,&1,U32 & String,String> <- DB.Sql.read(db,C.sql(command))
    message_read_result(db,message_shape(command),result)

def apply(db: String, command: C.Command) -> IO(Result<&1, &1, U32 & String, String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    result : Result<&1,&1,U32 & String,String> <- commit(db,command)
    committed(result)

# The command has committed when the owner is started for publication. Its
# startup failure reaches this CLI result directly, outside the SQL busy retry.
def apply_cli(+db: String, command: C.Command) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    ensured : Result<&1,&1,U32 & String,String> <- DB.Sql.ensure_projection(db,C.schema())
    result : Result<&1,&1,U32 & String,String> <- transact_ensured_mode(db,commit_sql(command),ensured,True{})
    committed(result)

# SQLITE_BUSY (5) and SQLITE_LOCKED (6) mean the connection's busy handler gave
# up on a lock another connection held; the transaction committed nothing.
def busy(+code: U32) -> Bool:
  Bool.or(U32.is_eq(code,5),U32.is_eq(code,6))

# The busy step of a store retry loop. It receives the loop and its arguments
# unapplied and matches the result first, so a law that reaches a store write
# compares this call without unfolding the loop: the checker unfolds a saturated
# call, including one under a lambda, and an @unsafe loop never ends that.
def busy_command_again(result: Result<&1,&1,U32 & String,String>, again: (@+db: String -> @+command: C.Command -> IO(Result<&1,&1,U32 & String,String>)), +db: String, +command: C.Command) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{(+code,+text)}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),busy(code),again(db,command),IO.pure(Result<&1,&1,U32 & String,String>,Fail{(code,text)}))
    case Done{saved}: IO.pure(Result<&1,&1,U32 & String,String>,Done{saved})

def busy_sql_again(result: Result<&1,&1,U32 & String,String>, again: (@+db: String -> @+sql: String -> IO(Result<&1,&1,U32 & String,String>)), +db: String, +sql: String) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{(+code,+text)}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),busy(code),again(db,sql),IO.pure(Result<&1,&1,U32 & String,String>,Fail{(code,text)}))
    case Done{saved}: IO.pure(Result<&1,&1,U32 & String,String>,Done{saved})

# Applies a command whose statements are idempotent, again after each busy
# answer, until the store commits it or reports another failure. Each attempt
# waits in the busy handler first. The native observer records frames through
# it: a busy write had stopped the span read, and turn 225958 of
# compiler-crash-1017-opus-20261022 ended 'without a native result' although
# its native turn finished (#1054, instance B2).
@unsafe
def apply_through_busy(+db: String, +command: C.Command) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    result : Result<&1,&1,U32 & String,String> <- apply(db,command)
    busy_command_again(result,apply_through_busy,db,command)

# The same retry for a statement the caller already built. The observer's
# read-mark and native-request writes use it, so a busy answer leaves the span
# position and checkpoint where they were and the span read continues once the
# write commits (#1275).
@unsafe
def transact_through_busy(+db: String, +sql: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    result : Result<&1,&1,U32 & String,String> <- transact_sql(db,sql)
    busy_sql_again(result,transact_through_busy,db,sql)

@unsafe
def query_through_busy(+db: String, +sql: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    result : Result<&1,&1,U32 & String,String> <- DB.Sql.query(db,sql)
    busy_sql_again(result,query_through_busy,db,sql)


# Wake-claim transitions for issue #685. The table is owned by this module:
# every writer ensures it with the canonical definition first, so a fresh
# database needs no schema-layer registration. Claimed only while holding
# the session lock, after re-reading a nonzero pending count: holding the
# lock proves no live owner exists, so the write is a safe takeover and a
# dead owner never suppresses the wake. The owner names the message the
# obligation hands over; the generation fences takeovers so a late finisher
# can never mistake an older write for the live row. Released to unclaimed
# only by a lock holder when no input is owed and no retained attempt is
# recorded live. Deleted when a recorded read clears every owed input, or
# when an admitted stop resolves the obligation.
# The drain-deferred row remains as an inactive generation high-water after a
# sweep clears it. This prevents a delayed worker from matching a later deferral.
def claim_schema_sql() -> String:
  "CREATE TABLE IF NOT EXISTS wake_claims (session TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id), state TEXT NOT NULL DEFAULT 'claimed', owner TEXT NOT NULL DEFAULT '', generation INTEGER NOT NULL DEFAULT 0);"
  ++ "CREATE TABLE IF NOT EXISTS wake_claim_tickets (session TEXT NOT NULL REFERENCES sessions(id), directory TEXT NOT NULL, owner TEXT NOT NULL, generation INTEGER NOT NULL, PRIMARY KEY(session,directory));"
  ++ "CREATE TABLE IF NOT EXISTS drain_deferred (session TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id), generation INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)));"
  ++ "INSERT OR IGNORE INTO drain_deferred(session,generation,active) SELECT session,generation,1 FROM wake_claims WHERE state='drain-deferred';"

def claim_sql(+session: String, +owner: String) -> String:
  "INSERT OR REPLACE INTO wake_claims(session,state,owner,generation) VALUES(" ++ C.q(session) ++ ",'claimed'," ++ C.q(owner) ++ ",coalesce((SELECT generation FROM wake_claims WHERE session=" ++ C.q(session) ++ "),0)+1);"

# A release names the exact row it settles: the owner and generation written
# at admission, read back under the same held lock. A delete that names a
# stale ticket removes nothing, so a late settler can never clear a newer
# owner's row that a read, a stop, or a takeover left behind.
def release_ticket_sql(+session: String, +owner: String, +generation: String) -> String:
  "DELETE FROM wake_claims WHERE session=" ++ C.q(session) ++ " AND owner=" ++ C.q(owner) ++ " AND generation=CAST(" ++ C.q(generation) ++ " AS INTEGER);"

# The durable ticket names the admission one attempt recorded: the session,
# the attempt directory and the owner and generation the claim carried when
# that attempt was admitted. A later recovery settles that exact ticket under
# the session guard; a newer claim has another owner or generation and is
# preserved.
def retain_ticket_sql(+session: String, +directory: String, +owner: String, +generation: String) -> String:
  "INSERT OR REPLACE INTO wake_claim_tickets(session,directory,owner,generation) VALUES(" ++ C.q(session) ++ "," ++ C.q(directory) ++ "," ++ C.q(owner) ++ ",CAST(" ++ C.q(generation) ++ " AS INTEGER));"

def ticket_sql(+session: String, +directory: String) -> String:
  "SELECT coalesce((SELECT owner || char(9) || generation FROM wake_claim_tickets WHERE session=" ++ C.q(session) ++ " AND directory=" ++ C.q(directory) ++ "),'');"

# The ticket row is removed when the exact claim is released or the attempt is
# acknowledged, so a settled attempt leaves no row behind.
def delete_ticket_sql(+session: String, +directory: String) -> String:
  "DELETE FROM wake_claim_tickets WHERE session=" ++ C.q(session) ++ " AND directory=" ++ C.q(directory) ++ ";"

# A start that a draining instance owner refused keeps its wake obligation as a
# distinct state of the existing claim row (#1399). The update names the exact
# owner and generation the deferring receiver read under its session lock, so a
# newer claim is never changed. wake_held reads only the 'claimed' state, so a
# deferred row is not held and the next wake driver launches the owed message;
# that driver's claim writes 'claimed' with the next generation.
def defer_claim_sql(+session: String, +owner: String, +generation: String) -> String:
  "BEGIN IMMEDIATE;"
  ++ "UPDATE wake_claims SET state='drain-deferred' WHERE session=" ++ C.q(session) ++ " AND owner=" ++ C.q(owner) ++ " AND generation=CAST(" ++ C.q(generation) ++ " AS INTEGER);"
  ++ "INSERT INTO drain_deferred(session,generation,active) SELECT " ++ C.q(session) ++ ",1,1 WHERE changes()=1 ON CONFLICT(session) DO UPDATE SET generation=generation+1,active=1;"
  ++ "COMMIT;"

def deferred_sessions_sql() -> String:
  "SELECT hex(session) || char(9) || generation FROM drain_deferred WHERE active=1 ORDER BY session;"

def deferred_record_sql(+session: String) -> String:
  "SELECT coalesce((SELECT CAST(generation AS TEXT) FROM drain_deferred WHERE session=" ++ C.q(session) ++ " AND active=1),'');"

def clear_drain_deferred_sql(+session: String, +generation: String) -> String:
  "UPDATE drain_deferred SET active=0 WHERE session=" ++ C.q(session) ++ " AND generation=CAST(" ++ C.q(generation) ++ " AS INTEGER) AND active=1;"

# Stale execution metadata recovery. When host custody observes the recorded
# attempt dead, the takeover marks its row exited with a fixed owner-death
# marker instead of trusting its phase. The row's exit code stays in the
# attempt directory's status file; the marker only records how the row died.
# The phase guard keeps the write idempotent.
def record_owner_death_sql(+session: String) -> String:
  "UPDATE executions SET phase='exited',status='owner-death' WHERE session=" ++ C.q(session) ++ " AND phase<>'exited';"

# The recorded retained attempt that may still hold live custody. A terminal
# start failure has no native birth, so no recovery invocation can attach to
# it; the next admission replaces the row and starts a fresh attempt. Other
# exited attempts still pass this selection because their keeper may hold an
# unacknowledged checkpoint that recovery must observe first.
def recorded_retained_sql(+session: String) -> String:
  "SELECT coalesce((SELECT directory FROM executions WHERE session=" ++ C.q(session) ++ " AND mode='retained' AND NOT (phase='exited' AND status='start failed')),'');"

# Absent-tolerant claim read. SQLite resolves every named table when it
# prepares a statement, so one statement cannot guard on sqlite_master and
# read the guarded table at once. The read is two steps: presence check, then
# the value read only when the table exists. Empty string when the table is
# missing or no row exists, otherwise the recorded state.
def claim_state_present_sql() -> String:
  "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='wake_claims';"

def claim_state_value_sql(+session: String) -> String:
  "SELECT coalesce((SELECT state FROM wake_claims WHERE session=" ++ C.q(session) ++ "),'');"

def read_claim_when_present(+db: String, +session: String, present: Bool) -> IO(String):
  match present:
    case False{}: IO.pure(String,"")
    case True{}: IO.try(String,DB.Sql.query(db,claim_state_value_sql(session)))

def claim_state(+db: String, +session: String) -> IO(String):
  do IO<String>:
    present : String <- IO.try(String,DB.Sql.query(db,claim_state_present_sql()))
    state : String <- read_claim_when_present(db,session,String.eq(present,"1\n"))
    IO.pure(String,state)

# Absent-tolerant ticket reads. Empty owner and zero generation when the table
# is missing or no row exists, otherwise the recorded admission identity. The
# settler reads both under its held lock and releases only the exact row.
def claim_owner_value_sql(+session: String) -> String:
  "SELECT coalesce((SELECT owner FROM wake_claims WHERE session=" ++ C.q(session) ++ "),'');"

def claim_generation_value_sql(+session: String) -> String:
  "SELECT coalesce((SELECT generation FROM wake_claims WHERE session=" ++ C.q(session) ++ "),0);"

def read_claim_owner_when_present(+db: String, +session: String, present: Bool) -> IO(String):
  match present:
    case False{}: IO.pure(String,"")
    case True{}: IO.try(String,DB.Sql.query(db,claim_owner_value_sql(session)))

def read_claim_generation_when_present(+db: String, +session: String, present: Bool) -> IO(String):
  match present:
    case False{}: IO.pure(String,"0\n")
    case True{}: IO.try(String,DB.Sql.query(db,claim_generation_value_sql(session)))

def claim_owner(+db: String, +session: String) -> IO(String):
  do IO<String>:
    present : String <- IO.try(String,DB.Sql.query(db,claim_state_present_sql()))
    owner : String <- read_claim_owner_when_present(db,session,String.eq(present,"1\n"))
    IO.pure(String,owner)

def claim_generation(+db: String, +session: String) -> IO(String):
  do IO<String>:
    present : String <- IO.try(String,DB.Sql.query(db,claim_state_present_sql()))
    generation : String <- read_claim_generation_when_present(db,session,String.eq(present,"1\n"))
    IO.pure(String,generation)

def claim(+db: String, session: String, owner: String) -> IO(Unit):
  do IO<Unit>:
    ensured : String <- IO.try(String,DB.Sql.query(db,claim_schema_sql()))
    claimed : String <- IO.try(String,DB.Sql.query(db,claim_sql(session,owner)))
    IO.pure(Unit,Unit{})

def release_ticket(+db: String, session: String, owner: String, generation: String) -> IO(Unit):
  do IO<Unit>:
    ensured : String <- IO.try(String,DB.Sql.query(db,claim_schema_sql()))
    released : String <- IO.try(String,DB.Sql.query(db,release_ticket_sql(session,owner,Tx.trim_nl(generation))))
    IO.pure(Unit,Unit{})

def defer_claim(+db: String, session: String, owner: String, generation: String) -> IO(Unit):
  do IO<Unit>:
    ensured : String <- IO.try(String,DB.Sql.query(db,claim_schema_sql()))
    deferred : String <- IO.try(String,DB.Sql.query(db,defer_claim_sql(session,owner,Tx.trim_nl(generation))))
    IO.pure(Unit,Unit{})

def deferred_sessions(+db: String) -> IO(String):
  do IO<String>:
    ensured : String <- IO.try(String,DB.Sql.query(db,claim_schema_sql()))
    IO.try(String,DB.Sql.query(db,deferred_sessions_sql()))

def deferred_record(+db: String, +session: String) -> IO(String):
  do IO<String>:
    ensured : String <- IO.try(String,DB.Sql.query(db,claim_schema_sql()))
    IO.try(String,DB.Sql.query(db,deferred_record_sql(session)))

def clear_drain_deferred(+db: String, session: String, generation: String) -> IO(Unit):
  do IO<Unit>:
    ensured : String <- IO.try(String,DB.Sql.query(db,claim_schema_sql()))
    removed : String <- IO.try(String,DB.Sql.query(db,clear_drain_deferred_sql(session,Tx.trim_nl(generation))))
    IO.pure(Unit,Unit{})

def retain_ticket(+db: String, +session: String, +directory: String, +owner: String, +generation: String) -> IO(Unit):
  do IO<Unit>:
    ensured : String <- IO.try(String,DB.Sql.query(db,claim_schema_sql()))
    saved : String <- IO.try(String,DB.Sql.query(db,retain_ticket_sql(session,directory,owner,Tx.trim_nl(generation))))
    IO.pure(Unit,Unit{})

def ticket(+db: String, +session: String, +directory: String) -> IO(String):
  do IO<String>:
    ensured : String <- IO.try(String,DB.Sql.query(db,claim_schema_sql()))
    saved : String <- IO.try(String,DB.Sql.query(db,ticket_sql(session,directory)))
    IO.pure(String,Tx.trim_nl(saved))

def delete_ticket(+db: String, +session: String, +directory: String) -> IO(Unit):
  do IO<Unit>:
    ensured : String <- IO.try(String,DB.Sql.query(db,claim_schema_sql()))
    removed : String <- IO.try(String,DB.Sql.query(db,delete_ticket_sql(session,directory)))
    IO.pure(Unit,Unit{})

def record_owner_death(db: String, session: String) -> IO(Unit):
  do IO<Unit>:
    recorded : String <- IO.try(String,DB.Sql.query(db,record_owner_death_sql(session)))
    IO.pure(Unit,Unit{})

law claim_sql_writes_a_claimed_row:
  for session: String
  for owner: String
  {claim_sql(session,owner) == "INSERT OR REPLACE INTO wake_claims(session,state,owner,generation) VALUES(" ++ C.q(session) ++ ",'claimed'," ++ C.q(owner) ++ ",coalesce((SELECT generation FROM wake_claims WHERE session=" ++ C.q(session) ++ "),0)+1);" : String}

def claim_sql_writes_a_claimed_row(session,owner):
  {==}

law claim_schema_creates_the_claim_table:
  {claim_schema_sql() == "CREATE TABLE IF NOT EXISTS wake_claims (session TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id), state TEXT NOT NULL DEFAULT 'claimed', owner TEXT NOT NULL DEFAULT '', generation INTEGER NOT NULL DEFAULT 0);" ++ "CREATE TABLE IF NOT EXISTS wake_claim_tickets (session TEXT NOT NULL REFERENCES sessions(id), directory TEXT NOT NULL, owner TEXT NOT NULL, generation INTEGER NOT NULL, PRIMARY KEY(session,directory));" ++ "CREATE TABLE IF NOT EXISTS drain_deferred (session TEXT PRIMARY KEY NOT NULL REFERENCES sessions(id), generation INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)));" ++ "INSERT OR IGNORE INTO drain_deferred(session,generation,active) SELECT session,generation,1 FROM wake_claims WHERE state='drain-deferred';" : String}

def claim_schema_creates_the_claim_table():
  {==}

law release_names_the_exact_admission_ticket:
  for session: String
  for owner: String
  for generation: String
  {release_ticket_sql(session,owner,generation) == "DELETE FROM wake_claims WHERE session=" ++ C.q(session) ++ " AND owner=" ++ C.q(owner) ++ " AND generation=CAST(" ++ C.q(generation) ++ " AS INTEGER);" : String}

def release_names_the_exact_admission_ticket(session,owner,generation):
  {==}

law defer_names_the_exact_claim_generation:
  for +session: String
  for +owner: String
  for +generation: String
  {defer_claim_sql(session,owner,generation) == "BEGIN IMMEDIATE;" ++ "UPDATE wake_claims SET state='drain-deferred' WHERE session=" ++ C.q(session) ++ " AND owner=" ++ C.q(owner) ++ " AND generation=CAST(" ++ C.q(generation) ++ " AS INTEGER);" ++ "INSERT INTO drain_deferred(session,generation,active) SELECT " ++ C.q(session) ++ ",1,1 WHERE changes()=1 ON CONFLICT(session) DO UPDATE SET generation=generation+1,active=1;" ++ "COMMIT;" : String}

def defer_names_the_exact_claim_generation(session,owner,generation):
  {==}

law the_sweep_reads_only_deferred_claims:
  {deferred_sessions_sql() == "SELECT hex(session) || char(9) || generation FROM drain_deferred WHERE active=1 ORDER BY session;" : String}

def the_sweep_reads_only_deferred_claims():
  {==}

law the_sweep_backfills_legacy_deferred_claims:
  {String.contains(claim_schema_sql(),"INSERT OR IGNORE INTO drain_deferred(session,generation,active) SELECT session,generation,1 FROM wake_claims WHERE state='drain-deferred';") == True{} : Bool}

def the_sweep_backfills_legacy_deferred_claims():
  {==}

law clearing_a_deferred_generation_retains_its_high_water:
  for +session: String
  for +generation: String
  {clear_drain_deferred_sql(session,generation) == "UPDATE drain_deferred SET active=0 WHERE session=" ++ C.q(session) ++ " AND generation=CAST(" ++ C.q(generation) ++ " AS INTEGER) AND active=1;" : String}

def clearing_a_deferred_generation_retains_its_high_water(session,generation):
  {==}

law release_inserts_no_row:
  for session: String
  for owner: String
  for generation: String
  {Tx.starts_with(release_ticket_sql(session,owner,generation),"INSERT") == False{} : Bool}

def release_inserts_no_row(session,owner,generation):
  {==}

law owner_death_marks_only_unexited_attempts:
  for session: String
  {record_owner_death_sql(session) == "UPDATE executions SET phase='exited',status='owner-death' WHERE session=" ++ C.q(session) ++ " AND phase<>'exited';" : String}

def owner_death_marks_only_unexited_attempts(session):
  {==}

law claim_and_release_are_distinct_transitions:
  for session: String
  for owner: String
  for generation: String
  {String.eq(claim_sql(session,owner),release_ticket_sql(session,owner,generation)) == False{} : Bool}

def claim_and_release_are_distinct_transitions(session,owner,generation):
  {==}

law missing_claim_table_reads_empty:
  for db: String
  for session: String
  {read_claim_when_present(db,session,False{}) == IO.pure(String,"") : IO(String)}

def missing_claim_table_reads_empty(db,session):
  {==}
