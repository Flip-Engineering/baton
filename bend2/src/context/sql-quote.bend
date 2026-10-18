# Quote text as a SQL string literal by doubling each apostrophe.
import Base

def reverse_go(s: String, +acc: String) -> String:
  match s:
    case SNil{}: acc
    case SCon{+head, +tail}: reverse_go(tail, SCon{head, acc})

def reverse(s: String) -> String:
  reverse_go(s, SNil{})

def quote_char(+head: Char, tail: String, quote: Bool) -> String:
  match quote:
    case True{}: SCon{head,SCon{head,tail}}
    case False{}: SCon{head,tail}

def quote_reversed(s: String, +acc: String) -> String:
  match s:
    case SNil{}: acc
    case SCon{+head, +tail}:
      quote_reversed(tail, quote_char(head, acc, U32.is_eq(Char.to_u32(head), 39)))

def quote(s: String) -> String:
  "\u{27}" ++ reverse(quote_reversed(s, SNil{})) ++ "\u{27}"

law sql_quote_doubles_apostrophes_and_preserves_unicode:
  {quote("a'b λ") == "\u{27}a\u{27}\u{27}b λ\u{27}" : String}

def sql_quote_doubles_apostrophes_and_preserves_unicode():
  {==}

law sql_quote_preserves_empty_string:
  {quote("") == "\u{27}\u{27}" : String}

def sql_quote_preserves_empty_string():
  {==}
