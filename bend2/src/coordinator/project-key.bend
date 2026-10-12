# The project key shared by the database pointer and the project settings
# document. A Git project is identified by its canonical Git common
# directory; a non-Git project uses its canonical path. Linked worktrees
# resolve the same common directory, so they share one key.
import Base
import ../host/control.bend as Host
import ../git/process.bend as Git
import ../git/types.bend as G
import ../git/text.bend as Tx

def git_common_args() -> List<String>:
  ["rev-parse", "--path-format=absolute", "--git-common-dir"]

# The absolute common directory in git's answer, or "" when git failed.
def common_output(+out: String, zero: Bool) -> String:
  match zero:
    case True{}: out
    case False{}: ""

def common_of(resolved: G.GitOut) -> String:
  match resolved:
    case G.GRun{code, out}: common_output(Tx.trim_nl(out), U32.is_eq(code, 0))
    case G.GBroken{detail}: ""

def common_ok(common: String) -> Bool:
  Bool.not(String.is_empty(common))

def canonical_or_abs(+abs: String, result: Result<&1,&1,U32 & String,String>) -> String:
  match result:
    case Fail{error}: abs
    case Done{value}: value

# Canonicalize git's absolute answer through the normal workspace resolver,
# keeping the answer itself when the resolver refuses it.
def canonicalize_common(+raw: String, keyed: Bool) -> IO(String):
  match keyed:
    case True{}:
      do IO<String>:
        found : Result<&1,&1,U32 & String,String> <- Host.Control.workspace(raw)
        IO.pure(String, canonical_or_abs(raw, found))
    case False{}: IO.pure(String, "")

# The project key: the canonical common directory when git named one, else
# the canonical path itself.
def key_of(canonical: String, common: String, keyed: Bool) -> String:
  match keyed:
    case True{}: common
    case False{}: canonical

# The canonical common directory of one recorded workspace, or "" when git
# has no answer for it.
def workspace_common(directory: String) -> IO(String):
  do IO<String>:
    resolved : G.GitOut <- Git.runGit(directory, git_common_args())
    +raw : String <- IO.pure(String, common_of(resolved))
    canonicalize_common(raw, common_ok(raw))

def pointer_path(key: String) -> String:
  key ++ "/baton2/database"

def settings_path(key: String) -> String:
  key ++ "/baton2/settings.json"

def project_key(+path: String) -> IO(String):
  do IO<String>:
    +canonical : String <- IO.try(String,Host.Control.workspace(path))
    +common : String <- workspace_common(canonical)
    IO.pure(String,key_of(canonical,common,common_ok(common)))
