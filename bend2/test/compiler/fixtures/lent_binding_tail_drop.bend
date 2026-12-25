import Base

# The line splitter and trim_nl of bend2/src/git/text.bend. tail_trim owns its
# argument. Its body, trim_nl, lends the argument to split_lines inside the
# argument of the tail call to join. split_lines borrows its argument because
# lend_split uses the value again after the call.

def is_nl(c: Char) -> Bool:
  Bool.pick(Bool, U32.is_eq(Char.to_u32(c), 10), True{}, False{})

def rev_go(s: String, acc: String) -> String:
  match s:
    case SNil{}: acc
    case SCon{c, rest}: rev_go(rest, SCon{c, acc})

def str_rev(s: String) -> String:
  rev_go(s, SNil{})

def split_emit(nl: Bool, acc: String, out: List<String>) -> List<String>:
  match nl:
    case True{}: Con{str_rev(acc), out}
    case False{}: out

def split_keep(nl: Bool, c: Char, acc: String) -> String:
  match nl:
    case True{}: SNil{}
    case False{}: SCon{c, acc}

def split_flush(acc: String, out: List<String>) -> List<String>:
  match acc:
    case SNil{}: out
    case SCon{c, r}: Con{str_rev(acc), out}

def split_at(s: String, acc: String, out: List<String>) -> List<String>:
  match s:
    case SNil{}: split_flush(acc, out)
    case SCon{c, rest}:
      +cc = c
      +nl = is_nl(cc)
      +acc2 = acc
      split_at(rest, split_keep(nl, cc, acc2), split_emit(nl, acc2, out))

def split_lines(s: String) -> List<String>:
  List.reverse(&1, String, split_at(s, SNil{}, Nil{}))

def join_go(sep: String, xs: List<String>, s: String) -> String:
  match xs:
    case Nil{}: s
    case Con{h, t}:
      +sp = sep
      join_go(sp, t, s ++ sp ++ h)

def join(sep: String, xs: List<String>) -> String:
  match xs:
    case Nil{}: ""
    case Con{h, t}: join_go(sep, t, h)

def trim_nl(s: String) -> String:
  join("\n", split_lines(s))

def lend_split(+text: String) -> Bool:
  String.eq(join("\n", split_lines(text)), text)

def tail_trim(value: String) -> String:
  trim_nl(value)

def report(same: Bool, +text: String) -> String:
  Bool.pick(String, same, text, "different\n" ++ text)

def main() -> IO(Unit):
  do IO<Unit>:
    args : List<String> <- IO.args()
    +first : String <- IO.pure(String, join(" ", args))
    IO.print(report(lend_split(first), tail_trim(first)))
