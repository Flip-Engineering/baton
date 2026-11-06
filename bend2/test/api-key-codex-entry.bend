# Exercise the production launch after the provider's organization response.
import Base
import ../harness/api-key-exec.bend as Exec
import ../src/host/files.bend as Files

def resolved(value: Result<&1,&1,Exec.Refusal,String>, +reference: String, +home: String, +organization: String, +status: String, +command: String, args: List<String>) -> IO(Unit):
  match value:
    case Fail{refusal}: Exec.run_rejected(refusal,reference)
    case Done{+secret}: Exec.codex_organization_checked(Done{(status,"{}")},reference,secret,home,organization,command,args)

def route(arguments: List<String>) -> IO(Unit):
  match arguments:
    case +reference <> +home <> +organization <> +status <> +command <> rest: do IO<Unit>:
      made : Unit <- IO.try(Unit,Files.Files.mkdir_mode(home,448))
      value : Result<&1,&1,Exec.Refusal,String> <- Exec.resolve(reference)
      resolved(value,reference,home,organization,status,command,rest)
    case other: IO.die(Unit,2,"expected REFERENCE HOME ORGANIZATION STATUS COMMAND [ARG...]")

def main() -> IO(Unit):
  do IO<Unit>:
    arguments : List<String> <- IO.args()
    route(arguments)
