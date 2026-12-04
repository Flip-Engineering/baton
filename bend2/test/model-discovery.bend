import Base
import ../src/coordinator/commands.bend as C
import ../src/coordinator/model-discovery.bend as Models
import ../src/git/text.bend as Tx
import ../src/git/types.bend as T
import ../src/host/sqlite.bend as DB

def check(+label: String, +sql: String) -> IO(Unit):
  do IO<Unit>:
    answer : String <- IO.try(String,DB.Sql.query(":memory:",sql))
    Bool.pick(IO(Unit),String.eq(Tx.trim_nl(answer),"1"),IO.print(label ++ ": ok"),IO.die(Unit,1,label ++ ": failed"))

def catalog_sql(+harness: String, +registry: String, +catalog: String) -> String:
  Models.route_json_sql(harness,"fixture","/fixture/private-path","fixture-client","0","[]","[]",registry,"",catalog)

def check_catalog(+label: String, +sql: String, +predicate: String) -> IO(Unit):
  do IO<Unit>:
    +rows : String <- IO.try(String,DB.Sql.query(":memory:",sql))
    +array : String = Models.array_of(Tx.split_lines(Tx.trim_nl(rows)))
    check(label,"WITH result(j) AS (VALUES(" ++ C.q(array) ++ ")) SELECT " ++ predicate ++ " FROM result;")

def main() -> IO(Unit):
  do IO<Unit>:
    +listed : String = Models.launchable_keys(T.RRun{T.SExit{0},"[\"valid\"]\n"})
    +refused : String = Models.launchable_keys(T.RRun{T.SExit{1},"Series Git operation refused: fixture\n"})
    +absent : String = Models.launchable_keys(T.RSpawn{"fixture-spawn"})
    identity : Unit <- check("The launcher list selects the dispatchable keys","SELECT " ++ C.q(listed) ++ "='[\"valid\"]' AND "
      ++ C.q(refused) ++ "='[]' AND " ++ C.q(absent) ++ "='[]';")
    omp : Unit <- check_catalog("OMP separates provider routes and unmapped models",
      catalog_sql("omp","[\"zai/glm\",\"kimi-code/kimi\"]","{\"models\":[{\"selector\":\"zai/glm\",\"thinking\":[\"high\"]},{\"selector\":\"zai/other\"},{\"selector\":\"kimi-code/kimi\",\"thinking\":[\"low\"]},{\"selector\":\"openai/public\"}]}"),
      "json_array_length(j)=2 AND j->>'$[0].provider'='kimi-code' AND j->>'$[0].route.models[0].model'='kimi-code/kimi' AND j->>'$[1].provider'='zai' AND j->>'$[1].route.models[0].efforts[0]'='high' AND j->>'$[1].route.unmapped[0]'='zai/other'")
    vibe : Unit <- check_catalog("Vibe dispatch uses the configured alias",
      catalog_sql("vibe","[\"dispatch-alias\"]","{\"models\":[{\"alias\":\"dispatch-alias\",\"name\":\"provider-name\",\"thinkingLevels\":[\"high\"]}]}"),
      "j->>'$[0].route.models[0].model'='dispatch-alias' AND j->>'$[0].route.models[0].efforts[0]'='high'")
    invalid : Unit <- check_catalog("Invalid catalog reports unavailable",catalog_sql("vibe","","{\"error\":\"fixture-private-cause\"}"),
      "j->>'$[0].route.catalog'='unavailable' AND j->>'$[0].route.cause'='invalidCatalog' AND instr(j,'fixture-private-cause')=0")
    empty : Unit <- check_catalog("Reported empty catalog remains readable",catalog_sql("vibe","","{\"models\":[]}"),
      "j->>'$[0].route.catalog'='read' AND json_array_length(j,'$[0].route.models')=0")
    +route : String = "{\"models\":[{\"model\":\"fixture-model\",\"efforts\":[\"low\"]}],\"catalog\":\"read\"}"
    +routes : String = "[{\"provider\":\"claude\",\"account\":\"fixture\",\"store\":\"/private/a\",\"harness\":\"claude-code\",\"route\":" ++ route
      ++ "},{\"provider\":\"claude\",\"account\":\"fixture\",\"store\":\"/private/a\",\"harness\":\"omp\",\"route\":" ++ route
      ++ "},{\"provider\":\"claude\",\"account\":\"fixture\",\"store\":\"/private/b\",\"harness\":\"claude-code\",\"route\":" ++ route ++ "}]"
    pools : Unit <- check("Shared store keys agree and different stores have different keys",
      Models.keyed_routes_sql(routes) ++ " SELECT count(*)=3 AND count(DISTINCT key)=2 AND count(DISTINCT CASE WHEN store='/private/a' THEN key END)=1 FROM r;")
    +subscriptions : String = "[{\"key\":\"claude/fixture/profile-1\",\"funding\":\"subscription\",\"allowance\":{\"state\":\"unavailable\",\"cause\":\"loginRequired\"}},{\"key\":\"claude/fixture/profile-2\",\"funding\":\"subscription\",\"allowance\":{\"state\":\"unavailable\",\"cause\":\"providerReadUnavailable\"}}]"
    login : Unit <- check("Login-required pool suppresses models for all its routes",
      "WITH document(d) AS (" ++ Models.document_sql(subscriptions,routes) ++ "), routes(r) AS (SELECT value FROM document,json_each(d,'$.routes'))"
      ++ " SELECT count(*)=3 AND sum(json_type(r,'$.loginRequired')='true' AND r->>'$.catalog'='read' AND json_array_length(r,'$.models')=0"
      ++ " AND r->>'$.diagnostic'='claude/fixture/profile-1' AND json_type(r,'$.subscription') IS NULL)=2"
      ++ " AND sum(r->>'$.subscription'='claude/fixture/profile-2' AND r->>'$.models[0].model'='fixture-model' AND json_type(r,'$.loginRequired') IS NULL)=1 FROM routes;")
    +funded : String = "[{\"key\":\"claude/read\",\"funding\":\"subscription\",\"allowance\":{\"state\":\"read\",\"windows\":[]}},"
      ++ "{\"key\":\"mistral/api\",\"funding\":\"api\",\"allowance\":{\"state\":\"unavailable\",\"cause\":\"noSubscriptionAllowance\"}},"
      ++ "{\"key\":\"mistral/unknown\",\"funding\":\"unknown\",\"allowance\":{\"state\":\"unavailable\",\"cause\":\"providerReadUnavailable\"}},"
      ++ "{\"key\":\"mistral/setup\",\"funding\":\"unknown\",\"allowance\":{\"state\":\"unavailable\",\"cause\":\"credentialSetupRequired\"}},"
      ++ "{\"key\":\"deepseek/credit\",\"funding\":\"api-credit\",\"allowance\":{\"state\":\"read\",\"windows\":[]}},"
      ++ "{\"key\":\"codex/unread\",\"funding\":\"subscription\",\"allowance\":{\"state\":\"unavailable\",\"cause\":\"providerReadUnavailable\"}}]"
    capacity : Unit <- check("Only subscription-funded accounts with a set-up login count as subscriptions",
      "WITH document(d) AS (" ++ Models.document_sql(funded,"[]") ++ ")"
      ++ " SELECT (SELECT group_concat(value->>'$.key',',') FROM json_each(d,'$.subscriptions'))='claude/read,codex/unread'"
      ++ " AND (SELECT group_concat(value->>'$.key',',') FROM json_each(d,'$.diagnostics'))='mistral/api,mistral/unknown,mistral/setup,deepseek/credit'"
      ++ " FROM document;")
    +api : String <- IO.try(String,DB.Sql.query(":memory:",Models.subscription_json_sql("mistral","fixture","[\"vibe\"]","[]","mistral/fixture","{\"state\":\"unavailable\",\"cause\":\"noSubscriptionAllowance\",\"funding\":\"api\",\"windows\":[]}")))
    +unknown : String <- IO.try(String,DB.Sql.query(":memory:",Models.subscription_json_sql("mistral","fixture","[\"vibe\"]","[]","mistral/fixture","{\"state\":\"unavailable\",\"cause\":\"credentialSetupRequired\",\"windows\":[]}")))
    check("Vibe account funding is projected once and only when identified",
      "WITH observed(api,unknown) AS (VALUES(" ++ C.q(api) ++ "," ++ C.q(unknown) ++ "))"
      ++ " SELECT api->>'$.funding'='api' AND json_type(api,'$.allowance.funding') IS NULL"
      ++ " AND unknown->>'$.funding'='unknown' AND unknown->>'$.allowance.cause'='credentialSetupRequired' FROM observed;")
