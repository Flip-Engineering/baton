import Base
import ./agy-usage.bend as Agy
import ./codex-rate-limits.bend as Codex
import ../coordinator/commands.bend as C
import ./usage-reads.bend as Usage
import ./usage-windows.bend as Windows
import ../git/text.bend as Tx
import ../host/sqlite.bend as DB

def utc_sql(+value: String) -> String:
  "strftime('%Y-%m-%dT%H:%M:%fZ',(" ++ value ++ ")/1000.0,'unixepoch')"

def codex_buckets_sql() -> String:
  " UNION ALL SELECT " ++ Codex.codex_window_name_sql("w.value->>'$.windowDurationMins'") ++ ",w.value->>'$.usedPercent',"
  ++ "CASE WHEN json_type(w.value,'$.resetsAt') IN ('integer','real') THEN (w.value->>'$.resetsAt')*1000 END,"
  ++ "CASE WHEN json_type(bucket.value,'$.rateLimitReachedType')='text' THEN 'true' ELSE 'null' END,"
  ++ "bucket.key,bucket.value->>'$.normalModelSlug'"
  ++ " FROM json_each(sample.wire,'$.result.rateLimitsByLimitId') bucket,"
  ++ " json_each(json_array(bucket.value->'$.primary',bucket.value->'$.secondary')) w"
  ++ " WHERE bucket.type='object' AND w.type='object'"
  ++ " AND bucket.key<>coalesce(sample.wire->>'$.result.rateLimits.limitId','codex')"
  ++ " AND bucket.key<>'' AND length(bucket.key)<=60 AND bucket.key NOT GLOB '*[^A-Za-z0-9_-]*'"

def percent_rows(+provider: String) -> String:
  "SELECT w.value->>'$.window' AS name,w.value->>'$.usedPercent' AS used,"
  ++ "CASE WHEN json_type(w.value,'$.resetsAt') IN ('integer','real') THEN w.value->>'$.resetsAt' END AS reset,"
  ++ "CASE WHEN json_type(w.value,'$.exhausted') IN ('true','false') THEN w.value->'$.exhausted' ELSE 'null' END AS exhausted,"
  ++ "NULL AS bucket,CASE WHEN instr(w.value->>'$.window',':')>0 THEN substr(w.value->>'$.window',instr(w.value->>'$.window',':')+1) END AS scope"
  ++ " FROM json_each(sample.d,'$.windows') w WHERE w.type='object'"
  ++ Bool.pick(String,String.eq(provider,"codex"),codex_buckets_sql(),"")

def percent_windows(+provider: String) -> String:
  "(SELECT json_group_array(json_patch(json_object('window',CASE WHEN bucket IS NULL AND instr(name,':')>0 THEN substr(name,1,instr(name,':')-1) ELSE name END,"
  ++ "'remaining',CASE WHEN typeof(used) IN ('integer','real') AND used>=0 THEN round(max(0,100-used),6) END,'unit','percent',"
  ++ "'resetsAt'," ++ utc_sql("reset") ++ ",'exhausted',json(exhausted)),"
  ++ "json_object('bucket',bucket,'scope',CASE WHEN scope NOT GLOB '*[^A-Za-z0-9._/:+-]*' THEN scope END,"
  ++ "'state',CASE WHEN reset>0 AND reset<=" ++ Windows.now_ms() ++ " THEN 'stale' END)))"
  ++ " FROM (" ++ percent_rows(provider) ++ ")"
  ++ " WHERE name<>'' AND length(name)<=120 AND name NOT GLOB '*[^A-Za-z0-9._/:+-]*')"

def balance_windows() -> String:
  "(SELECT json_group_array(json_object('window','balance','remaining',CAST(b.value->>'$.total_balance' AS TEXT),"
  ++ "'unit',b.value->>'$.currency','resetsAt',NULL)) FROM json_each(sample.wire,'$.balance_infos') b"
  ++ " WHERE b.type='object' AND b.value->>'$.currency' IN ('CNY','USD')"
  ++ " AND json_type(b.value,'$.total_balance') IN ('text','integer','real')"
  ++ " AND length(b.value->>'$.total_balance') BETWEEN 1 AND 32"
  ++ " AND CAST(b.value->>'$.total_balance' AS TEXT) NOT GLOB '*[^0-9.+-]*'"
  ++ " AND CAST(b.value->>'$.total_balance' AS TEXT) GLOB '*[0-9]*')"

def provider_windows(+provider: String) -> String:
  match provider:
    case "deepseek": balance_windows()
    case "antigravity": Agy.allowance_windows_sql("sample.wire",Windows.now_ms())
    case other: percent_windows(provider)

# Read failures can fall back to the last observation while the login may
# still be usable. The caller gets only the named fields in this projection.
def observation_sql_with_history(+provider: String, +account: String, +document: String, previous: Bool) -> String:
  "WITH wire(d) AS (VALUES(" ++ C.q(document) ++ ")),"
  ++ " input(d,valid) AS (SELECT CASE WHEN json_valid(d) THEN d ELSE '{}' END,json_valid(d) FROM wire),"
  ++ " checked(d,valid,bound) AS (SELECT d,valid,d->>'$.schema'=" ++ C.q(Usage.read_schema())
  ++ " AND d->>'$.provider'=" ++ C.q(provider) ++ " FROM input),"
  ++ " current(d,cause,funding,plan) AS (SELECT d,CASE WHEN NOT valid THEN 'helperUnavailable'"
  ++ " WHEN bound AND d->>'$.state'='unreadable' AND d->>'$.credential' IN ('missing','loginRequired') THEN 'loginRequired'"
  ++ " WHEN bound AND " ++ C.q(provider) ++ "='mistral' AND d->>'$.state'='unreadable'"
  ++ " AND d->>'$.cause' IN ('credentialSetupRequired','noSubscriptionAllowance') THEN d->>'$.cause'"
  ++ " ELSE 'providerReadUnavailable' END,"
  ++ " CASE WHEN bound AND " ++ C.q(provider) ++ " IN ('mistral','antigravity') AND d->>'$.funding' IN ('api','subscription') THEN d->>'$.funding' END,"
  ++ " CASE WHEN bound AND " ++ C.q(provider) ++ "='antigravity' AND d->>'$.state'='read' AND json_type(d,'$.plan')='text' THEN d->>'$.plan' END FROM checked),"
  ++ " live(d) AS (SELECT d FROM current WHERE " ++ Windows.readable_document_sql(provider) ++ "),"
  ++ " previous(d) AS (SELECT document FROM usage_reads WHERE provider=" ++ C.q(provider)
  ++ " AND account=" ++ C.q(account) ++ " AND state='read' AND NOT EXISTS(SELECT 1 FROM live)"
  ++ " AND (SELECT cause FROM current) NOT IN ('loginRequired','noSubscriptionAllowance')"
  ++ Bool.pick(String,previous,""," AND 0")
  ++ " ORDER BY observed_at DESC,id DESC LIMIT 1),"
  ++ " choice(d,state) AS (SELECT d,'fresh' FROM live UNION ALL SELECT d,'stale' FROM previous),"
  ++ " raw(d,state,body) AS (SELECT d,state,d->>'$.rawResponse' FROM choice),"
  ++ " sample(d,state,wire) AS (SELECT d,state,CASE WHEN json_valid(body) THEN body ELSE '{}' END FROM raw),"
  ++ " observed(result) AS (SELECT json_patch(json_patch(json_object('state',state,'observedAt',"
  ++ utc_sql("d->>'$.observedAt'") ++ ",'windows',json("
  ++ provider_windows(provider) ++ ")),"
  ++ " CASE"
  ++ " WHEN " ++ C.q(provider) ++ "='deepseek' AND json_type(wire,'$.is_available') IN ('true','false')"
  ++ " THEN json_object('available',json(wire->'$.is_available'))"
  ++ " WHEN " ++ C.q(provider) ++ "='mistral' AND json_type(wire,'$.budget.paygEnabled') IN ('true','false')"
  ++ " THEN json_object('payAsYouGo',json(wire->'$.budget.paygEnabled'))"
  ++ " ELSE '{}' END),"
  ++ " CASE WHEN state='stale' THEN json_object('cause',(SELECT cause FROM current)) ELSE '{}' END) FROM sample)"
  ++ " SELECT json_patch(coalesce((SELECT result FROM observed),"
  ++ " json_object('state','unavailable','observedAt',NULL,'windows',json('[]'),'cause',(SELECT cause FROM current))),"
  ++ " json_object('funding',(SELECT funding FROM current),'plan',(SELECT plan FROM current)))"

def observation_sql(provider: String, account: String, document: String) -> String:
  observation_sql_with_history(provider,account,document,True{})

def read_document(+db: String, +provider: String, +account: String, previous: Bool, answer: String & String) -> IO(String):
  (document,cause)=answer
  do IO<String>:
    +observed : String <- IO.try(String,DB.Sql.read(db,observation_sql_with_history(provider,account,document,previous)))
    IO.pure(String,Tx.trim_nl(observed))

def read(+db: String, helper: String, +provider: String, +account: String, reference: String, executable: String, previous: Bool) -> IO(String):
  do IO<String>:
    answer : String & String <- Windows.run_read(helper,provider,reference,executable)
    read_document(db,provider,account,previous,answer)
