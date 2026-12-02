import Base
import ../src/coordinator/commands.bend as C
import ../src/coordinator/model-discovery.bend as Models
import ../src/git/text.bend as Tx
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
    +keys : String <- IO.try(String,DB.Sql.query(":memory:",Models.registry_keys_sql("{\"models\":{\"valid\":\"gpt\",\"unassigned\":null,\"invalid\":\"other\"},\"series\":{\"gpt\":\"/fixture/identity\"}}")))
    identity : Unit <- check("Identity mappings exclude unassigned keys","SELECT " ++ C.q(Tx.trim_nl(keys)) ++ "='[\"valid\"]';")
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
    +routes : String = "[{\"provider\":\"claude\",\"account\":\"fixture\",\"store\":\"/private/a\",\"harness\":\"claude-code\",\"route\":{}},{\"provider\":\"claude\",\"account\":\"fixture\",\"store\":\"/private/a\",\"harness\":\"omp\",\"route\":{}},{\"provider\":\"claude\",\"account\":\"fixture\",\"store\":\"/private/b\",\"harness\":\"claude-code\",\"route\":{}}]"
    check("Shared store keys agree and different stores have different keys",
      Models.keyed_routes_sql(routes) ++ " SELECT count(*)=3 AND count(DISTINCT key)=2 AND count(DISTINCT CASE WHEN store='/private/a' THEN key END)=1 FROM r;")
