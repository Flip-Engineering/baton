import Base
import ../coordinator/commands.bend as C
import ./agent-actions.bend as A
import ./agent-native.bend as Native
import ./message-batch.bend as Batch
import ./urgent-climb.bend as Climb
import ../context/raw.bend as Raw
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx
import ../json/canonical.bend as J

# The urgent verb. With a text it sends an urgent message from the caller to its
# current coordinator through ordinary message admission, which delivers it and
# wakes the recipient, and then evaluates the climb (urgent-climb.bend). With no
# argument it reads the caller's urgent messages, sent and held.

def usage() -> String:
  "urgent accepts TEXT, --text TEXT or --file PATH, or no argument to read your urgent messages."

def body(args: List<String>) -> A.Body:
  match args:
    case Nil{}: A.Missing{}
    case "--text" <> value <> Nil{}: A.Text{value}
    case "--file" <> path <> Nil{}: A.File{path}
    case +value <> Nil{}: Bool.pick(A.Body,Tx.starts_with(value,"--"),A.Bad{usage()},A.Text{value})
    case other: A.Bad{usage()}

# The time a row of urgent_delivery or messages was committed.
def committed(+row: String) -> String:
  C.committed_at_sql(row)

# One level of an urgent message: the session that held it, the delivery, the
# time it was delivered, the holder's first read and the holder's first
# message to the original sender after the delivery, which is its answer.
def level_item(+level: String) -> String:
  "json_object('level'," ++ level ++ ".level,'session'," ++ level ++ ".recipient,'id'," ++ level ++ ".id,'deliveredAt'," ++ committed(level)
  ++ ",'firstReadAt',(SELECT min(urgent_read.recorded_at) FROM native_changes urgent_read WHERE urgent_read.entity='message' AND urgent_read.entity_id=" ++ level ++ ".id AND urgent_read.kind='read')"
  ++ ",'answerId',(SELECT urgent_answer.id FROM messages urgent_answer WHERE urgent_answer.sender=" ++ level ++ ".recipient AND urgent_answer.recipient=" ++ level ++ ".sender AND urgent_answer.seq>" ++ level ++ ".seq ORDER BY urgent_answer.seq LIMIT 1)"
  ++ ",'answeredAt',(SELECT " ++ committed("urgent_answer") ++ " FROM messages urgent_answer WHERE urgent_answer.sender=" ++ level ++ ".recipient AND urgent_answer.recipient=" ++ level ++ ".sender AND urgent_answer.seq>" ++ level ++ ".seq ORDER BY urgent_answer.seq LIMIT 1))"

# One urgent message: its origin, the current holder, whether a level answered
# it, and every level in order.
def message_item(+origin: String, +reader: String) -> String:
  "json_object('id'," ++ origin ++ ".id,'role',CASE WHEN " ++ origin ++ ".sender=" ++ reader ++ " THEN 'sent' ELSE 'held' END,'sender'," ++ origin ++ ".sender,'body'," ++ origin ++ ".body,'sentAt'," ++ committed(origin)
  ++ ",'holder',(SELECT urgent_top.recipient FROM urgent_delivery urgent_top WHERE urgent_top.urgent_key=" ++ origin ++ ".urgent_key ORDER BY urgent_top.level DESC LIMIT 1)"
  ++ ",'answered',json(CASE WHEN " ++ Climb.answered_sql(origin ++ ".urgent_key") ++ " THEN 'true' ELSE 'false' END)"
  ++ ",'levels',json(coalesce((SELECT json_group_array(json(urgent_item)) FROM (SELECT " ++ level_item("urgent_level") ++ " AS urgent_item FROM urgent_delivery urgent_level WHERE urgent_level.urgent_key=" ++ origin ++ ".urgent_key ORDER BY urgent_level.level)),'[]')))"

def read_sql(+session: String) -> String:
  +reader = C.q(session)
  "WITH " ++ Climb.deliveries_cte() ++ " SELECT json_object('session'," ++ reader ++ ",'urgent',json(coalesce((SELECT json_group_array(json(item)) FROM (SELECT " ++ message_item("urgent_origin",reader) ++ " AS item FROM urgent_delivery urgent_origin WHERE urgent_origin.level=1 AND (urgent_origin.sender=" ++ reader ++ " OR EXISTS(SELECT 1 FROM urgent_delivery urgent_mine WHERE urgent_mine.urgent_key=urgent_origin.urgent_key AND urgent_mine.recipient=" ++ reader ++ ")) ORDER BY urgent_origin.seq)),'[]')));"

def sent_sql(+session: String, +id: String) -> String:
  "WITH " ++ Climb.deliveries_cte() ++ " SELECT coalesce((SELECT " ++ message_item("urgent_origin",C.q(session)) ++ " FROM urgent_delivery urgent_origin WHERE urgent_origin.id=" ++ C.q(id) ++ "),'null');"

def read(+db: String, +session: String) -> IO(Unit):
  do IO<Unit>:
    saved : String <- IO.try(String,DB.Sql.read(db,read_sql(session)))
    IO.write(Tx.trim_nl(saved) ++ "\n")

def coordinator_sql(+session: String) -> String:
  "SELECT coalesce(" ++ C.current_coordinator_sql(C.q(session)) ++ ",'');"

def missing(+session: String) -> String:
  "{\"error\":\"urgent-recipient-missing\",\"session\":" ++ J.string_literal(session) ++ ",\"condition\":\"The session has no current coordinator: no recorded parent or ancestor that is not over, and no registered operator for a parentless Conductor.\"}"

# The message goes through ordinary admission and wake, then the climb runs
# once, so a coordinator that cannot run passes it on at once.
def admitted(+db: String, +session: String, +coordinator: String, +text: String) -> IO(Unit):
  do IO<Unit>:
    random : String <- IO.try(String,DB.Sql.read(db,"SELECT lower(hex(randomblob(16)));"))
    +id : String = "urgent:1:" ++ session ++ ":" ++ Tx.trim_nl(random)
    item : String <- Batch.send_one(db,"0",id,session,coordinator,"urgent",text)
    climbed : Unit <- Climb.climb(db)
    view : String <- IO.try(String,DB.Sql.read(db,sent_sql(session,id)))
    IO.write("{\"sent\":" ++ item ++ ",\"urgent\":" ++ Tx.trim_nl(view) ++ "}\n")

def addressed(+db: String, +session: String, +text: String) -> IO(Unit):
  do IO<Unit>:
    row : String <- IO.try(String,DB.Sql.read(db,coordinator_sql(session)))
    +coordinator : String = Tx.trim_nl(row)
    Bool.pick(IO(Unit),String.is_empty(coordinator),IO.die(Unit,2,missing(session)),admitted(db,session,coordinator,text))

def raw_text(read: Raw.RawRead) -> Result<&1,&1,U32 & String,String>:
  match read:
    case Raw.RawText{value}: Done{value}
    case Raw.RawInvalidUtf8{offset}: Fail{(2,"invalidUtf8 byte " ++ offset)}
    case Raw.RawNul{offset}: Fail{(2,"embeddedNul byte " ++ offset)}
    case Raw.RawBom{}: Fail{(2,"leadingBom")}

def file_text(result: Result<&1,&1,U32 & String,Raw.RawRead>) -> Result<&1,&1,U32 & String,String>:
  match result:
    case Fail{error}: Fail{error}
    case Done{value}: raw_text(value)

def stdin_text(stdin: Native.Stdin) -> Result<&1,&1,U32 & String,String>:
  match stdin:
    case Native.Captured{value}: Done{value}
    case Native.CaptureFailed{code,cause}: Fail{(code,"stdin: " ++ cause)}
    case Native.Unused{}: Fail{(2,"stdin was not read.")}

# PATH - reads standard input, as send does.
def file_read(+db: String, path: String, stdin: Bool) -> IO(Result<&1,&1,U32 & String,String>):
  match stdin:
    case True{}: do IO<Result<&1,&1,U32 & String,String>>:
      captured : Native.Stdin <- Native.capture_shared(db,True{})
      IO.pure(Result<&1,&1,U32 & String,String>,stdin_text(captured))
    case False{}: do IO<Result<&1,&1,U32 & String,String>>:
      read : Result<&1,&1,U32 & String,Raw.RawRead> <- Raw.Raw.read_text_utf8(path)
      IO.pure(Result<&1,&1,U32 & String,String>,file_text(read))

def file_body(+db: String, +path: String) -> IO(Result<&1,&1,U32 & String,String>):
  file_read(db,path,String.eq(path,"-"))

def text_sent(+db: String, +session: String, result: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  match result:
    case Fail{(code,cause)}: IO.die(Unit,2,cause)
    case Done{text}: addressed(db,session,text)

def selected(+db: String, +session: String, body: A.Body) -> IO(Unit):
  match body:
    case A.Missing{}: read(db,session)
    case A.Bad{cause}: IO.die(Unit,2,cause)
    case A.Text{text}: addressed(db,session,text)
    case A.File{path}: do IO<Unit>:
      result : Result<&1,&1,U32 & String,String> <- file_body(db,path)
      text_sent(db,session,result)

def execute(+db: String, +session: String, +verb: String, args: List<String>) -> IO(Unit):
  selected(db,session,body(args))
