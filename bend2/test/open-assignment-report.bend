# Prints the turn-end continuation and coordinator report statements (#1218), or
# with "schema" the tables of the store.
import Base
import ../src/coordinator/commands.bend as C

def printed(args: List<String>) -> String:
  match args:
    case "schema" <> Nil{}: C.schema()
    case other: C.turn_continuation_sql("worker","receive:worker:7:feed") ++ C.open_assignment_report_sql("receive:worker:7:feed","worker")

def main() -> IO(Unit):
  do IO<Unit>:
    args : List<String> <- IO.args()
    IO.print(printed(args))
