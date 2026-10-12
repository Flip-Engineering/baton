import Base

# Passive custody presentation for one recorded execution row (issue #712).
# The host probe reports evidence only; this module turns that evidence into
# a presentation action. It never settles, retires or rewrites the stored
# row: a surviving native keeps its recorded phase regardless of keeper
# presence, an unreadable observation stays explicitly uncertain, and an
# ended native with no retained status stays an unknown outcome rather than
# a clean exit.

# The host observation line grammar. The reason field runs to the next
# semicolon or the end of the line, so reason texts never contain one:
#   native=alive|ended|uncertain;status=<text>;keeper=present|absent|unknown;reason=<text>

type CustodyObservation is Data:
  Observed{native: String, status: String, keeper: String, reason: String}

type Presentation is Data:
  KeepRecorded{}
  PresentEnded{outcome: String}
  PresentUncertain{reason: String}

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
          match String.eq(key, name):
            case True{}: value
            case False{}: field_value(tail, name)
        case key <> rest:
          match String.eq(key, name):
            case True{}: join_value(rest)
            case False{}: field_value(tail, name)
        case other: field_value(tail, name)

def parse(line: String) -> CustodyObservation:
  match parse_fields(String.split(line, Char.from_u32(59)), Observed{"", "", "", ""}):
    case observation: observation

def parse_fields(fields: List<String>, observation: CustodyObservation) -> CustodyObservation:
  match fields:
    case Nil{}: observation
    case head <> tail:
      match parse_fields(tail, observation):
        case rest: fill(head, rest)

def fill(head: String, observation: CustodyObservation) -> CustodyObservation:
  match observation:
    case Observed{+native, +status, +keeper, +reason}:
      match field_value(Con{head, Nil{}}, "native"):
        case value:
          match String.is_empty(value):
            case False{}: Observed{value, status, keeper, reason}
            case True{}:
              match field_value(Con{head, Nil{}}, "status"):
                case status_value:
                  match String.is_empty(status_value):
                    case False{}: Observed{native, status_value, keeper, reason}
                    case True{}:
                      match field_value(Con{head, Nil{}}, "keeper"):
                        case keeper_value:
                          match String.is_empty(keeper_value):
                            case False{}: Observed{native, status, keeper_value, reason}
                            case True{}:
                              match field_value(Con{head, Nil{}}, "reason"):
                                case reason_value: Observed{native, status, keeper, reason_value}

# The presentation decision. A generation-validated surviving native keeps
# the recorded row untouched even when the keeper control file is absent.
# An ended native presents exited with the retained status text, or an
# explicit unknown when no status was retained. Everything else presents an
# explicit uncertainty beside the recorded phase.
def decide(observation: CustodyObservation) -> Presentation:
  match observation:
    case Observed{+native, +status, keeper, +reason}:
      match native:
        case "alive": KeepRecorded{}
        case "ended":
          match String.is_empty(status):
            case True{}:
              # An ended native with no retained status and a live keeper
              # leaves settlement to that keeper; only a lost keeper with no
              # retained terminal presents the ended-unknown outcome.
              Bool.pick(Presentation, String.eq(keeper, "present"), PresentUncertain{"native ended; keeper custody retained"}, PresentEnded{"unknown (native ended; exit status not retained)"})
            case False{}: PresentEnded{status}
        case other:
          Bool.pick(Presentation, String.is_empty(reason), PresentUncertain{"custody state unreported"}, PresentUncertain{"custody uncertain: " ++ reason})

# The observation line for a probe that failed outright. The recorded row
# keeps standing and the reader sees the failure as evidence.
def probe_failed(error: U32 & String) -> String:
  (code, text)=error
  String.concat(["native=uncertain;status=;keeper=unknown;reason=observation failed: ", U32.show(code), " ", text])
