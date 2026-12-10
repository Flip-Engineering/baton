import Base
import ./branching-model.bend as M
import ./branching-workspace.bend as W
import ./claims.bend as Claims
import ./agent-native.bend as Native
import ../coordinator/commands.bend as C
import ./recruit.bend as Recruit
import ../host/sqlite.bend as DB
import ../host/session-lock.bend as Lock
import ../host/files.bend as F
import ../git/types.bend as G
import ../git/process.bend as Git
import ../git/text.bend as Tx
import ../json/canonical.bend as J

# Review rounds. A Conductor starts fresh reviewer sessions at the workspace
# snapshot of a Player's settled work, one per named route, in a loose
# Ensemble that also holds the Player. Each reviewer receives the Player's
# assignment text and the change from the assignment's base to the snapshot,
# and records one verdict with a probability and the evidence it executed. The
# last verdict of a round sends the Conductor one report with every verdict.
# The read derives route error rates, error correlation, the effective number
# of reviewers and the escape estimate from recorded rounds and the later
# result of the reviewed work. Baton refuses and holds nothing because of a
# verdict.

def help() -> String:
  "review start PLAYER ROUTE... [--command EXECUTABLE]\nreview verdict accept|reject PROBABILITY EVIDENCE\nreview read [ROUND] [--costs FALSE_ACCEPT FALSE_REJECT]\nstart is called by the Player's Conductor on the Player's settled work. Each ROUTE is HARNESS:MODEL or HARNESS:MODEL:EFFORT; the text after the last colon is the effort when the model is followed by a colon. Baton snapshots the Player's workspace, creates one reviewer session per route at the snapshot in a new loose Ensemble that holds the Player and the reviewers, and dispatches to each reviewer the Player's assignment text and the change from the assignment's base to the snapshot. --command selects the executable of every reviewer; otherwise recruitment selects the harness executable.\nverdict is called by a reviewer once: accept or reject, its probability from 0 to 1 that the work has no defect, and the evidence it executed. The last verdict of a round sends the Conductor one report with every verdict.\nread prints the round: each reviewer's route, verdict, probability and evidence; the messages each pair of reviewers both read; per route the false-accept and false-reject counts and rates from every round with a later result; the pairwise error correlation of the routes, the effective number of reviewers and the escape estimate. --costs adds the expected cost of requiring every reviewer's accept and of requiring any one accept. Omitted ROUND selects the current session's latest round.\n"

def schema() -> String:
  "CREATE TABLE IF NOT EXISTS review_rounds(id TEXT PRIMARY KEY NOT NULL,owner TEXT NOT NULL REFERENCES sessions(id),player TEXT NOT NULL REFERENCES sessions(id),ensemble TEXT NOT NULL REFERENCES ensembles(id),attempt TEXT NOT NULL,native TEXT NOT NULL,workspace TEXT NOT NULL,base TEXT NOT NULL,snapshot TEXT NOT NULL,assignment TEXT NOT NULL,change TEXT NOT NULL,created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"
  ++ "CREATE TABLE IF NOT EXISTS review_reviewers(round TEXT NOT NULL REFERENCES review_rounds(id),ordinal INTEGER NOT NULL,session TEXT UNIQUE NOT NULL,harness TEXT NOT NULL,model TEXT NOT NULL,effort TEXT NOT NULL,workspace TEXT NOT NULL,branch TEXT NOT NULL,PRIMARY KEY(round,ordinal));"
  ++ "CREATE TABLE IF NOT EXISTS review_verdicts(session TEXT PRIMARY KEY NOT NULL REFERENCES review_reviewers(session),round TEXT NOT NULL REFERENCES review_rounds(id),verdict TEXT NOT NULL CHECK(verdict IN('accept','reject')),probability REAL NOT NULL CHECK(probability>=0 AND probability<=1),evidence TEXT NOT NULL,recorded TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"
  ++ "CREATE TABLE IF NOT EXISTS review_operations(id INTEGER PRIMARY KEY AUTOINCREMENT,round TEXT NOT NULL REFERENCES review_rounds(id),session TEXT NOT NULL,operation TEXT NOT NULL,result TEXT NOT NULL CHECK(json_valid(result)),recorded TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"

# The branching tables and the claims tables hold the later results of
# reviewed work, so they are created with the review tables.
def ensure(+db: String) -> IO(Unit):
  do IO<Unit>:
    ready : Unit <- M.ensure(db)
    made : String <- IO.try(String,DB.Sql.query(db,schema() ++ Claims.schema()))
    IO.pure(Unit,Unit{})

def operation(db: String, round: String, session: String, kind: String, result: String) -> IO(Unit):
  M.write(db,"INSERT INTO review_operations(round,session,operation,result) VALUES(" ++ C.q(round) ++ "," ++ C.q(session) ++ "," ++ C.q(kind) ++ "," ++ C.q(result) ++ ");")

# Each setup step runs as an ordinary coordinator command; its complete result
# is retained with the round.
def native(+db: String, +round: String, +session: String, +verb: String, args: List<String>) -> IO(String):
  do IO<String>:
    executable : String <- IO.try(String,Lock.SessionLock.executable())
    +nonce : String <- M.identity(db,"review-operation-")
    +result : String <- Native.run_input(db,0,verb,Con{executable,Con{db,args}},db ++ "." ++ nonce ++ ".stderr")
    retained : Unit <- operation(db,round,session,verb,result)
    IO.pure(String,result)

def successful(+db: String, +result: String) -> IO(Bool):
  do IO<Bool>:
    value : String <- M.scalar(db,"json_extract(" ++ C.q(result) ++ ",'$.status')='completed'")
    IO.pure(Bool,String.eq(value,"1"))

# A route names a harness, a model and an optional effort: HARNESS:MODEL or
# HARNESS:MODEL:EFFORT. The harness ends at the first colon; when the rest
# holds a colon, the text after its last colon is the effort.
def route_harness(+value: String) -> String:
  "substr(" ++ value ++ ",1,instr(" ++ value ++ ",':')-1)"

def route_rest(+value: String) -> String:
  "substr(" ++ value ++ ",instr(" ++ value ++ ",':')+1)"

def route_prefix(+value: String) -> String:
  "rtrim(" ++ route_rest(value) ++ ",replace(" ++ route_rest(value) ++ ",':',''))"

def route_model(+value: String) -> String:
  "CASE WHEN " ++ route_prefix(value) ++ "='' THEN " ++ route_rest(value) ++ " ELSE substr(" ++ route_prefix(value) ++ ",1,length(" ++ route_prefix(value) ++ ")-1) END"

def route_effort(+value: String) -> String:
  "CASE WHEN " ++ route_prefix(value) ++ "='' THEN '' ELSE substr(" ++ route_rest(value) ++ ",length(" ++ route_prefix(value) ++ ")+1) END"

def routes_valid(+routes: String) -> String:
  "CASE WHEN json_valid(" ++ C.q(routes) ++ ") THEN json_array_length(" ++ C.q(routes) ++ ")>0 AND NOT EXISTS(SELECT 1 FROM json_each(" ++ C.q(routes) ++ ") WHERE type<>'text' OR instr(value,':')<2 OR " ++ route_harness("value") ++ " NOT IN('codex','omp','muse','claude-code') OR (" ++ route_model("value") ++ ")='') ELSE 0 END"

# The positional routes become one JSON array of strings; --command selects the
# executable of every reviewer.
def route_list(+routes: String, +route: String) -> String:
  Bool.pick(String,String.is_empty(routes),route,routes ++ "," ++ route)

def start_parts(args: List<String>, +routes: String, +command: String) -> String & String:
  match args:
    case Nil{}: (routes,command)
    case "--command" <> value <> rest: start_parts(rest,routes,value)
    case head <> rest: start_parts(rest,route_list(routes,J.string_literal(head)),command)

def snapshot_locked(+db: String, +workspace: String, +id: String, lock: Maybe<U32>) -> IO(String):
  match lock:
    case None{}: IO.die(String,2,"The Player still owns a native attempt. A review starts on settled work.")
    case Some{handle}: do IO<String>:
      commit : String <- W.snapshot(db,workspace,id,"[]")
      released : Unit <- IO.try(Unit,Lock.SessionLock.release(handle))
      IO.pure(String,commit)

# Every reviewer of a round receives the same text: it names no reviewer and
# holds no report or completion summary of the Player.
def task_text(+snapshot: String, +base: String, +assignment: String, +change: String) -> String:
  "Review the change below against its assignment. This workspace holds the settled work at commit " ++ snapshot ++ ". Execute the checks you need in it. Then record your verdict once with\nbaton review verdict accept|reject PROBABILITY EVIDENCE\nPROBABILITY is your probability, from 0 to 1, that the work has no defect. EVIDENCE states each command you executed and its result. After the verdict, finish your assignment.\n\nAssignment:\n" ++ assignment ++ "\n\nChange (git diff " ++ base ++ " " ++ snapshot ++ "):\n" ++ change

def reviewer_field(+db: String, +round: String, +ordinal: String, column: String) -> IO(String):
  M.scalar(db,"SELECT " ++ column ++ " FROM review_reviewers WHERE round=" ++ C.q(round) ++ " AND ordinal=" ++ ordinal)

def recruit_reviewer(+db: String, +round: String, +owner: String, +ordinal: String) -> IO(Unit):
  do IO<Unit>:
    +reviewer : String <- reviewer_field(db,round,ordinal,"session")
    +path : String <- reviewer_field(db,round,ordinal,"workspace")
    +branch : String <- reviewer_field(db,round,ordinal,"branch")
    +harness : String <- reviewer_field(db,round,ordinal,"harness")
    +model : String <- reviewer_field(db,round,ordinal,"model")
    +effort : String <- reviewer_field(db,round,ordinal,"effort")
    +source : String <- M.field(db,"review_rounds",round,"workspace")
    +snapshot : String <- M.field(db,"review_rounds",round,"snapshot")
    +recruited : String <- native(db,round,reviewer,"recruit",["recruit",reviewer,owner,harness,model,effort,source,branch,path,snapshot])
    +ready : Bool <- successful(db,recruited)
    Bool.pick(IO(Unit),ready,M.write(db,"INSERT OR IGNORE INTO ensemble_members(ensemble,session) SELECT ensemble," ++ C.q(reviewer) ++ " FROM review_rounds WHERE id=" ++ C.q(round) ++ ";"),IO.pure(Unit,Unit{}))

def recruit_reviewers(+db: String, +round: String, +owner: String, rows: List<String>) -> IO(Unit):
  match rows:
    case Nil{}: IO.pure(Unit,Unit{})
    case ordinal <> rest: do IO<Unit>:
      recruited : Unit <- recruit_reviewer(db,round,owner,ordinal)
      recruit_reviewers(db,round,owner,rest)

# A reviewer receives its task after every reviewer of the round is a member
# of the loose Ensemble.
def dispatch_reviewer(+db: String, +round: String, +owner: String, +command: String, +body: String, +ordinal: String) -> IO(Unit):
  do IO<Unit>:
    +reviewer : String <- reviewer_field(db,round,ordinal,"session")
    +path : String <- reviewer_field(db,round,ordinal,"workspace")
    registered : String <- M.scalar(db,"EXISTS(SELECT 1 FROM ensemble_members m JOIN review_rounds r ON r.ensemble=m.ensemble WHERE r.id=" ++ C.q(round) ++ " AND m.session=" ++ C.q(reviewer) ++ ")")
    Bool.pick(IO(Unit),String.eq(registered,"1"),
      (do IO<Unit>:
        configured : String <- Bool.pick(IO(String),String.is_empty(command),IO.pure(String,""),native(db,round,reviewer,"receiver",["receiver",reviewer,command,db ++ "." ++ reviewer ++ ".native.log",path]))
        dispatched : String <- native(db,round,reviewer,"dispatch",["agent-contextual-input",owner,"dispatch","--to",reviewer,"--id",reviewer ++ ":review-task","--text",body])
        IO.pure(Unit,Unit{})),
      IO.pure(Unit,Unit{}))

def dispatch_reviewers(+db: String, +round: String, +owner: String, +command: String, +body: String, rows: List<String>) -> IO(Unit):
  match rows:
    case Nil{}: IO.pure(Unit,Unit{})
    case ordinal <> rest: do IO<Unit>:
      dispatched : Unit <- dispatch_reviewer(db,round,owner,command,body,ordinal)
      dispatch_reviewers(db,round,owner,command,body,rest)

# The later results of reviewed work, for a review_rounds row aliased R. Each
# is 1 for correct work, 0 for defective work and NULL when no record exists.
#
# A branch evaluation of the Player's reviewed attempt, recorded after the
# round started: the latest one that accepted or rejected the work. Landing
# checks print their outcome and record nothing in the database, so branch
# evaluations are the recorded check results about the same work.
def later_evaluation(+r: String) -> String:
  "(SELECT e.accepted FROM branch_evaluations e WHERE e.session="
  ++ r
  ++ ".player AND e.attempt="
  ++ r
  ++ ".attempt AND e.accepted IS NOT NULL AND e.recorded>=replace(substr("
  ++ r
  ++ ".created,1,19),'T',' ') ORDER BY e.rowid DESC LIMIT 1)"

# The verifications of the Player's findings by another session, recorded
# after the round started: 0 when the first such verification of any finding
# failed, 1 when every one held.
def later_verification(+r: String) -> String:
  "(SELECT min(first_check.result='holds') FROM finding_verifications first_check WHERE first_check.author="
  ++ r
  ++ ".player AND first_check.own=0 AND first_check.recorded_at>="
  ++ r
  ++ ".created AND first_check.seq=(SELECT min(earlier_check.seq) FROM finding_verifications earlier_check WHERE earlier_check.finding=first_check.finding AND earlier_check.own=0))"

# The work is defective when either source says so, and correct when a source
# says so and neither says defective.
def later_result(+r: String) -> String:
  +evaluated = later_evaluation(r)
  +verified = later_verification(r)
  "(CASE WHEN " ++ evaluated ++ "=0 OR " ++ verified ++ "=0 THEN 0 ELSE coalesce(" ++ evaluated ++ "," ++ verified ++ ") END)"

# Error rates, same-route joint errors, the blind-spot model per route, the
# joint acceptance products, error correlation of route pairs and the reads of
# each reviewer. A false accept is an accept of work whose later result is
# defective; a false reject is a reject of work whose later result is correct.
# For a route with k reviewers in the round, a defect is in the route's shared
# blind spot with probability c, estimated from two reviewers of the route in
# one round as c = (m2 - m^2) / (1 + m2 - 2m), and otherwise each reviewer
# misses it independently with probability mu = (m - c) / (1 - c). Routes are
# independent of each other. The square root of the correlation denominator is
# Newton's iteration from above, which stops when the next value is no smaller.
# The later results, reviewer routes, judged verdicts and verdict pairs are
# materialized once; every route and pair statistic reads them.
def read_ctes(+round: String) -> String:
  "WITH RECURSIVE rr AS MATERIALIZED (SELECT r.id, "
  ++ later_result("r")
  ++ " AS good FROM review_rounds r), rv AS MATERIALIZED (SELECT x.round, x.ordinal, x.session, x.harness, x.model, x.e"
  ++ "ffort, x.harness||':'||x.model||':'||x.effort AS route FROM review_reviewers x), v AS MATERIALIZED (SELECT x.roun"
  ++ "d, x.session, x.route, d.verdict, rr.good, CASE WHEN rr.good=0 AND d.verdict='accept' THEN 1 ELSE 0 "
  ++ "END AS fa, CASE WHEN rr.good=1 AND d.verdict='reject' THEN 1 ELSE 0 END AS fr FROM rv x JOIN review_"
  ++ "verdicts d ON d.session=x.session JOIN rr ON rr.id=x.round WHERE rr.good IS NOT NULL), pair AS MATERIALIZED (SELE"
  ++ "CT a.round, a.route AS ra, b.route AS rb, a.good, a.verdict AS va, b.verdict AS vb, a.fa+a.fr AS ea,"
  ++ " b.fa+b.fr AS eb FROM v a JOIN v b ON a.round=b.round AND a.session<>b.session), here AS (SELECT rou"
  ++ "te, harness, model, effort, count(*) AS k FROM rv WHERE round="
  ++ round
  ++ " GROUP BY route), rate AS (SELECT h.route, h.harness, h.model, h.effort, h.k, (SELECT count(DISTINCT"
  ++ " v.round) FROM v WHERE v.route=h.route) AS rounds, (SELECT count(*) FROM v WHERE v.route=h.route AND"
  ++ " v.good=0) AS nd, (SELECT count(*) FROM v WHERE v.route=h.route AND v.good=1) AS ng, (SELECT coalesc"
  ++ "e(sum(v.fa),0) FROM v WHERE v.route=h.route) AS nfa, (SELECT coalesce(sum(v.fr),0) FROM v WHERE v.ro"
  ++ "ute=h.route) AS nfr, (SELECT count(*) FROM pair p WHERE p.ra=h.route AND p.rb=h.route AND p.good=0) "
  ++ "AS pd, (SELECT count(*) FROM pair p WHERE p.ra=h.route AND p.rb=h.route AND p.good=0 AND p.va='accep"
  ++ "t' AND p.vb='accept') AS pda, (SELECT count(*) FROM pair p WHERE p.ra=h.route AND p.rb=h.route AND p"
  ++ ".good=1) AS pg, (SELECT count(*) FROM pair p WHERE p.ra=h.route AND p.rb=h.route AND p.good=1 AND p."
  ++ "va='reject' AND p.vb='reject') AS pgr FROM here h), rate2 AS (SELECT *, CASE WHEN nd>0 THEN nfa*1.0/"
  ++ "nd END AS m, CASE WHEN ng>0 THEN nfr*1.0/ng END AS r, CASE WHEN pd>0 THEN pda*1.0/pd END AS m2, CASE"
  ++ " WHEN pg>0 THEN pgr*1.0/pg END AS r2 FROM rate), rate3 AS (SELECT *, CASE WHEN 1+m2-2*m<>0 THEN (m2-"
  ++ "m*m)/(1+m2-2*m) END AS c, CASE WHEN 1+r2-2*r<>0 THEN (r2-r*r)/(1+r2-2*r) END AS cr FROM rate2), mode"
  ++ "l AS (SELECT route, k, CASE WHEN k=1 OR m=1 OR m=0 THEN 0 ELSE c END AS ca, CASE WHEN k=1 OR m=1 OR "
  ++ "m=0 THEN m WHEN c IS NULL THEN NULL ELSE (m-c)/(1-c) END AS mu, CASE WHEN k=1 OR r=1 OR r=0 THEN 0 E"
  ++ "LSE cr END AS cg, CASE WHEN k=1 OR r=1 OR r=0 THEN r WHEN cr IS NULL THEN NULL ELSE (r-cr)/(1-cr) EN"
  ++ "D AS nu FROM rate3), pw(route, i, a, b, g, h) AS (SELECT route, 1, mu, 1-mu, nu, 1-nu FROM model UNI"
  ++ "ON ALL SELECT pw.route, pw.i+1, pw.a*model.mu, pw.b*(1-model.mu), pw.g*model.nu, pw.h*(1-model.nu) F"
  ++ "ROM pw JOIN model ON model.route=pw.route WHERE pw.i<model.k), factor AS (SELECT row_number() OVER ("
  ++ "ORDER BY model.route) AS n, model.route, model.ca+(1-model.ca)*pw.a AS ad, (1-model.ca)*pw.b AS jd, "
  ++ "(1-model.cg)*pw.h AS ag, model.cg+(1-model.cg)*pw.g AS jg FROM model JOIN pw ON pw.route=model.route"
  ++ " AND pw.i=model.k), prod(n, ad, jd, ag, jg) AS (SELECT 0, 1.0, 1.0, 1.0, 1.0 UNION ALL SELECT f.n, p"
  ++ "rod.ad*f.ad, prod.jd*f.jd, prod.ag*f.ag, prod.jg*f.jg FROM prod JOIN factor f ON f.n=prod.n+1), join"
  ++ "t AS (SELECT ad, jd, ag, jg FROM prod WHERE n=(SELECT count(*) FROM factor)), rpair AS (SELECT a.ord"
  ++ "inal AS oa, b.ordinal AS ob, a.session AS sa, b.session AS sb, a.route AS ra, b.route AS rb FROM rv "
  ++ "a JOIN rv b ON a.round=b.round AND a.ordinal<b.ordinal WHERE a.round="
  ++ round
  ++ "), cs AS (SELECT q.ra, q.rb, (SELECT count(*) FROM pair p WHERE p.ra=q.ra AND p.rb=q.rb) AS n, (SELE"
  ++ "CT coalesce(sum(p.ea),0) FROM pair p WHERE p.ra=q.ra AND p.rb=q.rb) AS sx, (SELECT coalesce(sum(p.eb"
  ++ "),0) FROM pair p WHERE p.ra=q.ra AND p.rb=q.rb) AS sy, (SELECT coalesce(sum(p.ea*p.eb),0) FROM pair "
  ++ "p WHERE p.ra=q.ra AND p.rb=q.rb) AS sxy FROM (SELECT DISTINCT ra, rb FROM rpair) q), cv AS (SELECT *"
  ++ ", (n*sx-sx*sx)*1.0*(n*sy-sy*sy) AS v FROM cs), sq(ra, rb, v, x) AS (SELECT ra, rb, v, CASE WHEN v>1 "
  ++ "THEN v ELSE 1.0 END FROM cv WHERE v>0 UNION ALL SELECT ra, rb, v, (x+v/x)/2 FROM sq WHERE (x+v/x)/2<"
  ++ "x), corr AS (SELECT cv.ra, cv.rb, CASE WHEN cv.ra=cv.rb THEN cv.n/2 ELSE cv.n END AS pairs, (cv.n*cv"
  ++ ".sxy-cv.sx*cv.sy)/(SELECT min(x) FROM sq WHERE sq.ra=cv.ra AND sq.rb=cv.rb) AS rho FROM cv), neff AS"
  ++ " (SELECT (SELECT count(*) FROM rv WHERE round="
  ++ round
  ++ ") AS n, count(rpair.sa) AS np, coalesce(sum(corr.rho IS NULL),0) AS missing, avg(corr.rho) AS mean F"
  ++ "ROM rpair LEFT JOIN corr ON corr.ra=rpair.ra AND corr.rb=rpair.rb), rd AS (SELECT DISTINCT g.recipie"
  ++ "nt AS session, m.id, m.kind, m.sender, m.body FROM message_reads g JOIN messages m ON m.id=g.message"
  ++ " WHERE g.recipient IN (SELECT session FROM review_reviewers WHERE round="
  ++ round
  ++ ")) "

def read_select() -> String:
  "SELECT json_object('round',r.id,'owner',r.owner,'player',r.player,'ensemble',r.ensemble,'attempt',r."
  ++ "attempt,'base',r.base,'snapshot',r.snapshot,'created',r.created,'assignment',r.assignment,'change',r"
  ++ ".change,'reviewers',json((SELECT coalesce(json_group_array(json_object('session',x.session,'ordinal'"
  ++ ",x.ordinal,'route',x.route,'harness',x.harness,'model',x.model,'effort',x.effort,'verdict',d.verdict"
  ++ ",'probability',d.probability,'evidence',d.evidence,'recorded',d.recorded)),'[]') FROM (SELECT * FROM"
  ++ " rv WHERE round=r.id ORDER BY ordinal) x LEFT JOIN review_verdicts d ON d.session=x.session)),'share"
  ++ "dInputs',json((SELECT coalesce(json_group_array(json_object('reviewers',json_array(p.sa,p.sb),'input"
  ++ "s',json((SELECT coalesce(json_group_array(json_object('kind',x.kind,'sender',x.sender,'messages',jso"
  ++ "n_array(x.id,y.id),'characters',length(x.body))),'[]') FROM rd x JOIN rd y ON x.body=y.body WHERE x."
  ++ "session=p.sa AND y.session=p.sb)))),'[]') FROM (SELECT * FROM rpair ORDER BY oa,ob) p)),'laterResult"
  ++ "',json_object('sources',json_array('branch_evaluations','finding_verifications'),'result',(SELECT CASE good WHEN 1 THEN 'correct' WHEN 0 "
  ++ "THEN 'defective' END FROM rr WHERE rr.id=r.id)),'roundsWithLaterResult',(SELECT count(*) FROM rr WHE"
  ++ "RE good IS NOT NULL),'roundsWithoutLaterResult',(SELECT count(*) FROM rr WHERE good IS NULL),'routes"
  ++ "',json((SELECT coalesce(json_group_array(json_object('route',route,'harness',harness,'model',model,'"
  ++ "effort',effort,'reviewers',k,'rounds',rounds,'defective',nd,'correct',ng,'falseAccepts',nfa,'falseRe"
  ++ "jects',nfr,'falseAcceptRate',m,'falseRejectRate',r,'samePairsDefective',pd/2,'samePairsBothAccepted'"
  ++ ",pda/2,'samePairsCorrect',pg/2,'samePairsBothRejected',pgr/2,'sharedMissShare',c,'sharedRejectShare'"
  ++ ",cr)),'[]') FROM (SELECT * FROM rate3 ORDER BY route))),'correlations',json((SELECT coalesce(json_gr"
  ++ "oup_array(json_object('routes',json_array(ra,rb),'pairs',pairs,'correlation',rho)),'[]') FROM (SELEC"
  ++ "T * FROM corr ORDER BY ra,rb))),'effectiveReviewers',(SELECT json_object('reviewers',n,'meanCorrelat"
  ++ "ion',CASE WHEN missing=0 THEN mean END,'nEff',CASE WHEN n=1 THEN 1.0 WHEN missing>0 OR mean IS NULL "
  ++ "THEN NULL WHEN 1+(n-1)*mean<=0 THEN NULL ELSE n/(1+(n-1)*mean) END) FROM neff),'escape',(SELECT ad F"
  ++ "ROM joint),'operations',json((SELECT coalesce(json_group_array(json_object('session',o.session,'oper"
  ++ "ation',o.operation,'result',json(o.result))),'[]') FROM (SELECT * FROM review_operations WHERE round"
  ++ "=r.id ORDER BY id) o))"

# Sah and Stiglitz: requiring every reviewer's accept accepts defective work
# when all accept it; requiring any one accept rejects correct work when all
# reject it. The defective share is the measured share of rounds with a later
# result whose work was defective.
def costs_sql(+fa: String, +fr: String) -> String:
  ",'costs',(SELECT json_object('falseAcceptCost',"
  ++ fa
  ++ ",'falseRejectCost',"
  ++ fr
  ++ ",'defectiveShare',p,'everyAccept',json_object('acceptsDefective',ad,'rejectsCorrect',1-ag,'expectedC"
  ++ "ost',p*"
  ++ fa
  ++ "*ad+(1-p)*"
  ++ fr
  ++ "*(1-ag)),'anyAccept',json_object('acceptsDefective',1-jd,'rejectsCorrect',jg,'expectedCost',p*"
  ++ fa
  ++ "*(1-jd)+(1-p)*"
  ++ fr
  ++ "*jg)) FROM joint, (SELECT (SELECT avg(good=0) FROM rr WHERE good IS NOT NULL) AS p))"


def show(+db: String, +round: String, costs: String) -> IO(Unit):
  do IO<Unit>:
    +saved : String <- IO.try(String,DB.Sql.read(db,read_ctes(C.q(round)) ++ read_select() ++ costs ++ ") FROM review_rounds r WHERE r.id=" ++ C.q(round) ++ ";"))
    Bool.pick(IO(Unit),String.is_empty(Tx.trim_nl(saved)),IO.die(Unit,1,"No review round " ++ round ++ " is recorded."),IO.write(saved))

# The round, its loose Ensemble with the Player and the reviewer rows are one
# transaction.
def round_sql(+round: String, +actor: String, +player: String, +workspace: String, +base: String, +snapshot: String, +assignment: String, +change: String, +root: String, +routes: String) -> String:
  "INSERT INTO ensembles(id,owner,coupling) VALUES(" ++ C.q(round) ++ "," ++ C.q(actor) ++ ",'loose');"
  ++ "INSERT INTO ensemble_members(ensemble,session) VALUES(" ++ C.q(round) ++ "," ++ C.q(player) ++ ");"
  ++ "INSERT INTO review_rounds(id,owner,player,ensemble,attempt,native,workspace,base,snapshot,assignment,change) SELECT " ++ C.q(round) ++ "," ++ C.q(actor) ++ "," ++ C.q(player) ++ "," ++ C.q(round) ++ ",coalesce((SELECT directory FROM executions WHERE session=" ++ C.q(player) ++ "),''),native," ++ C.q(workspace) ++ "," ++ C.q(base) ++ "," ++ C.q(snapshot) ++ "," ++ C.q(assignment) ++ "," ++ C.q(change) ++ " FROM sessions WHERE id=" ++ C.q(player) ++ ";"
  ++ "INSERT INTO review_reviewers(round,ordinal,session,harness,model,effort,workspace,branch) SELECT " ++ C.q(round) ++ ",CAST(key AS INTEGER)," ++ C.q(round) ++ "||'-'||key," ++ route_harness("value") ++ "," ++ route_model("value") ++ "," ++ route_effort("value") ++ "," ++ C.q(root) ++ "||'/'||key," ++ C.q("baton/" ++ round) ++ "||'-'||key FROM json_each(" ++ C.q(routes) ++ ");"

def start_routes(+db: String, +actor: String, +player: String, +listed: String, +command: String) -> IO(Unit):
  do IO<Unit>:
    coordinated : Unit <- M.check(db,"EXISTS(SELECT 1 FROM sessions WHERE id=" ++ C.q(player) ++ " AND " ++ C.current_coordinator_sql(C.q(player)) ++ "=" ++ C.q(actor) ++ ")","review start is called by the Player's current coordinator. Name a Player of this session.")
    settled : Unit <- M.check(db,M.settled(C.q(player)),"The Player's work is not settled. Start a review after its native attempt has exited.")
    +routes : String = "[" ++ listed ++ "]"
    valid : Unit <- M.check(db,routes_valid(routes),"Name one or more routes as HARNESS:MODEL or HARNESS:MODEL:EFFORT with a codex, omp, muse or claude-code harness and a model.")
    +workspace : String <- M.scalar(db,"SELECT workspace FROM sessions WHERE id=" ++ C.q(player))
    +base : String <- M.scalar(db,"SELECT base FROM sessions WHERE id=" ++ C.q(player))
    recorded : Unit <- M.require(Bool.and(Bool.not(String.is_empty(workspace)),Bool.not(String.is_empty(base))),"The Player has no recorded workspace and assignment base. A review compares the settled workspace with its base.")
    +assignment : String <- M.scalar(db,"SELECT body FROM messages WHERE seq=" ++ C.task_assignment_sql(C.q(player)))
    assigned : Unit <- M.require(Bool.not(String.is_empty(assignment)),"The Player has no recorded assignment text.")
    +round : String <- M.identity(db,"review-")
    lock : Maybe<U32> <- IO.try(Maybe<U32>,Lock.SessionLock.try_acquire(db,player))
    +snapshot : String <- snapshot_locked(db,workspace,round,lock)
    diffed : G.GitOut <- Git.runGit(workspace,["diff","--no-color","--no-ext-diff",base,snapshot])
    +change : String <- Recruit.git_output("review change",diffed)
    +root : String = workspace ++ "-" ++ round
    saved : Unit <- M.write(db,round_sql(round,actor,player,workspace,base,snapshot,assignment,change,root,routes))
    directory : Unit <- IO.try(Unit,F.Files.mkdir(root))
    +rows : String <- IO.try(String,DB.Sql.read(db,"SELECT ordinal FROM review_reviewers WHERE round=" ++ C.q(round) ++ " ORDER BY ordinal;"))
    recruited : Unit <- recruit_reviewers(db,round,actor,Tx.split_lines(rows))
    dispatched : Unit <- dispatch_reviewers(db,round,actor,command,task_text(snapshot,base,assignment,change),Tx.split_lines(rows))
    show(db,round,"")

def start_selected(+db: String, +actor: String, +player: String, parts: String & String) -> IO(Unit):
  (listed,command)=parts
  start_routes(db,actor,player,listed,command)

def start(+db: String, +actor: String, +player: String, args: List<String>) -> IO(Unit):
  start_selected(db,actor,player,start_parts(args,"",""))

def probability_valid(+value: String) -> String:
  "CASE WHEN json_valid(" ++ C.q(value) ++ ") THEN json_type(" ++ C.q(value) ++ ") IN('integer','real') AND CAST(" ++ C.q(value) ++ " AS REAL)>=0 AND CAST(" ++ C.q(value) ++ " AS REAL)<=1 ELSE 0 END"

def complete_sql(+round: String) -> String:
  "(SELECT count(*) FROM review_verdicts WHERE round=" ++ C.q(round) ++ ")=(SELECT count(*) FROM review_reviewers WHERE round=" ++ C.q(round) ++ ")"

# The report's identity and text derive from the round, so a repeated or
# concurrent last verdict repeats the same admission.
def notice_id(round: String) -> String:
  round ++ ":verdicts"

def notice_sql(+round: String) -> String:
  "SELECT 'Every reviewer of review round '||r.id||' recorded a verdict on the work of '||r.player||'. Read the round with baton review read '||r.id||'.'||char(10)||json_object('round',r.id,'player',r.player,'verdicts',json((SELECT json_group_array(json_object('reviewer',x.session,'route',x.harness||':'||x.model||':'||x.effort,'verdict',d.verdict,'probability',d.probability,'evidence',d.evidence)) FROM (SELECT * FROM review_reviewers WHERE round=r.id ORDER BY ordinal) x JOIN review_verdicts d ON d.session=x.session))) FROM review_rounds r WHERE r.id=" ++ C.q(round)

def notify(+db: String, +round: String) -> IO(Unit):
  do IO<Unit>:
    +sender : String <- M.scalar(db,"SELECT session FROM review_verdicts WHERE round=" ++ C.q(round) ++ " ORDER BY rowid DESC LIMIT 1")
    +body : String <- M.scalar(db,notice_sql(round))
    sent : String <- native(db,round,sender,"report",["report",notice_id(round),sender,body])
    IO.pure(Unit,Unit{})

def verdict(+db: String, +actor: String, +choice: String, +probability: String, +evidence: String) -> IO(Unit):
  do IO<Unit>:
    reviewer : Unit <- M.check(db,"EXISTS(SELECT 1 FROM review_reviewers WHERE session=" ++ C.q(actor) ++ ")","Only a reviewer of a review round records a verdict.")
    chosen : Unit <- M.require(Bool.or(String.eq(choice,"accept"),String.eq(choice,"reject")),"The verdict is accept or reject.")
    number : Unit <- M.check(db,probability_valid(probability),"PROBABILITY is a number from 0 to 1: the probability that the work has no defect.")
    stated : Unit <- M.require(Bool.not(String.is_empty(evidence)),"EVIDENCE states the commands you executed and their results.")
    once : Unit <- M.check(db,"NOT EXISTS(SELECT 1 FROM review_verdicts WHERE session=" ++ C.q(actor) ++ ")","This reviewer has recorded its verdict. A reviewer records one verdict per round.")
    saved : Unit <- M.write(db,"INSERT INTO review_verdicts(session,round,verdict,probability,evidence) SELECT session,round," ++ C.q(choice) ++ ",CAST(" ++ C.q(probability) ++ " AS REAL)," ++ C.q(evidence) ++ " FROM review_reviewers WHERE session=" ++ C.q(actor) ++ " ON CONFLICT(session) DO NOTHING;")
    +round : String <- M.scalar(db,"SELECT round FROM review_reviewers WHERE session=" ++ C.q(actor))
    +complete : String <- M.scalar(db,complete_sql(round))
    notified : Unit <- Bool.pick(IO(Unit),String.eq(complete,"1"),notify(db,round),IO.pure(Unit,Unit{}))
    shown : String <- IO.try(String,DB.Sql.read(db,"SELECT json_object('round',round,'session',session,'verdict',verdict,'probability',probability,'evidence',evidence,'recorded',recorded,'complete',json(CASE WHEN " ++ complete_sql(round) ++ " THEN 'true' ELSE 'false' END),'notice',CASE WHEN " ++ complete_sql(round) ++ " THEN " ++ C.q(notice_id(round)) ++ " END) FROM review_verdicts WHERE session=" ++ C.q(actor) ++ ";"))
    IO.write(shown)

def selected_round(+db: String, +actor: String, +explicit: String) -> IO(String):
  do IO<String>:
    +found : String <- M.scalar(db,Bool.pick(String,String.is_empty(explicit),"SELECT id FROM review_rounds WHERE owner=" ++ C.q(actor) ++ " ORDER BY rowid DESC LIMIT 1","SELECT id FROM review_rounds WHERE id=" ++ C.q(explicit)))
    exists : Unit <- M.require(Bool.not(String.is_empty(found)),"Select a recorded review round: review read ROUND.")
    IO.pure(String,found)

def costs_valid(+fa: String, +fr: String) -> String:
  "CASE WHEN json_valid(" ++ C.q(fa) ++ ") AND json_valid(" ++ C.q(fr) ++ ") THEN json_type(" ++ C.q(fa) ++ ") IN('integer','real') AND json_type(" ++ C.q(fr) ++ ") IN('integer','real') ELSE 0 END"

def read_costs(+db: String, +actor: String, +explicit: String, +fa: String, +fr: String) -> IO(Unit):
  do IO<Unit>:
    numbers : Unit <- M.check(db,costs_valid(fa,fr),"--costs takes two numbers: the cost of accepting defective work and the cost of rejecting correct work.")
    +round : String <- selected_round(db,actor,explicit)
    show(db,round,costs_sql("CAST(" ++ C.q(fa) ++ " AS REAL)","CAST(" ++ C.q(fr) ++ " AS REAL)"))

def read(+db: String, +actor: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: do IO<Unit>:
      +round : String <- selected_round(db,actor,"")
      show(db,round,"")
    case "--costs" <> fa <> fr <> Nil{}: read_costs(db,actor,"",fa,fr)
    case explicit <> Nil{}: do IO<Unit>:
      +round : String <- selected_round(db,actor,explicit)
      show(db,round,"")
    case explicit <> "--costs" <> fa <> fr <> Nil{}: read_costs(db,actor,explicit,fa,fr)
    case other: IO.die(Unit,2,"Use review read [ROUND] [--costs FALSE_ACCEPT FALSE_REJECT].")

def execute(+db: String, +session: String, +verb: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: IO.write(help())
    case "--help" <> Nil{}: IO.write(help())
    case "-h" <> Nil{}: IO.write(help())
    case "start" <> player <> rest: do IO<Unit>:
      ready : Unit <- ensure(db)
      start(db,session,player,rest)
    case "verdict" <> choice <> probability <> evidence <> Nil{}: do IO<Unit>:
      ready : Unit <- ensure(db)
      verdict(db,session,choice,probability,evidence)
    case "read" <> rest: do IO<Unit>:
      ready : Unit <- ensure(db)
      read(db,session,rest)
    case other: IO.die(Unit,2,"Use review start PLAYER ROUTE..., review verdict accept|reject PROBABILITY EVIDENCE or review read [ROUND] [--costs FALSE_ACCEPT FALSE_REJECT]. Use review --help.")
