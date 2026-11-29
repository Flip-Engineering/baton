import Base
import ../src/coordinator/commands.bend as C
import ../src/git/text.bend as Tx
import ../src/host/files.bend as F
import ../src/host/http.bend as Http
import ../src/host/sqlite.bend as DB
import ../src/host/text.bend as Text

def reauthenticate(+path: String) -> String:
  " using claude auth login with CLAUDE_CONFIG_DIR set to the directory containing " ++ path

def unavailable(+path: String, +reason: String) -> IO(Result<&1,&1,U32 & String,String>):
  IO.pure(Result<&1,&1,U32 & String,String>,Fail{(1,reason ++ "; renew the Claude Code login" ++ reauthenticate(path))})

# Claude Code uses proper-lockfile directory locks. The second refresh lock
# also coordinates with versions that use the legacy config-directory lock.
def unlocked(+path: String, +lock: String, result: Result<&1,&1,U32 & String,String>, released: Result<&1,&1,U32 & String,Unit>) -> IO(Result<&1,&1,U32 & String,String>):
  match released:
    case Done{unit}: IO.pure(Result<&1,&1,U32 & String,String>,result)
    case Fail{(code,detail)}: unavailable(path,"could not release Claude Code's lock " ++ lock ++ " (" ++ detail ++ ")")

def lock_acquired(+path: String, +lock: String, work: Unit -> IO(Result<&1,&1,U32 & String,String>), acquired: Result<&1,&1,U32 & String,Unit>) -> IO(Result<&1,&1,U32 & String,String>):
  match acquired:
    case Fail{(code,detail)}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(code,"could not take Claude Code's lock " ++ lock ++ " (" ++ detail ++ "); retry the usage read when the account's login operation finishes")})
    case Done{unit}: do IO<Result<&1,&1,U32 & String,String>>:
      result : Result<&1,&1,U32 & String,String> <- work(Unit{})
      released : Result<&1,&1,U32 & String,Unit> <- F.Files.rmdir(lock)
      unlocked(path,lock,result,released)

def locked(+path: String, +lock: String, work: Unit -> IO(Result<&1,&1,U32 & String,String>)) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    acquired : Result<&1,&1,U32 & String,Unit> <- F.Files.mkdir_mode(lock,448)
    lock_acquired(path,lock,work,acquired)

def login_sql(+text: String) -> String:
  "WITH raw(t) AS (VALUES(" ++ C.q(text) ++ ")), login(j) AS (SELECT CASE WHEN json_valid(t) THEN json_extract(t,'$.claudeAiOauth') END FROM raw) SELECT CASE WHEN json_type(j,'$.accessToken')='text' AND json_type(j,'$.expiresAt') IN ('integer','real') AND json_extract(j,'$.expiresAt')>CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) THEN json_extract(j,'$.accessToken') ELSE '' END FROM login;"

def refresh_sql(+text: String) -> String:
  "WITH raw(t) AS (VALUES(" ++ C.q(text) ++ ")), login(j) AS (SELECT CASE WHEN json_valid(t) THEN json_extract(t,'$.claudeAiOauth') END FROM raw) SELECT CASE WHEN json_type(j,'$.refreshToken')='text' AND length(json_extract(j,'$.refreshToken'))>0 THEN json_object('grant_type','refresh_token','client_id',coalesce(nullif(json_extract(j,'$.clientId'),''),'9d1c250a-e61b-44d9-88ed-5944d1962f5e'),'refresh_token',json_extract(j,'$.refreshToken'),'scope',coalesce((SELECT group_concat(value,' ') FROM json_each(j,'$.scopes') WHERE type='text'),'user:profile user:inference user:sessions:claude_code user:mcp_servers user:file_upload user:plugins')) ELSE '' END FROM login;"

def refreshed_sql(+before: String, +response: String) -> String:
  "WITH RECURSIVE reply(r) AS (VALUES(" ++ C.q(response) ++ ")), login(t) AS (VALUES(" ++ C.q(before) ++ ")), fields AS (SELECT t,json_extract(r,'$.access_token') AS access,json_extract(r,'$.refresh_token') AS refresh,json_extract(r,'$.expires_in') AS lifetime,json_extract(r,'$.scope') AS scopes FROM reply,login WHERE json_valid(r)), scope_words(word,rest) AS (SELECT '',trim(scopes)||' ' FROM fields WHERE typeof(scopes)='text' AND length(trim(scopes))>0 UNION ALL SELECT substr(rest,1,instr(rest,' ')-1),substr(rest,instr(rest,' ')+1) FROM scope_words WHERE rest<>''), scope_array AS (SELECT json_group_array(word) AS value FROM scope_words WHERE word<>'') SELECT coalesce((SELECT json_set(t,'$.claudeAiOauth.accessToken',access,'$.claudeAiOauth.refreshToken',coalesce(refresh,json_extract(t,'$.claudeAiOauth.refreshToken')),'$.claudeAiOauth.expiresAt',CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER)+lifetime*1000,'$.claudeAiOauth.scopes',json(coalesce(nullif(scope_array.value,'[]'),json_extract(t,'$.claudeAiOauth.scopes'),'null'))) FROM fields,scope_array WHERE typeof(access)='text' AND length(access)>0 AND instr(access,char(0))=0 AND instr(access,char(10))=0 AND instr(access,char(13))=0 AND (refresh IS NULL OR (typeof(refresh)='text' AND length(refresh)>0 AND instr(refresh,char(0))=0 AND instr(refresh,char(10))=0 AND instr(refresh,char(13))=0)) AND typeof(lifetime)='integer' AND lifetime>0),'');"

def written(+path: String, +updated: String, result: Result<&1,&1,U32 & String,Unit>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{(code,detail)}: unavailable(path,"could not replace " ++ path ++ " (" ++ detail ++ ")")
    case Done{unit}: DB.Sql.query(":memory:",login_sql(updated))

def publish(+path: String, result: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{error}: unavailable(path,"Claude returned an invalid token response")
    case Done{+value}:
      +updated = Tx.trim_nl(value)
      Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(updated),unavailable(path,"Claude returned an invalid token response"),
        do IO<Result<&1,&1,U32 & String,String>>:
          saved : Result<&1,&1,U32 & String,Unit> <- F.Files.replace_private(path,updated ++ "\n")
          written(path,updated,saved))

def refresh_reply(+path: String, +before: String, result: Result<&1,&1,U32 & String,String & String>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{(code,detail)}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(code,"Claude Code login renewal for " ++ path ++ " failed to reach the token service; retry the usage read")})
    case Done{(+status,+reply)}:
      Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.eq(status,"200"),
        do IO<Result<&1,&1,U32 & String,String>>:
          updated : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",refreshed_sql(before,reply))
          publish(path,updated),
        unavailable(path,"Claude Code login renewal for " ++ path ++ " answered HTTP " ++ status))

# Claude Code treats the credential writer lock as stale at 15 seconds.
# The token exchange deadline leaves time to publish and release the lock.
def send_refresh(+path: String, +before: String, result: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{error}: unavailable(path,"could not read renewal fields from " ++ path)
    case Done{+value}:
      +request = Tx.trim_nl(value)
      Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(request),unavailable(path,"no refresh token in " ++ path),
        do IO<Result<&1,&1,U32 & String,String>>:
          reply : Result<&1,&1,U32 & String,String & String> <- Http.Http.request_timed("POST","https://platform.claude.com/v1/oauth/token","Content-Type: application/json\nAccept: application/json\n",request,10)
          refresh_reply(path,before,reply))

def current_key(+path: String, +text: String, renew: String -> IO(Result<&1,&1,U32 & String,String>), key: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match key:
    case Fail{error}: unavailable(path,"could not parse the login at " ++ path)
    case Done{+value}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(Tx.trim_nl(value)),renew(text),IO.pure(Result<&1,&1,U32 & String,String>,Done{value}))

def file_read(+path: String, renew: String -> IO(Result<&1,&1,U32 & String,String>), read: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match read:
    case Fail{(code,detail)}: unavailable(path,"could not read " ++ path ++ " (" ++ U32.show(code) ++ ")")
    case Done{+text}: do IO<Result<&1,&1,U32 & String,String>>:
      key : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",login_sql(text))
      current_key(path,text,renew,key)

def read_file(+path: String, renew: String -> IO(Result<&1,&1,U32 & String,String>)) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    read : Result<&1,&1,U32 & String,String> <- Text.Text.read(path)
    file_read(path,renew,read)

def request_refresh(+path: String, +before: String) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    request : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",refresh_sql(before))
    send_refresh(path,before,request)

def refresh_file(+path: String) -> IO(Result<&1,&1,U32 & String,String>):
  read_file(path,before => request_refresh(path,before))

def login_directory(+path: String, +directory: String) -> IO(Result<&1,&1,U32 & String,String>):
  read_file(path,before =>
    locked(path,directory ++ "/.oauth_refresh.lock",u =>
      locked(path,directory ++ ".lock",v =>
        locked(path,directory ++ "/.storage-write.lock",w => refresh_file(path)))))

def from_directory(+path: String, +filename: String, actual: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match actual:
    case Fail{(code,detail)}: unavailable(path,"could not resolve the directory containing " ++ path ++ " (" ++ U32.show(code) ++ ")")
    case Done{+canonical}: login_directory(canonical ++ "/" ++ filename,canonical)

def access_at(+path: String, parts: List<&2,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match parts:
    case Nil{}: unavailable(path,"the Claude Code credentials path is empty")
    case +filename <> +rest: do IO<Result<&1,&1,U32 & String,String>>:
      +directory : String = Bool.pick(String,String.eq(path,filename),".",String.take(path,Nat.sub(String.length(path),String.length(filename))))
      actual : Result<&1,&1,U32 & String,String> <- F.Files.realpath(directory)
      from_directory(path,filename,actual)

def access_token(+path: String) -> IO(Result<&1,&1,U32 & String,String>):
  access_at(path,List.reverse(&2,String,String.split(path,Char.from_u32(47))))
