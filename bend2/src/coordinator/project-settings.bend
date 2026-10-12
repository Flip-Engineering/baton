# Project settings for issue #703. One JSON document per project at
# <project-key>/baton2/settings.json holds named route defaults, context
# module policy and ordered subscription profile defaults. The strict schema
# and the atomic save live in the packaged project-settings helper; this
# module resolves the project key, gathers session overrides and applies
# named routes through the existing join, recruit and configure paths.
import Base
import ../coordinator/commands.bend as C
import ./project-key.bend as Key
import ./recruit.bend as Recruit
import ./control.bend as Control
import ./subscription-fallback.bend as Subs
import ../host/sqlite.bend as DB
import ../host/session-lock.bend as Lock
import ../host/control.bend as Host
import ../git/process.bend as Proc
import ../git/types.bend as T
import ../git/text.bend as Tx

def settings_helper(+helper: String) -> String:
  Bool.pick(String,String.is_empty(helper),"",Subs.directory_of(helper) ++ "/project-settings.mjs")

def settings_helper_of(identity: String & String) -> String:
  (registry,helper)=identity
  settings_helper(helper)

def helper_script() -> IO(String):
  do IO<String>:
    +executable : String <- IO.try(String,Lock.SessionLock.executable())
    identity : String & String <- IO.try(String & String,Host.Control.identity(executable))
    IO.pure(String,settings_helper_of(identity))

# A nonzero helper exit carries its own cause on stdout; a refused lookup
# advances nothing and writes nothing.
def helper_answer(run: T.RunRes) -> IO(String):
  match run:
    case T.RRun{T.SExit{+code}, +out}:
      Bool.pick(IO(String),U32.is_eq(code, 0),IO.pure(String,out),IO.die(String,code,Tx.trim_nl(out)))
    case T.RRun{T.SSignal{num}, out}: IO.die(String,1,"project settings helper stopped on signal")
    case T.RSpawn{detail}: IO.die(String,1,detail)

def session_text(+db: String, +session: String, +column: String) -> IO(String):
  do IO<String>:
    value : String <- IO.try(String,DB.Sql.query(db,"SELECT " ++ column ++ " FROM sessions WHERE id=" ++ C.q(session) ++ ";"))
    IO.pure(String,Tx.trim_nl(value))

# The last per-session profile record line: the record stays the
# authoritative selection while settings hold only defaults.
def session_record(+db: String, +session: String) -> IO(String):
  do IO<String>:
    saved : String <- IO.try(String,DB.Sql.query(db,Subs.profile_record_sql(db,session)))
    recorded : String <- Subs.file_text(Tx.trim_nl(saved))
    IO.pure(String,Subs.last_line(Tx.split_lines(recorded)))

def read_without_session(+settings: String, +profiles: String, +context: String) -> IO(Unit):
  do IO<Unit>:
    script : String <- helper_script()
    run : T.RunRes <- Proc.runFull(["node",script,"--read",settings,profiles,context,"","","","","","",""],".")
    answer : String <- helper_answer(run)
    IO.write(answer)

def read_with_session(+db: String, +session: String, +settings: String, +profiles: String, +context: String) -> IO(Unit):
  do IO<Unit>:
    +harness : String <- session_text(db,session,"harness")
    +model : String <- session_text(db,session,"model")
    +effort : String <- session_text(db,session,"effort")
    +record : String <- session_record(db,session)
    +label : String <- IO.pure(String,Subs.record_current(harness,record))
    +store : String <- IO.pure(String,Subs.record_source(harness,record))
    script : String <- helper_script()
    run : T.RunRes <- Proc.runFull(["node",script,"--read",settings,profiles,context,session,harness,model,effort,label,store],".")
    answer : String <- helper_answer(run)
    IO.write(answer)

# Reading settings never modifies the recorded route or profile record.
def read(+db: String, +path: String, +session: String) -> IO(Unit):
  do IO<Unit>:
    +key : String <- Key.project_key(path)
    +settings : String <- IO.pure(String,Key.settings_path(key))
    +profiles : String <- IO.pure(String,db ++ ".profiles")
    +canonical : String <- IO.try(String,Host.Control.workspace(path))
    +context : String <- IO.pure(String,canonical ++ "/.baton/context.json")
    Bool.pick(IO(Unit),String.is_empty(session),read_without_session(settings,profiles,context),read_with_session(db,session,settings,profiles,context))

# Saving replaces only the settings document. Session rows, parentage,
# workspaces, native conversations, endpoints, pending input, receipts,
# turns, reports, profile and history records and stops stay untouched.
def save(+path: String, +file: String) -> IO(Unit):
  do IO<Unit>:
    +key : String <- Key.project_key(path)
    +settings : String <- IO.pure(String,Key.settings_path(key))
    script : String <- helper_script()
    run : T.RunRes <- Proc.runFull(["node",script,"--save",settings,file],".")
    answer : String <- helper_answer(run)
    IO.write(answer)

def route_document(+key: String, +name: String) -> IO(String):
  do IO<String>:
    script : String <- helper_script()
    run : T.RunRes <- Proc.runFull(["node",script,"--resolve-route",Key.settings_path(key),name],".")
    helper_answer(run)

def route_field(+db: String, +document: String, +field: String) -> IO(String):
  do IO<String>:
    value : String <- IO.try(String,DB.Sql.query(db,"SELECT json_extract(" ++ C.q(document) ++ ",'$." ++ field ++ "');"))
    IO.pure(String,Tx.trim_nl(value))

# The external store bound to a route profile label for its harness, or ""
# when the route names no profile. An unknown or wrong-harness label
# refuses before any session is created or changed.
def profile_store_name(+db: String, +key: String, +harness: String, +label: String) -> IO(String):
  do IO<String>:
    script : String <- helper_script()
    run : T.RunRes <- Proc.runFull(["node",script,"--resolve-profile",Key.settings_path(key),harness,label],".")
    +answer : String <- helper_answer(run)
    route_field(db,answer,"store")

def validated_profile_store(+db: String, +key: String, +harness: String, +label: String) -> IO(String):
  Bool.pick(IO(String),String.is_empty(label),IO.pure(String,""),profile_store_name(db,key,harness,label))

def record_profile_store(+db: String, +session: String, +harness: String, +label: String, +store: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(store),IO.pure(Unit,Unit{}),Subs.record_named_profile(db,session,harness,label,store))

def missing_session(+id: String) -> IO(String):
  IO.die(String,2,"No recorded session carries that identity. Recruit a new session; pass the project checkout as its workspace.")

def recorded_workspace(+db: String, +id: String) -> IO(String):
  do IO<String>:
    workspace : String <- IO.try(String,DB.Sql.query(db,"SELECT workspace FROM sessions WHERE id=" ++ C.q(id) ++ ";"))
    +trimmed : String <- IO.pure(String,Tx.trim_nl(workspace))
    Bool.pick(IO(String),String.is_empty(trimmed),missing_session(id),IO.pure(String,trimmed))

# Creation from a named route keeps ordinary explicit creation available;
# explicit harness, model and effort remain supported through join.
def join_route(+db: String, +id: String, +parent: String, +route: String, +path: String) -> IO(Unit):
  do IO<Unit>:
    +key : String <- Key.project_key(path)
    +document : String <- route_document(key,route)
    +harness : String <- route_field(db,document,"harness")
    +model : String <- route_field(db,document,"model")
    +effort : String <- route_field(db,document,"effort")
    +label : String <- route_field(db,document,"profile")
    +store : String <- validated_profile_store(db,key,harness,label)
    joined : Unit <- Recruit.join(db,id,parent,harness,model,effort,path)
    record_profile_store(db,id,harness,label,store)

def recruit_route(+db: String, +id: String, +parent: String, +route: String, +repo: String, branch: String, +path: String, base: String) -> IO(Unit):
  do IO<Unit>:
    +key : String <- Key.project_key(repo)
    +document : String <- route_document(key,route)
    +harness : String <- route_field(db,document,"harness")
    +model : String <- route_field(db,document,"model")
    +effort : String <- route_field(db,document,"effort")
    +label : String <- route_field(db,document,"profile")
    +store : String <- validated_profile_store(db,key,harness,label)
    recruited : Unit <- Recruit.recruit(db,id,parent,harness,model,effort,repo,branch,path,base)
    record_profile_store(db,id,harness,label,store)

# Explicit named configuration reuses the caller-provided expected-route
# fence unchanged: a delayed caller whose expectation no longer matches the
# recorded route refuses without changing the Player.
def configure_route(+db: String, +id: String, +route: String, +expected_harness: String, +expected_model: String, +expected_effort: String, cmd: String, log: String) -> IO(String):
  do IO<String>:
    +workspace : String <- recorded_workspace(db,id)
    +key : String <- Key.project_key(workspace)
    +document : String <- route_document(key,route)
    +harness : String <- route_field(db,document,"harness")
    +model : String <- route_field(db,document,"model")
    +effort : String <- route_field(db,document,"effort")
    +label : String <- route_field(db,document,"profile")
    +store : String <- validated_profile_store(db,key,harness,label)
    saved : String <- Control.configure(db,id,harness,model,effort,cmd,log,expected_harness,expected_model,expected_effort)
    +done : Unit <- record_profile_store(db,id,harness,label,store)
    IO.pure(String,saved)
