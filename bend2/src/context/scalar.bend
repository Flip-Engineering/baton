# Scalar decoding for UTF-8 byte strings used by Baton transports.
# The decoder accepts valid Unicode text and reports invalid UTF-8,
# surrogate code points, and embedded NUL as distinct results.
import Base

def ch_of(+code: U32) -> Char:
  Char.from_u32(code)

def rev_go(s: String, +acc: String) -> String:
  match s:
    case SNil{}: acc
    case SCon{+head, +tail}: rev_go(tail, SCon{head, acc})

def reverse(s: String) -> String:
  rev_go(s, SNil{})

type Scalar is Data:
  ScalarText{value: String}
  ScalarBadUtf8{}
  ScalarSurrogate{}
  ScalarNul{}

type DState is Data:
  DStart{acc: String}
  DPendA{b0: U32, acc: String}
  DPendB{b0: U32, acc: String}
  DPendBb{b0: U32, b1: U32, acc: String}
  DPendC{b0: U32, acc: String}
  DPendCb{b0: U32, b1: U32, acc: String}
  DPendCc{b0: U32, b1: U32, b2: U32, acc: String}
  DBad{reason: String}

def scalar_reason(s: Scalar) -> String:
  match s:
    case ScalarText{value}: ""
    case ScalarBadUtf8{}: "invalidUtf8"
    case ScalarSurrogate{}: "surrogate"
    case ScalarNul{}: "nulInString"

def scalar_value(s: Scalar) -> String:
  match s:
    case ScalarText{value}: value
    case ScalarBadUtf8{}: SNil{}
    case ScalarSurrogate{}: SNil{}
    case ScalarNul{}: SNil{}

def bad_scalar(reason: String) -> Scalar:
  match reason:
    case "nul": ScalarNul{}
    case "surrogate": ScalarSurrogate{}
    case other: ScalarBadUtf8{}

def cont_ok(+b: U32) -> Bool:
  Bool.pick(Bool, U32.is_lt(b, 128), False{}, U32.is_lt(b, 192))

def low6(+b: U32) -> U32:
  U32.and(b, 63)

def tail_pair(+head: U32, +next: U32) -> U32:
  U32.or(U32.mul(U32.and(head, 31), 64), low6(next))

def three_cp(+b0: U32, +b1: U32, +b2: U32) -> U32:
  U32.or(U32.mul(U32.and(b0, 15), 4096), U32.or(U32.mul(low6(b1), 64), low6(b2)))

def four_cp(+b0: U32, +b1: U32, +b2: U32, +b3: U32) -> U32:
  U32.or(U32.mul(U32.and(b0, 7), 262144), U32.or(U32.mul(U32.and(b1, 63), 4096), U32.or(U32.mul(low6(b2), 64), low6(b3))))

def overlong3(+b0: U32, +b1: U32) -> Bool:
  Bool.pick(Bool, U32.is_eq(b0, 224), U32.is_lt(b1, 160), False{})

def surrogate3(+b0: U32, +b1: U32) -> Bool:
  Bool.pick(Bool, U32.is_eq(b0, 237), U32.is_lt(159, b1), False{})

def overlong4(+b0: U32, +b1: U32) -> Bool:
  Bool.pick(Bool, U32.is_eq(b0, 240), U32.is_lt(b1, 144), False{})

def above4(+b0: U32, +b1: U32) -> Bool:
  Bool.pick(Bool, U32.is_eq(b0, 244), U32.is_lt(143, b1), False{})

def close3(+b0: U32, +b1: U32, +b: U32, acc: String) -> DState:
  Bool.pick(DState, overlong3(b0, b1), DBad{"invalidUtf8"},
    Bool.pick(DState, surrogate3(b0, b1), DBad{"surrogate"},
      DStart{SCon{ch_of(three_cp(b0, b1, b)), acc}}))

def close4(+b0: U32, +b1: U32, +b2: U32, +b: U32, acc: String) -> DState:
  Bool.pick(DState, overlong4(b0, b1), DBad{"invalidUtf8"},
    Bool.pick(DState, above4(b0, b1), DBad{"invalidUtf8"},
      DStart{SCon{ch_of(four_cp(b0, b1, b2, b)), acc}}))

def pend_a(+b0: U32, acc: String, +b: U32) -> DState:
  Bool.pick(DState, cont_ok(b), DStart{SCon{ch_of(tail_pair(b0, b)), acc}}, DBad{"invalidUtf8"})

def pend_b(+b0: U32, acc: String, +b: U32) -> DState:
  Bool.pick(DState, cont_ok(b), DPendBb{b0, b, acc}, DBad{"invalidUtf8"})

def pend_bb(+b0: U32, +b1: U32, acc: String, +b: U32) -> DState:
  Bool.pick(DState, cont_ok(b), close3(b0, b1, b, acc), DBad{"invalidUtf8"})

def pend_c(+b0: U32, acc: String, +b: U32) -> DState:
  Bool.pick(DState, cont_ok(b), DPendCb{b0, b, acc}, DBad{"invalidUtf8"})

def pend_cb(+b0: U32, +b1: U32, acc: String, +b: U32) -> DState:
  Bool.pick(DState, cont_ok(b), DPendCc{b0, b1, b, acc}, DBad{"invalidUtf8"})

def pend_cc(+b0: U32, +b1: U32, +b2: U32, acc: String, +b: U32) -> DState:
  Bool.pick(DState, cont_ok(b), close4(b0, b1, b2, b, acc), DBad{"invalidUtf8"})

def head_state(+b: U32, +acc: String) -> DState:
  Bool.pick(DState, U32.is_eq(b, 0), DBad{"nul"},
    Bool.pick(DState, U32.is_lt(b, 128), DStart{SCon{ch_of(b), acc}},
      Bool.pick(DState, U32.is_lt(b, 194), DBad{"invalidUtf8"},
        Bool.pick(DState, U32.is_lt(b, 224), DPendA{b, acc},
          Bool.pick(DState, U32.is_lt(b, 240), DPendB{b, acc},
            Bool.pick(DState, U32.is_lt(b, 245), DPendC{b, acc}, DBad{"invalidUtf8"}))))))


def step_state(state: DState, +b: U32) -> DState:
  match state:
    case DStart{acc}: head_state(b, acc)
    case DPendA{b0, acc}: pend_a(b0, acc, b)
    case DPendB{b0, acc}: pend_b(b0, acc, b)
    case DPendBb{b0, b1, acc}: pend_bb(b0, b1, acc, b)
    case DPendC{b0, acc}: pend_c(b0, acc, b)
    case DPendCb{b0, b1, acc}: pend_cb(b0, b1, acc, b)
    case DPendCc{b0, b1, b2, acc}: pend_cc(b0, b1, b2, acc, b)
    case DBad{reason}: DBad{reason}

def feed_state(rest: String, +state: DState) -> DState:
  match rest:
    case SNil{}: state
    case SCon{+head, +tail}: feed_state(tail, step_state(state, Char.to_u32(head)))

def state_scalar(state: DState) -> Scalar:
  match state:
    case DStart{acc}: ScalarText{reverse(acc)}
    case DBad{reason}: bad_scalar(reason)
    case DPendA{b0, acc}: ScalarBadUtf8{}
    case DPendB{b0, acc}: ScalarBadUtf8{}
    case DPendBb{b0, b1, acc}: ScalarBadUtf8{}
    case DPendC{b0, acc}: ScalarBadUtf8{}
    case DPendCb{b0, b1, acc}: ScalarBadUtf8{}
    case DPendCc{b0, b1, b2, acc}: ScalarBadUtf8{}

def decode_scalar_utf8(+bytes: String) -> Scalar:
  state_scalar(feed_state(bytes, DStart{SNil{}}))

# ---------------------------------------------------------------------------

law scalar_codec_decodes_four_byte_utf8:
  {decode_scalar_utf8("\u{f0}\u{9f}\u{a7}\u{aa}") == ScalarText{"🧪"} : Scalar}

def scalar_codec_decodes_four_byte_utf8():
  {==}

def invalid_leads_and_continuations() -> Bool:
  Bool.and(
    Bool.and(String.eq(scalar_reason(decode_scalar_utf8("\u{80}")), "invalidUtf8"), String.eq(scalar_reason(decode_scalar_utf8("\u{c2}\u{20}")), "invalidUtf8")),
    Bool.and(String.eq(scalar_reason(decode_scalar_utf8("\u{e2}\u{82}")), "invalidUtf8"), String.eq(scalar_reason(decode_scalar_utf8("\u{f5}\u{80}\u{80}\u{80}")), "invalidUtf8")))

law scalar_codec_rejects_invalid_leads_and_continuations:
  {invalid_leads_and_continuations() == True{} : Bool}

def scalar_codec_rejects_invalid_leads_and_continuations():
  {==}

def rejects_overlong_forms() -> Bool:
  Bool.and(
    String.eq(scalar_reason(decode_scalar_utf8("\u{c0}\u{af}")), "invalidUtf8"),
    Bool.and(String.eq(scalar_reason(decode_scalar_utf8("\u{e0}\u{80}\u{af}")), "invalidUtf8"), String.eq(scalar_reason(decode_scalar_utf8("\u{f0}\u{80}\u{80}\u{af}")), "invalidUtf8")))

law scalar_codec_rejects_overlong_forms:
  {rejects_overlong_forms() == True{} : Bool}

def scalar_codec_rejects_overlong_forms():
  {==}

def rejects_surrogates_and_values_above_unicode() -> Bool:
  Bool.and(String.eq(scalar_reason(decode_scalar_utf8("\u{ed}\u{a0}\u{80}")), "surrogate"), String.eq(scalar_reason(decode_scalar_utf8("\u{f4}\u{90}\u{80}\u{80}")), "invalidUtf8"))

law scalar_codec_rejects_surrogates_and_values_above_unicode:
  {rejects_surrogates_and_values_above_unicode() == True{} : Bool}

def scalar_codec_rejects_surrogates_and_values_above_unicode():
  {==}

def rejects_embedded_nul() -> Bool:
  String.eq(scalar_reason(decode_scalar_utf8("a\u{0}b")), "nulInString")

law scalar_codec_rejects_embedded_nul:
  {rejects_embedded_nul() == True{} : Bool}

def scalar_codec_rejects_embedded_nul():
  {==}
