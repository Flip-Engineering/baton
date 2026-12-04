import Base

# `measure absence`: answer time of each recipient of requests by its own
# silence before the request.
#
# A request is a question, blocked notice or completion request whose sender
# is not its recipient. It is answered by the next message, by sequence, that
# its recipient sends to its sender; its wait runs from its commit to that
# answer's commit. A request without an answer is open. Its silence runs from
# the latest commit of any message its recipient sent before the request's
# commit to the request's commit; a request before the recipient's first sent
# message has none and is counted as withoutSilence.
#
# Per recipient, over its answered requests with a silence: the count, the
# quartiles of wait and silence, Spearman's rank correlation of silence and
# wait (average ranks for ties; null below three requests or when either has
# no spread), and the median wait of the requests at or below the recipient's
# own median silence and of those above it. A quartile is the value at
# position ceil(q*n) of the ascending order, counted from 1.
#
# Commit times are whole milliseconds from the first native_changes insert row
# of each message, so equal commits compare equal; output is in seconds. The
# CTE is a copy of the message part of times_cte() in measure.bend, because
# measure.bend imports this file.

# Message commit times (m.t) in milliseconds.
def commit_cte() -> String:
  "m AS (SELECT ms.seq, ms.sender, ms.recipient, ms.kind, (SELECT "
  ++ "CAST(round(julianday(c.recorded_at)*86400000.0) AS INTEGER) FROM native_changes c WHERE "
  ++ "c.entity='message' AND c.operation='insert' AND c.entity_id=ms.id ORDER BY c.change_id LIMIT 1) "
  ++ "AS t FROM messages ms)"

# Requests with their answer commit (at) and the recipient's last earlier
# commit (st).
def request_cte() -> String:
  "req AS (SELECT a.recipient, a.t, EXISTS(SELECT 1 FROM m b WHERE b.sender=a.recipient AND "
  ++ "b.recipient=a.sender AND b.seq>a.seq) AS answered, (SELECT b.t FROM m b WHERE "
  ++ "b.sender=a.recipient AND b.recipient=a.sender AND b.seq>a.seq ORDER BY b.seq LIMIT 1) AS at, "
  ++ "(SELECT max(s.t) FROM m s WHERE s.sender=a.recipient AND s.t<a.t) AS st FROM m a WHERE "
  ++ "a.kind IN ('question','blocked','completion-request') AND a.sender<>a.recipient), "
  ++ "cnt AS (SELECT recipient, count(*) AS requests, sum(answered) AS answered, "
  ++ "sum(NOT answered) AS open, sum(st IS NULL) AS nosilence FROM req GROUP BY recipient), "
  ++ "s AS (SELECT recipient, at-t AS wait, t-st AS silence FROM req WHERE answered AND "
  ++ "at IS NOT NULL AND st IS NOT NULL)"

# Quartiles of wait (qw) and silence (qz) at positions ceil(n/4), ceil(n/2)
# and ceil(3n/4).
def quartile_cte() -> String:
  "w AS (SELECT recipient, wait, row_number() OVER (PARTITION BY recipient ORDER BY wait) AS rn, "
  ++ "count(*) OVER (PARTITION BY recipient) AS n FROM s), "
  ++ "qw AS (SELECT recipient, max(n) AS n, max(CASE WHEN rn=(n+3)/4 THEN wait END) AS q1, "
  ++ "max(CASE WHEN rn=(n+1)/2 THEN wait END) AS q2, max(CASE WHEN rn=(3*n+3)/4 THEN wait END) AS q3 "
  ++ "FROM w GROUP BY recipient), "
  ++ "z AS (SELECT recipient, silence, row_number() OVER (PARTITION BY recipient ORDER BY silence) AS rn, "
  ++ "count(*) OVER (PARTITION BY recipient) AS n FROM s), "
  ++ "qz AS (SELECT recipient, max(CASE WHEN rn=(n+3)/4 THEN silence END) AS q1, "
  ++ "max(CASE WHEN rn=(n+1)/2 THEN silence END) AS q2, "
  ++ "max(CASE WHEN rn=(3*n+3)/4 THEN silence END) AS q3 FROM z GROUP BY recipient)"

# Average ranks (rank plus half the further ties) and the sums of Pearson's
# coefficient over them.
def rank_cte() -> String:
  "rk AS (SELECT recipient, rank() OVER (PARTITION BY recipient ORDER BY silence)"
  ++ "+(count(*) OVER (PARTITION BY recipient, silence)-1)/2.0 AS rs, "
  ++ "rank() OVER (PARTITION BY recipient ORDER BY wait)"
  ++ "+(count(*) OVER (PARTITION BY recipient, wait)-1)/2.0 AS rw FROM s), "
  ++ "mr AS (SELECT recipient, avg(rs) AS ms, avg(rw) AS mw FROM rk GROUP BY recipient), "
  ++ "co AS (SELECT k.recipient, sum((k.rs-r.ms)*(k.rw-r.mw)) AS sxy, sum((k.rs-r.ms)*(k.rs-r.ms)) AS sxx, "
  ++ "sum((k.rw-r.mw)*(k.rw-r.mw)) AS syy FROM rk k JOIN mr r ON r.recipient=k.recipient "
  ++ "GROUP BY k.recipient)"

# Median wait and count of the requests at or below (above=0) and above
# (above=1) the recipient's median silence.
def split_cte() -> String:
  "sd AS (SELECT s.recipient, s.wait, s.silence>q.q2 AS above FROM s JOIN qz q ON q.recipient=s.recipient), "
  ++ "sg AS (SELECT recipient, above, wait, row_number() OVER (PARTITION BY recipient, above ORDER BY wait) "
  ++ "AS rn, count(*) OVER (PARTITION BY recipient, above) AS n FROM sd), "
  ++ "gm AS (SELECT recipient, above, max(n) AS n, max(CASE WHEN rn=(n+1)/2 THEN wait END) AS med "
  ++ "FROM sg GROUP BY recipient, above)"

def row_json() -> String:
  "json_object('recipient', c.recipient, 'requests', c.requests, 'answered', c.answered, "
  ++ "'open', c.open, 'withoutSilence', c.nosilence, 'answeredWithSilence', coalesce(w.n,0), "
  ++ "'waitSeconds', json_object('q1', w.q1/1000.0, 'median', w.q2/1000.0, 'q3', w.q3/1000.0), "
  ++ "'silenceSeconds', json_object('q1', z.q1/1000.0, 'median', z.q2/1000.0, 'q3', z.q3/1000.0), "
  ++ "'spearman', CASE WHEN w.n>=3 AND o.sxx>0 AND o.syy>0 THEN round(o.sxy/sqrt(o.sxx*o.syy),4) END, "
  ++ "'atOrBelowMedianSilence', json_object('requests', coalesce(lo.n,0), 'waitSecondsMedian', lo.med/1000.0), "
  ++ "'aboveMedianSilence', json_object('requests', coalesce(hi.n,0), 'waitSecondsMedian', hi.med/1000.0)) "
  ++ "AS j"

def sql() -> String:
  "WITH " ++ commit_cte() ++ ", " ++ request_cte() ++ ", " ++ quartile_cte() ++ ", " ++ rank_cte()
  ++ ", " ++ split_cte() ++ " SELECT json_object('recipients', json((SELECT json_group_array(json(j)) "
  ++ "FROM (SELECT " ++ row_json() ++ " FROM cnt c LEFT JOIN qw w ON w.recipient=c.recipient "
  ++ "LEFT JOIN qz z ON z.recipient=c.recipient LEFT JOIN co o ON o.recipient=c.recipient "
  ++ "LEFT JOIN gm lo ON lo.recipient=c.recipient AND lo.above=0 "
  ++ "LEFT JOIN gm hi ON hi.recipient=c.recipient AND hi.above=1 ORDER BY c.recipient)))) AS measure;"
