import Base
import ../host/process.bend as P
import ../host/session-lock.bend as Lock

def models_args(cmd: String, model: String) -> List<String>:
  [cmd,"model-profile","show",model]

def arguments(cmd: String, +model: String, effort: String, task: String) -> List<String>:
  List.append(&1,String,[cmd,"exec","--json","--prompt-file",task,"--model",model,"--reasoning-effort",effort,"--yolo"],Bool.pick(List<String>,String.eq(model,"muse-spark-1.3-contributor"),["--contributor-mode","on"],Nil{}))

def resume_arguments(cmd: String, model: String, effort: String, task: String, +session: String) -> List<String>:
  List.append(&1,String,arguments(cmd,model,effort,task),Bool.pick(List<String>,String.is_empty(session),Nil{},["--session-id",session,"--allow-workspace-switch"]))

def start_player(cmd: String, model: String, effort: String, cwd: String, stderr: String, task: String) -> IO(Result<&1,&1,U32 & String,U32>):
  P.ProcessChild.spawn(P.argv(arguments(cmd,model,effort,task)),cwd,stderr)

def resume_player(cmd: String, model: String, effort: String, cwd: String, stderr: String, session: String, task: String) -> IO(Result<&1,&1,U32 & String,U32>):
  P.ProcessChild.spawn(P.argv(resume_arguments(cmd,model,effort,task,session)),cwd,stderr)

def input(handle: U32, text: String) -> IO(Result<&1,&1,U32 & String,Unit>):
  IO.pure(Result<&1,&1,U32 & String,Unit>,Done{Unit{}})

# Live headless input never writes the native stdin: muse exec reads its
# initial task from the prompt file and keeps stdin closed. Pending guidance
# reaches a live conversation through the installed muse-inbox-wake helper,
# which carries only an inbox pointer over the public session-message peer
# channel. Admission, transport and recipient handling stay separate facts.
def wake_directory_step(+rest: String, +current: String, +last: String) -> String:
  match rest:
    case SNil{}: last
    case SCon{+head,+tail}:
      +next = current ++ SCon{head,SNil{}}
      wake_directory_step(tail,next,Bool.pick(String,Char.is_eq(head,Char.from_u32(47)),next,last))

def wake_directory(executable: String) -> String:
  wake_directory_step(executable,"","")

def wake_source_result(code: U32, detail: String, source: Result<&1,&1,U32 & String,String>) -> Result<&1,&1,U32 & String,String>:
  match source:
    case Done{path}: Done{path}
    case Fail{(+source_code,source_detail)}:
      Fail{(source_code,"Installed Muse inbox helper: " ++ U32.show(code) ++ ": " ++ detail ++ "\nSource Muse inbox helper: " ++ U32.show(source_code) ++ ": " ++ source_detail)}

def wake_source_path(installed: Result<&1,&1,U32 & String,String>, source: String) -> IO(Result<&1,&1,U32 & String,String>):
  match installed:
    case Done{path}: IO.pure(Result<&1,&1,U32 & String,String>,Done{path})
    case Fail{(code,detail)}: do IO<Result<&1,&1,U32 & String,String>>:
      resolved : Result<&1,&1,U32 & String,String> <- Lock.SessionLock.canonical(source)
      IO.pure(Result<&1,&1,U32 & String,String>,wake_source_result(code,detail,resolved))

def wake_path(+executable: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    +directory : String = wake_directory(executable)
    installed : Result<&1,&1,U32 & String,String> <- Lock.SessionLock.canonical(directory ++ "../libexec/baton2/muse-inbox-wake.mjs")
    wake_source_path(installed,directory ++ "../../bend2/scripts/muse-inbox-wake.mjs")

def wake_start(path: Result<&1,&1,U32 & String,String>, session: String, pointer: String, stderr: String) -> IO(Result<&1,&1,U32 & String,U32>):
  match path:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,U32>,Fail{error})
    case Done{script}: P.ProcessChild.spawn(P.argv(["node",script,session,pointer]),".",stderr)

def inbox_admission(executable: Result<&1,&1,U32 & String,String>, session: String, pointer: String, stderr: String) -> IO(Result<&1,&1,U32 & String,U32>):
  match executable:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,U32>,Fail{error})
    case Done{path}: do IO<Result<&1,&1,U32 & String,U32>>:
      script : Result<&1,&1,U32 & String,String> <- wake_path(path)
      wake_start(script,session,pointer,stderr)
