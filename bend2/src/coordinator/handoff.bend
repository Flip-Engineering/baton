import Base
import ../coordinator/commands.bend as C
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx

# The hand-off of a Player's current assignment (principle 17 of the management
# program; failed runs F2 and F8: briefs that lost the direction they were
# written from). The task text is the message that holds the Player's current
# assignment (C.task_assignment_sql). Its source is the text its sender held at
# the dispatch: the sender's own assignment at that time and every message the
# sender had read before the dispatch since that assignment. A read is before
# the dispatch when its read change precedes the dispatch's insert change in
# native_changes. Messages a session sent to itself (continuations) and usage
# notices (ids beginning usage-read:, written by usage-windows.bend) are Baton's
# own text and are not part of a source or a report. The Player's first report
# is the first message it sent its dispatcher after its first read of the
# assignment: notices Baton writes in the Player's name before that read (the
# usage read at join, the endpoint notice of delivery.bend) are not reports.
#
# The verbatim share is the number of distinct non-empty source lines, trimmed
# of spaces, tabs and carriage returns, that occur in the task text, divided by
# the number of those lines. It is null when the source has no such line.

# Baton's own messages: continuations a session sends itself and usage notices.
def authored_sql(+row: String) -> String:
  row ++ ".sender<>" ++ row ++ ".recipient AND substr(" ++ row ++ ".id,1,11)<>'usage-read:'"

# The insert change of the message whose identity the expression names.
def insert_change_sql(+id: String) -> String:
  "(SELECT min(c.change_id) FROM native_changes c WHERE c.entity='message' AND c.operation='insert' AND c.entity_id=" ++ id ++ ")"

# The first read change of the message whose identity the expression names.
def read_change_sql(+id: String) -> String:
  "(SELECT min(c.change_id) FROM native_changes c WHERE c.entity='message' AND c.operation='update' AND c.kind='read' AND c.entity_id=" ++ id ++ ")"

# The sender's assignment before the dispatch: the latest message before it that
# is an assignment of the sender under the same rule as its current assignment.
def source_assignment_sql() -> String:
  "(" ++ C.coordinator_closure_cte("ho.dispatcher") ++ "SELECT da.seq FROM messages da JOIN sessions dw ON dw.id=da.recipient WHERE " ++ C.task_assigned_sql("da","dw","ho.dispatcher") ++ " AND da.seq<ho.aseq ORDER BY da.seq DESC LIMIT 1)"

def trimmed_sql(+column: String) -> String:
  "trim(" ++ column ++ ",' '||char(9)||char(13))"

# Sender and recipient retain custody of each document. The registered operator
# can inspect the Orchestra. A new coordinator inherits the current assignment.
def document_reader_sql(+row: String) -> String:
  "(viewer.is_operator OR " ++ row ++ ".sender=viewer.id OR " ++ row ++ ".recipient=viewer.id)"

# The hand-off rows (ho), their sources (src), source lines in order of first
# occurrence (ln) and the judgement of each line (jd) for the sessions that the
# condition on sessions s selects.
def cte_sql(+reader: String, +condition: String) -> String:
  String.concat([
    "WITH RECURSIVE viewer(id,is_operator) AS (SELECT id,id=", C.operator_destination_sql(), " FROM sessions WHERE id=", C.q(reader), "),",
    "ho(player,aseq,aid,akind,dispatcher,body,achange,aread) AS (SELECT s.id,a.seq,a.id,a.kind,a.sender,a.body,", insert_change_sql("a.id"), ",", read_change_sql("a.id"),
    " FROM sessions s JOIN messages a ON a.seq=", C.task_assignment_sql("s.id"),
    " CROSS JOIN viewer WHERE ", condition, " AND (", document_reader_sql("a"), " OR viewer.id=", C.current_coordinator_sql("s.id"), ")),",
    "hs(player,dseq) AS (SELECT ho.player,", source_assignment_sql(), " FROM ho),",
    "src(player,id,seq,part,kind,sender,body) AS (SELECT ho.player,m.id,m.seq,'assignment',m.kind,m.sender,m.body FROM ho JOIN hs ON hs.player=ho.player JOIN messages m ON m.seq=hs.dseq CROSS JOIN viewer WHERE ", document_reader_sql("m"),
    " UNION ALL SELECT ho.player,m.id,m.seq,'read',m.kind,m.sender,m.body FROM ho JOIN hs ON hs.player=ho.player JOIN messages m ON m.recipient=ho.dispatcher AND m.seq>coalesce(hs.dseq,0) AND m.seq<ho.aseq CROSS JOIN viewer WHERE ", authored_sql("m"),
    " AND ", read_change_sql("m.id"), "<ho.achange AND ", document_reader_sql("m"), "),",
    "sp(player,seq,pos,rest,line) AS (SELECT player,seq,0,body||char(10),NULL FROM src UNION ALL SELECT player,seq,pos+1,substr(rest,instr(rest,char(10))+1),substr(rest,1,instr(rest,char(10))-1) FROM sp WHERE rest<>''),",
    "ln(player,seq,pos,line) AS (SELECT player,seq,pos,line FROM (SELECT player,seq,pos,", trimmed_sql("line"), " AS line,row_number() OVER (PARTITION BY player,", trimmed_sql("line"), " ORDER BY seq,pos) AS rn FROM sp WHERE line IS NOT NULL AND ", trimmed_sql("line"), "<>'') WHERE rn=1),",
    "jd(player,seq,pos,line,carried) AS (SELECT ln.player,ln.seq,ln.pos,ln.line,instr(ho.body,ln.line)>0 FROM ln JOIN ho ON ho.player=ln.player) "])

# Line counts and the share of the hand-off row ho.
def share_fields_sql() -> String:
  "'sourceLines',(SELECT count(*) FROM jd WHERE jd.player=ho.player),'carriedLines',(SELECT coalesce(sum(carried),0) FROM jd WHERE jd.player=ho.player),'verbatimShare',(SELECT round(sum(carried)*1.0/count(*),4) FROM jd WHERE jd.player=ho.player)"

# The first message the Player sent its dispatcher after it read the assignment.
def first_report_sql() -> String:
  "json((SELECT json_object('id',f.id,'kind',f.kind,'body',f.body) FROM messages f CROSS JOIN viewer WHERE f.sender=ho.player AND f.recipient=ho.dispatcher AND f.seq>ho.aseq AND " ++ authored_sql("f") ++ " AND " ++ insert_change_sql("f.id") ++ ">ho.aread AND " ++ document_reader_sql("f") ++ " ORDER BY f.seq LIMIT 1))"

def detail_sql(+reader: String, +player: String) -> String:
  String.concat([cte_sql(reader,"s.id=" ++ C.q(player)),
    "SELECT json_object('player',ho.player,'dispatcher',ho.dispatcher,'assignment',json_object('id',ho.aid,'kind',ho.akind,'body',ho.body),",
    "'source',json((SELECT coalesce(json_group_array(json_object('id',id,'part',part,'kind',kind,'sender',sender,'body',body)),json('[]')) FROM (SELECT * FROM src WHERE src.player=ho.player ORDER BY seq))),",
    share_fields_sql(),
    ",'missingLines',json((SELECT coalesce(json_group_array(line),json('[]')) FROM (SELECT line FROM jd WHERE jd.player=ho.player AND NOT carried ORDER BY seq,pos))),",
    "'firstReport',", first_report_sql(), ") FROM ho;"])

def list_sql(+reader: String) -> String:
  String.concat([cte_sql(reader,"1"),
    "SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_object('player',ho.player,'assignmentId',ho.aid,'dispatcher',ho.dispatcher,",
    share_fields_sql(), ") AS item FROM ho ORDER BY ho.player);"])

def show_result(+player: String, +saved: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(Tx.trim_nl(saved)),
    IO.die(Unit,1,"No current assignment is visible for " ++ player ++ "."),
    IO.write(saved))

def show(+db: String, +player: String, sql: String) -> IO(Unit):
  do IO<Unit>:
    saved : String <- IO.try(String,DB.Sql.read(db,sql))
    show_result(player,saved)

def execute(db: String, session: String, +verb: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: show(db,"any session",list_sql(session))
    case +player <> Nil{}: show(db,player,detail_sql(session,player))
    case other: IO.die(Unit,2,"Use handoff [PLAYER].")

law handoff_without_player_reads_visible_assignments:
  for +db: String
  for +session: String
  {execute(db,session,"handoff",Nil{}) == show(db,"any session",list_sql(session)) : IO(Unit)}

def handoff_without_player_reads_visible_assignments(db, session):
  {==}

law handoff_of_a_player_reads_its_assignment:
  for +db: String
  for +session: String
  for +player: String
  {execute(db,session,"handoff",[player]) == show(db,player,detail_sql(session,player)) : IO(Unit)}

def handoff_of_a_player_reads_its_assignment(db, session, player):
  {==}
