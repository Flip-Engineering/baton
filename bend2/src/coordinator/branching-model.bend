import Base
import ../coordinator/commands.bend as C
import ./store.bend as Store
import ./knowledge.bend as Knowledge
import ./native-initial-input.bend as Initial
import ../host/sqlite.bend as DB
import ../context/request.bend as Req
import ../git/text.bend as Tx

# A round records an explicit Conductor intervention. Native attempts, receipts,
# stops, initialization seeds and usage retain their existing owning tables.
def schema() -> String:
  "CREATE TABLE IF NOT EXISTS branch_rounds(id TEXT PRIMARY KEY NOT NULL,ensemble TEXT NOT NULL REFERENCES ensembles(id),owner TEXT NOT NULL REFERENCES sessions(id),source TEXT NOT NULL REFERENCES sessions(id),ancestor TEXT REFERENCES branch_rounds(id),workspace TEXT NOT NULL,branch_count INTEGER NOT NULL CHECK(branch_count>0),snapshot TEXT NOT NULL DEFAULT '',task TEXT NOT NULL,inputs TEXT NOT NULL CHECK(json_valid(inputs)),knowledge TEXT NOT NULL CHECK(json_valid(knowledge)),includes TEXT NOT NULL CHECK(json_valid(includes)),evaluator TEXT NOT NULL CHECK(json_valid(evaluator)),direction TEXT NOT NULL CHECK(direction IN('max','min')),harness TEXT NOT NULL,model TEXT NOT NULL,effort TEXT NOT NULL,command TEXT NOT NULL,created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
  ++ "CREATE TABLE IF NOT EXISTS branch_candidates(round TEXT NOT NULL REFERENCES branch_rounds(id),ordinal INTEGER NOT NULL,session TEXT UNIQUE NOT NULL,workspace TEXT NOT NULL,branch TEXT NOT NULL,PRIMARY KEY(round,ordinal));"
  ++ "CREATE TABLE IF NOT EXISTS branch_operations(id INTEGER PRIMARY KEY AUTOINCREMENT,round TEXT NOT NULL REFERENCES branch_rounds(id),session TEXT NOT NULL,operation TEXT NOT NULL,result TEXT NOT NULL CHECK(json_valid(result)),recorded TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
  ++ "CREATE TABLE IF NOT EXISTS branch_evaluations(id TEXT PRIMARY KEY NOT NULL,round TEXT NOT NULL REFERENCES branch_rounds(id),session TEXT NOT NULL REFERENCES sessions(id),snapshot TEXT NOT NULL DEFAULT '',workspace TEXT NOT NULL,argv TEXT NOT NULL CHECK(json_valid(argv)),native TEXT NOT NULL,attempt TEXT NOT NULL,phase TEXT NOT NULL,native_status TEXT NOT NULL,result TEXT CHECK(result IS NULL OR json_valid(result)),accepted INTEGER,score REAL,recorded TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
  ++ "CREATE TABLE IF NOT EXISTS branch_selections(round TEXT PRIMARY KEY NOT NULL REFERENCES branch_rounds(id),session TEXT NOT NULL,evaluation TEXT REFERENCES branch_evaluations(id),reason TEXT NOT NULL,actor TEXT NOT NULL REFERENCES sessions(id),recorded TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
  ++ "CREATE TABLE IF NOT EXISTS branch_evaluation_rounds(id TEXT PRIMARY KEY NOT NULL,round TEXT NOT NULL REFERENCES branch_rounds(id),inputs TEXT NOT NULL CHECK(json_valid(inputs)),recorded TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
  ++ "CREATE TABLE IF NOT EXISTS branch_evaluation_round_members(evaluation TEXT PRIMARY KEY NOT NULL REFERENCES branch_evaluations(id),evaluation_round TEXT NOT NULL REFERENCES branch_evaluation_rounds(id));"

def ensure(+db: String) -> IO(Unit):
  do IO<Unit>:
    ready : Unit <- Store.ensure_before_begin(db)
    made : String <- IO.try(String,DB.Sql.query(db,Knowledge.knowledge_schema() ++ Initial.schema() ++ schema()))
    IO.pure(Unit,Unit{})

def scalar(+db: String, expression: String) -> IO(String):
  do IO<String>:
    encoded : String <- IO.try(String,DB.Sql.read(db,"SELECT hex(coalesce((" ++ expression ++ "),''));"))
    IO.pure(String,Req.scalar_value(Req.decode_scalar_utf8(Tx.hex_decode(Tx.trim_nl(encoded)))))

def field(db: String, table: String, +id: String, name: String) -> IO(String):
  scalar(db,"SELECT " ++ name ++ " FROM " ++ table ++ " WHERE id=" ++ C.q(id))

def require(ok: Bool, cause: String) -> IO(Unit):
  Bool.pick(IO(Unit),ok,IO.pure(Unit,Unit{}),IO.die(Unit,2,cause))

def check(+db: String, expression: String, cause: String) -> IO(Unit):
  do IO<Unit>:
    answer : String <- scalar(db,expression)
    require(String.eq(answer,"1"),cause)

def write(+db: String, sql: String) -> IO(Unit):
  do IO<Unit>:
    saved : String <- IO.try(String,Store.transact_sql(db,"BEGIN IMMEDIATE;" ++ sql ++ "COMMIT;"))
    IO.pure(Unit,Unit{})

def identity(db: String, prefix: String) -> IO(String):
  scalar(db,C.q(prefix) ++ "||lower(hex(randomblob(16)))")

def ensemble(+db: String, +actor: String, +selected: String) -> IO(String):
  do IO<String>:
    authorized : Unit <- check(db,"SELECT EXISTS(SELECT 1 FROM sessions WHERE id=" ++ C.q(actor) ++ " AND " ++ C.assigned_role("id") ++ "='conductor' AND NOT " ++ C.stopped_session_sql("id") ++ ")","Branching requires an unstopped recorded Conductor.")
    +found : String <- scalar(db,"SELECT CASE WHEN count(*)=1 THEN min(id) ELSE '' END FROM ensembles WHERE owner=" ++ C.q(actor) ++ Bool.pick(String,String.is_empty(selected),""," AND id=" ++ C.q(selected)))
    exact : Unit <- require(Bool.not(String.is_empty(found)),"Select --ensemble NAME for one Ensemble owned by this Conductor.")
    IO.pure(String,found)

def round(+db: String, +ensemble: String, +selected: String) -> IO(String):
  do IO<String>:
    +found : String <- scalar(db,"SELECT id FROM branch_rounds WHERE ensemble=" ++ C.q(ensemble) ++ Bool.pick(String,String.is_empty(selected)," ORDER BY rowid DESC LIMIT 1"," AND id=" ++ C.q(selected)))
    exists : Unit <- require(Bool.not(String.is_empty(found)),"This Ensemble has no selected branching round. Start one, or select an existing --round ID.")
    IO.pure(String,found)

def settled(+session: String) -> String:
  "EXISTS(SELECT 1 FROM executions WHERE session=" ++ session ++ " AND phase='exited' AND status<>'' AND status<>'owner-death')"

def operation(db: String, round: String, session: String, kind: String, result: String) -> IO(Unit):
  write(db,"INSERT INTO branch_operations(round,session,operation,result) VALUES(" ++ C.q(round) ++ "," ++ C.q(session) ++ "," ++ C.q(kind) ++ "," ++ C.q(result) ++ ");")

def candidate(+session: String) -> String:
  "json_object('player'," ++ session ++ ",'session',json((SELECT json_object('id',id,'parent',parent,'harness',harness,'model',model,'effort',effort,'native',native,'workspace',workspace,'branch',branch,'base',base) FROM sessions WHERE id=" ++ session ++ ")),'execution',(SELECT json_object('id',id,'directory',directory,'phase',phase,'status',status) FROM executions WHERE session=" ++ session ++ "),'settled',json(CASE WHEN " ++ settled(session) ++ " THEN 'true' ELSE 'false' END),'stop',(SELECT json_object('id',id,'reason',reason,'outcome',outcome) FROM session_stops WHERE session=" ++ session ++ "),'initialInputs',json((SELECT coalesce(json_group_array(json_object('attempt',attempt,'turn',turn,'seed',seed,'instruction',instruction,'guidance',guidance)),'[]') FROM native_initial_inputs WHERE session=" ++ session ++ ")), 'reports',json((SELECT coalesce(json_group_array(json_object('id',id,'body',body,'read'," ++ C.read_sql("messages") ++ ")),'[]') FROM messages WHERE sender=" ++ session ++ " AND kind IN('report','completion-request'))),'pending',json((SELECT coalesce(json_group_array(json_object('id',id,'kind',kind,'body',body)),'[]') FROM messages WHERE recipient=" ++ session ++ " AND " ++ C.owed_sql("messages") ++ ")))"

# The evaluator's stdout object, or NULL when the evaluator did not exit 0
# with one JSON object on stdout.
def evaluator_output(+result: String) -> String:
  "CASE WHEN json_extract(" ++ result ++ ",'$.waitStatus')='exit 0' AND json_extract(" ++ result ++ ",'$.cause')='' AND json_valid(json_extract(" ++ result ++ ",'$.stdout')) AND json_type(json_extract(" ++ result ++ ",'$.stdout'))='object' THEN json_extract(" ++ result ++ ",'$.stdout') END"

# An evaluation's outcome in [0, 1]. With a stated "range": [low, high] the
# score is scaled into it, reversed for direction min; a score outside its
# stated range has no outcome. Without a range, accepted true is 1 and false
# is 0.
def outcome(+output: String, +direction: String) -> String:
  +low : String = "json_extract(" ++ output ++ ",'$.range[0]')"
  +high : String = "json_extract(" ++ output ++ ",'$.range[1]')"
  +score : String = "json_extract(" ++ output ++ ",'$.score')"
  "CASE WHEN json_type(" ++ output ++ ",'$.range') IS NOT NULL THEN CASE WHEN json_type(" ++ output ++ ",'$.range')='array' AND json_array_length(" ++ output ++ ",'$.range')=2 AND json_type(" ++ output ++ ",'$.range[0]') IN('integer','real') AND json_type(" ++ output ++ ",'$.range[1]') IN('integer','real') AND json_type(" ++ output ++ ",'$.score') IN('integer','real') AND " ++ low ++ "<" ++ high ++ " AND " ++ score ++ " BETWEEN " ++ low ++ " AND " ++ high ++ " THEN (CASE WHEN " ++ direction ++ "='min' THEN " ++ high ++ "-" ++ score ++ " ELSE " ++ score ++ "-" ++ low ++ " END)*1.0/(" ++ high ++ "-" ++ low ++ ") END WHEN json_type(" ++ output ++ ",'$.accepted') IN('true','false') THEN json_extract(" ++ output ++ ",'$.accepted')*1.0 END"

# The recurrence of branching-bound.bend over the recorded outcomes, in double
# precision. In one step w holds the sums of the earlier paired rounds and p the
# next paired round.
def centred_sql() -> String:
  "((1.0+p.xs-p.xr)/2.0)"

def mean_sql() -> String:
  "((0.5+w.total)/(w.t+1.0))"

def variance_sql() -> String:
  "((0.25+w.spread)/(w.t+1.0))"

def bet_sql() -> String:
  "(CASE WHEN " ++ mean_sql() ++ "<=0.5 THEN 0.0 ELSE min(1.0,(" ++ mean_sql() ++ "-0.5)/(" ++ variance_sql() ++ "+(" ++ mean_sql() ++ "-0.5)*(" ++ mean_sql() ++ "-0.5))) END)"

def factor_sql() -> String:
  "(1.0+" ++ bet_sql() ++ "*(" ++ centred_sql() ++ "-0.5))"

def next_mean_sql() -> String:
  "((0.5+w.total+" ++ centred_sql() ++ ")/(p.t+1.0))"

# The selection bound of one branching round. For every branch taken as the
# selection, each other branch's pair value is the product of the factors of
# their paired evaluation rounds, and the branch's bound is the smaller of 1
# and the number of branches times the sum of the reciprocal pair values.
def bound_sql(+round: String) -> String:
  "(WITH cands AS (SELECT session AS player,ordinal FROM branch_candidates WHERE round=" ++ round ++ "),"
  ++ "evaluated AS (SELECT e.session AS player,coalesce(m.evaluation_round,'') AS sample,coalesce((SELECT x.rowid FROM branch_evaluation_rounds x WHERE x.id=m.evaluation_round),0) AS ordinal,row_number() OVER (PARTITION BY e.session,coalesce(m.evaluation_round,'') ORDER BY e.rowid DESC) AS latest," ++ evaluator_output("e.result") ++ " AS output FROM branch_evaluations e LEFT JOIN branch_evaluation_round_members m ON m.evaluation=e.id WHERE e.round=" ++ round ++ "),"
  ++ "outcomes AS (SELECT player,sample,ordinal," ++ outcome("output","(SELECT direction FROM branch_rounds WHERE id=" ++ round ++ ")") ++ " AS x FROM evaluated WHERE latest=1),"
  ++ "pairs AS (SELECT a.player AS selected,b.player AS rejected FROM cands a JOIN cands b ON b.player<>a.player),"
  ++ "paired AS (SELECT p.selected,p.rejected,a.sample,a.x AS xs,b.x AS xr,row_number() OVER (PARTITION BY p.selected,p.rejected ORDER BY a.ordinal) AS t FROM pairs p JOIN outcomes a ON a.player=p.selected AND a.x IS NOT NULL JOIN outcomes b ON b.player=p.rejected AND b.sample=a.sample AND b.x IS NOT NULL),"
  ++ "walk(selected,rejected,t,total,spread,value,sample,xs,xr,bet,factor) AS (SELECT selected,rejected,0,0.0,0.0,1.0,NULL,NULL,NULL,NULL,NULL FROM pairs UNION ALL SELECT w.selected,w.rejected,p.t,w.total+" ++ centred_sql() ++ ",w.spread+(" ++ centred_sql() ++ "-" ++ next_mean_sql() ++ ")*(" ++ centred_sql() ++ "-" ++ next_mean_sql() ++ "),w.value*" ++ factor_sql() ++ ",p.sample,p.xs,p.xr," ++ bet_sql() ++ "," ++ factor_sql() ++ " FROM walk w JOIN paired p ON p.selected=w.selected AND p.rejected=w.rejected AND p.t=w.t+1),"
  ++ "pairjson AS (SELECT w.selected,w.rejected,(SELECT ordinal FROM cands WHERE player=w.rejected) AS ordinal,max(w.t) AS n,w.value,coalesce(json_group_array(json_object('evaluationRound',nullif(w.sample,''),'selectedOutcome',w.xs,'rejectedOutcome',w.xr,'bet',w.bet,'factor',w.factor,'value',w.value)) FILTER (WHERE w.t>0),'[]') AS rounds FROM (SELECT * FROM walk ORDER BY selected,rejected,t) w GROUP BY w.selected,w.rejected),"
  ++ "entries AS (SELECT c.player,c.ordinal,count(j.rejected) AS rejected,min(j.n) AS least,max(j.n) AS most,CASE WHEN count(j.rejected)>0 AND min(j.n)>0 AND max(j.n)>1 THEN min(1.0,(SELECT count(*) FROM cands)*sum(1.0/j.value)) END AS value,"
  ++ "CASE WHEN count(j.rejected)=0 THEN 'The round has one branch, so no branch is rejected.' WHEN min(j.n)=0 THEN 'Branch '||(SELECT z.rejected FROM pairjson z WHERE z.selected=c.player AND z.n=0 ORDER BY z.ordinal LIMIT 1)||' has no evaluation round in which both branches have an outcome.' WHEN max(j.n)=1 THEN 'Each branch has one paired evaluation round. One evaluation per branch gives no bound; evaluate again on a fresh sample.' END AS reason FROM cands c LEFT JOIN pairjson j ON j.selected=c.player GROUP BY c.player,c.ordinal),"
  ++ "chosen AS (SELECT (SELECT session FROM branch_selections WHERE round=" ++ round ++ ") AS player) "
  ++ "SELECT json_object('branches',(SELECT count(*) FROM cands),"
  ++ "'evaluationRounds',json((SELECT json_group_array(json_object('id',nullif(id,''),'inputs',json(inputs))) FROM (SELECT '' AS id,'[]' AS inputs,0 AS ordinal WHERE EXISTS(SELECT 1 FROM evaluated WHERE sample='') UNION ALL SELECT id,inputs,rowid FROM branch_evaluation_rounds WHERE round=" ++ round ++ " ORDER BY ordinal))),"
  ++ "'selected',(SELECT player FROM chosen),"
  ++ "'value',(SELECT e.value FROM entries e JOIN chosen ON chosen.player=e.player),"
  ++ "'reason',CASE WHEN (SELECT player FROM chosen) IS NULL THEN 'No branch is selected.' ELSE (SELECT e.reason FROM entries e JOIN chosen ON chosen.player=e.player) END,"
  ++ "'pairedRounds',(SELECT e.least FROM entries e JOIN chosen ON chosen.player=e.player),"
  ++ "'candidates',json((SELECT json_group_array(json_object('player',e.player,'value',e.value,'reason',e.reason,'pairedRounds',e.least,'pairs',json((SELECT json_group_array(json_object('rejected',j.rejected,'pairedRounds',j.n,'value',j.value,'bound',min(1.0,1.0/j.value),'rounds',json(j.rounds))) FROM (SELECT * FROM pairjson z WHERE z.selected=e.player ORDER BY z.ordinal) j)))) FROM (SELECT * FROM entries ORDER BY ordinal) e))))"

# Evaluation evidence is separate from Player reports and includes its exact
# native settlement observation. Missing settlement remains visible as unknown.
def status_sql(+round: String) -> String:
  "SELECT json_object('round',r.id,'ensemble',r.ensemble,'owner',r.owner,'source',r.source,'ancestor',r.ancestor,'snapshot',nullif(r.snapshot,''),'task',r.task,'inputs',json(r.inputs),'knowledge',json(r.knowledge),'includes',json(r.includes),'evaluator',json(r.evaluator),'direction',r.direction,'candidates',json((SELECT coalesce(json_group_array(json_object('ordinal',b.ordinal,'workspace',b.workspace,'branch',b.branch,'state',json(" ++ candidate("b.session") ++ "))),'[]') FROM branch_candidates b WHERE b.round=r.id)),'evaluations',json((SELECT coalesce(json_group_array(json_object('id',e.id,'player',e.session,'evaluationRound',(SELECT m.evaluation_round FROM branch_evaluation_round_members m WHERE m.evaluation=e.id),'snapshot',nullif(e.snapshot,''),'workspace',e.workspace,'argv',json(e.argv),'native',e.native,'attempt',e.attempt,'phase',e.phase,'nativeStatus',e.native_status,'result',json(e.result),'accepted',e.accepted,'score',e.score,'outcome'," ++ outcome(evaluator_output("e.result"),"r.direction") ++ ")),'[]') FROM branch_evaluations e WHERE e.round=r.id)),'selection',(SELECT json_object('player',s.session,'evaluation',s.evaluation,'reason',s.reason,'actor',s.actor) FROM branch_selections s WHERE s.round=r.id),'bound',json(" ++ bound_sql(C.q(round)) ++ "),'operations',json((SELECT coalesce(json_group_array(json_object('player',o.session,'operation',o.operation,'result',json(o.result))),'[]') FROM branch_operations o WHERE o.round=r.id))) FROM branch_rounds r WHERE r.id=" ++ C.q(round) ++ ";"

def status(+db: String, round: String) -> IO(Unit):
  do IO<Unit>:
    saved : String <- IO.try(String,DB.Sql.read(db,status_sql(round)))
    IO.write(saved)
