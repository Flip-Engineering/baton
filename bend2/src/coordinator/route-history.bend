import Base
import ../coordinator/commands.bend as C
import ./subscription-fallback.bend as Subs
import ./usage.bend as Usage
import ../git/process.bend as Process
import ../git/text.bend as Tx
import ../git/types.bend as Run
import ../host/control.bend as Host
import ../host/files.bend as F
import ../host/sqlite.bend as DB
import ../host/text.bend as T

def scalar(+db: String, +json: String, field: String) -> IO(String):
  do IO<String>:
    +value : String <- IO.try(String,DB.Sql.read(db,"SELECT coalesce(json_extract(" ++ C.q(json) ++ "," ++ C.q(field) ++ "),'');"))
    IO.pure(String,Tx.trim_nl(value))

def active_sql(+session: String) -> String:
  "SELECT coalesce((SELECT " ++ C.route_handoff_record("s.id") ++ " FROM sessions s WHERE s.id=" ++ C.q(session) ++ " AND s.native=''),'');"

def profile_store(+db: String, +session: String, +harness: String) -> IO(String):
  do IO<String>:
    path : String <- Subs.profile_record_path(db,session)
    text : String <- Subs.file_text(path)
    +record : String <- IO.pure(String,Subs.last_line(Tx.split_lines(text)))
    +recorded : String <- IO.pure(String,Subs.record_harness(record))
    IO.pure(String,Bool.pick(String,Bool.or(String.is_empty(recorded),String.eq(recorded,harness)),Subs.record_store(record),""))

def retained_transcript(+db: String, +session: String, +harness: String, +native: String) -> IO(String):
  do IO<String>:
    path : String <- Subs.history_path(db,session)
    text : String <- Subs.file_text(path)
    +record : String <- IO.pure(String,Subs.last_line(Tx.split_lines(text)))
    +line : String <- IO.pure(String,Bool.pick(String,String.is_empty(record),"{}",record))
    saved : String <- IO.try(String,DB.Sql.read(db,"SELECT CASE WHEN json_extract(" ++ C.q(line) ++ ",'$.harness')=" ++ C.q(harness) ++ " AND json_extract(" ++ C.q(line) ++ ",'$.native')=" ++ C.q(native) ++ " THEN coalesce(json_extract(" ++ C.q(line) ++ ",'$.historyPath'),'') ELSE '' END;"))
    IO.pure(String,Tx.trim_nl(saved))

def located(+db: String, result: Run.RunRes) -> IO(String):
  match result:
    case Run.RRun{Run.SExit{code},out}: Bool.pick(IO(String),U32.is_eq(code,0),scalar(db,Tx.trim_nl(out),"$.path"),IO.pure(String,""))
    case other: IO.pure(String,"")

def locate_provider(+db: String, +session: String, +harness: String, +native: String, +cwd: String) -> IO(String):
  do IO<String>:
    +script : String <- Subs.helper_script()
    store : String <- profile_store(db,session,harness)
    answer : Run.RunRes <- Process.runFull(["node",script,"locate",harness,"",cwd,native,store],".")
    located(db,answer)

def locate_provider_history(+db: String, +session: String, +harness: String, +native: String, cwd: String) -> IO(String):
  do IO<String>:
    +existing : String <- retained_transcript(db,session,harness,native)
    Bool.pick(IO(String),String.is_empty(existing),locate_provider(db,session,harness,native,cwd),IO.pure(String,existing))

def transcript(+db: String, +session: String, harness: String, +native: String, cwd: String) -> IO(String):
  match harness:
    case "omp": do IO<String>:
      storage : String <- IO.try(String,DB.Sql.read(db,Usage.storage_sql(db,session)))
      Usage.usage_source(Tx.trim_nl(storage),db ++ ".sessions",native)
    case "codex": locate_provider_history(db,session,"codex",native,cwd)
    case "claude-code": locate_provider_history(db,session,"claude-code",native,cwd)
    case _: IO.pure(String,"")

def retained_output(+directory: String, existing: String) -> IO(String):
  match existing:
    case "": Bool.pick(IO(String),String.is_empty(directory),IO.pure(String,""),
      do IO<String>:
        +path : String <- IO.pure(String,directory ++ "/stdout")
        size : U32 <- IO.try(U32,F.Files.size(path))
        IO.pure(String,Bool.pick(String,U32.is_eq(size,0),"",path)))
    case path: IO.pure(String,path)

# A native terminal event can also be stored as a report when the adapter has
# no authored result. The complete frame remains available in its native log.
def history_body_sql() -> String:
  "CASE WHEN t.event=m.body AND json_valid(t.event) THEN coalesce(CASE WHEN json_type(t.event,'$.nativeEvent.error.message')='text' THEN json_extract(t.event,'$.nativeEvent.error.message') END,CASE WHEN json_type(t.event,'$.error.message')='text' THEN json_extract(t.event,'$.error.message') END,CASE WHEN json_type(t.event,'$.result')='text' THEN json_extract(t.event,'$.result') END,'Native turn ended with ' || coalesce(json_extract(t.event,'$.type'),json_extract(t.event,'$.payload_type'),'a terminal result')) ELSE m.body END"

# The projection reads Baton records in sequence. Provider frames remain in
# the native transcript and are referenced by its path.
def history_sql(+session: String, +record: String, +path: String, +direct: String) -> String:
  "SELECT json_object('session',s.id,'brief',coalesce((SELECT id FROM messages WHERE seq=" ++ C.task_assignment_sql("s.id") ++ "),json_extract(" ++ C.q(direct) ++ ",'$.id')),'worktree',s.workspace,'branch',s.branch,'previous',json_set(json_extract(" ++ C.q(record) ++ ",'$.previous'),'$.transcript',nullif(" ++ C.q(path) ++ ",'')),'directTask',json_extract(" ++ C.q(direct) ++ ",'$.body'),'messages',json((SELECT coalesce(json_group_array(json(item)),'[]') FROM (SELECT json_object('id',m.id,'sender',m.sender,'recipient',m.recipient,'kind',m.kind,'body'," ++ history_body_sql() ++ ",'owed',json(CASE WHEN m.recipient=s.id AND " ++ C.owed_sql("m") ++ " THEN 'true' ELSE 'false' END)) AS item FROM messages m LEFT JOIN turns t ON t.id=m.id WHERE m.sender=s.id OR m.recipient=s.id ORDER BY m.seq)))) FROM sessions s WHERE s.id=" ++ C.q(session) ++ ";"

def saved_direct(+db: String, +session: String, exists: Bool) -> IO(String):
  match exists:
    case False{}: IO.pure(String,"{}")
    case True{}: IO.try(String,DB.Sql.read(db,"SELECT coalesce((SELECT json_object('id',r.id,'body',r.task) FROM direct_turn_requests r WHERE r.session=" ++ C.q(session) ++ " AND NOT EXISTS(SELECT 1 FROM messages task WHERE task.id=r.id||':task-input') AND (EXISTS(SELECT 1 FROM executions e WHERE e.session=r.session AND e.id=r.id) OR EXISTS(SELECT 1 FROM messages m WHERE m.id=r.id||':route-guidance' AND m.recipient=r.session AND " ++ C.owed_sql("m") ++ ")) ORDER BY r.rowid DESC LIMIT 1),'{}');"))

def file_contents(+db: String, +session: String, +record: String) -> IO(String):
  do IO<String>:
    harness : String <- scalar(db,record,"$.previous.harness")
    +native : String <- scalar(db,record,"$.previous.native")
    cwd : String <- scalar(db,record,"$.previous.workspace")
    directory : String <- scalar(db,record,"$.previous.directory")
    found : String <- Bool.pick(IO(String),String.is_empty(native),IO.pure(String,""),transcript(db,session,harness,native,cwd))
    path : String <- retained_output(directory,found)
    table : String <- IO.try(String,DB.Sql.read(db,"SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='direct_turn_requests');"))
    task : String <- saved_direct(db,session,String.eq(table,"1\n"))
    IO.try(String,DB.Sql.read(db,history_sql(session,record,path,Tx.trim_nl(task))))

def store_history(+db: String, session: String, +path: String, record: String, found: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match found:
    case Done{value}: IO.pure(Result<&1,&1,U32 & String,String>,Done{value})
    case Fail{(+code,error)}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),U32.is_eq(code,2),
      do IO<Result<&1,&1,U32 & String,String>>:
        +document : String <- file_contents(db,session,record)
        +staging : String <- IO.pure(String,path ++ ".pending")
        # The session lock owns this attempt. Replace any unfinished write from
        # a dead process before publishing the complete private history file.
        removed : Unit <- IO.try(Unit,F.Files.remove(staging))
        written : Unit <- IO.try(Unit,F.Files.write_private(staging,document))
        published : Unit <- IO.try(Unit,F.Files.rename(staging,path))
        IO.pure(Result<&1,&1,U32 & String,String>,Done{document}),
      IO.pure(Result<&1,&1,U32 & String,String>,Fail{(code,error)}))

def compact_prompt(+db: String, +session: String, +attempt: String, record: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    +file : String <- IO.try(String,Host.Control.output(attempt ++ ".history.json"))
    found : Result<&1,&1,U32 & String,String> <- T.Text.read_regular(file)
    +document : String <- IO.try(String,store_history(db,session,file,record,found))
    +brief : String <- scalar(db,document,"$.brief")
    +worktree : String <- scalar(db,document,"$.worktree")
    +branch : String <- scalar(db,document,"$.branch")
    IO.pure(Result<&1,&1,U32 & String,String>,Done{"Continue your Baton assignment from the history file " ++ file ++ ". Open the file for your brief (" ++ brief ++ "), the latest messages and verdicts, and your retained task. Work in " ++ worktree ++ " on branch " ++ branch ++ ". Use baton read for owed messages you act on, baton report to update your coordinator, and baton completion-request when the work is ready."})

def initial_prompt(+db: String, +session: String, +attempt: String, prompt: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    +record : String <- IO.try(String,DB.Sql.read(db,active_sql(session)))
    Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(Tx.trim_nl(record)),IO.pure(Result<&1,&1,U32 & String,String>,Done{prompt}),compact_prompt(db,session,attempt,Tx.trim_nl(record)))
