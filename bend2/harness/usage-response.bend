import Base
import ../src/coordinator/commands.bend as C

# Store the wire fields used to diagnose quota reads. Copy the body unchanged
# when all fields fit these shapes. Otherwise rebuild from approved fields.
def numeric_fields() -> String:
  "'code','utilization','usedPercent','windowDurationMins','resetsAt','resetsAtMs','observedAtMs','nextResetTime','percentage','number','unit','usage','currentValue','remaining','used_ratio','total_balance','granted_balance','topped_up_balance','fetchedAt','used','usedFraction','limit','used_credits','monthly_limit'"

def object_fields() -> String:
  "'five_hour','seven_day','extra_usage','result','error','rateLimits','primary','secondary','usage','window','weekly','data','usages','limit_5h','limit_7d','limit_1m','scope','amount'"

def array_fields() -> String:
  "'limits','balance_infos','reports'"

def boolean_fields() -> String:
  "'success','is_available','ordinaryUsageAllowed','subscriptionActive','spendControlReached','is_enabled'"

def window_key() -> String:
  "(substr(key,1,10) IN ('five_hour_','seven_day_') AND substr(key,11) IN ('opus','sonnet','haiku','cowork','oauth_apps','opus_4_6','opus_4_7','opus_4_8','sonnet_4','sonnet_4_5','sonnet_4_6'))"

def time_field() -> String:
  "(key IN ('resets_at','reset_time') AND length(atom) BETWEEN 19 AND 35 AND atom GLOB '????-??-??[T ]??:??:??*' AND atom NOT GLOB '*[^0-9TZ+:. -]*' AND julianday(atom) IS NOT NULL)"

def decimal_field() -> String:
  "(key IN ('total_balance','granted_balance','topped_up_balance') AND length(atom)<=32 AND atom NOT GLOB '*[^0-9.+-]*' AND json_valid(atom) AND json_type(CASE WHEN json_valid(atom) THEN atom ELSE 'null' END) IN ('integer','real'))"

def omp_label(+source: String, +provider: String) -> String:
  "(" ++ C.q(source) ++ "='omp usage --json' AND ((key='provider' AND atom=" ++ C.q(provider) ++ ") OR (key IN ('id','modelId') AND length(atom) BETWEEN 1 AND 60 AND atom NOT GLOB '*[^A-Za-z0-9._/:+-]*' AND lower(atom) NOT GLOB '*[a-f0-9][a-f0-9][a-f0-9][a-f0-9][a-f0-9][a-f0-9][a-f0-9][a-f0-9][a-f0-9][a-f0-9][a-f0-9][a-f0-9]*' AND lower(atom) NOT GLOB '*sk-*')))"

def claude_field(+provider: String) -> String:
  "(" ++ C.q(provider) ++ "='claude' AND ("
  ++ "(key='utilization_precise' AND type IN ('integer','real')"
  ++ " AND (ltrim(substr(path,3),char(34)) GLOB 'five_hour*' OR ltrim(substr(path,3),char(34)) GLOB 'seven_day*'))"
  ++ " OR (fullkey GLOB '$.limits[[]*].*' AND ("
  ++ "(key IN ('percent','percent_precise') AND type IN ('integer','real'))"
  ++ " OR (key='kind' AND atom IN ('weekly_all','weekly_scoped'))"
  ++ " OR (key='model' AND type='object' AND fullkey GLOB '$.limits[[]*].scope.model')"
  ++ " OR (fullkey GLOB '$.limits[[]*].scope.model.*' AND key IN ('id','display_name') AND type='text'"
  ++ " AND length(atom) BETWEEN 1 AND 60 AND atom NOT GLOB '*[^A-Za-z0-9._ -]*' AND lower(atom) NOT GLOB 'sk-*')))))"

def codex_field(+provider: String) -> String:
  "(" ++ C.q(provider) ++ "='codex' AND ("
  ++ "(key='rateLimitsByLimitId' AND path='$.result' AND type='object')"
  ++ " OR (path='$.result.rateLimitsByLimitId' AND type='object' AND length(key) BETWEEN 1 AND 60"
  ++ " AND key NOT GLOB '*[^A-Za-z0-9_-]*' AND lower(key) NOT GLOB 'sk-*')"
  ++ " OR (key IN ('limitId','normalModelSlug') AND type='text'"
  ++ " AND (path='$.result.rateLimits' OR path GLOB '$.result.rateLimitsByLimitId.*')"
  ++ " AND length(atom) BETWEEN 1 AND 60 AND atom NOT GLOB '*[^A-Za-z0-9._-]*' AND lower(atom) NOT GLOB 'sk-*')))"

# agy usage --json: the quota object, its bucket objects, their remaining
# fraction or amount, reset and disabled fields, and the plan tier.
def agy_field(+provider: String) -> String:
  "(" ++ C.q(provider) ++ "='antigravity' AND ("
  ++ "(key='quota' AND path='$' AND type='object')"
  ++ " OR (path='$.quota' AND type='object' AND length(key) BETWEEN 1 AND 60 AND key NOT GLOB '*[^A-Za-z0-9._:-]*')"
  ++ " OR (path GLOB '$.quota.*' AND key IN ('remaining_fraction','remaining_amount','reset_in_seconds') AND type IN ('integer','real'))"
  ++ " OR (path GLOB '$.quota.*' AND key='disabled' AND type IN ('true','false'))"
  ++ " OR (key='plan_tier' AND path='$' AND type='text' AND length(atom) BETWEEN 1 AND 40 AND atom NOT GLOB '*[^A-Za-z0-9 ._+-]*')))"

def enum_field() -> String:
  "((key='jsonrpc' AND atom='2.0') OR (key='currency' AND atom IN ('USD','CNY'))"
  ++ " OR (key='type' AND atom IN ('TOKENS_LIMIT','TIME_LIMIT'))"
  ++ " OR (key='status' AND atom IN ('ok','unknown','warning','limited','exhausted'))"
  ++ " OR (key='unit' AND atom IN ('requests','tokens','percent','credits','messages','minutes','seconds','hours','bytes','currency'))"
  ++ " OR (key='rateLimitReachedType' AND atom IN ('rate_limit_reached','workspace_owner_credits_depleted','workspace_member_credits_depleted','workspace_owner_usage_limit_reached','workspace_member_usage_limit_reached')))"

def safe_node(+source: String, +provider: String, +secret: String) -> String:
  "coalesce(((" ++ C.q(secret) ++ "='' OR (instr(coalesce(key,'')," ++ C.q(secret) ++ ")=0 AND instr(coalesce(CAST(atom AS TEXT),'')," ++ C.q(secret) ++ ")=0)) AND CASE"
  ++ " WHEN parent IS NULL THEN type='object'"
  ++ " WHEN typeof(key)='integer' THEN type IN ('object','null')"
  ++ " WHEN type='object' THEN key IN (" ++ object_fields() ++ ") OR " ++ window_key() ++ " OR " ++ claude_field(provider) ++ " OR " ++ codex_field(provider) ++ " OR " ++ agy_field(provider)
  ++ " WHEN type='array' THEN key IN (" ++ array_fields() ++ ")"
  ++ " WHEN type IN ('integer','real') THEN key IN (" ++ numeric_fields() ++ ") OR key='id' OR " ++ claude_field(provider) ++ " OR " ++ agy_field(provider)
  ++ " WHEN type IN ('true','false') THEN key IN (" ++ boolean_fields() ++ ") OR " ++ agy_field(provider)
  ++ " WHEN type='null' THEN key IN (" ++ object_fields() ++ "," ++ array_fields() ++ "," ++ numeric_fields() ++ "," ++ boolean_fields() ++ ",'resets_at','reset_time','rateLimitReachedType') OR " ++ window_key()
  ++ " WHEN type='text' THEN " ++ time_field() ++ " OR " ++ decimal_field() ++ " OR " ++ enum_field() ++ " OR " ++ omp_label(source,provider) ++ " OR " ++ claude_field(provider) ++ " OR " ++ codex_field(provider) ++ " OR " ++ agy_field(provider)
  ++ " ELSE 0 END),0)"

def safe_sql(+body: String, +source: String, +provider: String, +secret: String) -> String:
  "WITH RECURSIVE wire(body) AS (VALUES(" ++ C.q(body) ++ ")), input(j) AS (SELECT CASE WHEN json_valid(body) THEN body ELSE '{}' END FROM wire),"
  ++ " nodes AS MATERIALIZED (SELECT id,parent,key,fullkey,type,atom," ++ safe_node(source,provider,secret) ++ " AS safe FROM input,json_tree(j)),"
  ++ " fields(id,fullkey,type,atom,safe) AS (SELECT id,fullkey,type,atom,safe FROM nodes WHERE parent IS NULL AND safe UNION ALL SELECT n.id,n.fullkey,n.type,n.atom,n.safe FROM fields f JOIN nodes n ON n.parent=f.id WHERE f.safe AND (n.safe OR typeof(n.key)='integer')),"
  ++ " ordered AS MATERIALIZED (SELECT row_number() OVER (ORDER BY id) AS position,* FROM fields WHERE fullkey<>'$'),"
  ++ " projected(position,j) AS (VALUES(0,'{}') UNION ALL SELECT f.position,json_set(p.j,f.fullkey,CASE WHEN NOT f.safe OR f.type='null' THEN NULL WHEN f.type='object' THEN json('{}') WHEN f.type='array' THEN json('[]') WHEN f.type IN ('true','false') THEN json(f.type) ELSE f.atom END) FROM projected p JOIN ordered f ON f.position=p.position+1)"
  ++ " SELECT CASE WHEN NOT json_valid(body) THEN '' WHEN NOT EXISTS(SELECT 1 FROM nodes WHERE NOT safe) THEN body ELSE (SELECT j FROM projected ORDER BY position DESC LIMIT 1) END FROM wire;"
