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

def contextual_verb(+verb: String) -> Bool:
  Bool.or(String.eq(verb,"session"),
    Bool.or(String.eq(verb,"player"),
      Bool.or(String.eq(verb,"players"),
        Bool.or(String.eq(verb,"assignment"),
          Bool.or(String.eq(verb,"completion-request"),
            Bool.or(String.eq(verb,"completion-confirmed"),String.eq(verb,"guide")))))))

def contextual_current(known: Bool, verb: String, args: List<String>) -> Route:
  match known:
    case True{}: Action{Implicit{".",False{},A.parse(Con{verb,args})}}
    case False{}: Legacy{Con{verb,args}}

def contextual_project(known: Bool, path: String, verb: String, args: List<String>) -> Route:
  match known:
    case True{}: Action{Implicit{path,True{},A.parse(Con{verb,args})}}
    case False{}: Legacy{Con{"--project",Con{path,Con{verb,args}}}}

def contextual_args(project: Bool, known: Bool, verb: String, args: List<String>) -> Route:
  match project:
    case True{}:
      match args:
        case path <> +action <> rest: contextual_project(contextual_verb(action),path,action,rest)
        case other: Legacy{Con{verb,other}}
    case False{}: contextual_current(known,verb,args)

def contextual(args: List<String>) -> Route:
  match args:
    case Nil{}: Legacy{Nil{}}
    case +verb <> rest: contextual_args(String.eq(verb,"--project"),contextual_verb(verb),verb,rest)

def legacy_route(args: List<String>) -> Route:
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
    case other: contextual(other)

def leading_project(known: Bool, path: String, verb: String, args: List<String>) -> Route:
  match known:
    case True{}: contextual_project(True{},path,verb,args)
    case False{}: legacy_route(Con{"--project",Con{path,Con{verb,args}}})

def project_before_legacy(project: Bool, verb: String, args: List<String>) -> Route:
  match project:
    case True{}:
      match args:
        case path <> +action <> rest: leading_project(contextual_verb(action),path,action,rest)
        case other: legacy_route(Con{verb,other})
    case False{}: legacy_route(Con{verb,args})

def leading_contextual(known: Bool, +verb: String, args: List<String>) -> Route:
  match known:
    case True{}: contextual_current(True{},verb,args)
    case False{}: project_before_legacy(String.eq(verb,"--project"),verb,args)

def parse(args: List<String>) -> Route:
  match args:
    case Nil{}: legacy_route(Nil{})
    case +verb <> rest: leading_contextual(contextual_verb(verb),verb,rest)
