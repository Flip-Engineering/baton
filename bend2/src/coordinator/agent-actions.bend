import Base
import ../git/text.bend as Tx

type Body is Data:
  Missing{}
  Text{value: String}
  File{path: String}
  Bad{cause: String}

type Message is Data:
  Item{recipient: String, id: String, kind: String, body: Body}

type Action is Type:
  Inbox{}
  Read{ids: List<String>}
  Send{items: List<Message>}
  Acknowledge{ids: List<String>, receipt: String}
  Help{action: String}
  Invalid{cause: String}

def reverse_ids(ids: List<String>, tail: List<String>) -> List<String>:
  match ids:
    case Nil{}: tail
    case id <> rest: reverse_ids(rest,Con{id,tail})

def reverse_items(items: List<Message>, tail: List<Message>) -> List<Message>:
  match items:
    case Nil{}: tail
    case item <> rest: reverse_items(rest,Con{item,tail})

def body_option(body: Body, value: Body) -> Body:
  match body:
    case Missing{}: value
    case Bad{cause}: Bad{cause}
    case other: Bad{"send accepts exactly one --text TEXT or --file PATH per message."}

def send_done(+recipient: String, id: String, +kind: String, body: Body,
              items: List<Message>) -> Action:
  match body:
    case Missing{}: Invalid{"send requires --text TEXT or --file PATH."}
    case Bad{cause}: Invalid{cause}
    case value:
      Bool.pick(Action,Bool.or(String.is_empty(recipient),String.is_empty(kind)),
        Invalid{"send requires a recipient and --kind KIND for each message."},
        Send{reverse_items(Con{Item{recipient,id,kind,value},items},Nil{})})

def send_options(args: List<String>, +recipient: String, +id: String,
                 +kind: String, body: Body, items: List<Message>) -> Action:
  match args:
    case "--id" <> +value <> rest:
      Bool.pick(Action,Bool.or(Bool.not(String.is_empty(id)),String.is_empty(value)),
        Invalid{"send accepts one nonempty --id ID per message."},
        send_options(rest,recipient,value,kind,body,items))
    case "--kind" <> +value <> rest:
      Bool.pick(Action,Bool.or(Bool.not(String.is_empty(kind)),String.is_empty(value)),
        Invalid{"send accepts one nonempty --kind KIND per message."},
        send_options(rest,recipient,id,value,body,items))
    case "--text" <> value <> rest:
      send_options(rest,recipient,id,kind,body_option(body,Text{value}),items)
    case "--file" <> path <> rest:
      send_options(rest,recipient,id,kind,body_option(body,File{path}),items)
    case "and" <> target <> rest:
      match body:
        case Missing{}: Invalid{"send requires --text TEXT or --file PATH."}
        case Bad{cause}: Invalid{cause}
        case value:
          Bool.pick(Action,Bool.or(String.is_empty(recipient),String.is_empty(kind)),
            Invalid{"send requires a recipient and --kind KIND for each message."},
            send_options(rest,target,"","",Missing{},Con{Item{recipient,id,kind,value},items}))
    case "and" <> Nil{}: Invalid{"send requires a recipient after and."}
    case Nil{}: send_done(recipient,id,kind,body,items)
    case other: Invalid{"send expects --kind KIND, --text TEXT or --file PATH, optional --id ID, and optional and RECIPIENT."}

def acknowledge_ids(args: List<String>, ids: List<String>) -> Action:
  match args:
    case "--receipt" <> +receipt <> Nil{}:
      match ids:
        case Nil{}: Invalid{"acknowledge requires message IDs and a nonempty --receipt TEXT."}
        case collected:
          Bool.pick(Action,String.is_empty(receipt),
            Invalid{"acknowledge requires a nonempty --receipt TEXT."},
            Acknowledge{reverse_ids(collected,Nil{}),receipt})
    case Nil{}: Invalid{"acknowledge requires ID... --receipt TEXT."}
    case +id <> rest:
      Bool.pick(Action,Bool.or(String.is_empty(id),Tx.starts_with(id,"--")),
        Invalid{"acknowledge expects message IDs followed by --receipt TEXT."},
        acknowledge_ids(rest,Con{id,ids}))

def read_ids(args: List<String>, ids: List<String>) -> Action:
  match args:
    case Nil{}:
      match ids:
        case Nil{}: Invalid{"read requires one or more message IDs."}
        case collected: Read{reverse_ids(collected,Nil{})}
    case +id <> rest:
      Bool.pick(Action,Bool.or(String.is_empty(id),Tx.starts_with(id,"--")),
        Invalid{"read expects message IDs; use read --help for usage."},
        read_ids(rest,Con{id,ids}))

def parse(args: List<String>) -> Action:
  match args:
    case "help" <> Nil{}: Help{""}
    case "help" <> action <> Nil{}: Help{action}
    case "--help" <> Nil{}: Help{""}
    case "-h" <> Nil{}: Help{""}
    case action <> "--help" <> Nil{}: Help{action}
    case action <> "-h" <> Nil{}: Help{action}
    case "inbox" <> Nil{}: Inbox{}
    case "read" <> rest: read_ids(rest,Nil{})
    case "send" <> recipient <> rest: send_options(rest,recipient,"","",Missing{},Nil{})
    case "acknowledge" <> rest: acknowledge_ids(rest,Nil{})
    case other: Invalid{"Choose inbox, read, send or acknowledge; use help ACTION for usage."}

def help(action: String) -> String:
  match action:
    case "inbox": "inbox\nRead every pending message for the current agent with complete bodies. Reading preserves pending receipts.\n"
    case "read": "read ID...\nRead complete stored messages in argument order. Acknowledged messages remain readable. Each ID has its own result.\n"
    case "send": "send RECIPIENT --kind KIND (--text TEXT | --file PATH) [--id ID] [and RECIPIENT ...]\nEach clause supplies its own recipient, kind, body and optional ID. Omitted IDs are generated and returned. Explicit IDs retain existing exact-retry behavior. Each message reports admission, wake and receipt. PATH - reads stdin.\n"
    case "acknowledge": "acknowledge ID... --receipt TEXT\nRecord handling separately for each message owned by the current agent. Return each stored receipt; the first receipt remains retained.\n"
    case other: "usage: baton ACTION ARGS\n       baton --project PATH ACTION ARGS\n       baton as SESSION ACTION ARGS\nActions: inbox, read ID..., send RECIPIENT --kind KIND (--text TEXT | --file PATH), acknowledge ID... --receipt TEXT.\nBaton reads the database and session from the agent launch context. Existing Codex conversations resolve their session through the registered project and native conversation ID. --project PATH selects another registered project; as SESSION selects an explicit actor. Read IDs retain the existing public read scope. Use baton help ACTION for action-specific help. Multiple reads, independent sends and acknowledgements fit one invocation and return an individual result for each item.\n"
