import Base
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx

# Coordination measurements derived from retained messages and the change
# projection. Message commit and read times come from native_changes. A request
# (question, blocked notice or completion request) counts as answered by the
# next message its recipient sends to its sender.
def sql() -> String:
  "WITH m AS ( SELECT ms.seq, ms.id, ms.sender, ms.recipient, ms.kind, (SELECT julianday(c.recorded_at) "
  ++ "FROM native_changes c WHERE c.entity='message' AND c.operation='insert' AND c.entity_id=ms.id ORDER "
  ++ "BY c.change_id LIMIT 1) AS t FROM messages ms), rd AS ( SELECT entity_id AS id, "
  ++ "min(julianday(recorded_at)) AS t FROM native_changes WHERE entity='message' AND operation='update' "
  ++ "AND kind='read' GROUP BY entity_id), ask AS ( SELECT a.seq, a.id, a.sender, a.recipient, a.kind, "
  ++ "a.t, (SELECT min(b.t) FROM m b WHERE b.sender=a.recipient AND b.recipient=a.sender AND b.seq>a.seq) "
  ++ "AS answered FROM m a WHERE a.kind IN ('question','blocked','completion-request')), wait AS ( SELECT "
  ++ "recipient, kind, (answered-t)*86400.0 AS seconds, row_number() OVER (PARTITION BY recipient, kind "
  ++ "ORDER BY answered-t) AS rn, count(*) OVER (PARTITION BY recipient, kind) AS n FROM ask WHERE "
  ++ "answered IS NOT NULL AND t IS NOT NULL), answer AS ( SELECT k.recipient, k.kind, count(*) AS asked, "
  ++ "sum(k.answered IS NOT NULL) AS answered, sum(k.answered IS NULL) AS open, (SELECT w.seconds FROM "
  ++ "wait w WHERE w.recipient=k.recipient AND w.kind=k.kind AND w.rn=(w.n+1)/2) AS median, (SELECT "
  ++ "w.seconds FROM wait w WHERE w.recipient=k.recipient AND w.kind=k.kind AND w.rn=(w.n*9+9)/10) AS p90 "
  ++ "FROM ask k GROUP BY k.recipient, k.kind), inflow AS ( SELECT recipient, count(*) AS received, "
  ++ "count(DISTINCT sender) AS senders, (max(t)-min(t))*24.0 AS span_hours FROM m GROUP BY recipient), "
  ++ "delivery AS ( SELECT m.recipient, (rd.t-m.t)*86400.0 AS seconds, row_number() OVER (PARTITION BY "
  ++ "m.recipient ORDER BY rd.t-m.t) AS rn, count(*) OVER (PARTITION BY m.recipient) AS n FROM m JOIN rd "
  ++ "ON rd.id=m.id WHERE m.t IS NOT NULL AND rd.t>=m.t), ex AS ( SELECT entity_id AS session, "
  ++ "julianday(recorded_at) AS t, summary, lag(summary) OVER (PARTITION BY entity_id ORDER BY change_id) "
  ++ "AS prev_summary, lag(julianday(recorded_at)) OVER (PARTITION BY entity_id ORDER BY change_id) AS "
  ++ "prev_t FROM native_changes WHERE entity='execution'), run AS ( SELECT session, (t-prev_t)*86400.0 AS "
  ++ "seconds, trim(substr(summary,8)) AS status FROM ex WHERE summary LIKE 'exited %' AND prev_summary "
  ++ "LIKE 'running%'), runorder AS ( SELECT seconds, row_number() OVER (ORDER BY seconds) AS rn, count(*) "
  ++ "OVER () AS n FROM run) SELECT json_object( 'messages', (SELECT count(*) FROM m), "
  ++ "'largestRecipientShare', (SELECT round(max(received)*1.0/(SELECT count(*) FROM m),4) FROM inflow), "
  ++ "'recipients', json((SELECT json_group_array(json_object( 'id', i.recipient, 'received', i.received, "
  ++ "'senders', i.senders, 'receivedPerHour', CASE WHEN i.span_hours>0 THEN "
  ++ "round(i.received/i.span_hours,2) END, 'readSecondsMedian', (SELECT round(d.seconds,1) FROM delivery "
  ++ "d WHERE d.recipient=i.recipient AND d.rn=(d.n+1)/2), 'readSecondsP90', (SELECT round(d.seconds,1) "
  ++ "FROM delivery d WHERE d.recipient=i.recipient AND d.rn=(d.n*9+9)/10))) FROM inflow i)), 'answers', "
  ++ "json((SELECT json_group_array(json_object( 'recipient', recipient, 'kind', kind, 'asked', asked, "
  ++ "'answered', answered, 'open', open, 'answerSecondsMedian', round(median,1), 'answerSecondsP90', "
  ++ "round(p90,1))) FROM answer)), 'open', json((SELECT json_group_array(json_object( 'sequence', seq, "
  ++ "'id', id, 'sender', sender, 'recipient', recipient, 'kind', kind, 'ageSeconds', "
  ++ "round((julianday('now')-t)*86400.0))) FROM (SELECT * FROM ask WHERE answered IS NULL ORDER BY "
  ++ "seq))), 'runs', json((SELECT json_object('count', count(*), 'seconds', "
  ++ "round(coalesce(sum(seconds),0)), 'abnormalEnds', coalesce(sum(status<>'exit 0'),0), "
  ++ "'secondsPerAbnormalEnd', CASE WHEN sum(status<>'exit 0')>0 THEN round(sum(seconds)/sum(status<>'exit "
  ++ "0')) END, 'secondsMedian', (SELECT round(seconds,1) FROM runorder WHERE rn=(n+1)/2)) FROM run)), "
  ++ "'ends', json((SELECT json_group_object(status, c) FROM (SELECT status, count(*) AS c FROM run GROUP "
  ++ "BY status))) ) AS measure;"

def show_result(+saved: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(Tx.trim_nl(saved)),
    IO.die(Unit,1,"No measurement was produced for this database."),
    IO.write(saved))

def show(+db: String) -> IO(Unit):
  do IO<Unit>:
    saved : String <- IO.try(String,DB.Sql.read(db,sql()))
    show_result(saved)

def execute(db: String, session: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: show(db)
    case other: IO.die(Unit,2,"Use measure.")
