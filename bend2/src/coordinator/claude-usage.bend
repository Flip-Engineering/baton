# Claude Max GET /api/oauth/usage reports utilization in percent. Windows are
# discovered from the response itself: every top-level five_hour or seven_day
# field, and every model-scoped five_hour_<model> or seven_day_<model> field,
# becomes a window named 5-hour, 7-day, or the base name and model joined with
# a colon. Each entry of limits whose kind is weekly_scoped and whose scope
# names a model becomes the window 7-day:<model display name in lower case>,
# unless a seven_day_<model> field already produced that window.
#
# The response carries five_hour and seven_day keys. A null five_hour or
# seven_day states that the provider reports no such window, and the window is
# omitted; at least one of the two must be an object. A missing key, a non-null
# scope that is not an object, or missing or invalid utilization produces SQL
# NULL, and claude_problem_sql returns a readable explanation.
#
# utilization is rounded to a whole percent: a live account reported
# utilization 100.0 with utilization_precise 99.8 and continued to serve turns.
# The precise field is read when present, and a window is exhausted only when
# that value reaches 100.
import Base
import ../coordinator/commands.bend as C

def claude_source() -> String:
  "GET https://api.anthropic.com/api/oauth/usage"

def claude_windows_sql(+response: String) -> String:
  "WITH doc(t) AS (SELECT CASE WHEN json_valid(" ++ C.q(response) ++ ") THEN " ++ C.q(response) ++ " ELSE '{}' END), scopes AS (SELECT j.key AS field, j.type AS scope_type, (j.key IN ('five_hour','seven_day')) AS required, CASE WHEN j.key='five_hour' THEN '5-hour' WHEN j.key='seven_day' THEN '7-day' WHEN substr(j.key,1,10)='five_hour_' THEN '5-hour:'||lower(substr(j.key,11)) WHEN substr(j.key,1,10)='seven_day_' THEN '7-day:'||lower(substr(j.key,11)) END AS name, j.value AS w FROM doc, json_each(doc.t) AS j WHERE j.key='five_hour' OR j.key='seven_day' OR (substr(j.key,1,10)='five_hour_' AND length(j.key)>10) OR (substr(j.key,1,10)='seven_day_' AND length(j.key)>10)), named AS (SELECT name,required,CASE WHEN json_type(w,'$.utilization_precise') IN ('integer','real') THEN json_extract(w,'$.utilization_precise') ELSE json_extract(w,'$.utilization') END AS used,CASE WHEN json_type(w,'$.utilization_precise') IN ('integer','real') THEN json_type(w,'$.utilization_precise') ELSE json_type(w,'$.utilization') END AS kind,json_extract(w,'$.resets_at') AS reset FROM scopes WHERE scope_type='object'), limited AS (SELECT '7-day:'||lower(replace(json_extract(l.value,'$.scope.model.display_name'),' ','-')) AS name,0 AS required,CASE WHEN json_type(l.value,'$.percent_precise') IN ('integer','real') THEN json_extract(l.value,'$.percent_precise') ELSE json_extract(l.value,'$.percent') END AS used,CASE WHEN json_type(l.value,'$.percent_precise') IN ('integer','real') THEN json_type(l.value,'$.percent_precise') ELSE json_type(l.value,'$.percent') END AS kind,json_extract(l.value,'$.resets_at') AS reset FROM doc, json_each(CASE WHEN json_type(doc.t,'$.limits')='array' THEN json_extract(doc.t,'$.limits') ELSE '[]' END) AS l WHERE json_extract(l.value,'$.kind')='weekly_scoped' AND json_type(l.value,'$.scope.model.display_name')='text' AND length(json_extract(l.value,'$.scope.model.display_name'))>0), facts AS (SELECT * FROM named UNION ALL SELECT * FROM limited WHERE name NOT IN (SELECT name FROM named)) SELECT CASE WHEN (SELECT count(*) FROM scopes WHERE required)=2 AND (SELECT count(*) FROM facts WHERE required)>=1 AND (SELECT min(coalesce(kind IN ('integer','real') AND used>=0,0)) FROM facts)=1 AND (SELECT max(CASE WHEN scope_type NOT IN ('object','null') THEN 1 ELSE 0 END) FROM scopes)=0 THEN (SELECT json_group_array(json_object('window',name,'usedPercent',used,'resetsAt',CAST(round((julianday(reset)-2440587.5)*86400000) AS INTEGER),'exhausted',json(CASE WHEN used>=100 THEN 'true' ELSE 'false' END))) FROM (SELECT * FROM facts ORDER BY required DESC, name)) ELSE NULL END"

def claude_problem_sql(+response: String) -> String:
  "WITH parsed(windows) AS (" ++ claude_windows_sql(response) ++ ") SELECT CASE WHEN NOT json_valid(" ++ C.q(response) ++ ") THEN 'the Claude Max usage response is not JSON' WHEN windows IS NULL THEN 'the Claude Max usage response lacks a five_hour or seven_day key, reports neither window, or has a window with missing or invalid utilization' ELSE '' END FROM parsed"
