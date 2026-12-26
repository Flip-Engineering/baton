# The route change starts a fresh native conversation. Replaying frames from
# the prior route leaves the new binding and observed model intact.
#
# usage: route-change-identity DB
import Base
import ../src/coordinator/commands.bend as C
import ../src/coordinator/receive.bend as Receive
import ../src/coordinator/store.bend as Store
import ../src/host/process.bend as P
import ../src/host/sqlite.bend as DB
import ../src/git/text.bend as Tx

def expect(+label: String, is_ok: Bool) -> IO(Unit):
  Bool.pick(IO(Unit),is_ok,IO.print("fixture-route-change-identity " ++ label ++ ": ok"),IO.die(Unit,1,"fixture-route-change-identity " ++ label ++ ": refused"))

def query(+db: String, +text: String) -> IO(Unit):
  do IO<Unit>:
    ignore : String <- IO.try(String,DB.Sql.query(db,text))
    IO.pure(Unit,Unit{})

def read(+db: String, +text: String) -> IO(String):
  IO.try(String,DB.Sql.read(db,text))

def expect_read(+db: String, +text: String, +expected: String, +label: String) -> IO(Unit):
  do IO<Unit>:
    value : String <- read(db,text)
    expect(label,String.eq(value,expected))

def setup(+db: String) -> IO(Unit):
  do IO<Unit>:
    made : Unit <- Store.ensure_before_begin(db)
    root : Unit <- query(db,"INSERT OR IGNORE INTO sessions(id,parent,harness,model,effort,native,endpoint) VALUES('root',NULL,'operator','','','','');")
    IO.pure(Unit,Unit{})

# A seat registered on an earlier route, with the conversation id of that route.
def seat(+db: String, +id: String, +harness: String, +model: String, +native: String) -> IO(Unit):
  query(db,"INSERT INTO sessions(id,parent,harness,model,effort,native,endpoint) VALUES(" ++ C.q(id) ++ ",'root'," ++ C.q(harness) ++ "," ++ C.q(model) ++ ",'high'," ++ C.q(native) ++ ",'');")

def route_change(+db: String, +id: String, +harness: String, +model: String, +previous_harness: String, +previous_model: String) -> IO(Unit):
  query(db,"BEGIN IMMEDIATE;" ++ C.configure_sql(id,harness,model,"high","",previous_harness,previous_model,"high") ++ "COMMIT;")

# One replayed frame of a retained attempt, observed under the attempt's own harness.
def replay(+db: String, +id: String, +attempt: String, +attempt_harness: String, +event: String) -> IO(Unit):
  query(db,C.observe_sql(attempt,id,event,False{},attempt_harness))

# The previous omp route replays its get_state frame after the route moves to codex.
def omp_to_codex(+db: String) -> IO(Unit):
  do IO<Unit>:
    made : Unit <- seat(db,"film","omp","kimi-code/kimi-for-coding","OLD-OMP-ID")
    moved : Unit <- route_change(db,"film","codex","gpt-6.1-sol","omp","kimi-code/kimi-for-coding")
    stale : Unit <- replay(db,"film","attempt-omp","omp","{\"type\":\"response\",\"command\":\"get_state\",\"success\":true,\"data\":{\"sessionId\":\"OLD-OMP-ID\",\"model\":{\"provider\":\"kimi-code\",\"id\":\"kimi-for-coding\"}}}")
    none : Unit <- expect_read(db,"SELECT '[' || native || ']' FROM sessions WHERE id='film';","[]\n","omp-replay-leaves-native-empty")
    model : Unit <- expect_read(db,"SELECT '[' || observed_model || ']' FROM sessions WHERE id='film';","[]\n","omp-replay-leaves-observed-model")
    current : Unit <- replay(db,"film","attempt-codex","codex","{\"type\":\"thread.started\",\"thread_id\":\"NEW-THREAD-ID\"}")
    recorded : Unit <- expect_read(db,"SELECT '[' || native || ']' FROM sessions WHERE id='film';","[NEW-THREAD-ID]\n","codex-frame-records-native")
    IO.pure(Unit,Unit{})

# The previous codex route replays its thread.started frame after the route moves to claude-code.
def codex_to_claude(+db: String) -> IO(Unit):
  do IO<Unit>:
    made : Unit <- seat(db,"seat-b","codex","gpt-6.1-sol","OLD-THREAD-ID")
    moved : Unit <- route_change(db,"seat-b","claude-code","claude-sonnet-5-5","codex","gpt-6.1-sol")
    stale : Unit <- replay(db,"seat-b","attempt-codex","codex","{\"type\":\"thread.started\",\"thread_id\":\"OLD-THREAD-ID\"}")
    none : Unit <- expect_read(db,"SELECT '[' || native || ']' FROM sessions WHERE id='seat-b';","[]\n","codex-replay-leaves-native-empty")
    IO.pure(Unit,Unit{})

# The argv a retained attempt records when it launches (receive.bend selected). The
# launch-time harness sits where recovery_arguments reads it.
def launch_argv(+session: String, +id: String, +attempt: String, +harness: String) -> String:
  P.argv(["/usr/bin/baton","--recover-receive","route.db",session,id,"0","cmd","model","high","/ws","route.log",harness,attempt,"native-id",""])

# The same split and parse as acquired_attempt -> recover_owned -> observe_guarded.
def recorded_harness(args: List<&2,String>) -> String:
  match args:
    case executable <> flag <> db <> session <> id <> cursor <> cmd <> model <> effort <> cwd <> log <> +harness <> directory <> native <> Nil{}: harness
    case other: ""

def argv_harness(+argv: String) -> String:
  Receive.recovered_harness(recorded_harness(Receive.recovery_arguments(String.split(argv,Char.from_u32(0)))))

# The replayed attempt takes its harness from its recorded argv, not from the session row.
def recorded_case(+db: String) -> IO(Unit):
  do IO<Unit>:
    made : Unit <- seat(db,"argv-film","omp","kimi-code/kimi-for-coding","OLD-OMP-ID")
    +launched : String <- IO.pure(String,launch_argv("argv-film","attempt-argv","attempt-argv-dir","omp\n"))
    moved : Unit <- route_change(db,"argv-film","codex","gpt-6.1-sol","omp","kimi-code/kimi-for-coding")
    +replayed : String <- IO.pure(String,Tx.trim_nl(argv_harness(launched)))
    stale : Unit <- replay(db,"argv-film","attempt-argv",replayed,"{\"type\":\"response\",\"command\":\"get_state\",\"success\":true,\"data\":{\"sessionId\":\"OLD-OMP-ID\",\"model\":{\"provider\":\"kimi-code\",\"id\":\"kimi-for-coding\"}}}")
    none : Unit <- expect_read(db,"SELECT '[' || native || ']' FROM sessions WHERE id='argv-film';","[]\n","recorded-argv-replay-leaves-native-empty")
    IO.pure(Unit,Unit{})

def omp_model_change(+db: String) -> IO(Unit):
  do IO<Unit>:
    made : Unit <- seat(db,"same-harness","omp","kimi/k3","OLD-OMP-ID")
    recorded_attempt : Unit <- query(db,"INSERT INTO executions(session,id,mode,directory,phase) VALUES('same-harness','attempt-old','retained','prior','exited');")
    moved : Unit <- route_change(db,"same-harness","omp","zai/glm","omp","kimi/k3")
    stale : Unit <- replay(db,"same-harness","attempt-old","omp","{\"type\":\"response\",\"command\":\"get_state\",\"success\":true,\"data\":{\"sessionId\":\"OLD-OMP-ID\",\"model\":{\"provider\":\"kimi\",\"id\":\"k3\"}}}")
    none : Unit <- expect_read(db,"SELECT '[' || native || ']' FROM sessions WHERE id='same-harness';","[]\n","same-harness-old-id-stays-retired")
    current : Unit <- replay(db,"same-harness","attempt-fresh","omp","{\"type\":\"response\",\"command\":\"get_state\",\"success\":true,\"data\":{\"sessionId\":\"NEW-OMP-ID\",\"model\":{\"provider\":\"zai\",\"id\":\"glm\"}}}")
    stale_model : Unit <- replay(db,"same-harness","attempt-old","omp","{\"type\":\"message_end\",\"message\":{\"provider\":\"kimi\",\"model\":\"k3\"}}")
    recorded : Unit <- expect_read(db,"SELECT native || ' ' || observed_model FROM sessions WHERE id='same-harness';","NEW-OMP-ID zai/glm\n","same-harness-fresh-binding-survives-replay")
    IO.pure(Unit,Unit{})

def main_args(args: List<String>) -> IO(Unit):
  match args:
    case +db <> Nil{}: do IO<Unit>:
      setup(db)
      omp_to_codex(db)
      codex_to_claude(db)
      recorded_case(db)
      omp_model_change(db)
      IO.print("fixture-route-change-identity-ok")
    case other: IO.die(Unit,2,"usage")

def main() -> IO(Unit):
  do IO<Unit>:
    args : List<String> <- IO.args()
    main_args(args)
