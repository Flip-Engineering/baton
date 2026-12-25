# Live provider usage reads (#1025): the document a usage-read helper prints and the
# core records. A provider reader supplies a parser
#
#   def <provider>_windows_sql(+response: String) -> String
#
# that returns one SQL SELECT, without a trailing semicolon, whose single value is a
# JSON array of window objects taken from the provider's response text:
#
#   {"window":"5-hour","usedPercent":3,"resetsAt":1792820715847,"exhausted":false}
#
# window is 5-hour, 7-day, monthly or balance. usedPercent is the provider's number or
# null. resetsAt is the provider's reset instant in UTC milliseconds or null.
# exhausted is the provider's own statement where it makes one, else usedPercent at or
# above 100. The core uses this flag as the exhaustion decision. The contract is docs/bend2/usage-live-reads-1025.md.
import Base
import ../coordinator/commands.bend as C
import ../json/canonical.bend as J

def read_schema() -> String:
  "baton2-usage-read-v1"

def read_document_expr(+provider: String, +source: String, +observed_at: String, +windows: String) -> String:
  "json_object('schema'," ++ C.q(read_schema()) ++ ",'provider'," ++ C.q(provider) ++ ",'source'," ++ C.q(source) ++ ",'observedAt',CAST(" ++ C.q(observed_at) ++ " AS INTEGER),'state','read','windows',json(coalesce((" ++ windows ++ "),'[]')))"

def read_document_sql(+provider: String, +source: String, +observed_at: String, +windows: String) -> String:
  "SELECT " ++ read_document_expr(provider,source,observed_at,windows) ++ ";"

def read_response_sql(+provider: String, +source: String, +observed_at: String, +windows: String, +raw: String) -> String:
  "SELECT json_set(" ++ read_document_expr(provider,source,observed_at,windows) ++ ",'$.rawResponse'," ++ C.q(raw) ++ ");"

def unreadable_fields(+provider: String, +source: String, +observed_at: String, +reason: String) -> String:
  "{\"schema\":" ++ J.string_literal(read_schema()) ++ ",\"provider\":" ++ J.string_literal(provider) ++ ",\"source\":" ++ J.string_literal(source) ++ ",\"observedAt\":" ++ observed_at ++ ",\"state\":\"unreadable\",\"reason\":" ++ J.string_literal(reason)

def unreadable_document(+provider: String, +source: String, +observed_at: String, +reason: String) -> String:
  unreadable_fields(provider,source,observed_at,reason) ++ "}"

# credential is missing when no credential exists at the selected reference and
# loginRequired when the stored login cannot authenticate without a new sign-in.
# A temporary or unclassified failure has no credential field.
def unreadable_credential_document(+provider: String, +source: String, +observed_at: String, +reason: String, +credential: String) -> String:
  unreadable_fields(provider,source,observed_at,reason) ++ ",\"credential\":" ++ J.string_literal(credential) ++ "}"

def unreadable_response(+provider: String, +source: String, +observed_at: String, +reason: String, +raw: String) -> String:
  unreadable_fields(provider,source,observed_at,reason) ++ ",\"rawResponse\":" ++ J.string_literal(raw) ++ "}"
