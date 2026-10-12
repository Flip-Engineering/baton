import Base

# Passive custody presentation for one recorded execution row (issue #712).
# The host probe reports evidence only; this module turns that evidence into
# a presentation action. It never settles, retires or rewrites the stored
# row: a surviving native keeps its recorded phase regardless of keeper
# evidence, an unreadable observation stays explicitly uncertain, and an
# ended native with no retained status stays an unknown outcome rather than
# a clean exit. Keeper evidence is the control file's presence; a present
# file proves no live keeper, so an ended native beside a control file only
# says keeper custody is possible.

# The host observation line grammar. The reason field runs to the next
# semicolon or the end of the line, so reason texts never contain one:
#   native=alive|ended|uncertain;status=<text>;keeper=file-present|absent|unknown;reason=<text>

type CustodyObservation is Data:
  Observed{native: String, status: String, keeper: String, reason: String}

type Presentation is Data:
  KeepRecorded{}
  PresentEnded{outcome: String}
  PresentUncertain{reason: String}

# A JSON string literal body: backslash and double quote are escaped so an
# arbitrary attempt id or reason cannot break the overlay literal.
# A JSON string body: quote, backslash and the C0 control characters are
# escaped so no observation text can alter the overlay structure.
def control_escape(h: Char) -> String:
  match Char.to_u32(h):
    case 34: "\\\""
    case 92: "\\\\"
    case 10: "\\n"
    case 13: "\\r"
    case 9: "\\t"
    case 8: "\\b"
    case 12: "\\f"
    case other:
      match U32.is_lt(other,32):
        case True{}: "\\u00XX"
        case False{}: ""

def json_string(s: String) -> String:
  match s:
    case SNil{}: ""
    case SCon{+h, tail}:
      match control_escape(h):
        case "": SCon{h,json_string(tail)}
        case other: String.concat([other,json_string(tail)])

# A JSONPath object key is only composed for attempt ids without double
# quote or backslash; any other id stays recorded instead of risking the
# path literal.
def path_safe(s: String) -> Bool:
  match s:
    case SNil{}: True{}
    case SCon{+h, tail}:
      Bool.and(Bool.not(Bool.or(Char.is_eq(h,Char.from_u32(34)),Char.is_eq(h,Char.from_u32(92)))),path_safe(tail))

# Rejoins the pieces of one field value after its split on the equals sign,
# so a reason containing equals keeps its exact text.
def join_value(parts: List<String>) -> String:
  match parts:
    case Nil{}: ""
    case head <> tail:
      match tail:
        case Nil{}: head
        case other: String.concat([head, "=", join_value(tail)])

def field_value(fields: List<String>, name: String) -> String:
  match fields:
    case Nil{}: ""
    case head <> tail:
      match String.split(head, Char.from_u32(61)):
        case key <> value <> Nil{}:
          Bool.pick(String, String.eq(key, name), value, field_value(tail, name))
        case key <> rest:
          Bool.pick(String, String.eq(key, name), join_value(rest), field_value(tail, name))
        case other: field_value(tail, name)

def fill(head: String, observation: CustodyObservation) -> CustodyObservation:
  match observation:
    case Observed{+native, +status, +keeper, +reason}:
      match String.is_empty(field_value(Con{head, Nil{}}, "native")):
        case False{}: Observed{field_value(Con{head, Nil{}}, "native"), status, keeper, reason}
        case True{}:
          match String.is_empty(field_value(Con{head, Nil{}}, "status")):
            case False{}: Observed{native, field_value(Con{head, Nil{}}, "status"), keeper, reason}
            case True{}:
              match String.is_empty(field_value(Con{head, Nil{}}, "keeper")):
                case False{}: Observed{native, status, field_value(Con{head, Nil{}}, "keeper"), reason}
                case True{}: Observed{native, status, keeper, field_value(Con{head, Nil{}}, "reason")}

def parse_fields(fields: List<String>, observation: CustodyObservation) -> CustodyObservation:
  match fields:
    case Nil{}: observation
    case head <> tail: parse_fields(tail, fill(head, observation))

def parse(line: String) -> CustodyObservation:
  parse_fields(String.split(line, Char.from_u32(59)), Observed{"", "", "", ""})

# The typed outcome of the passive owner query. An answering owner is known;
# absence and malformed metadata are distinct, and a failed query carries
# its reason. Observer-client presence never decides owner existence.
type OwnerQuery is Data:
  OwnerKnown{observing: Bool}
  OwnerAbsent{}
  OwnerMalformed{}
  OwnerQueryFailed{reason: String}

def join_colon(parts: List<String>) -> String:
  match parts:
    case Nil{}: ""
    case head <> tail:
      match tail:
        case Nil{}: head
        case other: String.concat([head, ":", join_colon(tail)])

# Structural decode of the owner query object. The text must be one JSON
# object: it starts with '{', ends with '}', and each field is a quoted key,
# a colon, and either a quoted value with no inner quote or the bare tokens
# true/false or digits. The opening brace is required structure on the
# first key, never stripped blindly. Duplicate keys and any other shape are
# a typed failure; observing accepts only true or false.
def unquoted_value(raw: String) -> Bool:
  match String.split(raw, Char.from_u32(34)):
    case before <> inside <> after <> Nil{}:
      Bool.and(String.is_empty(before), Bool.or(String.eq(after,""), String.eq(after,"}")))
    case other: False{}

def digits_only(s: String) -> Bool:
  match s:
    case SNil{}: True{}
    case SCon{+h, tail}: Bool.and(Char.is_digit(h),digits_only(tail))

def value_tail(raw: String) -> Bool:
  Bool.or(String.eq(raw,""), String.eq(raw,"}"))

def field_key(head: String) -> String:
  match String.split(head, Char.from_u32(58)):
    case key <> rest: key
    case other: ""

def quoted(text: String) -> String:
  String.concat(["\"", text, "\""])

def key_is_quoted_name(key: String, name: String) -> Bool:
  Bool.or(String.eq(key, quoted(name)), String.eq(key, String.concat(["{", quoted(name)])))

def find_field(parts: List<String>, name: String) -> String:
  match parts:
    case Nil{}: ""
    case head <> tail:
      match key_is_quoted_name(field_key(head), name):
        case True{}:
          match String.split(head, Char.from_u32(58)):
            case key <> rest: join_colon(rest)
            case other: ""
        case False{}: find_field(tail, name)

def count_field(parts: List<String>, name: String) -> U32:
  match parts:
    case Nil{}: 0
    case head <> tail:
      match key_is_quoted_name(field_key(head), name):
        case True{}: U32.add(count_field(tail,name),1)
        case False{}: count_field(tail,name)

def object_shape(state: String) -> Bool:
  match state:
    case SNil{}: False{}
    case SCon{+h, tail}:
      Bool.and(Char.is_eq(h,Char.from_u32(123)),Bool.and(Bool.not(String.is_empty(tail)),last_is_brace(tail)))

def last_is_brace(s: String) -> Bool:
  match s:
    case SNil{}: False{}
    case SCon{+h, +tail}:
      match tail:
        case SNil{}: Char.is_eq(h,Char.from_u32(125))
        case other: last_is_brace(tail)

def decode_owner_known(parts: List<String>) -> OwnerQuery:
  match count_field(parts,"owner_query"):
    case 0: OwnerQueryFailed{"owner query key missing"}
    case 1:
      match owner_value(parts):
        case "known":
          match count_field(parts,"observing"):
            case 1:
              match observing_value(parts):
                case "true": OwnerKnown{True{}}
                case "false": OwnerKnown{False{}}
                case other: OwnerQueryFailed{"observing is not a boolean"}
            case other: OwnerQueryFailed{"observing key missing or duplicated"}
        case "absent": OwnerAbsent{}
        case "malformed": OwnerMalformed{}
        case other: OwnerQueryFailed{"owner query value malformed"}
    case other: OwnerQueryFailed{"owner query key duplicated"}

and owner_value(parts: List<String>) -> String:
  find_quoted(find_field(parts,"owner_query"))

and observing_value(parts: List<String>) -> String:
  find_field(parts,"observing")

def find_quoted(raw: String) -> String:
  match String.split(raw, Char.from_u32(34)):
    case before <> inside <> after <> Nil{}: Bool.pick(String,Bool.and(String.is_empty(before),value_tail(after)),inside,"")
    case other: ""

def decode_owner(state: String) -> OwnerQuery:
  match String.is_empty(state):
    case True{}: OwnerQueryFailed{"owner query returned no state"}
    case False{}:
      match object_shape(state):
        case False{}: OwnerQueryFailed{"owner state is not one object"}
        case True{}: decode_owner_known(String.split(state, Char.from_u32(44)))

# The composed decision: the directory probe supplies the native facts and
# the typed owner query supplies the custody facts. An answering owner
# retains settlement whether or not an observer client is attached; a
# control file alone only says keeper custody is possible; malformed or
# failed owner queries stay uncertain; only a genuinely absent owner with
# no control evidence presents the ended-unknown outcome.
def decide(observation: CustodyObservation, owner: OwnerQuery) -> Presentation:
  match observation:
    case Observed{+native, +status, keeper, +reason}:
      match native:
        case "alive": KeepRecorded{}
        case "ended":
          match String.is_empty(status):
            case True{}:
              match owner:
                case OwnerKnown{+observing}: PresentUncertain{Bool.pick(String, observing, "native ended, owner retains custody", "native ended, owner present without observer")}
                case OwnerAbsent{}:
                  Bool.pick(Presentation, String.eq(keeper, "file-present"), PresentUncertain{"native ended; keeper custody possible"}, PresentEnded{"unknown (native ended; exit status not retained)"})
                case OwnerMalformed{}: PresentUncertain{"custody uncertain: owner metadata malformed"}
                case OwnerQueryFailed{+failure}: PresentUncertain{"custody uncertain: " ++ failure}
            case False{}: PresentEnded{status}
        case other:
          Bool.pick(Presentation, String.is_empty(reason), PresentUncertain{"custody state unreported"}, PresentUncertain{"custody uncertain: " ++ reason})

def probe_failed(error: U32 & String) -> String:
  (code, text)=error
  String.concat(["native=uncertain;status=;keeper=unknown;reason=observation failed: ", U32.show(code), " ", text])
