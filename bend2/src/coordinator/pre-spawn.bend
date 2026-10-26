import Base
import ../coordinator/commands.bend as C
import ../host/sqlite.bend as DB
import ../host/files.bend as F
import ../git/text.bend as Tx

# The caller holds the physical session guard. A missing canonical attempt
# directory identifies a receive admission that has no retained native custody.
def selection_sql(+db: String, +session: String, expected: String) -> String:
  "SELECT hex(id)||char(9)||hex(directory) FROM executions WHERE session=" ++ C.q(session)
  ++ " AND mode='retained' AND phase='starting' AND directory=" ++ C.q(db ++ ".attempt-") ++ "||lower(hex(id))"
  ++ " AND NOT " ++ C.stopped_session_sql(C.q(session)) ++ " AND " ++ expected ++ ";"

def release_sql(+session: String, +id: String, +directory: String, expected: String) -> String:
  "UPDATE executions SET phase='exited',status='not spawned: attempt directory absent' WHERE session=" ++ C.q(session)
  ++ " AND id=" ++ C.q(id) ++ " AND directory=" ++ C.q(directory) ++ " AND mode='retained' AND phase='starting'"
  ++ " AND NOT " ++ C.stopped_session_sql(C.q(session)) ++ " AND " ++ expected ++ ";"

def missing(session: String, id: String, directory: String, expected: String, observed: Result<&1,&1,U32 & String,U32>) -> IO(Result<&1,&1,U32 & String,String>):
  match observed:
    case Done{mode}: IO.pure(Result<&1,&1,U32 & String,String>,Done{""})
    case Fail{(+code,cause)}:
      IO.pure(Result<&1,&1,U32 & String,String>,Bool.pick(Result<&1,&1,U32 & String,String>,U32.is_eq(code,2),Done{release_sql(session,id,directory,expected)},Fail{(code,cause)}))

def selected(session: String, expected: String, fields: List<String>) -> IO(Result<&1,&1,U32 & String,String>):
  match fields:
    case id <> directory <> Nil{}: do IO<Result<&1,&1,U32 & String,String>>:
      +path : String = Tx.hex_decode(directory)
      mode : Result<&1,&1,U32 & String,U32> <- F.Files.mode_of(path)
      missing(session,Tx.hex_decode(id),path,expected,mode)
    case other: IO.pure(Result<&1,&1,U32 & String,String>,Done{""})

def prepare_result(session: String, expected: String, saved: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match saved:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
    case Done{value}: selected(session,expected,Tx.split_tabs(Tx.trim_nl(value)))

def prepare(+db: String, +session: String, +expected: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    saved : Result<&1,&1,U32 & String,String> <- DB.Sql.read(db,selection_sql(db,session,expected))
    prepare_result(session,expected,saved)
