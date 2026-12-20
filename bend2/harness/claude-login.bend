import Base
import ../src/coordinator/commands.bend as C
import ../src/git/text.bend as Tx
import ../src/host/credential-file.bend as CF
import ../src/host/files.bend as F
import ../src/host/http.bend as Http
import ../src/host/sqlite.bend as DB
import ../src/host/text.bend as Text

def reauthenticate(+path: String) -> String:
  " using claude auth login with CLAUDE_CONFIG_DIR set to the directory containing " ++ path

# access_token fails with credential_missing() when no credentials file or
# profile directory exists at the selected path, and with login_required() when
# the access token has expired and the stored login has no refresh token. Both
# need a new Claude Code sign-in. Every other failure keeps code 1 or the lock's
# code, because a retry or the client itself can still succeed.
def credential_missing() -> U32:
  201

def login_required() -> U32:
  202

def refused(+code: U32, +path: String, +reason: String) -> IO(Result<&1,&1,U32 & String,String>):
  IO.pure(Result<&1,&1,U32 & String,String>,Fail{(code,reason ++ "; renew the Claude Code login" ++ reauthenticate(path))})

def unavailable(+path: String, +reason: String) -> IO(Result<&1,&1,U32 & String,String>):
  refused(1,path,reason)

def absent_code(+code: U32) -> U32:
  Bool.pick(U32,U32.is_eq(code,2),credential_missing(),1)

type Lease is Data:
  Held{directory: String, oauth: U32, legacy: U32, storage: U32}

def uncertain(+path: String, +reason: String) -> IO(Result<&1,&1,U32 & String,String>):
  unavailable(path,reason ++ " and the token service may have already rotated the login at " ++ path)

def login_sql(+text: String) -> String:
  "WITH raw(t) AS (VALUES(" ++ C.q(text) ++ ")), login(j) AS (SELECT CASE WHEN json_valid(t) THEN json_extract(t,'$.claudeAiOauth') END FROM raw) SELECT CASE WHEN json_type(j,'$.accessToken')='text' AND json_type(j,'$.expiresAt') IN ('integer','real') AND json_extract(j,'$.expiresAt')>CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER) THEN json_extract(j,'$.accessToken') ELSE '' END FROM login;"

def refresh_sql(+text: String) -> String:
  "WITH raw(t) AS (VALUES(" ++ C.q(text) ++ ")), login(j) AS (SELECT CASE WHEN json_valid(t) THEN json_extract(t,'$.claudeAiOauth') END FROM raw) SELECT CASE WHEN json_type(j,'$.refreshToken')='text' AND length(json_extract(j,'$.refreshToken'))>0 THEN json_object('grant_type','refresh_token','client_id',coalesce(nullif(json_extract(j,'$.clientId'),''),'9d1c250a-e61b-44d9-88ed-5944d1962f5e'),'refresh_token',json_extract(j,'$.refreshToken'),'scope',coalesce((SELECT group_concat(value,' ') FROM json_each(j,'$.scopes') WHERE type='text'),'user:profile user:inference user:sessions:claude_code user:mcp_servers user:file_upload user:plugins')) ELSE '' END FROM login;"

def refreshed_sql(+before: String, +response: String) -> String:
  "WITH RECURSIVE reply(r) AS (VALUES(" ++ C.q(response) ++ ")), login(t) AS (VALUES(" ++ C.q(before) ++ ")), fields AS (SELECT t,json_extract(r,'$.access_token') AS access,json_extract(r,'$.refresh_token') AS refresh,json_extract(r,'$.expires_in') AS lifetime,json_extract(r,'$.scope') AS scopes FROM reply,login WHERE json_valid(r)), scope_words(word,rest) AS (SELECT '',trim(scopes)||' ' FROM fields WHERE typeof(scopes)='text' AND length(trim(scopes))>0 UNION ALL SELECT substr(rest,1,instr(rest,' ')-1),substr(rest,instr(rest,' ')+1) FROM scope_words WHERE rest<>''), scope_array AS (SELECT json_group_array(word) AS value FROM scope_words WHERE word<>'') SELECT coalesce((SELECT json_set(t,'$.claudeAiOauth.accessToken',access,'$.claudeAiOauth.refreshToken',coalesce(refresh,json_extract(t,'$.claudeAiOauth.refreshToken')),'$.claudeAiOauth.expiresAt',CAST(round((julianday('now')-2440587.5)*86400000) AS INTEGER)+lifetime*1000,'$.claudeAiOauth.scopes',json(coalesce(nullif(scope_array.value,'[]'),json_extract(t,'$.claudeAiOauth.scopes'),'null'))) FROM fields,scope_array WHERE typeof(access)='text' AND length(access)>0 AND instr(access,char(0))=0 AND instr(access,char(10))=0 AND instr(access,char(13))=0 AND (refresh IS NULL OR (typeof(refresh)='text' AND length(refresh)>0 AND instr(refresh,char(0))=0 AND instr(refresh,char(10))=0 AND instr(refresh,char(13))=0)) AND typeof(lifetime)='integer' AND lifetime>0),'');"

def written(+path: String, +updated: String, result: Result<&1,&1,U32 & String,Unit>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{(code,detail)}: uncertain(path,"Baton could not save the renewed credentials (" ++ U32.show(code) ++ ")")
    case Done{unit}: DB.Sql.query(":memory:",login_sql(updated))

def save(+path: String, +updated: String, lease: Lease) -> IO(Result<&1,&1,U32 & String,String>):
  match lease:
    case Held{+directory,oauth,legacy,storage}: do IO<Result<&1,&1,U32 & String,String>>:
      saved : Result<&1,&1,U32 & String,Unit> <- CF.CredentialFile.publish(path,directory,updated ++ "\n",oauth,legacy,storage)
      written(path,updated,saved)

def publish(+path: String, lease: Lease, result: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{error}: uncertain(path,"Claude returned an invalid token response")
    case Done{+value}:
      +updated = Tx.trim_nl(value)
      Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(updated),uncertain(path,"Claude returned an invalid token response"),save(path,updated,lease))

def refresh_reply(+path: String, +before: String, lease: Lease, result: Result<&1,&1,U32 & String,String & String>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{(code,detail)}: uncertain(path,"Baton could not finish reading Claude's token response")
    case Done{(+status,+reply)}:
      match status:
        case "200": do IO<Result<&1,&1,U32 & String,String>>:
          updated : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",refreshed_sql(before,reply))
          publish(path,lease,updated)
        case "400": unavailable(path,"Claude rejected the login renewal for " ++ path ++ " (HTTP 400)")
        case "401": unavailable(path,"Claude rejected the login renewal for " ++ path ++ " (HTTP 401)")
        case +other: uncertain(path,"Claude's token service returned HTTP " ++ other)

def exchange(+path: String, +before: String, +request: String, lease: Lease, prepared: Result<&1,&1,U32 & String,Unit>) -> IO(Result<&1,&1,U32 & String,String>):
  match prepared:
    case Fail{(code,detail)}: unavailable(path,"could not prepare the locked credentials file " ++ path ++ " (" ++ U32.show(code) ++ ")")
    case Done{unit}: do IO<Result<&1,&1,U32 & String,String>>:
      reply : Result<&1,&1,U32 & String,String & String> <- Http.Http.request_timed("POST","https://platform.claude.com/v1/oauth/token","Content-Type: application/json\nAccept: application/json\n",request,10)
      refresh_reply(path,before,lease,reply)

# Claude Code treats the credential writer lock as stale at 15 seconds.
# Check the locks before sending the grant and again before publishing the file.
def prepared_refresh(+path: String, +before: String, +request: String, lease: Lease) -> IO(Result<&1,&1,U32 & String,String>):
  match lease:
    case Held{+directory,+oauth,+legacy,+storage}: do IO<Result<&1,&1,U32 & String,String>>:
      prepared : Result<&1,&1,U32 & String,Unit> <- CF.CredentialFile.prepare(path,directory,oauth,legacy,storage)
      exchange(path,before,request,Held{directory,oauth,legacy,storage},prepared)

def send_refresh(+path: String, +before: String, lease: Lease, result: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{error}: unavailable(path,"could not read renewal fields from " ++ path)
    case Done{+value}:
      +request = Tx.trim_nl(value)
      Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(request),refused(login_required(),path,"no refresh token in " ++ path),
        prepared_refresh(path,before,request,lease))

def current_key(+path: String, +text: String, renew: String -> IO(Result<&1,&1,U32 & String,String>), key: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match key:
    case Fail{error}: unavailable(path,"could not parse the login at " ++ path)
    case Done{+value}: Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(Tx.trim_nl(value)),renew(text),IO.pure(Result<&1,&1,U32 & String,String>,Done{value}))

def file_read(+path: String, renew: String -> IO(Result<&1,&1,U32 & String,String>), read: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match read:
    case Fail{(+code,detail)}: refused(absent_code(code),path,"could not open " ++ path ++ " as a regular credentials file (" ++ U32.show(code) ++ "). Select the profile directory that contains the actual credentials file")
    case Done{+text}: do IO<Result<&1,&1,U32 & String,String>>:
      key : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",login_sql(text))
      current_key(path,text,renew,key)

def read_file(+path: String, renew: String -> IO(Result<&1,&1,U32 & String,String>)) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    read : Result<&1,&1,U32 & String,String> <- Text.Text.read_regular(path)
    file_read(path,renew,read)

def request_refresh(+path: String, +before: String, lease: Lease) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    request : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",refresh_sql(before))
    send_refresh(path,before,lease,request)

def unlocked(+path: String, result: Result<&1,&1,U32 & String,String>, released: Result<&1,&1,U32 & String,Unit>) -> IO(Result<&1,&1,U32 & String,String>):
  match result:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{error})
    case Done{+token}:
      match released:
        case Fail{(code,detail)}: unavailable(path,"could not release a Claude Code credential lock for " ++ path ++ " (" ++ U32.show(code) ++ ")")
        case Done{unit}: IO.pure(Result<&1,&1,U32 & String,String>,Done{token})

def renew_locked(+path: String, +directory: String, +oauth: U32, +legacy: U32, +storage: U32) -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    result : Result<&1,&1,U32 & String,String> <- read_file(path,before => request_refresh(path,before,Held{directory,oauth,legacy,storage}))
    released : Result<&1,&1,U32 & String,Unit> <- CF.CredentialFile.release(directory,oauth,legacy,storage)
    unlocked(path,result,released)

def lock_acquired(+path: String, +directory: String, acquired: Result<&1,&1,U32 & String,U32 & (U32 & U32)>) -> IO(Result<&1,&1,U32 & String,String>):
  match acquired:
    case Fail{(code,+detail)}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(code,"could not take the Claude Code credential locks for " ++ directory ++ " (" ++ detail ++ "); retry when the account's login operation finishes")})
    case Done{leases}:
      (oauth,others) = leases
      (legacy,storage) = others
      renew_locked(path,directory,oauth,legacy,storage)

def login_directory(+path: String, +directory: String) -> IO(Result<&1,&1,U32 & String,String>):
  read_file(path,before =>
    do IO<Result<&1,&1,U32 & String,String>>:
      acquired : Result<&1,&1,U32 & String,U32 & (U32 & U32)> <- CF.CredentialFile.acquire(directory)
      lock_acquired(path,directory,acquired))

def from_directory(+path: String, +filename: String, actual: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match actual:
    case Fail{(+code,detail)}: refused(absent_code(code),path,"could not resolve the directory containing " ++ path ++ " (" ++ U32.show(code) ++ ")")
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
