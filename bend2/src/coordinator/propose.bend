import Base
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx
import ../coordinator/commands.bend as C
import ./store.bend as Store
import ./structure.bend as Structure
import ./measure.bend as Measure
import ./claims.bend as Claims
import ./review.bend as Review

# The structure proposal. A Conductor gives a division of its repository (or
# takes the one the co-change clusters give) and a target rate of outgoing
# defects. The answer holds the cost of the division, the coupling of each pair
# of assignments, the routes with their record, the sampling plans that keep
# the outgoing defect rate at or below the target, and three predictions:
# accepted work per hour, a bound on the outgoing defect rate and provider
# usage. Baton stores the proposal; `propose score` reads the same quantities
# from the records made after it. The Conductor decides: nothing here assigns
# work, changes a route or refuses anything.
#
# Rules, each with the study behind it:
# - Coupling. Two assignments are tight when the co-change weight between them
#   is above the weight a random graph with the same degrees gives, w_ij >
#   2 W a_i a_j (the merge gain of Newman 2006 is positive); otherwise they are
#   loose. Thompson (1967): reciprocal interdependence takes mutual adjustment.
#   In 24 Orchestras tight coupling cut the text through the Conductor where
#   each Player held a part of the specification, and added messages where the
#   Players shared it.
# - Author route. The route with the lowest share of failed claims among its
#   verified claims. No route is named without a verified claim.
# - Reviewer routes. Every recorded route whose model differs from the author
#   route's: a second review by the author's model adds little, a different
#   model finds more.
# - Sampling plan. CSP-1 (Dodge 1943) at the sampling fractions of Dodge's
#   table. For each fraction the clearance number is the smallest whose average
#   outgoing quality limit is at or below the target. The proposed plan is the
#   one with the lowest expected share of verified claims at the author route's
#   observed failure share, f / (f + (1 - f) q^i). No plan is proposed without
#   an observed share.
# - Throughput. Gunther's law fitted by `measure scalability`, at one session
#   for each assignment and one for the Conductor.
# - Usage. The rise of each provider window's used fraction per accepted
#   completion in the records, times the number of assignments.

def usage() -> String:
  "Use propose [--since REVISION] [--target RATE] (--clusters | NAME=PATH[,PATH...] ...) to record a proposal, propose score [ID] to compare a proposal with the records made after it, or propose to list your proposals."

def schema() -> String:
  "CREATE TABLE IF NOT EXISTS proposals (id TEXT PRIMARY KEY NOT NULL, owner TEXT NOT NULL, sessions INTEGER NOT NULL, target REAL, proposal TEXT NOT NULL CHECK(json_valid(proposal)), recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"
  ++ "CREATE INDEX IF NOT EXISTS proposals_owner ON proposals(owner, recorded_at);"

def ensure(+db: String) -> IO(Unit):
  do IO<Unit>:
    claims : Unit <- Claims.ensure(db)
    reviews : Unit <- Review.ensure(db)
    made : String <- IO.try(String,DB.Sql.query(db,schema()))
    IO.pure(Unit,Unit{})

# A target is a decimal number above 0 and below 1.
def target_valid_sql(+target: String) -> String:
  "SELECT CAST((" ++ Claims.decimal(C.q(target)) ++ " AND CAST(" ++ C.q(target) ++ " AS REAL)>0 AND CAST(" ++ C.q(target) ++ " AS REAL)<1) AS TEXT);"

def target_value(+target: String) -> String:
  Bool.pick(String,String.is_empty(target),"NULL","CAST(" ++ C.q(target) ++ " AS REAL)")

# Coupling of the division, in the in-memory matrix database. deg holds each
# assignment's share a of all edge ends among owned files; tie holds, for each
# pair with crossing weight, that weight and the weight 2 W a_i a_j expected by
# chance; grp holds the connected groups of the pairs above chance.
def coupling_sql() -> String:
  "CREATE TABLE ow(w REAL NOT NULL);"
  ++ "INSERT INTO ow(w) SELECT coalesce((SELECT sum(weight) FROM inw),0)+coalesce((SELECT sum(weight) FROM crw),0);"
  ++ "CREATE TABLE deg(ord INTEGER PRIMARY KEY, a REAL NOT NULL);"
  ++ "INSERT INTO deg(ord,a) SELECT p.ord, (2*coalesce((SELECT weight FROM inw WHERE inw.ord=p.ord),0)+coalesce((SELECT sum(weight) FROM crw WHERE crw.a=p.ord OR crw.b=p.ord),0))/(2*ow.w) FROM part p, ow WHERE ow.w>0;"
  ++ "CREATE TABLE tie(a INTEGER NOT NULL, b INTEGER NOT NULL, weight REAL NOT NULL, expected REAL NOT NULL, PRIMARY KEY(a,b));"
  ++ "INSERT INTO tie(a,b,weight,expected) SELECT r.a, r.b, r.weight, 2*ow.w*da.a*db.a FROM crw r JOIN deg da ON da.ord=r.a JOIN deg db ON db.ord=r.b, ow;"
  ++ "CREATE TABLE grp(ord INTEGER PRIMARY KEY, root INTEGER NOT NULL);"
  ++ "INSERT INTO grp(ord,root) WITH RECURSIVE e(a,b) AS (SELECT a, b FROM tie WHERE weight>expected UNION SELECT b, a FROM tie WHERE weight>expected), reach(ord,other) AS (SELECT ord, ord FROM part UNION SELECT r.ord, e.b FROM reach r JOIN e ON e.a=r.other) SELECT ord, min(other) FROM reach GROUP BY ord;"

def coupling_object() -> String:
  "json_object('pairs',json((SELECT json_group_array(json_object('a',pa.name,'b',pb.name,'weight',round(t.weight,6),'expectedByChance',round(t.expected,6),'coupling',CASE WHEN t.weight>t.expected THEN 'tight' ELSE 'loose' END)) FROM (SELECT a, b, weight, expected FROM tie ORDER BY a, b) t JOIN part pa ON pa.ord=t.a JOIN part pb ON pb.ord=t.b))"
  ++ ",'tight',json((SELECT json_group_array(json(members)) FROM (SELECT (SELECT json_group_array(name) FROM (SELECT p.name FROM grp m JOIN part p ON p.ord=m.ord WHERE m.root=g.root ORDER BY p.ord)) AS members FROM (SELECT root FROM grp GROUP BY root HAVING count(*)>1 ORDER BY root) g)))"
  ++ ",'loose',json((SELECT json_group_array(name) FROM (SELECT p.name FROM grp g JOIN part p ON p.ord=g.ord WHERE (SELECT count(*) FROM grp x WHERE x.root=g.root)=1 ORDER BY p.ord)))"
  ++ ",'review','sealed')"

# One row: the number of assignments, a tab, and the division with its coupling.
def division_sql(+repo: String, +since: String, clusters: Bool, names: List<&2,String>) -> String:
  Structure.matrix_sql()
  ++ Bool.pick(String,clusters,Structure.clusters_sql() ++ Structure.cluster_assignments_sql(),Structure.assignments_sql(names))
  ++ Structure.partition_tables_sql() ++ coupling_sql()
  ++ "SELECT (SELECT count(*) FROM part) || char(9) || json_object('partition'," ++ Structure.partition_object(repo,since) ++ ",'coupling'," ++ coupling_object() ++ ");"

# The record of each route (harness and model): native runs and their abnormal
# ends, accepted completions, the first verification of each claim by a session
# other than its author, and review verdicts.
def routes_ctes() -> String:
  Measure.times_cte() ++ ", " ++ Measure.runs_cte()
  ++ ", firsts AS (SELECT finding, min(seq) AS seq FROM finding_verifications WHERE own=0 GROUP BY finding)"
  ++ ", outcome AS (SELECT v.author, v.result<>'holds' AS failed FROM firsts f JOIN finding_verifications v ON v.seq=f.seq)"
  ++ ", route AS (SELECT DISTINCT s.harness, coalesce(s.model,'') AS model FROM sessions s WHERE coalesce(s.harness,'')<>'' AND (s.id IN (SELECT session FROM run) OR s.id IN (SELECT author FROM outcome)) UNION SELECT harness, model FROM review_reviewers)"
  ++ ", rh AS (SELECT rt.harness, rt.model"
  ++ ", (SELECT count(*) FROM run JOIN sessions s ON s.id=run.session WHERE s.harness=rt.harness AND coalesce(s.model,'')=rt.model) AS runs"
  ++ ", (SELECT coalesce(sum(run.status<>'exit 0'),0) FROM run JOIN sessions s ON s.id=run.session WHERE s.harness=rt.harness AND coalesce(s.model,'')=rt.model) AS abnormal"
  ++ ", (SELECT coalesce(sum(run.seconds),0) FROM run JOIN sessions s ON s.id=run.session WHERE s.harness=rt.harness AND coalesce(s.model,'')=rt.model) AS run_seconds"
  ++ ", (SELECT count(*) FROM conf JOIN sessions s ON s.id=conf.session WHERE s.harness=rt.harness AND coalesce(s.model,'')=rt.model) AS accepted"
  ++ ", (SELECT count(*) FROM outcome o JOIN sessions s ON s.id=o.author WHERE s.harness=rt.harness AND coalesce(s.model,'')=rt.model) AS verified"
  ++ ", (SELECT coalesce(sum(o.failed),0) FROM outcome o JOIN sessions s ON s.id=o.author WHERE s.harness=rt.harness AND coalesce(s.model,'')=rt.model) AS failed"
  ++ ", (SELECT count(*) FROM review_verdicts rv JOIN review_reviewers rr ON rr.session=rv.session WHERE rr.harness=rt.harness AND rr.model=rt.model) AS verdicts"
  ++ ", (SELECT coalesce(sum(rv.verdict='reject'),0) FROM review_verdicts rv JOIN review_reviewers rr ON rr.session=rv.session WHERE rr.harness=rt.harness AND rr.model=rt.model) AS rejects"
  ++ " FROM route rt)"
  ++ ", author AS (SELECT harness, model, verified, failed, failed*1.0/verified AS p FROM rh WHERE verified>0 ORDER BY failed*1.0/verified, verified DESC, harness, model LIMIT 1)"

def route_object(+row: String) -> String:
  "json_object('harness'," ++ row ++ ".harness,'model'," ++ row ++ ".model,'runs'," ++ row ++ ".runs,'abnormalEnds'," ++ row ++ ".abnormal,'runHours',round(" ++ row ++ ".run_seconds/3600.0,4),'accepted'," ++ row ++ ".accepted,'verifiedClaims'," ++ row ++ ".verified,'failedClaims'," ++ row ++ ".failed,'failedShare',CASE WHEN " ++ row ++ ".verified>0 THEN round(" ++ row ++ ".failed*1.0/" ++ row ++ ".verified,6) END,'reviewVerdicts'," ++ row ++ ".verdicts,'reviewRejects'," ++ row ++ ".rejects)"

def routes_object() -> String:
  "json_object('history',json((SELECT json_group_array(json(item)) FROM (SELECT " ++ route_object("rh") ++ " AS item FROM rh ORDER BY rh.harness, rh.model)))"
  ++ ",'author',(SELECT json_object('harness',harness,'model',model,'verifiedClaims',verified,'failedClaims',failed,'failedShare',round(p,6)) FROM author)"
  ++ ",'authorReason',CASE WHEN NOT EXISTS(SELECT 1 FROM author) THEN 'No claim of any route has a verification by another session, so no route is named.' END"
  ++ ",'reviewers',json((SELECT json_group_array(json(item)) FROM (SELECT " ++ route_object("rh") ++ " AS item FROM rh, author WHERE rh.model<>author.model ORDER BY rh.verdicts DESC, rh.harness, rh.model))))"

# The sampling fractions of Dodge's CSP-1 table.
def fractions() -> String:
  "(VALUES(1.0/2),(1.0/3),(1.0/4),(1.0/5),(1.0/7),(1.0/10),(1.0/15),(1.0/25),(1.0/50),(1.0/100),(1.0/200))"

# For each fraction f, the smallest clearance number i whose average outgoing
# quality limit is at or below the target t. The limit falls as i rises, and
# Lieberman's limit (1/f - 1)/(i + 1/f), which is never below it, is at or
# below t from i = (1/f - 1)/t - 1/f on, so the answer lies in (0, that i] and
# a bisection on i finds it. The limit at one i is (1 - f) x^(i+1) / (f i) at
# the root x of f i (1 - x) = f x + (1 - f) x^(i+1), found by bisection on
# (0, 1) until the midpoint equals an end. search holds (ilo, ihi] and the
# interval (lo, hi) for the root at mid; root repeats the last bisection at the
# clearance number found.
def plans_ctes(+target: String) -> String:
  "tg AS (SELECT " ++ target ++ " AS t)"
  ++ ", frac(f) AS " ++ fractions()
  ++ ", search(f,ilo,ihi,mid,lo,hi) AS (SELECT f, 0, b, b/2, 0.0, 1.0 FROM (SELECT f, max(1,CAST(ceil((1.0/f-1.0)/t-1.0/f) AS INTEGER)) AS b FROM frac, tg WHERE t IS NOT NULL)"
  ++ " UNION ALL SELECT f"
  ++ ", CASE WHEN (lo+hi)/2.0>lo AND (lo+hi)/2.0<hi THEN ilo WHEN (1.0-f)*pow(lo,mid+1)/(f*mid)<=t THEN ilo ELSE mid END"
  ++ ", CASE WHEN (lo+hi)/2.0>lo AND (lo+hi)/2.0<hi THEN ihi WHEN (1.0-f)*pow(lo,mid+1)/(f*mid)<=t THEN mid ELSE ihi END"
  ++ ", CASE WHEN (lo+hi)/2.0>lo AND (lo+hi)/2.0<hi THEN mid WHEN (1.0-f)*pow(lo,mid+1)/(f*mid)<=t THEN (ilo+mid)/2 ELSE (mid+ihi)/2 END"
  ++ ", CASE WHEN NOT ((lo+hi)/2.0>lo AND (lo+hi)/2.0<hi) THEN 0.0 WHEN f*mid*(1.0-(lo+hi)/2.0)-f*((lo+hi)/2.0)-(1.0-f)*pow((lo+hi)/2.0,mid+1)>0 THEN (lo+hi)/2.0 ELSE lo END"
  ++ ", CASE WHEN NOT ((lo+hi)/2.0>lo AND (lo+hi)/2.0<hi) THEN 1.0 WHEN f*mid*(1.0-(lo+hi)/2.0)-f*((lo+hi)/2.0)-(1.0-f)*pow((lo+hi)/2.0,mid+1)>0 THEN hi ELSE (lo+hi)/2.0 END"
  ++ " FROM search, tg WHERE ihi-ilo>1)"
  ++ ", found AS (SELECT f, ihi AS i FROM search WHERE ihi-ilo<=1)"
  ++ ", root(f,i,lo,hi) AS (SELECT f, i, 0.0, 1.0 FROM found UNION ALL SELECT f, i"
  ++ ", CASE WHEN f*i*(1.0-(lo+hi)/2.0)-f*((lo+hi)/2.0)-(1.0-f)*pow((lo+hi)/2.0,i+1)>0 THEN (lo+hi)/2.0 ELSE lo END"
  ++ ", CASE WHEN f*i*(1.0-(lo+hi)/2.0)-f*((lo+hi)/2.0)-(1.0-f)*pow((lo+hi)/2.0,i+1)>0 THEN hi ELSE (lo+hi)/2.0 END"
  ++ " FROM root WHERE (lo+hi)/2.0>lo AND (lo+hi)/2.0<hi)"
  ++ ", plan AS (SELECT r.f, r.i, (1.0-r.f)*pow(r.lo,r.i+1)/(r.f*r.i) AS dodge, (1.0/r.f-1.0)/(r.i+1.0/r.f) AS lieberman"
  ++ ", (SELECT a.p FROM author a) AS p FROM root r WHERE NOT ((r.lo+r.hi)/2.0>r.lo AND (r.lo+r.hi)/2.0<r.hi))"
  ++ ", share AS (SELECT f, i, dodge, lieberman, p, CASE WHEN p IS NOT NULL THEN f/(f+(1.0-f)*pow(1.0-p,i)) END AS verified FROM plan)"
  ++ ", chosen AS (SELECT f, i, dodge, lieberman, verified FROM share WHERE verified IS NOT NULL ORDER BY verified, f DESC LIMIT 1)"

def plan_object(+row: String) -> String:
  "json_object('fraction',round(" ++ row ++ ".f,6),'clearance'," ++ row ++ ".i,'dodgeLimit',round(" ++ row ++ ".dodge,6),'liebermanLimit',round(" ++ row ++ ".lieberman,6),'expectedVerifiedShare',round(" ++ row ++ ".verified,6))"

def verification_object() -> String:
  "json_object('target',(SELECT t FROM tg),'observedFailedShare',(SELECT round(p,6) FROM author)"
  ++ ",'plans',json((SELECT json_group_array(json(item)) FROM (SELECT " ++ plan_object("share") ++ " AS item FROM share ORDER BY share.f DESC)))"
  ++ ",'plan',(SELECT " ++ plan_object("chosen") ++ " FROM chosen)"
  ++ ",'planReason',CASE WHEN (SELECT t FROM tg) IS NULL THEN 'No target was given, so no plan is computed.' WHEN NOT EXISTS(SELECT 1 FROM chosen) THEN 'No claim has a verification by another session, so the expected share of verified claims is unknown and no plan is named.' END)"

# Provider usage: for each harness, account and window, the rise of the used
# fraction inside each reset period, summed, and the completions accepted from
# sessions of that harness between the first and last usage record.
def usage_ctes() -> String:
  "up AS (SELECT harness, account, window, resets_at, min(used_fraction) AS low, max(used_fraction) AS high, min(recorded_at) AS t0, max(recorded_at) AS t1 FROM usage_windows WHERE used_fraction IS NOT NULL GROUP BY harness, account, window, resets_at)"
  ++ ", ur AS (SELECT harness, account, window, sum(high-low) AS rise, min(t0)/1000.0 AS t0, max(t1)/1000.0 AS t1 FROM up GROUP BY harness, account, window)"
  ++ ", uu AS (SELECT ur.*, (SELECT count(*) FROM conf JOIN sessions s ON s.id=conf.session WHERE s.harness=ur.harness AND conf.t-2440587.5*86400.0>=ur.t0 AND conf.t-2440587.5*86400.0<=ur.t1) AS accepted FROM ur)"

def usage_object(+assignments: String) -> String:
  "json((SELECT json_group_array(json_object('harness',harness,'account',account,'window',window,'riseRecorded',round(rise,6),'acceptedRecorded',accepted,'risePerAccepted',CASE WHEN accepted>0 THEN round(rise/accepted,6) END,'predictedRise',CASE WHEN accepted>0 THEN round(rise/accepted*" ++ assignments ++ ",6) END)) FROM (SELECT harness, account, window, rise, accepted FROM uu ORDER BY harness, account, window)))"

# The predictions. fit is the scalability answer of `measure scalability`; the
# throughput at n sessions is lambda n / (1 + alpha (n-1) + beta n (n-1)).
def predictions_object(+assignments: String, +fit: String) -> String:
  "json_object('sessions'," ++ assignments ++ "+1"
  ++ ",'acceptedPerHour',(SELECT CASE WHEN json_extract(x.j,'$.identified') THEN round(json_extract(x.j,'$.lambdaPerHour')*(" ++ assignments ++ "+1)/(1.0+json_extract(x.j,'$.alpha')*" ++ assignments ++ "+json_extract(x.j,'$.beta')*(" ++ assignments ++ "+1)*" ++ assignments ++ "),4) END FROM (SELECT " ++ C.q(fit) ++ " AS j) x)"
  ++ ",'acceptedPerHourReason',(SELECT json_extract(" ++ C.q(fit) ++ ",'$.reason'))"
  ++ ",'scalability',json(" ++ C.q(fit) ++ ")"
  ++ ",'outgoingDefectBound',(SELECT json_object('dodge',round(dodge,6),'lieberman',round(lieberman,6)) FROM chosen)"
  ++ ",'usage'," ++ usage_object(assignments) ++ ")"

def history_sql(+assignments: String, +target: String, +fit: String) -> String:
  "WITH RECURSIVE " ++ routes_ctes() ++ ", " ++ plans_ctes(target) ++ ", " ++ usage_ctes()
  ++ " SELECT json_object('routes'," ++ routes_object() ++ ",'verification'," ++ verification_object() ++ ",'predictions'," ++ predictions_object(assignments,fit) ++ ");"

# The stored proposal and its answer.
def record_sql(+session: String, +assignments: String, +target: String, +division: String, +history: String) -> String:
  "BEGIN IMMEDIATE;" ++ schema()
  ++ "INSERT INTO proposals(id,owner,sessions,target,proposal) SELECT lower(hex(randomblob(8)))," ++ C.q(session) ++ "," ++ assignments ++ "+1," ++ target
  ++ ",json_object('partition',json_extract(src.d,'$.partition'),'coupling',json_extract(src.d,'$.coupling'),'routes',json_extract(src.h,'$.routes'),'verification',json_extract(src.h,'$.verification'),'predictions',json_extract(src.h,'$.predictions')) FROM (SELECT " ++ C.q(division) ++ " AS d, " ++ C.q(history) ++ " AS h) src;"
  ++ "SELECT json_object('id',id,'owner',owner,'recordedAt',recorded_at,'proposal',json(proposal)) FROM proposals WHERE rowid=last_insert_rowid();"
  ++ "COMMIT;"

def shown(+saved: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(Tx.trim_nl(saved)),IO.die(Unit,1,"The proposal read produced no answer."),IO.write(saved))

def record(+db: String, +session: String, +target: String, fields: List<String>) -> IO(Unit):
  match fields:
    case +assignments <> +division <> Nil{}: do IO<Unit>:
      +fit : String <- IO.try(String,DB.Sql.read(db,Measure.scalability_sql("3600")))
      +history : String <- IO.try(String,DB.Sql.read(db,history_sql(assignments,target_value(target),Tx.trim_nl(fit))))
      saved : String <- IO.try(String,Store.transact_sql(db,record_sql(session,assignments,target_value(target),division,Tx.trim_nl(history))))
      shown(saved)
    case other: IO.die(Unit,1,"The division read produced no answer.")

def make_checked(+db: String, +session: String, +since: String, +target: String, +clusters: Bool, +names: List<&2,String>) -> IO(Unit):
  do IO<Unit>:
    ensured : Unit <- ensure(db)
    +bad : String <- IO.try(String,DB.Sql.query(":memory:",Structure.malformed_sql(names)))
    +valid : String <- IO.try(String,DB.Sql.query(":memory:",target_valid_sql(target)))
    +repo : String <- Structure.repository(db,session)
    Bool.pick(IO(Unit),Bool.not(String.is_empty(bad)),
      IO.die(Unit,2,"Each assignment is NAME=PATH[,PATH...]; refused: " ++ Tx.trim_nl(bad)),
      Bool.pick(IO(Unit),Bool.and(Bool.not(String.is_empty(target)),Bool.not(String.eq(Tx.trim_nl(valid),"1"))),
        IO.die(Unit,2,"The target is a decimal number above 0 and below 1, such as 0.02."),
        (do IO<Unit>:
          division : String <- IO.try(String,Structure.matrix_result(db,repo,since,division_sql(repo,since,clusters,names)))
          record(db,session,target,Tx.split_tabs(Tx.trim_nl(division))))))

def make_run(+db: String, +session: String, +since: String, +target: String, +clusters: Bool, +names: List<&2,String>) -> IO(Unit):
  +empty = List.is_empty(&2,String,names)
  Bool.pick(IO(Unit),Bool.or(Bool.and(clusters,Bool.not(empty)),Bool.and(Bool.not(clusters),empty)),
    IO.die(Unit,2,"Give propose either --clusters or one or more NAME=PATH[,PATH...] assignments."),
    make_checked(db,session,since,target,clusters,names))

def make(args: List<String>, +db: String, +session: String, +since: String, +target: String, +clusters: Bool, +names: List<&2,String>) -> IO(Unit):
  match args:
    case Nil{}: make_run(db,session,since,target,clusters,List.reverse(&2,String,names))
    case "--since" <> +revision <> rest: make(rest,db,session,revision,target,clusters,names)
    case "--target" <> +rate <> rest: make(rest,db,session,since,rate,clusters,names)
    case "--clusters" <> rest: make(rest,db,session,since,target,True{},names)
    case +item <> rest: make(rest,db,session,since,target,clusters,Con{item,names})

# The caller's proposals, newest first.
def list_sql(+session: String) -> String:
  "SELECT json_object('proposals',json((SELECT json_group_array(json(item)) FROM (SELECT json_object('id',id,'recordedAt',recorded_at,'sessions',sessions,'target',target,'assignments',json_array_length(proposal,'$.partition.assignments'),'crossingShare',json_extract(proposal,'$.partition.crossingShare'),'predictions',json_extract(proposal,'$.predictions')) AS item FROM proposals WHERE owner=" ++ C.q(session) ++ " ORDER BY recorded_at DESC, rowid DESC))));"

def list(+db: String, +session: String) -> IO(Unit):
  do IO<Unit>:
    ensured : Unit <- ensure(db)
    saved : String <- IO.try(String,DB.Sql.read(db,list_sql(session)))
    shown(saved)

# The proposal scored: the named one, or the caller's latest.
def picked(+session: String, +id: String) -> String:
  Bool.pick(String,String.is_empty(id),
    "(SELECT id FROM proposals WHERE owner=" ++ C.q(session) ++ " ORDER BY recorded_at DESC, rowid DESC LIMIT 1)",
    C.q(id))

# The records made after the proposal by its owner and every session under it by
# recorded parent. Accepted work per hour runs from the proposal to the last
# message one of them sent or received. A claim's outcome is its first
# verification by another session; an escaped defect is a failed claim that its
# draw did not select for verification.
def score_sql(+session: String, +id: String) -> String:
  "WITH RECURSIVE " ++ Measure.times_cte() ++ ", " ++ Measure.runs_cte()
  ++ ", pr AS (SELECT id, owner, sessions, target, proposal, recorded_at, julianday(recorded_at)*86400.0 AS t FROM proposals WHERE id=" ++ picked(session,id) ++ ")"
  ++ ", member(id) AS (SELECT owner FROM pr UNION SELECT s.id FROM sessions s JOIN member ON s.parent=member.id)"
  ++ ", span AS (SELECT (SELECT max(m.t) FROM m WHERE m.t>=(SELECT t FROM pr) AND (m.sender IN (SELECT id FROM member) OR m.recipient IN (SELECT id FROM member))) AS t1)"
  ++ ", acc AS (SELECT count(*) AS n FROM conf WHERE conf.session IN (SELECT id FROM member) AND conf.t>=(SELECT t FROM pr))"
  ++ ", ran AS (SELECT count(DISTINCT session) AS n FROM run WHERE session IN (SELECT id FROM member) AND t1>=(SELECT t FROM pr))"
  ++ ", firsts AS (SELECT finding, min(seq) AS seq FROM finding_verifications WHERE own=0 GROUP BY finding)"
  ++ ", outcome AS (SELECT v.finding, v.result<>'holds' AS failed FROM firsts f JOIN finding_verifications v ON v.seq=f.seq WHERE v.author IN (SELECT id FROM member) AND julianday(v.recorded_at)*86400.0>=(SELECT t FROM pr))"
  ++ ", claims AS (SELECT count(*) AS n FROM knowledge k WHERE k.author IN (SELECT id FROM member))"
  ++ ", esc AS (SELECT count(*) AS verified, coalesce(sum(o.failed),0) AS failed FROM outcome o JOIN inspection_draws d ON d.finding=o.finding WHERE d.selected=0)"
  ++ ", up AS (SELECT harness, account, window, resets_at, min(used_fraction) AS low, max(used_fraction) AS high FROM usage_windows WHERE used_fraction IS NOT NULL AND recorded_at/1000.0>=(SELECT t FROM pr)-2440587.5*86400.0 GROUP BY harness, account, window, resets_at)"
  ++ ", ur AS (SELECT harness, account, window, sum(high-low) AS rise FROM up GROUP BY harness, account, window)"
  ++ " SELECT CASE WHEN EXISTS(SELECT 1 FROM pr) THEN json_object('id',(SELECT id FROM pr),'owner',(SELECT owner FROM pr),'recordedAt',(SELECT recorded_at FROM pr)"
  ++ ",'sessions',json_object('predicted',(SELECT sessions FROM pr),'ran',(SELECT n FROM ran))"
  ++ ",'acceptedPerHour',json_object('predicted',(SELECT json_extract(proposal,'$.predictions.acceptedPerHour') FROM pr),'accepted',(SELECT n FROM acc),'hours',(SELECT round((span.t1-pr.t)/3600.0,4) FROM span, pr),'actual',(SELECT CASE WHEN span.t1>pr.t THEN round(acc.n*3600.0/(span.t1-pr.t),4) END FROM span, pr, acc))"
  ++ ",'outgoingDefects',json_object('target',(SELECT target FROM pr),'predictedBound',(SELECT json_extract(proposal,'$.predictions.outgoingDefectBound') FROM pr),'claims',(SELECT n FROM claims),'verifiedClaims',(SELECT count(*) FROM outcome),'failedClaims',(SELECT coalesce(sum(failed),0) FROM outcome),'unselectedVerified',(SELECT verified FROM esc),'unselectedFailed',(SELECT failed FROM esc),'escapedShare',(SELECT CASE WHEN verified>0 THEN round(failed*1.0/verified,6) END FROM esc))"
  ++ ",'usage',json_object('predicted',(SELECT json_extract(proposal,'$.predictions.usage') FROM pr),'actual',json((SELECT json_group_array(json_object('harness',harness,'account',account,'window',window,'rise',round(rise,6))) FROM (SELECT harness, account, window, rise FROM ur ORDER BY harness, account, window)))))"
  ++ " ELSE json_object('error','proposal-missing','condition','No proposal with this ID is recorded, or the session has recorded none.','next','Run propose to list your proposals.') END;"

def scored(+saved: String) -> IO(Unit):
  Bool.pick(IO(Unit),Tx.starts_with(saved,"{\"error\""),IO.die(Unit,2,Tx.trim_nl(saved)),shown(saved))

def score(+db: String, +session: String, +id: String) -> IO(Unit):
  do IO<Unit>:
    ensured : Unit <- ensure(db)
    +saved : String <- IO.try(String,DB.Sql.read(db,score_sql(session,id)))
    scored(saved)

def execute(db: String, session: String, +verb: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: list(db,session)
    case "score" <> Nil{}: score(db,session,"")
    case "score" <> +id <> Nil{}: score(db,session,id)
    case "score" <> other: IO.die(Unit,2,usage())
    case rest: make(rest,db,session,"","",False{},Nil{})
