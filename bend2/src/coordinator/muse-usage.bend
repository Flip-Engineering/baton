import Base
import ./commands.bend as C

def muse_source() -> String:
  "muse serve usage/refresh"

# Muse reports percentages and reset timestamps in UTC milliseconds.
def muse_windows_sql(+result: String) -> String:
  "WITH doc(t) AS (SELECT CASE WHEN json_valid(" ++ C.q(result) ++ ") THEN " ++ C.q(result) ++ " ELSE '{}' END), paths(name,path) AS (VALUES('5-hour','$.usage.window'),('7-day','$.usage.weekly')), facts AS (SELECT name,json_extract(t,path||'.usedPercent') AS used,json_extract(t,path||'.resetsAtMs') AS reset FROM doc,paths) SELECT CASE WHEN min(coalesce(typeof(used)='integer' AND used>=0 AND typeof(reset)='integer' AND reset>0,0))=1 THEN json_group_array(json_object('window',name,'usedPercent',used,'resetsAt',reset,'exhausted',json(CASE WHEN used>=100 THEN 'true' ELSE 'false' END))) END FROM facts"

def muse_problem_sql(+result: String) -> String:
  "WITH parsed(windows) AS (" ++ muse_windows_sql(result) ++ ") SELECT CASE WHEN NOT json_valid(" ++ C.q(result) ++ ") THEN 'the Muse usage response is not JSON' WHEN json_extract(" ++ C.q(result) ++ ",'$.subscriptionActive')=0 THEN 'Muse reported no active subscription for this profile; run muse and sign in with the subscription account' WHEN windows IS NULL THEN 'Muse returned no complete subscription windows; verify the profile with muse /login and retry usage-window-refresh' ELSE '' END FROM parsed;"
