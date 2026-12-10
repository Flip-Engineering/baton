import Base
import ../host/sqlite.bend as DB
import ../git/text.bend as Tx
import ../coordinator/commands.bend as C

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

# Flow measurements (principles 3, 5, 6, 7, 8 and 17 of the management
# program), each derived when asked from the same records: message commit and
# first-read times in native_changes, native runs from the execution changes,
# and completion confirmations. `measure TOPIC` prints one JSON object. All
# times are seconds.

# Message commit times (m.t) and first-read times (rd.t), in seconds.
def times_cte() -> String:
  "m AS (SELECT ms.seq, ms.id, ms.sender, ms.recipient, ms.kind, ms.body, (SELECT "
  ++ "julianday(c.recorded_at)*86400.0 FROM native_changes c WHERE c.entity='message' AND "
  ++ "c.operation='insert' AND c.entity_id=ms.id ORDER BY c.change_id LIMIT 1) AS t FROM messages ms), rd "
  ++ "AS (SELECT entity_id AS id, min(julianday(recorded_at))*86400.0 AS t FROM native_changes WHERE "
  ++ "entity='message' AND operation='update' AND kind='read' GROUP BY entity_id)"

# A run spans a recorded `running` execution change and the `exited` change
# that follows it. A confirmation is a completion-confirmed message whose body
# names a completion request of its recipient; conf.d is the seconds from the
# request to the confirmation.
def runs_cte() -> String:
  "ex AS (SELECT change_id AS cid, entity_id AS session, julianday(recorded_at)*86400.0 AS t, summary, "
  ++ "lag(summary) OVER (PARTITION BY entity_id ORDER BY change_id) AS prev_summary, "
  ++ "lag(julianday(recorded_at)*86400.0) OVER (PARTITION BY entity_id ORDER BY change_id) AS prev_t FROM "
  ++ "native_changes WHERE entity='execution'), run AS (SELECT cid, session, prev_t AS t0, t AS t1, "
  ++ "t-prev_t AS seconds, trim(substr(summary,8)) AS status FROM ex WHERE summary LIKE 'exited %' AND "
  ++ "prev_summary LIKE 'running%'), conf AS (SELECT r.sender AS session, c.seq, c.t, c.t-r.t AS d FROM m "
  ++ "c JOIN m r ON r.id=c.body AND r.kind='completion-request' AND r.sender=c.recipient WHERE "
  ++ "c.kind='completion-confirmed' AND c.sender<>c.recipient AND c.t IS NOT NULL AND r.t IS NOT NULL)"

# Service at a reader. Messages that a recipient first read at the same instant
# form one read batch. The batch is in service from that instant until the
# earliest of the recipient's next send, its next read batch and the end of the
# run that holds the read. Each message of the batch takes an equal share of
# that span as its service time. A batch with no later event has no service
# time.
def service_cte() -> String:
  "got AS (SELECT m.recipient AS station, m.id, m.t AS t, rd.t AS r, rd.t-m.t AS wait FROM m JOIN rd ON "
  ++ "rd.id=m.id WHERE m.t IS NOT NULL AND rd.t>=m.t), batch AS (SELECT station, r, count(*) AS k FROM "
  ++ "got GROUP BY station, r), busy AS (SELECT b.station, b.r, b.k, (SELECT min(x) FROM (SELECT s.t AS x "
  ++ "FROM m s WHERE s.sender=b.station AND s.t>b.r UNION ALL SELECT o.r FROM batch o WHERE "
  ++ "o.station=b.station AND o.r>b.r UNION ALL SELECT e.t1 FROM run e WHERE e.session=b.station AND "
  ++ "e.t0<=b.r AND e.t1>b.r))-b.r AS span FROM batch b), svc AS (SELECT g.station, g.id, b.span/b.k AS s "
  ++ "FROM got g JOIN busy b ON b.station=g.station AND b.r=g.r WHERE b.span IS NOT NULL)"

# Principle 6. Each recipient's reading is a station. Arrivals are the messages
# addressed to it, in commit order; E[A] and c_a^2 come from the gaps between
# successive commits, E[S] and c_s^2 from the service times above. The
# utilization is the share of the station's observed span that it spent in
# service: its summed service spans over the seconds from its first arrival to
# the later of its last arrival and the end of its last service span. A read
# takes every waiting message at once, so the wait of a message is the time to
# the reader's next read. For arrivals at instants independent of the reads,
# the mean of that time is the residual of the read cycle, E[G^2]/(2 E[G]) over
# the gaps G between successive read batches (the vacation term of Fuhrmann and
# Cooper 1985). The measured wait is commit to first read. It is also given
# apart for the messages committed while the recipient had a run (a recorded
# run, or a `running` execution change with no later change) and for the rest.
def stations_sql() -> String:
  "WITH " ++ times_cte() ++ ", " ++ runs_cte() ++ ", " ++ service_cte()
  ++ ", arr AS (SELECT recipient AS station, t, t-lag(t) OVER (PARTITION BY recipient ORDER BY t, seq) AS "
  ++ "gap FROM m WHERE t IS NOT NULL), ast AS (SELECT station, count(*) AS arrivals, avg(gap) AS ea, "
  ++ "avg(gap*gap) AS ea2, min(t) AS first, max(t) AS last FROM arr GROUP BY station), sst AS (SELECT "
  ++ "station, count(*) AS served, avg(s) AS es, avg(s*s) AS es2 FROM svc GROUP BY station), bst AS (SELECT "
  ++ "station, sum(span) AS held, max(r+span) AS until FROM busy WHERE span IS NOT NULL GROUP BY station), "
  ++ "cyc AS (SELECT station, r-lag(r) OVER (PARTITION BY station ORDER BY r) AS g FROM batch), cst AS "
  ++ "(SELECT station, count(*) AS batches, avg(g) AS eg, avg(g*g) AS eg2 FROM cyc GROUP BY station), live "
  ++ "AS (SELECT e.session, e.t AS t0 FROM ex e WHERE e.summary LIKE 'running%' AND NOT EXISTS(SELECT 1 FROM "
  ++ "ex n WHERE n.session=e.session AND n.cid>e.cid)), sp AS (SELECT g.station, g.wait, (EXISTS(SELECT 1 "
  ++ "FROM run e WHERE e.session=g.station AND e.t0<=g.t AND e.t1>g.t) OR EXISTS(SELECT 1 FROM live l WHERE "
  ++ "l.session=g.station AND l.t0<=g.t)) AS inrun FROM got g), pst AS (SELECT station, count(*) AS n, "
  ++ "sum(inrun) AS nin, avg(CASE WHEN inrun THEN wait END) AS win, avg(CASE WHEN NOT inrun THEN wait END) "
  ++ "AS wout FROM sp GROUP BY station), wo AS (SELECT station, wait, row_number() OVER "
  ++ "(PARTITION BY station ORDER BY wait) AS rn, count(*) OVER (PARTITION BY station) AS n FROM got), st "
  ++ "AS (SELECT a.station, a.arrivals, a.ea, CASE WHEN a.ea>0 THEN a.ea2/(a.ea*a.ea)-1 END AS ca2, "
  ++ "coalesce(s.served,0) AS served, s.es, CASE WHEN s.es>0 THEN s.es2/(s.es*s.es)-1 END AS cs2, CASE "
  ++ "WHEN max(a.last,coalesce(b.until,a.last))>a.first THEN "
  ++ "coalesce(b.held,0)/(max(a.last,coalesce(b.until,a.last))-a.first) END AS rho, coalesce(c.batches,0) "
  ++ "AS batches, c.eg, CASE WHEN c.eg>0 THEN c.eg2/(2*c.eg) END AS cw, coalesce(p.n,0) AS nread, "
  ++ "coalesce(p.nin,0) AS nin, p.win, p.wout, (SELECT avg(wait) FROM got g WHERE g.station=a.station) AS "
  ++ "wmean, (SELECT wait FROM wo WHERE wo.station=a.station AND wo.rn=(wo.n+1)/2) AS wmed FROM ast a "
  ++ "LEFT JOIN sst s ON s.station=a.station LEFT JOIN bst b ON b.station=a.station LEFT JOIN cst c ON "
  ++ "c.station=a.station LEFT JOIN pst p ON p.station=a.station) SELECT json_object('stations', json((SELECT "
  ++ "json_group_array(json_object('station', station, 'arrivals', arrivals, 'arrivalsPerHour', CASE WHEN "
  ++ "ea>0 THEN round(3600.0/ea,3) END, 'interarrivalSecondsMean', round(ea,1), 'interarrivalScv', "
  ++ "round(ca2,4), 'served', served, 'serviceSecondsMean', round(es,1), 'serviceScv', round(cs2,4), "
  ++ "'utilization', round(rho,4), 'read', nread, 'unread', arrivals-nread, 'readBatches', batches, "
  ++ "'readCycleSecondsMean', round(eg,1), 'readCycleWaitSeconds', round(cw,1), 'arrivalsInRun', nin, "
  ++ "'waitSecondsMeanInRun', round(win,1), 'arrivalsOutsideRun', nread-nin, 'waitSecondsMeanOutsideRun', "
  ++ "round(wout,1), 'waitSecondsMean', round(wmean,1), "
  ++ "'waitSecondsMedian', round(wmed,1))) FROM (SELECT * FROM st ORDER BY station)))) AS measure;"

# Principle 5. Accepted work per window (confirmations) against the number of
# sessions with a run in that window. Gunther's universal scalability law in
# its linear form N/X = a + b(N-1) + cN(N-1), fitted by least squares over the
# windows with a running session and accepted work; lambda = 1/a, alpha = b/a,
# beta = c/a, N* = sqrt((1-alpha)/beta). Three unknowns need three distinct N.
# The window starts at the first run and its length is the caller's argument.
def scalability_sql(+window: String) -> String:
  "WITH " ++ times_cte() ++ ", " ++ runs_cte()
  ++ ", lim AS (SELECT (SELECT min(t0) FROM run) AS lo, max(coalesce((SELECT max(t1) FROM run),0), "
  ++ "coalesce((SELECT max(t) FROM conf),0)) AS hi), win(i) AS (SELECT 0 FROM lim WHERE lo IS NOT NULL "
  ++ "UNION ALL SELECT i+1 FROM win, lim WHERE lo+(i+1)*" ++ window ++ "<=hi), pt AS (SELECT i, lo+i*" ++ window
  ++ " AS ws, (SELECT count(DISTINCT session) FROM run WHERE t0<lo+(i+1)*" ++ window ++ " AND t1>lo+i*" ++ window
  ++ ") AS n, (SELECT count(*) FROM conf WHERE conf.t>=lo+i*" ++ window ++ " AND conf.t<lo+(i+1)*" ++ window
  ++ ") AS done FROM win, lim), fp AS (SELECT n, n*1.0/(done*3600.0/" ++ window
  ++ ") AS y, n-1.0 AS x1, n*(n-1.0) AS x2 FROM pt WHERE n>0 AND done>0), sm AS (SELECT count(*) AS s00, "
  ++ "count(DISTINCT n) AS levels, sum(x1) AS s01, sum(x2) AS s02, sum(x1*x1) AS s11, sum(x1*x2) AS s12, "
  ++ "sum(x2*x2) AS s22, sum(y) AS t0, sum(x1*y) AS t1, sum(x2*y) AS t2 FROM fp), dt AS (SELECT *, "
  ++ "s00*(s11*s22-s12*s12)-s01*(s01*s22-s12*s02)+s02*(s01*s12-s11*s02) AS det FROM sm), co AS (SELECT "
  ++ "levels, s00, CASE WHEN levels>=3 THEN (t0*(s11*s22-s12*s12)-s01*(t1*s22-s12*t2)+s02*(t1*s12-s11*t2))/"
  ++ "det END AS a, CASE WHEN levels>=3 THEN (s00*(t1*s22-t2*s12)-t0*(s01*s22-s12*s02)+s02*(s01*t2-t1*s02))"
  ++ "/det END AS b, CASE WHEN levels>=3 THEN (s00*(s11*t2-s12*t1)-s01*(s01*t2-t1*s02)+t0*(s01*s12-s11*s02)"
  ++ ")/det END AS c FROM dt), nn AS (SELECT n FROM pt WHERE n>0 ORDER BY i DESC LIMIT 1), ev AS (SELECT "
  ++ "co.*, (SELECT n FROM nn) AS n, (SELECT sqrt(avg((y-(co.a+co.b*x1+co.c*x2))*(y-(co.a+co.b*x1+co.c*x2))"
  ++ ")) FROM fp) AS rms FROM co), xs AS (SELECT ev.*, n*1.0/(a+b*(n-1)+c*n*(n-1)) AS xn, "
  ++ "(n+1)*1.0/(a+b*n+c*(n+1)*n) AS xn1 FROM ev) SELECT json_object('windowSeconds', " ++ window
  ++ ", 'windows', (SELECT count(*) FROM pt WHERE n>0), 'fitted', s00, 'sessionCounts', levels, "
  ++ "'identified', json(CASE WHEN a IS NOT NULL THEN 'true' ELSE 'false' END), 'reason', CASE WHEN a IS "
  ++ "NULL THEN 'The fit has three unknowns and needs windows with accepted work at three distinct "
  ++ "session counts; the records give ' || levels || '.' END, 'lambdaPerHour', round(1.0/a,4), 'alpha', "
  ++ "round(b/a,6), 'beta', round(c/a,6), 'maxThroughputSessions', CASE WHEN c/a>0 AND b/a<1 THEN "
  ++ "round(sqrt((1-b/a)/(c/a)),2) END, 'atSessions', n, 'throughputPerHour', round(xn,4), 'gainPerHour', "
  ++ "round(xn1-xn,4), 'residualRms', round(rms,4), 'points', json((SELECT "
  ++ "json_group_array(json_object('start', strftime('%Y-%m-%dT%H:%M:%fZ', ws/86400.0), 'sessions', n, "
  ++ "'accepted', done)) FROM (SELECT * FROM pt ORDER BY i)))) AS measure FROM xs;"

# Principle 8. Per route (harness and model) and overall: M is run seconds per
# abnormal end, delta the mean seconds from completion request to confirmation,
# and Young (1974) tau* = sqrt(2 delta M). An assignment is a task or
# task-assignment message; it succeeds when its recipient receives a completion
# confirmation before its next assignment, and it fails when a next assignment
# or a stop of the recipient comes first. Assignments still open are left out.
# Ended assignments are grouped by duration in powers of two seconds.
def checkpoint_sql() -> String:
  "WITH " ++ times_cte() ++ ", " ++ runs_cte()
  ++ ", asg AS (SELECT a.seq, a.recipient AS session, a.t, (SELECT min(c.t) FROM m c WHERE "
  ++ "c.recipient=a.recipient AND c.sender<>c.recipient AND c.kind='completion-confirmed' AND c.seq>a.seq "
  ++ "AND NOT EXISTS(SELECT 1 FROM m n WHERE n.recipient=a.recipient AND n.kind IN "
  ++ "('task','task-assignment') AND n.seq>a.seq AND n.seq<c.seq)) AS ok, (SELECT min(x) FROM (SELECT n.t "
  ++ "AS x FROM m n WHERE n.recipient=a.recipient AND n.kind IN ('task','task-assignment') AND "
  ++ "n.seq>a.seq UNION ALL SELECT julianday(p.recorded_at)*86400.0 FROM native_changes p WHERE "
  ++ "p.entity='stop' AND p.operation='insert' AND p.entity_id=a.recipient AND "
  ++ "julianday(p.recorded_at)*86400.0>a.t)) AS lost FROM m a WHERE a.kind IN ('task','task-assignment') "
  ++ "AND a.t IS NOT NULL), done AS (SELECT session, CASE WHEN ok IS NOT NULL THEN 1 ELSE 0 END AS "
  ++ "success, coalesce(ok,lost)-t AS d FROM asg WHERE coalesce(ok,lost) IS NOT NULL), bk AS (SELECT "
  ++ "session, success, CAST(floor(log2(max(d,1.0))) AS INTEGER) AS k FROM done), g AS (SELECT DISTINCT "
  ++ "harness, model FROM sessions UNION ALL SELECT NULL, NULL), rs AS (SELECT g.harness, g.model, "
  ++ "(SELECT count(*) FROM run r JOIN sessions s ON s.id=r.session WHERE g.harness IS NULL OR "
  ++ "(s.harness=g.harness AND s.model=g.model)) AS runs, (SELECT sum(r.seconds) FROM run r JOIN sessions "
  ++ "s ON s.id=r.session WHERE g.harness IS NULL OR (s.harness=g.harness AND s.model=g.model)) AS secs, "
  ++ "(SELECT count(*) FROM run r JOIN sessions s ON s.id=r.session WHERE r.status<>'exit 0' AND "
  ++ "(g.harness IS NULL OR (s.harness=g.harness AND s.model=g.model))) AS bad, (SELECT count(*) FROM "
  ++ "conf f JOIN sessions s ON s.id=f.session WHERE g.harness IS NULL OR (s.harness=g.harness AND "
  ++ "s.model=g.model)) AS confirmed, (SELECT avg(f.d) FROM conf f JOIN sessions s ON s.id=f.session "
  ++ "WHERE g.harness IS NULL OR (s.harness=g.harness AND s.model=g.model)) AS delta, (SELECT "
  ++ "json_group_array(json_object('fromSeconds', 1<<k, 'toSeconds', 1<<(k+1), 'ended', n, 'confirmed', "
  ++ "ok, 'share', round(ok*1.0/n,4))) FROM (SELECT k, count(*) AS n, sum(success) AS ok FROM bk JOIN "
  ++ "sessions s ON s.id=bk.session WHERE g.harness IS NULL OR (s.harness=g.harness AND s.model=g.model) "
  ++ "GROUP BY k ORDER BY k)) AS buckets FROM g), rv AS (SELECT *, CASE WHEN bad>0 THEN secs/bad END AS "
  ++ "mtbf FROM rs) SELECT json_object('routes', json((SELECT json_group_array(json_object('harness', "
  ++ "harness, 'model', model, 'runs', runs, 'runSeconds', round(coalesce(secs,0)), 'abnormalEnds', bad, "
  ++ "'secondsPerAbnormalEnd', round(mtbf), 'confirmations', confirmed, 'confirmSecondsMean', "
  ++ "round(delta,1), 'checkpointSeconds', round(sqrt(2*delta*mtbf)), 'assignments', json(buckets))) FROM "
  ++ "(SELECT * FROM rv WHERE harness IS NOT NULL AND (runs>0 OR confirmed>0 OR buckets<>'[]') ORDER BY "
  ++ "harness, model))), 'overall', json((SELECT json_object('runs', runs, 'runSeconds', "
  ++ "round(coalesce(secs,0)), 'abnormalEnds', bad, 'secondsPerAbnormalEnd', round(mtbf), "
  ++ "'confirmations', confirmed, 'confirmSecondsMean', round(delta,1), 'checkpointSeconds', "
  ++ "round(sqrt(2*delta*mtbf)), 'assignments', json(buckets)) FROM rv WHERE harness IS NULL))) AS " ++ "measure;"

# Principle 17. Per Conductor (a session that is the parent of another): its
# Players' demands on it (their questions, blocked notices and completion
# requests to it) per Player running hour q, its mean service hours per demand h
# (service as defined above), and Garicano's span 1/(h q): the Player running
# hours that one hour of the Conductor's service of demands carried.
def delegation_sql() -> String:
  "WITH " ++ times_cte() ++ ", " ++ runs_cte() ++ ", " ++ service_cte()
  ++ ", con AS (SELECT DISTINCT parent AS id FROM sessions WHERE parent IS NOT NULL), pl AS (SELECT "
  ++ "s.parent AS conductor, s.id AS player FROM sessions s WHERE s.parent IS NOT NULL), dem AS (SELECT "
  ++ "p.conductor, m.id FROM pl p JOIN m ON m.sender=p.player AND m.recipient=p.conductor AND m.kind IN "
  ++ "('question','blocked','completion-request')), d AS (SELECT c.id AS conductor, (SELECT count(*) FROM pl WHERE "
  ++ "pl.conductor=c.id) AS players, (SELECT coalesce(sum(r.seconds),0) FROM run r JOIN pl ON "
  ++ "pl.player=r.session WHERE pl.conductor=c.id) AS prs, (SELECT count(*) FROM dem WHERE "
  ++ "dem.conductor=c.id) AS demands, (SELECT count(*) FROM dem JOIN svc ON svc.id=dem.id AND "
  ++ "svc.station=dem.conductor WHERE dem.conductor=c.id) AS served, (SELECT avg(svc.s) FROM dem JOIN svc "
  ++ "ON svc.id=dem.id AND svc.station=dem.conductor WHERE dem.conductor=c.id) AS hs FROM con c), dq AS "
  ++ "(SELECT *, CASE WHEN prs>0 THEN demands*3600.0/prs END AS q, hs/3600.0 AS h FROM d) SELECT "
  ++ "json_object('conductors', json((SELECT json_group_array(json_object('conductor', conductor, "
  ++ "'players', players, 'playerRunHours', round(prs/3600.0,4), 'demands', demands, "
  ++ "'demandsPerPlayerHour', round(q,4), 'servedDemands', served, 'hoursPerDemand', "
  ++ "round(h,6), 'span', CASE WHEN h>0 AND q>0 THEN round(1.0/(h*q),2) END)) FROM (SELECT * FROM dq "
  ++ "ORDER BY conductor)))) AS measure;"

# Principle 6 and the critical path (Kelley and Walker 1959; the overall
# planning method of Hua 1965). The path of a completion request of a session
# that has Players. Sequence orders the messages, and messages a session sends
# itself are left out. A message's instant is its commit time in whole
# milliseconds; a message without a commit record, or with a commit time
# earlier than that of a message before it, takes the latest commit time
# before it, and adjustedInstants counts those messages. The assignment is the
# latest task or task-assignment message to the session before the request.
# The last Player request is the latest completion request that one of its
# Players sent it between the assignment and the request, and the dispatch is
# the latest task or task-assignment message the session sent that Player
# between the assignment and that request; dispatches counts those messages,
# and with more than one the seconds before the dispatch hold the Player's
# earlier rounds. A message is received at its
# earliest recorded read or at its recipient's next message to its sender that
# is not a report, whichever is earlier, and no later than the next instant of
# the path. Between the dispatch's receipt and the last Player request, a wait
# opens at a question, blocked notice or completion request of that Player to
# the session when none is open, and closes at the session's next message to
# the Player or at the last Player request. The wait seconds are the sum of
# the waits, in which the session owed the Player a message; the record does
# not say whether the Player worked in them. The Player seconds are the rest.
# The seven segments are whole milliseconds and sum to the seconds from the
# assignment to the request. The record does not say which Player's work a
# request used. The read takes the request to have waited for every Player's
# last request; under that reading the slack of another Player is the seconds
# from its own latest completion request in the span to the last Player
# request. Requests with no assignment before them, with no Player request in
# their span, and with no dispatch of the last Player in their span are
# counted apart.
def path_sql() -> String:
  "WITH "
  ++ times_cte()
  ++ ", mi AS MATERIALIZED (SELECT seq, id, sender, recipient, kind, tms, max(tms) OVER (ORDER BY seq "
  ++ "ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS ti FROM (SELECT seq, id, sender, recipient, "
  ++ "kind, CAST(round(t*1000.0) AS INTEGER) AS tms FROM m)), ri AS MATERIALIZED (SELECT id, "
  ++ "CAST(round(t*1000.0) AS INTEGER) AS t FROM rd), asg AS MATERIALIZED (SELECT seq, id, sender, "
  ++ "recipient, ti AS t FROM mi WHERE kind IN ('task','task-assignment') AND sender<>recipient AND ti IS "
  ++ "NOT NULL), req AS MATERIALIZED (SELECT seq, id, sender, recipient, ti AS t FROM mi WHERE "
  ++ "kind='completion-request' AND sender<>recipient AND ti IS NOT NULL), p0 AS (SELECT r.sender AS "
  ++ "session, r.id AS request, r.seq AS rseq, r.t AS tr, (SELECT a.seq FROM asg a WHERE "
  ++ "a.recipient=r.sender AND a.seq<r.seq ORDER BY a.seq DESC LIMIT 1) AS aseq FROM req r WHERE "
  ++ "EXISTS(SELECT 1 FROM sessions s WHERE s.parent=r.sender)), p1 AS (SELECT p.*, (SELECT l.seq FROM "
  ++ "req l JOIN sessions s ON s.id=l.sender WHERE s.parent=p.session AND l.recipient=p.session AND "
  ++ "l.seq>p.aseq AND l.seq<p.rseq ORDER BY l.seq DESC LIMIT 1) AS lseq FROM p0 p WHERE p.aseq IS NOT "
  ++ "NULL), p2 AS (SELECT p.*, l.sender AS player, l.id AS lid, l.t AS tl, (SELECT d.seq FROM asg d "
  ++ "WHERE d.recipient=l.sender AND d.sender=p.session AND d.seq>p.aseq AND d.seq<l.seq ORDER BY d.seq "
  ++ "DESC LIMIT 1) AS dseq FROM p1 p JOIN req l ON l.seq=p.lseq), p3 AS (SELECT p.*, a.id AS aid, a.t AS "
  ++ "t0, d.id AS did, d.t AS td, (SELECT ri.t FROM ri WHERE ri.id=a.id) AS ra, (SELECT min(x.ti) FROM mi "
  ++ "x WHERE x.sender=p.session AND x.recipient=a.sender AND x.kind<>'report' AND x.seq>p.aseq AND "
  ++ "x.seq<p.rseq) AS xa, (SELECT ri.t FROM ri WHERE ri.id=d.id) AS rdd, (SELECT min(x.ti) FROM mi x "
  ++ "WHERE x.sender=p.player AND x.recipient=p.session AND x.kind<>'report' AND x.seq>p.dseq AND "
  ++ "x.seq<=p.lseq) AS xd, (SELECT ri.t FROM ri WHERE ri.id=p.lid) AS rl, (SELECT min(x.ti) FROM mi x "
  ++ "WHERE x.sender=p.session AND x.recipient=p.player AND x.kind<>'report' AND x.seq>p.lseq AND "
  ++ "x.seq<p.rseq) AS xl, (SELECT count(*) FROM asg x WHERE x.sender=p.session AND x.recipient=p.player "
  ++ "AND x.seq>p.aseq AND x.seq<p.lseq) AS nd FROM p2 p JOIN asg a ON a.seq=p.aseq JOIN asg d ON "
  ++ "d.seq=p.dseq), p4 AS MATERIALIZED (SELECT *, max(t0,min(coalesce(ra,td),coalesce(xa,td),td)) AS t1, "
  ++ "max(td,min(coalesce(rdd,tl),coalesce(xd,tl),tl)) AS t3, "
  ++ "max(tl,min(coalesce(rl,tr),coalesce(xl,tr),tr)) AS t5 FROM p3), ev AS (SELECT p.rseq, p.tl, x.seq, "
  ++ "x.ti, x.sender=p.session AS fromc FROM p4 p JOIN mi x ON x.seq>p.dseq AND x.seq<p.lseq AND "
  ++ "(x.sender=p.player AND x.recipient=p.session AND x.kind IN "
  ++ "('question','blocked','completion-request') OR x.sender=p.session AND x.recipient=p.player)), evl "
  ++ "AS (SELECT rseq, tl, ti, fromc, lag(fromc,1,1) OVER (PARTITION BY rseq ORDER BY seq) AS prev, "
  ++ "min(CASE WHEN fromc THEN ti END) OVER (PARTITION BY rseq ORDER BY seq DESC ROWS BETWEEN UNBOUNDED "
  ++ "PRECEDING AND 1 PRECEDING) AS nxt FROM ev), ans AS (SELECT rseq, count(*) AS n, "
  ++ "sum(coalesce(nxt,tl)-ti) AS s FROM evl WHERE NOT fromc AND prev GROUP BY rseq), p7 AS (SELECT p4.*, "
  ++ "coalesce(ans.n,0) AS wn, coalesce(ans.s,0) AS ws FROM p4 LEFT JOIN ans ON ans.rseq=p4.rseq) SELECT "
  ++ "json_object('paths', json((SELECT coalesce(json_group_array(json_object('session', session, "
  ++ "'request', request, 'assignment', aid, 'player', player, 'dispatch', did, 'dispatches', nd, "
  ++ "'playerRequest', lid, 'seconds', (tr-t0)/1000.0, 'assignmentUnreadSeconds', (t1-t0)/1000.0, "
  ++ "'beforeDispatchSeconds', (td-t1)/1000.0, 'dispatchUnreadSeconds', (t3-td)/1000.0, 'playerSeconds', "
  ++ "(tl-t3-ws)/1000.0, 'waits', wn, 'waitSeconds', ws/1000.0, 'resultUnreadSeconds', (t5-tl)/1000.0, "
  ++ "'afterLastResultSeconds', (tr-t5)/1000.0, 'slack', json((SELECT "
  ++ "coalesce(json_group_array(json_object('player', x.player, 'seconds', x.ms/1000.0)),json('[]')) FROM "
  ++ "(SELECT o.sender AS player, p6.tl-max(o.t) AS ms FROM req o JOIN sessions s ON s.id=o.sender WHERE "
  ++ "s.parent=p6.session AND o.recipient=p6.session AND o.sender<>p6.player AND o.seq>p6.aseq AND "
  ++ "o.seq<p6.rseq GROUP BY o.sender ORDER BY o.sender) x)))),json('[]')) FROM (SELECT * FROM p7 ORDER "
  ++ "BY rseq) p6)), 'withoutPlayerRequest', (SELECT count(*) FROM p1 WHERE lseq IS NULL), "
  ++ "'withoutAssignment', (SELECT count(*) FROM p0 WHERE aseq IS NULL), 'withoutDispatch', (SELECT "
  ++ "count(*) FROM p2 WHERE dseq IS NULL), 'adjustedInstants', (SELECT count(*) FROM mi WHERE tms IS "
  ++ "NULL OR tms<ti)) AS measure;"

# Principle 12. Per route (harness and model of the sender) that sent one,
# and overall: the completion requests to another session, how many were
# confirmed, how many were returned and how many are open. A request is
# confirmed by a later completion-confirmed message to its sender whose body
# is the request. A request without one is returned when its sender later sent
# another completion request or later received guidance from another session,
# whatever the reason, and it is open otherwise. A repeated request therefore
# counts as a return of the one before it, and a request followed only by new
# work is open. The yield is the confirmed share of the confirmed and returned
# requests, with Wilson's (1927) interval at the 0.975 quantile of the
# standard normal distribution; the interval takes the requests as independent
# trials, which repeated requests of one sender are not. senders counts the
# sessions that sent a request and firstConfirmed those whose first request
# was confirmed.
def normal_quantile() -> String:
  "1.959963984540054"

def yield_fields() -> String:
  "'requests', requests, 'confirmed', k, 'returned', returned, 'open', requests-k-returned, 'yield', "
  ++ "round(p,4), 'yieldLow', round(max(0.0,(p+z*z/(2*n)-z*sqrt(p*(1-p)/n+z*z/(4.0*n*n)))/(1+z*z/n)),4), "
  ++ "'yieldHigh', round(min(1.0,(p+z*z/(2*n)+z*sqrt(p*(1-p)/n+z*z/(4.0*n*n)))/(1+z*z/n)),4), "
  ++ "'requestsPerConfirmation', CASE WHEN k>0 THEN round(n*1.0/k,4) END, 'senders', senders, "
  ++ "'firstConfirmed', firstok"

def yield_sql() -> String:
  "WITH req AS MATERIALIZED (SELECT r.seq, r.id, r.sender FROM messages r WHERE "
  ++ "r.kind='completion-request' AND r.sender<>r.recipient), conf AS MATERIALIZED (SELECT c.body, "
  ++ "c.recipient, max(c.seq) AS seq FROM messages c WHERE c.kind='completion-confirmed' AND "
  ++ "c.sender<>c.recipient GROUP BY c.body, c.recipient), sig AS MATERIALIZED (SELECT s, max(q) AS q "
  ++ "FROM (SELECT sender AS s, max(seq) AS q FROM req GROUP BY sender UNION ALL SELECT recipient, "
  ++ "max(seq) FROM messages WHERE kind='guidance' AND sender<>recipient GROUP BY recipient) GROUP BY s), "
  ++ "fst AS MATERIALIZED (SELECT sender, min(seq) AS q FROM req GROUP BY sender), st AS MATERIALIZED "
  ++ "(SELECT r.sender, coalesce(c.seq>r.seq,0) AS ok, coalesce(g.q>r.seq,0) AS later, r.seq=f.q AS first "
  ++ "FROM req r LEFT JOIN conf c ON c.body=r.id AND c.recipient=r.sender LEFT JOIN sig g ON g.s=r.sender "
  ++ "JOIN fst f ON f.sender=r.sender), c AS (SELECT 0 AS whole, s.harness, s.model, count(*) AS "
  ++ "requests, sum(st.ok) AS k, sum(NOT st.ok AND st.later) AS returned, sum(st.first) AS senders, "
  ++ "sum(st.first AND st.ok) AS firstok FROM st JOIN sessions s ON s.id=st.sender GROUP BY s.harness, "
  ++ "s.model UNION ALL SELECT 1, NULL, NULL, count(*), coalesce(sum(ok),0), coalesce(sum(NOT ok AND "
  ++ "later),0), coalesce(sum(first),0), coalesce(sum(first AND ok),0) FROM st), w AS (SELECT *, "
  ++ "k+returned AS n, "
  ++ normal_quantile()
  ++ " AS z FROM c), v AS (SELECT *, CASE WHEN n>0 THEN k*1.0/n END AS p FROM w) SELECT "
  ++ "json_object('routes', json((SELECT coalesce(json_group_array(json_object('harness', harness, "
  ++ "'model', model, "
  ++ yield_fields()
  ++ ")),json('[]')) FROM (SELECT * FROM v WHERE whole=0 ORDER BY harness, model))), 'overall', "
  ++ "json((SELECT json_object("
  ++ yield_fields()
  ++ ") FROM v WHERE whole=1))) AS measure;"

# A session holds work while its assignment is open and it has no starting or
# running execution.
def held_sql(+session: String) -> String:
  "(" ++ C.task_open_sql(session) ++ " AND NOT EXISTS(SELECT 1 FROM executions held_run WHERE held_run.session=" ++ session ++ " AND held_run.phase IN ('starting','running')))"

# Principle 7. Each recipient's open requests (the measure read's definition)
# in descending cost of delay divided by expected service time (Smith 1956; the
# c-mu rule). The cost of delay is the number of sessions the request holds:
# its sender when the sender holds work, plus each worker of the sender that
# holds work. The expected service time is the recipient's median answer time
# for the request kind. Requests without an expected service time follow, in
# sequence order.
def order_sql() -> String:
  "WITH " ++ times_cte()
  ++ ", ask AS (SELECT a.seq, a.id, a.sender, a.recipient, a.kind, a.t, (SELECT min(b.t) FROM m b WHERE "
  ++ "b.sender=a.recipient AND b.recipient=a.sender AND b.seq>a.seq) AS answered FROM m a WHERE a.kind IN "
  ++ "('question','blocked','completion-request')), wait AS (SELECT recipient, kind, answered-t AS "
  ++ "seconds, row_number() OVER (PARTITION BY recipient, kind ORDER BY answered-t) AS rn, count(*) OVER "
  ++ "(PARTITION BY recipient, kind) AS n FROM ask WHERE answered IS NOT NULL AND t IS NOT NULL), op AS "
  ++ "(SELECT k.seq, k.id, k.sender, k.recipient, k.kind, k.t, CASE WHEN " ++ held_sql("k.sender")
  ++ " THEN 1 ELSE 0 END+(SELECT count(*) FROM sessions w WHERE w.parent=k.sender AND " ++ held_sql("w.id")
  ++ ") AS cost, (SELECT x.seconds FROM wait x WHERE x.recipient=k.recipient AND x.kind=k.kind AND "
  ++ "x.rn=(x.n+1)/2) AS es FROM ask k WHERE k.answered IS NULL), oi AS (SELECT op.*, CASE WHEN es>0 THEN "
  ++ "cost/es END AS idx FROM op) SELECT json_object('recipients', json((SELECT "
  ++ "json_group_array(json_object('recipient', rc, 'requests', json((SELECT "
  ++ "json_group_array(json_object('sequence', seq, 'id', id, 'sender', sender, 'kind', kind, "
  ++ "'ageSeconds', round(julianday('now')*86400.0-t), 'costOfDelay', cost, 'expectedServiceSeconds', "
  ++ "round(es,1), 'index', round(idx,6))) FROM (SELECT * FROM oi WHERE oi.recipient=rc ORDER BY idx IS "
  ++ "NULL, idx DESC, seq))))) FROM (SELECT DISTINCT recipient AS rc FROM oi ORDER BY recipient)))) AS "
  ++ "measure;"

# Principle 3. Page (1954) cumulative sums per route, for the sequence of run
# ends (1 abnormal, 0 `exit 0`) and for the seconds from completion request to
# confirmation. The reference mean and the standard deviation come from the
# route's own sequence; values are standardized. The reference value k = 0.5
# and the decision interval h = 5, in standard deviations, are the design for
# detecting a shift of one standard deviation given by Montgomery, Introduction
# to Statistical Quality Control, section 9.1. The average run
# lengths use Siegmund's approximation, ARL = (exp(-2Db)+2Db-1)/(2D^2) per side
# with b = h + 1.166, combined over both sides.
def reference_value() -> String:
  "0.5"

def decision_interval() -> String:
  "5.0"

def siegmund_offset() -> String:
  "1.166"

def limits_sql() -> String:
  "WITH " ++ times_cte() ++ ", " ++ runs_cte()
  ++ ", v AS (SELECT s.harness, s.model, 'ends' AS series, CASE WHEN r.status<>'exit 0' THEN 1.0 ELSE 0.0 "
  ++ "END AS x, r.cid AS o FROM run r JOIN sessions s ON s.id=r.session UNION ALL SELECT s.harness, "
  ++ "s.model, 'confirmations', f.d, f.seq FROM conf f JOIN sessions s ON s.id=f.session), mu AS (SELECT "
  ++ "harness, model, series, count(*) AS n, avg(x) AS mean FROM v GROUP BY harness, model, series), sd "
  ++ "AS (SELECT mu.*, sqrt((SELECT avg((v.x-mu.mean)*(v.x-mu.mean)) FROM v WHERE v.harness=mu.harness "
  ++ "AND v.model=mu.model AND v.series=mu.series)) AS sd FROM mu), z AS (SELECT v.harness, v.model, "
  ++ "v.series, v.x, row_number() OVER (PARTITION BY v.harness, v.model, v.series ORDER BY v.o) AS rn, "
  ++ "CASE WHEN sd.sd>0 THEN (v.x-sd.mean)/sd.sd ELSE 0.0 END AS z FROM v JOIN sd ON sd.harness=v.harness "
  ++ "AND sd.model=v.model AND sd.series=v.series), cs(harness, model, series, rn, x, up, lo) AS (SELECT "
  ++ "harness, model, series, rn, x, max(0.0, z-" ++ reference_value() ++ "), max(0.0, -z-" ++ reference_value()
  ++ ") FROM z WHERE rn=1 UNION ALL SELECT z.harness, z.model, z.series, z.rn, z.x, max(0.0, cs.up+z.z-"
  ++ reference_value() ++ "), max(0.0, cs.lo-z.z-" ++ reference_value()
  ++ ") FROM cs JOIN z ON z.harness=cs.harness AND z.model=cs.model AND z.series=cs.series AND "
  ++ "z.rn=cs.rn+1), so AS (SELECT sd.*, (SELECT json_group_array(round(up,4)) FROM (SELECT up FROM cs "
  ++ "WHERE cs.harness=sd.harness AND cs.model=sd.model AND cs.series=sd.series ORDER BY rn)) AS ups, "
  ++ "(SELECT json_group_array(round(lo,4)) FROM (SELECT lo FROM cs WHERE cs.harness=sd.harness AND "
  ++ "cs.model=sd.model AND cs.series=sd.series ORDER BY rn)) AS los, (SELECT json_object('value', "
  ++ "round(x,4), 'upper', round(up,4), 'lower', round(lo,4), 'inside', json(CASE WHEN up<=" ++ decision_interval()
  ++ " AND lo<=" ++ decision_interval()
  ++ " THEN 'true' ELSE 'false' END)) FROM cs WHERE cs.harness=sd.harness AND cs.model=sd.model AND "
  ++ "cs.series=sd.series AND cs.rn=sd.n) AS latest FROM sd), sj AS (SELECT harness, model, series, "
  ++ "json_object('count', n, 'mean', round(mean,4), 'sd', round(sd,4), 'upper', json(ups), 'lower', "
  ++ "json(los), 'latest', json(latest)) AS j FROM so), arl AS (SELECT " ++ reference_value() ++ " AS k, "
  ++ decision_interval() ++ "+" ++ siegmund_offset() ++ " AS b) SELECT json_object('referenceValue', "
  ++ reference_value() ++ ", 'decisionInterval', " ++ decision_interval()
  ++ ", 'averageRunLengthInControl', (SELECT round(((exp(2*k*b)-2*k*b-1)/(2*k*k))/2,1) FROM arl), "
  ++ "'averageRunLengthOneSigmaShift', (SELECT round(1.0/(1.0/((exp(-2*(1-k)*b)+2*(1-k)*b-1)/(2*(1-k)*(1-k)"
  ++ "))+1.0/((exp(2*(1+k)*b)-2*(1+k)*b-1)/(2*(1+k)*(1+k)))),1) FROM arl), 'routes', json((SELECT "
  ++ "json_group_array(json_object('harness', harness, 'model', model, 'ends', json((SELECT j FROM sj "
  ++ "WHERE sj.harness=r.harness AND sj.model=r.model AND sj.series='ends')), 'confirmations', "
  ++ "json((SELECT j FROM sj WHERE sj.harness=r.harness AND sj.model=r.model AND "
  ++ "sj.series='confirmations')))) FROM (SELECT DISTINCT harness, model FROM so ORDER BY harness, model) "
  ++ "r))) AS measure;"

def show_result(+saved: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(Tx.trim_nl(saved)),
    IO.die(Unit,1,"No measurement was produced for this database."),
    IO.write(saved))

# Every measurement runs on the read-only connection.
def read(+db: String, query: String) -> IO(Unit):
  do IO<Unit>:
    saved : String <- IO.try(String,DB.Sql.read(db,query))
    show_result(saved)

def show(+db: String) -> IO(Unit):
  read(db,sql())

def usage() -> IO(Unit):
  IO.die(Unit,2,"Use measure, or measure stations|scalability [SECONDS]|checkpoint|delegation|order|limits|path|yield.")

def digits(text: String) -> Bool:
  match text:
    case SNil{}: True{}
    case SCon{head,rest}: Bool.and(Char.is_digit(head),digits(rest))

def nonzero(text: String) -> Bool:
  match text:
    case SNil{}: False{}
    case SCon{head,rest}: Bool.or(Bool.not(U32.is_eq(Char.to_u32(head),48)),nonzero(rest))

# A window length is a positive whole number of seconds.
def window_valid(+text: String) -> Bool:
  Bool.and(digits(text),nonzero(text))

def scalability(+db: String, +window: String) -> IO(Unit):
  Bool.pick(IO(Unit),window_valid(window),read(db,scalability_sql(window)),usage())

# The default window of the scalability fit is one hour, the unit of principle 5.
def topic(+db: String, +name: String) -> IO(Unit):
  match name:
    case "stations": read(db,stations_sql())
    case "scalability": scalability(db,"3600")
    case "checkpoint": read(db,checkpoint_sql())
    case "delegation": read(db,delegation_sql())
    case "order": read(db,order_sql())
    case "limits": read(db,limits_sql())
    case "path": read(db,path_sql())
    case "yield": read(db,yield_sql())
    case other: usage()

def topic_args(+db: String, +name: String, rest: List<String>) -> IO(Unit):
  match rest:
    case Nil{}: topic(db,name)
    case window <> Nil{}: Bool.pick(IO(Unit),String.eq(name,"scalability"),scalability(db,window),usage())
    case other: usage()

def execute(+db: String, session: String, args: List<String>) -> IO(Unit):
  match args:
    case Nil{}: show(db)
    case name <> rest: topic_args(db,name,rest)

law bare_measure_reads_the_summary:
  for +db: String
  for session: String
  {execute(db,session,Nil{}) == read(db,sql()) : IO(Unit)}

def bare_measure_reads_the_summary(db,session):
  {==}

law stations_read_the_station_query:
  for +db: String
  for session: String
  {execute(db,session,Con{"stations",Nil{}}) == read(db,stations_sql()) : IO(Unit)}

def stations_read_the_station_query(db,session):
  {==}

law scalability_defaults_to_an_hour:
  for +db: String
  for session: String
  {execute(db,session,Con{"scalability",Nil{}}) == read(db,scalability_sql("3600")) : IO(Unit)}

def scalability_defaults_to_an_hour(db,session):
  {==}

law scalability_takes_the_window_argument:
  for +db: String
  for session: String
  {execute(db,session,Con{"scalability",Con{"60",Nil{}}}) == read(db,scalability_sql("60")) : IO(Unit)}

def scalability_takes_the_window_argument(db,session):
  {==}

law a_zero_window_is_refused:
  for +db: String
  for session: String
  {execute(db,session,Con{"scalability",Con{"00",Nil{}}}) == usage() : IO(Unit)}

def a_zero_window_is_refused(db,session):
  {==}

law checkpoint_reads_the_checkpoint_query:
  for +db: String
  for session: String
  {execute(db,session,Con{"checkpoint",Nil{}}) == read(db,checkpoint_sql()) : IO(Unit)}

def checkpoint_reads_the_checkpoint_query(db,session):
  {==}

law delegation_reads_the_delegation_query:
  for +db: String
  for session: String
  {execute(db,session,Con{"delegation",Nil{}}) == read(db,delegation_sql()) : IO(Unit)}

def delegation_reads_the_delegation_query(db,session):
  {==}

law order_reads_the_order_query:
  for +db: String
  for session: String
  {execute(db,session,Con{"order",Nil{}}) == read(db,order_sql()) : IO(Unit)}

def order_reads_the_order_query(db,session):
  {==}

law limits_read_the_limit_query:
  for +db: String
  for session: String
  {execute(db,session,Con{"limits",Nil{}}) == read(db,limits_sql()) : IO(Unit)}

def limits_read_the_limit_query(db,session):
  {==}

law path_reads_the_path_query:
  for +db: String
  for session: String
  {execute(db,session,Con{"path",Nil{}}) == read(db,path_sql()) : IO(Unit)}

def path_reads_the_path_query(db,session):
  {==}

law yield_reads_the_yield_query:
  for +db: String
  for session: String
  {execute(db,session,Con{"yield",Nil{}}) == read(db,yield_sql()) : IO(Unit)}

def yield_reads_the_yield_query(db,session):
  {==}

law a_window_on_another_topic_is_refused:
  for +db: String
  for session: String
  {execute(db,session,Con{"stations",Con{"60",Nil{}}}) == usage() : IO(Unit)}

def a_window_on_another_topic_is_refused(db,session):
  {==}
