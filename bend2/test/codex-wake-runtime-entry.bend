# Test entry for the production Codex inbox wake callpoint.
import Base
import ../src/harness/codex-player.bend as Codex
import ../src/host/process.bend as P

def wait_wake(result: Result<&1,&1,U32 & String,U32>) -> IO(Unit):
  match result:
    case Fail{(+code,+detail)}: IO.die(Unit,code,"Codex inbox wake could not start: " ++ detail)
    case Done{handle}: do IO<Unit>:
      status : String <- IO.try(String,P.ProcessChild.wait(handle))
      IO.write(status ++ "\n")

def wake(executable: String, thread: String, pointer: String, stderr: String) -> IO(Unit):
  do IO<Unit>:
    result : Result<&1,&1,U32 & String,U32> <- Codex.inbox_admission(Done{executable},thread,pointer,stderr)
    wait_wake(result)

def run_args(args: List<String>) -> IO(Unit):
  match args:
    case executable <> thread <> pointer <> stderr <> Nil{}: wake(executable,thread,pointer,stderr)
    case other: IO.die(Unit,2,"usage: codex-wake-runtime-entry EXECUTABLE THREAD POINTER STDERR")

def main() -> IO(Unit):
  do IO<Unit>:
    args : List<String> <- IO.args()
    run_args(args)
