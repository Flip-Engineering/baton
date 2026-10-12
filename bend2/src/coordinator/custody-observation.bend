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
def json_string(s: String) -> String:
  match s:
    case SNil{}: ""
    case SCon{+h, tail}:
      match Char.is_eq(h,Char.from_u32(34)):
        case True{}: String.concat(["\\\"", json_string(tail)])
        case False{}:
          match Char.is_eq(h,Char.from_u32(92)):
            case True{}: String.concat(["\\\\", json_string(tail)])
            case False{}: SCon{h,json_string(tail)}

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
    case head <> tail: String.concat([head, "=", join_value(tail)])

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

# A structural text containment check over verified string primitives, used
# to consume the structured owner-state facts the passive query reports.
def starts_with(s: String, prefix: String) -> Bool:
  match prefix:
    case SNil{}: True{}
    case SCon{ph, ptail}:
      match s:
        case SNil{}: False{}
        case SCon{sh, stail}:
          Bool.and(Char.is_eq(sh,ph),starts_with(stail,ptail))

def has_text(s: String, needle: String) -> Bool:
  match s:
    case SNil{}: False{}
    case SCon{+h, tail}:
      Bool.or(starts_with(s,needle),has_text(tail,needle))

# The presentation decision. A generation-validated surviving native keeps
# the recorded row untouched even without keeper evidence. An ended native
# presents the retained status when one exists; without a status and with a
# control file present, keeper custody is only possible and settlement
# stays with that keeper; without a control file the ended-unknown outcome
# presents. Everything else presents an explicit uncertainty beside the
# recorded phase.
# The composed decision: the directory probe supplies the native facts and
# the passive owner query supplies a live-owner fact. An answering owner
# that reports observing retains settlement; a control file alone only says
# keeper custody is possible; otherwise the ended-unknown outcome presents.
def decide_with_owner(observation: CustodyObservation, owner_observing: Bool) -> Presentation:
  match observation:
    case Observed{+native, +status, keeper, +reason}:
      match native:
        case "alive": KeepRecorded{}
        case "ended":
          match String.is_empty(status):
            case True{}:
              match owner_observing:
                case True{}: PresentUncertain{"native ended, owner retains custody"}
                case False{}:
                  Bool.pick(Presentation, String.eq(keeper, "file-present"), PresentUncertain{"native ended; keeper custody possible"}, PresentEnded{"unknown (native ended; exit status not retained)"})
            case False{}: PresentEnded{status}
        case other:
          Bool.pick(Presentation, String.is_empty(reason), PresentUncertain{"custody state unreported"}, PresentUncertain{"custody uncertain: " ++ reason})

# The observation line for a probe that failed outright. The recorded row
# keeps standing and the reader sees the failure as evidence.
def probe_failed(error: U32 & String) -> String:
  (code, text)=error
  String.concat(["native=uncertain;status=;keeper=unknown;reason=observation failed: ", U32.show(code), " ", text])
