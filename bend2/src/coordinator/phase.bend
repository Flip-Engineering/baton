import Base
import ../coordinator/commands.bend as C
import ./store.bend as Store
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx

# The coupling schedule of an Ensemble. `phase ENSEMBLE POLICY...` states the
# schedule and begins its first phase; `phase ENSEMBLE next` begins the next
# phase; `phase ENSEMBLE` reads the schedule, the current phase and the time
# each phase began. The owner states the schedule and moves it on. A sealed
# phase also ends when its last member sends its completion request.

def help() -> String:
  "phase ENSEMBLE\nphase ENSEMBLE POLICY...\nphase ENSEMBLE next\nA phase is one coupling of the Ensemble: loose, tight or sealed. The recorded owner states the schedule with phase ENSEMBLE POLICY..., which begins its first phase now; phase ENSEMBLE next begins the next phase, or a tight phase after the last stated one. A sealed phase also ends when every member has sent its completion request: each member then receives the other members' requests and findings, and the next phase begins. phase ENSEMBLE reads the schedule, the current phase and the time each phase began.\n"

def policy_ok(policy: String) -> Bool:
  match policy:
    case "loose": True{}
    case "tight": True{}
    case "sealed": True{}
    case _: False{}

# The stated policies are read twice: once for the check and once for the JSON.
def shared(policies: List<String>) -> List<&2,String>:
  match policies:
    case Nil{}: Nil{}
    case policy <> rest: Con{policy,shared(rest)}

def policies_ok(policies: List<&2,String>) -> Bool:
  match policies:
    case Nil{}: True{}
    case policy <> rest: Bool.and(policy_ok(policy),policies_ok(rest))

def quoted(policies: List<&2,String>) -> List<String>:
  match policies:
    case Nil{}: Nil{}
    case policy <> rest: Con{"\"" ++ policy ++ "\"",quoted(rest)}

# The stated policies as a JSON array. Each policy is one of three words.
def policies_json(policies: List<&2,String>) -> String:
  "[" ++ Tx.join(",",quoted(policies)) ++ "]"

# Databases written before the sealed policy constrain coupling to loose and
# tight. SQLite changes a CHECK constraint only by rebuilding the table, so the
# rebuild runs with foreign key enforcement off and the legacy rename, which
# leaves the references of other tables and triggers as written. The change
# projection installer restores the Ensemble triggers before the next write.
def coupling_migration_needed_sql() -> String:
  "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='ensembles' AND instr(sql,'''sealed''')=0;"

def coupling_migration_sql() -> String:
  "PRAGMA foreign_keys=OFF;PRAGMA legacy_alter_table=ON;BEGIN IMMEDIATE;"
  ++ "CREATE TABLE ensembles_sealed_policy (id TEXT PRIMARY KEY NOT NULL,owner TEXT NOT NULL REFERENCES sessions(id),coupling TEXT NOT NULL DEFAULT 'tight' CHECK(coupling IN ('loose','tight','sealed')));"
  ++ "INSERT INTO ensembles_sealed_policy(id,owner,coupling) SELECT id,owner,coupling FROM ensembles;"
  ++ "DROP TABLE ensembles;ALTER TABLE ensembles_sealed_policy RENAME TO ensembles;COMMIT;"
  ++ "PRAGMA legacy_alter_table=OFF;PRAGMA foreign_keys=ON;"

def migrate_when(needed: Bool, +db: String) -> IO(Unit):
  match needed:
    case False{}: IO.pure(Unit,Unit{})
    case True{}: do IO<Unit>:
      migrated : String <- IO.try(String,DB.Sql.query(db,coupling_migration_sql()))
      IO.pure(Unit,Unit{})

def ensure_sealed_coupling(+db: String) -> IO(Unit):
  do IO<Unit>:
    needed : String <- IO.try(String,DB.Sql.read(db,coupling_migration_needed_sql()))
    migrate_when(String.eq(Tx.trim_nl(needed),"1"),db)

def owner_refusal_sql(+ensemble: String, +session: String) -> String:
  "SELECT json_object('error','phase-refused','ensemble'," ++ C.q(ensemble) ++ ",'session'," ++ C.q(session) ++ ",'owner',(SELECT owner FROM ensembles WHERE id=" ++ C.q(ensemble) ++ "),'condition','The recorded owner of an existing Ensemble states its schedule and begins its next phase.','next','Read ensemble ENSEMBLE; run phase as its owner.') WHERE NOT EXISTS(SELECT 1 FROM ensembles WHERE id=" ++ C.q(ensemble) ++ " AND owner=" ++ C.q(session) ++ ");"

def owned_sql(+ensemble: String, +session: String) -> String:
  "e.id=" ++ C.q(ensemble) ++ " AND e.owner=" ++ C.q(session)

# The policies of the schedule that holds the current phase, in order.
def current_policies_sql(+ensemble: String) -> String:
  "(SELECT json_group_array(policy) FROM (SELECT policy FROM ensemble_phases WHERE ensemble=" ++ ensemble ++ " AND schedule=" ++ C.phase_current_sql(ensemble,"schedule") ++ " ORDER BY position))"

# Stating a schedule records it as the next schedule of the Ensemble and begins
# its first phase. Stating the schedule that holds the current phase again
# changes nothing.
def statement_sql(+ensemble: String, +session: String, +policies: String) -> String:
  C.knowledge_table_schema() ++ "DROP TABLE IF EXISTS temp.baton_phase_statement;CREATE TEMP TABLE baton_phase_statement(ensemble TEXT NOT NULL,schedule INTEGER NOT NULL);"
  ++ "INSERT INTO temp.baton_phase_statement(ensemble,schedule) SELECT e.id,coalesce((SELECT max(sp.schedule) FROM ensemble_phases sp WHERE sp.ensemble=e.id),0)+1 FROM ensembles e WHERE " ++ owned_sql(ensemble,session) ++ " AND " ++ current_policies_sql("e.id") ++ "<>json(" ++ C.q(policies) ++ ");"
  ++ "INSERT INTO ensemble_phases(ensemble,schedule,position,policy,began_at,message_mark,finding_mark) SELECT st.ensemble,st.schedule,j.key+1,j.value,CASE WHEN j.key=0 THEN " ++ C.phase_time_sql() ++ " END,CASE WHEN j.key=0 THEN coalesce((SELECT max(seq) FROM messages),0) END,CASE WHEN j.key=0 THEN coalesce((SELECT max(rowid) FROM knowledge),0) END FROM temp.baton_phase_statement st,json_each(" ++ C.q(policies) ++ ") j WHERE 1 ORDER BY j.key;"
  ++ "UPDATE ensembles SET coupling=" ++ C.phase_current_sql("ensembles.id","policy") ++ " WHERE id IN (SELECT ensemble FROM temp.baton_phase_statement);"
  ++ "DROP TABLE temp.baton_phase_statement;"

# The owner's next begins the phase after the current one. An Ensemble without
# a begun phase begins a new schedule with a tight phase.
def next_sql(+ensemble: String, +session: String) -> String:
  C.phase_advance_table_sql()
  ++ "INSERT INTO temp.baton_phase_advance(ensemble,schedule,position,message_mark,finding_mark) SELECT e.id,coalesce(" ++ C.phase_current_sql("e.id","schedule") ++ ",coalesce((SELECT max(sp.schedule) FROM ensemble_phases sp WHERE sp.ensemble=e.id),0)+1),coalesce(" ++ C.phase_current_sql("e.id","position") ++ ",0),0,0 FROM ensembles e WHERE " ++ owned_sql(ensemble,session) ++ ";"
  ++ C.phase_advance_sql()
  ++ "DROP TABLE temp.baton_phase_advance;"

def phase_item_sql(+row: String) -> String:
  "json_object('schedule'," ++ row ++ ".schedule,'position'," ++ row ++ ".position,'policy'," ++ row ++ ".policy,'beganAt'," ++ row ++ ".began_at)"

# Each member's record in the current phase: its latest completion request sent
# after the phase began.
def member_records_sql(+ensemble: String) -> String:
  "(SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_object('session',m.session,'recorded',json(CASE WHEN " ++ C.sealed_recorded_sql(ensemble,"m.session") ++ " THEN 'true' ELSE 'false' END),'request',(SELECT lr.id FROM messages lr WHERE lr.sender=m.session AND lr.kind='completion-request' AND lr.seq>coalesce(" ++ C.phase_current_sql(ensemble,"message_mark") ++ ",0) ORDER BY lr.seq DESC LIMIT 1)) AS item FROM ensemble_members m WHERE m.ensemble=" ++ ensemble ++ " ORDER BY m.session))"

def read_where_sql(+ensemble: String, condition: String) -> String:
  "SELECT json_object('ensemble',e.id,'owner',e.owner,'coupling',e.coupling,'schedule'," ++ C.phase_current_sql("e.id","schedule") ++ ",'phase'," ++ C.phase_current_sql("e.id","position") ++ ",'phases',json((SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT " ++ phase_item_sql("p") ++ " AS item FROM ensemble_phases p WHERE p.ensemble=e.id AND p.schedule=" ++ C.phase_current_sql("e.id","schedule") ++ " ORDER BY p.position))),'history',json((SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT " ++ phase_item_sql("h") ++ " AS item FROM ensemble_phases h WHERE h.ensemble=e.id AND h.began_at IS NOT NULL ORDER BY h.schedule,h.position))),'members',json(" ++ member_records_sql("e.id") ++ ")) FROM ensembles e WHERE e.id=" ++ C.q(ensemble) ++ condition ++ ";"

def read_sql(+ensemble: String) -> String:
  read_where_sql(ensemble,"")

def answer(+saved: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(Tx.trim_nl(saved)),
    IO.die(Unit,1,"No Ensemble is recorded with this ID; read ensemble ENSEMBLE."),
    Bool.pick(IO(Unit),Tx.starts_with(saved,"{\"error\""),IO.die(Unit,2,saved),IO.write(saved)))

def read(+db: String, +ensemble: String) -> IO(Unit):
  do IO<Unit>:
    ready : Unit <- Store.ensure_before_begin(db)
    saved : String <- IO.try(String,DB.Sql.read(db,read_sql(ensemble)))
    answer(saved)

# A change and the read of its result share one transaction; a refusal stores
# nothing and is the only answer.
def change(+db: String, +ensemble: String, +session: String, sql: String) -> IO(Unit):
  do IO<Unit>:
    migrated : Unit <- ensure_sealed_coupling(db)
    saved : String <- IO.try(String,Store.transact_sql(db,"BEGIN IMMEDIATE;" ++ C.schema() ++ owner_refusal_sql(ensemble,session) ++ sql ++ read_where_sql(ensemble," AND e.owner=" ++ C.q(session)) ++ "COMMIT;"))
    answer(saved)

def state(+db: String, +session: String, +ensemble: String, +policies: List<&2,String>) -> IO(Unit):
  Bool.pick(IO(Unit),policies_ok(policies),
    change(db,ensemble,session,statement_sql(ensemble,session,policies_json(policies))),
    IO.die(Unit,2,"Each phase policy is loose, tight or sealed.\n" ++ help()))

def dispatch(+db: String, +session: String, +ensemble: String, rest: List<String>) -> IO(Unit):
  match rest:
    case Nil{}: read(db,ensemble)
    case "next" <> Nil{}: change(db,ensemble,session,next_sql(ensemble,session))
    case policies: state(db,session,ensemble,shared(policies))

def execute(+db: String, +session: String, +verb: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: IO.die(Unit,2,help())
    case "--help" <> Nil{}: IO.write(help())
    case "-h" <> Nil{}: IO.write(help())
    case ensemble <> rest: dispatch(db,session,ensemble,rest)
