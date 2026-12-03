import Base
import ../coordinator/commands.bend as C
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx

def message(+row: String) -> String:
  "json_object('sequence'," ++ row ++ ".seq,'id'," ++ row ++ ".id,'sender'," ++ row
  ++ ".sender,'recipient'," ++ row ++ ".recipient,'kind'," ++ row ++ ".kind,'body'," ++ row ++ ".body)"

def at_sequence(sequence: String) -> String:
  "(SELECT " ++ message("m") ++ " FROM messages m WHERE m.seq=" ++ sequence ++ ")"

# This is the current routing decision, including successors and fall-through.
# Materialization also keeps the recursive queries out of nested JSON calls.
def review_sql(+actor: String) -> String:
  "WITH managed AS MATERIALIZED (SELECT s.id, s.harness, s.model, s.effort, s.branch, "
  ++ C.task_assignment_sql("s.id") ++ " AS assignment_seq, "
  ++ C.task_assignment_matching_sql("s.id"," AND a.kind IN ('task','task-assignment')") ++ " AS task_seq, "
  ++ C.task_request_sql("s.id") ++ " AS request_id, "
  ++ C.task_confirmed_sql("s.id") ++ " AS confirmed, "
  ++ C.stopped_session_sql("s.id") ++ " AS stopped "
  ++ "FROM sessions s WHERE s.id<>" ++ actor ++ " AND " ++ C.current_coordinator_sql("s.id") ++ "=" ++ actor ++ "), "
  ++ "open_work AS MATERIALIZED (SELECT *, "
  ++ C.task_blocked_sql("w.id","blocked_report.seq") ++ " AS blocker_seq, "
  ++ C.refusal_sql("w.id") ++ " AS refusal "
  ++ "FROM managed w WHERE assignment_seq IS NOT NULL AND NOT confirmed AND NOT stopped), "
  ++ "review AS (SELECT json_object('session',w.id,'harness',w.harness,'model',w.model,'effort',w.effort,'branch',w.branch,"
  ++ "'task',json(" ++ at_sequence("w.task_seq") ++ "),"
  ++ "'assignment',json(" ++ at_sequence("w.assignment_seq") ++ "),"
  ++ "'completionRequest',json((SELECT " ++ message("r") ++ " FROM messages r WHERE r.id=w.request_id)),"
  ++ "'blockedReport',json(" ++ at_sequence("w.blocker_seq") ++ "),"
  ++ "'providerRefusal',json(w.refusal),"
  ++ "'latestReport',json((SELECT " ++ message("r") ++ " FROM messages r WHERE r.sender=w.id AND r.recipient=" ++ actor
  ++ " AND r.kind='report' AND r.seq>w.assignment_seq ORDER BY r.seq DESC LIMIT 1))) AS item "
  ++ "FROM open_work w ORDER BY w.id), "
  ++ "incoming AS (SELECT " ++ message("m") ++ " AS item FROM messages m WHERE m.recipient=" ++ actor
  ++ " AND m.kind='question' AND " ++ C.owed_sql("m") ++ " ORDER BY m.seq) "
  ++ "SELECT json_object('actor'," ++ actor
  ++ ",'assignments',json((SELECT json_group_array(json(item)) FROM review)),"
  ++ "'unreadQuestions',json((SELECT json_group_array(json(item)) FROM incoming))) "
  ++ "WHERE EXISTS(SELECT 1 FROM sessions WHERE id=" ++ actor ++ ");"

# Replay the durable edge stream in sequence order. Read acknowledgments and
# live authority are deliberately outside the prefix because they can change
# after its final message was committed.
def history_sql(+actor: String, cutoff: String) -> String:
  "WITH visible AS MATERIALIZED (SELECT * FROM messages m WHERE (m.sender=" ++ actor
  ++ " OR m.recipient=" ++ actor ++ ")" ++ cutoff ++ "), "
  ++ "entries AS (SELECT " ++ message("m") ++ " AS item FROM visible m ORDER BY m.seq), "
  ++ "kinds AS (SELECT kind,count(*) AS total FROM visible GROUP BY kind ORDER BY kind), "
  ++ "confirmed AS (SELECT DISTINCT r.id FROM visible c JOIN visible r ON r.id=c.body "
  ++ "WHERE c.kind='completion-confirmed' AND r.kind='completion-request' AND c.recipient=r.sender AND c.seq>r.seq) "
  ++ "SELECT json_object('actor'," ++ actor ++ ",'through',(SELECT coalesce(max(seq),0) FROM visible),"
  ++ "'counts',json((SELECT json_group_object(kind,total) FROM kinds)),"
  ++ "'linkedCompletionRequests',(SELECT count(*) FROM confirmed),"
  ++ "'messages',json((SELECT json_group_array(json(item)) FROM entries))) "
  ++ "WHERE EXISTS(SELECT 1 FROM sessions WHERE id=" ++ actor ++ ");"

def show_result(+saved: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(Tx.trim_nl(saved)),
    IO.die(Unit,2,"Management evidence requires a recorded actor."),
    IO.write(saved))

def show(+db: String, query: String) -> IO(Unit):
  do IO<Unit>:
    saved : String <- IO.try(String,DB.Sql.read(db,query))
    show_result(saved)

def through(+db: String, +actor: String, +sequence: String) -> IO(Unit):
  do IO<Unit>:
    +value : String <- IO.pure(String,C.q(sequence))
    +valid : String <- IO.try(String,DB.Sql.read(db,"SELECT " ++ value ++ "<>'' AND trim(" ++ value
      ++ ",'0123456789')='' AND CAST(CAST(" ++ value ++ " AS INTEGER) AS TEXT)=coalesce(nullif(ltrim("
      ++ value ++ ",'0'),''),'0');"))
    Bool.pick(IO(Unit),String.eq(Tx.trim_nl(valid),"1"),
      show(db,history_sql(actor," AND m.seq<=CAST(" ++ value ++ " AS INTEGER)")),
      IO.die(Unit,2,"--through requires a nonnegative SQLite sequence number."))

def history(db: String, actor: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: show(db,history_sql(actor,""))
    case "--through" <> seq <> Nil{}: through(db,actor,seq)
    case other: IO.die(Unit,2,"Use management history [--through SEQUENCE].")

def execute(db: String, session: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: show(db,review_sql(C.q(session)))
    case "history" <> rest: history(db,C.q(session),rest)
    case other: IO.die(Unit,2,"Use management or management history [--through SEQUENCE].")
