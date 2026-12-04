import Base
import ../coordinator/commands.bend as C
import ./store.bend as Store
import ./delivery.bend as Delivery
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx

# Urgent messages. The urgent verb stores an urgent message from a session to
# its current coordinator under the identity urgent:1:KEY. Each later delivery
# of the same message is a new message urgent:N:KEY of kind urgent with the
# original sender and body, addressed to the next level. The level that holds
# the message is the recipient of its highest N.
#
# The holder passes the message to its own current coordinator when no session
# that held it has sent the original sender a message after its own delivery,
# the next level has not held it yet, and either the holder cannot run (its
# blocked cause is not empty) or an attempt of the holder exited after the
# holder's first read of its delivery. The current coordinator of a root
# Conductor is the registered operator, and the operator has none, so the
# climb ends at the operator.

# The levels of an urgent message as a pure model: the chain of coordinators
# from the current holder up to the operator, the holder first. An answered
# message stays with its holder. An unanswered message that the holder passes
# goes to the next level; the operator, the last level, keeps it.
def above(holder: String, rest: List<String>) -> List<String>:
  match rest:
    case Nil{}: Con{holder,Nil{}}
    case next <> higher: Con{next,higher}

def passed(levels: List<String>) -> List<String>:
  match levels:
    case Nil{}: Nil{}
    case holder <> rest: above(holder,rest)

def next_holder(levels: List<String>, answered: Bool) -> List<String>:
  match answered:
    case True{}: levels
    case False{}: passed(levels)

# The chain above a sender: its levels below the operator, then the operator.
def chain(levels: List<String>, operator: String) -> List<String>:
  match levels:
    case Nil{}: Con{operator,Nil{}}
    case level <> rest: Con{level,chain(rest,operator)}

def count(levels: List<String>) -> Nat:
  match levels:
    case Nil{}: 0n
    case level <> rest: 1n+count(rest)

# The holder after the given number of unanswered passes.
def climb_steps(steps: Nat, levels: List<String>) -> List<String>:
  match steps:
    case 0n: levels
    case 1n+rest: climb_steps(rest,passed(levels))

# Every delivery of an urgent message with its level and the key that the
# deliveries of one message share.
def deliveries_cte() -> String:
  "urgent_delivery(seq,id,sender,recipient,body,level,urgent_key) AS (SELECT urgent_row.seq,urgent_row.id,urgent_row.sender,urgent_row.recipient,urgent_row.body,CAST(substr(urgent_row.id,8) AS INTEGER),substr(urgent_row.id,instr(substr(urgent_row.id,8),':')+8) FROM messages urgent_row WHERE urgent_row.kind='urgent' AND urgent_row.id GLOB 'urgent:[1-9]*:?*')"

# The current holder of each urgent message and the holder's current coordinator.
def holders_cte() -> String:
  "urgent_holder(seq,id,sender,recipient,body,level,urgent_key,above) AS (SELECT urgent_top.seq,urgent_top.id,urgent_top.sender,urgent_top.recipient,urgent_top.body,urgent_top.level,urgent_top.urgent_key," ++ C.current_coordinator_sql("urgent_top.recipient") ++ " FROM urgent_delivery urgent_top WHERE NOT EXISTS(SELECT 1 FROM urgent_delivery urgent_higher WHERE urgent_higher.urgent_key=urgent_top.urgent_key AND urgent_higher.level>urgent_top.level))"

# A session that held the message sent the original sender a message after its
# own delivery.
def answered_sql(+key: String) -> String:
  "EXISTS(SELECT 1 FROM urgent_delivery urgent_held JOIN messages urgent_answer ON urgent_answer.sender=urgent_held.recipient AND urgent_answer.recipient=urgent_held.sender AND urgent_answer.seq>urgent_held.seq WHERE urgent_held.urgent_key=" ++ key ++ ")"

# An attempt of the holder exited after the holder's first read of the delivery.
def turn_ended_sql(+holder: String, +delivery: String) -> String:
  "EXISTS(SELECT 1 FROM native_changes urgent_exit WHERE urgent_exit.entity='execution' AND urgent_exit.entity_id=" ++ holder ++ " AND urgent_exit.summary LIKE 'exited %' AND urgent_exit.change_id>(SELECT min(urgent_read.change_id) FROM native_changes urgent_read WHERE urgent_read.entity='message' AND urgent_read.entity_id=" ++ delivery ++ " AND urgent_read.kind='read'))"

# The deliveries due now: id, original sender, next level and original body.
def due_sql() -> String:
  "WITH " ++ deliveries_cte() ++ "," ++ holders_cte()
  ++ " SELECT 'urgent:' || (urgent_holder.level+1) || ':' || urgent_holder.urgent_key,urgent_holder.sender,urgent_holder.above,urgent_holder.body FROM urgent_holder WHERE urgent_holder.above IS NOT NULL AND urgent_holder.above<>urgent_holder.sender"
  ++ " AND NOT EXISTS(SELECT 1 FROM urgent_delivery urgent_seen WHERE urgent_seen.urgent_key=urgent_holder.urgent_key AND urgent_seen.recipient=urgent_holder.above)"
  ++ " AND NOT " ++ answered_sql("urgent_holder.urgent_key")
  ++ " AND (" ++ C.blocked_cause_sql("urgent_holder.recipient") ++ "<>'' OR " ++ turn_ended_sql("urgent_holder.recipient","urgent_holder.id") ++ ")"

def due_count_sql() -> String:
  "SELECT count(*) FROM (" ++ due_sql() ++ ");"

# One transaction stores every due delivery and returns their identities. The
# identity of a delivery is fixed by its message and level, so a repeated
# climb stores nothing twice.
def climb_sql() -> String:
  "BEGIN IMMEDIATE;DROP TABLE IF EXISTS temp.baton_urgent_step;CREATE TEMP TABLE baton_urgent_step(id TEXT NOT NULL,sender TEXT NOT NULL,recipient TEXT NOT NULL,body TEXT NOT NULL);"
  ++ "INSERT INTO temp.baton_urgent_step(id,sender,recipient,body) " ++ due_sql() ++ ";"
  ++ "INSERT OR IGNORE INTO messages(id,sender,recipient,kind,body) SELECT id,sender,recipient,'urgent',body FROM temp.baton_urgent_step;"
  ++ "SELECT id FROM temp.baton_urgent_step ORDER BY id;"
  ++ "DROP TABLE temp.baton_urgent_step;COMMIT;"

def kept(empty: Bool, +row: String, tail: List<&2,String>) -> List<&2,String>:
  match empty:
    case True{}: tail
    case False{}: Con{row,tail}

def lines(rows: List<String>) -> List<&2,String>:
  match rows:
    case Nil{}: Nil{}
    case +row <> rest: kept(String.is_empty(row),row,lines(rest))

def result_lines(result: Result<&1,&1,U32 & String,String>) -> List<&2,String>:
  match result:
    case Fail{error}: Nil{}
    case Done{text}: lines(Tx.split_lines(text))

def joined(first: List<&2,String>, second: List<String>) -> List<String>:
  match first:
    case Nil{}: second
    case id <> rest: Con{id,joined(rest,second)}

def deliver_all(+db: String, ids: List<&2,String>) -> IO(Unit):
  match ids:
    case Nil{}: IO.pure(Unit,Unit{})
    case +id <> rest: do IO<Unit>:
      delivered : Result<&1,&1,U32 & String,String> <- Delivery.deliver(db,id,"1","")
      deliver_all(db,rest)

def stored_any(ids: List<&2,String>) -> Bool:
  match ids:
    case Nil{}: False{}
    case id <> rest: True{}

def due(counted: Result<&1,&1,U32 & String,String>) -> Bool:
  match counted:
    case Fail{error}: False{}
    case Done{+text}: Bool.not(Bool.or(String.is_empty(Tx.trim_nl(text)),String.eq(Tx.trim_nl(text),"0")))

# Each stored delivery is delivered and wakes its recipient like a report. A
# new holder that cannot run passes the message on, so the climb repeats until
# no delivery is due or a transaction stores none. A failed read or
# transaction delivers nothing; the next evaluation derives the same
# deliveries from the records.
@unsafe
def climb_found(+db: String, found: Bool) -> IO(List<String>):
  match found:
    case False{}: IO.pure(List<String>,Nil{})
    case True{}: do IO<List<String>>:
      stored : Result<&1,&1,U32 & String,String> <- Store.transact_sql(db,climb_sql())
      +ids : List<&2,String> = result_lines(stored)
      sent : Unit <- deliver_all(db,ids)
      counted : Result<&1,&1,U32 & String,String> <- DB.Sql.read(db,due_count_sql())
      later : List<String> <- climb_found(db,Bool.and(stored_any(ids),due(counted)))
      IO.pure(List<String>,joined(ids,later))

# Baton evaluates the climb when an urgent message is sent, when an attempt
# exits and when a session is stopped. Each evaluation covers every urgent
# message of the database, so a cause that arose between these events is
# acted on at the next one.
def climb(+db: String) -> IO(List<String>):
  do IO<List<String>>:
    counted : Result<&1,&1,U32 & String,String> <- DB.Sql.read(db,due_count_sql())
    climb_found(db,due(counted))
