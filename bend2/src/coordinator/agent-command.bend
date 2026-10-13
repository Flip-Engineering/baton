import Base
import ./agent-actions.bend as A
import ./commands.bend as C
import ./store.bend as Store
import ./message-batch.bend as Batch
import ./project.bend as Project
import ../host/sqlite.bend as DB
import ../context/raw.bend as Raw
import ../git/text.bend as Tx

def ack_result(+index: String, +id: String, result: Result<&1,&1,U32 & String,String>) -> String:
  match result:
    case Fail{(code,cause)}: Batch.read_failed(index,id,code,cause)
    case Done{+saved}:
      Bool.pick(String,String.is_empty(saved),
        Batch.item_prefix(index,id) ++ ",\"status\":\"absent\",\"cause\":\"No matching message owned by SESSION.\"}",
        Batch.item_prefix(index,id) ++ ",\"status\":\"acknowledged\",\"acknowledgement\":" ++ Tx.trim_nl(saved) ++ "}")

def read_or_ack(+db: String, +session: String, +id: String, +index: U32,
                receipt: String, ack: Bool) -> IO(String):
  match ack:
    case False{}: Batch.read_one(db,U32.show(index),id)
    case True{}: do IO<String>:
      result : Result<&1,&1,U32 & String,String> <- Store.apply(db,C.Ack{id,session,receipt})
      IO.pure(String,ack_result(U32.show(index),id,result))

def ids_tail(+db: String, +session: String, ids: List<String>, +index: U32,
             +receipt: String, +ack: Bool) -> IO(String):
  match ids:
    case Nil{}: IO.pure(String,"]")
    case id <> rest: do IO<String>:
      item : String <- read_or_ack(db,session,id,index,receipt,ack)
      tail : String <- ids_tail(db,session,rest,U32.add(index,1),receipt,ack)
      IO.pure(String,"," ++ item ++ tail)

def ids_json(+db: String, +session: String, ids: List<String>,
             +receipt: String, +ack: Bool) -> IO(String):
  match ids:
    case Nil{}: IO.pure(String,"[]")
    case id <> rest: do IO<String>:
      item : String <- read_or_ack(db,session,id,0,receipt,ack)
      tail : String <- ids_tail(db,session,rest,1,receipt,ack)
      IO.pure(String,"[" ++ item ++ tail)

def generated_id(+session: String, result: Result<&1,&1,U32 & String,String>) -> Result<&1,&1,U32 & String,String>:
  match result:
    case Fail{error}: Fail{error}
    case Done{value}: Done{"message:" ++ session ++ ":" ++ Tx.trim_nl(value)}

def message_id(+db: String, +session: String, +id: String) -> IO(Result<&1,&1,U32 & String,String>):
  Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(id),
    (do IO<Result<&1,&1,U32 & String,String>>:
      random : Result<&1,&1,U32 & String,String> <- DB.Sql.read(db,"SELECT lower(hex(randomblob(16)));")
      IO.pure(Result<&1,&1,U32 & String,String>,generated_id(session,random))),
    IO.pure(Result<&1,&1,U32 & String,String>,Done{id}))

def raw_body(read: Raw.RawRead) -> Result<&1,&1,U32 & String,String>:
  match read:
    case Raw.RawText{value}: Done{value}
    case Raw.RawInvalidUtf8{offset}: Fail{(2,"invalidUtf8 byte " ++ offset)}
    case Raw.RawNul{offset}: Fail{(2,"embeddedNul byte " ++ offset)}
    case Raw.RawBom{}: Fail{(2,"leadingBom")}

def raw_result(result: Result<&1,&1,U32 & String,Raw.RawRead>) -> Result<&1,&1,U32 & String,String>:
  match result:
    case Fail{error}: Fail{error}
    case Done{value}: raw_body(value)

def body_value(body: A.Body) -> IO(Result<&1,&1,U32 & String,String>):
  match body:
    case A.Text{value}: IO.pure(Result<&1,&1,U32 & String,String>,Done{value})
    case A.File{path}: do IO<Result<&1,&1,U32 & String,String>>:
      read : Result<&1,&1,U32 & String,Raw.RawRead> <- Raw.Raw.read_utf8(path)
      IO.pure(Result<&1,&1,U32 & String,String>,raw_result(read))
    case A.Missing{}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,"send body is missing.")})
    case A.Bad{cause}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(2,cause)})

def send_body(+db: String, +session: String, +index: String, +id: String,
              +recipient: String, +kind: String, result: Result<&1,&1,U32 & String,String>) -> IO(String):
  match result:
    case Fail{(code,cause)}: IO.pure(String,Batch.send_refused(index,id,session,recipient,kind,code,cause))
    case Done{body}: Batch.send_one(db,index,id,session,recipient,kind,body)

def send_id(+db: String, +session: String, +index: String, +recipient: String,
            +kind: String, body: A.Body, result: Result<&1,&1,U32 & String,String>) -> IO(String):
  match result:
    case Fail{(code,cause)}: IO.pure(String,Batch.send_refused(index,"",session,recipient,kind,code,cause))
    case Done{id}: do IO<String>:
      value : Result<&1,&1,U32 & String,String> <- body_value(body)
      send_body(db,session,index,id,recipient,kind,value)

def send_item(+db: String, +session: String, index: U32, item: A.Message) -> IO(String):
  match item:
    case A.Item{recipient,id,kind,body}: do IO<String>:
      actual : Result<&1,&1,U32 & String,String> <- message_id(db,session,id)
      send_id(db,session,U32.show(index),recipient,kind,body,actual)

def sends_tail(+db: String, +session: String, items: List<A.Message>, +index: U32) -> IO(String):
  match items:
    case Nil{}: IO.pure(String,"]")
    case item <> rest: do IO<String>:
      saved : String <- send_item(db,session,index,item)
      tail : String <- sends_tail(db,session,rest,U32.add(index,1))
      IO.pure(String,"," ++ saved ++ tail)

def sends_json(+db: String, +session: String, items: List<A.Message>) -> IO(String):
  match items:
    case Nil{}: IO.pure(String,"[]")
    case item <> rest: do IO<String>:
      saved : String <- send_item(db,session,0,item)
      tail : String <- sends_tail(db,session,rest,1)
      IO.pure(String,"[" ++ saved ++ tail)

def execute(+db: String, +session: String, action: A.Action) -> IO(Unit):
  match action:
    case A.Help{action}: IO.write(A.help(action))
    case A.Invalid{cause}: IO.die(Unit,2,cause ++ "\n" ++ A.help(""))
    case A.Inbox{}: do IO<Unit>:
      saved : String <- IO.try(String,Store.read(db,C.Inbox{session}))
      IO.write(saved)
    case A.Read{ids}: do IO<Unit>:
      saved : String <- ids_json(db,session,ids,"",False{})
      IO.write(saved)
    case A.Acknowledge{ids,receipt}: do IO<Unit>:
      saved : String <- ids_json(db,session,ids,receipt,True{})
      IO.write(saved)
    case A.Send{items}: do IO<Unit>:
      saved : String <- sends_json(db,session,items)
      IO.write(saved)

def in_project(path: String, +session: String, action: A.Action) -> IO(Unit):
  match action:
    case A.Help{action}: execute("",session,A.Help{action})
    case A.Invalid{cause}: execute("",session,A.Invalid{cause})
    case valid: do IO<Unit>:
      db : String <- Project.database(path)
      execute(db,session,valid)

def project(path: String, +session: String, args: List<String>) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(session),
    execute("","",A.Invalid{"as requires SESSION; use baton2 as SESSION help."}),
    in_project(path,session,A.parse(args)))

def database(db: String, +session: String, args: List<String>) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(session),
    execute("","",A.Invalid{"as requires SESSION; use baton2 as SESSION help."}),
    execute(db,session,A.parse(args)))

def help() -> String:
  A.help("")
