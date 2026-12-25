import Base
import ../harness/usage-response.bend as Response
import ../src/coordinator/commands.bend as C
import ../src/coordinator/model-allowance.bend as Allowance
import ../src/host/sqlite.bend as DB
import ../src/git/text.bend as Tx
import ../src/json/canonical.bend as J

def check(+label: String, +sql: String) -> IO(Unit):
  do IO<Unit>:
    result : String <- IO.try(String,DB.Sql.query(":memory:",sql))
    Bool.pick(IO(Unit),String.eq(Tx.trim_nl(result),"1"),IO.print(label ++ ": ok"),IO.die(Unit,1,label ++ ": failed"))

def schema() -> String:
  "CREATE TABLE usage_reads(id INTEGER,provider TEXT,account TEXT,state TEXT,observed_at INTEGER,document TEXT);"

def document(+provider: String, +windows: String, +wire: String) -> String:
  "{\"schema\":\"baton2-usage-read-v1\",\"provider\":" ++ J.string_literal(provider)
  ++ ",\"state\":\"read\",\"observedAt\":1000,\"windows\":" ++ windows ++ ",\"rawResponse\":" ++ wire ++ "}"

def predicate(+provider: String, +account: String, +doc: String, +test: String) -> String:
  "WITH report(j) AS (" ++ Allowance.observation_sql(provider,account,doc) ++ ") SELECT " ++ test ++ " FROM report;"

def main() -> IO(Unit):
  do IO<Unit>:
    +windows : String = "[{\"window\":\"7-day\",\"usedPercent\":99.8,\"resetsAt\":4102444800000,\"exhausted\":false},{\"window\":\"7-day:fable\",\"usedPercent\":100,\"resetsAt\":4102444800000,\"exhausted\":true}]"
    +claude : String = document("claude",windows,"{\"account\":\"fixture-identity\"}")
    fresh : Unit <- check("shared and scoped Claude allowance",schema() ++ predicate("claude","fixture-a",claude,"j->>'$.state'='fresh' AND j->>'$.observedAt'='1970-01-01T00:00:01.000Z' AND j->>'$.windows[0].remaining'=0.2 AND j->>'$.windows[0].resetsAt'='2100-01-01T00:00:00.000Z' AND j->>'$.windows[1].scope'='fable' AND j->>'$.windows[1].remaining'=0 AND instr(j,'fixture-identity')=0"))
    +stored : String = schema() ++ "INSERT INTO usage_reads VALUES(1,'claude','fixture-a','read',1000," ++ C.q(claude) ++ ");"
    stale : Unit <- check("fallback belongs to the selected account",stored ++ predicate("claude","fixture-a","","j->>'$.state'='stale' AND j->>'$.windows[1].remaining'=0"))
    unavailable : Unit <- check("another account remains unavailable",stored ++ predicate("claude","fixture-b","","j->>'$.state'='unavailable' AND json_array_length(j,'$.windows')=0"))
    +failed : String = "{\"schema\":\"baton2-usage-read-v1\",\"provider\":\"claude\",\"state\":\"unreadable\",\"reason\":\"fixture-private-detail\""
    +suppressed : String = "j->>'$.state'='unavailable' AND j->>'$.cause'='loginRequired' AND json_type(j,'$.observedAt')='null' AND json_array_length(j,'$.windows')=0 AND instr(j,'fixture-private-detail')=0"
    missing : Unit <- check("missing credentials suppress the stored allowance",stored ++ predicate("claude","fixture-a",failed ++ ",\"credential\":\"missing\"}",suppressed))
    login : Unit <- check("a required login suppresses the stored allowance",stored ++ predicate("claude","fixture-a",failed ++ ",\"credential\":\"loginRequired\"}",suppressed))
    retry : Unit <- check("unclassified provider failure retains the stored allowance",stored ++ predicate("claude","fixture-a",failed ++ "}","j->>'$.state'='stale' AND j->>'$.cause'='providerReadUnavailable' AND j->>'$.windows[1].remaining'=0 AND instr(j,'fixture-private-detail')=0"))
    other : Unit <- check("another provider cannot set the login status",stored ++ predicate("claude","fixture-a","{\"schema\":\"baton2-usage-read-v1\",\"provider\":\"mistral\",\"state\":\"unreadable\",\"credential\":\"missing\"}","j->>'$.state'='stale' AND j->>'$.cause'='providerReadUnavailable'"))
    +balance : String = document("deepseek","[]","{\"is_available\":false,\"balance_infos\":[{\"currency\":\"USD\",\"total_balance\":\"0.00\"}]}")
    deepseek : Unit <- check("DeepSeek currency and decimal balance",schema() ++ predicate("deepseek","fixture",balance,"j->'$.available'='false' AND j->>'$.windows[0].remaining'='0.00' AND j->>'$.windows[0].unit'='USD' AND json_type(j,'$.windows[0].resetsAt')='null'"))
    +vibe : String = document("mistral","[{\"window\":\"monthly\",\"usedPercent\":27,\"resetsAt\":4102444800000,\"exhausted\":false}]","{\"budget\":{\"paygEnabled\":true}}")
    +vibe_chat : String = "{\"schema\":\"baton2-usage-read-v1\",\"provider\":\"mistral\",\"state\":\"read\",\"funding\":\"subscription\",\"observedAt\":1000,\"windows\":[{\"window\":\"monthly\",\"usedPercent\":27,\"resetsAt\":4102444800000,\"exhausted\":false}],\"rawResponse\":{\"budget\":{\"paygEnabled\":true}}}"
    mistral : Unit <- check("Vibe chat funding, included allowance and pay-as-you-go",schema() ++ predicate("mistral","fixture",vibe_chat,"j->'$.payAsYouGo'='true' AND j->>'$.windows[0].remaining'=73 AND j->>'$.funding'='subscription'"))
    +vibe_stored : String = schema() ++ "INSERT INTO usage_reads VALUES(1,'mistral','fixture','read',1000," ++ C.q(vibe) ++ ");"
    +vibe_failed : String = "{\"schema\":\"baton2-usage-read-v1\",\"provider\":\"mistral\",\"state\":\"unreadable\""
    api : Unit <- check("Vibe API funding suppresses an old subscription allowance",vibe_stored ++ predicate("mistral","fixture",vibe_failed ++ ",\"funding\":\"api\",\"cause\":\"noSubscriptionAllowance\"}","j->>'$.state'='unavailable' AND j->>'$.funding'='api' AND j->>'$.cause'='noSubscriptionAllowance' AND json_array_length(j,'$.windows')=0"))
    setup : Unit <- check("Vibe credential setup has a distinct cause",schema() ++ predicate("mistral","fixture",vibe_failed ++ ",\"cause\":\"credentialSetupRequired\"}","j->>'$.state'='unavailable' AND j->>'$.cause'='credentialSetupRequired' AND json_type(j,'$.funding') IS NULL"))
    retry_vibe : Unit <- check("A temporary Vibe failure keeps the previous allowance",vibe_stored ++ predicate("mistral","fixture",vibe_failed ++ "}","j->>'$.state'='stale' AND j->>'$.cause'='providerReadUnavailable' AND j->>'$.windows[0].remaining'=73 AND json_type(j,'$.funding') IS NULL"))
    +agy_wire : String = "{\"plan_tier\":\"Pro\",\"quota\":{\"gemini-weekly\":{\"remaining_fraction\":0.9378,\"reset_time\":\"2100-01-01T00:00:00Z\",\"reset_in_seconds\":560580},\"fixture-amount\":{\"remaining_amount\":42,\"reset_time\":\"2100-01-01T00:00:00Z\"},\"fixture-disabled\":{\"remaining_fraction\":0,\"disabled\":true}}}"
    +agy_doc : String = "{\"schema\":\"baton2-usage-read-v1\",\"provider\":\"antigravity\",\"state\":\"read\",\"funding\":\"subscription\",\"plan\":\"Pro\",\"observedAt\":1000,\"windows\":[],\"rawResponse\":" ++ J.string_literal(agy_wire) ++ "}"
    agy : Unit <- check("Antigravity fraction is a percentage and an amount keeps an unknown unit",schema() ++ predicate("antigravity","",agy_doc,
      "j->>'$.state'='fresh' AND j->>'$.funding'='subscription' AND j->>'$.plan'='Pro' AND json_array_length(j,'$.windows')=3"
      ++ " AND j->>'$.windows[0].window'='gemini-weekly' AND j->>'$.windows[0].remaining'=93.78 AND j->>'$.windows[0].unit'='percent' AND j->>'$.windows[0].resetsAt'='2100-01-01T00:00:00.000Z'"
      ++ " AND j->>'$.windows[1].window'='fixture-amount' AND j->>'$.windows[1].remaining'=42 AND json_type(j,'$.windows[1].unit')='null'"
      ++ " AND j->>'$.windows[2].window'='fixture-disabled' AND j->'$.windows[2].disabled'='true' AND j->'$.windows[2].exhausted'='true'"))
    +agy_stored : String = schema() ++ "INSERT INTO usage_reads VALUES(1,'antigravity','','read',1000," ++ C.q(agy_doc) ++ ");"
    agy_login : Unit <- check("A signed-out agy suppresses its earlier allowance and states no funding",agy_stored ++ predicate("antigravity","",
      "{\"schema\":\"baton2-usage-read-v1\",\"provider\":\"antigravity\",\"state\":\"unreadable\",\"credential\":\"loginRequired\"}",
      "j->>'$.state'='unavailable' AND j->>'$.cause'='loginRequired' AND json_type(j,'$.funding') IS NULL AND json_type(j,'$.plan') IS NULL AND json_array_length(j,'$.windows')=0"))
    agy_retry : Unit <- check("An unclassified agy failure keeps the earlier allowance without funding",agy_stored ++ predicate("antigravity","",
      "{\"schema\":\"baton2-usage-read-v1\",\"provider\":\"antigravity\",\"state\":\"unreadable\"}",
      "j->>'$.state'='stale' AND j->>'$.cause'='providerReadUnavailable' AND j->>'$.windows[0].remaining'=93.78 AND json_type(j,'$.funding') IS NULL"))
    +agy_raw : String = "{\"email\":\"fixture-person@example.com\",\"plan_tier\":\"Pro\",\"quota\":{\"gemini-weekly\":{\"remaining_fraction\":0.5,\"reset_time\":\"2100-01-01T00:00:00Z\",\"account\":\"fixture-identity\"}}}"
    +agy_safe : String <- IO.try(String,DB.Sql.query(":memory:",Response.safe_sql(agy_raw,"agy usage --json","antigravity","")))
    agy_filter : Unit <- check("agy quota fields survive filtering and identity fields do not",
      "WITH filtered(j) AS (VALUES(" ++ C.q(Tx.trim_nl(agy_safe)) ++ ")) SELECT j->>'$.quota.\"gemini-weekly\".remaining_fraction'=0.5"
      ++ " AND j->>'$.quota.\"gemini-weekly\".reset_time'='2100-01-01T00:00:00Z' AND j->>'$.plan_tier'='Pro'"
      ++ " AND instr(j,'fixture-person')=0 AND instr(j,'fixture-identity')=0 FROM filtered;")
    +codex_wire : String = "{\"result\":{\"rateLimits\":{\"limitId\":\"codex\"},\"rateLimitsByLimitId\":{\"codex\":{\"primary\":{\"usedPercent\":10,\"windowDurationMins\":10080}},\"extra-model\":{\"normalModelSlug\":\"fixture-model\",\"primary\":{\"usedPercent\":100,\"windowDurationMins\":300,\"resetsAt\":4102444800}}},\"accountId\":\"fixture-identity\"}}"
    +codex_safe : String <- IO.try(String,DB.Sql.query(":memory:",Response.safe_sql(codex_wire,"fixture","codex","")))
    +codex : String = document("codex","[{\"window\":\"7-day\",\"usedPercent\":10,\"exhausted\":false}]",Tx.trim_nl(codex_safe))
    buckets : Unit <- check("Codex additional bucket and canonical deduplication",schema() ++ predicate("codex","fixture",codex,"json_array_length(j,'$.windows')=2 AND j->>'$.windows[0].remaining'=90 AND j->>'$.windows[1].remaining'=0 AND j->>'$.windows[1].bucket'='extra-model' AND j->>'$.windows[1].scope'='fixture-model' AND j->>'$.windows[1].resetsAt'='2100-01-01T00:00:00.000Z' AND instr(j,'fixture-identity')=0"))
    +wire : String = "{\"five_hour\":null,\"seven_day\":{\"utilization\":100,\"utilization_precise\":99.8},\"limits\":[{\"kind\":\"weekly_scoped\",\"percent\":100,\"percent_precise\":100.0,\"scope\":{\"model\":{\"display_name\":\"Fable\"}},\"token\":\"fixture-secret\"}]}"
    +claude_safe : String <- IO.try(String,DB.Sql.query(":memory:",Response.safe_sql(wire,"fixture","claude","fixture-secret")))
    check("Claude precise usage and scoped limit survive filtering",
      "WITH filtered(j) AS (VALUES(" ++ C.q(Tx.trim_nl(claude_safe))
      ++ ")) SELECT json_type(j,'$.five_hour')='null' AND j->>'$.seven_day.utilization_precise'=99.8 AND j->>'$.limits[0].kind'='weekly_scoped' AND j->>'$.limits[0].percent_precise'=100 AND j->>'$.limits[0].scope.model.display_name'='Fable' AND instr(j,'fixture-secret')=0 FROM filtered;")
