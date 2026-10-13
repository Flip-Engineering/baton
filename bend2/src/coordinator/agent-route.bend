import Base
import ./agent-actions.bend as A

type Context is Type:
  Explicit{db: String, session: String, args: List<String>}
  Project{path: String, session: String, args: List<String>}
  Current{session: String, args: List<String>}
  Implicit{path: String, registered: Bool, action: A.Action}
  InDatabase{db: String, action: A.Action}

type Route is Type:
  Action{context: Context}
  Legacy{args: List<String>}

def parse(args: List<String>) -> Route:
  match args:
    case "as" <> session <> rest: Action{Current{session,rest}}
    case "inbox" <> rest: Action{Implicit{".",False{},A.parse(Con{"inbox",rest})}}
    case "read" <> rest: Action{Implicit{".",False{},A.parse(Con{"read",rest})}}
    case "send" <> rest: Action{Implicit{".",False{},A.parse(Con{"send",rest})}}
    case "acknowledge" <> rest: Action{Implicit{".",False{},A.parse(Con{"acknowledge",rest})}}
    case "help" <> rest: Action{Implicit{".",False{},A.parse(Con{"help",rest})}}
    case "--project" <> path <> "as" <> session <> rest: Action{Project{path,session,rest}}
    case "--project" <> path <> "inbox" <> Nil{}: Action{Implicit{path,True{},A.Inbox{}}}
    case "--project" <> path <> "read" <> rest: Action{Implicit{path,True{},A.parse(Con{"read",rest})}}
    case "--project" <> path <> "send" <> rest: Action{Implicit{path,True{},A.parse(Con{"send",rest})}}
    case "--project" <> path <> "acknowledge" <> rest: Action{Implicit{path,True{},A.parse(Con{"acknowledge",rest})}}
    case "--project" <> path <> "help" <> rest: Action{Implicit{path,True{},A.parse(Con{"help",rest})}}
    case db <> "as" <> session <> rest: Action{Explicit{db,session,rest}}
    case db <> "inbox" <> Nil{}: Action{InDatabase{db,A.Inbox{}}}
    case db <> "read" <> rest: Action{InDatabase{db,A.parse(Con{"read",rest})}}
    case db <> "send" <> rest: Action{InDatabase{db,A.parse(Con{"send",rest})}}
    case db <> "acknowledge" <> rest: Action{InDatabase{db,A.parse(Con{"acknowledge",rest})}}
    case other: Legacy{other}
