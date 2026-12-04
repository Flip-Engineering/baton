# Probabilities on claims, verification of claims, calibration of routes and the
# continuous sampling plan CSP-1 (Dodge 1943) for each Player's claims.
#
# A finding may carry the probability that its claim holds, or be recorded as
# unknown with the fact that would settle it. Another session executes the
# finding's evidence again and records whether the claim holds or fails. The
# first verification of a claim by a session other than its author is the
# claim's outcome; a verification by the author is recorded and marked as the
# author's own, and no score or plan state counts it.
#
# The plan state of a Player is the fold of step over the outcomes of the
# Player's claims recorded after the plan, in recorded order. claims-laws.bend
# proves the equations of step. When the Player records a claim under a plan,
# Baton selects the claim for verification with probability 1 in the
# every-claim state and with the plan's fraction in the sampling state, and
# records the draw. A claim that is selected and not yet verified is due; the
# inspection read lists it and nothing waits on it.
import Base
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx
import ../coordinator/commands.bend as C
import ./store.bend as Store
import ./knowledge.bend as Knowledge

# One verification outcome.
type Check is Data:
  Holds{}
  Fails{}

# The plan state. In Every, `held` claims in a row have held and `left` more must
# hold before sampling starts; `held` plus `left` is the clearance number I.
type Phase is Data:
  Every{held: Nat, left: Nat}
  Sampling{}

def start(clearance: Nat) -> Phase:
  Every{0n,clearance}

# A claim that holds in the every-claim state raises the count; the hold that
# completes I enters sampling.
def raised(held: Nat, left: Nat) -> Phase:
  match left:
    case 0n: Sampling{}
    case 1n+rest:
      match rest:
        case 0n: Sampling{}
        case 1n+more: Every{1n+held,1n+more}

def held_in(phase: Phase) -> Phase:
  match phase:
    case Every{held,left}: raised(held,left)
    case Sampling{}: Sampling{}

# The transition of CSP-1 for one verification result.
def step(clearance: Nat, phase: Phase, check: Check) -> Phase:
  match check:
    case Holds{}: held_in(phase)
    case Fails{}: Every{0n,clearance}

# The outcomes come before the state so that each self-call shrinks the list.
def fold(+clearance: Nat, outcomes: List<Check>, phase: Phase) -> Phase:
  match outcomes:
    case Nil{}: phase
    case check <> rest: fold(clearance,rest,step(clearance,phase,check))

# The recorded outcomes arrive as one letter each: h holds, f fails.
def check_of(c: Char) -> Check:
  Bool.pick(Check,U32.is_eq(Char.to_u32(c),104),Holds{},Fails{})

def checks(text: String) -> List<Check>:
  match text:
    case SNil{}: Nil{}
    case SCon{head,rest}: Con{check_of(head),checks(rest)}

def nat_digits(text: String, acc: Nat) -> Nat:
  match text:
    case SNil{}: acc
    case SCon{head,rest}: nat_digits(rest,Nat.add(U32.to_nat(U32.sub(Char.to_u32(head),48)),Nat.mul(acc,10n)))

def nat_of(text: String) -> Nat:
  nat_digits(text,0n)

def outcome_state(+clearance: String, results: String) -> Phase:
  fold(nat_of(clearance),checks(results),start(nat_of(clearance)))

def phase_json(phase: Phase, clearance: String, fraction: String) -> String:
  match phase:
    case Every{held,left}: "{\"phase\":\"every\",\"held\":" ++ Nat.show(held) ++ ",\"clearance\":" ++ clearance ++ "}"
    case Sampling{}: "{\"phase\":\"sampling\",\"fraction\":" ++ fraction ++ "}"

# Tables. A verification keeps the finding's author so a Player's history is one
# indexed read; seq orders verifications and plans.
def schema() -> String:
  "CREATE TABLE IF NOT EXISTS finding_probabilities (finding TEXT PRIMARY KEY NOT NULL, author TEXT NOT NULL, harness TEXT NOT NULL, model TEXT NOT NULL, probability REAL, settles TEXT, recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"
  ++ "CREATE TABLE IF NOT EXISTS finding_verifications (seq INTEGER PRIMARY KEY, finding TEXT NOT NULL, author TEXT NOT NULL, verifier TEXT NOT NULL, result TEXT NOT NULL, evidence TEXT NOT NULL, own INTEGER NOT NULL, recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"
  ++ "CREATE INDEX IF NOT EXISTS finding_verifications_author ON finding_verifications(author, seq);"
  ++ "CREATE INDEX IF NOT EXISTS finding_verifications_finding ON finding_verifications(finding, own, seq);"
  ++ "CREATE TABLE IF NOT EXISTS inspection_plans (seq INTEGER PRIMARY KEY, player TEXT NOT NULL, clearance INTEGER NOT NULL, fraction REAL NOT NULL, stated_by TEXT NOT NULL, after_verification INTEGER NOT NULL, recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"
  ++ "CREATE TABLE IF NOT EXISTS inspection_draws (finding TEXT PRIMARY KEY NOT NULL, player TEXT NOT NULL, plan INTEGER NOT NULL, after_verification INTEGER NOT NULL, phase TEXT NOT NULL, held INTEGER, probability REAL NOT NULL, draw REAL NOT NULL, selected INTEGER NOT NULL, recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));"

def ensure(+db: String) -> IO(Unit):
  do IO<Unit>:
    made : String <- IO.try(String,DB.Sql.query(db,Knowledge.knowledge_schema() ++ schema()))
    IO.pure(Unit,Unit{})

def bool(+expr: String) -> String:
  "json(CASE WHEN " ++ expr ++ " THEN 'true' ELSE 'false' END)"

# A decimal number written with digits and at most one point.
def decimal(+text: String) -> String:
  "(" ++ text ++ " GLOB '[0-9]*' AND " ++ text ++ " NOT GLOB '*[^0-9.]*' AND " ++ text ++ " NOT GLOB '*.*.*' AND " ++ text ++ " NOT GLOB '*.')"

def probability_valid(+text: String) -> String:
  "(" ++ decimal(text) ++ " AND CAST(" ++ text ++ " AS REAL)<=1)"

def fraction_valid(+text: String) -> String:
  "(" ++ decimal(text) ++ " AND CAST(" ++ text ++ " AS REAL)>0 AND CAST(" ++ text ++ " AS REAL)<=1)"

def clearance_valid(+text: String) -> String:
  "(" ++ text ++ " GLOB '[1-9]*' AND " ++ text ++ " NOT GLOB '*[^0-9]*')"

# The Player's latest plan, the last verification recorded, and the outcomes
# that enter the plan's fold: the first verification of each of the Player's
# claims by another session, recorded after the plan and up to that last one.
def plan_ctes(+player: String) -> String:
  "plan AS (SELECT seq,clearance,fraction,stated_by,after_verification,recorded_at FROM inspection_plans WHERE player=" ++ player ++ " ORDER BY seq DESC LIMIT 1), "
  ++ "through AS (SELECT coalesce(max(seq),0) AS seq FROM finding_verifications), "
  ++ "firsts AS (SELECT finding,min(seq) AS seq FROM finding_verifications WHERE author=" ++ player ++ " AND own=0 GROUP BY finding), "
  ++ "counted AS (SELECT f.seq AS seq,CASE v.result WHEN 'holds' THEN 'h' ELSE 'f' END AS r FROM firsts f JOIN finding_verifications v ON v.seq=f.seq WHERE f.seq>(SELECT after_verification FROM plan) AND f.seq<=(SELECT seq FROM through))"

# One line: probability valid, plan sequence (0 without a plan), clearance,
# fraction, last verification sequence and the outcomes in order.
def context_sql(+player: String, +probability: String) -> String:
  "WITH " ++ plan_ctes(C.q(player)) ++ " SELECT CAST(" ++ probability_valid(C.q(probability)) ++ " AS TEXT)||char(9)||coalesce((SELECT seq FROM plan),0)||char(9)||coalesce((SELECT clearance FROM plan),0)||char(9)||coalesce((SELECT CAST(fraction AS TEXT) FROM plan),'')||char(9)||(SELECT seq FROM through)||char(9)||coalesce((SELECT group_concat(r,'') OVER (ORDER BY seq ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) FROM counted LIMIT 1),'')||char(9)||'end';"

type Context is Data:
  Context{valid: String, plan: String, clearance: String, fraction: String, through: String, results: String}

def context_of(fields: List<String>) -> Context:
  match fields:
    case valid <> plan <> clearance <> fraction <> through <> results <> "end" <> Nil{}: Context{valid,plan,clearance,fraction,through,results}
    case other: Context{"0","0","0","","0",""}

def read_context(+db: String, player: String, probability: String) -> IO(Context):
  do IO<Context>:
    ensured : Unit <- ensure(db)
    text : String <- IO.try(String,DB.Sql.read(db,context_sql(player,probability)))
    IO.pure(Context,context_of(Tx.split_tabs(Tx.trim_nl(text))))

# The stored finding of this record, matched on every coordinate.
def recorded(+id: String, +author: String, +claim: String, +evidence: String, +limits: String) -> String:
  "EXISTS(SELECT 1 FROM knowledge WHERE id=" ++ C.q(id) ++ " AND author=" ++ C.q(author) ++ " AND claim=" ++ C.q(claim) ++ " AND evidence=" ++ C.q(evidence) ++ " AND limits=" ++ C.q(limits) ++ ")"

# The phase, held count and selection probability of a draw.
def draw_values(phase: Phase, fraction: String) -> String:
  match phase:
    case Every{held,left}: "'every' AS phase," ++ Nat.show(held) ++ " AS held,1.0 AS p"
    case Sampling{}: "'sampling' AS phase,NULL AS held,CAST(" ++ C.q(fraction) ++ " AS REAL) AS p"

# The draw is uniform on [0, 1) with 53 random bits; the claim is selected when
# the draw is below the selection probability.
def draw_statement(+id: String, +author: String, +guard: String, context: Context) -> String:
  match context:
    case Context{valid,+plan,+clearance,+fraction,through,results}:
      Bool.pick(String,String.eq(plan,"0"),"",
        "INSERT INTO inspection_draws(finding,player,plan,after_verification,phase,held,probability,draw,selected) SELECT " ++ C.q(id) ++ "," ++ C.q(author) ++ "," ++ plan ++ "," ++ through ++ ",phase,held,p,d,d<p FROM (SELECT " ++ draw_values(outcome_state(clearance,results),fraction) ++ ",(random()&9007199254740991)/9007199254740992.0 AS d) WHERE " ++ guard ++ " ON CONFLICT(finding) DO NOTHING;")

def probability_value(+probability: String) -> String:
  Bool.pick(String,String.is_empty(probability),"NULL","CAST(" ++ C.q(probability) ++ " AS REAL)")

def settles_value(+unknown: String) -> String:
  Bool.pick(String,String.is_empty(unknown),"NULL",C.q(unknown))

# The stated probability or unknown, with the author's route when recorded.
def probability_statement(+id: String, +author: String, +guard: String, probability: String, unknown: String) -> String:
  "INSERT INTO finding_probabilities(finding,author,harness,model,probability,settles) SELECT " ++ C.q(id) ++ "," ++ C.q(author) ++ ",coalesce((SELECT harness FROM sessions WHERE id=" ++ C.q(author) ++ "),''),coalesce((SELECT coalesce(nullif(model,''),observed_model) FROM sessions WHERE id=" ++ C.q(author) ++ "),'')," ++ probability_value(probability) ++ "," ++ settles_value(unknown) ++ " WHERE " ++ guard ++ " ON CONFLICT(finding) DO NOTHING;"

def probability_patch(+id: String) -> String:
  "coalesce((SELECT json_object('probability',probability,'unknown',settles) FROM finding_probabilities WHERE finding=" ++ C.q(id) ++ "),json('{}'))"

# Records without a stated probability: the record and, under a plan, its draw.
def record_plain(+db: String, +id: String, +author: String, +claim: String, +evidence: String, +limits: String) -> IO(Unit):
  do IO<Unit>:
    context : Context <- read_context(db,author,"")
    Knowledge.record_with(db,id,Knowledge.record_statements_with(id,author,claim,evidence,limits,draw_statement(id,author,recorded(id,author,claim,evidence,limits),context),""))

def record_typed(+db: String, +id: String, +author: String, kind: String, +claim: String, +evidence: String, +limits: String) -> IO(Unit):
  do IO<Unit>:
    context : Context <- read_context(db,author,"")
    Knowledge.record_with(db,id,Knowledge.typed_record_statements_with(id,author,kind,claim,evidence,limits,"1",draw_statement(id,author,recorded(id,author,claim,evidence,limits),context),""))

def record_linked(+db: String, +id: String, +author: String, kind: String, +claim: String, +evidence: String, +limits: String, links: String) -> IO(Unit):
  do IO<Unit>:
    context : Context <- read_context(db,author,"")
    Knowledge.record_with(db,id,Knowledge.linked_record_statements_with(id,author,kind,claim,evidence,limits,links,draw_statement(id,author,recorded(id,author,claim,evidence,limits),context),""))

def claim_cause(+probability: String, +unknown: String, valid: String) -> String:
  Bool.pick(String,Bool.and(String.is_empty(probability),String.is_empty(unknown)),"Supply --probability P with P from 0 to 1, or --unknown with the fact that would settle the claim.",
    Bool.pick(String,Bool.not(Bool.or(String.is_empty(probability),String.is_empty(unknown))),"Supply one of --probability or --unknown.",
      Bool.pick(String,Bool.and(Bool.not(String.is_empty(probability)),Bool.not(String.eq(valid,"1"))),"The probability is a decimal number from 0 to 1, such as 0.8.","")))

def context_valid(context: Context) -> String:
  match context:
    case Context{valid,plan,clearance,fraction,through,results}: valid

def claim_statements(+id: String, +author: String, +kind: String, +claim: String, +evidence: String, +limits: String, +links: String, +probability: String, +unknown: String, context: Context) -> String:
  +guard = recorded(id,author,claim,evidence,limits)
  +extra = probability_statement(id,author,guard,probability,unknown) ++ draw_statement(id,author,guard,context)
  Bool.pick(String,String.is_empty(links),
    Knowledge.typed_record_statements_with(id,author,kind,claim,evidence,limits,"1",extra,probability_patch(id)),
    Knowledge.linked_record_statements_with(id,author,kind,claim,evidence,limits,links,extra,probability_patch(id)))

def record_checked(+db: String, +id: String, +statements: String, +cause: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(cause),Knowledge.record_with(db,id,statements),IO.die(Unit,2,cause))

# A record with a stated probability or an unknown. LINKS is empty for a typed
# record and the JSON links of a linked record.
def record_claim(+db: String, +id: String, +author: String, +kind: String, +claim: String, +evidence: String, +limits: String, +links: String, +probability: String, +unknown: String) -> IO(Unit):
  do IO<Unit>:
    +context : Context <- read_context(db,author,probability)
    record_checked(db,id,claim_statements(id,author,kind,claim,evidence,limits,links,probability,unknown,context),claim_cause(probability,unknown,context_valid(context)))

# Verification.

# The first verification of a claim by a session other than its author.
def counts(+v: String) -> String:
  "(" ++ v ++ ".own=0 AND NOT EXISTS(SELECT 1 FROM finding_verifications w WHERE w.finding=" ++ v ++ ".finding AND w.own=0 AND w.seq<" ++ v ++ ".seq))"

def verification_statements(+finding: String, +verifier: String, +result: String, +evidence: String) -> String:
  "INSERT INTO finding_verifications(finding,author,verifier,result,evidence,own) SELECT k.id,k.author," ++ C.q(verifier) ++ "," ++ C.q(result) ++ "," ++ C.q(evidence) ++ ",k.author=" ++ C.q(verifier) ++ " FROM knowledge k WHERE k.id=" ++ C.q(finding) ++ " AND EXISTS(SELECT 1 FROM sessions WHERE id=" ++ C.q(verifier) ++ ");"
  ++ "SELECT json_object('sequence',v.seq,'finding',v.finding,'author',v.author,'verifier',v.verifier,'result',v.result,'evidence',v.evidence,'own'," ++ bool("v.own") ++ ",'counts'," ++ bool(counts("v")) ++ ",'recordedAt',v.recorded_at) FROM finding_verifications v WHERE changes()=1 AND v.seq=(SELECT max(seq) FROM finding_verifications);"
  ++ "SELECT json_object('error','finding-missing','finding'," ++ C.q(finding) ++ ",'condition','No finding with this ID is recorded.','next','Read knowledge and select a recorded finding.') WHERE NOT EXISTS(SELECT 1 FROM knowledge WHERE id=" ++ C.q(finding) ++ ");"
  ++ "SELECT json_object('error','verifier-missing','verifier'," ++ C.q(verifier) ++ ",'condition','The verifying session is not registered.') WHERE NOT EXISTS(SELECT 1 FROM sessions WHERE id=" ++ C.q(verifier) ++ ");"

def answer(+saved: String) -> IO(Unit):
  Bool.pick(IO(Unit),Tx.starts_with(saved,"{\"error\""),IO.die(Unit,2,Tx.trim_nl(saved)),
    Bool.pick(IO(Unit),String.is_empty(Tx.trim_nl(saved)),IO.die(Unit,1,"No row was written."),IO.write(saved)))

def write_verification(+db: String, statements: String) -> IO(Unit):
  do IO<Unit>:
    saved : String <- IO.try(String,Store.transact_sql(db,Knowledge.commit_sql(schema() ++ statements)))
    answer(saved)

def verify_record(+db: String, +session: String, +finding: String, +result: String, +evidence: String) -> IO(Unit):
  Bool.pick(IO(Unit),Bool.or(String.eq(result,"holds"),String.eq(result,"fails")),
    write_verification(db,verification_statements(finding,session,result,evidence)),
    IO.die(Unit,2,"The result is holds or fails."))

# Calibration of each author route over its verified claims. An unknown is scored
# as probability 0.5 and counted separately; the groups are the distinct stated
# probabilities.
def calibration_sql() -> String:
  "WITH firsts AS (SELECT finding,min(seq) AS seq FROM finding_verifications WHERE own=0 GROUP BY finding), "
  ++ "outcome AS (SELECT f.finding,v.result='holds' AS held FROM firsts f JOIN finding_verifications v ON v.seq=f.seq), "
  ++ "scored AS (SELECT p.harness,p.model,p.probability,o.held,(coalesce(p.probability,0.5)-o.held)*(coalesce(p.probability,0.5)-o.held) AS sq FROM finding_probabilities p JOIN outcome o ON o.finding=p.finding), "
  ++ "routes AS (SELECT DISTINCT harness,model FROM finding_probabilities) "
  ++ "SELECT json_object('routes',coalesce((SELECT json_group_array(json(item)) FROM (SELECT json_object('harness',rt.harness,'model',rt.model,"
  ++ "'claims',(SELECT count(*) FROM finding_probabilities p WHERE p.harness=rt.harness AND p.model=rt.model),"
  ++ "'verified',(SELECT count(*) FROM scored s WHERE s.harness=rt.harness AND s.model=rt.model),"
  ++ "'unknown',(SELECT count(*) FROM scored s WHERE s.harness=rt.harness AND s.model=rt.model AND s.probability IS NULL),"
  ++ "'brier',(SELECT avg(sq) FROM scored s WHERE s.harness=rt.harness AND s.model=rt.model),"
  ++ "'groups',(SELECT coalesce(json_group_array(json_object('probability',probability,'claims',n,'held',h,'share',h*1.0/n)),json('[]')) FROM (SELECT probability,count(*) AS n,sum(held) AS h FROM scored s WHERE s.harness=rt.harness AND s.model=rt.model AND s.probability IS NOT NULL GROUP BY probability ORDER BY probability)),"
  ++ "'unknownGroup',(SELECT json_object('claims',count(*),'held',coalesce(sum(held),0),'share',avg(held)) FROM scored s WHERE s.harness=rt.harness AND s.model=rt.model AND s.probability IS NULL),"
  ++ "'authorVerifiedOnly',(SELECT count(*) FROM finding_probabilities p WHERE p.harness=rt.harness AND p.model=rt.model AND EXISTS(SELECT 1 FROM finding_verifications v WHERE v.finding=p.finding AND v.own=1) AND NOT EXISTS(SELECT 1 FROM finding_verifications v WHERE v.finding=p.finding AND v.own=0))"
  ++ ") AS item FROM routes rt ORDER BY rt.harness,rt.model)),json('[]'))) AS calibration;"

def calibration(+db: String) -> IO(Unit):
  do IO<Unit>:
    ensured : Unit <- ensure(db)
    saved : String <- IO.try(String,DB.Sql.read(db,calibration_sql()))
    IO.write(saved)

def verify(+db: String, +session: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: calibration(db)
    case finding <> result <> evidence: verify_record(db,session,finding,result,Tx.join(" ",evidence))
    case other: IO.die(Unit,2,"Use verify FINDING holds|fails [EVIDENCE] to record a verification, or verify to read the calibration of each route.")

# Inspection.

# The average outgoing quality limit of CSP-1 under Dodge's assumptions (a
# constant incoming defect rate p, q = 1 - p, found defects corrected):
# AOQ(p) = p (1 - f) q^i / (f + (1 - f) q^i), maximized over p. At the maximum,
# x = q satisfies f i (1 - x) = f x + (1 - f) x^(i+1), whose left side minus right
# side falls strictly on (0, 1), and AOQL = (1 - f) x^(i+1) / (f i). The root is
# found by bisection until the midpoint equals an end; each step forms x^(i+1)
# by i + 1 multiplications. Lieberman's limit without a constant defect rate is
# (1/f - 1) / (i + 1/f).
def limits_ctes() -> String:
  "params AS (SELECT clearance AS i,fraction AS f FROM plan), "
  ++ "bisect(n,lo,hi,k,v) AS (SELECT 0,0.0,1.0,0,1.0 UNION ALL SELECT n+1,"
  ++ "CASE WHEN k<i+1 THEN lo WHEN f*i*(1.0-(lo+hi)/2.0)-f*((lo+hi)/2.0)-(1.0-f)*v>0 THEN (lo+hi)/2.0 ELSE lo END,"
  ++ "CASE WHEN k<i+1 THEN hi WHEN f*i*(1.0-(lo+hi)/2.0)-f*((lo+hi)/2.0)-(1.0-f)*v>0 THEN hi ELSE (lo+hi)/2.0 END,"
  ++ "CASE WHEN k<i+1 THEN k+1 ELSE 0 END,"
  ++ "CASE WHEN k<i+1 THEN v*((lo+hi)/2.0) ELSE 1.0 END "
  ++ "FROM bisect,params WHERE NOT (k=i+1 AND ((lo+hi)/2.0<=lo OR (lo+hi)/2.0>=hi)))"

# The read wraps this object in json(): the ORDER BY of the last bisection row
# returns it as text.
def limits_json() -> String:
  "(SELECT json_object('dodge',json_object('averageOutgoingQualityLimit',(1.0-f)*v/(f*i),'incomingDefectRateAtLimit',1.0-(lo+hi)/2.0),'lieberman',json_object('averageOutgoingQualityLimit',(1.0/f-1.0)/(i+1.0/f))) FROM bisect,params ORDER BY n DESC LIMIT 1)"

def report_sql(+player: String, +phase_text: String) -> String:
  +p = C.q(player)
  "WITH RECURSIVE " ++ plan_ctes(p) ++ ", " ++ limits_ctes() ++ " "
  ++ "SELECT CASE WHEN EXISTS(SELECT 1 FROM sessions WHERE id=" ++ p ++ ") THEN json_object('player'," ++ p ++ ","
  ++ "'plan',json((SELECT json_object('sequence',seq,'clearance',clearance,'fraction',fraction,'statedBy',stated_by,'recordedAt',recorded_at) FROM plan)),"
  ++ "'state',json(" ++ C.q(phase_text) ++ "),"
  ++ "'claims',(SELECT count(*) FROM knowledge WHERE author=" ++ p ++ "),"
  ++ "'verifiedClaims',(SELECT count(*) FROM firsts),"
  ++ "'history',(SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_object('sequence',v.seq,'finding',v.finding,'verifier',v.verifier,'result',v.result,'evidence',v.evidence,'own'," ++ bool("v.own") ++ ",'counts'," ++ bool(counts("v")) ++ ",'folded'," ++ bool("EXISTS(SELECT 1 FROM counted c WHERE c.seq=v.seq)") ++ ",'recordedAt',v.recorded_at) AS item FROM finding_verifications v WHERE v.author=" ++ p ++ " AND v.seq<=(SELECT seq FROM through) ORDER BY v.seq)),"
  ++ "'due',(SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_object('finding',d.finding,'phase',d.phase,'selectionProbability',d.probability,'draw',d.draw,'recordedAt',d.recorded_at) AS item FROM inspection_draws d WHERE d.player=" ++ p ++ " AND d.selected=1 AND NOT EXISTS(SELECT 1 FROM finding_verifications v WHERE v.finding=d.finding AND v.own=0) ORDER BY d.rowid)),"
  ++ "'draws',(SELECT coalesce(json_group_array(json(item)),json('[]')) FROM (SELECT json_object('finding',d.finding,'plan',d.plan,'phase',d.phase,'held',d.held,'selectionProbability',d.probability,'draw',d.draw,'selected'," ++ bool("d.selected=1") ++ ",'recordedAt',d.recorded_at) AS item FROM inspection_draws d WHERE d.player=" ++ p ++ " ORDER BY d.rowid)),"
  ++ "'limits',json(" ++ limits_json() ++ ")) "
  ++ "ELSE json_object('error','player-missing','player'," ++ p ++ ",'condition','No session with this ID is registered.') END;"

def state_text(context: Context) -> String:
  match context:
    case Context{valid,plan,+clearance,+fraction,through,results}:
      Bool.pick(String,String.eq(plan,"0"),"null",phase_json(outcome_state(clearance,results),clearance,fraction))

def report_text(+db: String, +player: String) -> IO(String):
  do IO<String>:
    context : Context <- read_context(db,player,"")
    saved : String <- IO.try(String,DB.Sql.read(db,report_sql(player,state_text(context))))
    IO.pure(String,Tx.trim_nl(saved))

def report(+db: String, +player: String) -> IO(Unit):
  do IO<Unit>:
    +text : String <- report_text(db,player)
    Bool.pick(IO(Unit),Tx.starts_with(text,"{\"error\""),IO.die(Unit,2,text),IO.write(text ++ "\n"))

def reports(+db: String, players: List<String>) -> IO(String):
  match players:
    case Nil{}: IO.pure(String,"")
    case player <> rest: do IO<String>:
      +one : String <- report_text(db,player)
      +more : String <- reports(db,rest)
      IO.pure(String,Bool.pick(String,String.is_empty(more),one,one ++ "," ++ more))

# Every Player with a stated plan.
def report_all(+db: String) -> IO(Unit):
  do IO<Unit>:
    ensured : Unit <- ensure(db)
    found : String <- IO.try(String,DB.Sql.read(db,"SELECT DISTINCT player FROM inspection_plans ORDER BY player;"))
    text : String <- reports(db,Tx.split_lines(Tx.trim_nl(found)))
    IO.write("{\"players\":[" ++ text ++ "]}\n")

def plan_check_sql(+player: String, +clearance: String, +fraction: String) -> String:
  "SELECT CAST(" ++ clearance_valid(C.q(clearance)) ++ " AS TEXT)||char(9)||CAST(" ++ fraction_valid(C.q(fraction)) ++ " AS TEXT)||char(9)||CAST(EXISTS(SELECT 1 FROM sessions WHERE id=" ++ C.q(player) ++ ") AS TEXT)||char(9)||'end';"

def plan_cause(fields: List<String>) -> String:
  match fields:
    case +clearance <> +fraction <> player <> "end" <> Nil{}:
      Bool.pick(String,Bool.not(String.eq(clearance,"1")),"The clearance number I is a whole number of at least 1.",
        Bool.pick(String,Bool.not(String.eq(fraction,"1")),"The sampling fraction F is a decimal number above 0 and at most 1, such as 0.25.",
          Bool.pick(String,Bool.not(String.eq(player,"1")),"No session with this ID is registered.","")))
    case other: "The plan could not be checked."

def plan_statement(+player: String, +clearance: String, +fraction: String, +session: String) -> String:
  "INSERT INTO inspection_plans(player,clearance,fraction,stated_by,after_verification) VALUES(" ++ C.q(player) ++ ",CAST(" ++ C.q(clearance) ++ " AS INTEGER),CAST(" ++ C.q(fraction) ++ " AS REAL)," ++ C.q(session) ++ ",(SELECT coalesce(max(seq),0) FROM finding_verifications));"

def state_plan(+db: String, +player: String, +cause: String, +statements: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(cause),
    (do IO<Unit>:
      saved : String <- IO.try(String,Store.transact_sql(db,Knowledge.commit_sql(schema() ++ statements)))
      report(db,player)),
    IO.die(Unit,2,cause))

# A stated plan starts in the every-claim state with count zero; the answer is
# the Player's inspection read.
def plan_record(+db: String, +session: String, +player: String, +clearance: String, +fraction: String) -> IO(Unit):
  do IO<Unit>:
    ensured : Unit <- ensure(db)
    checked : String <- IO.try(String,DB.Sql.read(db,plan_check_sql(player,clearance,fraction)))
    state_plan(db,player,plan_cause(Tx.split_tabs(Tx.trim_nl(checked))),plan_statement(player,clearance,fraction,session))

def inspection(+db: String, +session: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: report_all(db)
    case player <> Nil{}: do IO<Unit>:
      ensured : Unit <- ensure(db)
      report(db,player)
    case player <> clearance <> fraction <> Nil{}: plan_record(db,session,player,clearance,fraction)
    case other: IO.die(Unit,2,"Use inspection PLAYER I F to state a plan, inspection PLAYER to read one Player, or inspection to read every Player with a plan.")

def execute(db: String, session: String, +verb: String, args: List<String>) -> IO(Unit):
  match verb:
    case "verify": verify(db,session,args)
    case "inspection": inspection(db,session,args)
    case _: IO.die(Unit,2,"Unknown action " ++ verb ++ ".")
