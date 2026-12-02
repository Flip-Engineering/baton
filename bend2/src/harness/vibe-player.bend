import Base
import ../host/control.bend as Host
import ../host/session-lock.bend as Lock
import ../host/process.bend as P
import ../coordinator/subscription-fallback.bend as Subs

# The recorded Vibe executable selects the sibling app-server from that installation.
def arguments(operation: String, cmd: String, values: List<String>, +store: String) -> IO(List<String>):
  do IO<List<String>>:
    +executable : String <- IO.try(String,Lock.SessionLock.executable())
    +helper : String <- Bool.pick(IO(String),String.ends_with(executable,"/libexec/baton2/usage-read"),IO.pure(String,executable),IO.try(String,Host.Control.agent_helper(executable)))
    +prefix : List<String> = Bool.pick(List<String>,String.is_empty(store),Nil{},["/usr/bin/env","VIBE_HOME=" ++ store])
    IO.pure(List<String>,List.append(&1,String,prefix,List.append(&1,String,["node",Subs.directory_of(helper) ++ "/vibe-client.mjs",operation,cmd],values)))

def launch(cmd: String, model: String, effort: String, session: String, cwd: String, stderr: String, store: String) -> IO(Result<&1,&1,U32 & String,U32>):
  do IO<Result<&1,&1,U32 & String,U32>>:
    args : List<String> <- arguments("turn",cmd,[model,effort,session],store)
    P.ProcessChild.spawn(P.argv(args),cwd,stderr)
