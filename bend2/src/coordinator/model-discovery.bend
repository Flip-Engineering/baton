# `baton models` lists the subscription routes of this project, the exact models
# each route can dispatch, and the remaining allowance of each subscription.
#
# A route is a harness and an account label. Routes come from DATABASE.profiles,
# from the last line of each session's profile record and from active accounts
# rows with subscription funding. A session with a harness and no profile record
# uses the client's native login: its route has an empty label and the client's
# default credential store. An inactive accounts row removes every route with the
# same harness and label. Routes with the same provider and label form one
# subscription; its seats are the sessions that draw on it.
#
# Each route's catalog is read from its own client with its own credential store
# bound, through the client's model list operation; no model is called. When a
# series identity registry is configured, dispatch refuses a model key that the
# registry does not map, so a catalog model without an exact registry key is
# listed under unmapped and not under models.
#
# Store paths, credential references and client paths are used for the reads and
# never printed.
import Base
import ../coordinator/commands.bend as C
import ./harness-process.bend as P
import ./subscription-fallback.bend as Subs
import ./usage-windows.bend as Windows
import ./model-allowance.bend as Allowance
import ./harness-catalog.bend as Catalog
import ./harness-installations.bend as Install
import ./vibe-client.bend as Vibe
import ../harness/codex-player.bend as Codex
import ../harness/omp-player.bend as Omp
import ../host/sqlite.bend as DB
import ../host/text.bend as Text
import ../host/control.bend as Host
import ../host/session-lock.bend as Lock
import ../git/process.bend as Process
import ../git/text.bend as Tx
import ../git/types.bend as T
import ../json/canonical.bend as J

# --- route candidates --------------------------------------------------------

def candidate(harness: String, account: String, store: String, seat: String) -> String:
  "{\"harness\":" ++ J.string_literal(harness) ++ ",\"account\":" ++ J.string_literal(account) ++ ",\"store\":" ++ J.string_literal(store) ++ ",\"seat\":" ++ J.string_literal(seat) ++ "}"

def listed_candidates(profiles: List<&2,Subs.Profile>) -> List<String>:
  match profiles:
    case Nil{}: Nil{}
    case +profile <> rest: Con{candidate(Subs.profile_harness(profile),Subs.profile_label(profile),Subs.profile_store(profile),""),listed_candidates(rest)}

def sessions_sql() -> String:
  "SELECT id||char(31)||harness||char(31)||lower(hex(id)) FROM sessions WHERE harness NOT IN ('','operator') AND instr(id||harness,char(31))=0 ORDER BY id;"

# A record written under another harness selects no profile for this harness.
def seat_profile(+harness: String, +seat: String, parsed: Maybe<&2,Subs.Profile>) -> String:
  match parsed:
    case None{}: candidate(harness,"","",seat)
    case Some{+profile}:
      Bool.pick(String,Bool.or(String.is_empty(Subs.profile_harness(profile)),String.eq(Subs.profile_harness(profile),harness)),
        candidate(harness,Subs.profile_label(profile),Subs.profile_store(profile),seat),
        candidate(harness,"","",seat))

def seat_record(+harness: String, +seat: String, read: Result<&1,&1,U32 & String,String>) -> String:
  match read:
    case Fail{error}: candidate(harness,"","",seat)
    case Done{text}: seat_profile(harness,seat,Subs.record_of(Subs.last_line(Tx.split_lines(text))))

def seat_entry(+db: String, fields: List<&2,String>) -> IO(String):
  match fields:
    case +seat <> +harness <> hex <> Nil{}: do IO<String>:
      read : Result<&1,&1,U32 & String,String> <- Text.Text.read(db ++ ".profile-" ++ hex)
      IO.pure(String,seat_record(harness,seat,read))
    case other: IO.pure(String,"")

def seat_candidates(+db: String, lines: List<String>) -> IO(List<String>):
  match lines:
    case Nil{}: IO.pure(List<String>,Nil{})
    case line <> rest: do IO<List<String>>:
      +head : String <- seat_entry(db,String.split(Tx.trim_nl(line),Char.from_u32(31)))
      +tail : List<String> <- seat_candidates(db,rest)
      IO.pure(List<String>,Bool.pick(List<String>,String.is_empty(head),tail,Con{head,tail}))

# --- routes ------------------------------------------------------------------

# accounts NATURAL LEFT JOIN the constant row reads the state column of a schema
# that has one and treats every row of an older schema without it as active.
def accounts_sql() -> String:
  "(SELECT * FROM accounts NATURAL LEFT JOIN (SELECT 'active' AS state))"

# The client a recorded receiver endpoint runs: the field after receive SESSION,
# counted from the end so a prepended identity launcher does not move it.
def session_command_sql() -> String:
  "CASE WHEN json_valid(s.endpoint) AND json_type(s.endpoint)='array' AND json_array_length(s.endpoint)>=7 AND s.endpoint->>'$[#-7]'='receive' AND s.endpoint->>'$[#-6]'=s.id THEN coalesce(s.endpoint->>'$[#-5]','') ELSE '' END"

# One line per route: harness, label, store, recorded client and seats.
def routes_sql(+candidates: String) -> String:
  "WITH c(harness,account,store,seat) AS (SELECT j.value->>'$.harness',j.value->>'$.account',j.value->>'$.store',j.value->>'$.seat' FROM json_each(" ++ C.q(candidates) ++ ") j"
  ++ " UNION ALL SELECT harness,id,secret_ref,'' FROM " ++ accounts_sql() ++ " WHERE funding='subscription' AND state='active'),"
  ++ " off(harness,account) AS (SELECT harness,id FROM " ++ accounts_sql() ++ " WHERE state='inactive'),"
  ++ " live AS (SELECT * FROM c WHERE harness<>'' AND NOT EXISTS(SELECT 1 FROM off WHERE off.harness=c.harness AND off.account=c.account AND c.account<>'')),"
  ++ " routes AS (SELECT harness,account,max(store) AS store,json_group_array(DISTINCT seat) FILTER (WHERE seat<>'') AS seats FROM live GROUP BY harness,account)"
  ++ " SELECT harness||char(31)||account||char(31)||store||char(31)||coalesce((SELECT " ++ session_command_sql() ++ " FROM sessions s WHERE s.harness=r.harness AND " ++ session_command_sql() ++ "<>'' ORDER BY s.id LIMIT 1),'')||char(31)||seats"
  ++ " FROM routes r WHERE instr(harness||account||store,char(31))=0 AND instr(harness||account||store,char(10))=0 ORDER BY harness,account;"

# --- catalogs ----------------------------------------------------------------

def first_path(paths: List<&2,String>) -> String:
  match paths:
    case Nil{}: ""
    case path <> rest: path

# A route without a recorded client uses the installed client, or the client
# name resolved through PATH by /usr/bin/env.
def installed_command(+home: String, +harness: String) -> IO(String):
  do IO<String>:
    paths : List<&2,String> <- Install.paths(home,harness)
    +found : String = first_path(paths)
    IO.pure(String,Bool.pick(String,String.is_empty(found),Install.binary(harness),found))

def route_command(+home: String, +harness: String, +recorded: String) -> IO(String):
  Bool.pick(IO(String),String.is_empty(recorded),installed_command(home,harness),IO.pure(String,recorded))

def binding(+harness: String, +store: String) -> List<String>:
  Bool.pick(List<String>,String.is_empty(store),Nil{},Subs.store_binding(harness,store))

def env_run(binding: List<String>, args: List<String>) -> IO(T.RunRes):
  Process.runFull(Con{"/usr/bin/env",List.append(&1,String,binding,args)},".")

def vibe_catalog(+command: String, +store: String) -> IO(T.RunRes):
  do IO<T.RunRes>:
    args : List<String> <- Vibe.arguments("models",command,Nil{},store)
    Process.runFull(args,".")

def read_catalog(+db: String, +harness: String, +command: String, +store: String) -> IO(T.RunRes):
  match harness:
    case "codex": env_run(binding("codex",store),Codex.models_args(command))
    case "omp": env_run(binding("omp",store),Omp.models_args(command))
    case "vibe": vibe_catalog(command,store)
    case "claude-code": Catalog.catalog_bound(db,"claude-code",command,".",binding("claude-code",store))
    case "muse": Catalog.catalog_bound(db,"muse",command,".",binding("muse",store))
    case other: IO.pure(T.RunRes,T.RSpawn{"noCatalogReader"})

# The cause names a fixed category; client output is not projected.
def catalog_outcome(run: T.RunRes) -> String & String:
  match run:
    case T.RRun{T.SExit{0},out}: ("",out)
    case T.RRun{T.SExit{code},out}: ("clientExited","")
    case T.RRun{T.SSignal{num},out}: ("clientSignaled","")
    case T.RSpawn{detail}: (Bool.pick(String,String.eq(detail,"noCatalogReader"),"noCatalogReader","clientNotStarted"),"")

# Every catalog shape becomes [{model,efforts,aliases?,default?}]. The exact model
# key is Claude's resolvedModel, OMP's provider-qualified selector, Codex's slug,
# Vibe's alias or an app-server id. Claude values that resolve to the same key
# are listed as its aliases. Entries the client hides are omitted.
def normalize_sql(+harness: String, +out: String) -> String:
  "WITH doc(t) AS (VALUES(CASE WHEN json_valid(" ++ C.q(out) ++ ") THEN " ++ C.q(out) ++ " ELSE '{}' END)),"
  ++ " items(ord,m) AS (SELECT e.key,e.value FROM doc, json_each(CASE WHEN json_type(doc.t,'$.models')='array' THEN json_extract(doc.t,'$.models') WHEN json_type(doc.t,'$.data')='array' THEN json_extract(doc.t,'$.data') ELSE '[]' END) e WHERE e.type='object'),"
  ++ " fields(ord,model,alias,efforts,dflt) AS (SELECT ord,CASE WHEN " ++ C.q(harness) ++ "='vibe' THEN coalesce(m->>'$.alias',m->>'$.name')"
  ++ " ELSE coalesce(m->>'$.resolvedModel',m->>'$.selector',m->>'$.slug',m->>'$.model',m->>'$.name',m->>'$.id') END,coalesce(m->>'$.value',m->>'$.alias'),"
  ++ "CASE WHEN json_type(m,'$.supportedEffortLevels')='array' THEN m->'$.supportedEffortLevels'"
  ++ " WHEN json_type(m,'$.supported_reasoning_levels')='array' THEN (SELECT json_group_array(r.value->>'$.effort') FROM json_each(m,'$.supported_reasoning_levels') r WHERE r.type='object')"
  ++ " WHEN json_type(m,'$.supportedReasoningEfforts')='array' THEN (SELECT json_group_array(CASE WHEN r.type='object' THEN r.value->>'$.reasoningEffort' ELSE r.value END) FROM json_each(m,'$.supportedReasoningEfforts') r)"
  ++ " WHEN json_type(m,'$.thinkingLevels')='array' THEN (SELECT json_group_array(r.value) FROM json_each(m,'$.thinkingLevels') r WHERE r.type='text')"
  ++ " WHEN json_type(m,'$.thinking')='array' THEN (SELECT json_group_array(r.value) FROM json_each(m,'$.thinking') r WHERE r.type='text')"
  ++ " ELSE '[]' END,(coalesce(m->>'$.value','')='default' OR json_type(m,'$.isDefault')='true')"
  ++ " FROM items WHERE coalesce(m->>'$.visibility','')<>'hide' AND json_type(m,'$.hidden') IS NOT 'true'),"
  ++ " grouped AS (SELECT model,min(ord) AS first,json_group_array(alias) FILTER (WHERE alias IS NOT NULL AND alias<>model) AS aliases,max(dflt) AS dflt FROM fields WHERE model IS NOT NULL AND model<>'' GROUP BY model)"
  ++ " SELECT json_group_array(json(o)) FROM (SELECT json_patch(json_patch(json_object('model',g.model,'efforts',json((SELECT f.efforts FROM fields f WHERE f.model=g.model ORDER BY f.ord LIMIT 1))),CASE WHEN json_array_length(g.aliases)>0 THEN json_object('aliases',json(g.aliases)) ELSE '{}' END),CASE WHEN g.dflt THEN json_object('default',json('true')) ELSE '{}' END) AS o FROM grouped g ORDER BY g.first)"

def subscription_key_sql(+provider: String, +account: String) -> String:
  "CASE WHEN " ++ C.q(provider) ++ "='' THEN NULL ELSE " ++ C.q(provider) ++ "||CASE WHEN " ++ C.q(account) ++ "='' THEN '' ELSE '/'||" ++ C.q(account) ++ " END END"

def registry_value_sql(+registry: String) -> String:
  Bool.pick(String,String.is_empty(registry),"NULL",C.q(registry))

# One route: the public object under route, and the fields the subscription
# reads need beside it.
def route_json_sql(+harness: String, +account: String, +store: String, +command: String, +provider: String, +seats: String, +registry: String, +cause: String, +out: String) -> String:
  "WITH n(models) AS (" ++ normalize_sql(harness,out) ++ "), reg(keys) AS (VALUES(" ++ registry_value_sql(registry) ++ ")),"
  ++ " status(cause) AS (SELECT CASE WHEN " ++ C.q(cause) ++ "<>'' THEN " ++ C.q(cause)
  ++ " WHEN NOT json_valid(" ++ C.q(out) ++ ") THEN 'invalidCatalog'"
  ++ " WHEN json_type(" ++ C.q(out) ++ ",'$.models') IS NOT 'array' AND json_type(" ++ C.q(out) ++ ",'$.data') IS NOT 'array' THEN 'invalidCatalog' END),"
  ++ " mapped(models) AS (SELECT json_group_array(json(m.value)) FROM n, json_each(n.models) m, reg WHERE reg.keys IS NULL OR EXISTS(SELECT 1 FROM json_each(reg.keys) k WHERE k.value=m.value->>'$.model')),"
  ++ " unmapped(models) AS (SELECT json_group_array(m.value->>'$.model') FROM n, json_each(n.models) m, reg WHERE reg.keys IS NOT NULL AND NOT EXISTS(SELECT 1 FROM json_each(reg.keys) k WHERE k.value=m.value->>'$.model'))"
  ++ " SELECT json_object('route',json_patch('{}',json_object('harness'," ++ C.q(harness) ++ ",'account',nullif(" ++ C.q(account) ++ ",''),'login',CASE WHEN " ++ C.q(account) ++ "='' THEN 'native' END,'subscription'," ++ subscription_key_sql(provider,account)
  ++ ",'seats',json(" ++ C.q(seats) ++ "),'catalog',CASE WHEN status.cause IS NULL THEN 'read' ELSE 'unavailable' END,'cause',status.cause,'models',json(mapped.models),'unmapped',CASE WHEN json_array_length(unmapped.models)>0 THEN json(unmapped.models) END)),"
  ++ "'harness'," ++ C.q(harness) ++ ",'provider'," ++ C.q(provider) ++ ",'account'," ++ C.q(account) ++ ",'store'," ++ C.q(store) ++ ",'command'," ++ C.q(command) ++ ",'seats',json(" ++ C.q(seats) ++ ")) FROM mapped, unmapped, status;"

def route_read(+db: String, +harness: String, +account: String, +store: String, +command: String, +seats: String, +registry: String, outcome: String & String) -> IO(String):
  (cause,out)=outcome
  do IO<String>:
    answer : String <- IO.try(String,DB.Sql.read(db,route_json_sql(harness,account,store,command,Windows.harness_provider(harness),seats,registry,cause,out)))
    IO.pure(String,Tx.trim_nl(answer))

def route_entry(+db: String, +home: String, +registry: String, fields: List<&2,String>) -> IO(String):
  match fields:
    case +harness <> +account <> +store <> recorded <> +seats <> Nil{}: do IO<String>:
      +command : String <- route_command(home,harness,recorded)
      run : T.RunRes <- read_catalog(db,harness,command,store)
      route_read(db,harness,account,store,command,seats,registry,catalog_outcome(run))
    case other: IO.pure(String,"")

def route_entries(+db: String, +home: String, +registry: String, lines: List<String>) -> IO(List<String>):
  match lines:
    case Nil{}: IO.pure(List<String>,Nil{})
    case line <> rest: do IO<List<String>>:
      +head : String <- route_entry(db,home,registry,String.split(Tx.trim_nl(line),Char.from_u32(31)))
      +tail : List<String> <- route_entries(db,home,registry,rest)
      IO.pure(List<String>,Bool.pick(List<String>,String.is_empty(head),tail,Con{head,tail}))

# --- the identity registry ---------------------------------------------------

def registry_path(identity: String & String) -> String:
  (registry,helper)=identity
  registry

# The configured Git identity series determine which model keys can launch.
def registry_keys_sql(+body: String) -> String:
  "WITH registry(j) AS (SELECT CASE WHEN json_valid(" ++ C.q(body) ++ ") THEN " ++ C.q(body) ++ " ELSE '{}' END)"
  ++ " SELECT CASE WHEN json_type(j,'$.models')='object' THEN (SELECT json_group_array(key) FROM json_each(j,'$.models')"
  ++ " WHERE value IN ('gpt','muse','deepseek','claude','glm','kimi')) ELSE '[]' END FROM registry;"

def registry_read(+db: String, +path: String) -> IO(String):
  do IO<String>:
    text : Result<&1,&1,U32 & String,String> <- Text.Text.read(path)
    keys : String <- IO.try(String,DB.Sql.read(db,registry_keys_sql(P.value_or(text,""))))
    IO.pure(String,Tx.trim_nl(keys))

def registry_found(+db: String, identity: Result<&1,&1,U32 & String,String & String>) -> IO(String):
  match identity:
    case Fail{error}: IO.pure(String,"")
    case Done{pair}:
      +path = registry_path(pair)
      Bool.pick(IO(String),String.is_empty(path),IO.pure(String,""),registry_read(db,path))

# An empty answer means no registry is configured and every catalog model is
# dispatchable by its key.
def registry_keys(+db: String) -> IO(String):
  do IO<String>:
    executable : String <- IO.try(String,Lock.SessionLock.executable())
    identity : Result<&1,&1,U32 & String,String & String> <- Host.Control.identity(executable)
    registry_found(db,identity)

# --- subscriptions -----------------------------------------------------------

# One line per provider and label: provider, label, store, client, harnesses and
# seats. A harness without a single usage provider (OMP) has no subscription row.
def subscriptions_sql(+routes: String) -> String:
  "WITH r(v) AS (SELECT value FROM json_each(" ++ C.q(routes) ++ ")),"
  ++ " s AS (SELECT v->>'$.provider' AS provider,v->>'$.account' AS account,max(v->>'$.store') AS store,max(v->>'$.command') AS command,json_group_array(DISTINCT v->>'$.harness') AS harnesses FROM r WHERE v->>'$.provider'<>'' GROUP BY 1,2)"
  ++ " SELECT provider||char(31)||account||char(31)||store||char(31)||command||char(31)||harnesses||char(31)||(SELECT json_group_array(DISTINCT x.value) FROM r, json_each(r.v,'$.seats') x WHERE r.v->>'$.provider'=s.provider AND r.v->>'$.account'=s.account)"
  ++ " FROM s WHERE instr(command,char(31))=0 AND instr(command,char(10))=0 ORDER BY provider,account;"

def subscription_json_sql(+provider: String, +account: String, +harnesses: String, +seats: String, +allowance: String) -> String:
  "SELECT json_patch('{}',json_object('key'," ++ subscription_key_sql(provider,account) ++ ",'provider'," ++ C.q(provider) ++ ",'account',nullif(" ++ C.q(account) ++ ",''),'login',CASE WHEN " ++ C.q(account) ++ "='' THEN 'native' END,'harnesses',json(" ++ C.q(harnesses) ++ "),'seats',json(" ++ C.q(seats) ++ "),'allowance',CASE WHEN json_valid(" ++ C.q(allowance) ++ ") THEN json(" ++ C.q(allowance) ++ ") ELSE json_object('state','unavailable','cause','allowanceUnreadable') END));"

# A configured store is read through its own reference; only a native login
# uses the provider's default reference.
def subscription_entry(+db: String, +helper: String, fields: List<&2,String>) -> IO(String):
  match fields:
    case +provider <> +account <> +store <> +command <> +harnesses <> +seats <> Nil{}: do IO<String>:
      +reference : String = Bool.pick(String,String.is_empty(store),Windows.default_credential_ref(provider),Windows.store_ref(provider,store))
      allowance : String <- Allowance.read(db,helper,provider,account,reference,command)
      answer : String <- IO.try(String,DB.Sql.read(db,subscription_json_sql(provider,account,harnesses,seats,Tx.trim_nl(allowance))))
      IO.pure(String,Tx.trim_nl(answer))
    case other: IO.pure(String,"")

def subscription_entries(+db: String, +helper: String, lines: List<String>) -> IO(List<String>):
  match lines:
    case Nil{}: IO.pure(List<String>,Nil{})
    case line <> rest: do IO<List<String>>:
      +head : String <- subscription_entry(db,helper,String.split(Tx.trim_nl(line),Char.from_u32(31)))
      +tail : List<String> <- subscription_entries(db,helper,rest)
      IO.pure(List<String>,Bool.pick(List<String>,String.is_empty(head),tail,Con{head,tail}))

# --- the document ------------------------------------------------------------

def array_of(items: List<String>) -> String:
  "[" ++ Tx.join(",",items) ++ "]"

def document_sql(+subscriptions: String, +routes: String) -> String:
  "SELECT json_object('schema','baton2-models-v1','observedAt',strftime('%Y-%m-%dT%H:%M:%SZ','now'),'subscriptions',json(" ++ C.q(subscriptions) ++ "),'routes',(SELECT json_group_array(json(r.value->'$.route')) FROM json_each(" ++ C.q(routes) ++ ") r));"

def models(+db: String) -> IO(String):
  do IO<String>:
    listed : Result<&1,&1,U32 & String,String> <- Text.Text.read(db ++ ".profiles")
    sessions : String <- IO.try(String,DB.Sql.read(db,sessions_sql()))
    seated : List<String> <- seat_candidates(db,Tx.split_lines(sessions))
    +candidates : String = array_of(List.append(&1,String,listed_candidates(Subs.profile_lines(Tx.split_lines(P.value_or(listed,"")))),seated))
    routed : String <- IO.try(String,DB.Sql.read(db,routes_sql(candidates)))
    +home : String <- Install.home()
    +registry : String <- registry_keys(db)
    routes : List<String> <- route_entries(db,home,registry,Tx.split_lines(routed))
    +routes_json : String = array_of(routes)
    +helper : String <- Windows.read_helper()
    subscribed : String <- IO.try(String,DB.Sql.read(db,subscriptions_sql(routes_json)))
    subscriptions : List<String> <- subscription_entries(db,helper,Tx.split_lines(subscribed))
    document : String <- IO.try(String,DB.Sql.read(db,document_sql(array_of(subscriptions),routes_json)))
    IO.pure(String,Tx.trim_nl(document))
