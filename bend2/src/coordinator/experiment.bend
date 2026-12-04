import Base
import ./branching.bend as Branching
import ./branching-model.bend as M
import ./branching-workspace.bend as W
import ./agent-domain.bend as D
import ./agent-native.bend as Native
import ../coordinator/commands.bend as C
import ./store.bend as Store
import ./knowledge.bend as Knowledge
import ./phase.bend as Phase
import ./recruit.bend as Recruit
import ../host/sqlite.bend as DB
import ../host/files.bend as F
import ../host/control.bend as Host
import ../git/process.bend as Git
import ../git/types.bend as G
import ../git/text.bend as Tx

def help() -> String:
  "Experiments test a management rule on the Orchestra's own records.\nexperiment replay BOUNDARY (--coupling POLICY | --route ROUTE)\nexperiment noise ROUTE K (--text TEXT | --file PATH)\nexperiment choose NAME OPTION OPTION...\nexperiment read [ID]\nexperiment record ID\nReplay starts a fresh Ensemble from a recorded branch round BOUNDARY: the same workspace snapshot, complete task inputs, selected findings, Player count and evaluator, with one rule changed. --coupling gives the new Ensemble another policy that the Ensemble code accepts; --route takes harness, model, effort and profile from a named route of the project settings. The recorded round is the replay's pair.\nNoise starts K fresh sessions on ROUTE in a loose Ensemble, each with the same complete input at a snapshot of the caller's workspace. Each session's completion summary is its answer.\nChoose picks one of two or more distinct options with equal probability, records the options, the probability and the pick, and prints the pick. BATON_EXPERIMENT_SEED fixes the sequence of seeded picks.\nRead without ID lists every experiment and choice. Read ID gives both sides of a replay from the records (messages and characters by direction, completion requests, seconds until every Player and the Conductor asked for completion, abnormal ends, recorded provider usage), the answers of an audit with their counts, the share of disagreeing pairs and, for numeric answers, the standard deviation, or one choice.\nRecord ID writes the read of an experiment as a finding.\nWhen every session of a replay or an audit has sent its completion request, the last one sends the caller one report with the read.\n"

def flags() -> List<String>:
  ["--coupling","--route","--text","--file"]

def options(args: List<String>, +found: List<&2,D.Option>) -> Result<&1,&1,U32 & String,List<&2,D.Option>>:
  match args:
    case Nil{}: Done{found}
    case +name <> value <> rest:
      Bool.pick(Result<&1,&1,U32 & String,List<&2,D.Option>>,Bool.and(D.member(name,flags()),Bool.not(D.present(found,name))),
        options(rest,Con{D.Field{name,value},found}),Fail{(2,"Experiment options must be known and supplied once. Use experiment --help.")})
    case other: Fail{(2,"Each experiment option requires its value. Use experiment --help.")}

def action_flags(action: String) -> List<String>:
  match action:
    case "replay": ["--coupling","--route"]
    case other: ["--text","--file"]

def allowed(+action: String, options: List<&2,D.Option>) -> Bool:
  match options:
    case Nil{}: True{}
    case D.Field{name,value} <> rest: Bool.and(D.member(name,action_flags(action)),allowed(action,rest))

# --- the read -----------------------------------------------------------------

# Commit time of message m (a Julian day) from the change projection.
def sent(+m: String) -> String:
  "(SELECT julianday(c.recorded_at) FROM native_changes c WHERE c.entity='message' AND c.operation='insert' AND c.entity_id=" ++ m ++ ".id ORDER BY c.change_id LIMIT 1)"

def players(+round: String) -> String:
  "(SELECT b.session FROM branch_candidates b WHERE b.round=" ++ round ++ ")"

def conductor(+round: String) -> String:
  "(SELECT r.owner FROM branch_rounds r WHERE r.id=" ++ round ++ ")"

def round_field(+round: String, column: String) -> String:
  "(SELECT r." ++ column ++ " FROM branch_rounds r WHERE r.id=" ++ round ++ ")"

def turn_report() -> String:
  "EXISTS(SELECT 1 FROM turns t WHERE t.id=m.id)"

def counted(+condition: String) -> String:
  "json_object('messages',(SELECT count(*) FROM messages m WHERE " ++ condition ++ "),'characters',(SELECT coalesce(sum(length(m.body)),0) FROM messages m WHERE " ++ condition ++ "))"

# The round starts with its first message to one of its Players.
def started(+round: String) -> String:
  "(SELECT min(" ++ sent("m") ++ ") FROM messages m WHERE m.recipient IN " ++ players(round) ++ ")"

def players_done(+round: String) -> String:
  "CASE WHEN (SELECT count(DISTINCT m.sender) FROM messages m WHERE m.sender IN " ++ players(round) ++ " AND m.kind='completion-request')=(SELECT count(*) FROM branch_candidates b WHERE b.round=" ++ round ++ ") THEN round(((SELECT max(f.t) FROM (SELECT min(" ++ sent("m") ++ ") AS t FROM messages m WHERE m.sender IN " ++ players(round) ++ " AND m.kind='completion-request' GROUP BY m.sender) f)-" ++ started(round) ++ ")*86400.0,1) END"

def conductor_done(+round: String) -> String:
  "round(((SELECT min(" ++ sent("m") ++ ") FROM messages m WHERE m.sender=" ++ conductor(round) ++ " AND m.kind='completion-request' AND " ++ sent("m") ++ ">=" ++ started(round) ++ ")-" ++ started(round) ++ ")*86400.0,1)"

# A run ends abnormally when its execution leaves the running phase with a
# status other than exit 0.
def abnormal(+round: String) -> String:
  "(SELECT count(*) FROM native_changes c WHERE c.entity='execution' AND c.entity_id IN " ++ players(round) ++ " AND c.summary LIKE 'exited %' AND trim(substr(c.summary,8))<>'exit 0' AND (SELECT q.summary FROM native_changes q WHERE q.entity='execution' AND q.entity_id=c.entity_id AND q.change_id<c.change_id ORDER BY q.change_id DESC LIMIT 1) LIKE 'running%')"

# Provider usage is recorded when branch evaluation observes a Player's usage.
def usage(+round: String) -> String:
  "json((SELECT json_group_array(json_object('player',o.session,'observed',json(o.result))) FROM branch_operations o WHERE o.round=" ++ round ++ " AND o.operation='observed-usage' AND o.id=(SELECT max(q.id) FROM branch_operations q WHERE q.round=o.round AND q.session=o.session AND q.operation='observed-usage')))"

# The coupling of a side is the one it ran under: the recorded or the replayed
# value of a coupling experiment, otherwise the Ensemble's coupling. A sealed
# phase that ends moves its Ensemble to the next phase's coupling.
def side_coupling(+round: String, +value: String) -> String:
  "(CASE WHEN x.rule='coupling' THEN " ++ value ++ " ELSE (SELECT e.coupling FROM ensembles e WHERE e.id=" ++ round_field(round,"ensemble") ++ ") END)"

def side(+round: String, +value: String) -> String:
  "json_object('round'," ++ round ++ ",'ensemble'," ++ round_field(round,"ensemble") ++ ",'coupling'," ++ side_coupling(round,value) ++ ",'harness'," ++ round_field(round,"harness") ++ ",'model'," ++ round_field(round,"model") ++ ",'effort'," ++ round_field(round,"effort") ++ ",'snapshot',nullif(" ++ round_field(round,"snapshot") ++ ",''),'conductor'," ++ conductor(round) ++ ",'players',json((SELECT json_group_array(p.session) FROM (SELECT b.session FROM branch_candidates b WHERE b.round=" ++ round ++ " ORDER BY b.ordinal) p)),"
  ++ "'toConductor'," ++ counted("m.sender IN " ++ players(round) ++ " AND m.recipient=" ++ conductor(round) ++ " AND m.kind<>'completion-request' AND NOT " ++ turn_report() ++ " AND m.id NOT LIKE 'experiment-result:%'") ++ ","
  ++ "'fromConductor'," ++ counted("m.sender=" ++ conductor(round) ++ " AND m.recipient IN " ++ players(round) ++ " AND m.kind NOT IN('task','completion-confirmed')") ++ ","
  ++ "'betweenPlayers'," ++ counted("m.sender IN " ++ players(round) ++ " AND m.recipient IN " ++ players(round)) ++ ","
  ++ "'completionRequests',(SELECT count(*) FROM messages m WHERE m.sender IN " ++ players(round) ++ " AND m.kind='completion-request'),"
  ++ "'turnReports',(SELECT count(*) FROM messages m WHERE m.sender IN " ++ players(round) ++ " AND " ++ turn_report() ++ "),"
  ++ "'playersDoneSeconds'," ++ players_done(round) ++ ","
  ++ "'conductorDoneSeconds'," ++ conductor_done(round) ++ ","
  ++ "'abnormalEnds'," ++ abnormal(round) ++ ","
  ++ "'usage'," ++ usage(round) ++ ")"

# Each audit session's answer is its latest completion summary, compared as
# text after surrounding white space is removed.
def answers(+round: String) -> String:
  "(SELECT b.session AS player,trim((SELECT m.body FROM messages m WHERE m.sender=b.session AND m.kind='completion-request' ORDER BY m.seq DESC LIMIT 1),' '||char(9,10,13)) AS answer FROM branch_candidates b WHERE b.round=" ++ round ++ ")"

def numeric(+answer: String) -> String:
  "(CASE WHEN json_valid(" ++ answer ++ ") THEN json_type(" ++ answer ++ ") IN('integer','real') ELSE 0 END)"

def all_numeric(+round: String) -> String:
  "((SELECT count(a.answer) FROM " ++ answers(round) ++ " a)>0 AND NOT EXISTS(SELECT 1 FROM " ++ answers(round) ++ " a WHERE a.answer IS NOT NULL AND NOT " ++ numeric("a.answer") ++ "))"

def groups(+round: String) -> String:
  "(SELECT a.answer,count(*) AS n FROM " ++ answers(round) ++ " a WHERE a.answer IS NOT NULL GROUP BY a.answer)"

def audit(+round: String) -> String:
  "json_object('round'," ++ round ++ ",'harness'," ++ round_field(round,"harness") ++ ",'model'," ++ round_field(round,"model") ++ ",'effort'," ++ round_field(round,"effort") ++ ",'input'," ++ round_field(round,"task") ++ ",'snapshot',nullif(" ++ round_field(round,"snapshot") ++ ",''),'sessions',(SELECT count(*) FROM branch_candidates b WHERE b.round=" ++ round ++ "),"
  ++ "'answered',(SELECT count(a.answer) FROM " ++ answers(round) ++ " a),"
  ++ "'players',json((SELECT json_group_array(json_object('player',a.player,'answer',a.answer)) FROM " ++ answers(round) ++ " a)),"
  ++ "'answers',json((SELECT json_group_array(json_object('answer',g.answer,'count',g.n)) FROM (SELECT * FROM " ++ groups(round) ++ " ORDER BY n DESC,answer) g)),"
  ++ "'disagreeingPairShare',(SELECT CASE WHEN sum(g.n)>=2 THEN round(1.0-sum(g.n*(g.n-1))*1.0/(sum(g.n)*(sum(g.n)-1)),4) END FROM " ++ groups(round) ++ " g),"
  ++ "'numeric',json(CASE WHEN " ++ all_numeric(round) ++ " THEN 'true' ELSE 'false' END),"
  ++ "'mean',CASE WHEN " ++ all_numeric(round) ++ " THEN (SELECT avg(CAST(a.answer AS REAL)) FROM " ++ answers(round) ++ " a WHERE a.answer IS NOT NULL) END,"
  ++ "'standardDeviation',CASE WHEN " ++ all_numeric(round) ++ " THEN (SELECT CASE WHEN count(*)>=2 THEN sqrt(sum((v.x-v.mu)*(v.x-v.mu))/(count(*)-1)) END FROM (SELECT CAST(a.answer AS REAL) AS x,(SELECT avg(CAST(a2.answer AS REAL)) FROM " ++ answers(round) ++ " a2 WHERE a2.answer IS NOT NULL) AS mu FROM " ++ answers(round) ++ " a WHERE a.answer IS NOT NULL) v) END)"

# The read of experiment row x.
def experiment_json() -> String:
  "json_object('id',x.id,'kind',x.kind,'owner',x.owner,'ensemble',x.ensemble,'round',x.round,'boundary',x.boundary,'rule',x.rule,'value',x.value,'recordedValue',nullif(x.recorded_value,''),'created',x.created,'recorded',json(CASE WHEN x.kind='replay' THEN " ++ side("x.boundary","x.recorded_value") ++ " END),'replay',json(CASE WHEN x.kind='replay' THEN " ++ side("x.round","x.value") ++ " END),'audit',json(CASE WHEN x.kind='noise' THEN " ++ audit("x.round") ++ " END))"

def choice_json() -> String:
  "json_object('id',k.id,'owner',k.owner,'name',k.name,'options',json(k.options),'probability',k.probability,'pick',k.pick,'seeded',json(CASE WHEN k.seed IS NULL THEN 'false' ELSE 'true' END),'created',k.created)"

def finished(+round: String) -> String:
  "(SELECT count(DISTINCT m.sender) FROM messages m WHERE m.kind='completion-request' AND m.sender IN " ++ players(round) ++ ")=(SELECT count(*) FROM branch_candidates b WHERE b.round=" ++ round ++ ")"

# The completion request that completes a replay or an audit carries one report
# from its sender to the caller in the same transaction.
def result_sql() -> String:
  "INSERT OR IGNORE INTO messages(id,sender,recipient,kind,body) SELECT 'experiment-result:'||x.id,NEW.sender,x.owner,'report','Every session of experiment '||x.id||' has sent its completion request. experiment read '||x.id||' gives this result:'||char(10)||" ++ experiment_json() ++ " FROM experiments x WHERE x.round=(SELECT b.round FROM branch_candidates b WHERE b.session=NEW.sender) AND " ++ finished("x.round") ++ ";"

def read_sql(+id: String) -> String:
  Bool.pick(String,String.is_empty(id),
    "SELECT json_object('experiments',json((SELECT json_group_array(json(i.item)) FROM (SELECT " ++ experiment_json() ++ " AS item FROM experiments x ORDER BY x.rowid) i)),'choices',json((SELECT json_group_array(json(i.item)) FROM (SELECT " ++ choice_json() ++ " AS item FROM experiment_choices k ORDER BY k.rowid) i)))",
    "SELECT coalesce((SELECT " ++ experiment_json() ++ " FROM experiments x WHERE x.id=" ++ C.q(id) ++ "),(SELECT " ++ choice_json() ++ " FROM experiment_choices k WHERE k.id=" ++ C.q(id) ++ "))")

# An experiment is a branch round that Baton starts for a Conductor: a replay
# of a recorded round under one changed rule, or a noise audit of one route.
# Choices record a uniform random pick, its options and its probability. The
# result message is written in the transaction of the last completion request.
def schema() -> String:
  "CREATE TABLE IF NOT EXISTS experiments(id TEXT PRIMARY KEY NOT NULL,kind TEXT NOT NULL CHECK(kind IN('replay','noise')),owner TEXT NOT NULL REFERENCES sessions(id),ensemble TEXT NOT NULL REFERENCES ensembles(id),round TEXT UNIQUE NOT NULL REFERENCES branch_rounds(id),boundary TEXT REFERENCES branch_rounds(id),rule TEXT NOT NULL CHECK(rule IN('coupling','route')),value TEXT NOT NULL,recorded_value TEXT NOT NULL DEFAULT '',profile TEXT NOT NULL DEFAULT '',store TEXT NOT NULL DEFAULT '',created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
  ++ "CREATE TABLE IF NOT EXISTS experiment_choices(id TEXT PRIMARY KEY NOT NULL,owner TEXT NOT NULL REFERENCES sessions(id),name TEXT NOT NULL,options TEXT NOT NULL CHECK(json_valid(options) AND json_type(options)='array'),probability REAL NOT NULL,pick TEXT NOT NULL,draw INTEGER NOT NULL,seed INTEGER,created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
  ++ "CREATE TRIGGER IF NOT EXISTS experiment_result AFTER INSERT ON messages WHEN NEW.kind='completion-request' BEGIN " ++ result_sql() ++ " END;"

def ensure(+db: String) -> IO(Unit):
  do IO<Unit>:
    ready : Unit <- M.ensure(db)
    made : String <- IO.try(String,DB.Sql.query(db,schema()))
    IO.pure(Unit,Unit{})

def show(+db: String, +id: String) -> IO(Unit):
  do IO<Unit>:
    +saved : String <- M.scalar(db,read_sql(id))
    found : Unit <- M.require(Bool.not(String.is_empty(saved)),"No experiment or choice " ++ id ++ " is recorded. Use experiment read to list them.")
    IO.write(saved ++ "\n")

def started_output(+db: String, +id: String) -> IO(Unit):
  do IO<Unit>:
    saved : String <- M.scalar(db,"SELECT json_patch(" ++ experiment_json() ++ ",json_object('operations',json((SELECT json_group_array(json_object('player',o.session,'operation',o.operation,'status',json_extract(o.result,'$.status'),'cause',json_extract(o.result,'$.cause'))) FROM (SELECT * FROM branch_operations q WHERE q.round=x.round ORDER BY q.id) o)))) FROM experiments x WHERE x.id=" ++ C.q(id))
    IO.write(saved ++ "\n")

# --- routes -------------------------------------------------------------------

def value_or(result: Result<&1,&1,U32 & String,String>, fallback: String) -> String:
  match result:
    case Done{value}: value
    case Fail{error}: fallback

def settings_path(+workspace: String) -> IO(String):
  do IO<String>:
    common : G.GitOut <- Git.runGit(workspace,["rev-parse","--path-format=absolute","--git-common-dir"])
    +directory : String <- Recruit.git_output("project settings directory",common)
    real : Result<&1,&1,U32 & String,String> <- F.Files.realpath(Tx.trim_nl(directory))
    IO.pure(String,value_or(real,Tx.trim_nl(directory)) ++ "/baton2/settings.json")

def settings_text(path: String, read: Result<&1,&1,U32 & String,String>) -> IO(String):
  match read:
    case Done{text}: IO.pure(String,text)
    case Fail{(code,cause)}: IO.die(String,2,"The project settings " ++ path ++ " could not be read: " ++ cause)

def executable(harness: String) -> String:
  match harness:
    case "claude-code": "claude"
    case other: other

def located(+harness: String, found: Result<&1,&1,U32 & String,String>) -> IO(String):
  match found:
    case Done{+path}: Bool.pick(IO(String),String.is_empty(path),IO.die(String,2,"The harness executable " ++ executable(harness) ++ " is absent from PATH."),IO.pure(String,path))
    case Fail{error}: IO.die(String,2,"The harness executable " ++ executable(harness) ++ " is absent from PATH.")

# A named route of the project settings, as the dispatch command reads it: its
# harness, model, effort and subscription profile, and the harness executable
# found in PATH. The result is a JSON object.
def route_config(+db: String, +workspace: String, +route: String) -> IO(String):
  do IO<String>:
    +path : String <- settings_path(workspace)
    read : Result<&1,&1,U32 & String,String> <- Native.text_value(path)
    +text : String <- settings_text(path,read)
    +settings : String = "CASE WHEN json_valid(" ++ C.q(text) ++ ") THEN " ++ C.q(text) ++ " ELSE '{}' END"
    +entry : String <- M.scalar(db,"SELECT r.value FROM json_each(" ++ settings ++ ",'$.routes') r WHERE json_extract(r.value,'$.name')=" ++ C.q(route) ++ " LIMIT 1")
    named : Unit <- M.require(Bool.not(String.is_empty(entry)),"The project settings " ++ path ++ " name no route " ++ route ++ ".")
    +harness : String <- M.scalar(db,"json_extract(" ++ C.q(entry) ++ ",'$.harness')")
    +profile : String <- M.scalar(db,"coalesce(json_extract(" ++ C.q(entry) ++ ",'$.profile'),'')")
    supported : Unit <- M.require(D.member(harness,["omp","codex","muse","claude-code"]),"Route " ++ route ++ " names harness " ++ harness ++ "; branch sessions run omp, codex, muse or claude-code.")
    found : Result<&1,&1,U32 & String,String> <- Host.Control.command(executable(harness))
    +command : String <- located(harness,found)
    +store : String <- Bool.pick(IO(String),String.is_empty(profile),IO.pure(String,""),
      M.scalar(db,"SELECT json_extract(s.value,'$.store') FROM json_each(" ++ settings ++ ",'$.subscriptions') s WHERE json_extract(s.value,'$.harness')=" ++ C.q(harness) ++ " AND json_extract(s.value,'$.label')=" ++ C.q(profile) ++ " LIMIT 1"))
    stored : Unit <- M.require(Bool.or(String.is_empty(profile),Bool.not(String.is_empty(store))),"No " ++ harness ++ " subscription in " ++ path ++ " names profile " ++ profile ++ " of route " ++ route ++ ".")
    M.scalar(db,"json_object('route'," ++ C.q(route) ++ ",'harness',json_extract(" ++ C.q(entry) ++ ",'$.harness'),'model',json_extract(" ++ C.q(entry) ++ ",'$.model'),'effort',json_extract(" ++ C.q(entry) ++ ",'$.effort'),'command'," ++ C.q(command) ++ ",'profile'," ++ C.q(profile) ++ ",'store'," ++ C.q(store) ++ ")")

# --- sessions -----------------------------------------------------------------

def bind_profile(+db: String, +round: String, +player: String, +harness: String, ready: Bool) -> IO(Bool):
  match ready:
    case False{}: IO.pure(Bool,False{})
    case True{}: do IO<Bool>:
      +profile : String <- M.scalar(db,"SELECT profile FROM experiments WHERE round=" ++ C.q(round))
      +store : String <- M.scalar(db,"SELECT store FROM experiments WHERE round=" ++ C.q(round))
      Bool.pick(IO(Bool),String.is_empty(profile),IO.pure(Bool,True{}),
        (do IO<Bool>:
          bound : String <- Branching.native_command(db,round,player,"profile-bind",["profile-bind",player,harness,profile,store])
          Branching.successful(db,bound)))

# The branch setup of one Player, with the route's subscription profile bound
# before its task is dispatched.
def setup_child(+db: String, +round: String, +ordinal: U32, +owner: String) -> IO(Unit):
  do IO<Unit>:
    +player : String <- Branching.child_field(db,round,ordinal,"session")
    +path : String <- Branching.child_field(db,round,ordinal,"workspace")
    +branch : String <- Branching.child_field(db,round,ordinal,"branch")
    +source : String <- M.field(db,"branch_rounds",round,"workspace")
    +snapshot : String <- M.field(db,"branch_rounds",round,"snapshot")
    +harness : String <- M.field(db,"branch_rounds",round,"harness")
    +model : String <- M.field(db,"branch_rounds",round,"model")
    +effort : String <- M.field(db,"branch_rounds",round,"effort")
    recruited : String <- Branching.register_child(db,round,player,owner,harness,model,effort,source,branch,path,snapshot)
    +ready : Bool <- Branching.successful(db,recruited)
    member : Unit <- Bool.pick(IO(Unit),ready,M.write(db,"INSERT OR IGNORE INTO ensemble_members(ensemble,session) SELECT ensemble," ++ C.q(player) ++ " FROM branch_rounds WHERE id=" ++ C.q(round) ++ ";"),IO.pure(Unit,Unit{}))
    configured : Bool <- Branching.configure_child(db,round,player,path,ready)
    bound : Bool <- bind_profile(db,round,player,harness,configured)
    launched : Unit <- Bool.pick(IO(Unit),bound,Branching.launch_child(db,round,player,owner),IO.pure(Unit,Unit{}))
    IO.pure(Unit,Unit{})

def setup_children(+db: String, +round: String, +owner: String, rows: List<String>) -> IO(Unit):
  match rows:
    case Nil{}: IO.pure(Unit,Unit{})
    case ordinal <> rest: do IO<Unit>:
      prepared : Unit <- setup_child(db,round,Branching.number(ordinal),owner)
      setup_children(db,round,owner,rest)

def launch(+db: String, +id: String, +round: String, +owner: String, +root: String, +count: U32) -> IO(Unit):
  do IO<Unit>:
    directory : Unit <- IO.try(Unit,F.Files.mkdir(root))
    prepared : Unit <- Branching.prepare_candidates(db,round,root,count)
    rows : String <- IO.try(String,DB.Sql.read(db,"SELECT ordinal FROM branch_candidates WHERE round=" ++ C.q(round) ++ " ORDER BY ordinal;"))
    launched : Unit <- setup_children(db,round,owner,Tx.split_lines(rows))
    started_output(db,id)

def conductor_check(+db: String, +actor: String) -> IO(Unit):
  M.check(db,"SELECT EXISTS(SELECT 1 FROM sessions WHERE id=" ++ C.q(actor) ++ " AND " ++ C.assigned_role("id") ++ "='conductor' AND NOT " ++ C.stopped_session_sql("id") ++ ")","Experiments require an unstopped recorded Conductor.")

# The Ensemble code validates the policy name: an unaccepted policy creates no
# Ensemble and the experiment is refused. A database made before the sealed
# policy existed accepts it after the same migration that the ensemble action
# runs.
def ensemble(+db: String, +id: String, +owner: String, +coupling: String) -> IO(Unit):
  do IO<Unit>:
    migrated : Unit <- Phase.ensure_sealed_coupling(db)
    saved : String <- IO.try(String,Store.apply(db,C.Ensemble{id,owner,coupling}))
    M.check(db,"EXISTS(SELECT 1 FROM ensembles WHERE id=" ++ C.q(id) ++ " AND owner=" ++ C.q(owner) ++ " AND coupling=" ++ C.q(coupling) ++ ")","The Ensemble policy " ++ coupling ++ " is not accepted. Use help ensemble for the accepted policies.")

# --- replay -------------------------------------------------------------------

def rule_config(+db: String, +boundary: String, +options: List<&2,D.Option>) -> IO(String):
  Bool.pick(IO(String),D.present(options,"--route"),
    (do IO<String>:
      +workspace : String <- M.field(db,"branch_rounds",boundary,"workspace")
      route_config(db,workspace,D.value(options,"--route",""))),
    IO.pure(String,"{}"))

def replay(+db: String, +actor: String, +boundary: String, +options: List<&2,D.Option>) -> IO(Unit):
  do IO<Unit>:
    ready : Unit <- ensure(db)
    authorized : Unit <- conductor_check(db,actor)
    recorded : Unit <- M.check(db,"EXISTS(SELECT 1 FROM branch_rounds WHERE id=" ++ C.q(boundary) ++ " AND snapshot<>'')","The boundary must be a recorded branch round with its workspace snapshot. Use branch status for round IDs.")
    +coupled : Bool = D.present(options,"--coupling")
    +routed : Bool = D.present(options,"--route")
    one : Unit <- M.require(Bool.or(Bool.and(coupled,Bool.not(routed)),Bool.and(routed,Bool.not(coupled))),"Replay changes one rule: supply --coupling POLICY or --route ROUTE.")
    +recorded_coupling : String <- M.scalar(db,"SELECT e.coupling FROM ensembles e JOIN branch_rounds r ON r.ensemble=e.id WHERE r.id=" ++ C.q(boundary))
    +coupling : String = D.value(options,"--coupling",recorded_coupling)
    +config : String <- rule_config(db,boundary,options)
    +rule : String = Bool.pick(String,coupled,"coupling","route")
    +value : String = Bool.pick(String,coupled,coupling,D.value(options,"--route",""))
    +recorded_value : String <- Bool.pick(IO(String),coupled,IO.pure(String,recorded_coupling),M.scalar(db,"SELECT harness||' '||model||' '||effort FROM branch_rounds WHERE id=" ++ C.q(boundary)))
    +id : String <- M.identity(db,"experiment-")
    +round : String <- M.identity(db,"branch-")
    made : Unit <- ensemble(db,id,actor,coupling)
    +cfg : String = C.q(config)
    saved : Unit <- M.write(db,"INSERT INTO branch_rounds(id,ensemble,owner,source,ancestor,workspace,branch_count,snapshot,task,inputs,knowledge,includes,evaluator,direction,harness,model,effort,command) SELECT " ++ C.q(round) ++ "," ++ C.q(id) ++ "," ++ C.q(actor) ++ ",b.source,b.ancestor,b.workspace,b.branch_count,b.snapshot,b.task,b.inputs,b.knowledge,b.includes,b.evaluator,b.direction,coalesce(json_extract(" ++ cfg ++ ",'$.harness'),b.harness),coalesce(json_extract(" ++ cfg ++ ",'$.model'),b.model),coalesce(json_extract(" ++ cfg ++ ",'$.effort'),b.effort),coalesce(json_extract(" ++ cfg ++ ",'$.command'),b.command) FROM branch_rounds b WHERE b.id=" ++ C.q(boundary) ++ ";"
      ++ "INSERT INTO experiments(id,kind,owner,ensemble,round,boundary,rule,value,recorded_value,profile,store) VALUES(" ++ C.q(id) ++ ",'replay'," ++ C.q(actor) ++ "," ++ C.q(id) ++ "," ++ C.q(round) ++ "," ++ C.q(boundary) ++ "," ++ C.q(rule) ++ "," ++ C.q(value) ++ "," ++ C.q(recorded_value) ++ ",coalesce(json_extract(" ++ cfg ++ ",'$.profile'),''),coalesce(json_extract(" ++ cfg ++ ",'$.store'),''));")
    +workspace : String <- M.field(db,"branch_rounds",round,"workspace")
    count : String <- M.field(db,"branch_rounds",round,"branch_count")
    launch(db,id,round,actor,workspace ++ "-" ++ round,Branching.number(count))

def replay_args(+db: String, +actor: String, args: List<String>) -> IO(Unit):
  match args:
    case +boundary <> rest: do IO<Unit>:
      +parsed : List<&2,D.Option> <- IO.pass(List<&2,D.Option>,options(rest,Nil{}))
      accepted : Unit <- M.require(allowed("replay",parsed),"Replay accepts --coupling POLICY or --route ROUTE. Use experiment --help.")
      replay(db,actor,boundary,parsed)
    case Nil{}: IO.die(Unit,2,"Replay requires a BOUNDARY branch round. Use experiment --help.")

# --- noise audit --------------------------------------------------------------

def noise(+db: String, +actor: String, +route: String, +count: U32, +options: List<&2,D.Option>) -> IO(Unit):
  do IO<Unit>:
    ready : Unit <- ensure(db)
    authorized : Unit <- conductor_check(db,actor)
    positive : Unit <- M.require(Bool.not(U32.is_eq(count,0)),"A noise audit requires a positive session count K.")
    +text : String <- Branching.task(options,"")
    supplied : Unit <- M.require(Bool.not(String.is_empty(text)),"A noise audit requires its complete input: --text TEXT or --file PATH.")
    +workspace : String <- M.scalar(db,"SELECT workspace FROM sessions WHERE id=" ++ C.q(actor))
    present : Unit <- M.require(Bool.not(String.is_empty(workspace)),"A noise audit starts its sessions at a snapshot of the caller's recorded Git workspace, and this session records none.")
    +config : String <- route_config(db,workspace,route)
    +cfg : String = C.q(config)
    +id : String <- M.identity(db,"experiment-")
    +round : String <- M.identity(db,"branch-")
    made : Unit <- ensemble(db,id,actor,"loose")
    +snapshot : String <- W.snapshot(db,workspace,round,"[]")
    saved : Unit <- M.write(db,"INSERT INTO branch_rounds(id,ensemble,owner,source,ancestor,workspace,branch_count,snapshot,task,inputs,knowledge,includes,evaluator,direction,harness,model,effort,command) VALUES(" ++ C.q(round) ++ "," ++ C.q(id) ++ "," ++ C.q(actor) ++ "," ++ C.q(actor) ++ ",NULL," ++ C.q(workspace) ++ "," ++ U32.show(count) ++ "," ++ C.q(snapshot) ++ "," ++ C.q(text) ++ ",'[]','[]','[]','[]','max',json_extract(" ++ cfg ++ ",'$.harness'),json_extract(" ++ cfg ++ ",'$.model'),json_extract(" ++ cfg ++ ",'$.effort'),json_extract(" ++ cfg ++ ",'$.command'));"
      ++ "INSERT INTO experiments(id,kind,owner,ensemble,round,boundary,rule,value,recorded_value,profile,store) VALUES(" ++ C.q(id) ++ ",'noise'," ++ C.q(actor) ++ "," ++ C.q(id) ++ "," ++ C.q(round) ++ ",NULL,'route'," ++ C.q(route) ++ ",'',json_extract(" ++ cfg ++ ",'$.profile'),json_extract(" ++ cfg ++ ",'$.store'));")
    launch(db,id,round,actor,workspace ++ "-" ++ round,count)

def noise_args(+db: String, +actor: String, args: List<String>) -> IO(Unit):
  match args:
    case +route <> +count <> rest: do IO<Unit>:
      +parsed : List<&2,D.Option> <- IO.pass(List<&2,D.Option>,options(rest,Nil{}))
      accepted : Unit <- M.require(allowed("noise",parsed),"Noise accepts --text TEXT or --file PATH. Use experiment --help.")
      noise(db,actor,route,Branching.number(count),parsed)
    case other: IO.die(Unit,2,"Noise requires ROUTE and K. Use experiment --help.")

# --- random choice ------------------------------------------------------------

def quoted(values: List<String>) -> String:
  match values:
    case Nil{}: ""
    case value <> Nil{}: C.q(value)
    case value <> rest: C.q(value) ++ "," ++ quoted(rest)

def environment(result: Result<&1,&1,U32 & String,String>) -> String:
  match result:
    case Done{value}: value
    case Fail{error}: ""

# One uniform pick by rejection sampling. Seeded picks continue the Park-Miller
# minimal standard sequence (x' = 16807 x mod 2^31-1) from the last pick with the
# same seed, and use x-1. Other picks use the low 31 bits of SQLite random().
def draw_sql(+seed: String, +opts: String) -> String:
  Bool.pick(String,String.is_empty(seed),
    "WITH RECURSIVE o(n) AS (SELECT json_array_length(" ++ opts ++ ")),d(x) AS (SELECT random()&2147483647 UNION ALL SELECT random()&2147483647 FROM d,o WHERE x>=(2147483648/n)*n),u(x,v) AS (SELECT x,x FROM d,o WHERE x<(2147483648/n)*n LIMIT 1) ",
    "WITH RECURSIVE o(n) AS (SELECT json_array_length(" ++ opts ++ ")),s(v) AS (SELECT coalesce((SELECT draw FROM experiment_choices WHERE seed=" ++ seed ++ " ORDER BY rowid DESC LIMIT 1),1+(" ++ seed ++ "%2147483646))),d(x) AS (SELECT (16807*v)%2147483647 FROM s UNION ALL SELECT (16807*x)%2147483647 FROM d,o WHERE x-1>=(2147483646/n)*n),u(x,v) AS (SELECT x,x-1 FROM d,o WHERE x-1<(2147483646/n)*n LIMIT 1) ")

def choose(+db: String, +actor: String, +name: String, values: List<String>) -> IO(Unit):
  do IO<Unit>:
    ready : Unit <- ensure(db)
    named : Unit <- M.require(Bool.not(String.is_empty(name)),"A choice requires a nonempty NAME.")
    +opts : String <- M.scalar(db,"json_array(" ++ quoted(values) ++ ")")
    +o : String = C.q(opts)
    distinct : Unit <- M.check(db,"json_array_length(" ++ o ++ ")>=2 AND (SELECT count(DISTINCT value) FROM json_each(" ++ o ++ "))=json_array_length(" ++ o ++ ")","A choice requires two or more distinct options.")
    env : Result<&1,&1,U32 & String,String> <- IO.get_env("BATON_EXPERIMENT_SEED")
    +seed : String = environment(env)
    seed_ok : Unit <- M.check(db,"CASE WHEN " ++ C.q(seed) ++ "='' THEN 1 ELSE CAST(" ++ C.q(seed) ++ " AS INTEGER)>=0 AND CAST(CAST(" ++ C.q(seed) ++ " AS INTEGER) AS TEXT)=" ++ C.q(seed) ++ " END","BATON_EXPERIMENT_SEED must be a nonnegative integer.")
    +id : String <- M.identity(db,"choice-")
    saved : Unit <- M.write(db,draw_sql(seed,o) ++ "INSERT INTO experiment_choices(id,owner,name,options,probability,pick,draw,seed) SELECT " ++ C.q(id) ++ "," ++ C.q(actor) ++ "," ++ C.q(name) ++ "," ++ o ++ ",1.0/o.n,json_extract(" ++ o ++ ",'$['||(u.v%o.n)||']'),u.x," ++ Bool.pick(String,String.is_empty(seed),"NULL",seed) ++ " FROM u,o;")
    show(db,id)

def choose_args(+db: String, +actor: String, args: List<String>) -> IO(Unit):
  match args:
    case +name <> values: choose(db,actor,name,values)
    case Nil{}: IO.die(Unit,2,"Choose requires NAME and two or more options. Use experiment --help.")

# --- findings -----------------------------------------------------------------

def v(+read: String, path: String) -> String:
  "coalesce(json_extract(" ++ read ++ ",'" ++ path ++ "'),'not recorded')"

def claim_sql(+read: String) -> String:
  "CASE json_extract(" ++ read ++ ",'$.kind') WHEN 'replay' THEN printf('Replay %s of branch round %s changed the %s from %s to %s. Players sent the Conductor %s characters in %s messages (recorded run: %s characters in %s messages). The Conductor sent Players %s characters in %s messages (recorded run: %s in %s). Players sent each other %s messages with %s characters (recorded run: %s with %s). Players sent %s completion requests (recorded run: %s). Every Player had asked for completion %s s after the round started (recorded run: %s s). Abnormal ends: %s (recorded run: %s).',"
  ++ v(read,"$.id") ++ "," ++ v(read,"$.boundary") ++ "," ++ v(read,"$.rule") ++ "," ++ v(read,"$.recordedValue") ++ ",CASE json_extract(" ++ read ++ ",'$.rule') WHEN 'route' THEN json_extract(" ++ read ++ ",'$.value')||' ('||json_extract(" ++ read ++ ",'$.replay.harness')||' '||json_extract(" ++ read ++ ",'$.replay.model')||' '||json_extract(" ++ read ++ ",'$.replay.effort')||')' ELSE json_extract(" ++ read ++ ",'$.value') END,"
  ++ v(read,"$.replay.toConductor.characters") ++ "," ++ v(read,"$.replay.toConductor.messages") ++ "," ++ v(read,"$.recorded.toConductor.characters") ++ "," ++ v(read,"$.recorded.toConductor.messages") ++ ","
  ++ v(read,"$.replay.fromConductor.characters") ++ "," ++ v(read,"$.replay.fromConductor.messages") ++ "," ++ v(read,"$.recorded.fromConductor.characters") ++ "," ++ v(read,"$.recorded.fromConductor.messages") ++ ","
  ++ v(read,"$.replay.betweenPlayers.messages") ++ "," ++ v(read,"$.replay.betweenPlayers.characters") ++ "," ++ v(read,"$.recorded.betweenPlayers.messages") ++ "," ++ v(read,"$.recorded.betweenPlayers.characters") ++ ","
  ++ v(read,"$.replay.completionRequests") ++ "," ++ v(read,"$.recorded.completionRequests") ++ "," ++ v(read,"$.replay.playersDoneSeconds") ++ "," ++ v(read,"$.recorded.playersDoneSeconds") ++ ","
  ++ v(read,"$.replay.abnormalEnds") ++ "," ++ v(read,"$.recorded.abnormalEnds") ++ ")"
  ++ " ELSE printf('Noise audit %s gave one input to %s sessions on route %s (%s %s %s). %s sessions answered with %s distinct answers; %s of the answer pairs disagree; the standard deviation of the answers is %s.',"
  ++ v(read,"$.id") ++ "," ++ v(read,"$.audit.sessions") ++ "," ++ v(read,"$.value") ++ "," ++ v(read,"$.audit.harness") ++ "," ++ v(read,"$.audit.model") ++ "," ++ v(read,"$.audit.effort") ++ ","
  ++ v(read,"$.audit.answered") ++ ",json_array_length(" ++ read ++ ",'$.audit.answers')," ++ v(read,"$.audit.disagreeingPairShare") ++ "," ++ v(read,"$.audit.standardDeviation") ++ ") END"

def evidence_sql(+read: String) -> String:
  "CASE json_extract(" ++ read ++ ",'$.kind') WHEN 'replay' THEN printf('Recorded run: branch round %s with Players %s. Replay: branch round %s with Players %s. Complete read (experiment read %s): %s'," ++ v(read,"$.boundary") ++ ",json_extract(" ++ read ++ ",'$.recorded.players')," ++ v(read,"$.round") ++ ",json_extract(" ++ read ++ ",'$.replay.players')," ++ v(read,"$.id") ++ "," ++ read ++ ")"
  ++ " ELSE printf('Audit: branch round %s with sessions %s. Complete read (experiment read %s): %s'," ++ v(read,"$.round") ++ ",json_extract(" ++ read ++ ",'$.audit.players')," ++ v(read,"$.id") ++ "," ++ read ++ ") END"

def limits_sql(+read: String) -> String:
  "CASE json_extract(" ++ read ++ ",'$.kind') WHEN 'replay' THEN 'One recorded run and one replay from the same boundary. Each side is a single run, so the difference also contains run-to-run variation; paired differences over several replays separate the rule from that variation. The values are counted from the messages and execution changes recorded when this finding was written.'"
  ++ " ELSE printf('%s of %s sessions had sent a completion request when this finding was written. Answers are compared as text after surrounding white space is removed. One input on one route.'," ++ v(read,"$.audit.answered") ++ "," ++ v(read,"$.audit.sessions") ++ ") END"

def record(+db: String, +actor: String, +id: String) -> IO(Unit):
  do IO<Unit>:
    ready : Unit <- ensure(db)
    +saved : String <- M.scalar(db,"SELECT " ++ experiment_json() ++ " FROM experiments x WHERE x.id=" ++ C.q(id))
    found : Unit <- M.require(Bool.not(String.is_empty(saved)),"No experiment " ++ id ++ " is recorded. Use experiment read to list them.")
    +read : String = C.q(saved)
    claim : String <- M.scalar(db,claim_sql(read))
    evidence : String <- M.scalar(db,evidence_sql(read))
    limits : String <- M.scalar(db,limits_sql(read))
    +finding : String <- M.identity(db,"experiment-finding-")
    Knowledge.record(db,finding,actor,claim,evidence,limits)

# --- dispatch -----------------------------------------------------------------

def read_args(+db: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: do IO<Unit>:
      ready : Unit <- ensure(db)
      show(db,"")
    case +id <> Nil{}: do IO<Unit>:
      ready : Unit <- ensure(db)
      show(db,id)
    case other: IO.die(Unit,2,"Read takes at most one experiment or choice ID.")

def record_args(+db: String, +actor: String, args: List<String>) -> IO(Unit):
  match args:
    case +id <> Nil{}: record(db,actor,id)
    case other: IO.die(Unit,2,"Record requires one experiment ID.")

def act(+db: String, +actor: String, action: String, args: List<String>) -> IO(Unit):
  match action:
    case "replay": replay_args(db,actor,args)
    case "noise": noise_args(db,actor,args)
    case "choose": choose_args(db,actor,args)
    case "read": read_args(db,args)
    case "record": record_args(db,actor,args)
    case other: IO.die(Unit,2,"Choose experiment replay, noise, choose, read or record. Use experiment --help.")

def execute(db: String, session: String, +verb: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: IO.write(help())
    case "--help" <> Nil{}: IO.write(help())
    case "-h" <> Nil{}: IO.write(help())
    case action <> rest: act(db,session,action,rest)
