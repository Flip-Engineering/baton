import Base
import ../context/request.bend as Req

# A row records one complete owned action output in one admitted attempt.
# Handling is recorded only after the same native attempt settles successfully.
def schema() -> String:
  "CREATE TABLE IF NOT EXISTS message_reads(attempt TEXT NOT NULL, message TEXT NOT NULL REFERENCES messages(id), recipient TEXT NOT NULL REFERENCES sessions(id), native TEXT NOT NULL, identity TEXT NOT NULL, handled TEXT, PRIMARY KEY(attempt,identity,message));"

def q(value: String) -> String:
  Req.sql_quote(value)

def present_sql() -> String:
  "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='message_reads';"

def exposed(+read: Bool, +field: String) -> String:
  Bool.pick(String,read,"json_extract(j.value,'$.delivery." ++ field ++ "')","json_extract(j.value,'$." ++ field ++ "')")

def found(read: Bool) -> String:
  Bool.pick(String,read,"json_extract(j.value,'$.status')='found'","1")

def projection(+message: String) -> String:
  "json_object('delivered',CASE WHEN EXISTS(SELECT 1 FROM message_reads r WHERE r.message=" ++ message ++ ") THEN 'recorded' ELSE 'unrecorded' END,"
  ++ "'read',CASE WHEN EXISTS(SELECT 1 FROM message_reads r WHERE r.message=" ++ message ++ ") THEN 'recorded' ELSE 'unrecorded' END,"
  ++ "'handled',CASE WHEN EXISTS(SELECT 1 FROM message_reads r WHERE r.message=" ++ message ++ " AND r.handled IS NOT NULL) THEN 'recorded' WHEN EXISTS(SELECT 1 FROM message_reads r WHERE r.message=" ++ message ++ ") THEN 'incomplete' ELSE 'unrecorded' END,"
  ++ "'attempts',json(coalesce((SELECT json_group_array(json_object('id',r.attempt,'recipient',r.recipient,'native',r.native,'identity',r.identity,'handled',r.handled)) FROM message_reads r WHERE r.message=" ++ message ++ "),'[]')))"

def decorate_sql(saved: String, read: Bool) -> String:
  "SELECT coalesce(json_group_array(json(item)),'[]') FROM (SELECT json_patch(j.value,json_object('nativeInputStatus'," ++ projection(exposed(read,"id")) ++ ")) AS item FROM json_each(" ++ q(saved) ++ ") j ORDER BY CAST(j.key AS INTEGER));"

def current_sql(session: String, directory: String) -> String:
  "SELECT hex(e.id) || char(9) || hex(s.native) FROM executions e JOIN sessions s ON s.id=e.session WHERE e.session=" ++ q(session)
  ++ " AND e.directory=" ++ q(directory) ++ " AND e.phase='running' AND s.native<>'' AND NOT EXISTS(SELECT 1 FROM session_stops WHERE session=e.session);"

def record_sql(+session: String, +directory: String, +attempt: String, +native: String, identity: String, saved: String, +read: Bool) -> String:
  "BEGIN IMMEDIATE;INSERT INTO message_reads(attempt,message,recipient,native,identity) SELECT " ++ q(attempt) ++ ",m.id,m.recipient," ++ q(native) ++ "," ++ q(identity)
  ++ " FROM json_each(" ++ q(saved) ++ ") j JOIN messages m ON m.id=" ++ exposed(read,"id")
  ++ " JOIN executions e ON e.session=m.recipient JOIN sessions s ON s.id=e.session WHERE " ++ found(read)
  ++ " AND m.recipient=" ++ q(session) ++ " AND m.recipient=" ++ exposed(read,"recipient") ++ " AND m.body=" ++ exposed(read,"body")
  ++ " AND e.id=" ++ q(attempt) ++ " AND e.directory=" ++ q(directory) ++ " AND e.phase='running' AND s.native=" ++ q(native)
  ++ " AND NOT EXISTS(SELECT 1 FROM session_stops WHERE session=e.session) ON CONFLICT(attempt,identity,message) DO NOTHING;COMMIT;"

def count_sql(+session: String, +attempt: String) -> String:
  "SELECT count(*) FROM message_reads WHERE recipient=" ++ q(session) ++ " AND attempt=" ++ q(attempt) ++ ";"

def directory_sql(session: String, attempt: String) -> String:
  "SELECT hex(directory) FROM executions WHERE session=" ++ q(session) ++ " AND id=" ++ q(attempt) ++ ";"

def settle_sql(+session: String, +attempt: String, +identity: String) -> String:
  +receipt = "native-turn:" ++ attempt
  "BEGIN IMMEDIATE;UPDATE message_reads SET handled=coalesce(handled," ++ q(receipt) ++ ") WHERE recipient=" ++ q(session) ++ " AND attempt=" ++ q(attempt) ++ " AND identity=" ++ q(identity)
  ++ " AND EXISTS(SELECT 1 FROM executions e JOIN sessions s ON s.id=e.session WHERE e.session=" ++ q(session) ++ " AND e.id=" ++ q(attempt) ++ " AND s.native=message_reads.native)"
  ++ " AND NOT EXISTS(SELECT 1 FROM session_stops WHERE session=" ++ q(session) ++ ");"
  ++ "UPDATE messages SET receipt=coalesce(receipt," ++ q(receipt) ++ ") WHERE recipient=" ++ q(session) ++ " AND id IN(SELECT r.message FROM message_reads r JOIN executions e ON e.id=r.attempt AND e.session=r.recipient JOIN sessions s ON s.id=r.recipient WHERE r.recipient=" ++ q(session) ++ " AND r.attempt=" ++ q(attempt) ++ " AND r.identity=" ++ q(identity) ++ " AND s.native=r.native AND r.handled IS NOT NULL) AND NOT EXISTS(SELECT 1 FROM session_stops WHERE session=" ++ q(session) ++ ");DELETE FROM wake_claims WHERE session=" ++ q(session) ++ " AND NOT EXISTS(SELECT 1 FROM messages WHERE recipient=" ++ q(session) ++ " AND receipt IS NULL);COMMIT;"
