import Base
import ./commands.bend as C
import ./message-status.bend as Status
import ./store.bend as Store
import ../context/request.bend as Req
import ../host/sqlite.bend as DB
import ../host/instance.bend as Custody
import ../host/session-lock.bend as Lock
import ../host/text.bend as Text
import ../git/text.bend as Tx

# Administrative commands leave observations unchanged. The native launch binds
# its database, actor and exact admitted directory in the inherited environment.
def field_decoded(decoded: Req.Scalar) -> IO(String):
  match decoded:
    case Req.ScalarText{value}: IO.pure(String,value)
    case other: IO.die(String,22,"Input status field could not be decoded: " ++ Req.scalar_reason(other))

def field(encoded: String) -> IO(String):
  field_decoded(Req.decode_scalar_utf8(Tx.hex_decode(Tx.trim_nl(encoded))))

def environment_result(result: Result<&1,&1,U32 & String,String>) -> IO(String):
  match result:
    case Done{value}: IO.pure(String,value)
    case Fail{(+code,cause)}:
      Bool.pick(IO(String),U32.is_eq(code,2),IO.pure(String,""),IO.die(String,code,cause))

def environment(name: String) -> IO(String):
  do IO<String>:
    value : Result<&1,&1,U32 & String,String> <- IO.get_env(name)
    environment_result(value)

def context_if(+db: String, selected_db: String, same: Bool) -> IO(String):
  match same:
    case False{}: IO.pure(String,"")
    case True{}: do IO<String>:
      absolute_db : String <- IO.try(String,Lock.SessionLock.canonical(db))
      absolute_selected : String <- IO.try(String,Lock.SessionLock.canonical(selected_db))
      Bool.pick(IO(String),String.eq(absolute_db,absolute_selected),environment("BATON_ATTEMPT_DIRECTORY"),IO.pure(String,""))

def context(+db: String, +session: String) -> IO(String):
  do IO<String>:
    selected : String <- environment("BATON_SESSION")
    +selected_db : String <- environment("BATON_DATABASE")
    context_if(db,selected_db,Bool.and(String.eq(selected,session),Bool.not(String.is_empty(selected_db))))

def present(+db: String) -> IO(Bool):
  do IO<Bool>:
    value : String <- IO.try(String,DB.Sql.read(db,Status.present_sql()))
    IO.pure(Bool,String.eq(value,"1\n"))

def decorate_if(+db: String, +saved: String, +read: Bool, known: Bool) -> IO(String):
  match known:
    case False{}: IO.pure(String,saved)
    case True{}: do IO<String>:
      count : String <- IO.try(String,DB.Sql.read(db,"SELECT count(*) FROM message_reads;"))
      Bool.pick(IO(String),String.eq(count,"0\n"),IO.pure(String,saved),
        (do IO<String>:
          value : String <- IO.try(String,DB.Sql.read(db,Status.decorate_sql(saved,read)))
          IO.pure(String,Tx.trim_nl(value))))

def decorate(+db: String, saved: String, read: Bool) -> IO(String):
  do IO<String>:
    known : Bool <- present(db)
    decorate_if(db,saved,read,known)

def record_fields(+db: String, +session: String, +directory: String, +saved: String, read: Bool, fields: List<String>) -> IO(Unit):
  match fields:
    case attempt_hex <> native_hex <> Nil{}: do IO<Unit>:
      +attempt : String <- field(attempt_hex)
      +native : String <- field(native_hex)
      +witness : String <- IO.try(String,Custody.Instance.input_witness(db,directory))
      live : String <- IO.try(String,DB.Sql.read(db,"SELECT json_extract(" ++ C.q(witness) ++ ",'$.live');"))
      identity : String <- IO.try(String,DB.Sql.read(db,"SELECT hex(json_extract(" ++ C.q(witness) ++ ",'$.identity'));"))
      Bool.pick(IO(Unit),String.eq(live,"1\n"),
        (do IO<Unit>:
          bound : String <- field(Tx.trim_nl(identity))
          stored : String <- IO.try(String,Store.transact_sql(db,Status.record_sql(session,directory,attempt,native,bound,saved,read)))
          IO.pure(Unit,Unit{})),
        IO.die(Unit,2,"The owned input action has no matching live native process birth. Read status remains unrecorded."))
    case other: IO.die(Unit,2,"The owned input action has no matching active execution, native conversation and stop state. Read status remains unrecorded.")

def record(+db: String, +session: String, +directory: String, saved: String, read: Bool) -> IO(Unit):
  do IO<Unit>:
    ensured : Unit <- Store.ensure_before_begin(db)
    fields : String <- IO.try(String,DB.Sql.read(db,Status.current_sql(session,directory)))
    record_fields(db,session,directory,saved,read,Tx.split_tabs(Tx.trim_nl(fields)))

def after_output(db: String, session: String, +directory: String, saved: String, read: Bool, output: Result<&1,&1,U32 & String,Unit>) -> IO(Unit):
  match output:
    case Fail{error}: IO.pass(Unit,Fail{error})
    case Done{unit}:
      Bool.pick(IO(Unit),String.is_empty(directory),IO.pure(Unit,Unit{}),record(db,session,directory,saved,read))

def output(+db: String, +session: String, +saved: String, +read: Bool) -> IO(Unit):
  do IO<Unit>:
    directory : String <- context(db,session)
    visible : String <- decorate(db,saved,read)
    written : Result<&1,&1,U32 & String,Unit> <- Text.Text.control_output(visible ++ "\n")
    after_output(db,session,directory,saved,read,written)

def settled_witness(+db: String, +session: String, +attempt: String, +witness: String, complete: Bool) -> IO(Unit):
  match complete:
    case False{}: IO.pure(Unit,Unit{})
    case True{}: do IO<Unit>:
      raw : String <- IO.try(String,DB.Sql.read(db,"SELECT hex(json_extract(" ++ C.q(witness) ++ ",'$.identity'));"))
      identity : String <- field(Tx.trim_nl(raw))
      handled : String <- IO.try(String,Store.transact_sql(db,Status.settle_sql(session,attempt,identity)))
      IO.pure(Unit,Unit{})

def settled_directory(+db: String, +session: String, +attempt: String, directory: String) -> IO(Unit):
  do IO<Unit>:
    path : String <- field(Tx.trim_nl(directory))
    +witness : String <- IO.try(String,Custody.Instance.input_witness(db,path))
    complete : String <- IO.try(String,DB.Sql.read(db,"SELECT json_extract(" ++ C.q(witness) ++ ",'$.complete');"))
    settled_witness(db,session,attempt,witness,String.eq(complete,"1\n"))

def settle_reads(+db: String, +session: String, +attempt: String, read: Bool) -> IO(Unit):
  match read:
    case False{}: IO.pure(Unit,Unit{})
    case True{}: do IO<Unit>:
      count : String <- IO.try(String,DB.Sql.read(db,Status.count_sql(session,attempt)))
      Bool.pick(IO(Unit),String.eq(count,"0\n"),IO.pure(Unit,Unit{}),
        (do IO<Unit>:
          directory : String <- IO.try(String,DB.Sql.read(db,Status.directory_sql(session,attempt)))
          settled_directory(db,session,attempt,directory)))

def settle_if(+db: String, session: String, attempt: String, success: Bool) -> IO(Unit):
  match success:
    case False{}: IO.pure(Unit,Unit{})
    case True{}: do IO<Unit>:
      known : Bool <- present(db)
      settle_reads(db,session,attempt,known)
