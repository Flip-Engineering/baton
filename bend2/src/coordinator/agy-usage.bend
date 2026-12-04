# Antigravity CLI (agy) catalog and quota reads for `baton models`.
#
# Catalog: `agy models` prints one model per line on stdout, a slug, spaces and
# a display name, for example `gemini-4-hydrogen-medium      Gemini 4 Hydrogen
# (Medium)` (https://antigravity.google/docs/cli/headless/). The 1.5.23 command
# has no JSON flag. A slug that ends in an effort word carries that effort tier.
#
# Quota: `agy usage --json` (added in 1.5.22) prints the account quota. The
# documented machine-readable quota form is the statusline `quota` object, which
# maps a bucket ID to remaining_fraction or remaining_amount, reset_time,
# reset_in_seconds and an optional disabled flag
# (https://antigravity.google/docs/cli/statusline/). A remaining_fraction is
# reported as a percentage. A remaining_amount has no documented unit, so its
# unit stays null. Bucket IDs are reported unchanged.
#
# Signed out, `agy usage --json` exits 1 with `Please sign in to view account
# usage.` on stderr and nothing on stdout (measured with agy 1.5.22 and 1.5.23).
import Base
import ../coordinator/commands.bend as C

def source() -> String:
  "agy usage --json"

def signed_out_sql(+stderr: String) -> String:
  "SELECT instr(" ++ C.q(stderr) ++ ",'Please sign in to view account usage')>0;"

# --- catalog -----------------------------------------------------------------

def effort_sql(+slug: String) -> String:
  "CASE WHEN " ++ slug ++ " GLOB '*-xhigh' THEN '[\"xhigh\"]' WHEN " ++ slug ++ " GLOB '*-max' THEN '[\"max\"]'"
  ++ " WHEN " ++ slug ++ " GLOB '*-high' THEN '[\"high\"]' WHEN " ++ slug ++ " GLOB '*-medium' THEN '[\"medium\"]'"
  ++ " WHEN " ++ slug ++ " GLOB '*-low' THEN '[\"low\"]' ELSE '[]' END"

# The catalog as {"models":[{"slug","displayName","supportedEffortLevels"}]},
# or an empty answer when stdout has lines and none of them starts with a slug.
def catalog_sql(+out: String) -> String:
  "WITH RECURSIVE src(t) AS (VALUES(replace(replace(" ++ C.q(out) ++ ",char(13),''),char(9),' '))),"
  ++ " lines(n,line,rest) AS (SELECT 0,'',t||char(10) FROM src UNION ALL SELECT n+1,substr(rest,1,instr(rest,char(10))-1),substr(rest,instr(rest,char(10))+1) FROM lines WHERE rest<>''),"
  ++ " entries(n,l) AS (SELECT n,trim(line) FROM lines WHERE n>0 AND trim(line)<>''),"
  ++ " parsed(n,slug,name) AS (SELECT n,CASE WHEN instr(l,' ')>0 THEN substr(l,1,instr(l,' ')-1) ELSE l END,CASE WHEN instr(l,' ')>0 THEN trim(substr(l,instr(l,' ')+1)) ELSE '' END FROM entries),"
  ++ " valid AS (SELECT * FROM parsed WHERE length(slug) BETWEEN 1 AND 120 AND slug GLOB '[A-Za-z0-9]*' AND slug NOT GLOB '*[^A-Za-z0-9._-]*')"
  ++ " SELECT CASE WHEN EXISTS(SELECT 1 FROM entries) AND NOT EXISTS(SELECT 1 FROM valid) THEN ''"
  ++ " ELSE json_object('models',(SELECT json_group_array(json_object('slug',slug,'displayName',name,'supportedEffortLevels',json(" ++ effort_sql("slug") ++ "))) FROM (SELECT * FROM valid ORDER BY n))) END;"

# --- quota -------------------------------------------------------------------

def bucket_key_sql(+key: String) -> String:
  "(length(" ++ key ++ ") BETWEEN 1 AND 60 AND " ++ key ++ " NOT GLOB '*[^A-Za-z0-9._:-]*')"

def field_sql(+b: String, +field: String) -> String:
  "CASE WHEN json_type(" ++ b ++ ",'$." ++ field ++ "') IN ('integer','real') THEN json_extract(" ++ b ++ ",'$." ++ field ++ "') END"

# One row per quota bucket of the JSON text that the SQL expression doc yields:
# name, fraction, amount, reset (UTC milliseconds) and disabled.
def rows_sql(+doc: String) -> String:
  "SELECT q.key AS name," ++ field_sql("q.value","remaining_fraction") ++ " AS fraction," ++ field_sql("q.value","remaining_amount") ++ " AS amount,"
  ++ "CASE WHEN json_type(q.value,'$.reset_time')='text' AND julianday(json_extract(q.value,'$.reset_time')) IS NOT NULL"
  ++ " THEN CAST(round((julianday(json_extract(q.value,'$.reset_time'))-2440587.5)*86400000.0) AS INTEGER) END AS reset,"
  ++ "coalesce(json_type(q.value,'$.disabled')='true',0) AS disabled"
  ++ " FROM json_each(CASE WHEN json_valid(" ++ doc ++ ") AND json_type(" ++ doc ++ ",'$.quota')='object' THEN json_extract(" ++ doc ++ ",'$.quota') ELSE '{}' END) q"
  ++ " WHERE q.type='object' AND " ++ bucket_key_sql("q.key")

# Helper windows in the baton2-usage-read-v1 form. A disabled bucket is omitted;
# a bucket with only an amount has a null usedPercent.
def windows_sql(+response: String) -> String:
  "SELECT CASE WHEN count(*)>0 THEN json_group_array(json_object('window',name,'usedPercent',CASE WHEN fraction IS NOT NULL THEN round(max(0,min(100,(1-fraction)*100.0)),6) END,"
  ++ "'resetsAt',reset,'exhausted',json(CASE WHEN coalesce(fraction,amount)<=0 THEN 'true' ELSE 'false' END))) END"
  ++ " FROM (" ++ rows_sql(C.q(response)) ++ ") WHERE NOT disabled AND (fraction IS NOT NULL OR amount IS NOT NULL)"

def problem_sql(+response: String) -> String:
  "WITH parsed(windows) AS (" ++ windows_sql(response) ++ ") SELECT CASE WHEN windows IS NULL THEN 'agy usage returned no quota bucket with a remaining fraction or amount' ELSE '' END FROM parsed;"

# The plan tier the provider reports, or NULL.
def plan_sql(+response: String) -> String:
  "CASE WHEN json_valid(" ++ C.q(response) ++ ") AND json_type(" ++ C.q(response) ++ ",'$.plan_tier')='text'"
  ++ " AND length(json_extract(" ++ C.q(response) ++ ",'$.plan_tier')) BETWEEN 1 AND 40"
  ++ " AND json_extract(" ++ C.q(response) ++ ",'$.plan_tier') NOT GLOB '*[^A-Za-z0-9 ._+-]*' THEN json_extract(" ++ C.q(response) ++ ",'$.plan_tier') END"

# Allowance windows for `baton models` from the SQL expression wire, the
# filtered provider response. now is an SQL expression for the current time in
# UTC milliseconds.
def allowance_windows_sql(+wire: String, +now: String) -> String:
  "(SELECT json_group_array(json_patch(json_object('window',name,"
  ++ "'remaining',CASE WHEN fraction IS NOT NULL THEN round(max(0,fraction*100.0),6) ELSE amount END,"
  ++ "'unit',CASE WHEN fraction IS NOT NULL THEN 'percent' END,"
  ++ "'resetsAt',strftime('%Y-%m-%dT%H:%M:%fZ',reset/1000.0,'unixepoch'),"
  ++ "'exhausted',json(CASE WHEN coalesce(fraction,amount)<=0 THEN 'true' ELSE 'false' END)),"
  ++ "json_object('disabled',CASE WHEN disabled THEN json('true') END,'state',CASE WHEN reset>0 AND reset<=" ++ now ++ " THEN 'stale' END)))"
  ++ " FROM (" ++ rows_sql(wire) ++ ") WHERE fraction IS NOT NULL OR amount IS NOT NULL)"
