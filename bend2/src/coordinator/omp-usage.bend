import Base
import ./commands.bend as C

def source() -> String:
  "omp usage --json"

def reports_sql(+provider: String, +response: String) -> String:
  "WITH doc(t) AS (SELECT CASE WHEN json_valid(" ++ C.q(response) ++ ") THEN " ++ C.q(response) ++ " ELSE '{}' END), reports AS (SELECT value FROM doc,json_each(t,'$.reports') WHERE type='object' AND json_extract(value,'$.provider')=" ++ C.q(provider) ++ ")"

def windows_sql(+provider: String, +response: String) -> String:
  reports_sql(provider,response)
  ++ ", limits AS (SELECT coalesce(l.value->>'$.window.id',l.value->>'$.id') AS name,l.value->>'$.scope.modelId' AS model,l.value->>'$.window.resetsAt' AS reset,l.value->>'$.status' AS state,CASE WHEN json_type(l.value,'$.amount.usedFraction') IN ('real','integer') THEN (l.value->>'$.amount.usedFraction')*100.0 WHEN (l.value->>'$.amount.limit')>0 AND json_type(l.value,'$.amount.used') IN ('real','integer') THEN (l.value->>'$.amount.used')*100.0/(l.value->>'$.amount.limit') WHEN l.value->>'$.amount.unit'='percent' AND json_type(l.value,'$.amount.used') IN ('real','integer') THEN l.value->>'$.amount.used' END AS used FROM reports r,json_each(r.value,'$.limits') l WHERE l.type='object')"
  ++ " SELECT CASE WHEN (SELECT count(*) FROM reports)=1 AND count(*)>0 THEN json_group_array(json_object('window',(CASE name WHEN '5h' THEN '5-hour' WHEN '7d' THEN '7-day' ELSE name END)||coalesce(':'||nullif(model,''),''),'usedPercent',used,'resetsAt',reset,'exhausted',json(CASE WHEN state='exhausted' OR used>=100 THEN 'true' ELSE 'false' END))) END FROM limits WHERE name IS NOT NULL AND coalesce(state,'')<>'unknown' AND (used IS NOT NULL OR state='exhausted')"

def problem_sql(+provider: String, +response: String) -> String:
  "WITH parsed(windows) AS (" ++ windows_sql(provider,response) ++ ") SELECT CASE WHEN windows IS NULL THEN 'OMP returned no readable window for a single selected account; check omp usage for this provider in the seat profile and repair the login or select one account store' ELSE '' END FROM parsed;"
