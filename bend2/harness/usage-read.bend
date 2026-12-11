import Base
import ../src/coordinator/credential-reference.bend as Reference
import ../src/git/text.bend as Tx
import ../src/host/clock.bend as Clock
import ../src/host/http.bend as Http
import ../src/host/text.bend as Text
import ../src/host/sqlite.bend as DB
import ../src/host/process.bend as P
import ../src/json/canonical.bend as J
import ../src/coordinator/commands.bend as C
import ../src/coordinator/usage-reads.bend as UR
import ../src/coordinator/zai-quota.bend as Zai
import ../src/coordinator/deepseek-usage.bend as Deepseek
import ../src/coordinator/kimi-usage.bend as Kimi
import ../src/coordinator/claude-usage.bend as Claude
import ./claude-login.bend as ClaudeLogin
import ../src/host/posix.bend as Posix
import ./usage-response.bend as Response
import ../src/coordinator/codex-rate-limits.bend as Codex
import ../src/coordinator/muse-usage.bend as Muse
import ../src/coordinator/omp-usage.bend as Omp
import ../src/coordinator/harness-process.bend as H
import ../src/coordinator/vibe-client.bend as Vibe
import ../src/coordinator/agy-usage.bend as Agy
import ../src/host/files.bend as F

# usage-read PROVIDER CREDENTIAL_REF (#1025). Performs one live read of the provider's
# usage API and prints one baton2-usage-read-v1 document: the normalized windows, or
# the exact reason the provider could not be read. The credential is read from the
# named reference inside this process, travels only in the request, and is absent
# from the printed document. The process exits 0 for a readable and an unreadable
# read, and 2 for a bad invocation.
#
# OMP references select the profile's models.yml or agent.db. claude-oauth:PATH
# names the Claude Code credentials file. codex-home:PATH and muse-home:PATH
# select the native client's login store. file:PATH reads an API key in place.
# The optional third argument supplies the seat's recorded client executable.
# BATON_CODEX_BIN can override the Codex executable.

def print_unreadable(+provider: String, +source: String, +observed: String, +reason: String) -> IO(Unit):
  IO.print(UR.unreadable_document(provider,source,observed,reason))

def scheme_of(reference: String) -> String:
  Reference.kind(reference)

def after_colon(text: String) -> String:
  match text:
    case SNil{}: ""
    case SCon{head,+tail}: Bool.pick(Unit -> String,Char.is_eq(head,Char.from_u32(58)),u => tail,u => after_colon(tail))(Unit{})

def env_value(found: Result<&1,&1,U32 & String,String>) -> String:
  match found:
    case Fail{error}: ""
    case Done{+value}: Tx.trim_nl(value)

# --- credentials ---------------------------------------------------------------

# The apiKey of one provider block: the line '    apiKey: VALUE' under the
# two-space header 'BLOCK:' of the providers map, without quotes.
def models_key_sql(+text: String, +block: String) -> String:
  "WITH RECURSIVE lines(n,line,rest) AS (SELECT 0,'',replace(" ++ C.q(text) ++ ",char(13),'')||char(10) UNION ALL SELECT n+1,substr(rest,1,instr(rest,char(10))-1),substr(rest,instr(rest,char(10))+1) FROM lines WHERE rest<>''),"
  ++ " headed(line,header) AS (SELECT l.line,(SELECT h.line FROM lines h WHERE h.n<=l.n AND (h.line GLOB '  [^ ]*' OR h.line GLOB '[^ #]*') ORDER BY h.n DESC LIMIT 1) FROM lines l)"
  ++ " SELECT coalesce((SELECT trim(trim(substr(line,12)),'\"''') FROM headed WHERE line GLOB '    apiKey:*' AND rtrim(header)=" ++ C.q("  " ++ block ++ ":") ++ " LIMIT 1),'');"

def secret_safe(+secret: String) -> Bool:
  Bool.and(Bool.not(String.is_empty(secret)),
    Bool.and(Bool.not(String.contains(secret,SCon{Char.from_u32(0),SNil{}})),
      Bool.and(Bool.not(String.contains(secret,SCon{Char.from_u32(10),SNil{}})),
        Bool.not(String.contains(secret,SCon{Char.from_u32(13),SNil{}})))))

def secret_checked(+secret: String, +reference: String) -> Result<&1,&1,String,String>:
  Bool.pick(Result<&1,&1,String,String>,secret_safe(secret),Done{secret},Fail{"the credential at " ++ reference ++ " is empty or contains a control character"})

def models_key_found(+reference: String, found: Result<&1,&1,U32 & String,String>) -> Result<&1,&1,String,String>:
  match found:
    case Fail{(code,detail)}: Fail{"the models.yml scan failed: " ++ U32.show(code)}
    case Done{+value}: secret_checked(Tx.trim_nl(value),reference)

def models_text_for(+reference: String, +block: String, read: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,String,String>):
  match read:
    case Fail{(code,detail)}: IO.pure(Result<&1,&1,String,String>,Fail{"cannot read the models.yml of " ++ reference ++ ": " ++ U32.show(code) ++ " " ++ detail})
    case Done{+text}: do IO<Result<&1,&1,String,String>>:
      found : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",models_key_sql(text,block))
      IO.pure(Result<&1,&1,String,String>,models_key_found(reference,found))

def models_text(+reference: String, read: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,String,String>):
  models_text_for(reference,after_colon(reference),read)

def models_home(+reference: String, home: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,String,String>):
  match home:
    case Fail{error}: IO.pure(Result<&1,&1,String,String>,Fail{"HOME is not set, so " ++ reference ++ " cannot be resolved"})
    case Done{+path}: do IO<Result<&1,&1,String,String>>:
      read : Result<&1,&1,U32 & String,String> <- Text.Text.read(Tx.trim_nl(path) ++ "/models.yml")
      models_text(reference,read)

def file_text(+reference: String, read: Result<&1,&1,U32 & String,String>) -> Result<&1,&1,String,String>:
  match read:
    case Fail{(code,detail)}: Fail{"cannot read the credential file of " ++ reference ++ ": " ++ U32.show(code)}
    case Done{+text}: secret_checked(Tx.trim_nl(text),reference)

# omp-auth:PROVIDER: the key field of the newest enabled auth_credentials row for the
# provider in $HOME/.omp/agent/agent.db, opened read-only. A provider whose only rows
# are disabled answers the recorded disabled cause.
def omp_auth_sql(+provider: String) -> String:
  "SELECT coalesce((SELECT 'key'||char(31)||json_extract(data,'$.key') FROM auth_credentials WHERE provider=" ++ C.q(provider) ++ " AND disabled_cause IS NULL AND json_valid(data) AND json_extract(data,'$.key') IS NOT NULL ORDER BY updated_at DESC,id DESC LIMIT 1),(SELECT 'disabled'||char(31)||'1' FROM auth_credentials WHERE provider=" ++ C.q(provider) ++ " AND disabled_cause IS NOT NULL ORDER BY updated_at DESC,id DESC LIMIT 1),'none'||char(31));"

def stored_key(+reference: String, fields: List<&2,String>) -> Result<&1,&1,String,String>:
  match fields:
    case "key" <> +value <> Nil{}: secret_checked(value,reference)
    case "disabled" <> cause <> Nil{}: Fail{"the credential for " ++ reference ++ " is disabled; renew it in the selected client store"}
    case other: Fail{"no usable credential is recorded for " ++ reference}

def stored_found(+reference: String, found: Result<&1,&1,U32 & String,String>) -> Result<&1,&1,String,String>:
  match found:
    case Fail{(code,detail)}: Fail{"cannot read the credential store of " ++ reference ++ ": " ++ U32.show(code) ++ " " ++ detail}
    case Done{+text}: stored_key(reference,String.split(Tx.trim_nl(text),Char.from_u32(31)))

def omp_auth_home(+reference: String, home: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,String,String>):
  match home:
    case Fail{error}: IO.pure(Result<&1,&1,String,String>,Fail{"HOME is not set, so " ++ reference ++ " cannot be resolved"})
    case Done{+path}: do IO<Result<&1,&1,String,String>>:
      found : Result<&1,&1,U32 & String,String> <- DB.Sql.read(Tx.trim_nl(path) ++ "/agent.db",omp_auth_sql(after_colon(reference)))
      IO.pure(Result<&1,&1,String,String>,stored_found(reference,found))

def claude_oauth_resolved(+reference: String, found: Result<&1,&1,U32 & String,String>) -> Result<&1,&1,String,String>:
  match found:
    case Fail{(code,+detail)}: Fail{detail}
    case Done{+value}: secret_checked(Tx.trim_nl(value),reference)

def claude_oauth_home(home: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  match home:
    case Fail{error}: IO.pure(Result<&1,&1,U32 & String,String>,Fail{(1,"Set HOME or CLAUDE_CONFIG_DIR to locate the Claude Code login")})
    case Done{+path}: ClaudeLogin.access_token(Tx.trim_nl(path) ++ "/.claude/.credentials.json")

def claude_oauth_default() -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    config : Result<&1,&1,U32 & String,String> <- IO.get_env("CLAUDE_CONFIG_DIR")
    +directory : String = env_value(config)
    Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(directory),
      do IO<Result<&1,&1,U32 & String,String>>:
        home : Result<&1,&1,U32 & String,String> <- IO.get_env("HOME")
        claude_oauth_home(home),
      ClaudeLogin.access_token(directory ++ "/.credentials.json"))

# The access token, or the login module's failure code and reason.
def claude_oauth_found(+reference: String) -> IO(Result<&1,&1,U32 & String,String>):
  Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(after_colon(reference)),claude_oauth_default(),ClaudeLogin.access_token(after_colon(reference)))

def claude_oauth(+reference: String) -> IO(Result<&1,&1,String,String>):
  do IO<Result<&1,&1,String,String>>:
    found : Result<&1,&1,U32 & String,String> <- claude_oauth_found(reference)
    IO.pure(Result<&1,&1,String,String>,claude_oauth_resolved(reference,found))

def omp_default_from_home(home: Result<&1,&1,U32 & String,String>) -> Result<&1,&1,U32 & String,String>:
  match home:
    case Fail{error}: Fail{error}
    case Done{+path}: Done{Tx.trim_nl(path) ++ "/.omp/agent"}

def omp_default_from_env(configured: Result<&1,&1,U32 & String,String>) -> IO(Result<&1,&1,U32 & String,String>):
  +path = env_value(configured)
  Bool.pick(IO(Result<&1,&1,U32 & String,String>),String.is_empty(path),
    do IO<Result<&1,&1,U32 & String,String>>:
      home : Result<&1,&1,U32 & String,String> <- IO.get_env("HOME")
      IO.pure(Result<&1,&1,U32 & String,String>,omp_default_from_home(home)),
    IO.pure(Result<&1,&1,U32 & String,String>,Done{path}))

def omp_default_store() -> IO(Result<&1,&1,U32 & String,String>):
  do IO<Result<&1,&1,U32 & String,String>>:
    configured : Result<&1,&1,U32 & String,String> <- IO.get_env("PI_CODING_AGENT_DIR")
    omp_default_from_env(configured)

def resolve_scheme(+scheme: String, +reference: String) -> IO(Result<&1,&1,String,String>):
  match scheme:
    case "omp-models": do IO<Result<&1,&1,String,String>>:
      home : Result<&1,&1,U32 & String,String> <- omp_default_store()
      models_home(reference,home)
    case "file": do IO<Result<&1,&1,String,String>>:
      read : Result<&1,&1,U32 & String,String> <- Text.Text.read(after_colon(reference))
      IO.pure(Result<&1,&1,String,String>,file_text(reference,read))
    case "omp-auth": do IO<Result<&1,&1,String,String>>:
      home : Result<&1,&1,U32 & String,String> <- omp_default_store()
      omp_auth_home(reference,home)
    case "claude-oauth": claude_oauth(reference)
    case _: IO.pure(Result<&1,&1,String,String>,Fail{"unsupported credential reference; accepted forms: " ++ Reference.http_forms()})

# OMP launches use this store directory through PI_CODING_AGENT_DIR.
def resolve_store(+provider: String, +store: String) -> IO(Result<&1,&1,String,String>):
  Bool.pick(IO(Result<&1,&1,String,String>),String.eq(provider,"deepseek"),
    do IO<Result<&1,&1,String,String>>:
      found : Result<&1,&1,U32 & String,String> <- DB.Sql.read(store ++ "/agent.db",omp_auth_sql(provider))
      IO.pure(Result<&1,&1,String,String>,stored_found(store,found)),
    do IO<Result<&1,&1,String,String>>:
      read : Result<&1,&1,U32 & String,String> <- Text.Text.read(store ++ "/models.yml")
      models_text_for(store,provider,read))

def resolve(+provider: String, +reference: String) -> IO(Result<&1,&1,String,String>):
  Bool.pick(IO(Result<&1,&1,String,String>),String.eq(scheme_of(reference),"store"),resolve_store(provider,reference),resolve_scheme(scheme_of(reference),reference))

# --- the parsed answer -----------------------------------------------------------

def response_unreadable(+provider: String, +source: String, +observed: String, +reason: String, +raw: String) -> IO(Unit):
  IO.print(UR.unreadable_response(provider,source,observed,reason,raw))

def response_document(+provider: String, +source: String, +observed: String, +raw: String, built: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  match built:
    case Fail{(code,detail)}: response_unreadable(provider,source,observed,"the response parser failed: " ++ U32.show(code),raw)
    case Done{+document}: IO.print(Tx.trim_nl(document))

def response_checked(+provider: String, +source: String, +observed: String, +raw: String, +windows: String, result: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  match result:
    case Fail{(code,detail)}: response_unreadable(provider,source,observed,"the response parser failed: " ++ U32.show(code),raw)
    case Done{+value}: do IO<Unit>:
      +problem : String = Tx.trim_nl(value)
      Bool.pick(IO(Unit),String.is_empty(problem),
        do IO<Unit>:
          built : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",UR.read_response_sql(provider,source,observed,windows,raw))
          response_document(provider,source,observed,raw,built),
        response_unreadable(provider,source,observed,problem,raw))

def response_parsed(+provider: String, +source: String, +observed: String, +windows: String, +problem_sql: String, +raw: String) -> IO(Unit):
  do IO<Unit>:
    problem : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",problem_sql)
    response_checked(provider,source,observed,raw,windows,problem)

def status_ok(+status: String) -> Bool:
  Tx.starts_with(Tx.trim_nl(status),"2")

def http_next(+provider: String, +status: String) -> String:
  Bool.pick(String,Bool.or(String.eq(status,"401"),String.eq(status,"403")),
    Bool.pick(String,String.eq(provider,"claude"),"; renew the selected Claude Code login with claude auth login","; update this account's key in the selected client store"),
    "; check provider availability and retry the usage read")

def http_body(+provider: String, +source: String, +observed: String, windows: String -> String, problem: String -> String, +status: String, +body: String) -> IO(Unit):
  Bool.pick(IO(Unit),status_ok(status),response_parsed(provider,source,observed,windows(body),problem(body),body),
    response_unreadable(provider,source,observed,provider ++ " answered HTTP " ++ Tx.trim_nl(status) ++ http_next(provider,Tx.trim_nl(status)),body))

def filtered(+provider: String, +source: String, +observed: String, use: String -> IO(Unit), clean: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  match clean:
    case Fail{(code,detail)}: print_unreadable(provider,source,observed,"the response could not be checked for credentials: " ++ U32.show(code))
    case Done{+value}: use(String.take(value,Nat.sub(String.length(value),1n)))

def filter_response(+provider: String, +source: String, +observed: String, +body: String, +key: String, use: String -> IO(Unit)) -> IO(Unit):
  do IO<Unit>:
    clean : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",Response.safe_sql(body,source,provider,key))
    filtered(provider,source,observed,use,clean)

def http_respond(+provider: String, +source: String, +observed: String, windows: String -> String, problem: String -> String, +key: String, result: Result<&1,&1,U32 & String,String & String>) -> IO(Unit):
  match result:
    case Fail{(code,detail)}: print_unreadable(provider,source,observed,"the " ++ provider ++ " request failed: " ++ U32.show(code))
    case Done{(+status,+body)}:
      filter_response(provider,source,observed,body,key,clean => http_body(provider,source,observed,windows,problem,status,clean))

def http_resolved(+provider: String, +source: String, +observed: String, request: String -> IO(Result<&1,&1,U32 & String,String & String>), windows: String -> String, problem: String -> String, resolved: Result<&1,&1,String,String>) -> IO(Unit):
  match resolved:
    case Fail{+reason}: print_unreadable(provider,source,observed,reason)
    case Done{+key}: do IO<Unit>:
      result : Result<&1,&1,U32 & String,String & String> <- request(key)
      http_respond(provider,source,observed,windows,problem,key,result)

def read_http(+provider: String, +source: String, +observed: String, +reference: String, request: String -> IO(Result<&1,&1,U32 & String,String & String>), windows: String -> String, problem: String -> String) -> IO(Unit):
  do IO<Unit>:
    resolved : Result<&1,&1,String,String> <- resolve(provider,reference)
    http_resolved(provider,source,observed,request,windows,problem,resolved)

# --- z.ai ------------------------------------------------------------------------

def zai_request(+key: String) -> IO(Result<&1,&1,U32 & String,String & String>):
  Http.Http.request("GET","https://api.z.ai/api/monitor/usage/quota/limit","Authorization: Bearer " ++ key ++ "\nAccept: application/json\nUser-Agent: baton2-usage-read/1.0\n","")

# --- DeepSeek ---------------------------------------------------------------------

def deepseek_request(+key: String) -> IO(Result<&1,&1,U32 & String,String & String>):
  Http.Http.request("GET","https://api.deepseek.com/user/balance","Authorization: Bearer " ++ key ++ "\nAccept: application/json\nUser-Agent: baton2-usage-read/1.0\n","")

def read_deepseek(+observed: String, +reference: String) -> IO(Unit):
  read_http("deepseek",Deepseek.deepseek_source(),observed,reference,key => deepseek_request(key),response => Deepseek.deepseek_windows_sql(response),response => Deepseek.deepseek_problem_sql(response))

# --- Kimi Code ----------------------------------------------------------------------

def kimi_request(+key: String) -> IO(Result<&1,&1,U32 & String,String & String>):
  Http.Http.request("GET","https://api.kimi.com/coding/v1/usages","Authorization: Bearer " ++ key ++ "\nAccept: application/json\nUser-Agent: baton2-usage-read/1.0\n","")

# --- providers without a readable usage API ----------------------------------------

# Anthropic API credit (an api_key account): the Admin usage and cost API reports past
# usage and spend; no documented endpoint for the remaining credit balance was found.
def claude_credit_reason() -> String:
  "no documented endpoint for the remaining API credit balance was found; the usage and cost API reports past usage and spend only"

# Claude Max (claude-oauth): GET https://api.anthropic.com/api/oauth/usage with the
# account's OAuth access token and the anthropic-beta header the endpoint requires.
def claude_request(+key: String) -> IO(Result<&1,&1,U32 & String,String & String>):
  Http.Http.request("GET","https://api.anthropic.com/api/oauth/usage","Authorization: Bearer " ++ key ++ "\nanthropic-beta: oauth-2025-04-20\nAccept: application/json\nUser-Agent: baton2-usage-read/1.0\n","")

# Claude Code keeps a Linux login only in the credentials file, so that file's
# absence or its expired login without a refresh token needs a new sign-in. A
# macOS login can be held in Keychain, so a file failure there stays unclassified.
def claude_credential(+linux: Bool, +code: U32) -> String:
  Bool.pick(String,Bool.not(linux),"",Bool.pick(String,U32.is_eq(code,ClaudeLogin.credential_missing()),"missing",Bool.pick(String,U32.is_eq(code,ClaudeLogin.login_required()),"loginRequired","")))

def is_linux(platform: Result<&1,&1,U32 & String,String>) -> Bool:
  match platform:
    case Fail{error}: False{}
    case Done{value}: String.eq(Tx.trim_nl(value),"linux")

def claude_unresolved(+observed: String, +reason: String, +credential: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(credential),print_unreadable("claude",Claude.claude_source(),observed,reason),
    IO.print(UR.unreadable_credential_document("claude",Claude.claude_source(),observed,reason,credential)))

def claude_found(+observed: String, +reference: String, found: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  match found:
    case Fail{(+code,+reason)}: do IO<Unit>:
      platform : Result<&1,&1,U32 & String,String> <- Posix.HostPosix.platform()
      claude_unresolved(observed,reason,claude_credential(is_linux(platform),code))
    case Done{+value}: http_resolved("claude",Claude.claude_source(),observed,key => claude_request(key),response => Claude.claude_windows_sql(response),response => Claude.claude_problem_sql(response),secret_checked(Tx.trim_nl(value),reference))

def read_claude_max(+observed: String, +reference: String) -> IO(Unit):
  do IO<Unit>:
    found : Result<&1,&1,U32 & String,String> <- claude_oauth_found(reference)
    claude_found(observed,reference,found)

# An API-key reference is an Anthropic API-credit account, which has no usage read.
def read_claude(+observed: String, +reference: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.eq(scheme_of(reference),"claude-oauth"),read_claude_max(observed,reference),print_unreadable("claude","",observed,claude_credit_reason()))

# --- Native subscription clients ---------------------------------------------------

def rpc_source(+provider: String) -> String:
  Bool.pick(String,String.eq(provider,"muse"),Muse.muse_source(),Codex.codex_source())

def rpc_next(+provider: String) -> String:
  Bool.pick(String,String.eq(provider,"muse"),
    "; verify the selected profile with muse /login and use a Muse version with usage/refresh",
    "; verify the selected CODEX_HOME with codex login status and run codex login if needed")

def rpc_initialize(+provider: String) -> String:
  "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"clientInfo\":{\"name\":\"baton2-usage-read\",\"version\":\"1.0\"}"
    ++ Bool.pick(String,String.eq(provider,"muse"),",\"capabilities\":{\"experimentalApi\":true}","") ++ "}}\n"

def rpc_read_request(+provider: String) -> String:
  "{\"jsonrpc\":\"2.0\",\"method\":\"initialized\"}\n{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":"
    ++ J.string_literal(Bool.pick(String,String.eq(provider,"muse"),"usage/refresh","account/rateLimits/read")) ++ ",\"params\":{}}\n"

def rpc_line_sql(+line: String) -> String:
  "WITH frame(j) AS (VALUES(" ++ C.q(line) ++ ")) SELECT CASE WHEN NOT json_valid(j) THEN 'other' WHEN coalesce(json_extract(j,'$.id'),0) NOT IN (1,2) THEN 'other' WHEN json_type(j,'$.error') IS NOT NULL THEN 'error'||char(31)||coalesce(CAST(CASE WHEN json_type(j,'$.error.code')='integer' THEN json_extract(j,'$.error.code') END AS TEXT),'unreported') WHEN json_extract(j,'$.id')=1 THEN 'initialized' ELSE 'result' END FROM frame;"

@unsafe
def rpc_drain_lines(+handle: U32, line: Result<&1,&1,U32 & String,Maybe<String>>) -> IO(Unit):
  match line:
    case Fail{error}: IO.pure(Unit,Unit{})
    case Done{value}:
      match value:
        case None{}: IO.pure(Unit,Unit{})
        case Some{text}: do IO<Unit>:
          next : Result<&1,&1,U32 & String,Maybe<String>> <- P.ProcessChild.read_line(handle)
          rpc_drain_lines(handle,next)

# Closing stdin starts app-server shutdown. Consume its remaining notifications
# while it exits so its stdout writes can complete.
def rpc_finish(+handle: U32) -> IO(Unit):
  do IO<Unit>:
    closed : Result<&1,&1,U32 & String,Unit> <- P.ProcessChild.close_stdin(handle)
    next : Result<&1,&1,U32 & String,Maybe<String>> <- P.ProcessChild.read_line(handle)
    drained : Unit <- rpc_drain_lines(handle,next)
    waited : Result<&1,&1,U32 & String,String> <- P.ProcessChild.wait(handle)
    IO.pure(Unit,Unit{})

def wait_text(waited: Result<&1,&1,U32 & String,String>) -> String:
  match waited:
    case Done{+status}: Tx.trim_nl(status)
    case Fail{(code,detail)}: "status unavailable: " ++ detail

def rpc_ended(+provider: String, +handle: U32, +observed: String) -> IO(Unit):
  do IO<Unit>:
    closed : Result<&1,&1,U32 & String,Unit> <- P.ProcessChild.close_stdin(handle)
    waited : Result<&1,&1,U32 & String,String> <- P.ProcessChild.wait(handle)
    print_unreadable(provider,rpc_source(provider),observed,"the client exited before answering (" ++ wait_text(waited) ++ ")" ++ rpc_next(provider))

def rpc_windows(+provider: String, +observed: String, +raw: String, +result: String) -> IO(Unit):
  match provider:
    case "muse": response_parsed(provider,Muse.muse_source(),observed,Muse.muse_windows_sql(result),Muse.muse_problem_sql(result),raw)
    case _: response_parsed(provider,Codex.codex_source(),observed,Codex.codex_windows_sql(result),Codex.codex_problem_sql(result),raw)

def rpc_result(+provider: String, +observed: String, +raw: String, found: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  match found:
    case Fail{(code,detail)}: print_unreadable(provider,rpc_source(provider),observed,"the response parser failed: " ++ U32.show(code))
    case Done{+result}: rpc_windows(provider,observed,raw,result)

def rpc_extract(+provider: String, +observed: String, +raw: String) -> IO(Unit):
  do IO<Unit>:
    result : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:","SELECT coalesce(json_extract(" ++ C.q(raw) ++ ",'$.result'),'null');")
    rpc_result(provider,observed,raw,result)

def role_text(classified: Result<&1,&1,U32 & String,String>) -> String:
  match classified:
    case Fail{error}: ""
    case Done{+role}: Tx.trim_nl(role)

def rpc_classified(+provider: String, +handle: U32, +observed: String, +raw: String, fields: List<&2,String>) -> IO(Bool):
  match fields:
    case "result" <> Nil{}: do IO<Bool>:
      finished : Unit <- rpc_finish(handle)
      printed : Unit <- filter_response(provider,rpc_source(provider),observed,raw,"",clean => rpc_extract(provider,observed,clean))
      IO.pure(Bool,True{})
    case "initialized" <> Nil{}: do IO<Bool>:
      wrote : Result<&1,&1,U32 & String,Unit> <- P.ProcessChild.write(handle,rpc_read_request(provider))
      IO.pure(Bool,False{})
    case "error" <> +code <> Nil{}: do IO<Bool>:
      finished : Unit <- rpc_finish(handle)
      printed : Unit <- filter_response(provider,rpc_source(provider),observed,raw,"",clean =>
        response_unreadable(provider,rpc_source(provider),observed,"the client returned JSON-RPC error " ++ code ++ rpc_next(provider),clean))
      IO.pure(Bool,True{})
    case other: IO.pure(Bool,False{})

@unsafe
def rpc_lines(+provider: String, +handle: U32, +observed: String, line: Result<&1,&1,U32 & String,Maybe<String>>) -> IO(Unit):
  match line:
    case Fail{(code,detail)}: do IO<Unit>:
      finished : Unit <- rpc_finish(handle)
      print_unreadable(provider,rpc_source(provider),observed,"reading the client failed (" ++ U32.show(code) ++ ")" ++ rpc_next(provider))
    case Done{value}:
      match value:
        case None{}: rpc_ended(provider,handle,observed)
        case Some{+text}: do IO<Unit>:
          +raw : String = Tx.trim_nl(text)
          role : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",rpc_line_sql(raw))
          +done : Bool <- rpc_classified(provider,handle,observed,raw,String.split(role_text(role),Char.from_u32(31)))
          next : Result<&1,&1,U32 & String,Maybe<String>> <- Bool.pick(IO(Result<&1,&1,U32 & String,Maybe<String>>),done,IO.pure(Result<&1,&1,U32 & String,Maybe<String>>,Done{None{}}),P.ProcessChild.read_line(handle))
          Bool.pick(IO(Unit),done,IO.pure(Unit,Unit{}),rpc_lines(provider,handle,observed,next))

def rpc_spawned(+provider: String, +observed: String, spawned: Result<&1,&1,U32 & String,U32>) -> IO(Unit):
  match spawned:
    case Fail{(code,detail)}: print_unreadable(provider,rpc_source(provider),observed,"the client did not start (" ++ U32.show(code) ++ ")" ++ rpc_next(provider))
    case Done{+handle}: do IO<Unit>:
      wrote : Result<&1,&1,U32 & String,Unit> <- P.ProcessChild.write(handle,rpc_initialize(provider))
      first : Result<&1,&1,U32 & String,Maybe<String>> <- P.ProcessChild.read_line(handle)
      rpc_lines(provider,handle,observed,first)

def codex_spawn(+observed: String, +reference: String, +recorded: String) -> IO(Unit):
  do IO<Unit>:
    configured : Result<&1,&1,U32 & String,String> <- IO.get_env("BATON_CODEX_BIN")
    +executable : String <- IO.pure(String,Codex.codex_executable(env_value(configured),recorded))
    spawned : Result<&1,&1,U32 & String,U32> <- P.ProcessChild.spawn(P.argv(Codex.codex_app_server_argv(after_colon(reference),executable)),".","/dev/null")
    rpc_spawned("codex",observed,spawned)

def read_codex(+observed: String, +reference: String, +recorded: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.eq(scheme_of(reference),"codex-home"),codex_spawn(observed,reference,recorded),print_unreadable("codex",Codex.codex_source(),observed,"unsupported credential reference; accepted forms: " ++ Reference.describe(["codex-home"])))

def vibe_output(+observed: String, run: Result<&1,&1,U32 & String,H.Capture>) -> IO(Unit):
  match run:
    case Fail{(code,detail)}: print_unreadable("mistral","Vibe account/read",observed,detail)
    case Done{H.Captured{+status,out,err}}:
      Bool.pick(IO(Unit),String.eq(status,"exit 0"),IO.print(out),print_unreadable("mistral","Vibe account/read",observed,status))

def vibe_quota(+observed: String, reference: String, +recorded: String) -> IO(Unit):
  do IO<Unit>:
    cmd : String = Bool.pick(String,String.is_empty(recorded),"vibe",recorded)
    args : List<String> <- Vibe.arguments("quota",cmd,[observed],after_colon(reference))
    run : Result<&1,&1,U32 & String,H.Capture> <- H.capture(args,".","/dev/null")
    vibe_output(observed,run)

def muse_argv(+home: String, +executable: String) -> List<String>:
  Bool.pick(List<String>,String.is_empty(home),
    ["/usr/bin/env","MUSE_NO_AUTO_UPDATE=1",executable,"serve","--no-session-log"],
    ["/usr/bin/env","MUSE_NO_AUTO_UPDATE=1","XDG_CONFIG_HOME=" ++ home,executable,"serve","--no-session-log"])

def muse_spawn(+observed: String, +reference: String, +recorded: String) -> IO(Unit):
  do IO<Unit>:
    +executable : String = Bool.pick(String,String.is_empty(recorded),"muse",recorded)
    spawned : Result<&1,&1,U32 & String,U32> <- P.ProcessChild.spawn(P.argv(muse_argv(after_colon(reference),executable)),".","/dev/null")
    rpc_spawned("muse",observed,spawned)

def read_muse(+observed: String, +reference: String, +recorded: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.eq(scheme_of(reference),"muse-home"),muse_spawn(observed,reference,recorded),print_unreadable("muse",Muse.muse_source(),observed,"use " ++ Reference.describe(["muse-home"]) ++ " to select the Muse login"))

def omp_next(+provider: String) -> String:
  "; run omp usage --provider " ++ provider ++ " in the selected profile to verify its login"

def omp_response(+provider: String, +observed: String, +clean: String) -> IO(Unit):
  response_parsed(provider,Omp.source(),observed,Omp.windows_sql(provider,clean),Omp.problem_sql(provider,clean),clean)

def omp_capture(+provider: String, +observed: String, +status: String, +out: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.eq(status,"exit 0"),
    filter_response(provider,Omp.source(),observed,out,"",clean => omp_response(provider,observed,clean)),
    print_unreadable(provider,Omp.source(),observed,"OMP usage ended with " ++ status ++ omp_next(provider)))

def omp_output(+provider: String, +observed: String, result: Result<&1,&1,U32 & String,H.Capture>) -> IO(Unit):
  match result:
    case Done{H.Captured{+status,+out,err}}: omp_capture(provider,observed,status,out)
    case Fail{(code,detail)}: print_unreadable(provider,Omp.source(),observed,"could not read OMP usage (" ++ U32.show(code) ++ ")" ++ omp_next(provider))

def omp_argv(+provider: String, +reference: String, +executable: String) -> List<String>:
  prefix = Bool.pick(List<String>,String.eq(scheme_of(reference),"store"),["/usr/bin/env","PI_CODING_AGENT_DIR=" ++ reference],Nil{})
  List.append(&1,String,prefix,[executable,"usage","--json","--redact","--no-extensions","--provider",provider])

def read_omp(+provider: String, +reference: String, +observed: String, +recorded: String) -> IO(Unit):
  do IO<Unit>:
    +executable : String = Bool.pick(String,String.is_empty(recorded),"omp",recorded)
    run : Result<&1,&1,U32 & String,H.Capture> <- H.capture(omp_argv(provider,reference,executable),".","/dev/null")
    omp_output(provider,observed,run)

def omp_or_key(+provider: String, +source: String, +observed: String, +reference: String, +recorded: String, request: String -> IO(Result<&1,&1,U32 & String,String & String>), windows: String -> String, problem: String -> String, resolved: Result<&1,&1,String,String>) -> IO(Unit):
  match resolved:
    case Done{+key}: http_resolved(provider,source,observed,request,windows,problem,Done{key})
    case Fail{+reason}: Bool.pick(IO(Unit),Bool.or(String.is_empty(recorded),String.eq(scheme_of(reference),"file")),
      print_unreadable(provider,source,observed,reason ++ "; verify the account key in the selected OMP profile"),
      read_omp(provider,reference,observed,recorded))

def read_omp_key(+provider: String, +source: String, +observed: String, +reference: String, +recorded: String, request: String -> IO(Result<&1,&1,U32 & String,String & String>), windows: String -> String, problem: String -> String) -> IO(Unit):
  do IO<Unit>:
    credential : Result<&1,&1,String,String> <- resolve(provider,reference)
    omp_or_key(provider,source,observed,reference,recorded,request,windows,problem,credential)

# --- Antigravity CLI -----------------------------------------------------------------

# agy reads the account signed in under the home of the user running Baton.
# A successful quota read comes from an account sign-in, which agy distinguishes
# from a Gemini API key session that has no account quota.
def agy_document_sql(+observed: String, +raw: String) -> String:
  "SELECT json_patch(json_set(" ++ UR.read_document_expr("antigravity",Agy.source(),observed,Agy.windows_sql(raw)) ++ ",'$.rawResponse'," ++ C.q(raw) ++ "),"
  ++ "json_object('funding','subscription','plan'," ++ Agy.plan_sql(raw) ++ "));"

def agy_checked(+observed: String, +raw: String, result: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  match result:
    case Fail{(code,detail)}: response_unreadable("antigravity",Agy.source(),observed,"the response parser failed: " ++ U32.show(code),raw)
    case Done{+value}: do IO<Unit>:
      +problem : String = Tx.trim_nl(value)
      Bool.pick(IO(Unit),String.is_empty(problem),
        do IO<Unit>:
          built : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",agy_document_sql(observed,raw))
          response_document("antigravity",Agy.source(),observed,raw,built),
        response_unreadable("antigravity",Agy.source(),observed,problem,raw))

def agy_response(+observed: String, +clean: String) -> IO(Unit):
  do IO<Unit>:
    problem : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",Agy.problem_sql(clean))
    agy_checked(observed,clean,problem)

def agy_classified(+observed: String, +status: String, signed_out: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  Bool.pick(IO(Unit),String.eq(env_value(signed_out),"1"),
    IO.print(UR.unreadable_credential_document("antigravity",Agy.source(),observed,"agy reports that no account is signed in; run agy interactively as the account that runs Baton and sign in","loginRequired")),
    print_unreadable("antigravity",Agy.source(),observed,"agy usage ended with " ++ status))

def agy_output(+observed: String, run: Result<&1,&1,U32 & String,H.Capture>) -> IO(Unit):
  match run:
    case Fail{(code,detail)}: print_unreadable("antigravity",Agy.source(),observed,"agy did not start (" ++ U32.show(code) ++ ")")
    case Done{H.Captured{+status,+out,+err}}:
      Bool.pick(IO(Unit),String.eq(status,"exit 0"),
        filter_response("antigravity",Agy.source(),observed,out,"",clean => agy_response(observed,clean)),
        do IO<Unit>:
          signed_out : Result<&1,&1,U32 & String,String> <- DB.Sql.query(":memory:",Agy.signed_out_sql(err))
          agy_classified(observed,status,signed_out))

# One agy process supplies both the quota on stdout and, after a failure, the
# stderr that names a missing sign-in. Its stderr goes to a private staged file.
def agy_staged(+observed: String, +executable: String, stage: Result<&1,&1,U32 & String,String>) -> IO(Unit):
  match stage:
    case Fail{(code,detail)}: print_unreadable("antigravity",Agy.source(),observed,"the agy stderr directory could not be created (" ++ U32.show(code) ++ ")")
    case Done{+dir}: do IO<Unit>:
      +stderr : String = dir ++ "/stderr"
      run : Result<&1,&1,U32 & String,H.Capture> <- H.capture([executable,"usage","--json"],".",stderr)
      printed : Unit <- agy_output(observed,run)
      removed : Result<&1,&1,U32 & String,Unit> <- F.Files.remove(stderr)
      cleared : Result<&1,&1,U32 & String,Unit> <- F.Files.rmdir(dir)
      IO.pure(Unit,Unit{})

def read_agy(+observed: String, +reference: String, +recorded: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.is_empty(reference),
    do IO<Unit>:
      +executable : String = Bool.pick(String,String.is_empty(recorded),"agy",recorded)
      env : Result<&1,&1,U32 & String,String> <- IO.get_env("TMPDIR")
      stage : Result<&1,&1,U32 & String,String> <- H.directory(H.value_or(env,"/tmp") ++ "/baton-agy-usage-XXXXXXXXXX",".")
      agy_staged(observed,executable,stage),
    print_unreadable("antigravity",Agy.source(),observed,"Baton reads Antigravity quota only from the signed-in account of the user running Baton; this route selects an account store"))

# --- dispatch ------------------------------------------------------------------------

# recorded is the client executable from the seat or an empty string.
def read_provider(+provider: String, +reference: String, +observed: String, +recorded: String) -> IO(Unit):
  match provider:
    case "zai": read_omp_key(provider,Zai.zai_source(),observed,reference,recorded,key => zai_request(key),response => Zai.zai_windows_sql(response),response => Zai.zai_problem_sql(response))
    case "deepseek": read_deepseek(observed,reference)
    case "kimi-code": read_omp_key(provider,Kimi.kimi_source(),observed,reference,recorded,key => kimi_request(key),response => Kimi.kimi_windows_sql(response),response => Kimi.kimi_problem_sql(response))
    case "mistral": Bool.pick(IO(Unit),String.eq(scheme_of(reference),"vibe-home"),vibe_quota(observed,reference,recorded),print_unreadable("mistral","Vibe account/read",observed,"select the Vibe login with " ++ Reference.describe(["vibe-home"])))
    case "codex": read_codex(observed,reference,recorded)
    case "claude": read_claude(observed,reference)
    case "muse": read_muse(observed,reference,recorded)
    case "antigravity": read_agy(observed,reference,recorded)
    case _: Bool.pick(IO(Unit),Bool.or(Bool.and(String.is_empty(reference),Bool.not(String.is_empty(recorded))),String.eq(scheme_of(reference),"store")),read_omp(provider,reference,observed,recorded),print_unreadable(provider,"",observed,"select an OMP account store for the " ++ provider ++ " usage read"))

def configured_provider(+provider: String, +reference: String, +observed: String, +recorded: String) -> IO(Unit):
  Bool.pick(IO(Unit),String.starts_with(reference,"missing-profile:"),
    print_unreadable(provider,"",observed,"the store for account " ++ after_colon(reference) ++ " is missing; restore the account's profile binding"),
    read_provider(provider,reference,observed,recorded))

# A read without its observation clock cannot be ordered against the account's other
# reads, so a failed wall-clock read prints an unreadable document and makes no
# provider request. observedAt is null; the coordinator records its own clock.
def clock_failed(+provider: String, code: U32, detail: String) -> IO(Unit):
  print_unreadable(provider,"","null","the wall clock read failed: " ++ U32.show(code) ++ " " ++ detail)

def read_at(+provider: String, +reference: String, now: Result<&1,&1,U32 & String,String>, +recorded: String) -> IO(Unit):
  match now:
    case Fail{(code,detail)}: clock_failed(provider,code,detail)
    case Done{+value}: configured_provider(provider,reference,Tx.trim_nl(value),recorded)

def main_arguments(arguments: List<String>) -> IO(Unit):
  match arguments:
    case +provider <> +reference <> Nil{}: do IO<Unit>:
      now : Result<&1,&1,U32 & String,String> <- Clock.Clock.millis()
      read_at(provider,reference,now,"")
    case +provider <> +reference <> +recorded <> Nil{}: do IO<Unit>:
      now : Result<&1,&1,U32 & String,String> <- Clock.Clock.millis()
      read_at(provider,reference,now,recorded)
    case other: IO.die(Unit,2,"usage: usage-read PROVIDER CREDENTIAL_REF [CLIENT_EXECUTABLE]")

def main() -> IO(Unit):
  do IO<Unit>:
    arguments : List<String> <- IO.args()
    main_arguments(arguments)
