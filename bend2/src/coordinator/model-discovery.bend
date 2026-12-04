# `baton models` lists the subscription routes of this project, the exact models
# each route can dispatch, and the remaining allowance of each subscription.
#
# A route is a harness and an account label. Routes come from DATABASE.profiles,
# from each session's account or profile binding, and from active subscription
# accounts. A session with a harness and no binding uses the client's native
# login. Its route has an empty label and selects the default credential store.
# An inactive account removes routes with its harness and label. Routes share
# an allowance when their provider, account label and credential store agree.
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
import ./agy-usage.bend as Agy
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

def candidate(harness: String, account: String, store: String, seat: String, provider: String) -> String:
  "{\"harness\":" ++ J.string_literal(harness) ++ ",\"account\":" ++ J.string_literal(account) ++ ",\"store\":" ++ J.string_literal(store) ++ ",\"seat\":" ++ J.string_literal(seat) ++ ",\"provider\":" ++ J.string_literal(provider) ++ "}"

def listed_candidates(profiles: List<&2,Subs.Profile>) -> List<String>:
  match profiles:
    case Nil{}: Nil{}
    case +profile <> rest: Con{candidate(Subs.profile_harness(profile),Subs.profile_label(profile),Subs.profile_store(profile),"",""),listed_candidates(rest)}

def sessions_sql() -> String:
  "SELECT id||char(31)||harness||char(31)||lower(hex(id))||char(31)||CASE WHEN harness='omp' THEN " ++ Windows.model_provider_sql("model") ++ " ELSE '' END"
  ++ " FROM sessions WHERE harness NOT IN ('','operator') AND instr(id||harness||model,char(31))=0 ORDER BY id;"

# A record written under another harness selects no profile for this harness.
def seat_profile(+harness: String, +seat: String, +provider: String, parsed: Maybe<&2,Subs.Profile>) -> String:
  match parsed:
    case None{}: candidate(harness,"","",seat,provider)
    case Some{+profile}:
      Bool.pick(String,Bool.or(String.is_empty(Subs.profile_harness(profile)),String.eq(Subs.profile_harness(profile),harness)),
        candidate(harness,Subs.profile_label(profile),Subs.profile_store(profile),seat,provider),
        candidate(harness,"","",seat,provider))

def seat_record(+harness: String, +seat: String, +provider: String, +profile: String, +account: String) -> String:
  +label = Tx.trim_nl(Subs.last_line(Tx.split_lines(account)))
  Bool.pick(String,String.is_empty(label),
    seat_profile(harness,seat,provider,Subs.record_of(Subs.last_line(Tx.split_lines(profile)))),
    candidate(harness,label,"",seat,provider))

def seat_entry(+db: String, fields: List<&2,String>) -> IO(String):
  match fields:
    case +seat <> +harness <> +hex <> +provider <> Nil{}: do IO<String>:
      read : Result<&1,&1,U32 & String,String> <- Text.Text.read(db ++ ".profile-" ++ hex)
      account : Result<&1,&1,U32 & String,String> <- Text.Text.read(db ++ ".account-" ++ hex)
      IO.pure(String,seat_record(harness,seat,provider,P.value_or(read,""),P.value_or(account,"")))
    case other: IO.pure(String,"")

def add_entry(head: String, tail: List<String>) -> List<String>:
  match head:
    case SNil{}: tail
    case other: Con{other,tail}

def seat_candidates(+db: String, lines: List<String>) -> IO(List<String>):
  match lines:
    case Nil{}: IO.pure(List<String>,Nil{})
    case line <> rest: do IO<List<String>>:
      head : String <- seat_entry(db,String.split(Tx.trim_nl(line),Char.from_u32(31)))
      tail : List<String> <- seat_candidates(db,rest)
      IO.pure(List<String>,add_entry(head,tail))

# --- routes ------------------------------------------------------------------

# accounts NATURAL LEFT JOIN the constant row reads the state column of a schema
# that has one and treats every row of an older schema without it as active.
def accounts_sql(present: Bool) -> String:
  Bool.pick(String,present,"(SELECT * FROM accounts NATURAL LEFT JOIN (SELECT 'active' AS state))",
    "(SELECT '' AS harness,'' AS id,'' AS provider,'' AS secret_ref,'' AS funding,'' AS state WHERE 0)")

# The client a recorded receiver endpoint runs: the field after receive SESSION,
# counted from the end so a prepended identity launcher does not move it.
def session_command_sql() -> String:
  "CASE WHEN json_valid(s.endpoint) AND json_type(s.endpoint)='array' AND json_array_length(s.endpoint)>=7 AND s.endpoint->>'$[#-7]'='receive' AND s.endpoint->>'$[#-6]'=s.id THEN coalesce(s.endpoint->>'$[#-5]','') ELSE '' END"

# One line per route. Account records supply the store for a bound seat.
def routes_sql(+candidates: String, accounts_present: Bool) -> String:
  "WITH a AS " ++ accounts_sql(accounts_present) ++ ","
  ++ " c(harness,account,store,seat,provider) AS (SELECT j.value->>'$.harness',j.value->>'$.account',j.value->>'$.store',j.value->>'$.seat',j.value->>'$.provider' FROM json_each(" ++ C.q(candidates) ++ ") j),"
  ++ " live AS (SELECT c.harness,c.account,coalesce(a.secret_ref,c.store) AS store,c.seat,a.id IS NOT NULL AS declared,"
  ++ " CASE WHEN c.harness='omp' THEN coalesce(a.provider,c.provider) ELSE '' END AS provider"
  ++ " FROM c LEFT JOIN a ON a.harness=c.harness AND a.id=c.account"
  ++ " WHERE c.harness IN ('codex','claude-code','muse','omp','vibe','antigravity') AND (a.id IS NULL OR (a.funding='subscription' AND a.state='active'))"
  ++ " AND (c.account='' OR c.store<>'' OR a.id IS NOT NULL)"
  ++ " UNION ALL SELECT harness,id,secret_ref,'',1,CASE WHEN harness='omp' THEN provider ELSE '' END FROM a WHERE funding='subscription' AND state='active'),"
  ++ " routes AS (SELECT harness,account,store,max(declared) AS declared,json_group_array(DISTINCT provider) FILTER (WHERE provider<>'') AS providers,"
  ++ " json_group_array(DISTINCT json_object('seat',seat,'provider',provider)) FILTER (WHERE seat<>'') AS seats FROM live GROUP BY harness,account,store)"
  ++ " SELECT harness||char(31)||account||char(31)||store||char(31)||declared||char(31)||providers||char(31)||coalesce((SELECT " ++ session_command_sql() ++ " FROM sessions s WHERE s.harness=r.harness AND " ++ session_command_sql() ++ "<>'' ORDER BY s.id LIMIT 1),'')||char(31)||seats"
  ++ " FROM routes r WHERE instr(harness||account||store,char(31))=0 AND instr(harness||account||store,char(10))=0 ORDER BY harness,account,store;"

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
    case "antigravity": Bool.pick(IO(T.RunRes),String.is_empty(store),Process.runFull([command,"models"],"."),IO.pure(T.RunRes,T.RSpawn{"noProfileBinding"}))
    case "claude-code": Catalog.catalog_bound(db,"claude-code",command,".",binding("claude-code",store))
    case "muse": Catalog.catalog_bound(db,"muse",command,".",binding("muse",store))
    case other: IO.pure(T.RunRes,T.RSpawn{"noCatalogReader"})

# The cause names a fixed category; client output is not projected.
def catalog_outcome(run: T.RunRes) -> String & String:
  match run:
    case T.RRun{T.SExit{0},out}: ("",out)
    case T.RRun{T.SExit{code},out}: ("clientExited","")
    case T.RRun{T.SSignal{num},out}: ("clientSignaled","")
    case T.RSpawn{+detail}:
      (Bool.pick(String,String.eq(detail,"missingProfile"),"missingProfile",Bool.pick(String,String.eq(detail,"noCatalogReader"),"noCatalogReader",Bool.pick(String,String.eq(detail,"noProfileBinding"),"noProfileBinding","clientNotStarted"))),"")

# agy prints its catalog as text. A read catalog becomes the JSON catalog form;
# text without a model line is an invalid catalog.
def agy_converted(+db: String, outcome: String & String) -> IO(String & String):
  (+cause,+out)=outcome
  Bool.pick(IO(String & String),String.is_empty(cause),
    do IO<String & String>:
      +converted : String <- IO.try(String,DB.Sql.read(db,Agy.catalog_sql(out)))
      +json : String = Tx.trim_nl(converted)
      IO.pure(String & String,Bool.pick(String & String,String.is_empty(json),("invalidCatalog",""),("",json))),
    IO.pure(String & String,(cause,out)))

def catalog_converted(+db: String, +harness: String, outcome: String & String) -> IO(String & String):
  Bool.pick(IO(String & String),String.eq(harness,"antigravity"),agy_converted(db,outcome),IO.pure(String & String,outcome))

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

def registry_value_sql(+registry: String) -> String:
  Bool.pick(String,String.is_empty(registry),"NULL",C.q(registry))

# One route: the public object under route, and the fields the subscription
# reads need beside it.
def route_json_sql(+harness: String, +account: String, +store: String, +command: String, +declared: String, +providers: String, +seats: String, +registry: String, +cause: String, +out: String) -> String:
  "WITH n(models) AS (" ++ normalize_sql(harness,out) ++ "), reg(keys) AS (VALUES(" ++ registry_value_sql(registry) ++ ")),"
  ++ " status(cause) AS (SELECT CASE WHEN " ++ C.q(cause) ++ "<>'' THEN " ++ C.q(cause)
  ++ " WHEN NOT json_valid(" ++ C.q(out) ++ ") THEN 'invalidCatalog'"
  ++ " WHEN json_type(" ++ C.q(out) ++ ",'$.models') IS NOT 'array' AND json_type(" ++ C.q(out) ++ ",'$.data') IS NOT 'array' THEN 'invalidCatalog' END),"
  ++ " catalog(item,model,provider) AS (SELECT m.value,m.value->>'$.model'," ++ Windows.model_provider_sql("(m.value->>'$.model')") ++ " FROM n,json_each(n.models) m),"
  ++ " provider_keys(provider) AS (SELECT value FROM json_each(" ++ C.q(providers) ++ ") WHERE type='text' AND value<>''"
  ++ " UNION SELECT c.provider FROM catalog c WHERE " ++ C.q(harness) ++ "='omp' AND " ++ C.q(declared) ++ "='0' AND c.provider IN ('zai','kimi-code','deepseek')),"
  ++ " choices(provider) AS (SELECT provider FROM provider_keys UNION ALL SELECT '' WHERE NOT EXISTS(SELECT 1 FROM provider_keys)),"
  ++ " selected AS (SELECT p.provider,(SELECT json_group_array(DISTINCT value->>'$.seat') FROM json_each(" ++ C.q(seats) ++ ")"
  ++ " WHERE " ++ C.q(harness) ++ "<>'omp' OR p.provider=value->>'$.provider') AS seats,"
  ++ " (SELECT json_group_array(json(c.item)) FROM catalog c,reg"
  ++ " WHERE (" ++ C.q(harness) ++ "<>'omp' OR c.provider=p.provider) AND (reg.keys IS NULL OR EXISTS(SELECT 1 FROM json_each(reg.keys) k WHERE k.value=c.model))) AS models,"
  ++ " (SELECT json_group_array(c.model) FROM catalog c,reg WHERE (" ++ C.q(harness) ++ "<>'omp' OR c.provider=p.provider)"
  ++ " AND reg.keys IS NOT NULL AND NOT EXISTS(SELECT 1 FROM json_each(reg.keys) k WHERE k.value=c.model)) AS unmapped FROM choices p)"
  ++ " SELECT json_object('route',json_patch('{}',json_object('harness'," ++ C.q(harness) ++ ",'account',nullif(" ++ C.q(account) ++ ",''),'login',CASE WHEN " ++ C.q(account) ++ "='' THEN 'native' END"
  ++ ",'seats',json(s.seats),'catalog',CASE WHEN status.cause IS NULL THEN 'read' ELSE 'unavailable' END,'cause',status.cause,'models',json(s.models),'unmapped',CASE WHEN json_array_length(s.unmapped)>0 THEN json(s.unmapped) END)),"
  ++ "'harness'," ++ C.q(harness) ++ ",'provider',s.provider,'account'," ++ C.q(account) ++ ",'store'," ++ C.q(store) ++ ",'command'," ++ C.q(command) ++ ",'seats',json(s.seats)) FROM selected s,status ORDER BY s.provider;"

# The provider whose allowance a route draws on. Antigravity quota is read only
# by discovery, so the launch provider of an agy seat is unchanged.
def route_provider(+harness: String) -> String:
  Bool.pick(String,String.eq(harness,"antigravity"),"antigravity",Windows.harness_provider(harness))

def route_read(+db: String, +harness: String, +account: String, +store: String, +command: String, +declared: String, +providers: String, +seats: String, +registry: String, outcome: String & String) -> IO(List<String>):
  (+cause,+out)=outcome
  do IO<List<String>>:
    +selected : String = Bool.pick(String,String.eq(harness,"omp"),providers,"[" ++ J.string_literal(route_provider(harness)) ++ "]")
    answer : String <- IO.try(String,DB.Sql.read(db,route_json_sql(harness,account,store,command,declared,selected,seats,registry,cause,out)))
    IO.pure(List<String>,Tx.split_lines(Tx.trim_nl(answer)))

def route_entry(+db: String, +home: String, +registry: String, fields: List<&2,String>) -> IO(List<String>):
  match fields:
    case +harness <> +account <> +store <> +declared <> +providers <> recorded <> +seats <> Nil{}: do IO<List<String>>:
      +command : String <- route_command(home,harness,recorded)
      run : T.RunRes <- Bool.pick(IO(T.RunRes),Bool.and(Bool.not(String.is_empty(account)),String.is_empty(store)),
        IO.pure(T.RunRes,T.RSpawn{"missingProfile"}),read_catalog(db,harness,command,store))
      outcome : String & String <- catalog_converted(db,harness,catalog_outcome(run))
      route_read(db,harness,account,store,command,declared,providers,seats,registry,outcome)
    case other: IO.pure(List<String>,Nil{})

def route_entries(+db: String, +home: String, +registry: String, lines: List<String>) -> IO(List<String>):
  match lines:
    case Nil{}: IO.pure(List<String>,Nil{})
    case line <> rest: do IO<List<String>>:
      head : List<String> <- route_entry(db,home,registry,String.split(Tx.trim_nl(line),Char.from_u32(31)))
      tail : List<String> <- route_entries(db,home,registry,rest)
      IO.pure(List<String>,List.append(&1,String,head,tail))

# --- the identity registry ---------------------------------------------------

def registry_path(identity: String & String) -> String:
  (registry,helper)=identity
  registry

# The configured Git identity series determine which model keys can launch.
def registry_keys_sql(+body: String) -> String:
  "WITH registry(j) AS (SELECT CASE WHEN json_valid(" ++ C.q(body) ++ ") THEN " ++ C.q(body) ++ " ELSE '{}' END)"
  ++ " SELECT CASE WHEN json_type(j,'$.models')='object' AND json_type(j,'$.series')='object'"
  ++ " THEN (SELECT json_group_array(m.key) FROM json_each(j,'$.models') m WHERE m.type='text'"
  ++ " AND EXISTS(SELECT 1 FROM json_each(j,'$.series') s WHERE s.key=m.value AND s.type='text' AND s.value<>''))"
  ++ " ELSE '[]' END FROM registry;"

def registry_read(+db: String, +path: String) -> IO(String):
  do IO<String>:
    text : Result<&1,&1,U32 & String,String> <- Text.Text.read(path)
    keys : String <- IO.try(String,DB.Sql.read(db,registry_keys_sql(P.value_or(text,""))))
    IO.pure(String,Tx.trim_nl(keys))

def registry_found(+db: String, identity: Result<&1,&1,U32 & String,String & String>) -> IO(String):
  match identity:
    case Fail{error}: IO.pure(String,"[]")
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

# Distinct stores with the same account label get separate keys. The ordinal
# is needed only when the stored account label identifies multiple stores.
def keyed_routes_sql(+routes: String) -> String:
  "WITH raw AS (SELECT value AS v,value->>'$.provider' AS provider,value->>'$.account' AS account,value->>'$.store' AS store,"
  ++ " value->>'$.harness' AS harness,value->>'$.command' AS command FROM json_each(" ++ C.q(routes) ++ ")),"
  ++ " stores AS (SELECT provider,account,store,count(*) OVER account_scope AS variants,row_number() OVER (PARTITION BY provider,account ORDER BY store) AS variant"
  ++ " FROM (SELECT DISTINCT provider,account,store FROM raw WHERE provider<>'') WINDOW account_scope AS (PARTITION BY provider,account)),"
  ++ " r AS (SELECT raw.*,s.variants,CASE WHEN s.provider IS NOT NULL THEN raw.provider"
  ++ " || CASE WHEN raw.account<>'' OR s.variants>1 THEN '/'||replace(replace(raw.account,'%','%25'),'/','%2F') ELSE '' END"
  ++ " || CASE WHEN s.variants>1 THEN '/profile-'||s.variant ELSE '' END END AS key"
  ++ " FROM raw LEFT JOIN stores s USING(provider,account,store))"

def subscriptions_sql(+routes: String) -> String:
  keyed_routes_sql(routes)
  ++ ", grouped AS (SELECT provider,account,store,key,variants,json_group_array(DISTINCT harness) AS harnesses FROM r WHERE key IS NOT NULL GROUP BY provider,account,store,key,variants),"
  ++ " s AS (SELECT g.*,(SELECT command FROM r WHERE r.key=g.key ORDER BY harness='omp',harness,command LIMIT 1) AS command FROM grouped g)"
  ++ " SELECT provider||char(31)||account||char(31)||store||char(31)||command||char(31)||harnesses||char(31)"
  ++ " ||(SELECT json_group_array(DISTINCT x.value) FROM r,json_each(r.v,'$.seats') x WHERE r.key=s.key)||char(31)||key||char(31)||variants"
  ++ " FROM s WHERE instr(command,char(31))=0 AND instr(command,char(10))=0 ORDER BY provider,account,store;"

def subscription_json_sql(+provider: String, +account: String, +harnesses: String, +seats: String, +key: String, +allowance: String) -> String:
  "WITH allowance(d) AS (SELECT CASE WHEN json_valid(" ++ C.q(allowance) ++ ") THEN " ++ C.q(allowance)
  ++ " ELSE json_object('state','unavailable','cause','allowanceUnreadable') END)"
  ++ " SELECT json_patch('{}',json_object('key'," ++ C.q(key) ++ ",'provider'," ++ C.q(provider) ++ ",'account',nullif(" ++ C.q(account) ++ ",''),'login',CASE WHEN " ++ C.q(account) ++ "='' THEN 'native' END,"
  ++ "'funding',CASE " ++ C.q(provider) ++ " WHEN 'deepseek' THEN 'api-credit' WHEN 'mistral' THEN coalesce(d->>'$.funding','unknown') WHEN 'antigravity' THEN coalesce(d->>'$.funding','unknown') ELSE 'subscription' END,"
  ++ "'plan',d->>'$.plan',"
  ++ "'harnesses',json(" ++ C.q(harnesses) ++ "),'seats',json(" ++ C.q(seats) ++ "),'allowance',json_remove(d,'$.funding','$.plan'))) FROM allowance;"

# A configured store is read through its own reference; only a native login
# uses the provider's default reference.
def subscription_entry(+db: String, +helper: String, fields: List<&2,String>) -> IO(String):
  match fields:
    case +provider <> +account <> +store <> +command <> +harnesses <> +seats <> +key <> variants <> Nil{}: do IO<String>:
      +reference : String = Bool.pick(String,String.is_empty(store),
        Bool.pick(String,String.is_empty(account),Windows.default_credential_ref(provider),"missing-profile:" ++ account),Windows.store_ref(provider,store))
      allowance : String <- Allowance.read(db,helper,provider,account,reference,command,String.eq(variants,"1"))
      answer : String <- IO.try(String,DB.Sql.read(db,subscription_json_sql(provider,account,harnesses,seats,key,Tx.trim_nl(allowance))))
      IO.pure(String,Tx.trim_nl(answer))
    case other: IO.pure(String,"")

def subscription_entries(+db: String, +helper: String, lines: List<String>) -> IO(List<String>):
  match lines:
    case Nil{}: IO.pure(List<String>,Nil{})
    case line <> rest: do IO<List<String>>:
      head : String <- subscription_entry(db,helper,String.split(Tx.trim_nl(line),Char.from_u32(31)))
      tail : List<String> <- subscription_entries(db,helper,rest)
      IO.pure(List<String>,add_entry(head,tail))

# --- the document ------------------------------------------------------------

def array_of(items: List<String>) -> String:
  "[" ++ Tx.join(",",items) ++ "]"

def document_sql(+subscriptions: String, +routes: String) -> String:
  keyed_routes_sql(routes)
  ++ ", pools(d) AS (VALUES(" ++ C.q(subscriptions) ++ "))"
  ++ " SELECT json_object('schema','baton2-models-v1','observedAt',strftime('%Y-%m-%dT%H:%M:%SZ','now'),'subscriptions',json(pools.d),"
  ++ "'routes',(SELECT json_group_array(json_patch(json_patch(v->'$.route',json_object('subscription',r.key)),"
  ++ " CASE WHEN s.value->>'$.allowance.cause'='loginRequired' THEN json_object('loginRequired',json('true'),'models',json('[]')) ELSE '{}' END))"
  ++ " FROM r LEFT JOIN json_each(pools.d) s ON s.value->>'$.key'=r.key)) FROM pools"

def models(+db: String) -> IO(String):
  do IO<String>:
    listed : Result<&1,&1,U32 & String,String> <- Text.Text.read(db ++ ".profiles")
    sessions : String <- IO.try(String,DB.Sql.read(db,sessions_sql()))
    seated : List<String> <- seat_candidates(db,Tx.split_lines(sessions))
    +candidates : String = array_of(List.append(&1,String,listed_candidates(Subs.profile_lines(Tx.split_lines(P.value_or(listed,"")))),seated))
    accounts : String <- IO.try(String,DB.Sql.read(db,"SELECT EXISTS(SELECT 1 FROM sqlite_schema WHERE type='table' AND name='accounts');"))
    routed : String <- IO.try(String,DB.Sql.read(db,routes_sql(candidates,String.eq(Tx.trim_nl(accounts),"1"))))
    +home : String <- Install.home()
    +registry : String <- registry_keys(db)
    routes : List<String> <- route_entries(db,home,registry,Tx.split_lines(routed))
    +routes_json : String = array_of(routes)
    +helper : String <- Windows.read_helper()
    subscribed : String <- IO.try(String,DB.Sql.read(db,subscriptions_sql(routes_json)))
    subscriptions : List<String> <- subscription_entries(db,helper,Tx.split_lines(subscribed))
    document : String <- IO.try(String,DB.Sql.read(db,document_sql(array_of(subscriptions),routes_json)))
    IO.pure(String,Tx.trim_nl(document))
