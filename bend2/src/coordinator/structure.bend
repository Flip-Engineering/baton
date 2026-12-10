import Base
import ../host/sqlite.bend as DB
import ../host/files.bend as F
import ../git/process.bend as Git
import ../git/types.bend as T
import ../git/text.bend as Tx

# The structure read: the co-change matrix of the caller's repository, its
# clusters, the cost of a proposed division of the files into assignments, and
# the overlap of the Players' changes. Everything is derived at read time from
# Git and the session records; the read stores nothing.
#
# The matrix comes from `git log --no-merges --name-only` over HEAD (or
# REVISION..HEAD) and counts only paths in HEAD's tree. A commit that changes n
# counted files gives each of its n(n-1)/2 file pairs the weight 2/(n(n-1)), so
# every commit with two or more counted files contributes one unit in total.
# The clusters maximize modularity by greedy agglomeration (Clauset, Newman and
# Moore 2004; Newman 2006): starting from one cluster per file, the pair of
# clusters whose merge raises modularity most is merged, and merging stops when
# no merge raises it. The SQL runs in an in-memory SQLite database; the log
# reaches it from a spool file beside the coordination database as parameter 1.

def usage() -> String:
  "Use structure cochange [--since REVISION], structure partition [--since REVISION] (--clusters | NAME=PATH[,PATH...] ...) or structure overlap."

# A SQL text literal.
def quote_char(+head: Char, tail: String, hit: Bool) -> String:
  match hit:
    case True{}: SCon{head,SCon{head,tail}}
    case False{}: SCon{head,tail}

def quoted(s: String) -> String:
  match s:
    case SNil{}: ""
    case SCon{+h, tail}: quote_char(h,quoted(tail),Char.is_eq(h,Char.from_u32(39)))

def lit(s: String) -> String:
  "'" ++ quoted(s) ++ "'"

# The lines of a text expression as json_each rows, in order (key, value).
# Git quotes every path that holds a control character, a quote or a
# backslash, so the escapes below make the whole text one JSON array.
def lines(text: String) -> String:
  "json_each('[\"' || replace(replace(replace(replace(replace(replace(" ++ text ++ ",'\\','\\\\'),'\"','\\\"'),char(9),'\\t'),char(13),'\\r'),char(1),'\\u0001'),char(10),'\",\"') || '\"]')"

# Commits (c) and the counted paths each changed; per-commit file counts,
# per-file commit counts and the weighted file pairs.
def matrix_sql() -> String:
  "CREATE TABLE line(n INTEGER PRIMARY KEY, text TEXT NOT NULL);"
  ++ "INSERT INTO line(n,text) SELECT key, value FROM " ++ lines("?1") ++ ";"
  ++ "CREATE TABLE tree(path TEXT PRIMARY KEY) WITHOUT ROWID;"
  ++ "INSERT OR IGNORE INTO tree(path) SELECT value FROM " ++ lines("?2") ++ " WHERE value<>'';"
  ++ "CREATE TABLE cf(c INTEGER NOT NULL, path TEXT NOT NULL, PRIMARY KEY(c,path)) WITHOUT ROWID;"
  ++ "INSERT OR IGNORE INTO cf(c,path) SELECT c, text FROM (SELECT text, sum(substr(text,1,1)=char(1)) OVER (ORDER BY n) AS c FROM line) WHERE substr(text,1,1)<>char(1) AND text IN (SELECT path FROM tree);"
  ++ "CREATE TABLE csize(c INTEGER PRIMARY KEY, n INTEGER NOT NULL);"
  ++ "INSERT INTO csize(c,n) SELECT c, count(*) FROM cf GROUP BY c;"
  ++ "CREATE TABLE fc(path TEXT PRIMARY KEY, commits INTEGER NOT NULL) WITHOUT ROWID;"
  ++ "INSERT INTO fc(path,commits) SELECT path, count(*) FROM cf GROUP BY path;"
  ++ "CREATE TABLE pr(a TEXT NOT NULL, b TEXT NOT NULL, commits INTEGER NOT NULL, weight REAL NOT NULL, PRIMARY KEY(a,b)) WITHOUT ROWID;"
  ++ "INSERT INTO pr(a,b,commits,weight) SELECT x.path, y.path, count(*), sum(2.0/(s.n*(s.n-1))) FROM cf x JOIN cf y ON y.c=x.c AND y.path>x.path JOIN csize s ON s.c=x.c GROUP BY x.path, y.path;"
  ++ "CREATE TABLE tw(w REAL NOT NULL);"
  ++ "INSERT INTO tw(w) SELECT coalesce(sum(weight),0) FROM pr;"

# Greedy modularity agglomeration. com holds a cluster's share a of all edge
# ends; ce holds e, half the share of edge weight between two clusters, in
# both directions, and dq = 2(e - a_i a_j), the modularity gain of their merge.
# Each row inserted into step runs one merge of the pair with the largest
# positive gain (ties by cluster number). A graph of N files needs at most N-1
# merges, so N-1 rows run every merge; a row after the last merge changes
# nothing. cl numbers the clusters by size, then by first path.
def clusters_sql() -> String:
  "CREATE TABLE node(path TEXT PRIMARY KEY, com INTEGER NOT NULL) WITHOUT ROWID;"
  ++ "INSERT INTO node(path,com) SELECT path, row_number() OVER (ORDER BY path) FROM (SELECT a AS path FROM pr UNION SELECT b FROM pr);"
  ++ "CREATE INDEX node_com ON node(com);"
  ++ "CREATE TABLE com(id INTEGER PRIMARY KEY, a REAL NOT NULL);"
  ++ "INSERT INTO com(id,a) SELECT n.com, sum(p.weight)/(2*(SELECT w FROM tw)) FROM node n JOIN (SELECT a AS f, weight FROM pr UNION ALL SELECT b, weight FROM pr) p ON p.f=n.path GROUP BY n.com;"
  ++ "CREATE TABLE ce(i INTEGER NOT NULL, j INTEGER NOT NULL, e REAL NOT NULL, dq REAL NOT NULL, PRIMARY KEY(i,j)) WITHOUT ROWID;"
  ++ "INSERT INTO ce(i,j,e,dq) SELECT x.com, y.com, p.weight/(2*t.w), 2*(p.weight/(2*t.w)-cx.a*cy.a) FROM pr p JOIN node x ON x.path=p.a JOIN node y ON y.path=p.b JOIN com cx ON cx.id=x.com JOIN com cy ON cy.id=y.com, tw t;"
  ++ "INSERT INTO ce(i,j,e,dq) SELECT j, i, e, dq FROM ce;"
  ++ "CREATE INDEX ce_dq ON ce(dq DESC, i, j);"
  ++ "CREATE INDEX ce_j ON ce(j);"
  ++ "CREATE TABLE pick(i INTEGER NOT NULL, j INTEGER NOT NULL);"
  ++ "CREATE TABLE nb(k INTEGER PRIMARY KEY, e REAL NOT NULL);"
  ++ "CREATE TABLE step(n INTEGER NOT NULL);"
  ++ "CREATE TRIGGER merge AFTER INSERT ON step BEGIN "
  ++ "DELETE FROM pick;"
  ++ "INSERT INTO pick(i,j) SELECT i, j FROM ce WHERE dq>0 AND i<j ORDER BY dq DESC, i, j LIMIT 1;"
  ++ "INSERT INTO nb(k,e) SELECT ce.j, sum(ce.e) FROM ce, pick WHERE ce.i IN (pick.i,pick.j) AND ce.j NOT IN (pick.i,pick.j) GROUP BY ce.j;"
  ++ "UPDATE com SET a=a+(SELECT c.a FROM com c, pick WHERE c.id=pick.j) WHERE id=(SELECT i FROM pick);"
  ++ "DELETE FROM ce WHERE i IN (SELECT i FROM pick UNION ALL SELECT j FROM pick);"
  ++ "DELETE FROM ce WHERE j IN (SELECT i FROM pick UNION ALL SELECT j FROM pick);"
  ++ "INSERT INTO ce(i,j,e,dq) SELECT pick.i, nb.k, nb.e, 2*(nb.e-ci.a*ck.a) FROM nb, pick, com ci, com ck WHERE ci.id=pick.i AND ck.id=nb.k;"
  ++ "INSERT INTO ce(i,j,e,dq) SELECT nb.k, pick.i, nb.e, 2*(nb.e-ci.a*ck.a) FROM nb, pick, com ci, com ck WHERE ci.id=pick.i AND ck.id=nb.k;"
  ++ "UPDATE node SET com=(SELECT i FROM pick) WHERE com=(SELECT j FROM pick);"
  ++ "DELETE FROM com WHERE id=(SELECT j FROM pick);"
  ++ "DELETE FROM nb;"
  ++ "END;"
  ++ "INSERT INTO step(n) SELECT value FROM (WITH RECURSIVE s(value) AS (SELECT 1 UNION ALL SELECT value+1 FROM s WHERE value<(SELECT count(*)-1 FROM node)) SELECT value FROM s) WHERE value<(SELECT count(*) FROM node);"
  ++ "CREATE TABLE cl(com INTEGER PRIMARY KEY, ord INTEGER NOT NULL, size INTEGER NOT NULL);"
  ++ "INSERT INTO cl(com,ord,size) SELECT com, row_number() OVER (ORDER BY count(*) DESC, min(path)), count(*) FROM node GROUP BY com;"
  ++ "CREATE TABLE cw(com INTEGER PRIMARY KEY, weight REAL NOT NULL);"
  ++ "INSERT INTO cw(com,weight) SELECT na.com, sum(p.weight) FROM pr p JOIN node na ON na.path=p.a JOIN node nb ON nb.path=p.b WHERE na.com=nb.com GROUP BY na.com;"

# The keys every matrix answer shares.
def head_json(+repo: String, +since: String) -> String:
  "'repository'," ++ lit(repo) ++ ",'since'," ++ Bool.pick(String,String.is_empty(since),"NULL",lit(since))
  ++ ",'commits',(SELECT count(*) FROM line WHERE substr(text,1,1)=char(1)),'pairedCommits',(SELECT count(*) FROM csize WHERE n>1),'totalWeight',(SELECT round(w,6) FROM tw)"

def cochange_json(+repo: String, +since: String) -> String:
  "SELECT json_object(" ++ head_json(repo,since)
  ++ ",'modularity',(SELECT round(sum(coalesce(cw.weight,0)/t.w-c.a*c.a),6) FROM com c LEFT JOIN cw ON cw.com=c.id, tw t WHERE t.w>0)"
  ++ ",'files',json((SELECT json_group_array(json_object('path',path,'commits',commits)) FROM (SELECT path, commits FROM fc ORDER BY commits DESC, path)))"
  ++ ",'pairs',json((SELECT json_group_array(json_object('a',a,'b',b,'commits',commits,'weight',round(weight,6))) FROM (SELECT a, b, commits, weight FROM pr ORDER BY weight DESC, a, b)))"
  ++ ",'clusters',json((SELECT json_group_array(json_object('cluster',cl.ord,'weight',round(coalesce((SELECT weight FROM cw WHERE cw.com=cl.com),0),6),'files',json((SELECT json_group_array(path) FROM (SELECT path FROM node WHERE com=cl.com ORDER BY path))))) FROM (SELECT com, ord FROM cl ORDER BY ord) cl))"
  ++ ");"

# A proposed division: one row per NAME=PATH[,PATH...] argument. Arguments
# that share a name form one assignment numbered by its first argument. A
# file belongs to the assignment with the longest matching path prefix; equal
# prefixes go to the assignment named first.
def assignment_rows(names: List<&2,String>, +ord: U32) -> String:
  match names:
    case Nil{}: ""
    case Con{+name, rest}: "INSERT INTO arg(ord,text) VALUES(" ++ U32.show(ord) ++ "," ++ lit(name) ++ ");" ++ assignment_rows(rest,U32.add(ord,1))

def assignments_sql(names: List<&2,String>) -> String:
  "CREATE TABLE arg(ord INTEGER PRIMARY KEY, text TEXT NOT NULL);"
  ++ assignment_rows(names,1)
  ++ "CREATE TABLE asg(arg INTEGER NOT NULL, k INTEGER NOT NULL, ord INTEGER NOT NULL, name TEXT NOT NULL, prefix TEXT NOT NULL);"
  ++ "INSERT INTO asg(arg,k,ord,name,prefix) SELECT ord, k, ord, name, prefix FROM (WITH RECURSIVE sp(ord,k,name,prefix,rest) AS (SELECT ord, 0, substr(text,1,instr(text,'=')-1), '', substr(text,instr(text,'=')+1) || ',' FROM arg UNION ALL SELECT ord, k+1, name, substr(rest,1,instr(rest,',')-1), substr(rest,instr(rest,',')+1) FROM sp WHERE rest<>'') SELECT ord, k, name, prefix FROM sp WHERE prefix<>'');"
  ++ "UPDATE asg SET ord=(SELECT min(x.arg) FROM asg x WHERE x.name=asg.name);"
  ++ "CREATE TABLE own(path TEXT PRIMARY KEY, ord INTEGER NOT NULL) WITHOUT ROWID;"
  ++ "INSERT INTO own(path,ord) SELECT path, ord FROM (SELECT t.path, a.ord, row_number() OVER (PARTITION BY t.path ORDER BY length(a.prefix) DESC, a.ord) AS r FROM tree t JOIN asg a ON substr(t.path,1,length(a.prefix))=a.prefix) WHERE r=1;"
  ++ "CREATE TABLE part(ord INTEGER PRIMARY KEY, name TEXT NOT NULL, paths TEXT NOT NULL);"
  ++ "INSERT INTO part(ord,name,paths) SELECT ord, name, json_group_array(prefix) FROM (SELECT ord, name, prefix FROM asg ORDER BY ord, arg, k) GROUP BY ord, name;"

# The division the clusters give: each cluster owns exactly its files.
def cluster_assignments_sql() -> String:
  "CREATE TABLE own(path TEXT PRIMARY KEY, ord INTEGER NOT NULL) WITHOUT ROWID;"
  ++ "INSERT INTO own(path,ord) SELECT n.path, cl.ord FROM node n JOIN cl ON cl.com=n.com;"
  ++ "CREATE TABLE part(ord INTEGER PRIMARY KEY, name TEXT NOT NULL, paths TEXT NOT NULL);"
  ++ "INSERT INTO part(ord,name,paths) SELECT cl.ord, 'cluster-' || cl.ord, (SELECT json_group_array(path) FROM (SELECT path FROM node WHERE com=cl.com ORDER BY path)) FROM cl;"

# Weight inside each assignment, weight and commits across each pair of
# assignments, and the files no assignment owns.
def partition_tables_sql() -> String:
  "CREATE INDEX own_ord ON own(ord);"
  ++ "CREATE TABLE inw(ord INTEGER PRIMARY KEY, weight REAL NOT NULL);"
  ++ "INSERT INTO inw(ord,weight) SELECT x.ord, sum(p.weight) FROM pr p JOIN own x ON x.path=p.a JOIN own y ON y.path=p.b WHERE x.ord=y.ord GROUP BY x.ord;"
  ++ "CREATE TABLE crw(a INTEGER NOT NULL, b INTEGER NOT NULL, weight REAL NOT NULL, PRIMARY KEY(a,b));"
  ++ "INSERT INTO crw(a,b,weight) SELECT min(x.ord,y.ord), max(x.ord,y.ord), sum(p.weight) FROM pr p JOIN own x ON x.path=p.a JOIN own y ON y.path=p.b WHERE x.ord<>y.ord GROUP BY 1, 2;"
  ++ "CREATE TABLE ca(c INTEGER NOT NULL, ord INTEGER NOT NULL, PRIMARY KEY(c,ord)) WITHOUT ROWID;"
  ++ "INSERT OR IGNORE INTO ca(c,ord) SELECT cf.c, own.ord FROM cf JOIN own ON own.path=cf.path;"
  ++ "CREATE TABLE crc(a INTEGER NOT NULL, b INTEGER NOT NULL, commits INTEGER NOT NULL, PRIMARY KEY(a,b));"
  ++ "INSERT INTO crc(a,b,commits) SELECT x.ord, y.ord, count(*) FROM ca x JOIN ca y ON y.c=x.c AND y.ord>x.ord GROUP BY x.ord, y.ord;"

# The partition answer as one SQL expression over the tables above.
def partition_object(+repo: String, +since: String) -> String:
  "json_object(" ++ head_json(repo,since)
  ++ ",'assignments',json((SELECT json_group_array(json_object('name',p.name,'paths',json(p.paths),'files',(SELECT count(*) FROM own o WHERE o.ord=p.ord),'weight',round(coalesce((SELECT weight FROM inw WHERE inw.ord=p.ord),0),6))) FROM (SELECT ord, name, paths FROM part ORDER BY ord) p))"
  ++ ",'crossing',json((SELECT json_group_array(json_object('a',pa.name,'b',pb.name,'weight',round(r.weight,6),'commits',coalesce((SELECT commits FROM crc WHERE crc.a=r.a AND crc.b=r.b),0))) FROM (SELECT a, b, weight FROM crw ORDER BY weight DESC, a, b) r JOIN part pa ON pa.ord=r.a JOIN part pb ON pb.ord=r.b))"
  ++ ",'insideWeight',(SELECT round(coalesce(sum(weight),0),6) FROM inw)"
  ++ ",'crossingWeight',(SELECT round(coalesce(sum(weight),0),6) FROM crw)"
  ++ ",'crossingShare',(SELECT CASE WHEN i.w+c.w>0 THEN round(c.w/(i.w+c.w),6) END FROM (SELECT coalesce(sum(weight),0) AS w FROM inw) i, (SELECT coalesce(sum(weight),0) AS w FROM crw) c)"
  ++ ",'unownedWeight',(SELECT round(coalesce(sum(weight),0),6) FROM pr WHERE a NOT IN (SELECT path FROM own) OR b NOT IN (SELECT path FROM own))"
  ++ ",'unowned',json((SELECT json_group_array(path) FROM (SELECT path FROM tree WHERE path NOT IN (SELECT path FROM own) ORDER BY path)))"
  ++ ")"

def partition_json(+repo: String, +since: String) -> String:
  partition_tables_sql() ++ "SELECT " ++ partition_object(repo,since) ++ ";"

# The caller's repository: its recorded workspace, else the current directory.
def repository_of(+rows: String) -> String:
  +path = Tx.trim_nl(rows)
  Bool.pick(String,String.is_empty(path),".",path)

def repository(+db: String, +session: String) -> IO(String):
  do IO<String>:
    rows : String <- IO.try(String,DB.Sql.read(db,"SELECT workspace FROM sessions WHERE id=" ++ lit(session) ++ ";"))
    IO.pure(String,repository_of(rows))

def range(+since: String) -> String:
  Bool.pick(String,String.is_empty(since),"HEAD",since ++ "..HEAD")

def git_text(+what: String, +repo: String, out: T.GitOut) -> IO(String):
  match out:
    case T.GRun{+code, text}:
      Bool.pick(IO(String),U32.is_eq(code,0),IO.pure(String,text),
        IO.die(String,2,what ++ " exited " ++ U32.show(code) ++ " in " ++ repo ++ "; its message is on standard error."))
    case T.GBroken{detail}: IO.die(String,1,detail)

def answer(result: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  match result:
    case Done{+saved}:
      Bool.pick(IO(Unit),String.is_empty(saved),IO.die(Unit,1,"The structure read produced no answer."),IO.write(saved))
    case Fail{(code,text)}: IO.die(Unit,1,"The structure read failed: " ++ text)

# Runs the log into a spool beside the database, reads it with the tree as
# parameters 1 and 2 of `sql`, removes the spool and returns the result. The
# log reads commits with exactly one parent: a merge, a root commit and a
# shallow clone's boundary commit (whose parents Git hides) are not read, since
# a commit without a parent lists its whole tree rather than a change.
def matrix_result(+db: String, +repo: String, +since: String, +sql: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    nonce : String <- IO.try(String,DB.Sql.read(db,"SELECT lower(hex(randomblob(8)));"))
    +spool : String = db ++ ".structure-" ++ Tx.trim_nl(nonce) ++ ".log"
    logged : T.GitOut <- Git.runGit(repo,["-c","core.quotePath=false","log","--no-merges","--min-parents=1","--no-renames","--no-color","--no-show-signature","--format=%x01%H","--name-only","--output=" ++ spool,"--end-of-options",range(since)])
    discarded : String <- git_text("git log " ++ range(since),repo,logged)
    size : U32 <- IO.try(U32,F.Files.size(spool))
    listed : T.GitOut <- Git.runGit(repo,["-c","core.quotePath=false","ls-tree","-r","--name-only","HEAD"])
    tree : String <- git_text("git ls-tree HEAD",repo,listed)
    result : Result<&1,&1,U32 & String,String> <- DB.Sql.query_span_text(":memory:",spool,"0",U32.show(size),sql,tree)
    removed : Result<&1,&1,U32 & String,Unit> <- F.Files.remove(spool)
    IO.pure(Result<&1,&1,U32 & String,String>,result)

def matrix_read(+db: String, +repo: String, +since: String, +sql: String) -> IO(Unit):
  do IO<Unit>:
    result : Result<&1,&1,U32 & String,String> <- matrix_result(db,repo,since,sql)
    answer(result)

def cochange(+db: String, +session: String, +since: String) -> IO(Unit):
  do IO<Unit>:
    +repo : String <- repository(db,session)
    matrix_read(db,repo,since,matrix_sql() ++ clusters_sql() ++ cochange_json(repo,since))

# Each assignment argument needs a name, an equals sign and one path prefix.
def malformed_sql(names: List<&2,String>) -> String:
  "CREATE TABLE arg(ord INTEGER PRIMARY KEY, text TEXT NOT NULL);" ++ assignment_rows(names,1)
  ++ "SELECT text FROM arg WHERE instr(text,'=')<2 OR replace(substr(text,instr(text,'=')+1),',','')='' ORDER BY ord;"

def partition_checked(+db: String, +session: String, +since: String, +clusters: Bool, +names: List<&2,String>) -> IO(Unit):
  do IO<Unit>:
    +bad : String <- IO.try(String,DB.Sql.query(":memory:",malformed_sql(names)))
    +repo : String <- repository(db,session)
    Bool.pick(IO(Unit),String.is_empty(bad),
      matrix_read(db,repo,since,matrix_sql() ++ Bool.pick(String,clusters,clusters_sql() ++ cluster_assignments_sql(),assignments_sql(names)) ++ partition_json(repo,since)),
      IO.die(Unit,2,"Each assignment is NAME=PATH[,PATH...]; refused: " ++ Tx.trim_nl(bad)))

def partition_run(+db: String, +session: String, +since: String, +clusters: Bool, +names: List<&2,String>) -> IO(Unit):
  +empty = List.is_empty(&2,String,names)
  Bool.pick(IO(Unit),Bool.or(Bool.and(clusters,Bool.not(empty)),Bool.and(Bool.not(clusters),empty)),
    IO.die(Unit,2,"Give structure partition either --clusters or one or more NAME=PATH[,PATH...] assignments."),
    partition_checked(db,session,since,clusters,names))

def partition(args: List<String>, +db: String, +session: String, +since: String, +clusters: Bool, +names: List<&2,String>) -> IO(Unit):
  match args:
    case Nil{}: partition_run(db,session,since,clusters,List.reverse(&2,String,names))
    case "--since" <> +revision <> rest: partition(rest,db,session,revision,clusters,names)
    case "--clusters" <> rest: partition(rest,db,session,since,True{},names)
    case +item <> rest: partition(rest,db,session,since,clusters,Con{item,names})

# Overlap: the paths each Player under the caller changed between its recorded
# base and the tip of its recorded branch, the paths more than one Player
# changed, and the unmerged paths of the landing attempts that conflicted.
# A conflicted landing keeps its worktree at REPO/.scratch/bend2-land-PLAYER-HEX
# (sixteen hexadecimal digits); its unmerged paths are the recorded conflict.
def diff_args(+base: String, +branch: String) -> List<String>:
  ["-c","core.quotePath=false","diff","--name-only","--no-renames",base,branch,"--"]

def player_sql(+id: String, +workspace: String, +branch: String, +base: String, +cause: String, +out: String) -> String:
  "INSERT INTO pl(id,workspace,branch,base,cause,out) VALUES(" ++ lit(id) ++ "," ++ lit(workspace) ++ "," ++ lit(branch) ++ "," ++ lit(base) ++ "," ++ cause ++ "," ++ lit(out) ++ ");"

def player_result(+id: String, +workspace: String, +branch: String, +base: String, out: T.GitOut) -> String:
  match out:
    case T.GRun{+code, +text}:
      Bool.pick(String,U32.is_eq(code,0),player_sql(id,workspace,branch,base,"NULL",text),
        player_sql(id,workspace,branch,base,lit("git diff exited " ++ U32.show(code)),""))
    case T.GBroken{+detail}: player_sql(id,workspace,branch,base,lit(detail),"")

# The Player's own workspace answers first; the caller's repository, which
# shares the branch refs of its worktrees, answers when it cannot.
def diff_retry(+repo: String, +base: String, +branch: String, first: T.GitOut) -> IO(T.GitOut):
  match first:
    case T.GRun{+code, +text}:
      Bool.pick(IO(T.GitOut),U32.is_eq(code,0),IO.pure(T.GitOut,T.GRun{code,text}),Git.runGit(repo,diff_args(base,branch)))
    case T.GBroken{detail}: Git.runGit(repo,diff_args(base,branch))

def player_diff(+repo: String, +id: String, +workspace: String, +branch: String, +base: String) -> IO(String):
  do IO<String>:
    first : T.GitOut <- Git.runGit(Bool.pick(String,String.is_empty(workspace),repo,workspace),diff_args(base,branch))
    second : T.GitOut <- diff_retry(repo,base,branch,first)
    IO.pure(String,player_result(id,workspace,branch,base,second))

def player_row(+repo: String, fields: List<String>) -> IO(String):
  match fields:
    case +id <> +workspace <> +branch <> +base <> rest:
      Bool.pick(IO(String),Bool.or(String.is_empty(branch),String.is_empty(base)),
        IO.pure(String,player_sql(id,workspace,branch,base,"'no recorded branch and base'","")),
        player_diff(repo,id,workspace,branch,base))
    case other: IO.pure(String,"")

def player_rows(rows: List<String>, +repo: String, +acc: String) -> IO(String):
  match rows:
    case Nil{}: IO.pure(String,acc)
    case Con{row, rest}:
      do IO<String>:
        +sql : String <- player_row(repo,Tx.split_tabs(row))
        player_rows(rest,repo,acc ++ sql)

def conflict_sql(+player: String, +worktree: String, out: T.GitOut) -> String:
  match out:
    case T.GRun{+code, +text}:
      Bool.pick(String,U32.is_eq(code,0),"INSERT INTO lw(player,worktree,out) VALUES(" ++ lit(player) ++ "," ++ lit(worktree) ++ "," ++ lit(text) ++ ");","")
    case T.GBroken{detail}: ""

def conflict_row(fields: List<String>) -> IO(String):
  match fields:
    case +player <> +worktree <> rest:
      do IO<String>:
        out : T.GitOut <- Git.runGit(worktree,["-c","core.quotePath=false","diff","--name-only","--diff-filter=U"])
        IO.pure(String,conflict_sql(player,worktree,out))
    case other: IO.pure(String,"")

def conflict_rows(rows: List<String>, +acc: String) -> IO(String):
  match rows:
    case Nil{}: IO.pure(String,acc)
    case Con{row, rest}:
      do IO<String>:
        +sql : String <- conflict_row(Tx.split_tabs(row))
        conflict_rows(rest,acc ++ sql)

def players_sql(+session: String) -> String:
  "SELECT id || char(9) || workspace || char(9) || branch || char(9) || base || char(9) || '.' FROM sessions WHERE parent=" ++ lit(session) ++ " ORDER BY id;"

def landings_sql(+session: String, +listing: String) -> String:
  "SELECT s.id || char(9) || w.path || char(9) || '.' FROM sessions s, (SELECT substr(value,10) AS path FROM " ++ lines(lit(listing)) ++ " WHERE substr(value,1,9)='worktree ') w"
  ++ " WHERE s.parent=" ++ lit(session) ++ " AND length(w.path)>=length('/.scratch/bend2-land-' || s.id || '-')+17"
  ++ " AND substr(w.path,length(w.path)-length('/.scratch/bend2-land-' || s.id || '-')-15,length('/.scratch/bend2-land-' || s.id || '-'))='/.scratch/bend2-land-' || s.id || '-'"
  ++ " AND NOT substr(w.path,-16) GLOB '*[^0-9A-F]*' ORDER BY s.id, w.path;"

def overlap_json(+players: String, +conflicts: String) -> String:
  "CREATE TABLE pl(id TEXT NOT NULL, workspace TEXT NOT NULL, branch TEXT NOT NULL, base TEXT NOT NULL, cause TEXT, out TEXT NOT NULL);"
  ++ "CREATE TABLE lw(player TEXT NOT NULL, worktree TEXT NOT NULL, out TEXT NOT NULL);"
  ++ players ++ conflicts
  ++ "CREATE TABLE ch(player TEXT NOT NULL, path TEXT NOT NULL, PRIMARY KEY(player,path)) WITHOUT ROWID;"
  ++ "INSERT OR IGNORE INTO ch(player,path) SELECT pl.id, j.value FROM pl, " ++ lines("pl.out") ++ " j WHERE pl.cause IS NULL AND j.value<>'';"
  ++ "SELECT json_object('players',json((SELECT json_group_array(json_object('id',p.id,'workspace',p.workspace,'branch',p.branch,'base',p.base,'paths',CASE WHEN p.cause IS NULL THEN json((SELECT json_group_array(path) FROM (SELECT path FROM ch WHERE ch.player=p.id ORDER BY path))) END,'cause',p.cause)) FROM (SELECT * FROM pl ORDER BY id) p))"
  ++ ",'shared',json((SELECT json_group_array(json_object('path',path,'players',json(players))) FROM (SELECT path, json_group_array(player) AS players FROM (SELECT player, path FROM ch ORDER BY path, player) GROUP BY path HAVING count(*)>1 ORDER BY path)))"
  ++ ",'conflicts',json((SELECT json_group_array(json_object('player',player,'worktree',worktree,'paths',json(paths))) FROM (SELECT l.player, l.worktree, (SELECT json_group_array(value) FROM " ++ lines("l.out") ++ " WHERE value<>'') AS paths FROM lw l ORDER BY l.player, l.worktree) WHERE json_array_length(paths)>0))"
  ++ ");"

def overlap(+db: String, +session: String) -> IO(Unit):
  do IO<Unit>:
    +repo : String <- repository(db,session)
    rows : String <- IO.try(String,DB.Sql.read(db,players_sql(session)))
    +players : String <- player_rows(Tx.split_lines(rows),repo,"")
    listed : T.GitOut <- Git.runGit(repo,["worktree","list","--porcelain"])
    listing : String <- git_text("git worktree list",repo,listed)
    landed : String <- IO.try(String,DB.Sql.read(db,landings_sql(session,listing)))
    +conflicts : String <- conflict_rows(Tx.split_lines(landed),"")
    result : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",overlap_json(players,conflicts))
    answer(result)

def execute(db: String, session: String, +verb: String, args: List<String>) -> IO(Unit):
  match args:
    case "cochange" <> Nil{}: cochange(db,session,"")
    case "cochange" <> "--since" <> +revision <> Nil{}: cochange(db,session,revision)
    case "partition" <> rest: partition(rest,db,session,"",False{},Nil{})
    case "overlap" <> Nil{}: overlap(db,session)
    case other: IO.die(Unit,2,usage())
