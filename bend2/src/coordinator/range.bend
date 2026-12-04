# Essential variables and their stated ranges. A session states the range in
# which a variable of its Orchestra must stay: the session itself and every
# session under it by recorded parent, or every session when the session holds
# the operator role. Baton derives each variable from the records it keeps and
# evaluates every range of a settling session's Orchestras in the transaction
# that delivers the turn's report. When a variable is outside its range and was
# inside at the previous evaluation, that transaction stores one notice of kind
# range for the session that stated it, and the turn's deliveries deliver it.
# A range changes no admission, delay or continuation of any session.
import Base
import ../coordinator/commands.bend as C
import ./claims.bend as Claims
import ./delivery.bend as Delivery
import ./store.bend as Store
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx

# One row per stated range. outside holds the result of the latest evaluation:
# NULL before the first evaluation of a statement, else 0 or 1.
# The claims tables are created with it, because escaped-defect-share reads them.
def schema() -> String:
  "CREATE TABLE IF NOT EXISTS ranges (owner TEXT NOT NULL REFERENCES sessions(id),variable TEXT NOT NULL,low REAL,high REAL,outside INTEGER,stated TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),PRIMARY KEY(owner,variable));"
  ++ Claims.schema()

# The members of the Orchestra of the range row being evaluated.
def members() -> String:
  "(SELECT range_scope.member FROM range_scope WHERE range_scope.owner=range_row.owner)"

# The commit time of a message, as julianday, from its change projection row.
def committed(+row: String) -> String:
  "(SELECT julianday(committed_change.recorded_at) FROM native_changes committed_change WHERE committed_change.entity='message' AND committed_change.operation='insert' AND committed_change.entity_id=" ++ row ++ ".id ORDER BY committed_change.change_id LIMIT 1)"

def requests() -> String:
  "('question','blocked','completion-request')"

# A message of the Orchestra: one that a member sent or received. Range notices
# are not messages of the coordination they measure.
def exchanged(+row: String) -> String:
  "(" ++ row ++ ".sender IN " ++ members() ++ " OR " ++ row ++ ".recipient IN " ++ members() ++ ") AND " ++ row ++ ".kind<>'range'"

# Age in seconds of the oldest question, blocked notice or completion request of
# the Orchestra that has no later message from its recipient to its sender; 0
# when every request is answered.
def oldest_unanswered() -> String:
  "coalesce((SELECT round(max((julianday('now')-" ++ committed("request") ++ ")*86400.0),1) FROM messages request WHERE request.kind IN " ++ requests() ++ " AND " ++ exchanged("request") ++ " AND NOT EXISTS(SELECT 1 FROM messages answer WHERE answer.sender=request.recipient AND answer.recipient=request.sender AND answer.seq>request.seq)),0)"

# Median seconds from a request sent by a member other than the range's owner
# to the next message from its recipient to its sender.
def answer_seconds() -> String:
  "(SELECT round(answer_wait.seconds,1) FROM (SELECT answer_delay.seconds, row_number() OVER (ORDER BY answer_delay.seconds) AS rn, count(*) OVER () AS n FROM (SELECT ((SELECT " ++ committed("answer") ++ " FROM messages answer WHERE answer.sender=request.recipient AND answer.recipient=request.sender AND answer.seq>request.seq ORDER BY answer.seq LIMIT 1)-" ++ committed("request") ++ ")*86400.0 AS seconds FROM messages request WHERE request.kind IN " ++ requests() ++ " AND request.sender IN " ++ members() ++ " AND request.sender<>range_row.owner) answer_delay WHERE answer_delay.seconds IS NOT NULL) answer_wait WHERE answer_wait.rn=(answer_wait.n+1)/2)"

# The share of the Orchestra's messages addressed to the recipient that received
# the most of them.
def largest_recipient_share() -> String:
  "(SELECT round(max(inflow.received)*1.0/sum(inflow.received),4) FROM (SELECT count(*) AS received FROM messages exchanged_message WHERE " ++ exchanged("exchanged_message") ++ " GROUP BY exchanged_message.recipient) inflow)"

# Confirmed completion requests of members per hour, from the commit of the
# Orchestra's first message to now.
def accepted_per_hour() -> String:
  "(SELECT CASE WHEN span.hours>0 THEN round((SELECT count(DISTINCT confirmation.body) FROM messages confirmation JOIN messages confirmed_request ON confirmed_request.id=confirmation.body AND confirmed_request.kind='completion-request' AND confirmed_request.sender=confirmation.recipient WHERE confirmation.kind='completion-confirmed' AND confirmation.recipient IN " ++ members() ++ ")/span.hours,4) END FROM (SELECT (julianday('now')-" ++ committed("opening") ++ ")*24.0 AS hours FROM messages opening WHERE " ++ exchanged("opening") ++ " ORDER BY opening.seq LIMIT 1) span)"

# The share of members' native runs that ended with a status other than exit 0.
# A run is a recorded running execution change and the exited change after it.
def abnormal_end_share() -> String:
  "(SELECT round(sum(trim(substr(execution_change.summary,8))<>'exit 0')*1.0/count(*),4) FROM (SELECT change_row.summary, lag(change_row.summary) OVER (PARTITION BY change_row.entity_id ORDER BY change_row.change_id) AS previous FROM native_changes change_row WHERE change_row.entity='execution' AND change_row.entity_id IN " ++ members() ++ ") execution_change WHERE execution_change.summary LIKE 'exited %' AND execution_change.previous LIKE 'running%')"

# The share of members' claims that failed among those no inspection draw
# selected for verification. A claim's outcome is its first verification by
# another session.
def escaped_defect_share() -> String:
  "(SELECT round(sum(first_check.result<>'holds')*1.0/count(*),4) FROM finding_verifications first_check JOIN inspection_draws unselected_draw ON unselected_draw.finding=first_check.finding AND unselected_draw.selected=0 WHERE first_check.own=0 AND first_check.author IN " ++ members() ++ " AND first_check.seq=(SELECT min(earlier_check.seq) FROM finding_verifications earlier_check WHERE earlier_check.finding=first_check.finding AND earlier_check.own=0))"

# The variables: a name and the SQL expression of its current value. The
# expression reads range_row.owner and the range_scope relation; NULL means no
# record supports a value yet.
def variables() -> List<(String & String)>:
  [("oldest-unanswered-seconds", oldest_unanswered()),
   ("answer-seconds", answer_seconds()),
   ("largest-recipient-share", largest_recipient_share()),
   ("accepted-per-hour", accepted_per_hour()),
   ("abnormal-end-share", abnormal_end_share()),
   ("escaped-defect-share", escaped_defect_share())]

def value_case(row: (String & String)) -> String:
  match row:
    case (name, expression): " WHEN " ++ C.q(name) ++ " THEN " ++ expression

def value_cases(rows: List<(String & String)>) -> String:
  match rows:
    case Nil{}: ""
    case row <> rest: value_case(row) ++ value_cases(rest)

def value_sql() -> String:
  "CASE range_row.variable" ++ value_cases(variables()) ++ " END"

def row_name(row: (String & String)) -> String:
  match row:
    case (name, expression): name

def names(rows: List<(String & String)>) -> List<String>:
  match rows:
    case Nil{}: Nil{}
    case row <> rest: Con{row_name(row),names(rest)}

def joined(values: List<String>) -> String:
  match values:
    case Nil{}: ""
    case value <> Nil{}: value
    case value <> rest: value ++ ", " ++ joined(rest)

def known(+value: String, values: List<String>) -> Bool:
  match values:
    case Nil{}: False{}
    case +head <> rest: Bool.or(String.eq(value,head),known(value,rest))

def operator_sql(+session: String) -> String:
  "EXISTS(SELECT 1 FROM session_roles range_operator WHERE range_operator.session=" ++ session ++ " AND range_operator.role='operator')"

# The Orchestra of each selected owner: the owner and every session under it by
# recorded parent; every session for an owner with the operator role.
def scope_cte(+owners: String) -> String:
  "range_scope(owner,member) AS (SELECT range_owner_row.id, scope_session.id FROM (" ++ owners ++ ") range_owner_row JOIN sessions scope_session ON scope_session.id=range_owner_row.id OR " ++ operator_sql("range_owner_row.id") ++ " UNION SELECT range_scope.owner, child_session.id FROM range_scope JOIN sessions child_session ON child_session.parent=range_scope.member)"

# A value below a stated low bound or above a stated high bound. NULL when the
# value is NULL.
def outside(+row: String) -> String:
  "(" ++ row ++ ".low IS NOT NULL AND " ++ row ++ ".value<" ++ row ++ ".low OR " ++ row ++ ".high IS NOT NULL AND " ++ row ++ ".value>" ++ row ++ ".high)"

def evaluated_sql(+condition: String) -> String:
  "SELECT range_row.owner, range_row.variable, range_row.low, range_row.high, range_row.stated, " ++ value_sql() ++ " AS value FROM ranges range_row WHERE " ++ condition

def row_json() -> String:
  "json_object('owner',evaluated.owner,'variable',evaluated.variable,'low',evaluated.low,'high',evaluated.high,'value',evaluated.value,'inside',json(CASE WHEN evaluated.value IS NULL THEN 'null' WHEN " ++ outside("evaluated") ++ " THEN 'false' ELSE 'true' END),'stated',evaluated.stated)"

def owned(+session: String) -> String:
  "WITH RECURSIVE " ++ scope_cte("SELECT " ++ C.q(session) ++ " AS id") ++ " "

# Every stated range of the session, with its current value.
def list_sql(+session: String) -> String:
  owned(session) ++ "SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT " ++ row_json() ++ " AS item FROM (" ++ evaluated_sql("range_row.owner=" ++ C.q(session)) ++ ") evaluated ORDER BY evaluated.variable);"

# One stated range of the session, with its current value; no row when none is
# stated.
def one_sql(+session: String, +variable: String) -> String:
  owned(session) ++ "SELECT " ++ row_json() ++ " FROM (" ++ evaluated_sql("range_row.owner=" ++ C.q(session) ++ " AND range_row.variable=" ++ C.q(variable)) ++ ") evaluated;"

def present_sql() -> String:
  "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='ranges');"

# A bound is - (open) or a JSON number.
def bound_valid(+bound: String) -> String:
  Bool.pick(String,String.eq(bound,"-"),"1","(json_valid(" ++ C.q(bound) ++ ") AND " ++ C.q(bound) ++ " GLOB '*[0-9]*' AND " ++ C.q(bound) ++ " NOT GLOB '*[^-+.eE0-9]*')")

def bound_value(+bound: String) -> String:
  Bool.pick(String,String.eq(bound,"-"),"NULL","CAST(" ++ C.q(bound) ++ " AS REAL)")

def bounds_sql(+low: String, +high: String) -> String:
  "SELECT CASE WHEN NOT " ++ bound_valid(low) ++ " THEN 'LOW must be a number or -.' WHEN NOT " ++ bound_valid(high) ++ " THEN 'HIGH must be a number or -.' WHEN coalesce(" ++ bound_value(low) ++ ">" ++ bound_value(high) ++ ",0) THEN 'LOW must not exceed HIGH.' ELSE '' END;"

# A statement replaces the session's earlier range of the variable; its first
# evaluation compares against no earlier result.
def statement_sql(+session: String, +variable: String, +low: String, +high: String) -> String:
  "BEGIN IMMEDIATE;" ++ C.schema() ++ schema()
  ++ "INSERT INTO ranges(owner,variable,low,high,outside,stated) SELECT " ++ C.q(session) ++ "," ++ C.q(variable) ++ "," ++ bound_value(low) ++ "," ++ bound_value(high) ++ ",NULL,strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE EXISTS(SELECT 1 FROM sessions WHERE id=" ++ C.q(session) ++ ") ON CONFLICT(owner,variable) DO UPDATE SET low=excluded.low,high=excluded.high,outside=NULL,stated=excluded.stated;"
  ++ one_sql(session,variable) ++ "COMMIT;"

# The notice for a range that left its range at this evaluation.
def notice_body(+player: String, +id: String) -> String:
  "'Range notice for the Orchestra of ' || evaluation.owner || ': ' || evaluation.variable || ' is ' || evaluation.value || ', outside the stated range ' || coalesce(evaluation.low,'-') || ' to ' || coalesce(evaluation.high,'-') || '. Baton evaluated it when turn ' || " ++ C.q(id) ++ " || ' of ' || " ++ C.q(player) ++ " || ' settled. The reads measure, structure and propose give predictions for a change of structure. The next notice for this variable follows an evaluation that finds it inside the range again.'"

def notice_id_sql(+id: String, +row: String) -> String:
  C.q("range:" ++ id ++ ":") ++ " || " ++ row ++ ".owner || ':' || " ++ row ++ ".variable"

# The ranges of every Orchestra the settling session belongs to: those stated by
# the session or a recorded ancestor, and those stated by an operator, for owners
# that are not over. One evaluation computes each value once; the notice and the
# stored result use it.
def evaluation_sql(+player: String, +id: String) -> String:
  schema()
  ++ "DROP TABLE IF EXISTS temp.range_evaluation;"
  ++ "CREATE TEMP TABLE range_evaluation AS WITH RECURSIVE range_up(id) AS (SELECT " ++ C.q(player) ++ " UNION SELECT up_session.parent FROM range_up JOIN sessions up_session ON up_session.id=range_up.id WHERE up_session.parent IS NOT NULL), range_owner(id) AS (SELECT DISTINCT stated_range.owner FROM ranges stated_range WHERE (stated_range.owner IN (SELECT id FROM range_up) OR " ++ operator_sql("stated_range.owner") ++ ") AND NOT " ++ C.session_over_sql("stated_range.owner") ++ "), " ++ scope_cte("SELECT id FROM range_owner") ++ " SELECT range_row.owner AS owner, range_row.variable AS variable, range_row.low AS low, range_row.high AS high, range_row.outside AS was_outside, " ++ value_sql() ++ " AS value FROM ranges range_row WHERE range_row.owner IN (SELECT id FROM range_owner);"
  ++ "INSERT OR IGNORE INTO messages(id,sender,recipient,kind,body) SELECT " ++ notice_id_sql(id,"evaluation") ++ ",evaluation.owner,evaluation.owner,'range'," ++ notice_body(player,id) ++ " FROM temp.range_evaluation evaluation WHERE " ++ outside("evaluation") ++ " AND coalesce(evaluation.was_outside,0)=0;"
  ++ "UPDATE ranges SET outside=(SELECT CASE WHEN evaluation.value IS NULL THEN evaluation.was_outside ELSE " ++ outside("evaluation") ++ " END FROM temp.range_evaluation evaluation WHERE evaluation.owner=ranges.owner AND evaluation.variable=ranges.variable) WHERE EXISTS(SELECT 1 FROM temp.range_evaluation evaluation WHERE evaluation.owner=ranges.owner AND evaluation.variable=ranges.variable);"
  ++ "DROP TABLE temp.range_evaluation;"

# The transaction that delivers a settled turn's report: the range evaluation,
# then the report's delivery row, which is the transaction's answer.
def settlement_sql(+player: String, +id: String) -> String:
  "BEGIN IMMEDIATE;" ++ C.schema() ++ evaluation_sql(player,id) ++ C.sql(C.Delivery{id}) ++ "COMMIT;"

def notices_sql(+id: String) -> String:
  "SELECT notice.id FROM ranges range_row JOIN messages notice ON notice.id=" ++ notice_id_sql(id,"range_row") ++ " WHERE notice.kind='range' ORDER BY notice.seq;"

def first_failure(first: Result<&1,&1,U32 & String,String>, rest: Result<&1,&1,U32 & String,String>) -> Result<&1,&1,U32 & String,String>:
  match first:
    case Fail{error}: Fail{error}
    case Done{value}: rest

def deliver_each(+db: String, ids: List<String>) -> IO(Result<&1,&1,U32 & String,String>):
  match ids:
    case Nil{}: IO.pure(Result<&1,&1,U32 & String,String>,Done{""})
    case notice <> rest: do IO<Result<&1,&1,U32 & String,String>>:
      delivered : Result<&1,&1,U32 & String,String> <- Delivery.deliver(db,notice,"1","")
      others : Result<&1,&1,U32 & String,String> <- deliver_each(db,rest)
      IO.pure(Result<&1,&1,U32 & String,String>,first_failure(delivered,others))

def deliver_found(+db: String, found: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match found:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
    case Done{rows}: deliver_each(db,Tx.split_lines(rows))

# Delivery of the notices the settlement of turn id stored. Each is an ordinary
# message: its delivery wakes the session that stated the range.
def deliver(+db: String, +id: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    found : Result<&1,&1,U32 & String,String> <- DB.Sql.read(db,notices_sql(id))
    deliver_found(db,found)

def usage() -> String:
  "Use range, range VARIABLE or range VARIABLE LOW HIGH. Write an open bound as -. Variables: " ++ joined(names(variables())) ++ "."

def unknown(+variable: String) -> String:
  "Unknown variable " ++ variable ++ ". Variables: " ++ joined(names(variables())) ++ "."

def shown(+saved: String, +variable: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(Tx.trim_nl(saved)),
    IO.die(Unit,1,"No range of " ++ variable ++ " is stated for this session."),
    IO.write(saved))

def read_all(+db: String, +session: String) -> IO(Unit):
  do IO<Unit>:
    present : String <- IO.try(String,DB.Sql.read(db,present_sql()))
    Bool.pick(IO(Unit),String.eq(Tx.trim_nl(present),"1"),
      (do IO<Unit>:
        saved : String <- IO.try(String,DB.Sql.read(db,list_sql(session)))
        IO.write(saved)),
      IO.write("[]\n"))

def read_one(+db: String, +session: String, +variable: String) -> IO(Unit):
  Bool.pick(IO(Unit),known(variable,names(variables())),
    (do IO<Unit>:
      present : String <- IO.try(String,DB.Sql.read(db,present_sql()))
      Bool.pick(IO(Unit),String.eq(Tx.trim_nl(present),"1"),
        (do IO<Unit>:
          saved : String <- IO.try(String,DB.Sql.read(db,one_sql(session,variable)))
          shown(saved,variable)),
        shown("",variable))),
    IO.die(Unit,2,unknown(variable)))

def record(+db: String, +session: String, +variable: String, +low: String, +high: String) -> IO(Unit):
  do IO<Unit>:
    +problem : String <- IO.try(String,DB.Sql.read(db,bounds_sql(low,high)))
    Bool.pick(IO(Unit),String.is_empty(Tx.trim_nl(problem)),
      (do IO<Unit>:
        saved : String <- IO.try(String,Store.transact_sql(db,statement_sql(session,variable,low,high)))
        shown(saved,variable)),
      IO.die(Unit,2,Tx.trim_nl(problem)))

def state(+db: String, +session: String, +variable: String, +low: String, +high: String) -> IO(Unit):
  Bool.pick(IO(Unit),known(variable,names(variables())),
    record(db,session,variable,low,high),
    IO.die(Unit,2,unknown(variable)))

def execute(db: String, session: String, +verb: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: read_all(db,session)
    case variable <> Nil{}: read_one(db,session,variable)
    case variable <> low <> high <> Nil{}: state(db,session,variable,low,high)
    case other: IO.die(Unit,2,usage())
