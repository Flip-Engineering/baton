// NOTE: Bend's runtime was designed by humans, but this file was mostly written
// by AI's, as it includes a ton of optimizations. It works and tests pass, yet,
// bugs ARE expected. It will take some time for the compiler to be stable.

import * as fs from "node:fs";
import * as path from "node:path";
import { createHash } from "node:crypto";

import * as Bend from "./bend.ts";
import * as Fact from "./facts.ts";
import { Fragments, chunks as fragment_chunks, equal as fragment_equal } from "./fragments.ts";
import type { Fragment, Range as CodeRange } from "./fragments.ts";
import { canonical_helpers, c_identifiers, content_name } from "./link.ts";

const DIAGNOSTICS = process.env.BEND_COMPILER_DIAGNOSTICS === "1";
const diagnostic_started = performance.now();
const heap_stats = DIAGNOSTICS && "Bun" in globalThis
  ? require("bun:jsc").heapStats as () => {
      heapSize: number; heapCapacity: number; extraMemorySize: number;
      objectCount: number; objectTypeCounts: Record<string, number>;
    } : null;
let diagnostic_facts: Fact.Trace | null = null;
let diagnostic_literals: { word_leaves: number; word_nodes: number } | null = null;
const diagnostic_columns = new Map<string, number>();
let diagnostic_context: { event: string; details: Record<string, unknown> } | null = null;
export function diagnostics_enabled(): boolean { return DIAGNOSTICS; }
function diagnostic_stage(event: string, details: Record<string, unknown> = {}): void {
  if (DIAGNOSTICS) diagnostic_context = { event, details };
}
export function diagnostic(event: string, details: Record<string, unknown> = {}): void {
  if (!DIAGNOSTICS) return;
  diagnostic_stage(event, details);
  fs.writeSync(2, JSON.stringify({
    compiler_diagnostic: event,
    at: new Date().toISOString(),
    elapsed_ms: performance.now() - diagnostic_started,
    memory: process.memoryUsage(),
    caches: { probes: PROBES.length, teles: TELES.size, opens: OPENS.size,
      uses: USES.size, folds: FOLDS.size, spines: SPINES.size, consts: CONSTS.size },
    ...details,
  }) + "\n");
}
function diagnostic_heap(phase: string, details: Record<string, unknown> = {}): void {
  if (heap_stats === null) return;
  const { heapSize, heapCapacity, extraMemorySize, objectCount, objectTypeCounts } = heap_stats();
  diagnostic("heap.census", { phase, heapSize, heapCapacity, extraMemorySize,
    objectCount, objectTypeCounts, ...details });
}

// Count the checked syntax without opening closures or normalizing cells.
// String constructor matches identify the subgraphs containing their columns.
function diagnostic_literal_columns(k: string, term: Bend.LTerm): void {
  if (!DIAGNOSTICS) return;
  const seen = new WeakMap<object, boolean>();
  const counted = new WeakSet<object>();
  const stack: [unknown, boolean][] = [[term, false]];
  let nodes = 0;
  while (stack.length > 0) {
    const [value, inside] = stack.pop()!;
    if (value === null || typeof value !== "object") continue;
    const t = value as Record<string, unknown>;
    const column = inside || (t.$ === "Mat" && t.k === "SCon");
    const prior = seen.get(value);
    if (prior === true || (prior === false && !column)) continue;
    seen.set(value, column);
    if (column && typeof t.$ === "string" && !counted.has(value)) {
      counted.add(value);
      nodes += 1;
    }
    for (const key of Object.keys(t)) {
      if (key !== "s") stack.push([t[key], column]);
    }
  }
  diagnostic_columns.set(k, nodes);
}

export function diagnostic_error(error: unknown): void {
  if (!DIAGNOSTICS) return;
  const last_operation = diagnostic_context;
  try {
    diagnostic("exception", { last_operation, error: error instanceof Error
      ? { name: error.name, message: error.message, stack: error.stack ?? null }
      : { name: typeof error, message: String(error), stack: null } });
  } catch {
    // Keep the original compiler error available if stderr rejects the diagnostic.
  }
}
function diagnostic_join(site: string, values: (string | number)[],
  separator: string): string {
  if (!DIAGNOSTICS) return values.join(separator);
  let code_units = separator.length * Math.max(0, values.length - 1);
  let largest_part = 0;
  for (const value of values) {
    const length = typeof value === "string" ? value.length : String(value).length;
    code_units += length;
    largest_part = Math.max(largest_part, length);
  }
  diagnostic("join.begin", { site, parts: values.length, code_units, largest_part });
  const result = values.join(separator);
  diagnostic("join.end", { site, code_units: result.length });
  return result;
}

// Reclaim garbage at an emission-pass boundary. Under `bun --smol` JSC runs
// few full collections on this workload, so the previous pass's emitted
// lines and temporary terms otherwise stay in the old generation while the
// next pass allocates. A forced collection at the boundary keeps the peak
// near the live set. Memory management only: the emitted C is unchanged.
function collect_full(): void {
  // Bun installs gc; this compiler has no ambient Bun type. The cast names
  // the one host member read here.
  const runtime = globalThis as typeof globalThis & {
    Bun?: { gc(force: boolean): void };
  };
  runtime.Bun?.gc(true);
}

// Comp
// ====

// Types
// =====

type Kind = "w32" | "w64" | "box";

type Lay = { ks: Kind[]; arms: Arm[] | null };

type Arm = { k: Bend.Name; fs: Field[] };

type Field = { at: number; lay: Lay };

type Val = { ws: string[]; lay: Lay; stat: boolean };

type Bind = { val: Val; n: number; A: HTerm };

type Dst = Val | null;

export type Seg = {
  fid: string;
  def: Bend.Name;
  ret: Lay;
  lines: string[];
  params: string[];
  ks: Kind[];
  frame: { pop: number; at: number[] } | null;
  refs: Set<string>;
  cids: Map<string, number>;
  host?: boolean;
  spin?: boolean;
  fork?: boolean;
};

export type CodeUnit = Pick<File, "unit" | "segs" | "spins" | "statics" | "tabs" | "clos" | "lend">;
type Unit = Fragment;

type Spine = {
  h: HTerm;
  t: HTerm;
  all: HTerm[];
  args: HTerm[];
  tld: TLD | undefined;
  call: Call | null;
};

type HTerm = Bend.HTerm;

type Def  = Bend.Def & { h?: HTerm };

type TLD  = Bend.ADT | Def;

type Book = Omit<Bend.Book, "tlds"> & { tlds: Record<Bend.Name, TLD> };

type Src = { refs: Set<Bend.Name>; deps: Set<Bend.Name>; flat: boolean;
  claims?: Set<Bend.Name> };

type Carb = {
  store?: import("./store.ts").CheckedWriter;
  masks?: Map<Bend.Name, boolean[]>;
  // The book as the caller holds it. `book` is a shallow copy of it, so a
  // definition the compiler rewrites must be rewritten there too, or the
  // caller keeps the pre-elaboration object alive for the whole compile.
  src: Book;
  book: Book;
  bangs: Set<Bend.Name>;
  sites: Map<Bend.Name, number>;
  hot: Set<Bend.Name>;
  stat: Set<Bend.Name>;
  own: Set<string>;
  lend: Set<string>;
};

type File = Carb & {
  facts_only: boolean;
  unit: string;
  heated: Set<string>;
  obligations: Map<string, Set<string>>;
  spares: { words: number; name: string; z: boolean }[];
  fresh: Map<string, number>;
  uses: Map<Probe, Bind>;
  brwl: Map<string, string>;
  rest: HTerm[];
  def: Bend.Name;
  segs: Seg[];
  seg: Seg;
  tab: number;
  decl: string;
  cids: Map<string, number>;
  tabs: Map<string, number>;
  spins: [string, string, Set<string>, Map<string, number>][];
  spun: Map<string, string>;
  armSeq: number;
  armBusy: Set<string>;
  armHints: Map<string, ArmRep[]>;
  clos: Set<string>;
  img: string[];
  statics: Map<string, string[]>;
  lits: Map<string, number>;
  consts: Map<string, Map<HTerm, Val>>;
  reqs: string;
  fuel: number;
};

type Gen = string | ((xs: string[]) => string);

type Native = Record<Bend.Name, {
  intr: Gen;
  elim?: string[];
  cond?: string;
}>;

type Of<K> = Extract<HTerm, { $: K }>;

type HAll = Of<"All">;

type Probe = Of<"Var">;

type ArmRep = { term: HTerm; name: string; lay: Lay; ks: Kind[]; caps: Probe[] };

type HAdt = Of<"ADT">;

type HLet = Of<"Let">;

// Immutable balanced maps share unchanged branches between subtree summaries.
type UNode = { i: number; n: number; l: UMap; r: UMap; h: number; size: number };
type UMap = UNode | null;

type Level = [string, HTerm, () => Val[], boolean?];

type Chain = [HTerm, number | null][];

type Leaf = [HTerm, number, number, number, boolean];

type Call = {
  k: Bend.Name;
  args: HTerm[];
  all: HTerm[];
  bang?: boolean;
};

type Intr = {
  C?: Gen | string[];
  call?: boolean;
  JS: Gen;
};

type Dom = [Bend.Quant, Bend.Name, HTerm];

type Sig = { live: Dom[]; lays: Lay[]; ret: Lay };

type Show = { cells: (number | Bend.Name)[]; names: string[] };

// Constants
// =========

const CLO_APPLY = "Clo.apply";

const ATOM   = /^(?:[A-Za-z_$][A-Za-z0-9_$]*|\d+n?|\d+\.\d+)$/;
const STRLIT = new RegExp("^\"(?:[^\"\\\\]|\\\\.)*\"$");

const NATIVE_DIE = " does not match the native format of its type";

// The term nodes one segment may gain by folding calls at compile time.
const FOLD_FUEL = 8192;

// A native with this many lines or more is a call on both lanes: the
// device inlines every native into every caller (hvm5 under a bang: 32 s
// of Metal compile, 2.6 s so); at 128 raytrace lost 31% on PAR-CPU.
const SPIN_FAR = 256;

const USE0: UMap = null;

const W32: Lay = { ks: ["w32"], arms: null };

const BOX: Lay = { ks: ["box"], arms: null };

const W64: Lay = { ks: ["w64"], arms: null };

const WORDS: Record<string, Lay> = Object.setPrototypeOf(
  { U32: W32, F32: W32, Nat: W64 }, null);

// The widest flat layouts (the u8 arity tables): the shader's Tri is 24 words.
const WIDE = 255;

const ERRS = ("|*|*|out of memory: run again with a bigger span, as in"
  + " --gpu 8GB|a function the device does not hold|a Nat past the"
  + " largest immediate 2^48-1|*|memory fault (machine stack overflow?)|an"
  + " array past the deepest block class 31").split("|")
  .map((e) => e === "*" ? "runtime fail-stop" : e);

// Operations
// ----------

const CMPS = "is_eq:==:=== is_ne:!=:!== is_lt:< is_le:<= is_gt:> is_ge:>=";

const OPERATIONS: Record<string, Intr> = Object.setPrototypeOf({
  ...tpl_ops("u32_", "add:+ sub:- and:& or:| xor:^",
    "U32_BIN($0, $o, $1)", "(($0 $o $1) >>> 0)"),
  ...tpl_ops("u32_", CMPS, "U32_BIN($0, $o, $1)", "($0 $o $1)"),
  u32_mul: {
    C:  "U32_BIN($0, *, $1)",
    JS: "(Math.imul($0, $1) >>> 0)",
  },
  u32_div: {
    C:  "((u32)($1) == 0 ? 0 : (u64)U32_QUO((u32)($0), (u32)($1)))",
    JS: "($1 === 0 ? 0 : ($0 / $1) >>> 0)",
  },
  u32_mod: {
    C:  "((u32)($1) == 0 ? $0 : U32_BIN($0, -,"
      + " U32_QUO((u32)($0), (u32)($1)) * $1))",
    JS: "($1 === 0 ? $0 : $0 % $1)",
  },
  ...tpl_ops("u32_", "inc:+ shl:<< shr:>>:>>>", "U32_BIN($0, $o, 1)",
    "(($0 $o 1) >>> 0)"),
  ...tpl_ops("u32_", "shln:<< shrn:>>:>>>", "($1 >= 32 ? 0 : U32_BIN($0, $o, $1))",
    "($1 >= 32n ? 0 : ($0 $o Number($1)) >>> 0)"),
  u32_not: {
    C:  "((u64)~(u32)($0))",
    JS: "(~$0 >>> 0)",
  },
  u32_is_zero: {
    C:  "U32_BIN($0, ==, 0)",
    JS: "($0 === 0)",
  },
  u32_cmp: {
    C:  "(U32_BIN($0, >, $1) + U32_BIN($0, >=, $1))",
    JS: "cmp_new($0, $1)",
  },
  u32_to_f32: {
    C:  "f32_rewrap((f32)(u32)($0))",
    JS: "Math.fround($0)",
  },
  u32_to_nat: {
    C:  "$0",
    JS: "BigInt($0)",
  },
  u32_from_nat: {
    C:  "((u64)(u32)($0))",
    JS: "Number($0 & 0xFFFFFFFFn)",
  },
  ...tpl_ops("f32_", "add:+ sub:- mul:* div:/",
    "f32_rewrap(f32_unbox($0) $o f32_unbox($1))", "Math.fround($0 $o $1)"),
  f32_neg: {
    C:  "f32_rewrap(-f32_unbox($0))",
    JS: "(-$0)",
  },
  ...tpl_ops("f32_", CMPS, "((u64)(f32_unbox($0) $o f32_unbox($1)))",
    "($0 $o $1)"),
  ...tpl_ops("f32_", "sqrt exp log log2 log10 sin cos tan asin acos atan"
    + " sinh cosh tanh floor ceil trunc abs:fabs:abs",
    "f32_rewrap((f32)$o(f32_unbox($0)))", "Math.fround(Math.$o($0))"),
  ...tpl_ops("f32_", "pow atan2",
    "f32_rewrap((f32)$o(f32_unbox($0), f32_unbox($1)))",
    "Math.fround(Math.$o($0, $1))"),
  f32_mod: {
    C:  "f32_rewrap((f32)fmod(f32_unbox($0), f32_unbox($1)))",
    JS: "Math.fround($0 % $1)",
  },
  f32_to_u32: {
    C:  "f32_to_u32($0)",
    JS: "($0 >= 1 && $0 < 4294967296 ? Math.floor($0) : 0)",
  },
  f32_bits: {
    C:  "$0",
    JS: "f32_bits($0)",
  },
  f32_show: {
    C:    "f32_show(e, $0)",
    call: true,
    JS:   "f32_show($0)",
  },
  f32_read: {
    C:    "f32_read(e, $0)",
    call: true,
    JS:   "f32_read($0)",
  },
  nat_add: {
    C:  "nat_chk(e, $0 + $1)",
    JS: "nat_chk($0 + $1)",
  },
  nat_sub: {
    C:  "($0 < $1 ? 0 : $0 - $1)",
    JS: "($0 < $1 ? 0n : $0 - $1)",
  },
  nat_mul: {
    C:  "nat_mul(e, $0, $1)",
    JS: "nat_chk($0 * $1)",
  },
  nat_double: {
    C:  "nat_chk(e, $0 + $0)",
    JS: "nat_chk($0 << 1n)",
  },
  nat_cmp: {
    C:  "(($0 > $1) + ($0 >= $1))",
    JS: "cmp_new($0, $1)",
  },
  nat_is_lt: {
    C:  "($0 < $1)",
    JS: "($0 < $1)",
  },
  nat_divmod: {
    C:    ["($1 == 0 ? 0 : $0 / $1)", "($1 == 0 ? $0 : $0 % $1)"],
    call: true,
    JS:   "nat_divmod($0, $1)",
  },
  ...tpl_ops("bool_", "or:|:|| xor:^:!==", "(($0) $o ($1))", "($0 $o $1)"),
  string_append: {
    JS: "($0 + $1)",
  },
  string_length: {
    JS: "BigInt([...$0].length)",
  },
  array_new: {
    call: true,
    JS:   "array_new($0, $1)",
  },
  array_set: {
    call: true,
    JS:   "($0[$1 % $0.length] = $2, $0)",
  },
  array_get: {
    call: true,
    JS:   "{$: \"Tuple\", fst: $0, snd: $0[$1 % $0.length]}",
  },
  array_swap: {
    call: true,
    JS:   "array_rmw($0, $1, () => $2)",
  },
  array_size: {
    call: true,
    JS:   "{$: \"Tuple\", fst: $0, snd: $0.length}",
  },
  array_clone: {
    C:    ["$0", "blk_copy(e, $0)"],
    call: true,
    JS:   "{$: \"Tuple\", fst: $0, snd: $0.slice()}",
  },
  ...Object.fromEntries(Object.entries({
    add: "(o + $2) >>> 0", min: "Math.min(o, $2)", max: "Math.max(o, $2)",
    and: "(o & $2) >>> 0", or: "(o | $2) >>> 0", xor: "(o ^ $2) >>> 0",
    exch: "$2", cmpx: "o === $2 ? $3 : o", fadd: "Math.fround(o + $2)",
  }).map(([k, js]) => ["array_atomic_" + k.replace("cmpx", "cas"), {
    C:    ["$0", "a32_" + k + "(blk_ptr(e.mem, blk_loc(e.mem, $0),"
      + " blk_at($0, $1, 0)), (u32)$2" + (k === "cmpx" ? ", (u32)$3)" : ")")],
    call: true,
    JS:   "array_rmw($0, $1, (o) => " + js + ")",
  }])),
}, null);

// Optimized
// ---------

// Each native constructor owns its builder, field readers and optional test.
const OPTIMIZED: Record<Bend.Name, Native> = Object.setPrototypeOf({
  Nat: {
    Zero: { intr: "0n" },
    Succ: { intr: tpl_nat("n", "nat_chk($0 + 1n)") },
  },
  Bool: {
    False: { intr: "false", cond: "!$0" },
    True: { intr: "true", cond: "$0" },
  },
  U32: {
    U32: { intr: "word_to_u32($0)" },
  },
  F32: {
    F32: { intr: "f32_from_bits(word_to_u32($0))" },
  },
  Char: {
    Chr: {
      intr: ([c]: string[]) => {
        const n = Number(c);
        return /^\d+$/.test(c)
          && (n < 0xd800 || n >= 0xe000 && n <= 0x10ffff)
          ? JSON.stringify(String.fromCodePoint(n))
          : "char_new(" + c + ")";
      },
      elim: ["$0.codePointAt(0)"],
    },
  },
  Array: {
    ALeaf: { intr: "[$0]", elim: ["$0[0]"], cond: "$0.length === 1" },
    ANode: {
      intr: "array_node($0, $1)",
      elim: ["$0.slice(0, $0.length >> 1)", "$0.slice($0.length >> 1)"],
      cond: "$0.length !== 1",
    },
  },
  String: {
    SNil: { intr: "\"\"", cond: "$0 === \"\"" },
    SCon: {
      intr: ([h, t]: string[]) => STRLIT.test(h) && STRLIT.test(t)
        ? JSON.stringify(JSON.parse(h) + JSON.parse(t))
        : "(" + h + " + " + t + ")",
      elim: ["($0.codePointAt(0) > 0xFFFF ? $0.slice(0, 2) : $0[0])",
        "($0.codePointAt(0) > 0xFFFF ? $0.slice(2) : $0.slice(1))"],
      cond: "$0 !== \"\"",
    },
  },
} satisfies Record<Bend.Name, Native>, null);

// Native
// ------

// sin, cos and tan are fast:: (cheap, the same pixels); the rest precise::
const SHIMS = "sqrt exp log log2 log10 sin cos tan pow fmod".split(" ")
  .map((n) => "#define " + n.padEnd(5) + (["sin", "cos", "tan"].includes(n)
    ? " fast::" : " precise::") + n).join("\n")
  + "\n#define atan2 atan2_c99";

const NATIVE = {
  C: String.raw`
#ifdef __METAL_VERSION__
// Metal's atan2 is NaN at the origin; libm answers +-0 or +-pi there
INLINE f32 atan2_c99(f32 y, f32 x) {
  return y == 0.0f && x == x
    ? copysign(signbit(x) ? M_PI_F : 0.0f, y) : atan2(y, x);
}
${SHIMS}
#endif

#define U32_BIN(a, o, b) ((u64)((u32)(a) o (u32)(b)))

// Metal folds a constant dividend within 128 of 2^32 through an f32: divide
// its half, then fix the odd bit.
#define U32_QUO(a, b) \
  ((a) / 2 / (b) * 2 + ((a) - (a) / 2 / (b) * 2 * (b) >= (b)))

INLINE f32 f32_unbox(u64 x) {
  union { u32 u; f32 f; } p = { (u32)x };
  return p.f;
}

INLINE u64 f32_rewrap(f32 x) {
  union { f32 f; u32 u; } p = { x };
  return p.u;
}

INLINE U32 f32_to_u32(U32 a) {
  f32 v = f32_unbox(a);
  return v >= 0.0f && v < 4294967296.0f ? (u32)v : 0;
}

INLINE Nat nat_chk(Env e, Nat n) {
  if (n > NAT_IMM) {
    err_post(e.mem, ERR_NATS);
    return NAT_IMM;
  }
  return n;
}

INLINE Nat nat_mul(Env e, Nat a, Nat b) {
  return nat_chk(e, b != 0 && a > NAT_IMM / b ? NAT_IMM + 1 : a * b);
}

#if DEVICE

#define f32_show(e, x) (err_post(e.mem, ERR_FIDS), 0)
#define f32_read(e, s) (err_post(e.mem, ERR_FIDS), 0)

#else

static Term f32_show(Env e, Term x);
static Term f32_read(Env e, Term s);

#endif
`.slice(1),
  IO: String.raw`
static int f32_text(char* buf, f32 v) {
  int n = 0;
  int p = 0;
  if (v != v) {
    return sprintf(buf, "nan");
  }
  for (; p < 9; p += 1) {
    n = snprintf(buf, 40, "%.*e", p, (double)v);
    if (strtof(buf, NULL) == v) {
      break;
    }
  }
  char* ep = strchr(buf, 'e');
  if (ep == NULL) {
    return n;
  }
  int ex = atoi(ep + 1);
  if (ex >= 21 || ex <= -7) {
    n = (int)(ep - buf) + sprintf(ep, "e%c%d", ex < 0 ? '-' : '+', abs(ex));
  } else if (ex <= p) {
    n = snprintf(buf, 40, "%.*f", p - ex, (double)v);
  } else {
    int s = *buf == '-';
    memmove(buf + s + 1, buf + s + 2, p);
    memset(buf + s + 1 + p, '0', ex - p);
    n = s + 1 + ex;
  }
  return n;
}

static Term f32_show(Env e, Term x) {
  char buf[40];
  return io_str(e, buf, f32_text(buf, f32_unbox(x)));
}

static Term f32_read(Env e, Term s) {
  u64 n = 0;
  char* text = io_cstr(e, s, &n);
  char* end;
  f32 v = strtof(text, &end);
  Term out = n > 0 && (u64)(end - text) == n && strpbrk(text, "xX(") == NULL
    ? io_box(e, CID_SOME, f32_rewrap(v)) : term_pak(CID_NONE, 0);
  free(text);
  return out;
}
`.slice(1),
  JS: String.raw`
function word_to_u32(w) {
  let x = 0;
  for (let i = 0; w.$ === "WCon"; i++) {
    x |= Number(w.head) << i;
    w = w.tail;
  }
  return x >>> 0;
}

function u32_to_word(x) {
  let w = {$: "WNil"};
  for (let i = 31; i >= 0; i--) {
    w = {$: "WCon", head: ((x >>> i) & 1) === 1, tail: w};
  }
  return w;
}

function cmp_new(a, b) {
  return {$: a < b ? "LT"
    : a === b ? "EQ" : "GT"};
}

function nat_divmod(a, b) {
  return b === 0n ? {$: "Tuple", fst: 0n, snd: a}
    : {$: "Tuple", fst: a / b, snd: a % b};
}

function nat_chk(n) {
  if (n > 281474976710655n) {
    throw "bend: ${ERRS[5]}";
  }
  return n;
}

function f32_show(x) {
  if (x !== x) {
    return "nan";
  }
  if (!Number.isFinite(x) || Object.is(x, -0)) {
    return x < 0 ? "-inf"
      : x === 0 ? "-0" : "inf";
  }
  let s = "x";
  for (let p = 1; p <= 9 && Math.fround(Number(s)) !== x; p += 1) {
    s = String(Number(x.toExponential(p - 1)));
  }
  return s;
}

function f32_bits(x) {
  return new Uint32Array(new Float32Array([x]).buffer)[0];
}

function f32_from_bits(u) {
  return new Float32Array(new Uint32Array([u]).buffer)[0];
}

function f32_read(s) {
  const re = /^\s*[+-]?((\d+\.?\d*|\.\d+)(e[+-]?\d+)?|inf(inity)?|nan)$/i;
  const v = Number(s.replace(/inf\w*/i, "Infinity"));
  return re.test(s) ? {$: "Some", value: Math.fround(v)} : {$: "None"};
}

function char_new(code) {
  if (code > 0x10FFFF || (code >= 0xD800 && code <= 0xDFFF)) {
    throw "bend: " + code + " is not a Unicode scalar value";
  }
  return String.fromCodePoint(code);
}
`.slice(1),
};

// Caches
// ------

const PROBES: Probe[] = [];

const DUMMY = probe("~");

const OPENS: Map<Of<"Lam"> | HLet, { ps: Probe[]; b: HTerm }> = new Map();

const USES: Map<HTerm, UMap> = new Map();

type Captures = number | Captures[] | null;
type TermSum = { probes: Captures; jump: boolean; shape: number };
const SUMS = new Map<HTerm, TermSum>();
const SHAPES = new Map<string, number>();
const HINT_INNER = new Map<HTerm, HTerm>();
const BODY_INNER = new Map<HTerm, HTerm>();

const TELES: Map<HTerm, ReturnType<typeof Bend.tele_unbind>> = new Map();

// Header reads
// ============
//
// A unit variant is reused when every header entry its emission read still has
// the content identity it had. The worker records the names it reads from the
// stored header: definitions, constructors, source summaries, call-site counts,
// borrow masks, local names, bang membership and book fields. Reading the key
// list of a collection records the whole collection.

export type HeaderKind = "tld" | "ctr" | "src" | "sites" | "masks" | "local" | "bang" | "field";
export type HeaderReads = { names: [HeaderKind, string][]; listed: HeaderKind[] };
type ReadSet = { names: Map<HeaderKind, Set<string>>; listed: Set<HeaderKind> };
let READS: ReadSet | null = null;

function read_name(kind: HeaderKind, name: string): void {
  if (READS === null) return;
  const names = READS.names.get(kind);
  if (names === undefined) READS.names.set(kind, new Set([name]));
  else names.add(name);
}

function read_list(kind: HeaderKind): void { READS?.listed.add(kind); }

function reads_value(set: ReadSet): HeaderReads {
  return { names: [...set.names].flatMap(([kind, names]) => [...names].sort().map(name => [kind, name] as [HeaderKind, string]))
    .sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0),
    listed: [...set.listed].sort() };
}

class TrackedMap<V> extends Map<Bend.Name, V> {
  constructor(private kind: HeaderKind, entries?: Iterable<[Bend.Name, V]>) { super(entries); }
  override get(key: Bend.Name): V | undefined { read_name(this.kind, key); return super.get(key); }
  override has(key: Bend.Name): boolean { read_name(this.kind, key); return super.has(key); }
  override get size(): number { read_list(this.kind); return super.size; }
  override keys(): IterableIterator<Bend.Name> { read_list(this.kind); return super.keys(); }
  override values(): IterableIterator<V> { read_list(this.kind); return super.values(); }
  override entries(): IterableIterator<[Bend.Name, V]> { read_list(this.kind); return super.entries(); }
  override [Symbol.iterator](): IterableIterator<[Bend.Name, V]> { read_list(this.kind); return super[Symbol.iterator](); }
  override forEach(f: (value: V, key: Bend.Name, map: Map<Bend.Name, V>) => void, self?: unknown): void {
    read_list(this.kind); super.forEach(f, self);
  }
}

class TrackedSet extends Set<Bend.Name> {
  constructor(private kind: HeaderKind, entries?: Iterable<Bend.Name>) { super(entries); }
  override has(key: Bend.Name): boolean { read_name(this.kind, key); return super.has(key); }
  override get size(): number { read_list(this.kind); return super.size; }
  override keys(): IterableIterator<Bend.Name> { read_list(this.kind); return super.keys(); }
  override values(): IterableIterator<Bend.Name> { read_list(this.kind); return super.values(); }
  override entries(): IterableIterator<[Bend.Name, Bend.Name]> { read_list(this.kind); return super.entries(); }
  override [Symbol.iterator](): IterableIterator<Bend.Name> { read_list(this.kind); return super[Symbol.iterator](); }
  override forEach(f: (value: Bend.Name, key: Bend.Name, set: Set<Bend.Name>) => void, self?: unknown): void {
    read_list(this.kind); super.forEach(f, self);
  }
}

function tracked_dictionary<T extends object>(target: T, kind: HeaderKind): T {
  return new Proxy(target, {
    get(object, key, receiver) {
      if (typeof key === "string") read_name(kind, key);
      return Reflect.get(object, key, receiver);
    },
    has(object, key) {
      if (typeof key === "string") read_name(kind, key);
      return Reflect.has(object, key);
    },
    ownKeys(object) { read_list(kind); return Reflect.ownKeys(object); },
    getOwnPropertyDescriptor(object, key) {
      if (typeof key === "string") read_name(kind, key);
      return Reflect.getOwnPropertyDescriptor(object, key);
    },
  });
}

// The decoded header of a worker records every later read of it.
let TRACKED = false;
function track_header(cb: Carb): void {
  TRACKED = true;
  const book = cb.book as Record<string, unknown>;
  for (const [field, kind] of [["tlds", "tld"], ["ctrs", "ctr"]] as const) {
    book[field] = tracked_dictionary(book[field] as object, kind);
  }
  for (const field of ["order", "hols", "open", "tmps"]) {
    let value = book[field];
    Object.defineProperty(book, field, { enumerable: true, configurable: true,
      get: () => { read_name("field", field); return value; }, set: next => { value = next; } });
  }
  cb.sites = new TrackedMap("sites", cb.sites);
  cb.masks = new TrackedMap("masks", cb.masks);
  cb.bangs = new TrackedSet("bang", cb.bangs);
}

const SRCS: Map<Bend.Name, Src> = new TrackedMap("src");
const CLAIM_SRCS = new WeakMap<Bend.TLD, Src>();
const SOURCE_FILES = new WeakMap<Bend.Book, [string, string | null][]>();

export function register_sources(book: Bend.Book, seen: Map<string, string | null>): void {
  SOURCE_FILES.set(book, [...seen].sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
}

// The checked source dependencies used by the CLI verdict. Shared syntax is
// visited once, including annotations and erased arguments.
export function source_refs(book: Bend.Book, k: Bend.Name): Set<Bend.Name> {
  const tld = book.tlds[k];
  if (tld === undefined) return new Set();
  const got = CLAIM_SRCS.get(tld);
  if (got?.claims !== undefined) return got.claims;
  const refs = new Set<Bend.Name>();
  const seen = new Set<object>();
  const stack: [unknown, boolean][] = [[tld.T, true]];
  if (tld.$ === "ADT") for (const c of tld.c) stack.push([c.T, true]);
  else stack.push([tld.e ?? (tld as Def).h, tld.e === undefined]);
  while (stack.length > 0) {
    let [node, higher] = stack.pop()!;
    if (higher && node !== null && typeof node === "object"
      && "$" in node) node = Bend.term_force(node as HTerm);
    if (node === null || typeof node !== "object" || seen.has(node)) continue;
    seen.add(node);
    const term = node as Record<string, any>;
    if (term.$ === "Ref" || term.$ === "ADT") refs.add(term.k);
    for (const key of Object.keys(term)) {
      if (key === "s") continue;
      const child = term[key];
      if (typeof child === "function") {
        if (term.$ === "Let" && key === "f") stack.push([child(term.k.map(() => DUMMY)), true]);
        else if ((term.$ === "Lam" && key === "f")
          || (term.$ === "All" && key === "B")) stack.push([child(DUMMY), true]);
      } else {
        stack.push([child, higher]);
      }
    }
  }
  const src = got ?? { refs: new Set(), deps: new Set(), flat: false };
  src.claims = refs;
  CLAIM_SRCS.set(tld, src);
  return refs;
}

const LOCAL: Map<Bend.Name, string> = new TrackedMap("local");

const FOLDS: Map<HTerm, HTerm | null> = new Map();

const FLATS: Map<Bend.Name, boolean> = new Map();

const SIGS: Map<Bend.Name, Sig> = new Map();

const BRWS: Map<Bend.Name, boolean[]> = new Map();

type SpineHead = { h: HTerm; t: HTerm; tld: TLD | undefined; qs: Dom[];
  def: string | null; need: number };
type SpineChain = { prev: SpineChain | null; app: Of<"App">; live: boolean;
  all: number; count: number; last: Of<"App"> | null };
type SpineInfo = { head: SpineHead; chain: SpineChain | null };
const SPINES: Map<HTerm, SpineInfo> = new Map();

const NODES: Map<Bend.Name, Lay> = new Map();

const LAYS: Map<number, Lay> = new Map();

const LAY_KEY_NODES: Map<string, number> = new Map();
let LAY_KEY_NEXT = 0;

const CYCLES: Map<Bend.Name, boolean> = new Map();

const CONSTS: Map<HTerm, boolean> = new Map();

let LITS = new WeakMap<HTerm, HTerm>();

const CONSTANTS = new WeakSet<HTerm>();

// Name
// ====

function name_own(k: Bend.Name, tld: { T: HTerm }, head: string): string {
  const segs = k.split(".");
  return segs.map((_, i) => segs.slice(i).join(".")).find((own) =>
    new RegExp("^" + head + own.replace(/\./g, "\\.") + "[(:<{\\s]", "m")
      .test(tld.T.s?.src ?? "")) ?? k;
}

function name_clean(k: string): string {
  return (LOCAL.get(k) ?? k).replace(/[^A-Za-z0-9_]/g, "_");
}

function name_local(fl: File, k: Bend.Name): string {
  const base = name_clean(k).replace(/^_+/, "");
  const n = fl.fresh.get(base) ?? 0;
  fl.fresh.set(base, n + 1);
  return "_" + base + "_" + n;
}

// Die
// ===

function die(m: string): never {
  throw new Error(m);
}

// Tpl
// ===

function tpl_ops(pre: string, names: string, C: string, JS: string):
  Record<string, Intr> {
  const out: Record<string, Intr> = {};
  for (const p of names.split(" ")) {
    const [k, o = k, jo = o] = p.split(":");
    out[pre + k] = { C: C.replaceAll("$o", o), JS: JS.replaceAll("$o", jo) };
  }
  return out;
}

function tpl(t: Gen, xs: string[]): string {
  return typeof t !== "string" ? t(xs)
    : t.split(/\$(\d)/).map((p, i) => (i % 2 === 1 ? xs[+p] : p)).join("");
}

function tpl_nat(u: string, f: string): Gen {
  return ([p]) => /^\d/.test(p) ? (BigInt(parseInt(p)) + 1n) + u
    : /^nat_chk\(.* \+ \d+n?\)$/.test(p) ? p.replace(/(\d+)(n?)\)$/, (_, k, n) => `${+k + 1}${n})`)
    : tpl(f, [p]);
}

// Memo
// ====

function memo<K, V>(m: Map<K, V>, k: K, f: () => V): V {
  const got = m.get(k);
  if (got !== undefined) {
    return got;
  }
  const out = f();
  m.set(k, out);
  return out;
}

function weak_memo<K extends object, V>(m: WeakMap<K, V>, k: K, f: () => V): V {
  const got = m.get(k);
  if (got !== undefined) {
    return got;
  }
  const out = f();
  m.set(k, out);
  return out;
}

// Clear term-keyed caches after each definition is emitted.
// TELES retains telescope type terms from definitions and fixed-point passes.
// Reset probe indices with these caches; index 0 retains DUMMY.
function memo_gc(): void {
  [OPENS, USES, FOLDS, SPINES, CONSTS, TELES, SUMS, SHAPES,
    HINT_INNER, BODY_INNER].forEach((m) => m.clear());
  PROBES.length = 1;
  LITS = new WeakMap();
}

// Probe
// =====

function probe(k: Bend.Name): Probe {
  const p = Bend.Var(k, PROBES.length) as Probe;
  PROBES.push(p);
  return p;
}

function probe_of(t: HTerm): Probe {
  return PROBES[(term_force(t) as Probe).i];
}

// Term
// ====

function term_force(t: HTerm): HTerm {
  const s = Bend.term_force(t);
  return s.$ !== "Lit" ? s : weak_memo(LITS, s, () => Bend.term_higher(
    typeof s.v === "number" && s.v > Bend.NAT_LITERAL_MAX
      ? Bend.App(Bend.Ref("U32.to_nat"), Bend.u32_to_term(s.v))
      : Bend.lit_full(s)));
}

function term_strip(t: HTerm): HTerm {
  return term_force(Bend.term_strip(t));
}

function term_open(t: Of<"Lam"> | HLet): { ps: Probe[]; b: HTerm } {
  return memo(OPENS, t, () => {
    const ps = (t.$ === "Lam" ? [t.k] : t.k).map(probe);
    return { ps, b: t.$ === "Lam" ? t.f(ps[0]) : t.f(ps) };
  });
}

// A let opened ahead: its body `b` over `ps` is never rebuilt.
function let_open(ps: Probe[], vs: HTerm[], b: HTerm): HLet {
  const l = Bend.Let(ps.map((p) => p.k), ps.map(() => 0), vs,
    () => die("a pre-opened let")) as HLet;
  OPENS.set(l, { ps, b });
  return l;
}

// A let's live binders: an unused one (an erased one has no use) dies
// with its value.
function let_live(cb: Carb, t: HLet): boolean[] {
  const o = term_open(t);
  const u = term_uses(cb, o.b);
  return t.q.map((_, j) => term_use(u, o.ps[j]) > 0);
}

// A term's application view: the annotated head `h`, the head `t`, its
// TLD, every argument, the live ones, and the call the term is: the direct
// call when the live arguments meet the def's, else, when over-applied or
// on no def (a variable, a lambda, a match), Clo.apply over the outermost
// live application.
function spine_head(cf: Carb, h: HTerm, t: HTerm): SpineHead {
  const tld = t.$ === "Ref" ? def_body(cf, t.k) : undefined;
  const T = tld?.$ === "Def" ? tld.T : ty_ann(h);
  const qs = T === null ? [] : (tld?.$ === "Def"
    ? tele_unbind(cf.book, T) : Bend.tele_unbind(cf.book, T)).doms;
  const def = t.$ === "Ref" && intr_of(cf, t.k) === undefined
    && (done_live(tld) || def_foreign(tld)) ? t.k : null;
  return { h, t, tld, qs, def, need: def === null ? 0 : sig_def(cf, def).lays.length };
}

// Each prefix retains its last application and the preceding prefix. Argument
// arrays belong to the returned view and are released with that view.
function spine_info(cf: Carb, tm: HTerm): SpineInfo {
  const got = SPINES.get(tm);
  if (got !== undefined) return got;
  const path: HTerm[] = [];
  let t = term_force(tm);
  let info: SpineInfo;
  for (;;) {
    const got = SPINES.get(t);
    if (got !== undefined) { info = got; break; }
    if (t.$ !== "Ann" && t.$ !== "App") {
      info = { head: spine_head(cf, t, t), chain: null };
      SPINES.set(t, info);
      break;
    }
    path.push(t);
    t = term_force(t.$ === "App" ? t.f : t.x);
  }
  while (path.length > 0) {
    const t = path.pop()!;
    if (t.$ === "Ann") {
      if (info.chain === null) info = { head: spine_head(cf, t, info.head.t), chain: null };
    } else if (t.$ === "App") {
      const prev = info.chain;
      const all = prev?.all ?? 0;
      const live = all >= info.head.qs.length || quant_live(info.head.qs[all][0]);
      const head = prev === null ? { ...info.head, h: t.f } : info.head;
      info = { head, chain: { prev, app: t, live, all: all + 1,
        count: (prev?.count ?? 0) + Number(live), last: live ? t : prev?.last ?? null } };
    }
    SPINES.set(t, info);
  }
  SPINES.set(tm, info);
  return info;
}

function spine_args(chain: SpineChain | null, live: boolean): HTerm[] {
  const out: HTerm[] = [];
  for (let c = chain; c !== null; c = c.prev) {
    if (!live || c.live) out.push(c.app.x);
  }
  return out.reverse();
}

function term_spine(cf: Carb, tm: HTerm): Spine {
  const { head, chain } = spine_info(cf, tm);
  let all: HTerm[] | undefined, args: HTerm[] | undefined;
  const all_args = () => all ??= spine_args(chain, false);
  const live_args = () => args ??= spine_args(chain, true);
  const count = chain?.count ?? 0;
  const dyn = head.def !== null ? count > head.need : head.t.$ !== "Ref" && count > 0;
  const call = head.def !== null && count === head.need
    ? { k: head.def, get args() { return live_args(); }, get all() { return all_args(); },
        bang: (head.t as Of<"Ref">).b }
    : dyn ? { k: CLO_APPLY, args: [chain!.last!.f, chain!.last!.x],
        all: [chain!.last!.f, chain!.last!.x] } : null;
  return { h: head.h, t: head.t, tld: head.tld,
    get all() { return all_args(); }, get args() { return live_args(); }, call };
}

// Summaries follow application prefixes so adjacent summaries share their
// preceding arguments. The public spine view still presents a flat argument list.
function summary_kids(cf: Carb, t: HTerm): HTerm[] {
  if (t.$ !== "App") return term_kids(cf, t);
  return spine_info(cf, t).chain!.live ? [t.f, t.x] : [t.f];
}

function term_eta(book: Bend.Book, t: HTerm, T: HTerm, n: number): HTerm {
  if (n === 0) {
    return t;
  }
  const all = ty_all(book, T) ?? die("an eta past its type");
  return Bend.Ann(Bend.Lam("x", 0, (y: HTerm) =>
    term_eta(book, Bend.App(t, y), all.B(y), n - 1)), T);
}

function term_kids(cf: Carb, tm: HTerm): HTerm[] {
  const t = term_force(tm);
  switch (t.$) {
    case "Ann": return [t.x];
    case "Lam": return [term_open(t).b];
    case "Let": {
      const on = let_live(cf, t);
      return [...t.v.filter((_, j) => on[j]), term_open(t).b];
    }
    case "App": {
      const m = term_spine(cf, t);
      return [m.h, ...m.args];
    }
    case "Ctr": return term_const(t) ? [] : ctr_flds(cf.book, t.k, t.x);
    case "Mat": return [t.h, t.m];
    case "Rwt": return [t.f];
    default: return [];
  }
}

// Runtime summaries retain shared capture edges and visit each node once.
// The shape omits erased structure; equal arms always have equal shapes and
// arm_eq still verifies the full term before sharing code.
function term_sum(cf: Carb, tm: HTerm): TermSum {
  type Frame = { t: HTerm; kids: HTerm[]; next: number };
  const open = (t: HTerm): Frame => ({ t, kids: summary_kids(cf, t).map(term_force), next: 0 });
  const root = term_force(tm);
  const got = SUMS.get(root);
  if (got !== undefined) return got;
  const stack = [open(root)];
  while (stack.length > 0) {
    const f = stack[stack.length - 1];
    if (f.next < f.kids.length) {
      const child = f.kids[f.next++];
      if (!SUMS.has(child)) stack.push(open(child));
      continue;
    }
    const t = f.t;
    const kids = f.kids.map((k) => SUMS.get(k)!);
    const parts = kids.map((s) => s.probes).filter((s) => s !== null);
    const probes: Captures = t.$ === "Var" ? t.i
      : parts.length === 0 ? null : parts.length === 1 ? parts[0] : parts;
    const ck = call_kind(cf, t);
    const jump = (ck !== null && !flat_call(cf, t)) || kids.some((s) => s.jump);
    const detail = t.$ === "Ref" ? [t.k, t.b === true]
      : t.$ === "Ctr" || t.$ === "Mat" || t.$ === "Hol" || t.$ === "ADT" ? [t.k]
      : t.$ === "Lit" ? [t.v]
      : t.$ === "Lam" ? [t.q?.$ ?? ""]
      : t.$ === "Let" ? [t.q.map((q) => q.$)]
      : t.$ === "All" ? [t.q] : [];
    const key = JSON.stringify([t.$, ...detail, ...kids.map((k) => k.shape)]);
    const shape = SHAPES.get(key) ?? SHAPES.size;
    SHAPES.set(key, shape);
    SUMS.set(t, { probes, jump, shape });
    stack.pop();
  }
  return SUMS.get(root)!;
}

function arm_inner(h: HTerm, matches: boolean): HTerm {
  const memo = matches ? BODY_INNER : HINT_INNER;
  const path: HTerm[] = [];
  let t = term_force(h);
  for (;;) {
    const got = memo.get(t);
    if (got !== undefined) { t = got; break; }
    if (t.$ === "Ann") { path.push(t); t = term_force(t.x); }
    else if (t.$ === "Lam") { path.push(t); t = term_force(term_open(t).b); }
    else if (matches && t.$ === "Mat") { path.push(t); t = term_force(t.m); }
    else break;
  }
  for (const p of path) memo.set(p, t);
  return t;
}

// Does `p` hold at a node of `t`? Each node once, told whether it sits in
// tail position (under annotations, binders, arms and let bodies).
function term_any(cf: Carb, t: HTerm, p: (s: HTerm, tail: boolean) => boolean,
  tail = true, seen: Set<HTerm> = new Set()): boolean {
  // An explicit stack preserves the short-circuiting walk without
  // JavaScript call-stack growth on deep terms.
  const stack: [HTerm, boolean][] = [[t, tail]];
  for (let top = stack.pop(); top !== undefined; top = stack.pop()) {
    const [u, tl] = top;
    const s = term_force(u);
    if (seen.has(s)) {
      continue;
    }
    seen.add(s);
    const kids = term_kids(cf, s);
    if (p(s, tl)) {
      return true;
    }
    for (let i = kids.length - 1; i >= 0; i -= 1) {
      stack.push([kids[i], tl && (s.$ === "Let"
        ? i === kids.length - 1 : "Ann Lam Mat Rwt".includes(s.$))]);
    }
  }
  return false;
}

// The nodes of a term, its shared parts once. The fold's fuel is the size
// of what an unfold adds, not a count of unfolds: a wide body and a narrow
// one do not cost the same, and a loop whose bound is a literal folds every
// turn, so counting unfolds alone unrolls the whole loop into its caller.
function term_nodes(cf: Carb, t: HTerm): number {
  let n = 0;
  term_any(cf, t, () => (n += 1) < 0);
  return n;
}

function term_const(t: HTerm): boolean {
  const root = term_strip(t);
  if (root.$ !== "Ctr") return false;
  if (CONSTANTS.has(root)) return true;
  const got = CONSTS.get(root);
  if (got !== undefined) return got;
  const stack: { term: Of<"Ctr">; next: number }[] = [];
  let tm: HTerm = root;
  walk: for (;;) {
    const s = term_strip(tm);
    let value: boolean;
    if (s.$ !== "Ctr") {
      value = false;
    } else if (CONSTANTS.has(s)) {
      value = true;
    } else {
      const got = CONSTS.get(s);
      if (got !== undefined) {
        value = got;
      } else {
        stack.push({ term: s, next: 0 });
        value = true;
      }
    }
    while (stack.length > 0) {
      const frame = stack[stack.length - 1];
      if (value && frame.next < frame.term.x.length) {
        tm = frame.term.x[frame.next++];
        continue walk;
      }
      stack.pop();
      if (value) CONSTANTS.add(frame.term);
      // Each completed constructor is inserted after its visited children.
      CONSTS.set(frame.term, value);
    }
    return value;
  }
}

function use_get(u: UMap, i: number): number {
  while (u !== null) {
    if (i === u.i) return u.n;
    u = i < u.i ? u.l : u.r;
  }
  return 0;
}

function use_node(i: number, n: number, l: UMap, r: UMap): UNode {
  return { i, n, l, r, h: 1 + Math.max(l?.h ?? 0, r?.h ?? 0),
    size: 1 + (l?.size ?? 0) + (r?.size ?? 0) };
}

function use_balance(i: number, n: number, l: UMap, r: UMap): UNode {
  if ((l?.h ?? 0) > (r?.h ?? 0) + 1) {
    const a = l!;
    if ((a.l?.h ?? 0) >= (a.r?.h ?? 0)) {
      return use_node(a.i, a.n, a.l, use_node(i, n, a.r, r));
    }
    const b = a.r!;
    return use_node(b.i, b.n, use_node(a.i, a.n, a.l, b.l),
      use_node(i, n, b.r, r));
  }
  if ((r?.h ?? 0) > (l?.h ?? 0) + 1) {
    const a = r!;
    if ((a.r?.h ?? 0) >= (a.l?.h ?? 0)) {
      return use_node(a.i, a.n, use_node(i, n, l, a.l), a.r);
    }
    const b = a.l!;
    return use_node(b.i, b.n, use_node(i, n, l, b.l),
      use_node(a.i, a.n, b.r, a.r));
  }
  return use_node(i, n, l, r);
}

function use_put(u: UMap, i: number, n: number,
  f: (x: number, y: number) => number): UNode {
  if (u === null) return use_node(i, n, null, null);
  if (i === u.i) {
    const value = f(u.n, n);
    return value === u.n ? u : { ...u, n: value };
  }
  if (i < u.i) {
    const l = use_put(u.l, i, n, f);
    return l === u.l ? u : use_balance(u.i, u.n, l, u.r);
  }
  const r = use_put(u.r, i, n, f);
  return r === u.r ? u : use_balance(u.i, u.n, u.l, r);
}

// Merge the smaller map into the larger map. Insertions copy the search path
// and share every unchanged branch. Counts retain the caller's fold order.
function use_union(a: UMap, b: UMap,
  f: (x: number, y: number) => number): UMap {
  if (a === null) return b;
  if (b === null) return a;
  const swap = a.size < b.size;
  let out = swap ? b : a;
  const fold = swap ? (x: number, y: number) => f(y, x) : f;
  const stack = [swap ? a : b];
  while (stack.length > 0) {
    const node = stack.pop()!;
    out = use_put(out, node.i, node.n, fold);
    if (node.r !== null) stack.push(node.r);
    if (node.l !== null) stack.push(node.l);
  }
  return out;
}

function term_use(u: UMap, p: Probe): number {
  return use_get(u, p.i);
}

function use_hold(tm: HTerm, out: UMap): void {
  USES.set(tm, out);
}

// The unit owns its use maps until memo_gc releases its temporary terms.
function term_uses(cb: Carb, tm: HTerm): UMap {
  const got = USES.get(tm);
  if (got !== undefined) return got;
  type Frame = { tm: HTerm; kids: HTerm[]; next: number; out: UMap;
    max: boolean; let: { term: HLet; ps: Probe[]; body: HTerm } | null };
  const stack: Frame[] = [];
  let current = tm;
  let out: UMap;
  walk: for (;;) {
    const got = USES.get(current);
    if (got !== undefined) {
      out = got;
    } else {
      const t = term_force(current);
      if (t.$ === "Var") {
        const p = probe_of(t);
        out = p === DUMMY ? USE0 : use_node(p.i, 1, null, null);
        use_hold(current, out);
      } else if (t.$ === "Let") {
        // The body determines the live values before their uses are folded.
        const o = term_open(t);
        stack.push({ tm: current, kids: [], next: 0, out: USE0, max: false,
          let: { term: t, ps: o.ps, body: o.b } });
        current = o.b;
        continue;
      } else {
        const kids = t.$ === "Mat" ? [t.h, t.m] : summary_kids(cb, t);
        if (kids.length === 0) {
          out = USE0;
          use_hold(current, out);
        } else {
          stack.push({ tm: current, kids, next: 1, out: USE0,
            max: t.$ === "Mat", let: null });
          current = kids[0];
          continue;
        }
      }
    }
    while (stack.length > 0) {
      const frame = stack[stack.length - 1];
      if (frame.let !== null) {
        const { term, ps, body } = frame.let;
        const on = term.q.map((_, j) => term_use(out, ps[j]) > 0);
        frame.kids = [...term.v.filter((_, j) => on[j]), body];
        frame.let = null;
      } else {
        frame.out = use_union(frame.out, out,
          frame.max ? Math.max : (a, b) => a + b);
      }
      if (frame.next < frame.kids.length) {
        current = frame.kids[frame.next++];
        continue walk;
      }
      stack.pop();
      out = frame.out;
      use_hold(frame.tm, out);
    }
    return out;
  }
}

function rest_use(cb: Carb, rest: HTerm[], p: Probe): number {
  return rest.reduce((n, r) => n + term_use(term_uses(cb, r), p), 0);
}

// Live
// ====

function live_dom([q]: Dom): boolean {
  return quant_live(q);
}

// Intr
// ====

function intr_of(c: Carb, k: Bend.Name, js = false): Intr | undefined {
  const tld = c.book.tlds[k];
  const it = tld?.$ === "Def" && tld.i === undefined && (tld.b || tld.v === null)
    ? OPERATIONS[eff_name(k)] : undefined;
  return it !== undefined && (js || it.C !== undefined || it.call === true)
    ? it : undefined;
}

// Call
// ====

function call_kind(c: Carb, t: HTerm): Call | null {
  return term_spine(c, t).call;
}

// A partial application of a def is its eta-expansion: a closure.
function call_eta(cb: Carb, t: HTerm): HTerm | null {
  const m = term_spine(cb, t);
  const pre = m.tld;
  if (m.t.$ !== "Ref" || pre?.$ !== "Def") {
    return null;
  }
  const sig = sig_def(cb, m.t.k);
  if (m.args.length >= sig.live.length) {
    return null;
  }
  return term_eta(cb.book, t, Bend.tele_fill(cb.book, pre.T, m.all,
    Bend.ctx_nil()), pre.n - m.all.length);
}

// Tele
// ====

function tele_unbind(book: Bend.Book,
  T: HTerm): ReturnType<typeof Bend.tele_unbind> {
  return memo(TELES, T, () => Bend.tele_unbind(book, T));
}

// Ty
// ==

function ty_ann(t: HTerm): HTerm | null {
  const v = term_force(t);
  return v.$ === "Ann" ? v.T : null;
}

function ty_wnf(book: Bend.Book, ty: HTerm | null): HTerm | null {
  return ty && Bend.term_wnf(book, ty);
}

function ty_all(book: Bend.Book, ty: HTerm | null): HAll | null {
  return ty && Bend.tele_open(book, ty);
}

function ty_peel(tm: HTerm,
  ty: HTerm | null): [HTerm, HTerm | null] {
  let x = term_force(tm);
  while (x.$ === "Ann" || x.$ === "Rwt") {
    ty = x.$ === "Ann" ? x.T : ty;
    x = term_force(x.$ === "Ann" ? x.x : x.f);
  }
  return [x, ty];
}

function ty_adt(book: Bend.Book, A: HTerm | null): HAdt | null {
  const t = ty_wnf(book, A);
  return t?.$ === "ADT" ? t : null;
}

// A type may hold a closure: a function, a variable or a stuck type, or a
// datatype whose live fields may (walked once per datatype); a word type,
// a quantity (List<&2, U32>) or a kind holds none.
function ty_clo(book: Bend.Book, A: HTerm | null,
  seen = new Set<Bend.Name>()): boolean {
  const t = ty_wnf(book, A);
  switch (t?.$) {
    case "ADT": {
      const tld = book.tlds[t.k];
      return WORDS[t.k] === undefined && (t.x.some((x) =>
        ty_clo(book, x, seen)) || (tld?.$ === "ADT" && !seen.has(t.k)
        && seen.add(t.k) && tld.c.some((c) =>
        ctr_doms(book, c, t.x).some((f) => ty_clo(book, f, seen)))));
    }
    case "Typ": case "Qua": case "Min": case "Eql": return false;
    default: return true;
  }
}

// Lay
// ===

// An Array is a block, an IO.OP holds the foreign requests beyond its
// constructors, a recursive datatype is a node, and a field re-entering
// the datatype under layout (a family hid the cycle) is one: boxes.
// ADTs with more constructors than this keep their box: unboxing one would
// enumerate every constructor (val_unbox). Matches on the box compare only
// the constructors they name.
const BOX_CTORS = 256;

// Memoized on the type's key.
function lay_cached(book: Bend.Book, A: HTerm | null):
  { lay: Lay } | { key: number, t: Bend.ADT } | null {
  const t = ty_adt(book, A);
  if (t === null) {
    return { lay: BOX };
  }
  const word = WORDS[t.k];
  if (word !== undefined) {
    return { lay: word };
  }
  const key = lay_key(t);
  const memoized = LAYS.get(key);
  if (memoized !== undefined) {
    return { lay: memoized };
  }
  const tld = book.tlds[t.k];
  if (t.k === "Array" || t.k === "IO.OP" || tld?.$ !== "ADT"
    || lay_cyclic(book, t.k)) {
    return { lay: BOX };
  }
  if (tld.c.length > BOX_CTORS) {
    return { lay: BOX };
  }
  return { key, t };
}

function lay_of(book: Bend.Book, A: HTerm | null): Lay {
  const root = lay_cached(book, A);
  if (root === null || "lay" in root) {
    return root === null ? BOX : root.lay;
  }
  // An explicit stack keeps deep datatype nesting off the JavaScript call
  // stack: the recursive form recursed one frame per nested constructor
  // domain, which overflowed at pass entry on the combined book. A key
  // already on the stack is a cycle and reads the BOX placeholder, exactly
  // as the memoized recursion did.
  type Frame = {
    key: number, arms: Bend.Name[][], fields: HTerm[][],
    lays: Lay[][], arm: number, field: number,
  };
  const begin = (key: number, t: Bend.ADT): Frame => {
    const tld = book.tlds[t.k] as Bend.ADT;
    LAYS.set(key, BOX);
    return {
      key, arms: tld.c.map((c) => [c.k]),
      fields: tld.c.map((c) => ctr_doms(book, c, t.x)),
      lays: tld.c.map(() => []), arm: 0, field: 0,
    };
  };
  const stack: Frame[] = [begin(root.key, root.t)];
  const active = new Set<number>([root.key]);
  let result: Lay = BOX;
  while (stack.length > 0) {
    const frame = stack[stack.length - 1];
    if (frame.arm >= frame.fields.length) {
      result = lay_pack(frame.arms.map(([k], i) =>
        [k, lay_wide(frame.lays[i])] as [Bend.Name, Lay[]]));
      LAYS.set(frame.key, result);
      active.delete(frame.key);
      stack.pop();
      if (stack.length > 0) {
        const parent = stack[stack.length - 1];
        parent.lays[parent.arm].push(result);
        parent.field += 1;
      }
      continue;
    }
    if (frame.field >= frame.fields[frame.arm].length) {
      frame.arm += 1;
      frame.field = 0;
      continue;
    }
    const child = lay_cached(book, frame.fields[frame.arm][frame.field]);
    if (child === null || "lay" in child) {
      frame.lays[frame.arm].push(child === null ? BOX : child.lay);
      frame.field += 1;
      continue;
    }
    if (active.has(child.key)) {
      frame.lays[frame.arm].push(BOX);
      frame.field += 1;
      continue;
    }
    active.add(child.key);
    stack.push(begin(child.key, child.t));
  }
  return result;
}

const LAY_KEY_OMIT = Symbol();

// Intern the lowered JSON structure bottom-up. Child ids keep the descriptor
// size proportional to the distinct structure and preserve exact key equality.
function lay_key(term: HTerm, strip_ann = false,
  nodes = LAY_KEY_NODES): number {
  const lowered = Bend.term_lower_shared(term);
  const seen = new WeakMap<object, number>();
  const encode = (value: unknown, inArray: boolean): unknown => {
    if (value === null) {
      return ["null"];
    }
    if (value === undefined || typeof value === "function" || typeof value === "symbol") {
      return inArray ? ["null"] : LAY_KEY_OMIT;
    }
    if (typeof value === "string") {
      return ["string", value];
    }
    if (typeof value === "number") {
      return Number.isFinite(value) ? ["number", JSON.stringify(value)] : ["null"];
    }
    if (typeof value === "boolean") {
      return ["boolean", value];
    }
    if (typeof value === "bigint") {
      throw new TypeError("Do not know how to serialize a BigInt");
    }
    const id = seen.get(value);
    if (id === undefined) {
      throw new Error("Layout key child was not interned");
    }
    return ["ref", id];
  };
  const children = (value: object): object[] => {
    const out: object[] = [];
    const add = (child: unknown): void => {
      if (typeof child === "object" && child !== null) {
        out.push(child);
      }
    };
    if (strip_ann && (value as Bend.LTerm).$ === "Ann") {
      add((value as Extract<Bend.LTerm, { $: "Ann" }>).x);
    } else if (Array.isArray(value)) {
      for (let i = 0; i < value.length; i++) {
        add(value[i]);
      }
    } else {
      for (const key of Object.keys(value)) {
        if (key !== "s") {
          add((value as Record<string, unknown>)[key]);
        }
      }
    }
    return out;
  };
  const descriptor = (value: object): unknown[] => {
    if (Array.isArray(value)) {
      return ["array", Array.from({ length: value.length }, (_, i) => {
        const item = encode(value[i], true);
        return item === LAY_KEY_OMIT ? ["null"] : item;
      })];
    }
    const fields: unknown[][] = [];
    for (const key of Object.keys(value)) {
      if (key === "s") {
        continue;
      }
      const item = encode((value as Record<string, unknown>)[key], false);
      if (item !== LAY_KEY_OMIT) {
        fields.push([key, item]);
      }
    }
    return ["object", fields];
  };
  type Frame = { value: object; children: object[]; next: number };
  const active = new WeakSet<object>();
  const stack: Frame[] = [{ value: lowered, children: children(lowered), next: 0 }];
  active.add(lowered);
  while (stack.length > 0) {
    const frame = stack[stack.length - 1];
    if (frame.next < frame.children.length) {
      const child = frame.children[frame.next++];
      if (seen.has(child)) {
        continue;
      }
      if (active.has(child)) {
        throw new TypeError("Converting circular structure to JSON");
      }
      active.add(child);
      stack.push({ value: child, children: children(child), next: 0 });
      continue;
    }
    if (strip_ann && (frame.value as Bend.LTerm).$ === "Ann") {
      seen.set(frame.value, seen.get((frame.value as Extract<Bend.LTerm, { $: "Ann" }>).x)!);
      active.delete(frame.value);
      stack.pop();
      continue;
    }
    const signature = JSON.stringify(descriptor(frame.value));
    if (signature === undefined) {
      throw new TypeError("Unable to encode a layout key");
    }
    let id = nodes.get(signature);
    if (id === undefined) {
      id = nodes === LAY_KEY_NODES ? LAY_KEY_NEXT++ : nodes.size;
      nodes.set(signature, id);
    }
    seen.set(frame.value, id);
    active.delete(frame.value);
    stack.pop();
  }
  const id = seen.get(lowered);
  if (id === undefined) {
    throw new Error("Layout key root was not interned");
  }
  return id;
}

// An Array's cell is its element datatype's open layout (the type its
// constructors return): one representation, so every caller agrees.
function lay_el(book: Bend.Book, A: HTerm | null): Lay {
  const t = ty_adt(book, A) ?? die("an open Array element type");
  const tld = book.tlds[t.k];
  return lay_of(book, tld?.$ === "ADT" && tld.c[0]
    ? tele_unbind(book, tld.c[0].T).ret : A);
}

// Layouts past WIDE words together travel with the wide ones boxed.
function lay_wide(lays: Lay[]): Lay[] {
  return lays.flatMap((l) => l.ks).length > WIDE
    ? lays.map((l) => l.ks.length > 1 ? BOX : l) : lays;
}

// Fields start after the tag; the packer owns their final offsets.
function lay_pack(arms: [Bend.Name, Lay[]][]): Lay {
  const tag = arms.length > 1 ? 1 : 0;
  const ks: Kind[] = tag === 1 ? ["w32"] : [];
  return { ks, arms: arms.map(([k, lays]) => {
    let at = tag;
    const fs = lays.map((lay) => {
      const f = { at, lay };
      for (const k of lay.ks) {
        const old = ks[at] ?? "w32";
        ks[at++] = old === "box" || k === "box" ? "box"
          : old === "w64" || k === "w64" ? "w64" : "w32";
      }
      return f;
    });
    return { k, fs };
  }) };
}

function lay_cyclic(book: Bend.Book, k: Bend.Name): boolean {
  return memo(CYCLES, k, () => {
    // Reachability over datatype domains with an explicit stack: k is
    // cyclic when a constructor domain of k, or of a datatype reachable
    // from one, names k again. The recursive form walked the same graph
    // on the JavaScript call stack.
    const expandable = (d: Bend.Name): boolean => {
      const tld = book.tlds[d];
      return tld?.$ === "ADT" && WORDS[d] === undefined && d !== "Array";
    };
    if (!expandable(k)) {
      return false;
    }
    const seen = new Set<Bend.Name>([k]);
    const pending: Bend.Name[] = [k];
    while (pending.length > 0) {
      const d = pending.pop() as Bend.Name;
      const tld = book.tlds[d] as Bend.ADT;
      for (const c of tld.c) {
        const terms: HTerm[] = [...ctr_doms(book, c)];
        while (terms.length > 0) {
          const a = ty_adt(book, terms.pop() as HTerm);
          if (a === null) {
            continue;
          }
          if (a.k === k) {
            return true;
          }
          for (const x of a.x) {
            terms.push(x);
          }
          if (expandable(a.k) && !seen.has(a.k)) {
            seen.add(a.k);
            pending.push(a.k);
          }
        }
      }
    }
    return false;
  });
}

function lay_node(book: Bend.Book, k: Bend.Name): Lay {
  return memo(NODES, k, () => {
    const ctr = book.ctrs[k];
    const As = ctr ? ctr_doms(book, ctr) : [];
    return lay_pack([[k, lay_wide(As.map((A) => lay_of(book, A)))]]);
  });
}

function lay_eq(a: Lay, b: Lay): boolean {
  return a === b || JSON.stringify(a) === JSON.stringify(b);
}

function lay_c(k: Kind): string {
  return k === "w32" ? "u32" : "Term";
}

function lay_box(lay: Lay): boolean {
  return lay.arms === null && lay.ks[0] === "box";
}

function lay_arm(lay: Lay, k: Bend.Name): Arm {
  return lay.arms!.find((a) => a.k === k)
    ?? die(`a constructor outside its layout: ${k}`);
}

function lay_arr(lay: Lay): { arr: boolean; lgs: number } {
  return { arr: lay.ks.some((k) => k !== "w32"),
    lgs: cls_fit(Math.max(1, lay.ks.length)) };
}

// Ctr
// ===

function ctr_adt(fl: File, x: Of<"Ctr">,
  ty: HTerm | null): [HAdt, number | null] {
  const ctr = fl.book.ctrs[x.k];
  const adt = adt_of(fl.book, ty ?? (ctr ? tele_unbind(fl.book, ctr.T).ret
    : null));
  if (ty === null && adt.x.length > 0) {
    die("a constructor outside a datatype");
  }
  return [adt, WORDS[adt.k] === W32 ? Bend.u32_from_term(x, adt.k) : null];
}

// A constructor's fields: the last n domains of its type, over the
// datatype's arguments `xs` when given.
function ctr_tail(book: Bend.Book, ctr: Bend.Ctr, xs?: HTerm[]): Dom[] {
  const doms = (xs === undefined ? tele_unbind(book, ctr.T)
    : Bend.tele_unbind(book, Bend.tele_fill(book, ctr.T, xs, Bend.ctx_nil()))).doms;
  return doms.slice(doms.length - ctr.n);
}

function ctr_doms(book: Bend.Book, ctr: Bend.Ctr, xs?: HTerm[]): HTerm[] {
  return ctr_tail(book, ctr, xs).filter(live_dom).map(([, , A]) => A);
}

function ctr_flds(book: Bend.Book, k: Bend.Name,
  xs: HTerm[]): HTerm[] {
  const ctr = book.ctrs[k];
  const qs = ctr && ctr_tail(book, ctr).map(([q]) => q);
  return xs.filter((_, j) => qs?.[j] === undefined || quant_live(qs[j]));
}

function ctr_build(fl: File, k: Bend.Name, exprs: string[],
  stat = false): string {
  const cid = cid_mac(k);
  const node = lay_node(fl.book, k);
  if (!fl.facts_only) fl.seg.cids.set(k, node.ks.length);
  if (exprs.length === 0 || (node.ks.length === 1 && node.ks[0] === "w32")) {
    return `term_pak(${cid}, ${exprs[0] ?? 0})`;
  }
  if (stat) {
    fl.stat.add(k);
    if (fl.unit !== "") {
      const name = content_name("SI", JSON.stringify(exprs));
      if (!fl.facts_only && !fl.statics.has(name)) {
        fl.statics.set(name, exprs);
      }
      return `term_ctr(${cid}, STAT_OFF + ${name})`;
    }
    const at = memo(fl.lits, exprs.join(", "), () =>
      fl.img.push(...exprs) - exprs.length);
    return `term_ctr(${cid}, STAT_OFF + ${fl.unit === "" ? at : fl.unit + "STAT_BASE + " + at})`;
  }
  const alloc = `heap_alloc(e, cls_fit(${exprs.length}))`;
  const at = fl.spares.findIndex((s) =>
    cls_fit(s.words) === cls_fit(exprs.length));
  const s = at < 0 ? null : fl.spares.splice(at, 1)[0];
  const got = s === null ? alloc
    : s.z ? `${s.name} >= HEAP_OFF ? ${s.name} : ${alloc}` : s.name;
  return `term_ctr(${cid}, ${node_fill(fl, "nd", got, exprs,
    fl.hot.has(k))})`;
}

// Mat
// ===

function adt_of(book: Bend.Book, A: HTerm | null): HAdt {
  const adt = ty_adt(book, A) ?? die("a constructor's or a match's datatype");
  adt.k === "Array" && lay_el(book, adt.x[0]);
  return adt;
}

function mat_head(t: HTerm): boolean {
  return t.$ === "Mat" || t.$ === "Efq";
}

// A function value: a match, or a lambda over a live binder.
function fun_live(book: Bend.Book, x: HTerm, ty: HTerm | null): boolean {
  return mat_head(x) || (x.$ === "Lam"
    && quant_live((ty_all(book, ty) ?? die("an untyped binder")).q));
}

function mat_arms(t: HTerm): { arms: [Bend.Name, HTerm][]; end: HTerm } {
  const arms: [Bend.Name, HTerm][] = [];
  let cur = t;
  for (let m = term_strip(cur); m.$ === "Mat"; m = term_strip(cur)) {
    arms.push([m.k, m.h]);
    cur = m.m;
  }
  return { arms, end: cur };
}

// Quant
// =====

function quant_live(q: Bend.Quant): boolean {
  return q.$ !== "None";
}

// Def
// ===

// A def's signature: its live parameters, the layouts a call passes (a
// foreign def takes boxes and a continuation, Clo.apply a closure and
// its argument) and its return layout (a box for those two).
function sig_def(cb: Carb, k: Bend.Name): Sig {
  return memo(SIGS, k, () => {
    const tld = def_body(cb, k);
    if (tld?.$ !== "Def") {
      return { live: [], lays: [BOX, BOX], ret: BOX };
    }
    const doms = tele_unbind(cb.book, tld.T).doms;
    const live = doms.slice(0, tld.n).filter(live_dom);
    const lays = live.map(([, , A]) => lay_of(cb.book, A));
    if (def_foreign(tld)) {
      return { live, lays: [...lays.map(() => BOX), BOX], ret: BOX };
    }
    const ret = lay_of(cb.book, Bend.tele_fill(cb.book, tld.T,
      Array(tld.n).fill(DUMMY), Bend.ctx_nil()));
    return { live, lays: lay_wide(lays), ret: ret.ks.length === 0 ? BOX : ret };
  });
}

// A def's borrowed parameters (a box, not an Array, not owned), fixed a pass.
function brw_mask(cb: Carb, k: Bend.Name): boolean[] {
  const { live, lays } = sig_def(cb, k);
  return lays.map((l, i) => done_live(def_body(cb, k)) && l.ks.includes("box")
    && ty_adt(cb.book, live[i][2])?.k !== "Array");
}

function brw_of(cb: Carb, k: Bend.Name): boolean[] {
  const mask = cb.masks?.get(k) ?? brw_mask(cb, k);
  const bs = mask.map((b, i) => b && !cb.own.has(k + "~" + i));
  BRWS.set(k, bs);
  return bs;
}

function def_raise(book: Bend.Book, t: HTerm, left: number): number {
  const s = term_strip(t);
  if (s.$ === "Lam") {
    const b = term_open(s).b;
    return left > 0 ? def_raise(book, b, left - 1) : 1 + def_raise(book, b, 0);
  }
  if (s.$ === "Mat") {
    const ctr = book.ctrs[s.k];
    const d = ctr?.n ?? 0;
    return Math.min(def_raise(book, s.h, left - 1 + d),
      def_raise(book, s.m, left));
  }
  return s.$ === "Efq" ? 99 : 0;
}

function def_foreign(tld: Bend.TLD | undefined):
  tld is Bend.Def & { i: string[] } {
  return tld?.$ === "Def" && tld.i !== undefined;
}


// Eff
// ===

function eff_name(k: Bend.Name): string {
  return (LOCAL.get(k) ?? k).toLowerCase().replace(/[./]/g, "_");
}

function eff_src(path: string, seen: Set<string>): string {
  path = fs.realpathSync(path);
  if (seen.has(path)) {
    return "";
  }
  seen.add(path);
  const data = fs.readFileSync(path);
  diagnostic("foreign.read", { path, sha256: createHash("sha256").update(data).digest("hex"), bytes: data.length });
  return data.toString("utf8");
}

// Io
// ==

export function io_base(book: Bend.Book, t: HTerm): HTerm[] | null {
  const io = book.tlds["IO"];
  if (io?.$ !== "Def" || io.b !== true) {
    return null;
  }
  const tlds = { ...book.tlds, IO: { ...io, v: null } };
  const [h, xs] = Bend.term_unapply(Bend.term_wnf({ ...book, tlds }, t));
  return h.$ === "Ref" && h.k === "IO" ? xs : null;
}

export function io_type(book: Bend.Book): HTerm | null {
  const main = book.tlds["main"];
  const xs = main?.$ === "Def" ? io_base(book, main.T) : null;
  if (xs !== null && def_foreign(main as Bend.Def)) {
    die("main must be a filled def: a foreign main cannot anchor IO");
  }
  return xs?.length === 1 ? xs[0] : null;
}

// A pure main's value prints through a descriptor of its type, one node
// per (type, boxed?) pair in cells: a word (0 U32, 1 F32, 2 Nat), 3 a
// Char (boxed?), 4 a String, 5 an Eql, 6 an Array (element node, lgs), 7
// a Data (boxed?, arms, then per arm its name, cid, field count and
// (word offset, node) per field: offsets in the node for a boxed value,
// inline for a flat one). A cell that is a name is the constructor's cid
// on the C lane. Null for an IO main; a type the printer cannot walk (a
// function, a Type, an erased or dependent field) refuses the build.
function show_main(book: Bend.Book): Show | null {
  const main = book.tlds["main"];
  if (main?.$ !== "Def" || (main.v === null && main.i === undefined)
    || book.tlds["IO"] === undefined) {
    die(book.tlds["IO"] === undefined ? "a build needs import Base"
      : "no main to run");
  }
  if (io_type(book) !== null) {
    return null;
  }
  const show: Show = { cells: [], names: [] };
  const ids = new Map<string, number>();
  const refuse = (): never => die("main's type " + Bend.term_show(
    Bend.term_lower(main.T)) + " cannot be printed (a function, a Type, an"
    + " erased or dependent field)");
  const node = (T: HTerm, lay: Lay): number => {
    const t = ty_wnf(book, T) as HTerm;
    const box = lay_box(lay);
    const key = String(box) + Bend.term_key(Bend.term_lower(t));
    const got = ids.get(key);
    if (got !== undefined) {
      return got;
    }
    if (t.$ === "Eql") {
      const id = show.cells.push(5) - 1;
      ids.set(key, id);
      return id;
    }
    const adt = ty_adt(book, t);
    const tld = adt === null ? undefined : book.tlds[adt.k];
    if (adt === null || adt.k === "IO.OP" || tld?.$ !== "ADT") {
      return refuse();
    }
    const kind = "U32 F32 Nat Char String . Array".split(" ").indexOf(adt.k)
      & 7;
    const id = show.cells.push(kind) - 1;
    ids.set(key, id);
    const refs: [number, HTerm, Lay][] = [];
    if (kind === 3) {
      show.cells.push(Number(box));
    } else if (kind === 6) {
      const el = lay_el(book, adt.x[0]);
      refs.push([show.cells.push(0, lay_arr(el).lgs) - 2, adt.x[0], el]);
    } else if (kind === 7) {
      show.cells.push(Number(box), tld.c.length);
      for (const [j, c] of tld.c.entries()) {
        const fs = box ? lay_node(book, c.k).arms![0].fs : lay.arms![j].fs;
        const doms = ctr_tail(book, c, adt!.x);
        show.cells.push(show.names.push(c.k) - 1, c.k, doms.length);
        for (const [f, d] of doms.entries()) {
          if (!live_dom(d)) {
            refuse();
          }
          refs.push([show.cells.push(fs[f].at, 0) - 1, d[2], fs[f].lay]);
        }
      }
    }
    for (const [at, T2, l] of refs) {
      show.cells[at] = node(T2, l);
    }
    return id;
  };
  const lay = lay_of(book, main.T);
  node(main.T, lay.ks.length === 0 ? BOX : lay);
  return show;
}

export function io_run(book: Bend.Book, args: string[] = []): number {
  const src = js_lib(book, ["main"], null) + "\n" + RUNTIME_MAIN
    + "\ncli_args = " + JSON.stringify(args) + ";\nreturn io_run("
    + js_sat("main") + ");";
  return new Function("require", src)(import.meta.require) as number;
}

// Anf
// ===
// A statement in normal form: a fork, a cut, a let of a value, or a tail.

function anf(cb: Carb, t: HTerm, ty: HTerm | null = null): HTerm {
  const binds: [Probe, HTerm][] = [];
  const cut = (r: HTerm, T: HTerm | null): HTerm => {
    if (call_kind(cb, r) === null || flat_call(cb, r)) {
      return r;
    }
    const p = probe("h");
    binds.push([p, Bend.Ann(r, T ?? die("an untyped cut"))]);
    return Bend.Ann(p, T as HTerm);
  };
  const go = (u0: HTerm, top: boolean, T: HTerm | null): HTerm => {
    let u = u0;
    for (;;) {
      const s = term_force(u);
      if (term_const(s)) {
        return s;
      }
      switch (s.$) {
        case "Ann": {
          const x = go(s.x, top, s.T);
          return x === s.x ? s : Bend.Ann(x, s.T, s.s);
        }
        case "Rwt":
          u = s.f;
          continue;
        case "Ctr": {
          const on = ctr_flds(cb.book, s.k, s.x);
          const xs = s.x.map((x) => on.includes(x) ? go(x, false, null) : x);
          return xs.every((x, j) => x === s.x[j]) ? s
            : Bend.Ctr(s.k, xs, s.s);
        }
        case "Ref":
        case "App": {
          const m = term_spine(cb, s);
          // A spine's proper prefix that is a call (an over-application)
          // cuts; an erased application of a variable is the variable.
          const spine = (v: HTerm): HTerm => {
            const f = term_force(v);
            if (f.$ === "Ann") {
              const x = spine(f.x);
              return x === f.x ? f : Bend.Ann(x, f.T, f.s);
            }
            if (f.$ !== "App") {
              return f;
            }
            if (m.t.$ === "Var" && !m.args.includes(f.x)) {
              return spine(f.f);
            }
            const g = cut(spine(f.f), ty_ann(f.f));
            const x = m.args.includes(f.x) ? go(f.x, false, null) : f.x;
            return g === f.f && x === f.x ? f : Bend.App(g, x, f.s);
          };
          const r = spine(s);
          return top ? r : cut(r, T);
        }
        case "Let": {
          const o = term_open(s);
          const on = let_live(cb, s);
          s.v.forEach((v, j) =>
            on[j] && binds.push([o.ps[j], go(v, true, null)]));
          u = o.b;
          continue;
        }
        case "Lam": {
          const all = ty_all(cb.book, T);
          if (all === null || quant_live(all.q)) {
            return s;
          }
          return Bend.Ann(go(s.f(DUMMY), top, all.B(DUMMY)), all.B(DUMMY));
        }
        default: return s;
      }
    }
  };
  const wrap = (b: HTerm): HTerm =>
    binds.reduceRight((b2, [p, v]) => let_open([p], [v], b2), b);
  const x = term_force(t);
  if (x.$ !== "Let") {
    const b = go(x, true, ty);
    return wrap(binds.length === 0 || ty === null ? b : Bend.Ann(b, ty));
  }
  const o = term_open(x);
  const on = let_live(cb, x);
  const ps = o.ps.filter((_, j) => on[j]);
  const vs = x.v.filter((_, j) => on[j]);
  if (ps.length === 0) {
    return o.b;
  }
  if (ps.length >= 2 && !vs.every((v) => call_kind(cb, v) !== null)) {
    return anf(cb, ps.reduceRight((b, p, j) => let_open([p], [vs[j]], b), o.b));
  }
  const ws = vs.map((v) => go(v, true, null));
  return wrap(on.every(Boolean) && ws.every((w, j) => w === x.v[j]) ? x
    : let_open(ps, ws, o.b));
}

// Carb
// ====

function def_body(cb: Carb, k: Bend.Name): TLD | undefined {
  const tld = cb.book.tlds[k];
  if (tld?.$ === "Def" && tld.e !== undefined) cb.store?.capture(k, tld);
  if (tld?.$ === "Def" && tld.e !== undefined && tld.h === undefined) {
    diagnostic_literal_columns(k, tld.e);
    const h = Bend.term_higher(tld.e);
    const n = tld.n + Math.min(def_raise(cb.book, h, tld.n),
      tele_unbind(cb.book, tld.T).doms.length - tld.n);
    // Install the elaborated definition in the caller's book. The store
    // retains the raw root through front-end normalization and releases it
    // after sealing; the book then receives store-backed body getters.
    const next = { ...tld, n, h };
    source_refs(cb.book, k);
    CLAIM_SRCS.set(next, CLAIM_SRCS.get(tld)!);
    delete next.e;
    cb.book.tlds[k] = next;
    if (cb.src.tlds[k] === tld) {
      cb.src.tlds[k] = next;
    }
  }
  return cb.book.tlds[k];
}

// The reachable defs, raised, with the bangs and call-site counts, and
// each one's source summary (SRCS): what it refers to, what it calls (a
// reference used as a value is no call; Clo.apply is never flat), and
// whether it is flat: no fork, no bang call, self-calls in tail position.
function carb_book(src: Bend.Book, roots: Bend.Name[],
  store?: import("./store.ts").CheckedWriter): Carb {
  book_owned(src);
  [TELES, SRCS, NODES, LAYS, CYCLES, FLATS, SIGS, BRWS].forEach((m) =>
    m.clear());
  LAY_KEY_NODES.clear();
  LAY_KEY_NEXT = 0;
  LOCAL.clear();
  for (const [k, tld] of Object.entries(src.tlds)) {
    if (def_foreign(tld)) {
      LOCAL.set(k, name_own(k, tld, "(def|law) "));
    }
  }
  const cb: Carb = {
    store,
    src,
    book: { ...src, tlds: { ...src.tlds } },
    bangs: new Set(),
    sites: new Map(),
    hot: new Set(),
    stat: new Set(),
    own: new Set(),
    lend: new Set(),
  };
  for (const queue = roots.slice(); queue.length > 0;) {
    const d = queue.shift() as Bend.Name;
    if (SRCS.has(d)) {
      continue;
    }
    diagnostic_stage("carb.definition", { name: d });
    memo_gc();
    const tld = def_body(cb, d);
    const own: Src = (tld && CLAIM_SRCS.get(tld))
      ?? { refs: new Set(), deps: new Set(), flat: false };
    own.refs.clear();
    own.deps.clear();
    own.flat = done_live(tld);
    if (tld !== undefined) CLAIM_SRCS.set(tld, own);
    SRCS.set(d, own);
    diagnostic_stage("carb.types", { name: d });
    for (const x of tld?.$ === "ADT" ? tld.c : tld ? [tld] : []) {
      queue.push(...type_adts(cb, x.T));
    }
    if (!done_live(tld)) {
      continue;
    }
    diagnostic_stage("carb.body", { name: d });
    cb.store?.capture(d, tld);
    term_any(cb, tld.h as HTerm, (s, tail) => {
      if (s.$ === "Ann") {
        queue.push(...type_adts(cb, s.T));
      }
      if (s.$ === "Ref") {
        if (s.b) {
          cb.bangs.add(s.k);
        }
        if (intr_of(cb, s.k) === undefined) {
          own.refs.add(s.k);
          cb.sites.set(s.k, (cb.sites.get(s.k) ?? 0) + 1);
        }
      }
      const ck = call_kind(cb, s);
      if (ck !== null && ck.k !== d) {
        own.deps.add(ck.k);
      }
      if ((s.$ === "Let" && s.k.length >= 2)
        || (ck !== null && (ck.bang === true || (ck.k === d && !tail)))) {
        own.flat = false;
      }
      return false;
    });
    queue.push(...own.refs);
  }
  return cb;
}

// The datatypes a type mentions, in first-encounter order. Shared type nodes
// are visited once; carb_book already skips repeated names when dequeuing.
function type_adts(cb: Carb, T: HTerm): Bend.Name[] {
  const out: Bend.Name[] = [];
  const names = new Set<Bend.Name>();
  const seen = new Set<HTerm>();
  const stack: (HTerm | (() => HTerm))[] = [T];
  while (stack.length > 0) {
    const task = stack.pop() as HTerm | (() => HTerm);
    const u = typeof task === "function" ? task() : task;
    if (seen.has(u)) continue;
    seen.add(u);
    const t = ty_wnf(cb.book, u);
    if (t === null || (t !== u && seen.has(t))) continue;
    seen.add(t);
    switch (t.$) {
      case "All":
        stack.push(() => t.B(DUMMY), t.A);
        break;
      case "Lam":
        stack.push(t.f(DUMMY));
        break;
      case "ADT":
        if (WORDS[t.k] === undefined && t.k !== "Array" && !names.has(t.k)) {
          names.add(t.k);
          out.push(t.k);
        }
        for (let i = t.x.length - 1; i >= 0; --i) stack.push(t.x[i]);
        break;
    }
  }
  return out;
}

// V
// =

// The refs a type names, opened through binders and cells. Bend.term_wnf
// unfolds a definition only from inside a type, so a definition no type
// names can never be unfolded by a compile.
function type_live(t: HTerm, out: Set<Bend.Name>,
  seen: WeakSet<HTerm> = new WeakSet(), d = 0): void {
  // An explicit stack keeps the pre-order walk off the JavaScript call
  // stack: deep types (long App spines, nested annotations) recurse one
  // frame a level otherwise. Weak identity tracking lets temporary terms be
  // collected after their branches are processed.
  const stack: [HTerm, number][] = [[t, d]];
  for (let top = stack.pop(); top !== undefined; top = stack.pop()) {
    const [u, du] = top;
    const s = Bend.term_force(u);
    if (seen.has(s)) {
      continue;
    }
    seen.add(s);
    switch (s.$) {
      case "Ref": out.add(s.k); break;
      case "ADT":
        out.add(s.k);
        for (let i = s.x.length - 1; i >= 0; i -= 1) {
          stack.push([s.x[i], du]);
        }
        break;
      case "App":
        stack.push([s.x, du]);
        stack.push([s.f, du]);
        break;
      case "Lam":
        stack.push([s.f(Bend.Var<Bend.HBody>(s.k, du)), du + 1]);
        break;
      case "All":
        stack.push([s.B(Bend.Var<Bend.HBody>(s.k, du)), du + 1]);
        stack.push([s.A, du]);
        break;
      case "Let":
        for (let i = s.v.length - 1; i >= 0; i -= 1) {
          stack.push([s.v[i], du]);
        }
        stack.push([s.f(s.k.map((k, j) =>
          Bend.Var<Bend.HBody>(k, du + j))), du + s.k.length]);
        break;
      case "Sub":
        if (s.v.$ !== "PVar" && s.v.$ !== "PCtr") {
          stack.push([s.v as HTerm, du]);
        }
        stack.push([s.f, du]);
        break;
      case "Ctr":
        for (let i = s.x.length - 1; i >= 0; i -= 1) {
          stack.push([s.x[i], du]);
        }
        break;
      case "Mat":
        stack.push([s.m, du]);
        stack.push([s.h, du]);
        break;
      case "Eql":
        stack.push([s.T, du]);
        stack.push([s.b, du]);
        stack.push([s.a, du]);
        break;
      case "Rwt":
        stack.push([s.f, du]);
        stack.push([s.p, du]);
        stack.push([s.e, du]);
        break;
      case "Typ":
        stack.push([s.g, du]);
        break;
      case "Min":
        stack.push([s.b, du]);
        stack.push([s.a, du]);
        break;
      case "Ann":
        stack.push([s.T, du]);
        stack.push([s.x, du]);
        break;
      default: break;
    }
  }
}

// The types a higher body carries: an annotation's type, and a type-valued
// node in a term. A ref in an argument or a body is not a type ref and
// seeds nothing.
function ann_live(t: HTerm, out: Set<Bend.Name>,
  seen: WeakSet<HTerm> = new WeakSet(), d = 0,
  type_seen: WeakSet<HTerm> = new WeakSet()): void {
  // An explicit stack keeps the pre-order walk off the JavaScript call
  // stack: a coordinator body nests an annotation a let a level deep, and
  // let-bound annotations can produce temporary terms as their bodies open.
  // Weak identity tracking lets temporary terms be collected after branches
  // are processed.
  const stack: [HTerm, number][] = [[t, d]];
  for (let top = stack.pop(); top !== undefined; top = stack.pop()) {
    const [u, du] = top;
    const s = Bend.term_force(u);
    if (seen.has(s)) {
      continue;
    }
    seen.add(s);
    switch (s.$) {
      case "Ann":
        type_live(s.T, out, type_seen);
        stack.push([s.x, du]);
        break;
      case "Lam":
        stack.push([s.f(Bend.Var<Bend.HBody>(s.k, du)), du + 1]);
        break;
      case "Let":
        for (let i = s.v.length - 1; i >= 0; i -= 1) {
          stack.push([s.v[i], du]);
        }
        stack.push([s.f(s.k.map((k, j) =>
          Bend.Var<Bend.HBody>(k, du + j))), du + s.k.length]);
        break;
      case "App":
        stack.push([s.x, du]);
        stack.push([s.f, du]);
        break;
      case "Ctr":
        for (let i = s.x.length - 1; i >= 0; i -= 1) {
          stack.push([s.x[i], du]);
        }
        break;
      case "Mat":
        stack.push([s.m, du]);
        stack.push([s.h, du]);
        break;
      case "Sub":
        if (s.v.$ !== "PVar" && s.v.$ !== "PCtr") {
          stack.push([s.v as HTerm, du]);
        }
        stack.push([s.f, du]);
        break;
      case "Rwt":
        type_live(s.p, out, type_seen);
        stack.push([s.f, du]);
        stack.push([s.e, du]);
        break;
      case "Eql":
        type_live(s.T, out, type_seen);
        stack.push([s.b, du]);
        stack.push([s.a, du]);
        break;
      case "Typ":
        type_live(s.g, out, type_seen);
        break;
      case "All":
      case "ADT":
      case "Min":
        type_live(s, out, type_seen);
        break;
      default: break;
    }
  }
}

// The defs whose parsed body a compile can still unfold: every ref a type
// names, closed over the bodies of the named defs. Seeded from every
// signature and constructor telescope in the book, plus every type a
// reachable elaborated body carries in an annotation.
function v_live(cb: Carb): Set<Bend.Name> {
  const live = new Set<Bend.Name>();
  // These roots all add names to `live`. Reuse identity visits across
  // signatures, constructor telescopes, annotations and parsed bodies: a
  // visited node's names are already in `live`, so the closure adds the same
  // names.
  const type_seen = new WeakSet<HTerm>();
  for (const tld of Object.values(cb.book.tlds)) {
    type_live(tld.T, live, type_seen);
  }
  for (const ctr of Object.values(cb.book.ctrs)) {
    type_live(ctr.T, live, type_seen);
  }
  let ann_definitions = 0;
  for (const k of SRCS.keys()) {
    const tld = cb.book.tlds[k];
    if (tld?.$ === "Def" && tld.h !== undefined) {
      const details = { definition: k, index: ++ann_definitions, total: SRCS.size };
      diagnostic("pass.v_live.ann_live.begin", details);
      ann_live(tld.h, live, new WeakSet(), 0, type_seen);
      diagnostic("pass.v_live.ann_live.end", details);
    }
  }
  const done = new Set<Bend.Name>();
  for (const queue = [...live]; queue.length > 0;) {
    const k = queue.pop() as Bend.Name;
    if (done.has(k)) {
      continue;
    }
    done.add(k);
    const tld = cb.book.tlds[k];
    if (tld?.$ !== "Def" || tld.v === null || tld.v === undefined) {
      continue;
    }
    const got = new Set<Bend.Name>();
    type_live(tld.v, got, type_seen);
    for (const n of got) {
      if (!live.has(n)) {
        live.add(n);
        queue.push(n);
      }
    }
  }
  return live;
}

// A definition outside the type closure is never unfolded by a compile,
// so its parsed body is dead once carb_book has run: keep only the
// elaborated body h. Install the replacement in the caller's book too, as
// def_body does, or the old object stays live beside the new one and keeps
// the parsed graph for the whole compile.
function v_drop(cb: Carb, live: Set<Bend.Name>): void {
  for (const k of Object.keys(cb.book.tlds)) {
    const tld = cb.book.tlds[k];
    if (tld?.$ !== "Def" || tld.v === null || tld.v === undefined
      || live.has(k)) {
      continue;
    }
    const next = { ...tld };
    const refs = CLAIM_SRCS.get(tld);
    if (refs !== undefined) CLAIM_SRCS.set(next, refs);
    delete (next as { v?: HTerm | null }).v;
    cb.book.tlds[k] = next;
    if (cb.src.tlds[k] === tld) {
      cb.src.tlds[k] = next;
    }
  }
}

// Flat
// ====

function flat_call(c: Carb, t: HTerm): boolean {
  const ck = call_kind(c, t);
  return ck !== null && ck.bang !== true && flat_of(ck.k);
}

// A def is flat when its source is and every def it calls is.
function flat_of(k: Bend.Name): boolean {
  return memo(FLATS, k, () => {
    const own = SRCS.get(k);
    FLATS.set(k, false);
    return own !== undefined && own.flat && [...own.deps].every(flat_of);
  });
}

// Done
// ====

function done_live(tld: Bend.TLD | undefined): tld is Bend.Def {
  return tld?.$ === "Def" && tld.v !== null;
}

function done_defs(cb: Carb, live = done_live): [Bend.Name, Def][] {
  return [...SRCS.keys()].map((k) => [k, cb.book.tlds[k]] as [Bend.Name, Def])
    .filter((p) => live(p[1]));
}

// Cid
// ===

function cid_mac(k: string): string {
  return "CID_" + name_clean(k).toUpperCase();
}

// File
// ====

// Initialize the output of a definition or the assembled program. Carb fields
// share the checked source, signatures and monotone facts.
function file_reset(fl: File, cb: Carb, decl: string): File {
  return Object.assign(fl, cb, {
    facts_only: false, unit: "", heated: new Set(), obligations: new Map(), decl, segs: [], seg: seg_new("", BOX, []), tab: 2,
    cids: new Map(), tabs: new Map(), spins: [], spun: new Map(), armSeq: 0,
    armBusy: new Set(), armHints: new Map(), clos: new Set(),
    img: [], statics: new Map(), lits: new Map(), consts: new Map(), reqs: "", fuel: 0,
    fresh: new Map(), spares: [],
    uses: new Map(), brwl: new Map(), rest: [], def: "",
  });
}

function file_new(cb: Carb, decl: string): File {
  return file_reset({} as File, cb, decl);
}

// Emission indentation stops growing past eight levels. Expanded literal
// matches nest hundreds of levels; their leading whitespace was 44.7% of the
// 77.7 MB recovery-entry C and carries no meaning. Caching the prefixes also
// stops "  ".repeat(tab) from allocating one string per emitted line.
const INDENTS = Array.from({ length: 9 }, (_, i) => "  ".repeat(i));

function file_push(fl: File, line: string): void {
  if (fl.facts_only) return;
  const tab = fl.tab < INDENTS.length ? fl.tab : INDENTS.length - 1;
  fl.seg.lines.push(INDENTS[tab] + line);
}

// Block
// =====

function block(fl: File, open: string, go: () => void): void {
  file_push(fl, open);
  fl.tab += 1;
  go();
  fl.tab -= 1;
  file_push(fl, "}");
}

// Cls
// ===

function cls_fit(words: number): number {
  return 32 - Math.clz32(words - 1);
}

// Spare
// =====

function spare_free(fl: File, words: number, name: string,
  z: boolean): void {
  file_push(fl,
    `${z ? "spare_free" : "heap_free"}(e, cls_fit(${words}), ${name});`);
}

function spare_flush(fl: File): void {
  for (const s of fl.spares.reverse()) {
    spare_free(fl, s.words, s.name, s.z);
  }
  fl.spares = [];
}

// Seg
// ===

function seg_new(name: string, ret: Lay, params: string[],
  ks: Kind[] = params.map(() => "w64"), frame: Seg["frame"] = null): Seg {
  return { fid: seg_fid(name), def: name, ret, lines: [], params, ks, frame,
    refs: new Set(), cids: new Map() };
}

function seg_fid(k: Bend.Name): string {
  return "FID_" + name_clean(k).toUpperCase();
}

// A segment's entry: its frame popped, its parameters read from the
// frame's slots, then the bank.
function seg_take(seg: Seg): string[] {
  const { pop, at } = seg.frame ?? { pop: 0, at: [] };
  return [...pop > 0 ? [`WL_POPN(${pop});`] : [], ...seg.params.map((p, i) =>
    `${lay_c(seg.ks[i])} ${p} = ${i < at.length ? `STK(${at[i]})`
      : `r${i - at.length}`};`)];
}

function seg_ref(fl: File, fid: string): string {
  fl.seg.refs.add(fid);
  let refs = fl.obligations.get(fl.def);
  if (refs === undefined) fl.obligations.set(fl.def, refs = new Set());
  refs.add(fid);
  return fid;
}

// A closure over `fid` holding `words` (so the device holds `fid`).
function seg_clo(fl: File, fid: string, words: string[]): string {
  if (!fl.facts_only) fl.clos.add(fid);
  return `term_clo(${seg_ref(fl, fid)}, ${words.length === 0 ? 0 : node_fill(
    fl, "nd", `heap_alloc(e, cls_fit(${words.length}))`, words)})`;
}

function seg_name(fl: File, stem: string): string {
  return (fl.unit || fl.seg.def.split("$")[0] + "$") + stem + fl.segs.length;
}

// Opens `name`: takes `live` (per `frame`, else in r0..), then `ks` words.
function seg_open(fl: File, name: string, ret: Lay, frame: Seg["frame"],
  live: [Probe, Bind][], k: string, ks: Kind[], rest: HTerm[]): string[] {
  const olds = live.flatMap(([, b]) => b.val.ws);
  const news = olds.map((w) => name_local(fl, w.replace(/_\d+$/, "")));
  const ts = ks.map(() => name_local(fl, k));
  const seg = seg_new(name, ret, [...news, ...ts],
    [...live.flatMap(([, b]) => b.val.lay.ks), ...ks], frame);
  fl.segs.push(seg);
  Object.assign(fl, { seg, spares: [], tab: 2, uses: new Map() });
  olds.forEach((w, i) =>
    fl.brwl.has(w) && fl.brwl.set(news[i], fl.brwl.get(w)!));
  let i = 0;
  live.forEach(([p, b]) => bind_uses(fl, p,
    val_new(news.slice(i, i += b.val.ws.length), b.val.lay), rest, b.A,
    false));
  return ts;
}

// Node
// ====

function node_fill(fl: File, k: string, alloc: string,
  exprs: string[], shr = false): string {
  const nd = name_local(fl, k);
  file_push(fl, `u64 ${nd} = ${alloc};`);
  exprs.forEach((w, j) => {
    file_push(fl, `e.mem[${nd} + ${j}] = ${shr ? `rfc_seal(e, ${w})` : w};`);
  });
  return nd;
}

function node_fields(fl: File, t: string, node: Lay,
  tail = false): Val[] {
  const n = node.ks.length;
  const fs = node.arms![0].fs;
  if (n === 0 || (n === 1 && node.ks[0] === "w32")) {
    return fs.map((f) => val_new(f.lay.ks.map(() => `term_loc(${t})`), f.lay));
  }
  const r = fl.brwl.get(t);
  const k = node.arms![0].k;
  const z = r === undefined && (fl.hot.has(k) || fl.stat.has(k));
  const sp = name_local(fl, "sp");
  let fb = `e.mem[${sp} + `;
  if (z) {
    fb = name_local(fl, "fb") + "[";
    file_push(fl, `Term ${fb}${n}];`);
    file_push(fl, `u64 ${sp} = ctr_take(e, ${t}, ${n}, ${fb.slice(0, -1)});`);
  } else {
    file_push(fl, `u64 ${sp} = ${r === undefined ? "term_loc(" : "term_peek(e, "
    }${t});`);
  }
  const ws = emit_hold(fl, node.ks.map((_, j) => `${fb}${j}]`), "f", node.ks);
  if (r !== undefined) {
    ws.forEach((w, j) => node.ks[j] === "box" && fl.brwl.set(w, r));
  } else if (tail) {
    fl.spares.push({ words: n, name: sp, z });
  } else {
    spare_free(fl, n, sp, z);
  }
  return fs.map((f) => val_field(val_new(ws, node), f));
}

// Facts
// =====
// The emitter is the analysis. A def's boxed parameters start borrowed and
// rooted (brwl); a rooted word at an owned position, a value nobody holds
// lent to a parameter, or a parameter no holder asks to lend (lend) owns
// it (own); an owned use of a value used later shares it and heats its
// type (hot); a shared value of an erased parameter's type marks it
// (poly). Unit barriers publish writes from immutable snapshots.

function facts_hot(fl: File, B: HTerm | null, force: boolean,
  local = false): void {
  const w = ty_wnf(fl.book, B);
  if (w?.$ === "Lam") {
    return facts_hot(fl, w.f(DUMMY), force, local);
  }
  if (w?.$ === "App" && force && facts_fam(fl, w, local)) {
    return;
  }
  if (w?.$ === "Mat" && force) {
    return term_kids(fl, w).forEach((h) => facts_hot(fl, h, true, local));
  }
  if (w?.$ !== "ADT") {
    const dom = w?.$ === "Var" && !local && tele_unbind(fl.book,
      (fl.book.tlds[fl.def] as Def).T).doms[w.i];
    if (force && w?.$ === "Var" && dom && dom[1] === w.k && !live_dom(dom)) {
      fl.hot.add(fl.def + "~" + w.i);
    } else if (force && "All Var App".includes(w?.$!)) {
      fl.hot.add("*");
    }
    return;
  }
  const tk = "t:" + w.k;
  const hot = force || fl.hot.has(tk);
  w.x.forEach((x) => facts_hot(fl, x, hot, local));
  if (!hot || fl.heated.has(tk)) {
    return;
  }
  fl.heated.add(tk);
  fl.hot.add(tk);
  const tld = fl.book.tlds[w.k];
  if (tld?.$ === "ADT") {
    for (const c of tld.c) {
      fl.hot.add(c.k);
      facts_ctr(fl, c, w.x);
    }
  }
}

// A family stuck on an open index is one of its arms' types: its def
// applied to the arguments, cut at the match (one per index), walked once
// per family; its arguments, like an ADT's, at every instantiation.
function facts_fam(fl: File, w: HTerm, local: boolean): boolean {
  const m = term_spine(fl, w);
  const fam = m.tld?.$ === "Def" && m.tld.v !== null && term_strip(
    Bend.term_unapply(m.all.reduce((b, x) => Bend.term_apply(b, x),
      m.tld.v))[0]);
  if (!fam || fam.$ !== "Mat") {
    return false;
  }
  m.all.forEach((x) => facts_hot(fl, x, true, local));
  const key = "m:" + (m.t as Of<"Ref">).k;
  if (!fl.heated.has(key)) {
    fl.heated.add(key);
    fl.hot.add(key);
    facts_hot(fl, fam, true, local);
  }
  return true;
}

// A hot constructor's fields are hot at this instantiation: a hot type's
// once, a hot build's at its site. Its own erased binder is not the def's
// parameter: a field typed by it is unknown, never poly.
function facts_ctr(fl: File, c: Bend.Ctr, xs: HTerm[]): void {
  const own = ctr_tail(fl.book, c, xs).some((d) => !live_dom(d));
  ctr_doms(fl.book, c, xs).forEach((A) => facts_hot(fl, A, true, own));
}

// A value with no heap: a constructor packed into its word.
function facts_packed(cb: Carb, t: HTerm): boolean {
  const s = term_strip(t);
  return s.$ === "Ctr"
    && ["", "w32"].includes(lay_node(cb.book, s.k).ks.join());
}

// Val
// ===

function val_new(ws: string[], lay: Lay, stat = false): Val {
  return { ws, lay, stat };
}

function val_field(v: Val, f: Field): Val {
  return val_new(v.ws.slice(f.at, f.at + f.lay.ks.length), f.lay);
}

function val_word(v: Val): string {
  if (v.ws.length !== 1) {
    die(`a ${v.ws.length}-word value where one word was expected`);
  }
  return v.ws[0];
}

function val_hold(fl: File, v: Val, k: string): Val {
  return val_new(v.ws.map((w, j) => emit_alias(fl, w, k, v.lay.ks[j])),
    v.lay);
}

// The one gate: at an owned position a rooted word owns its root; lent at
// `at`, a rooted word passes its lend on, an owned one nobody holds owns at.
function val_own(fl: File, v: Val, at: string | null = null,
  held = false): string[] {
  v.ws.forEach((w, j) => {
    const r = fl.brwl.get(w);
    if (r !== undefined && at !== null) {
      fl.lend.add(at + "<" + r);
    } else if (r !== undefined
      || (at !== null && !held && v.lay.ks[j] === "box")) {
      fl.own.add(r ?? at!);
    }
  });
  return v.ws;
}

function val_brw(fl: File, v: Val): boolean {
  return v.ws.every((w, j) => v.lay.ks[j] !== "box" || fl.brwl.has(w));
}

function val_sink(fl: File, v: Val): void {
  v.ws.forEach((w, j) => {
    if (v.lay.ks[j] === "box" && !fl.brwl.has(w)) {
      file_push(fl, `term_sink(e, ${w});`);
    }
  });
}

function val_to(fl: File, v: Val, lay: Lay): Val {
  if (lay_eq(v.lay, lay)) {
    return v;
  }
  if (lay_box(lay)) {
    return val_new([val_box(fl, v)], BOX);
  }
  if (lay_box(v.lay)) {
    return val_unbox(fl, v, lay);
  }
  if (lay.arms === null || v.lay.arms === null) {
    die("a layout mismatch");
  }
  return val_arms(fl, lay, v.ws[0], (t, i) => `${t} == ${i}`, (arm) => {
    const from = lay_arm(v.lay, arm.k);
    return arm.fs.map((f, j) => val_to(fl, val_field(v, from.fs[j]), f.lay));
  });
}

// A destination every arm fills from one root is rooted; else its rooted
// sources own their roots.
function val_arms(fl: File, lay: Lay, sel: string,
  cond: (t: string, i: number) => string, read: (arm: Arm) => Val[]): Val {
  const arms = lay.arms!;
  if (arms.length <= 1) {
    return val_new(arms.flatMap(read).flatMap((g) => g.ws), lay);
  }
  const out = emit_dst(fl, lay, "o").ws;
  const t = emit_alias(fl, sel, "t");
  const rs: string[][] = out.map(() => []);
  const bodies = arms.map((arm, i) => () => {
    file_push(fl, `${out[0]} = ${i};`);
    read(arm).forEach((g, j) => g.ws.forEach((w, n) => {
      rs[arm.fs[j].at + n].push(fl.brwl.get(w) ?? "");
      file_push(fl, `${out[arm.fs[j].at + n]} = ${w};`);
    }));
  });
  emit_chain(fl, (i) => cond(t, i), bodies);
  rs.forEach((r, k) => r[0] && r.every((x) => x === r[0])
    ? fl.brwl.set(out[k], r[0]) : r.forEach((x) => x && fl.own.add(x)));
  return val_new(out, lay);
}

function val_box(fl: File, v: Val): string {
  if (v.lay.arms === null) {
    return val_own(fl, v)[0];
  }
  const arms = v.lay.arms!;
  const build = (arm: Arm): string => {
    const fs = lay_node(fl.book, arm.k).arms![0].fs;
    return ctr_build(fl, arm.k, arm.fs.flatMap((f, j) =>
      val_own(fl, val_to(fl, val_field(v, f), fs[j].lay))));
  };
  if (arms.length <= 1) {
    return arms.map(build)[0] ?? "0";
  }
  const out = emit_hold(fl, ["0"], "b")[0];
  const tag = emit_alias(fl, v.ws[0], "t");
  emit_chain(fl, (i) => `${tag} == ${i}`, arms.map((arm) => () => {
    file_push(fl, `${out} = ${build(arm)};`);
  }));
  return out;
}

function val_unbox(fl: File, v: Val, lay: Lay): Val {
  if (lay.arms === null) {
    return val_new(v.ws, lay);
  }
  const t = emit_alias(fl, v.ws[0], "u");
  return val_arms(fl, lay, t, (_, i) => {
    const k = lay.arms![i].k;
    if (!fl.facts_only) fl.seg.cids.set(k, lay_node(fl.book, k).ks.length);
    return `term_aux(${t}) == ${cid_mac(k)}`;
  }, (arm) => {
    const fs = node_fields(fl, t, lay_node(fl.book, arm.k));
    return arm.fs.map((f, j) => val_to(fl, fs[j], f.lay));
  });
}

// Arr
// ===

function arr_lay(el: Lay): Lay {
  return lay_pack([["Tuple", [BOX, el]]]);
}

function arr_cells(fl: File, l: string, at: string, el: Lay,
  box: string): Val {
  const { arr } = lay_arr(el);
  return val_new(emit_hold(fl, el.ks.map((k, j) => k === "box"
    ? box.replaceAll("$", `${l} + ${at} + ${j}`)
    : `blk_read(e.mem, ${Number(arr)}, ${l}, ${at} + ${j})`), "c",
  el.ks), el);
}

function arr_new(fl: File, d: string, v: Val, el: Lay): string {
  const { arr, lgs } = lay_arr(el);
  const ws = val_own(fl, val_to(fl, v, el));
  const fv = name_local(fl, "fv");
  file_push(fl, `Term ${fv}[${Math.max(1, ws.length)}];`);
  ws.forEach((w, j) => file_push(fl, `${fv}[${j}] = ${w};`));
  return `blk_new(e, ${Number(arr)}, ${d}, ${lgs}, ${ws.length}, ${fv})`;
}

function arr_op(fl: File, k: string, el: Lay, args: Val[]): Val {
  const { arr, lgs } = lay_arr(el);
  if (k === "array_new") {
    return val_new([arr_new(fl, val_word(args[0]), args[1], el)], BOX);
  }
  const a = emit_alias(fl, val_own(fl, args[0])[0], "a");
  if (k === "array_size") {
    return val_new([a, `(1ull << (blk_cls(${a}) - ${lgs}))`], arr_lay(W32));
  }
  const [l, at] = emit_hold(fl, [`blk_loc(e.mem, ${a})`,
    `blk_at(${a}, ${val_word(args[1])}, ${lgs})`], "at");
  const old = arr_cells(fl, l, at, el,
    k === "array_get" ? "blk_keep(e, $)" : "e.mem[$]");
  if (k !== "array_get") {
    val_own(fl, val_to(fl, args[2], el)).forEach((w, j) => {
      file_push(fl, `blk_write(e.mem, ${Number(arr)}, ${l}, `
        + `${at} + ${j}, ${w});`);
    });
    if (k !== "array_swap") {
      val_sink(fl, old);
      return val_new([a], BOX);
    }
  }
  return val_new([a, ...old.ws], arr_lay(el));
}

function arr_leaf(fl: File, s: string, el: Lay): Val {
  const got = arr_cells(fl, `blk_loc(e.mem, ${s})`, "0", el,
    `blk_shr(${s}) ? blk_keep(e, $) : e.mem[$]`);
  file_push(fl, `blk_free(e, ${s});`);
  return got;
}

// Bind
// ====

function bind_of(fl: File, p: Probe): Bind {
  return fl.uses.get(p) ?? die("an unbound binder: " + p.k);
}

// A use: the last takes the value, an earlier one shares it.
function bind_pop(fl: File, x: HTerm): Val {
  const p = probe_of(x);
  const b = bind_of(fl, p);
  if (b.n <= 1) {
    fl.uses.delete(p);
    return b.val;
  }
  fl.uses.set(p, { ...b, n: b.n - 1 });
  b.val.ws.forEach((w, j) => {
    if (b.val.lay.ks[j] === "box" && !fl.brwl.has(w)) {
      file_push(fl, `${w} = term_keep(e, ${w});`);
      facts_hot(fl, b.A, true);
    }
  });
  return b.val;
}

// A shared box of a flat type (a closure's or a polymorphic def's result)
// unboxes before its first share: its words copy, its node does not. The
// fresh binding decides this once; a rebinding (seg_open) decides nothing.
function bind_uses(fl: File, p: Probe, v: Val, rest: HTerm[], A: HTerm,
  fresh = true): void {
  const n = rest_use(fl, rest, p);
  const lay = lay_of(fl.book, A);
  if (fresh && n > 1 && lay_box(v.lay) && !lay_box(lay) && !val_brw(fl, v)) {
    v = val_unbox(fl, v, lay);
  }
  facts_hot(fl, A, fl.hot.has("*"));
  if (n > 0) {
    fl.uses.set(p, { val: v, n, A });
  } else {
    val_sink(fl, v);
  }
}

// A binding with no use in `rest` dies here: its value is sunk.
function bind_dead(fl: File, rest: HTerm[]): void {
  for (const [p, b] of [...fl.uses]) {
    const n = rest_use(fl, rest, p);
    if (n === 0) {
      fl.uses.delete(p);
      val_sink(fl, b.val);
    } else if (n < b.n) {
      fl.uses.set(p, { ...b, n });
    }
  }
}

// Emit
// ====

function emit_hold(fl: File, exprs: string[], k: string,
  ks?: Kind[]): string[] {
  return exprs.map((ex, i) => {
    const al = name_local(fl, k);
    const ty = fl.decl !== "Term" ? fl.decl : lay_c(ks?.[i] ?? "w64");
    file_push(fl, `${ty} ${al} = ${ex};`);
    return al;
  });
}

function emit_alias(fl: File, e: string, k: string, kd?: Kind): string {
  return /^\w*_\d+$/.test(e) ? e : emit_hold(fl, [e], k, kd && [kd])[0];
}

function emit_task(fl: File, fid: string, rem: number, words: string[],
  cont = "WL_CONT", idx: string | number = "WL_IDX"): string {
  return node_fill(fl, "t",
    `task_node(e, ${seg_ref(fl, fid)}, ${cont}, ${idx}, ${rem})`, words);
}

function emit_frame(fl: File, words: string[], next: string): void {
  const ws = [...words, seg_ref(fl, next)];
  file_push(fl, `WL_ROOM(${ws.length});`);
  ws.forEach((w, i) => file_push(fl, `STK(${i}) = ${w};`));
  file_push(fl, `WL_PUSHN(${ws.length});`);
}

// A self-jump reads its parameters back: the device's loop carries them
// typed, not as words (raytrace GPU 1.72x otherwise).
function emit_jump(fl: File, args: string[], k: Bend.Name,
  bang?: boolean): void {
  const fid = seg_fid(k);
  fl.seg.fork ||= bang;
  if (bang || fl.seg.def !== k) {
    block(fl, `if (${bang ? "!seq" : `!DEVICE && !seq && fid_nofk(${fid})`}) {`, () =>
      file_push(fl, `return term_tsk(${fid}, ${
        emit_task(fl, fid, 0, args)});`));
  }
  args.forEach((a, i) => file_push(fl, `r${i} = ${a};`));
  if (fl.seg.def !== k) {
    return file_push(fl, `WL_JMP(${seg_ref(fl, fid)});`);
  }
  fl.seg.spin = true;
  fl.seg.params.forEach((p, i) => file_push(fl, `${p} = r${i};`));
  file_push(fl, `WL_AGAIN(${fl.seg.fid});`);
}

// A call's arguments, evaluated, then laid out as the def takes them. A
// nested one is evaluated first, the Var ones among its later uses, the
// owned ones popped before the borrowed ones are read (a twin keeps); a
// read is not popped: a holder asks a lend, else val_own, and a dead rooted
// one is let go.
function emit_args(fl: File, ck: Call, jump = false, fork = false): string[] {
  const brw = brw_of(fl, ck.k);
  ck.all.forEach((a, q) =>
    fl.hot.has(ck.k + "~" + q) && facts_hot(fl, a, true));
  const xs = ck.args.map((a) => term_strip(a));
  const vars = xs.filter((x) => x.$ === "Var");
  const rest = fl.rest;
  const lays = sig_def(fl, ck.k).lays;
  const vs = ck.args.map((a, i): Val | null => {
    if (xs[i].$ === "Var") {
      return null;
    }
    fl.rest = [...xs.slice(i + 1).filter((x) => x.$ !== "Var"), ...vars,
      ...rest];
    return emit_expr(fl, a, null, lays[i]);
  });
  fl.rest = rest;
  xs.forEach((x, i) => brw[i] || (vs[i] ??= bind_pop(fl, x)));
  return xs.flatMap((x, i) => {
    const at = ck.k + "~" + i;
    let b = vs[i];
    if (b === null) {
      const p = probe_of(x);
      const bd = bind_of(fl, p);
      const twin = vars.filter((y) => probe_of(y) === p).length > 1;
      const dead = rest_use(fl, rest, p) === 0;
      !dead || (!jump && twin) ? fl.lend.add(at)
        : val_own(fl, bd.val, at, !jump);
      if (dead && !twin && val_brw(fl, bd.val)) {
        fl.uses.delete(p);
      } else if (!fork) {
        fl.uses.set(p, { ...bd, n: Math.max(bd.n - 1, 1) });
      }
      b = bd.val;
    }
    const v = val_to(fl, b, lays[i]);
    return !brw[i] ? val_own(fl, v)
      : (vs[i] === null && v === b) || facts_packed(fl, x) ? v.ws
      : val_own(fl, v, at);
  });
}

// Expressions in order, each seeing the later ones as its rest.
function emit_each(fl: File, xs: HTerm[], ats: Lay[] | null): Val[] {
  const rest = fl.rest;
  const vs = xs.map((x, i) => {
    fl.rest = [...xs.slice(i + 1), ...rest];
    return emit_expr(fl, x, null, ats && ats[i]);
  });
  fl.rest = rest;
  return vs;
}

function emit_put(fl: File, dst: Dst, v: Val): void {
  dst === null && spare_flush(fl);
  const ws = val_own(fl, val_to(fl, v, dst?.lay ?? fl.seg.ret));
  ws.forEach((w, j) => file_push(fl, `${dst?.ws[j] ?? "r" + j} = ${w};`));
  dst === null && file_push(fl, `WL_RETN(${ws.length});`);
}

// A tail emission step returned by emit_fuse and emit_fork in place of
// their tail-recursive emit_body call: applying it continues the caller's
// emission loop without growing the JS stack. `def` names the caller
// definition to restore when the step's body completes (null: no switch).
type BodyTail = {
  tm: HTerm;
  ty: HTerm | null;
  ers: HTerm[];
  args: Val[];
  dst: Dst;
  def: Bend.Name | null;
};

function emit_fuse(fl: File, ck: Call, dst: Dst,
  tail = false): BodyTail | null {
  const tld = fl.book.tlds[ck.k] as Def;
  const doms = tele_unbind(fl.book, tld.T).doms;
  const ers = ck.all.filter((_, i) => i < tld.n && !quant_live(doms[i][0]));
  const { lays, ret } = sig_def(fl, ck.k);
  const flat = flat_of(ck.k);
  const ws = emit_args(fl, ck, tail && !flat);
  if (!flat) {
    const vs = lays.map((lay) =>
      val_new(ws.splice(0, lay.ks.length), lay));
    if (tail) {
      return { tm: tld.h as HTerm, ty: tld.T, ers, args: vs, dst,
        def: ck.k };
    }
    const outer = fl.def;
    fl.def = ck.k;
    emit_body(fl, tld.h as HTerm, tld.T, ers, vs, dst);
    fl.def = outer;
    return null;
  }
  const out = emit_dst(fl, ret);
  const name = emit_native(fl, ck, ers);
  const o = name_local(fl, "o");
  file_push(fl, `Term ${o}[${out.ws.length}];`);
  block(fl, `if (${name}(${["e", o, ...ws].join(", ")}) == 0) {`, () => {
    file_push(fl, "return 0;");
  });
  out.ws.forEach((v, j) => file_push(fl, `${v} = ${o}[${j}];`));
  if (tail) {
    bind_dead(fl, []);
  }
  emit_put(fl, dst, out);
  return null;
}

// Opens a unit of `k`: the unit state fresh, its parameters bound and its
// segment made.
function emit_open(fl: File, k: Bend.Name): Val[] {
  Object.assign(fl, { spares: [], tab: 2, uses: new Map(),
    fuel: FOLD_FUEL, def: k });
  const { live, lays, ret } = sig_def(fl, k);
  const vals = lays.map((l, i) =>
    val_new(l.ks.map(() => name_local(fl, live[i][1])), l));
  brw_of(fl, k).forEach((b, i) => b && vals[i].ws.forEach((w, j) =>
    lays[i].ks[j] === "box" && fl.brwl.set(w, k + "~" + i)));
  fl.seg = seg_new(k, ret, vals.flatMap((v) => v.ws),
    vals.flatMap((v) => v.lay.ks));
  return vals;
}

function emit_native(fl: File, ck: Call, ers: HTerm[]): string {
  const diagnostic_before = DIAGNOSTICS ? performance.now() : 0;
  // Recursive types share BOX layout but need their own heating and access
  // paths. Intern their erased terms with spans omitted, retaining DAG sharing.
  const key = JSON.stringify([ck.k, ...ers.map((e) => lay_key(e))]);
  const got = fl.spun.get(key);
  if (got !== undefined) {
    return seg_ref(fl, got);
  }
  const name = seg_ref(fl, `${fl.unit}spin_${fl.spun.size}`);
  fl.spun.set(key, name);
  const tld = fl.book.tlds[ck.k] as Def;
  const outer = { ...fl };
  Object.assign(fl, { fresh: new Map(), brwl: new Map(), rest: [] });
  const vals = emit_open(fl, ck.k);
  const seg = fl.seg;
  seg.fid = name;
  const dst = val_new(seg.ret.ks.map(() => name_local(fl, "v")), seg.ret);
  emit_body(fl, tld.h as HTerm, tld.T, ers, vals, dst);
  const body = fl.facts_only ? "" : [`${seg.lines.length < SPIN_FAR ? "INLINE" : "FAR"} Term ${name}(Env e, THR Term* o${
      seg.ks.map((k, i) => `, ${lay_c(k)} r${i}`).join("")}) {`,
    "  u32 wpoll = 0;",
    ...dst.ws.map((v, j) => `  ${lay_c(seg.ret.ks[j])} ${v} = 0;`),
    ...seg_take(seg).map((l) => "  " + l),
    "  WL_SPIN", ...seg.lines, "  break;", "  }",
    ...dst.ws.map((v, j) => `  o[${j}] = ${v};`),
    "  return 1;", "}"].join("\n");
  fl.spins.push([name, body, seg.refs, seg.cids]);
  // The arm name counter is monotone across nested emission. Restoring the
  // whole file must not roll it back, or a spin body's arm name is reused.
  const armSeq = fl.armSeq;
  Object.assign(fl, outer);
  fl.armSeq = armSeq;
  if (DIAGNOSTICS) {
    // Lowered copies keep diagnostic layout queries away from checked cells.
    const layouts = ers.map((e) => JSON.stringify(lay_of(fl.book,
      Bend.term_higher(Bend.term_lower_shared(e)))));
    diagnostic("spin.emit", { kind: "native", name: ck.k, unit: fl.unit, helper: name,
      layout_key: JSON.stringify([ck.k, ...layouts]), erased_key: key,
      duration_ms: performance.now() - diagnostic_before, lines: seg.lines.length });
  }
  return name;
}

function emit_dst(fl: File, lay: Lay, k = "v"): Val {
  return val_new(emit_hold(fl, lay.ks.map(() => "0"), k, lay.ks), lay);
}

function emit_intr(fl: File, it: Intr, x: HTerm,
  ty: HTerm | null): Val {
  const m = term_spine(fl, x);
  const k = (m.t as Of<"Ref">).k;
  const args = emit_each(fl, m.args, null);
  const op = eff_name(k);
  // An intrinsic that installs count cells (blk_new, blk_keep: clone's C
  // too) heats its element type.
  if ("array_get array_new array_clone".includes(op)
    && lay_el(fl.book, m.all[0]).ks.includes("box")
    && !(op === "array_new" && facts_packed(fl, m.all[2]))) {
    facts_hot(fl, m.all[0], true);
  }
  if (it.call === true && it.C === undefined) {
    return arr_op(fl, op, lay_el(fl.book, m.all[0]), args);
  }
  const ws = args.map((v) => (val_own(fl, v), val_word(v)));
  if (Array.isArray(it.C)) {
    const as = ws.map((z) => emit_alias(fl, z, "a"));
    const vs: string[] = [];
    for (const p of it.C) {
      vs.push(emit_alias(fl, tpl(p, [...as, ...vs]), "a"));
    }
    return val_new(vs, lay_of(fl.book, ty ?? tele_unbind(fl.book,
      (fl.book.tlds[k] as Bend.Def).T).ret));
  }
  const dup = typeof it.C === "string" && /\$(\d)[^]*\$\1/.test(it.C);
  const out = tpl(it.C as Gen, dup ? ws.map((a) => emit_alias(fl, a, "a")) : ws);
  const lay = lay_of(fl.book, ty);
  return val_new([out], lay.ks.length === 1 ? lay : BOX);
}

// A closure: its captures move into a node (a capture is one use of the
// binding, whatever the closure does with it); its segment takes them,
// then x.
function emit_clo(fl: File, x: HTerm, ty: HTerm | null): Val {
  const u = term_uses(fl, x);
  const live = [...fl.uses].filter(([p]) => term_use(u, p) > 0)
    .map(([p, b]): [Probe, Bind] => {
      fl.uses.set(p, { ...b, n: b.n - term_use(u, p) + 1 });
      return [p, { ...b, val: bind_pop(fl, p) }];
    });
  const words = live.flatMap(([, b]) => val_own(fl, b.val));
  const name = seg_name(fl, "c");
  const clo = seg_clo(fl, seg_fid(name), words);
  const outer = { seg: fl.seg, uses: fl.uses, spares: fl.spares,
    tab: fl.tab, rest: fl.rest };
  const [arg] = seg_open(fl, name, BOX, null, live, "x", ["w64"], [x]);
  emit_body(fl, x, ty, [], [val_new([arg], BOX)], null);
  Object.assign(fl, outer);
  return val_new([clo], BOX);
}

function emit_ctr(fl: File, x: Of<"Ctr">, ty: HTerm | null,
  at: Lay | null): Val {
  const [adt, u] = ctr_adt(fl, x, ty);
  if (u !== null) {
    return val_new([`${u}ull`], W32, true);
  }
  const flds = ctr_flds(fl.book, x.k, x.x);
  // A word type's constructor is its word: a Word's bits packed, a box
  // read, Nat's Succ one more (checked), Zero 0.
  if (WORDS[adt.k] !== undefined) {
    const vs = emit_each(fl, flds, null);
    const lay = WORDS[adt.k];
    if (vs.length === 1 && vs[0].ws.length > 1) {
      return val_new([`(${vs[0].ws.map((w, i) => `((u64)${w} << ${i})`)
        .join(" | ")})`], lay);
    }
    const ws = vs.map(val_word);
    const w = ws.length === 0 ? "0" : adt.k !== "Nat"
      ? `term_word(e, ${ws[0]})`
      : tpl(tpl_nat("ull", "nat_chk(e, $0 + 1)"), ws);
    return val_new([w], lay, /^\d/.test(w));
  }
  if (adt.k === "Array") {
    const vs = emit_each(fl, flds, null);
    return val_new([x.k === "ALeaf"
      ? arr_new(fl, "0", vs[0], lay_el(fl.book, adt.x[0]))
      : `blk_node(e, ${val_own(fl, vs[0])[0]}, ${val_own(fl, vs[1])[0]})`],
    BOX);
  }
  fl.hot.has(x.k) && facts_ctr(fl, fl.book.ctrs[x.k], adt.x);
  const pos = at ?? lay_of(fl.book, adt);
  // A folded call is a DAG: a static term emits once per layout.
  const seen = memo(fl.consts, JSON.stringify(pos), () => new Map());
  const got = seen.get(x);
  if (got !== undefined) {
    return got;
  }
  const lay = lay_box(pos) ? lay_node(fl.book, x.k) : pos;
  const arm = lay_arm(lay, x.k);
  const vs = emit_each(fl, flds, arm.fs.map((f) => f.lay));
  const ws = lay.ks.map((_, j) => j === 0 && lay.arms!.length > 1
    ? String(lay.arms!.indexOf(arm)) : "0");
  arm.fs.forEach((f, j) => val_to(fl, vs[j], f.lay).ws.forEach((w, n) => {
    ws[f.at + n] = w;
  }));
  const v = val_new(ws, lay, vs.every((f) => f.stat));
  const out = lay === pos ? v
    : val_new([ctr_build(fl, x.k, val_own(fl, v), v.stat)], BOX, v.stat);
  out.stat && seen.set(x, out);
  return out;
}

function emit_fold(fl: File, t: HTerm): HTerm | null {
  const s = term_strip(t);
  const r = memo(FOLDS, s, () => {
    if (term_const(s)) {
      return s;
    }
    const m = term_spine(fl, s);
    const it = m.t.$ === "Ref" ? intr_of(fl, m.t.k) : undefined;
    if (it === undefined) {
      const b = emit_unfold(fl, s);
      fl.fuel -= b === null ? 0 : term_nodes(fl, b);
      return b === null || term_any(fl, b, (y) => {
        if (y.$ === "App" || y.$ === "Ref") {
          emit_fold(fl, y);
        }
        return fl.fuel < 0;
      }) ? null : b;
    }
    const as = m.all.map((a) =>
      m.args.includes(a) ? emit_fold(fl, a) ?? a : a);
    return it.call === true ? null : as.every((a, i) => a === m.all[i]) ? s
      : as.reduce((f, x) => Bend.App(f, x), m.t as HTerm);
  });
  return r === s ? t : r;
}

function emit_unfold(fl: File, s: HTerm): HTerm | null {
  const m = term_spine(fl, s);
  const d = m.tld;
  if (m.t.$ !== "Ref" || d?.$ !== "Def" || d.h === undefined
    || m.all.length !== d.n
    || intr_of(fl, m.t.k) !== undefined || !flat_of(m.t.k)) {
    return null;
  }
  const fs = m.all.map((a) => m.args.includes(a) ? emit_fold(fl, a) ?? a : a);
  const walk = (ys: HTerm[]): HTerm | null => {
    let b = d.h as HTerm;
    let xs = ys;
    let hit = m.args.every((a) => term_const(fs[m.all.indexOf(a)]));
    for (let w = term_strip(b); xs.length > 0; w = term_strip(b)) {
      if (w.$ === "Lam") {
        b = w.f(xs[0]);
        xs = xs.slice(1);
        continue;
      }
      const c = w.$ === "Mat" ? term_strip(xs[0]) : null;
      if (c === null || c.$ !== "Ctr" || !term_const(c)) {
        return null;
      }
      const { arms, end } = mat_arms(w);
      const arm = arms.find(([k]) => k === c.k);
      if (arm === undefined && term_strip(end).$ === "Efq") {
        return null;
      }
      b = arm === undefined ? end : arm[1];
      xs = arm === undefined ? xs
        : [...ctr_flds(fl.book, c.k, c.x), ...xs.slice(1)];
      hit = true;
    }
    return !hit || term_any(fl, b, (y) => y.$ === "Lam" || mat_head(y))
      ? null : b;
  };
  const doms = tele_unbind(fl.book, d.T).doms;
  const bind = (i: number, ys: HTerm[]): HTerm => {
    const a = fs[i];
    if (i === fs.length) {
      return walk(ys) as HTerm;
    }
    if (!m.args.includes(m.all[i]) || term_const(a)
      || term_strip(a).$ === "Var") {
      return bind(i + 1, [...ys, a]);
    }
    return Bend.Let(["a"], [0], [Bend.Ann(a, doms[i][2])], (xs: HTerm[]) =>
      bind(i + 1, [...ys, xs[0]]), undefined, [Bend.Many()]);
  };
  return walk(fs) === null ? null : bind(0, []);
}

function emit_expr(fl: File, tm0: HTerm, ty0: HTerm | null,
  at: Lay | null): Val {
  let tm = tm0, tyA = ty0;
  for (;;) {
    const [x, ty] = ty_peel(tm, tyA);
    switch (x.$) {
      case "Var": return bind_pop(fl, x);
      case "Ref":
      case "App": {
        const got = emit_fold(fl, x);
        if (got !== null && got !== x) {
          const a = term_uses(fl, x);
          const b = term_uses(fl, got);
          fl.uses.forEach((bd, p) => {
            const n = bd.n - term_use(a, p) + term_use(b, p);
            n > 0 ? fl.uses.set(p, { ...bd, n })
              : (fl.uses.delete(p), val_sink(fl, bd.val));
          });
          tm = got;
          tyA = ty;
          continue;
        }
        const m = term_spine(fl, x);
        const ck = m.call;
        if (ck !== null && flat_call(fl, x)) {
          const dst = emit_dst(fl, sig_def(fl, ck.k).ret);
          emit_fuse(fl, ck, dst);
          return dst;
        }
        const eta = call_eta(fl, x);
        if (eta !== null) {
          tm = eta;
          tyA = ty;
          continue;
        }
        const g = m.t as Of<"Ref">;
        if (g.$ !== "Ref" && m.args.length === 0) {
          tm = m.h;
          tyA = ty;
          continue;
        }
        const tld = m.tld;
        const intr = intr_of(fl, g.k);
        if (intr !== undefined) {
          return emit_intr(fl, intr, x, ty);
        }
        if (tld?.$ === "ADT") {
          return emit_zero(fl, ty);
        }
        if (!def_foreign(tld)) {
          die(`a live call into the law ${g.k}`);
        }
        // A foreign def short of its continuation: an IO action awaiting it.
        return val_new([seg_clo(fl, seg_fid(g.k),
          emit_each(fl, m.args, m.args.map(() => BOX))
            .map((v) => val_box(fl, v)))], BOX);
      }
      case "Ctr": return emit_ctr(fl, x, ty, at);
      case "Let": {
        const o = term_open(x);
        if (let_live(fl, x)[0]) {
          const rest = fl.rest;
          fl.rest = [o.b, ...rest];
          emit_let(fl, x, o);
          fl.rest = rest;
        }
        tm = o.b;
        tyA = null;
        continue;
      }
      case "Lam": case "Mat": case "Efq":
        if (fun_live(fl.book, x, ty)) {
          return emit_clo(fl, x, ty);
        }
        tm = (x as Of<"Lam">).f(DUMMY);
        tyA = (ty_all(fl.book, ty) as HAll).B(DUMMY);
        continue;
      case "Hol": die("a hole value");
      default: return emit_zero(fl, ty);
    }
  }
}

function emit_zero(fl: File, ty: HTerm | null): Val {
  const lay = lay_of(fl.book, ty);
  return val_new(lay.ks.map(() => "0ull"), lay);
}

// A let's one value, emitted and bound over its body.
function emit_let(fl: File, x: HLet, o: { ps: Probe[]; b: HTerm }): void {
  const v = val_hold(fl, emit_expr(fl, x.v[0], null, null), x.k[0]);
  bind_uses(fl, o.ps[0], v, [o.b], ty_ann(x.v[0]) ?? die("an unannotated let"));
}

function emit_body(fl: File, tm0: HTerm, ty0: HTerm | null,
  ers0: HTerm[], args0: Val[], dst0: Dst): void {
  let tm = tm0, ty = ty0, ers = ers0, args = args0, dst = dst0;
  // Caller definitions saved by tail-fused calls, restored innermost-first
  // when the tail chain reaches a terminal.
  const restore: Bend.Name[] = [];
  const done = (): void => {
    while (restore.length > 0) {
      fl.def = restore.pop() as Bend.Name;
    }
  };
  const apply = (tail: BodyTail): void => {
    if (tail.def !== null) {
      restore.push(fl.def);
      fl.def = tail.def;
    }
    tm = tail.tm;
    ty = tail.ty;
    ers = tail.ers;
    args = tail.args;
    dst = tail.dst;
  };
  for (;;) {
    const [x, tyP] = ty_peel(tm, ty);
    ty = tyP;
    if (args.length === 0 && fun_live(fl.book, x, ty)) {
      emit_put(fl, dst, emit_clo(fl, x, ty));
      done();
      return;
    }
    const l = x.$ === "Let" || (args.length === 0 && x.$ !== "Lam")
      ? anf(fl, x, ty) : x;
    if (l !== x) {
      tm = l;
      continue;
    }
    switch (x.$) {
      case "Lam": {
        const all = ty_all(fl.book, ty) ?? die("an untyped binder");
        if (!quant_live(all.q)) {
          const t = ers[0] ?? Bend.Var(x.k, x.i);
          tm = x.f(t);
          ty = all.B(t);
          ers = ers.slice(1);
          continue;
        }
        const o = term_open(x);
        const v = val_hold(fl, val_to(fl, args[0], lay_of(fl.book, all.A)), x.k);
        bind_uses(fl, o.ps[0], v, [o.b], all.A);
        tm = o.b;
        ty = all.B(DUMMY);
        args = args.slice(1);
        continue;
      }
      case "Mat":
      case "Efq":
        emit_match(fl, x, ty, ers, args, dst);
        done();
        return;
      case "Let": {
        if (x.k.length >= 2
          || (call_kind(fl, x.v[0]) !== null && !flat_call(fl, x.v[0]))) {
          const tail = emit_fork(fl, x, ers);
          if (tail !== null) {
            apply(tail);
            continue;
          }
          done();
          return;
        }
        const o = term_open(x);
        fl.rest = [o.b];
        emit_let(fl, x, o);
        bind_dead(fl, [o.b]);
        tm = o.b;
        ty = null;
        args = [];
        continue;
      }
      default: {
        if (args.length > 0) {
          tm = term_eta(fl.book, x,
            ty ?? die("an untyped arm"), 1);
          continue;
        }
        fl.rest = [];
        const ck = call_kind(fl, x);
        if (ck === null) {
          const v = emit_expr(fl, x, ty, dst?.lay ?? fl.seg.ret);
          bind_dead(fl, []);
          emit_put(fl, dst, v);
          done();
          return;
        }
        const ret = sig_def(fl, ck.k).ret;
        const once = fl.sites.get(ck.k) === 1 && !ck.bang
          && !def_foreign(fl.book.tlds[ck.k])
          && (!lay_box(ret) || lay_box(fl.seg.ret));
        if (fl.seg.def !== ck.k && (flat_call(fl, x) || (dst === null && once))) {
          const tail = emit_fuse(fl, ck, dst, true);
          if (tail !== null) {
            apply(tail);
            continue;
          }
          done();
          return;
        }
        // A jump's returns must agree, or both be one word (a box holds a
        // word as is): a call whose return disagrees is a cut converted here.
        if (!lay_eq(fl.seg.ret, ret)
          && (fl.seg.ret.arms !== null || ret.arms !== null)) {
          const v = Bend.Ann(x, ty ?? die("an untyped cut"));
          tm = Bend.Let(["r"], [0], [v], (xs) => xs[0]);
          continue;
        }
        const cargs = emit_args(fl, ck, true);
        // A binding lent inside an argument and not used again dies before the
        // jump, as bind_dead ends it before a flat call returns. A word the
        // jump passes on stays with the callee.
        const passed = new Set(cargs);
        for (const [p, b] of [...fl.uses]) {
          if (!b.val.ws.some((w) => passed.has(w))) {
            fl.uses.delete(p);
            val_sink(fl, b.val);
          }
        }
        spare_flush(fl);
        emit_jump(fl, cargs, ck.k, ck.bang);
        done();
        return;
      }
    }
  }
}

// A fork: in parallel a join task and a kid per call, or, for one call (a
// cut), its continuation as the lane's task ahead of the jump; in sequence
// (the emitter wound back) one frame read in place by every step, each
// pushing its result, the last jumping into the joiner (a cut's one step
// is its continuation). What the parallel join holds (hold) every step
// holds too, so both paths open one joiner.
function emit_fork(fl: File, x: HLet, ers: HTerm[]): BodyTail | null {
  const o = term_open(x);
  const calls = x.v.map((v) => call_kind(fl, v) as Call);
  const fork = calls.length > 1;
  const name = seg_name(fl, "j");
  let hold: Probe[] = [];
  if (fork) {
    spare_flush(fl);
    fl.seg.fork = true;
    const uses = new Map(fl.uses);
    block(fl, "if (!seq) {", () => {
      const margs = calls.map((c, j) => {
        fl.rest = [...x.v.filter((_, i) => i !== j), o.b];
        return emit_args(fl, c, false, true);
      });
      const live = [...fl.uses].filter(([p, b]) =>
        !val_brw(fl, b.val) || rest_use(fl, [o.b], p) > 0);
      hold = live.map(([p]) => p);
      const caps = live.flatMap(([, b]) => b.val.ws);
      spare_flush(fl);
      const jn = emit_task(fl, seg_fid(name), calls.length, caps);
      const jt = `term_tsk(${seg_fid(name)}, ${jn})`;
      let idx = caps.length;
      calls.forEach((c, j) => {
        const fj = seg_fid(c.k);
        file_push(fl, `e.mem[${jn} + ${idx}] = term_tsk(${fj}, ${
          emit_task(fl, fj, 0, margs[j], jt, idx)});`);
        idx += sig_def(fl, c.k).ret.ks.length;
      });
      file_push(fl, `return ${jt};`);
    });
    fl.uses = uses;
  }
  const chain = calls.map(() => o.b);
  for (let j = calls.length - 2; j >= 0; j -= 1) {
    chain[j] = let_open([o.ps[j + 1]], [x.v[j + 1]], chain[j + 1]);
  }
  const rests = chain.map((c) => [...hold, c]);
  const pos = new Map<Probe, number>();
  let depth = 0;
  calls.forEach((c, i) => {
    fl.rest = [chain[i]];
    const cargs = emit_args(fl, c);
    const vs = i === 0 ? [...fl.uses]
      : [[o.ps[i - 1], fl.uses.get(o.ps[i - 1]) as Bind] as [Probe, Bind]];
    const kn = seg_name(fl, "k");
    spare_flush(fl);
    const ws = vs.flatMap(([p, b]) =>
      (pos.set(p, depth), depth += b.val.ws.length, b.val.ws));
    const frame = () => emit_frame(fl, ws, seg_fid(kn));
    if (fork) {
      frame();
    } else {
      emit_chain(fl, () => "seq", [frame, () => {
        file_push(fl, `WL_CONT = term_tsk(${seg_fid(kn)}, ${
          emit_task(fl, seg_fid(kn), 1, ws)});`);
        file_push(fl, `WL_IDX = ${ws.length};`);
      }]);
    }
    emit_jump(fl, cargs, c.k, !fork && c.bang);
    const last = i === calls.length - 1;
    const held = [...fl.uses].filter(([p]) => pos.has(p));
    const at = held.flatMap(([p, b]) => b.val.ws.map((_, j) =>
      (pos.get(p) as number) + j - (last ? 0 : depth)));
    const ret = sig_def(fl, c.k).ret;
    const rs = seg_open(fl, kn, fl.seg.ret, { pop: last ? depth : 0, at },
      held, o.ps[i].k, ret.ks, rests[i]);
    bind_uses(fl, o.ps[i], val_new(rs, ret), rests[i],
      ty_ann(x.v[i]) ?? die("an unannotated let"));
  });
  if (fork) {
    const live = [...fl.uses];
    if (live.map(([p]) => p.i).join() !== [...hold, ...o.ps].map((p) => p.i)
      .join()) {
      die("a fork's paths hold different values");
    }
    emit_jump(fl, live.flatMap(([, b]) => b.val.ws), name);
    seg_open(fl, name, fl.seg.ret, null, live, "", [], [o.b]);
  }
  return { tm: o.b, ty: null, ers, args: [], dst: null, def: null };
}

// A row is JS text; the C lane's F32 row is its bits (a NaN's payload
// has no JS number): a constant's own, an intrinsic's through f32_bits.
function emit_row(fl: File, t: HTerm, ty: HTerm | null): string | null {
  const k = ty_adt(fl.book, ty)?.k ?? "";
  if (ty !== null && WORDS[k] === undefined) {
    return null;
  }
  let s = term_strip(t);
  while (s.$ === "Lam") {
    s = term_strip(term_open(s).b);
  }
  s = emit_fold(fl, s) ?? s;
  const bits = k === "F32" && fl.decl !== "const";
  if (term_const(s)) {
    return bits ? String(Bend.u32_from_term(s, "F32")) : js_expr(fl, s, ty);
  }
  const m = term_spine(fl, s);
  const it = m.t.$ === "Ref" ? intr_of(fl, m.t.k) : undefined;
  if (typeof it?.JS !== "string" || TAB_BAD.test(it.JS)) {
    return null;
  }
  const xs = m.args.map((a) => emit_row(fl, a, null));
  const r = xs.includes(null) ? null : tpl(it.JS, xs as string[]);
  return r !== null && bits ? `f32_bits(${r})` : r;
}

function emit_tab(fl: File, rows: Chain, ty: HTerm): number | null {
  const ls = rows.map(([t]) => emit_row(fl, t, ty));
  if (ls.includes(null)) {
    return null;
  }
  const key = fl.decl === "const" ? ls.join(", ") : Function("f32_bits",
    "return [" + ls + "]")(Bend.f32_to_bits).map((v: number) => BigInt(v)
    + "ull").join(", ");
  const id = fl.tabs.get(key) ?? fl.tabs.size;
  if (!fl.facts_only) fl.tabs.set(key, id);
  return id;
}

// A Nat match's rows: Succ counted down its chain, each row a case or
// the level's default with its residual.
function emit_nats(x: HTerm): Chain {
  const ls: Chain = [];
  for (let m = x, n = 0; ; n++) {
    const { arms, end } = mat_arms(m);
    const { Zero, Succ } = Object.fromEntries(arms);
    ls.push([Zero ?? end, Zero ? null : n]);
    m = term_strip(Succ ?? end);
    if (Succ === undefined || m.$ !== "Mat") {
      return [...ls, [Succ ?? end, Succ ? n + 1 : n]];
    }
  }
}

// A word match's leaves: the bits each knows (32: a hit), their value, its
// arm, and the words it binds (none; the tail; a bit and its tail), and
// whether the leaf is the match's default (a hit is not). A default covers
// the deeper defaults and tail arms that are its instance (the flattener's
// substitution replayed): a literal compares whole.
function emit_lits(x: HTerm): Leaf[] {
  const ws: Leaf[] = [];
  const nodes = new Map<string, number>();
  const key = (t: HTerm): number => lay_key(t, true, nodes);
  const walk = (t: HTerm, j: number, n: number,
    cov: ((w: Of<"Ctr">) => HTerm) | null): void => {
    if (diagnostic_literals !== null) diagnostic_literals.word_nodes += 1;
    const h = mat_arms(t).arms[0]?.[1];
    if (h !== undefined && j === 32) {
      ws.push([h, j, n, 0, false]);
      return;
    }
    const { arms, end } = mat_arms(h ?? t);
    const e = h === undefined ? 1 : 2;
    const inst = (w: Of<"Ctr">): HTerm => (e === 1 ? [w] : w.x)
      .reduce((f, a) => Bend.term_apply(f, a), end);
    const w = Bend.Ctr("WCon", [probe("b"), probe("t")]) as Of<"Ctr">;
    const own = arms.length < 2 && (cov === null
      || key(cov(w)) !== key(inst(w)));
    const sub = own ? inst : cov;
    for (const [k, a] of arms) {
      walk(a, j + 1, n + (k === "True" ? 2 ** j : 0), sub && ((v) =>
        sub(Bend.Ctr("WCon", [Bend.Ctr(k, []), v]) as Of<"Ctr">)));
    }
    if (own) {
      ws.push([end, j, n, e, true]);
    }
  };
  walk(mat_arms(x).arms[0][1], 0, 0, null);
  if (diagnostic_literals !== null) diagnostic_literals.word_leaves += ws.length;
  return ws;
}

// A U32 table: the hits over half of 0..max, and one same row from every
// other leaf (a gap and the clamp read it).
function lits_rows(fl: File, ws: Leaf[], ty: HTerm): Chain | null {
  const hit = new Map(ws.flatMap(([h, j, n]) => j === 32 ? [[n, h]] : []));
  const out = ws.filter(([, j]) => j < 32);
  const rs = new Set(out.map(([o]) => emit_row(fl, o, ty)));
  const len = Math.max(-1, ...hit.keys()) + 1;
  return hit.size * 2 > len && rs.size === 1 ? [...Array(len + 1)]
    .map((_, i): Chain[number] => [hit.get(i) ?? out[0][0], null]) : null;
}

function lits_cond(w: string, j: number, n: number): string {
  return j === 32 ? `${w} == ${n}` : `(${w} & ${2 ** j - 1}) == ${n}`;
}

// A match arm body that is closed is the same function at every column the
// flattener duplicated it into. Emit its body once as a spin over its
// parameters and call that spin from each site. The hint (outer node spans
// and kinds, the innermost body's span, and the argument/result layouts) only
// narrows the candidate list; structural alpha-equality decides every reuse.
function arm_hint(h: HTerm): string {
  let t = term_force(h);
  let out = "";
  for (let i = 0; i < 3; i++) {
    const sp: any = (t as any).s;
    out += (sp !== undefined && sp.beg !== undefined
      ? sp.beg + ":" + sp.end : "?") + ":" + t.$ + ";";
    if (t.$ === "Ann") {
      t = term_force(t.x);
    } else if (t.$ === "Lam") {
      t = term_force(term_open(t).b);
    } else {
      break;
    }
  }
  const b = arm_inner(h, false);
  const sp: any = (b as any).s;
  return out + "|" + (sp !== undefined && sp.beg !== undefined
    ? sp.beg + ":" + sp.end : "?") + ":" + b.$;
}

function arm_eq(a: HTerm, b: HTerm): boolean {
  const ba = new Map<number, number>(), bb = new Map<number, number>();
  const fa = new Map<number, number>(), fb = new Map<number, number>();
  const seen = new WeakMap<object, WeakMap<object, Set<number>>>();
  const pending: (() => boolean)[] = [];
  let bindings = 0;
  const bind = (i: number, j: number, d: number): void => {
    ba.set(i, d); bb.set(j, d); bindings += 1;
  };
  const unbind = (i: number, j: number): void => {
    ba.delete(i); bb.delete(j); bindings += 1;
  };
  const same_var = (i: number, j: number, d: number): boolean => {
    const xb = ba.has(i), yb = bb.has(j);
    if (xb !== yb) return false;
    if (xb) return d - ba.get(i)! === d - bb.get(j)!;
    const xf = fa.get(i) ?? (fa.set(i, fa.size), fa.size - 1);
    const yf = fb.get(j) ?? (fb.set(j, fb.size), fb.size - 1);
    return xf === yf;
  };
  const q_eq = (qa: Bend.Quant | undefined, qb: Bend.Quant | undefined): boolean =>
    (qa === undefined ? "" : qa.$) === (qb === undefined ? "" : qb.$);
  const pair = (u: HTerm, v: HTerm, d: number): void => {
    pending.push(() => go(u, v, d));
  };
  const go = (u: HTerm, v: HTerm, d: number): boolean => {
    const x = term_force(u), y = term_force(v);
    if (x.$ !== y.$) return false;
    const sx = SUMS.get(x), sy = SUMS.get(y);
    if (sx !== undefined && sy !== undefined && sx.shape !== sy.shape) return false;
    const epoch = bindings;
    let ys = seen.get(x);
    if (ys === undefined) seen.set(x, ys = new WeakMap());
    let epochs = ys.get(y);
    if (epochs === undefined) ys.set(y, epochs = new Set());
    if (epochs.has(epoch)) return true;
    // Successful pairs can be reused while the binder maps stay unchanged.
    // Free-variable identities only gain entries during this comparison.
    pending.push(() => { if (bindings === epoch) epochs!.add(epoch); return true; });
    switch (x.$) {
      case "Var": return same_var(x.i, (y as Of<"Var">).i, d);
      case "Ref": {
        const yr = y as Of<"Ref">;
        return x.k === yr.k && (x.b === true) === (yr.b === true);
      }
      case "Lam": {
        const ya = y as Of<"Lam">;
        if (!q_eq(x.q, ya.q)) return false;
        const oa = term_open(x), ob = term_open(ya);
        bind(oa.ps[0].i, ob.ps[0].i, d);
        pending.push(() => { unbind(oa.ps[0].i, ob.ps[0].i); return true; });
        pair(oa.b, ob.b, d + 1);
        return true;
      }
      case "Let": {
        const ya = y as Of<"Let">;
        const oa = term_open(x), ob = term_open(ya);
        if (x.v.length !== ya.v.length || x.q.length !== ya.q.length) return false;
        if (x.q.some((q, i) => q.$ !== ya.q[i].$)) return false;
        pending.push(() => {
          oa.ps.forEach((p, j) => bind(p.i, ob.ps[j].i, d + j));
          pending.push(() => {
            oa.ps.forEach((p, j) => unbind(p.i, ob.ps[j].i));
            return true;
          });
          pair(oa.b, ob.b, d + oa.ps.length);
          return true;
        });
        for (let i = x.v.length - 1; i >= 0; i--) pair(x.v[i], ya.v[i], d);
        return true;
      }
      case "App": {
        const ya = y as Of<"App">;
        pair(x.x, ya.x, d); pair(x.f, ya.f, d); return true;
      }
      case "Ctr": {
        const yc = y as Of<"Ctr">;
        if (x.k !== yc.k || x.x.length !== yc.x.length) return false;
        for (let i = x.x.length - 1; i >= 0; i--) pair(x.x[i], yc.x[i], d);
        return true;
      }
      case "Mat": {
        const ym = y as Of<"Mat">;
        if (x.k !== ym.k) return false;
        pair(x.m, ym.m, d); pair(x.h, ym.h, d); return true;
      }
      case "Lit": return JSON.stringify(x.v) === JSON.stringify((y as Of<"Lit">).v);
      case "Ann": {
        const ya = y as Of<"Ann">;
        if (x.T !== ya.T) pair(x.T, ya.T, d);
        pair(x.x, ya.x, d); return true;
      }
      case "Rwt": {
        const yr = y as Of<"Rwt">;
        pair(x.f, yr.f, d); pair(x.p, yr.p, d); pair(x.e, yr.e, d); return true;
      }
      case "Eql": {
        const ye = y as Of<"Eql">;
        pair(x.T, ye.T, d); pair(x.b, ye.b, d); pair(x.a, ye.a, d); return true;
      }
      case "ADT": {
        const yd = y as Of<"ADT">;
        if (x.k !== yd.k || x.x.length !== yd.x.length || x.r.length !== yd.r.length
          || !yd.r.every((c) => x.r.includes(c))) return false;
        for (let i = x.x.length - 1; i >= 0; i--) pair(x.x[i], yd.x[i], d);
        return true;
      }
      case "Min": {
        const ym = y as Of<"Min">;
        pair(x.b, ym.b, d); pair(x.a, ym.a, d); return true;
      }
      case "Typ": pair(x.g, (y as Of<"Typ">).g, d); return true;
      case "Qua": return x.q.$ === (y as Of<"Qua">).q.$;
      case "Hol": return x.k === (y as Of<"Hol">).k;
      case "Sub": return false;
      case "All": {
        const ya = y as Of<"All">;
        if (JSON.stringify(x.q) !== JSON.stringify(ya.q)) return false;
        pending.push(() => {
          const key = -2 - d;
          const va = Bend.Var(x.k, key), vb = Bend.Var(ya.k, key);
          bind(key, key, d);
          pending.push(() => { unbind(key, key); return true; });
          pair(x.B(va), ya.B(vb), d + 1);
          return true;
        });
        pair(x.A, ya.A, d);
        return true;
      }
      case "Qnt": case "Rfl": case "Efq": return true;
      default: return false;
    }
  };
  pair(a, b, 0);
  for (let next = pending.pop(); next !== undefined; next = pending.pop()) {
    if (!next()) return false;
  }
  return true;
}

// The captures in the term's first-use order. A probe absent from fl.uses
// cannot be passed as a parameter; a missing capture selects inline emission,
// which keeps the name bound.
function capture_order(fl: File, h: HTerm, u: UMap): [Probe, Bind][] {
  const by_idx = new Map<number, [Probe, Bind]>();
  for (const e of fl.uses) by_idx.set(e[0].i, e);
  const out: [Probe, Bind][] = [];
  const seen = new Set<Captures>();
  const stack = [term_sum(fl, h).probes];
  while (stack.length > 0) {
    const part = stack.pop()!;
    if (part === null || seen.has(part)) continue;
    seen.add(part);
    if (typeof part === "number") {
      const entry = by_idx.get(part);
      if (entry !== undefined && use_get(u, part) > 0) out.push(entry);
    } else {
      for (let j = part.length - 1; j >= 0; j--) stack.push(part[j]);
    }
  }
  return out;
}

// A literal word match's default continuation is the same source body at
// every character column. The outer nodes carry the character pattern spans,
// so arm_hint puts the copies in different buckets; the innermost body span
// is stable and only narrows the candidates, as arm_eq still decides reuse.
function arm_body_hint(h: HTerm): string {
  const t = arm_inner(h, true);
  const sp = t.s;
  return (sp !== undefined && sp.beg !== undefined
    ? sp.beg + ":" + sp.end : "?") + ":" + t.$;
}

function emit_arm_shared(fl: File, h: HTerm, av: Val[], dst: Dst,
  def: boolean, lit = false): boolean {
  const diagnostic_before = DIAGNOSTICS ? performance.now() : 0;
  const u = term_uses(fl, h);
  const closed = u === USE0;
  if (!def && !closed) return false;
  // A shared arm is emitted as an ordinary C helper with only its explicit
  // parameters. WL_JMP uses the register bank declared for its segment, so
  // an arm that can transfer segments must stay in its owning segment.
  const summary = term_sum(fl, h);
  const has_segment_jump = summary.jump;
  if (has_segment_jump) {
    return false;
  }
  const caps = capture_order(fl, h, u);
  if ((u?.size ?? 0) > caps.length) return false;
  const capKs = caps.flatMap(([, b]) => b.val.lay.ks);
  const avKs = av.flatMap((v) => v.lay.ks);
  const lay = dst?.lay ?? fl.seg.ret;
  const base = [capKs.join("."), avKs.join("."), lay.ks.join("."),
    lay.arms === null ? "" : lay.arms.map((a) => a.k).join(",")].join("|");
  const hint = lit
    ? "lit|" + arm_body_hint(h) + "|" + base
    : arm_hint(h) + "|" + base;
  const bucket = hint + "|" + summary.shape;
  const reps = fl.armHints.get(bucket) ?? [];
  for (const rep of reps) {
    if (rep.ks.length === capKs.length + avKs.length
      && rep.caps.length === caps.length && arm_eq(rep.term, h)) {
      if (fl.armBusy.has(rep.name)) return false;
      const capWs = caps.flatMap(([p, b]) => {
        const use = term_use(u, p);
        fl.uses.set(p, { ...b, n: b.n - use + 1 });
        return val_own(fl, bind_pop(fl, p));
      });
      emit_arm_call(fl, rep, capWs, av, dst);
      return true;
    }
  }
  const name = seg_ref(fl, `${fl.unit}arm_${fl.armSeq++}`);
  const ks = [...capKs, ...avKs];
  const rec: ArmRep = { term: h, name, lay, ks, caps: caps.map(([p]) => p) };
  reps.push(rec);
  fl.armHints.set(bucket, reps);
  fl.armBusy.add(name);
  const outer = { seg: fl.seg, uses: fl.uses, spares: fl.spares,
    tab: fl.tab, rest: fl.rest, fresh: fl.fresh, brwl: fl.brwl };
  fl.fresh = new Map();
  fl.brwl = new Map();
  const ts = ks.map(() => name_local(fl, "a"));
  const seg = seg_new(name, lay, ts, ks);
  Object.assign(fl, { seg, spares: [], tab: 2, rest: [],
    uses: new Map() });
  let at = 0;
  for (const [p, b] of caps) {
    const w = val_new(ts.slice(at, at + b.val.lay.ks.length), b.val.lay);
    at += b.val.lay.ks.length;
    bind_uses(fl, p, w, [h], b.A, false);
  }
  const aparams = av.map((v) => {
    const w = val_new(ts.slice(at, at + v.lay.ks.length), v.lay);
    at += v.lay.ks.length;
    return w;
  });
  const d = val_new(lay.ks.map(() => name_local(fl, "v")), lay);
  emit_body(fl, h, null, [], aparams, d);
  const body = fl.facts_only ? "" : [`${seg.lines.length < SPIN_FAR ? "INLINE" : "FAR"} Term ${name}(Env e, THR Term* o${
      seg.ks.map((k, i) => `, ${lay_c(k)} r${i}`).join("")}) {`,
    "  u32 wpoll = 0;",
    ...d.ws.map((v, j) => `  ${lay_c(lay.ks[j])} ${v} = 0;`),
    ...seg_take(seg).map((l) => "  " + l),
    "  WL_SPIN", ...seg.lines, "  break;", "  }",
    ...d.ws.map((v, j) => `  o[${j}] = ${v};`),
    "  return 1;", "}"].join("\n");
  fl.spins.push([name, body, seg.refs, seg.cids]);
  Object.assign(fl, outer);
  fl.armBusy.delete(name);
  diagnostic("spin.emit", { kind: "arm", name: fl.def, unit: fl.unit, helper: name,
    layout_key: base, erased_key: null, body_key: hint,
    duration_ms: performance.now() - diagnostic_before, lines: seg.lines.length });
  const capWs = caps.flatMap(([p, b]) => {
    const use = term_use(u, p);
    fl.uses.set(p, { ...b, n: b.n - use + 1 });
    return val_own(fl, bind_pop(fl, p));
  });
  emit_arm_call(fl, rec, capWs, av, dst);
  return true;
}

function emit_arm_call(fl: File,
  ent: { name: string; lay: Lay; ks: Kind[] }, capWs: string[],
  av: Val[], dst: Dst): void {
  seg_ref(fl, ent.name);
  const ws = [...capWs, ...av.flatMap((v) => val_own(fl, v))];
  const o = name_local(fl, "o");
  file_push(fl, `Term ${o}[${ent.lay.ks.length}];`);
  block(fl, `if (${ent.name}(${["e", o, ...ws].join(", ")}) == 0) {`,
    () => file_push(fl, "return 0;"));
  emit_put(fl, dst, val_new(ent.lay.ks.map((_, j) => `${o}[${j}]`), ent.lay));
}

function emit_match(fl: File, x: Of<"Mat"> | Of<"Efq">,
  ty: HTerm | null, ers: HTerm[], args: Val[], dst: Dst): void {
  if (x.$ === "Efq") {
    return emit_stuck(fl);
  }
  const rest = args.slice(1);
  const all = ty_all(fl.book, ty) ?? die("an untyped match");
  const adt = adt_of(fl.book, all.A);
  const word = WORDS[adt.k] === W32;
  const lay = word ? lay_node(fl.book, adt.k) : lay_of(fl.book, all.A);
  const u = val_hold(fl, val_to(fl, args[0], word ? W32 : lay), "s");
  const ret = all.B(DUMMY);
  const ls = adt.k === "Nat" ? emit_nats(x) : null;
  const ws = word ? emit_lits(x) : null;
  const tb = ls ?? (adt.k === "U32" ? lits_rows(fl, ws!, ret) : null);
  const id = tb === null ? null : emit_tab(fl, tb, ret);
  if (id !== null) {
    bind_dead(fl, []);
    return emit_put(fl, dst, val_new(
      [`TAB_AT(${fl.unit}TAB_${id}, ${u.ws[0]}, ${tb!.length - 1})`],
      lay_of(fl.book, ret)));
  }
  const sw = u.ws[0];
  const total = Bend.book_adt(fl.book, adt, Bend.Emp()).c.length;
  const { arms, end } = mat_arms(x);
  const lv: Level[] = ls !== null
    ? ls.map(([h, n], i): Level => [`${sw} == ${i}`, h, () =>
      n === null ? [] : [val_new([`(${sw} - ${n})`], lay)]])
    : ws !== null
    ? ws.map(([h, j, n, e, d]): Level => [lits_cond(sw, j, n), h, () => {
      let v = val_new(lay.ks.map((_, i) => `((${sw} >> ${i}) & 1)`),
        lay.arms![0].fs[0].lay);
      for (let i = 0; i < j; i++) {
        v = val_field(v, v.lay.arms![0].fs[1]);
      }
      return e === 1 ? [v]
        : v.lay.arms![0].fs.slice(0, e).map((f) => val_field(v, f));
    }, d])
    : arms.map(([k, h]): Level => {
      if (adt.k === "Array") {
        const el = lay_el(fl.book, adt.x[0]);
        return [`blk_cls(${sw}) ${k === "ALeaf" ? "==" : "!="} ${
          lay_arr(el).lgs}`, h, () => (val_own(fl, u), k === "ALeaf"
          ? [arr_leaf(fl, sw, el)]
          : emit_hold(fl, [0, 1].map((hi) => `blk_half(e, ${sw}, ${hi})`),
            "h").map((w) => val_new([w], BOX)))];
      }
      if (lay_box(lay)) {
        if (!fl.facts_only) fl.seg.cids.set(k, lay_node(fl.book, k).ks.length);
        return [`term_aux(${sw}) == ${cid_mac(k)}`, h,
          () => node_fields(fl, sw, lay_node(fl.book, k), true)];
      }
      const arm = lay_arm(lay, k);
      return [`${sw} == ${lay.arms!.indexOf(arm)}`, h,
        () => arm.fs.map((f) => val_field(u, f))];
    });
  // A match over IO.OP keeps its default: a foreign request is refused.
  if (ls === null && ws === null && (arms.length < total
    || adt.k === "IO.OP")) {
    lv.push(["", end, () => [u]]);
  }
  const spares = fl.spares;
  const arms2 = lv.map(([, h, fs, lit], i) => () => {
    fl.spares = spares.slice();
    const outer = { seg: fl.seg, tab: fl.tab, uses: new Map(fl.uses) };
    bind_dead(fl, [h]);
    const av = [...fs(), ...rest];
    const def = lit === true || (i === lv.length - 1 && lv[i][0] === "");
    if (!emit_arm_shared(fl, h, av, dst, def, lit === true)) {
      emit_body(fl, h, null, ers, av, dst);
    }
    if (dst !== null) {
      spare_flush(fl);
    }
    fl.spares = dst === null ? spares : [];
    Object.assign(fl, outer);
  });
  emit_chain(fl, (i) => lv[i][0], arms2);
}

function emit_stuck(fl: File): void {
  file_push(fl, "err_post(e.mem, ERR_TAGS);");
  file_push(fl, "return 0;");
}

function emit_chain(fl: File, cond: (i: number) => string,
  bodies: (() => void)[]): void {
  if (bodies.length === 1) {
    return bodies[0]();
  }
  bodies.forEach((body, i) => {
    if (i === bodies.length - 1) {
      file_push(fl, "} else {");
    } else {
      file_push(fl, `${i === 0 ? "if" : "} else if"} (${cond(i)}) {`);
    }
    fl.tab += 1;
    body();
    fl.tab -= 1;
  });
  file_push(fl, "}");
}

// Compile
// =======

function compile_def(fl: File, k: Bend.Name, tld: Def): void {
  const diagnostic_before = performance.now();
  diagnostic("definition.begin", { name: k, segments: fl.segs.length });
  if (DIAGNOSTICS) diagnostic_literals = { word_leaves: 0, word_nodes: 0 };
  Object.assign(fl, { fresh: new Map(), brwl: new Map(), rest: [] });
  memo_gc();
  diagnostic_stage("definition.open", { name: k });
  const vals = emit_open(fl, k);
  fl.segs.push(fl.seg);
  diagnostic_stage("definition.body", { name: k });
  emit_body(fl, tld.h as HTerm, tld.T, [], vals, null);
  diagnostic("definition.end", { name: k, duration_ms: performance.now() - diagnostic_before,
    segments: fl.segs.length, spins: fl.spins.length, tables: fl.tabs.size,
    image_words: fl.unit === "" ? fl.img.length
      : [...fl.statics.values()].reduce((n, words) => n + words.length, 0),
    absent_reads: diagnostic_facts === null ? 0 : [...diagnostic_facts.reads.values()].filter(v => !v).length,
    reads: diagnostic_facts?.reads.size ?? 0, writes: diagnostic_facts?.wrote.size ?? 0, lend: fl.lend.size, file_maps: { fresh: fl.fresh.size, uses: fl.uses.size,
      brwl: fl.brwl.size, cids: fl.cids.size, tabs: fl.tabs.size, spun: fl.spun.size,
      clos: fl.clos.size, lits: fl.lits.size, consts: fl.consts.size } });
  diagnostic("term.summary", { name: k, nodes: SUMS.size, shapes: SHAPES.size });
  if (diagnostic_literals !== null) {
    diagnostic("literal.columns", { name: k, ...diagnostic_literals,
      string_column_nodes: diagnostic_columns.get(k) ?? 0 });
    diagnostic_literals = null;
  }
}

function compile_reqs(fl: File, defs: [Bend.Name, Def][]): void {
  const seen = new Set<string>();
  fl.spares = [];
  for (const [k, tld] of defs) {
    const ns = k.slice(0, k.length - LOCAL.get(k)!.length);
    const own = ns === "" ? []
      : Object.keys(fl.book.ctrs).filter((c) => c.startsWith(ns));
    const macs = own.map((c) =>
      [cid_mac(c.slice(ns.length)), cid_mac(c)]);
    for (const [m, g] of macs) {
      fl.reqs += `#pragma push_macro("${m}")\n#define ${m} ${g}\n`;
    }
    fl.reqs += eff_src(tld.i!.find((x) => x.endsWith(".c"))
      ?? die("no .c import: " + k), seen);
    for (const [m] of macs) {
      fl.reqs += `#pragma pop_macro("${m}")\n`;
    }
    const qp = [...sig_def(fl, k).live.map(([, n]) => n), "k"].map((n) =>
      name_local(fl, n));
    fl.seg = seg_new(k, BOX, qp);
    fl.segs.push(fl.seg);
    for (const c of own) fl.seg.cids.set(c, lay_node(fl.book, c).ks.length);
    file_push(fl, `r0 = ${ctr_build(fl, k, qp)};`);
    fl.seg.cids.set(k, qp.length);
    file_push(fl, "WL_RETN(1);");
  }
}

const TABLES = ["CID_ARITY_T", "CID_HOT_T", "FID_ARITY_T", "FID_FLAG_T", "FID_RESW_T"];

// The datatypes whose constructors the runtime or the elaborator lays itself.
const RUNTIME_ADTS = ["Sigma", "String", "Word.Con", "IO.OP", "Result",
  "Maybe", "Bool", "Unit", "List"];

// The compiler knows base.bend's types by their names alone, and applies
// a closure through CLO_APPLY, a def it synthesizes. SYNTH is the name no
// file may declare; OWNED adds the types a file without `import Base` may
// declare as its own, which check and run, and which the emitters, whose
// native shape would not fit, refuse.
export const SYNTH = [CLO_APPLY];
const OWNED = [...SYNTH, "IO", ...RUNTIME_ADTS, ...Object.keys(OPTIMIZED)];

export function book_owned(src: Bend.Book, ks = OWNED): void {
  for (const k of ks) {
    if (src.tlds[k] !== undefined && src.tlds[k].b !== true) {
      die(k + " is a name the compiler encodes itself: name yours apart");
    }
  }
}

export function check_id_limit(namespace: string, count: number,
  limit: number): void {
  diagnostic("tables.ids", { namespace, count, limit });
  if (count > limit) {
    die(namespace + ": " + String(count) + " over " + String(limit));
  }
}

function compile_tables(fl: File, entries: Seg[], show: Show | null, image_words = fl.img.length): string[] {
  const defs: string[] = [];
  const cids = new Map<string, number>();
  const add = (k: string, arity: number): void => {
    if (!cids.has(k)) cids.set(k, arity);
  };
  for (const seg of entries) {
    for (const [k, arity] of seg.cids) add(k, arity);
  }
  // A spin body is emitted as a function rather than as a WL case, so its
  // segment is not one of `entries`. The constructor references in that body
  // still appear in the emitted C, so their CID macros must be defined here.
  for (const spin of fl.spins) {
    for (const [k, arity] of spin[3]) add(k, arity);
  }
  if (show !== null) {
    for (const c of show.cells) {
      if (typeof c === "string") add(c, lay_node(fl.book, c).ks.length);
    }
  }
  for (const a of RUNTIME_ADTS) {
    const tld = fl.book.tlds[a];
    if (tld !== undefined && tld.$ === "ADT") {
      for (const c of tld.c) add(c.k, lay_node(fl.book, c.k).ks.length);
    }
  }
  const ordered_cids = [...cids].sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
  cids.clear();
  for (const [name, arity] of ordered_cids) cids.set(name, arity);
  check_id_limit("CID", cids.size, 1 << 20);
  check_id_limit("FID live segments", entries.length - 2, (1 << 20) - 4);
  for (const ms of [[...cids.keys()].map(cid_mac),
    [...entries.map((s) => s.fid), "FID_EXIT", "FID_ENTER"]]) {
    const seen = new Set<string>();
    const dup = [...ms, ...TABLES].find((m) => seen.has(m) || !seen.add(m));
    if (dup !== undefined) {
      die("two names mangle to " + dup);
    }
    defs.push(...ms.map((m, i) => `#define ${m} ${i}`));
  }
  const table = (nm: string, vals: number[]) => {
    if (vals.some((v) => v > 255)) {
      die("an arity over 255");
    }
    defs.push(`CONSTV u8 ${nm}[] = { ${vals.join(", ")} };`);
  };
  table("FID_ARITY_T", entries.map((s) => s.params.length));
  // A segment may fork (or bang) when it, or one it reaches, does; a
  // closure apply reaches every closure.
  const forky = new Set(fl.segs.filter((s) => s.fork).map((s) => s.fid));
  for (let n = -1; n !== forky.size;) {
    n = forky.size;
    for (const s of [...fl.segs, { fid: "FID_CLO_APPLY", refs: fl.clos }]) {
      if (!forky.has(s.fid) && [...s.refs].some((r) => forky.has(r))) {
        forky.add(s.fid);
      }
    }
  }
  table("FID_FLAG_T", entries.map((s) => Number(fl.bangs.has(s.def))
    | Number(!forky.has(s.fid)) << 1));
  table("FID_RESW_T", entries.map((s) =>
    s.frame === null ? 0 : s.params.length - s.frame.at.length));
  table("CID_ARITY_T", [...cids.values()]);
  table("CID_HOT_T", [...cids.keys()].map((k) => Number(fl.hot.has(k))));
  fl.cids = cids;
  defs.push(`#define STAT_LEN ${image_words}`, "");
  // One bank for both lanes, as wide as the widest segment or return; rp
  // pads the host's twelfth slot so rax stays free for the tail call.
  const resw = Math.max(...entries.map((s) => s.ret.ks.length));
  const n = Math.max(resw, ...entries.filter((s) => s.frame === null)
    .map((s) => s.params.length));
  const rs = [...Array(n).keys()].map((i) => "r" + i);
  const ws = n > 6 ? [...rs.slice(0, 6), "rp", ...rs.slice(6)] : rs;
  // a ladder: a fallthrough switch's phi cascade costs clang O(n^2) to build
  const load = rs.map((r, i) =>
    `    if ((N) <= ${i}) break; ${r} = e.mem[(A) + ${i}]; \\\n`).join("");
  const last = rs.map((r, i) =>
    `    case ${i}: ${r} = (X); \\\n      break; \\\n`).join("");
  defs.push(`#define WL_RESW ${resw}`, `#define BANGS   ${fl.bangs.size}`, "",
  `#define WL_BANK Term ${ws.join(", ")};`, "",
  `#define WL_LOAD(A, N) \\\n  do { \\\n${load}  } while (0);`, "",
  `#define WL_LAST(X) \\\n  switch (war) { \\\n${last}  }`, "",
  `#define WL_SAVE(V) ${rs.slice(0, resw).map((r, j) =>
    `(V)[${j}] = ${r};`).join(" ")}`, "",
  `#define WL_TAKE(V) ${rs.slice(0, resw).map((r, j) =>
    `${r} = (V)[${j}];`).join(" ")}`, "",
  `#define WL_SIG Env e, Stk sp, u32 seq, u32 rn, ${ws.map((w) =>
    "Term " + w).join(", ")}`, "", `#define WL_ALL e, sp, seq, rn, ${ws
    .join(", ")}`, "",
  `#define WL_TABLE ${entries.map((s) => `WL_X(${s.fid})`).join(" ")}`
    + " WL_X(FID_EXIT)");
  return defs;
}

function compile_segs(fl: File): string {
  diagnostic("segments.begin", { segments: fl.segs.length });
  return diagnostic_join("segments.all", fl.segs.map((seg) => {
    const out = [`  WL_CASE(${seg.fid})`, "  {",
      ...seg_take(seg).map((l) => "    " + l),
      "    WL_OPEN", ...seg.spin ? ["    WL_SPIN"] : [],
      ...seg.lines, ...seg.spin ? ["    WL_SPUN"] : [], "  }}"];
    return diagnostic_join("segments." + seg.fid,
      seg.host ? ["#if !DEVICE", ...out, "#endif"] : out, "\n");
  }), "\n\n");
}

function file_reach(fl: File, from: Iterable<string>): Set<string> {
  const refs = new Map<string, Set<string>>();
  for (const seg of fl.segs) refs.set(seg.fid, seg.refs);
  for (const spin of fl.spins) refs.set(spin[0], spin[2]);
  const live = new Set<string>();
  const queue = [...from];
  while (queue.length > 0) {
    const fid = queue.pop()!;
    if (live.has(fid)) continue;
    live.add(fid);
    for (const ref of refs.get(fid) ?? []) queue.push(ref);
  }
  return live;
}

// Compilation consumes checked bodies and keeps parsed bodies needed by types.
export function compile_book(book: Bend.Book, workspace?: string): string {
  const chunks: string[] = [];
  compile_book_to(book, chunk => chunks.push(chunk), workspace);
  return chunks.join("");
}

export function compiler_identity(): string {
  const Store = require("./store.ts") as typeof import("./store.ts");
  const files: URL[] = [];
  const walk = (directory: URL): void => {
    for (const name of fs.readdirSync(directory).sort()) {
      const file = new URL(name, directory);
      if (fs.statSync(file).isDirectory()) {
        if (directory.pathname !== new URL("./", import.meta.url).pathname || name === "effs") {
          walk(new URL(name + "/", directory));
        }
      } else if (/\.(ts|bend|js)$/.test(name) || (directory.pathname !== new URL("./", import.meta.url).pathname && name.endsWith(".c"))) {
        files.push(file);
      }
    }
  };
  walk(new URL("./", import.meta.url));
  return Store.compiler_identity(files);
}

function checked_writer(book: Bend.Book, workspace?: string): import("./store.ts").CheckedWriter {
  const Store = require("./store.ts") as typeof import("./store.ts");
  const source_inputs = new Map(SOURCE_FILES.get(book) ?? []);
  const inputs = [...source_inputs].sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0).map(([path, namespace]) =>
    ({ path, namespace, sha256: Store.file_digest(path) }));
  const writer = new Store.CheckedWriter(compiler_identity(), workspace, inputs, diagnostic);
  diagnostic("store.begin", { directory: writer.directory, compiler: writer.compiler });
  return writer;
}

export function compile_book_to(book: Bend.Book, write: (chunk: string) => void, workspace?: string): void {
  const writer = checked_writer(book, workspace);
  try { compile_stored(book, writer, write); }
  finally { writer.remove(); }
}

type StoredHeader = {
  book: Bend.Book;
  sources: [Bend.Name, { refs: Bend.Name[]; deps: Bend.Name[]; flat: boolean }][];
  claims: [Bend.Name, Bend.Name[]][];
  sites: [Bend.Name, number][];
  bangs: Bend.Name[];
  local: [Bend.Name, string][];
  masks: [Bend.Name, boolean[]][];
  show: Show | null;
  wide: boolean;
};

// The content identity of each header entry, from the decoded header that the
// workers read.
function header_entries(decoded: StoredHeader, timing: Record<string, number> = {}): import("./store.ts").Entries {
  const Store = require("./store.ts") as typeof import("./store.ts");
  const book = decoded.book, claims = new Map(decoded.claims);
  const each = <T>(kind: string, values: Record<string, T>): Record<string, string> => {
    const begin = performance.now();
    const out = Object.fromEntries(Object.entries(values).map(([k, v]) => [k, Store.content_digest(v)]));
    timing[kind + "_ms"] = performance.now() - begin;
    return out;
  };
  const sorted = (names: Iterable<string>): string[] => [...names].sort();
  const begin = performance.now();
  const entries: import("./store.ts").Entries = { tld: each("tld", book.tlds), ctr: each("ctr", book.ctrs),
    src: Object.fromEntries(decoded.sources.map(([k, src]) => [k, JSON.stringify([sorted(src.refs),
      sorted(src.deps), src.flat, sorted(claims.get(k) ?? [])])])),
    sites: Object.fromEntries(decoded.sites), masks: Object.fromEntries(decoded.masks),
    local: Object.fromEntries(decoded.local), bangs: sorted(decoded.bangs),
    field: { order: Store.content_digest(book.order), hols: String(book.hols), open: String(book.open),
      tmps: Store.content_digest(book.tmps) },
    show: Store.content_digest(decoded.show), wide: decoded.wide };
  timing.other_ms = performance.now() - begin - (timing.tld_ms ?? 0) - (timing.ctr_ms ?? 0);
  return entries;
}

function prepare_store(cb: Carb, writer: import("./store.ts").CheckedWriter, entries_wanted: boolean,
  show: Show | null): { reader: import("./store.ts").CheckedReader; show: Show | null; wide: boolean } {
  const begin = performance.now();
  const tlds = Object.fromEntries(Object.entries(cb.book.tlds).map(([k, tld]) => {
    if (tld.$ !== "Def") return [k, tld];
    const { h, e, ...header } = tld as Def;
    return [k, header];
  }));
  const header: StoredHeader = { book: { ...cb.book, tlds },
    sources: [...SRCS].map(([k, src]) => [k,
      { refs: [...src.refs], deps: [...src.deps], flat: src.flat }]),
    claims: Object.entries(cb.book.tlds).flatMap(([k, tld]) => {
      const claims = CLAIM_SRCS.get(tld)?.claims;
      return claims === undefined ? [] : [[k, [...claims]] as [Bend.Name, Bend.Name[]]];
    }),
    sites: [...cb.sites], bangs: [...cb.bangs], local: [...LOCAL],
    masks: done_defs(cb).map(([k]) => [k, brw_mask(cb, k)]), show,
    wide: [...cb.bangs].some((k) => sig_def(cb, k).live.some(([, , A]) => ty_clo(cb.book, A))) };
  const stored = writer.seal(header);
  const decoded = stored.reader.header<StoredHeader>();
  if (entries_wanted) {
    const entries_begin = performance.now();
    const timing: Record<string, number> = {};
    const entries = header_entries(decoded, timing);
    stored.index = writer.attach(stored.index, entries);
    diagnostic("store.entries", { duration_ms: performance.now() - entries_begin, ...timing,
      definitions: Object.keys(entries.tld).length, constructors: Object.keys(entries.ctr).length });
  }
  restore_header(cb, stored.reader, decoded);
  diagnostic("store.end", { directory: writer.directory,
    duration_ms: performance.now() - begin, bytes: stored.bytes,
    bodies: stored.index.bodies.length, header_bytes: stored.index.header.bytes,
    tables_bytes: stored.index.tables.bytes,
    input_manifest_sha256: stored.index.input_manifest_sha256,
    program_sha256: stored.index.program_sha256 });
  return { reader: stored.reader, show: decoded.show, wide: decoded.wide };
}

type Prepared = { cb: Carb; stored: import("./store.ts").CheckedReader;
  directory: string; show: Show | null; wide: boolean; graph?: Map<string, Set<string>> };

function restore_header(cb: Carb, reader: import("./store.ts").CheckedReader, decoded: StoredHeader): void {
  const book = decoded.book;
  SRCS.clear();
  for (const [k, src] of decoded.sources) SRCS.set(k,
    { refs: new Set(src.refs), deps: new Set(src.deps), flat: src.flat });
  for (const [k, claims] of decoded.claims) {
    const src = SRCS.get(k) ?? { refs: new Set(), deps: new Set(), flat: false };
    src.claims = new Set(claims);
    CLAIM_SRCS.set(book.tlds[k], src);
  }
  LOCAL.clear();
  for (const [k, name] of decoded.local) LOCAL.set(k, name);
  cb.sites = new Map(decoded.sites);
  cb.bangs = new Set(decoded.bangs);
  cb.masks = new Map(decoded.masks);
  for (const [k, tld] of Object.entries(book.tlds)) {
    if (tld.$ === "Def" && reader.has(k)) {
      Object.defineProperty(tld, "h", { get: () => reader.body(k) });
    }
  }
  Object.assign(cb.src, book);
  cb.book = cb.src;
  [SIGS, BRWS, NODES, LAYS, CYCLES].forEach(m => m.clear());
}

function open_checked(directory: string): Prepared {
  const Store = require("./store.ts") as typeof import("./store.ts");
  [TELES, SRCS, NODES, LAYS, CYCLES, FLATS, SIGS, BRWS].forEach(map => map.clear());
  LAY_KEY_NODES.clear(); LAY_KEY_NEXT = 0; memo_gc();
  const stored = new Store.CheckedReader(directory, compiler_identity(), diagnostic);
  const decoded = stored.header<StoredHeader>(), book = decoded.book;
  const cb: Carb = { src: book, book, bangs: new Set(), sites: new Map(),
    own: new Set(), hot: new Set(), stat: new Set(), lend: new Set() };
  restore_header(cb, stored, decoded);
  const summary = JSON.parse(fs.readFileSync(directory + "/program.json", "utf8"));
  if (summary.program !== stored.index.program_sha256) die("Checked program summary differs");
  diagnostic_columns.clear();
  for (const [name, nodes] of summary.literal_columns) diagnostic_columns.set(name, nodes);
  return { cb, stored, directory, show: decoded.show, wide: decoded.wide };
}

export function prepare_book(book: Bend.Book, workspace?: string): string {
  const prepare_started = DIAGNOSTICS ? performance.now() : 0;
  const writer = checked_writer(book, workspace);
  try {
    diagnostic("book.prepare.begin", { definitions: Object.keys(book.tlds).length });
    prepare_checked(book, writer, true);
  } catch (error) {
    writer.remove();
    diagnostic("book.prepare.failed", { duration_ms: DIAGNOSTICS
      ? performance.now() - prepare_started : undefined });
    throw error;
  }
  diagnostic("book.prepare.end", { duration_ms: DIAGNOSTICS
    ? performance.now() - prepare_started : undefined });
  return writer.directory;
}

export function unit_emitter(directory: string,
  inputs?: (value: import("./store.ts").BodyInput[], reads: HeaderReads) => void): Fact.Emit<Unit> {
  const context = open_checked(directory), emit = checked_emitter(context, inputs);
  const names = new Map(done_defs(context.cb).map(([name]) => [seg_fid(name), name]));
  track_header(context.cb);
  return (name, facts_only, initial, record) => {
    const result = emit(seg_fid(name), facts_only, initial, record);
    return { ...result, refs: new Set([...result.refs].flatMap(fid => names.has(fid) ? [names.get(fid)!] : [])) };
  };
}

function copy_tree(source: string, destination: string): void {
  fs.mkdirSync(destination);
  for (const entry of fs.readdirSync(source, { withFileTypes: true })) {
    const from = path.join(source, entry.name), to = path.join(destination, entry.name);
    if (entry.isDirectory()) copy_tree(from, to); else fs.copyFileSync(from, to);
  }
}

export async function compile_checked_to(directory: string, write: (chunk: string) => void,
  executor: Parameters<typeof Fact.solve_async<Unit>>[1]): Promise<void> {
  const program = compilation(open_checked(directory), write), request = program.next();
  const solved = await Fact.solve_async<Unit>(request.value!, executor);
  program.next(solved);
}

function compile_stored(book: Bend.Book, writer: import("./store.ts").CheckedWriter, write: (chunk: string) => void): void {
  const program = compilation(prepare_checked(book, writer, false), write), request = program.next();
  const solved = Fact.solve<Unit>({ ...request.value! });
  program.next(solved);
}

function prepare_checked(book: Bend.Book, writer: import("./store.ts").CheckedWriter, entries: boolean): Prepared {
  diagnostic_columns.clear();
  diagnostic("book.begin", { definitions: Object.keys(book.tlds).length });
  diagnostic("carb.begin");
  const cb = carb_book(book, ["main", ...RUNTIME_ADTS], writer);
  diagnostic("carb.end", { sources: SRCS.size });
  diagnostic_stage("show.begin");
  let show = show_main(book);
  diagnostic("show.end");
  const live_types = v_live(cb);
  v_drop(cb, live_types);
  book.tmps = Object.create(null);
  cb.book.tmps = book.tmps;
  const prepared = prepare_store(cb, writer, entries, show);
  const stored = prepared.reader, wide = prepared.wide;
  show = prepared.show;
  memo_gc();
  collect_full();
  diagnostic("checker.release", { type_definitions: live_types.size });
  diagnostic_heap("checker.release");
  const graph = stored.dependencies();
  for (const [name, source] of SRCS) {
    const refs = graph.get(name)!;
    for (const ref of source.refs) if (graph.has(ref)) refs.add(ref);
    for (const ref of source.claims ?? []) if (graph.has(ref)) refs.add(ref);
  }
  fs.writeFileSync(writer.directory + "/program.json", JSON.stringify({
    program: stored.index.program_sha256, graph: [...graph].map(([name, refs]) => [name, [...refs]]),
    literal_columns: [...diagnostic_columns] }));
  memo_gc(); collect_full();
  return { cb, stored, directory: writer.directory, show, wide, graph };
}

function checked_emitter(context: Prepared,
  inputs?: (value: import("./store.ts").BodyInput[], reads: HeaderReads) => void): Fact.Emit<Unit> {
  const { cb, stored, directory } = context;
  const defs = new Map(done_defs(cb).map(([name, def]) => [seg_fid(name), [name, def] as const]));
  const foreign = new Map(done_defs(cb, def_foreign).map(([name, def]) => [seg_fid(name), [name, def] as const]));
  const fragments = new Fragments(directory + "/fragments");
  return (fid, facts_only, initial, record) => {
    const [k, def] = defs.get(fid)!;
    BRWS.clear();
    // A memo hit skips the header reads that computed the entry. A worker that emits many units
    // starts each unit with the memos a fresh process has, so the unit records every read.
    if (TRACKED) {
      [SIGS, NODES, LAYS, CYCLES, FLATS, LAY_KEY_NODES].forEach(map => map.clear());
      LAY_KEY_NEXT = 0;
    }
    const reads: ReadSet = { names: new Map(), listed: new Set() };
    READS = reads;
    read_name("tld", k);
    const views = Fact.views(initial, record);
    const output = file_new({ ...cb, ...views, lend: new Set() }, "Term");
    output.unit = "u" + Buffer.from(k).toString("hex") + "_";
    output.facts_only = facts_only;
    const begin = performance.now();
    diagnostic("unit.begin", { name: k, facts_only });
    if (DIAGNOSTICS) diagnostic_facts = record;
    compile_def(output, k, def);
    diagnostic_facts = null;
    if (!facts_only) {
      const start = performance.now();
      const table_names = new Map([...output.tabs].map(([row, id]) =>
        [`${output.unit}TAB_${id}`, content_name("TAB", row)]));
      output.spins = output.spins.map(([name, src, refs, cids]) =>
        [name, c_identifiers(src, name => table_names.get(name) ?? name), refs, cids]);
      const canonical = canonical_helpers(output.spins);
      output.spins = canonical.helpers;
      const rename = (name: string): string => canonical.names.get(name) ?? table_names.get(name) ?? name;
      for (const seg of output.segs) {
        seg.lines = seg.lines.map(line => c_identifiers(line, rename));
        seg.refs = new Set([...seg.refs].map(rename));
      }
      diagnostic("unit.canonical", { name: k, duration_ms: performance.now() - start,
        helpers_before: output.spins.length, helpers_after: new Set(canonical.names.values()).size });
    }
    const unit: CodeUnit = { unit: output.unit, segs: output.segs,
      spins: output.spins, statics: output.statics, tabs: output.tabs,
      clos: output.clos, lend: output.lend };
    const local = new Set([...output.segs.map(seg => seg.fid), ...output.spins.map(spin => spin[0])]);
    const refs = new Set<string>(), external = (ref: string): boolean => {
      if (local.has(ref) || ref === seg_fid("io_emit") || ref === seg_fid("clo_apply")) return false;
      if (!defs.has(ref) && !foreign.has(ref)) die("unresolved external reference from " + k + ": " + ref);
      return true;
    };
    for (const ref of file_reach(output, [seg_fid(k)])) if (external(ref)) {
      refs.add(ref);
      read_name("tld", (defs.get(ref) ?? foreign.get(ref))![0]);
    }
    const edges: [string, string][] = [];
    for (const [origin, obligations] of output.obligations) {
      for (const ref of obligations) if (defs.has(ref) || foreign.has(ref)) {
        const from = cb.book.tlds[origin] === undefined ? k : origin;
        edges.push([from, (defs.get(ref) ?? foreign.get(ref))![0]]);
      }
    }
    const masks: Fact.BorrowMask[] = [...BRWS.keys()].map(name =>
      [name, cb.masks!.get(name) ?? brw_mask(cb, name)]);
    diagnostic("unit.end", { name: k, facts_only,
      duration_ms: performance.now() - begin, reads: record.reads.size,
      writes: record.wrote.size, lend: unit.lend.size, decode_ms: stored.decode_ms,
      external_def_fids: refs.size, closure_targets: unit.clos.size,
      local_segments: unit.segs.length, helper_refs: unit.spins.length });
    READS = null;
    inputs?.(stored.body_inputs(), reads_value(reads));
    stored.release();
    memo_gc();
    BRWS.clear();
    if (DIAGNOSTICS && facts_only) {
      const segment_lines = output.segs.reduce((n, seg) => n + seg.lines.length, 0);
      const segment_chars = output.segs.reduce((n, seg) =>
        n + seg.lines.reduce((m, line) => m + line.length, 0), 0);
      const helper_chars = output.spins.reduce((n, spin) => n + spin[1].length, 0);
      const static_words = [...output.statics.values()].reduce((n, words) => n + words.length, 0);
      const static_chars = [...output.statics.values()].flat()
        .reduce((n, word) => n + word.length, 0);
      const table_chars = [...output.tabs.keys()].reduce((n, rows) => n + rows.length, 0);
      const constructor_entries = output.segs.reduce((n, seg) => n + seg.cids.size, 0)
        + output.spins.reduce((n, spin) => n + spin[3].size, 0);
      diagnostic("facts_only.retained_output", { name: k, segment_lines, segment_chars,
        helper_count: output.spins.length, helper_chars, static_rows: output.statics.size,
        static_words, static_chars, tables: output.tabs.size, table_chars,
        closure_targets: output.clos.size, constructor_entries,
        retained_output_chars: segment_chars + helper_chars + static_chars + table_chars });
    }
    const code: CodeUnit = facts_only ? { unit: unit.unit, lend: unit.lend,
      segs: [], spins: [], statics: new Map(), tabs: new Map(), clos: new Set() } : unit;
    const fragment = fragments.write(code);
    diagnostic("fragment.write", { name: k, facts_only, directory: fragment.directory, bytes: fragment.bytes });
    return { code: fragment, lend: unit.lend, masks, refs, edges };
  };
}

function* compilation(context: Prepared, write: (chunk: string) => void):
  Generator<Fact.Options<Unit> & { emit: Fact.Emit<Unit> }, void, Fact.Solved<Unit>> {
  const { cb, stored, directory, show, wide } = context;
  const graph = context.graph ?? new Map<string, Set<string>>(
    JSON.parse(fs.readFileSync(directory + "/program.json", "utf8")).graph.map(([name, refs]: [string, string[]]) => [name, new Set(refs)]));
  const defs = new Map(done_defs(cb).map(([k, tld]) => [seg_fid(k), [k, tld] as const]));
  const foreign = new Map(done_defs(cb, def_foreign).map(([k, tld]) =>
    [seg_fid(k), [k, tld] as [Bend.Name, Def]]));
  const roots = [seg_fid("main"), ...[...cb.bangs].map(seg_fid)];
  const units = new Map<string, Unit>();
  type FactsUnit = { lend: Set<string> };
  const facts_units = new Map<string, FactsUnit>();
  const generic = new Set([...defs].filter(([, [, def]]) =>
    tele_unbind(cb.book, def.T).doms.some((dom) => !live_dom(dom)))
    .map(([fid]) => fid));
  const fl = file_new(cb, "Term");
  const tables: [string, CodeRange][] = [];
  const seg_bodies = new Map<string, { body: CodeRange; lines: number }>();
  const helper_bodies = new Map<string, Fragment["spins"][number]>();
  const image = new Map<string, Fragment["statics"][number]>();
  let image_words = 0;
  const offsets: string[] = [];
  const assemble = (): void => {
    file_reset(fl, cb, "Term");
    tables.length = 0;
    offsets.length = 0;
    cb.lend.clear();
    seg_bodies.clear(); helper_bodies.clear(); image.clear(); image_words = 0;
    const helpers = new Map<string, File["spins"][number]>();
    const tab_rows = new Map<string, CodeRange>();
    let helpers_before = 0, static_words_before = 0, tables_before = 0;
    for (const unit of facts_units.values()) {
      for (const key of unit.lend) cb.lend.add(key);
    }
    const ordered = [...units.values()].sort((a, b) =>
      a.unit < b.unit ? -1 : a.unit > b.unit ? 1 : 0);
    for (const unit of ordered) {
      helpers_before += unit.spins.length;
      tables_before += unit.tabs.size;
      for (const seg of unit.segs) {
        fl.segs.push({ ...seg, lines: [] });
        seg_bodies.set(seg.fid, { body: seg.body, lines: seg.lines });
      }
      for (const spin of unit.spins) {
        const found = helpers.get(spin.name);
        if (found === undefined) {
          helpers.set(spin.name, [spin.name, "", new Set(spin.refs), new Map(spin.cids)]);
          helper_bodies.set(spin.name, spin);
        } else {
          if (!fragment_equal(helper_bodies.get(spin.name)!.body, spin.body)) die("different helper text for " + spin.name);
          for (const ref of spin.refs) found[2].add(ref);
          for (const [name, arity] of spin.cids) found[3].set(name, arity);
        }
      }
      for (const fid of unit.clos) fl.clos.add(fid);
      for (const key of unit.lend) cb.lend.add(key);
      for (const node of unit.statics) {
        static_words_before += node.words;
        const found = image.get(node.name);
        if (found !== undefined && (found.words !== node.words || !fragment_equal(found.body, node.body))) {
          die("different static words for " + node.name);
        }
        image.set(node.name, node);
      }
      for (const row of unit.tabs) {
        const found = tab_rows.get(row.name);
        if (found !== undefined && !fragment_equal(found, row.body)) die("different table row for " + row.name);
        tab_rows.set(row.name, row.body);
      }
    }
    fl.spins = [...helpers.values()].sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
    for (const [name, node] of [...image].sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)) {
      offsets.push(`#define ${name} ${image_words}`);
      image_words += node.words;
    }
    tables.push(...[...tab_rows].sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
    diagnostic("link.canonical", { units: ordered.length, helpers_before,
      helpers_after: fl.spins.length, static_words_before,
      static_words_after: image_words, tables_before, tables_after: tables.length });
  };
  const emit_unit = checked_emitter(context);
  const names = new Map([...defs].map(([fid, [name]]) => [fid, name]));
  const by_name = new Map([...names].map(([fid, name]) => [name, fid]));
  const fact_directory = directory + "/facts";
  fs.mkdirSync(fact_directory);
  const solved: Fact.Solved<Unit> = yield { graph, entries: new Set(names.values()),
    generic: new Set([...generic].map(fid => names.get(fid)!)),
    roots: roots.flatMap(fid => names.has(fid) ? [names.get(fid)!] : []),
    directory: fact_directory, observe: diagnostic,
    release: fragment => {
      Fragments.remove(fragment);
      diagnostic("fragment.release", { directory: fragment.directory, bytes: fragment.bytes });
    },
    emit: (name, facts_only, initial, record) => {
      const result = emit_unit(by_name.get(name)!, facts_only, initial, record);
      return { ...result, refs: new Set([...result.refs].flatMap(fid => names.has(fid) ? [names.get(fid)!] : [])) };
    },
    barrier: (pass_number, records, facts, reemitted, facts_reemitted, pending) => {
      Object.assign(cb, facts);
      units.clear(); facts_units.clear();
      const live_names = new Set<string>(), queue = roots.flatMap(fid => names.has(fid) ? [names.get(fid)!] : []);
      while (queue.length) {
        const name = queue.pop()!;
        if (live_names.has(name)) continue;
        live_names.add(name);
        const record = records.get(name);
        if (record !== undefined && !record.facts_only) for (const ref of record.refs) queue.push(ref);
      }
      for (const [name, record] of records) {
        const fid = by_name.get(name)!;
        if (record.facts_only) facts_units.set(fid, { lend: record.lend });
        else if (live_names.has(name)) units.set(fid, record.code);
      }
      assemble();
      const needed = file_reach(fl, roots);
      let removed = false;
      for (const fid of units.keys()) if (!needed.has(fid)) { units.delete(fid); removed = true; }
      if (removed) assemble();
      compile_reqs(fl, [...needed].flatMap(fid => foreign.has(fid) ? [foreign.get(fid)!] : [])
        .sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
      const live = file_reach(fl, [...roots, ...fl.clos]);
      fl.segs = fl.segs.filter(seg => live.has(seg.fid));
      fl.spins = fl.spins.filter(([fid]) => live.has(fid));
      let lines = 0, line_code_units = 0, spin_code_units = 0;
      for (const seg of fl.segs) {
        const body = seg_bodies.get(seg.fid);
        if (body) { lines += body.lines; line_code_units += body.body.code_units - Math.max(0, body.lines - 1); }
        else { lines += seg.lines.length; for (const line of seg.lines) line_code_units += line.length; }
      }
      for (const [name] of fl.spins) spin_code_units += helper_bodies.get(name)!.body.code_units;
      diagnostic("pass.end", { pass: pass_number, definitions: units.size, reemitted, pending,
        facts_definitions: facts_units.size, facts_reemitted,
        segments: fl.segs.length, spins: fl.spins.length, tables: tables.length,
        image_words, lines, line_code_units, spin_code_units,
        own: facts.own.size, hot: facts.hot.size, stat: facts.stat.size });
      collect_full();
      if (DIAGNOSTICS) diagnostic_heap("pass.end", { pass: pass_number });
    },
  };
  Object.assign(cb, solved.facts);
  if (DIAGNOSTICS) {
    const retained = directory + ".facts";
    copy_tree(fact_directory, retained);
    diagnostic("facts.history", { path: retained,
      files: fs.readdirSync(retained).map(name => ({ name, bytes: fs.statSync(retained + "/" + name).size })) });
  }
  memo_gc();
  collect_full();
  const reach = (from: string[]): Set<string> => file_reach(fl, from);
  diagnostic("reach.begin", { segments: fl.segs.length, spins: fl.spins.length });
  const live = reach([seg_fid("main"), ...[...fl.bangs].map(seg_fid), ...fl.clos]);
  // The device holds what the bangs reach and, when a bang's parameter
  // may hold a closure (a jump through its fid), every closure.
  const dev = reach([...[...fl.bangs].map(seg_fid), ...wide ? fl.clos : []]);
  fl.segs = fl.segs.filter((s) => live.has(s.fid));
  for (const s of fl.segs) {
    s.host = !dev.has(s.fid);
  }
  fl.spins = fl.spins.filter(([n]) => live.has(n));
  diagnostic("reach.end", { segments: fl.segs.length, spins: fl.spins.length });
  const entries = [...fl.segs, seg_new("io_emit", BOX, [""]),
    seg_new("clo_apply", BOX, ["", ""])];
  const desc = show === null ? [] : ["#if !DEVICE",
    `static const u32 SHOW_DESC[] = { ${show.cells.map((c) =>
      typeof c === "string" ? cid_mac(c) : c).join(", ")} };`,
    `static const char* SHOW_NAMES[] = { ${show.names.map((n) =>
      JSON.stringify(n)).join(", ")} };`, "#endif"];
  diagnostic("tables.begin", { entries: entries.length });
  const table_defs = compile_tables(fl, entries, show, image_words);
  diagnostic("tables.end", { definitions: table_defs.length });
  table_defs.push(`#define MAIN_FID ${seg_fid("main")}`, `#define MAIN_PURE ${
    Number(show !== null)}`,
    `#define BLK_SHR ${Number(cb.hot.has("t:Array"))}`);
  function* separated(parts: Iterable<string>, separator: string): Generator<string> {
    let first = true;
    for (const part of parts) { if (!first) yield separator; first = false; yield part; }
  }
  function* table_parts(): Generator<Iterable<string>> {
    yield separated([...table_defs, ...offsets], "\n");
    for (const [name, row] of tables) yield (function* () {
      yield `CONSTV u64 ${name}[] = { `; yield* fragment_chunks(row); yield " };";
    })();
    for (const part of desc) yield [part];
  }
  function* spin_parts(): Generator<Iterable<string>> {
    yield (function* () {
      yield "CONSTV u64 STAT_IMG[] = { ";
      let first = true;
      for (const [, node] of [...image].sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)) {
        if (!first) yield ", "; first = false; yield* fragment_chunks(node.body);
      }
      if (first) yield "0";
      yield " };";
    })();
    for (const [name] of fl.spins) yield [`static ${helper_bodies.get(name)!.signature};`];
    for (const [name] of fl.spins) yield fragment_chunks(helper_bodies.get(name)!.body);
  }
  function* segment_parts(): Generator<Iterable<string>> {
    yield (function* () {
      let first = true;
      for (const seg of fl.segs) {
        if (!first) yield "\n\n"; first = false;
        if (seg.host) yield "#if !DEVICE\n";
        yield* separated([`  WL_CASE(${seg.fid})`, "  {", ...seg_take(seg).map(line => "    " + line),
          "    WL_OPEN", ...seg.spin ? ["    WL_SPIN"] : []], "\n");
        const body = seg_bodies.get(seg.fid);
        if (body?.lines) { yield "\n"; yield* fragment_chunks(body.body); }
        else for (const line of seg.lines) { yield "\n"; yield line; }
        if (seg.spin) yield "\n    WL_SPUN";
        yield "\n  }}";
        if (seg.host) yield "\n#endif";
      }
    })();
  }
  const fills = new Map<string, () => Iterable<Iterable<string>>>([
    ["Tables", table_parts], ["Spins", spin_parts], ["Segments", segment_parts],
    ["Requests", () => [[fl.reqs]]],
  ]);
  let written = 0;
  const emit = (chunk: string): void => { write(chunk); written += chunk.length; };
  const markers = /^\/\/ (Tables|Spins|Segments|Requests)\n\/\/ =+$/gm;
  let begin = 0;
  for (const match of TEMPLATE.matchAll(markers)) {
    const end = match.index! + match[0].length, mark = match[1];
    emit(TEMPLATE.slice(begin, end)); emit("\n\n"); begin = end;
    diagnostic("template.begin", { mark, streamed: true, written });
    let first = true, tail = "";
    const section_emit = (chunk: string): void => {
      const checked = tail + chunk;
      for (const found of checked.matchAll(/\bundefined\b/g)) {
        if (found.index! + found[0].length < checked.length) die("an unbound name in the emitted C");
      }
      tail = checked.slice(-10); emit(chunk);
    };
    for (const part of fills.get(mark)!()) {
      if (!first) section_emit("\n\n"); first = false;
      for (const chunk of part) section_emit(chunk);
    }
    if (/\bundefined\b/.test(tail)) die("an unbound name in the emitted C");
    diagnostic("template.end", { mark, streamed: true, written });
  }
  emit(TEMPLATE.slice(begin));
  diagnostic("book.end", { code_units: written, streamed: true });
}

// Js
// ==

function js_sat(k: Bend.Name): string {
  return "$" + k.replace(/\W/g, "$") + "$";
}

function js_call(fl: File, k: Bend.Name, args: HTerm[],
  tail: boolean): string {
  let exprs = args.map((x) => js_expr(fl, x, null));
  if (k === CLO_APPLY) {
    const [f, x] = exprs;
    return tail ? "run_tail(" + f + ", " + x + ")" : f + "(" + x + ")";
  }
  const tld = fl.book.tlds[k] ?? die("unknown name: " + k);
  if (tld.$ === "ADT") {
    return "null";
  }
  const intr = intr_of(fl, k, true)?.JS ?? null;
  if (intr === null && tld.v === null && tld.i === undefined) {
    die("a live call into the law " + k);
  }
  // A foreign def short of its continuation: an IO action awaiting it.
  const live = sig_def(fl, k).lays.length;
  const v = def_foreign(tld) && exprs.length === live - 1
    ? name_local(fl, "x") : "";
  if (v !== "") {
    exprs = [...exprs, v];
  } else if (exprs.length !== live) {
    die("an under-applied def value: " + k);
  }
  if (intr !== null) {
    const xs = exprs.map((e) => ATOM.test(e) || STRLIT.test(e)
      ? e : emit_hold(fl, [e], "x")[0]);
    return tpl(intr, xs);
  }
  const call = js_sat(k) + "(" + exprs.join(", ") + ")";
  return v !== "" ? "(" + v + ") => " + call
    : def_foreign(tld) ? call
    : tail ? "run_jump(" + js_sat(k) + ", [" + exprs.join(", ") + "])"
    : "run_loop(" + call + ")";
}

function js_open(fl: File, x: HLet): HTerm {
  const on = let_live(fl, x);
  return x.f(x.v.map((v, j): HTerm => !on[j] ? v
    : Bend.Var(emit_hold(fl, [js_expr(fl, v, null)], x.k[j])[0], 0)));
}

function js_ctr(fl: File, k: Bend.Name): Bend.Name[] {
  const ctr = fl.book.ctrs[k] ?? die("unknown constructor: " + k);
  return ctr_tail(fl.book, ctr).filter(live_dom).map(([, n]) => n);
}

function js_expr(fl: File, tm: HTerm,
  ty0: HTerm | null): string {
  const [x, ty] = ty_peel(tm, ty0);
  switch (x.$) {
    case "Var": return x.k;
    case "Ref":
    case "App": {
      const ck = call_kind(fl, x);
      if (ck !== null) {
        return js_call(fl, ck.k, ck.args, false);
      }
      const eta = call_eta(fl, x);
      if (eta !== null) {
        return js_expr(fl, eta, ty);
      }
      const m = term_spine(fl, x);
      if (m.t.$ !== "Ref") {
        return js_expr(fl, m.h, ty);
      }
      const it = intr_of(fl, m.t.k, true);
      it?.call === true && it.C === undefined && lay_el(fl.book, m.all[0]);
      return js_call(fl, m.t.k, m.args, false);
    }
    case "Ctr": {
      const [adt, u] = ctr_adt(fl, x, ty);
      if (u !== null) {
        const v = adt.k === "F32" ? Bend.f32_from_bits(u) : u;
        return Object.is(v, -0) ? "-0" : String(v);
      }
      const exprs = ctr_flds(fl.book, x.k, x.x)
        .map((f) => js_expr(fl, f, null));
      const native = OPTIMIZED[adt.k];
      if (native !== undefined) {
        return tpl(native[x.k]?.intr ?? die(x.k + NATIVE_DIE), exprs);
      }
      const keys = js_ctr(fl, x.k);
      return exprs.reduce((e, z, j) => e + ", [\"" + keys[j] + "\"]: " + z,
        "{$: \"" + name_own(x.k, fl.book.tlds[adt.k], " +") + "\"") + "}";
    }
    case "Let": return js_expr(fl, js_open(fl, x), ty);
    case "Lam": case "Mat": case "Efq": {
      if (!fun_live(fl.book, x, ty)) {
        return js_expr(fl, (x as Of<"Lam">).f(Bend.Var("null", 0)),
          (ty_all(fl.book, ty) as HAll).B(DUMMY));
      }
      const arg = name_local(fl, "x");
      const seg = fl.seg;
      fl.seg = seg_new("", BOX, []);
      js_func(fl, x, ty, [arg]);
      const lines = fl.seg.lines;
      fl.seg = seg;
      return `run_clo((${arg}) => {\n${lines.join("\n")}\n})`;
    }
    case "Hol": die("cannot compile a hole");
    default: return "null";
  }
}

function js_func(fl: File, tm: HTerm, ty0: HTerm | null,
  args: string[]): void {
  const [x, ty] = ty_peel(tm, ty0);
  if (args.length === 0 && fun_live(fl.book, x, ty)) {
    return file_push(fl, "return " + js_expr(fl, x, ty) + ";");
  }
  if (x.$ === "Lam") {
    const all = ty_all(fl.book, ty) ?? die("an untyped lambda");
    const v: HTerm = Bend.Var(!quant_live(all.q) ? "null"
      : emit_alias(fl, args[0], x.k), 0);
    return js_func(fl, x.f(v), all.B(v),
      quant_live(all.q) ? args.slice(1) : args);
  }
  if (mat_head(x)) {
    if (x.$ === "Efq") {
      return file_push(fl, `throw "bend: ${ERRS[2]}";`);
    }
    const s = emit_alias(fl, args[0], "$t");
    const rest = args.slice(1);
    const all = ty_all(fl.book, ty) ?? die("an untyped match");
    const adt = adt_of(fl.book, all.A);
    const { arms, end } = mat_arms(x);
    const total = Bend.book_adt(fl.book, adt, Bend.Emp()).c.length;
    if (adt.k === "IO.OP") {
      block(fl, "if (" + s + ".$ === \"$FFI\") {", () => {
        file_push(fl, "throw " + s + ";");
      });
    }
    const ret = all.B(DUMMY);
    const ls = adt.k === "Nat" ? emit_nats(x) : null;
    const ws = WORDS[adt.k] === W32 ? emit_lits(x) : null;
    const tb = ls ?? (adt.k === "U32" ? lits_rows(fl, ws!, ret) : null);
    const id = tb === null ? null : emit_tab(fl, tb, ret);
    if (id !== null) {
      return file_push(fl, `return TAB_${id}[Math.min(Number(${s}), ${
        tb!.length - 1})];`);
    }
    if (ls !== null) {
      return emit_chain(fl, (i) => `${s} === ${i}n`, ls.map(([h, n]) => () =>
        js_func(fl, h, null, n === null ? rest : [`(${s} - ${n}n)`, ...rest])));
    }
    if (ws !== null) {
      const bits = adt.k === "F32" ? `f32_bits(${s})` : s;
      const wd = (j: number): string =>
        `u32_to_word(${bits})` + "[\"tail\"]".repeat(j);
      return emit_chain(fl, (i) => lits_cond(bits, ws[i][1], ws[i][2]),
        ws.map(([h, j, , e]) => () => js_func(fl, h, null, [...(e === 1
          ? [wd(j)] : [wd(j) + "[\"head\"]", wd(j + 1)].slice(0, e)),
        ...rest])));
    }
    const last = arms.length === total ? null : end;
    const native = OPTIMIZED[adt.k];
    const bodies = arms.map(([k, h]) => () => {
      const keys = js_ctr(fl, k);
      const el = native?.[k]?.elim;
      if (native !== undefined && (el ?? []).length !== keys.length) {
        die(k + NATIVE_DIE);
      }
      const fields = el?.map((e) => tpl(e, [s]))
        ?? keys.map((n) => s + "[\"" + n + "\"]");
      js_func(fl, h, null, [...fields, ...rest]);
    });
    if (last !== null) {
      bodies.push(() => js_func(fl, last, null, [s, ...rest]));
    }
    return emit_chain(fl, (i) => native === undefined
      ? s + ".$ === \"" + name_own(arms[i][0], fl.book.tlds[adt.k], " +")
        + "\""
      : tpl(native[arms[i][0]]?.cond ?? die(arms[i][0] + NATIVE_DIE), [s]),
    bodies);
  }
  if (x.$ === "Let") {
    return js_func(fl, js_open(fl, x), ty, args);
  }
  if (args.length > 0) {
    return js_func(fl, term_eta(fl.book, x, ty ?? die("an untyped arm"), 1),
      ty, args);
  }
  const ck = call_kind(fl, x);
  file_push(fl, "return " + (ck === null ? js_expr(fl, x, ty)
    : js_call(fl, ck.k, ck.args, true)) + ";");
}

function js_def(fl: File, k: Bend.Name, def: Def): void {
  fl.fresh = new Map();
  fl.fuel = FOLD_FUEL;
  if (intr_of(fl, k, true) !== undefined) {
    return;
  }
  const params = sig_def(fl, k).live.map(([, n]) => name_local(fl, n));
  const kont = def.i ? [name_local(fl, "k")] : [];
  block(fl, `function ${js_sat(k)}(${[...params, ...kont].join(", ")}) {`,
    () => {
      if (def.i === undefined) {
        js_func(fl, def.h ?? die("unelaborated def " + k), def.T, params);
      } else {
        const n = eff_name(k);
        file_push(fl, `return { $: "$FFI", run: $0eff.${n}.run, need: $0eff.${n
          }.need, args: [${params.join(", ")}], kont: ${kont[0]} };`);
      }
    });
  file_push(fl, "");
}

export function js_lib(book: Bend.Book, roots: Bend.Name[],
  outs: Bend.Name[] | null): string {
  const cb = carb_book(book, roots.slice());
  const fl = file_new(cb, "const");
  fl.tab = 0;
  const ms = done_defs(cb).map(([k]) => js_sat(k));
  for (const [k, def] of done_defs(cb)) {
    memo_gc();
    js_def(fl, k, def);
  }
  const grps = new Map<string, string[]>();
  for (const [k, tld] of done_defs(cb, def_foreign)) {
    const path = fs.realpathSync(tld.i!.find((x) => x.endsWith(".js"))
      ?? die("a foreign def without a .js import: " + k));
    js_def(fl, k, tld);
    const n = eff_name(k);
    ms.push(n);
    const rows = grps.get(path) ?? [];
    grps.set(path, rows);
    rows.push(`  ["${n}"]: { run: typeof ${n} === "function" ? ${n} : undefined,`
      + ` need: typeof ${n}_need === "function" ? ${n}_need : undefined },`);
  }
  const dup = ms.find((m, i) => ms.indexOf(m) < i);
  if (dup !== undefined) die("two names mangle to " + dup);
  const effs = grps.size === 0 ? "" : "const $0eff = {\n" + [...grps]
    .map(([p, rows]) => "...(() => {\n" + fs.readFileSync(p, "utf8")
      + "\nreturn {\n" + rows.join("\n") + "\n};\n})(),").join("\n")
    + "\n};\n\n";
  const tabs = [...fl.tabs].map(([r, i]) => `const TAB_${i} = [${r}];`);
  const lib = outs === null ? "" : "export default {\n" + outs.map((k) =>
    `  "${k}": run_lib(${js_sat(k)}, ${sig_def(cb, k).lays.length}),`)
    .join("\n") + "\n};\n";
  return RUNTIME + effs + "// Program\n// =======\n\n"
    + [...fl.seg.lines, ...tabs].join("\n") + lib;
}

export function js_book(book: Bend.Book): string {
  const lib = js_lib(book, ["main"], null);
  const show = show_main(book);
  return lib + "\n" + RUNTIME_MAIN
    + "\ncli(process.argv.slice(2));\nio_exit(" + js_sat("main") + ", "
    + JSON.stringify(show && [show.cells.map((c) => typeof c === "string"
      ? 0 : c), show.names]) + ");";
}

// RuntimeC
// ========

function a32_ops(f: (k: string) => string): string {
  return ["add", "sub", "and", "or", "xor", "min", "max"].map((k) =>
    `#define a32_${k}(p, v) ${f(k)}`).join("\n");
}

const TEMPLATE = String.raw`

// Imports
// =======

#pragma clang fp contract(off)

// the device dialect: a second RTC lane adds its macro here
#if defined(__CUDACC_RTC__)
#define BEND_RTC 1
#endif

#ifdef __METAL_VERSION__
#include <metal_stdlib>
using namespace metal;
#elif !defined(BEND_RTC)
#ifdef __APPLE__
#define _DARWIN_UNLIMITED_SELECT
#else
#define _GNU_SOURCE
#endif
#include <stdint.h>
#include <stdbool.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <unistd.h>
#include <signal.h>
#include <sys/mman.h>
#include <time.h>
#include <poll.h>
#include <sys/select.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#endif
#ifdef __OBJC__
// #include, not #import: bend -o reads an #import as an effect's framework
#include <Metal/Metal.h>
#include <Foundation/Foundation.h>
#elif BEND_CUDA
#include <cuda.h>
#include <nvrtc.h>
#include <fcntl.h>
#include <sys/stat.h>
#endif
#endif

// Dialect
// =======

#ifdef __METAL_VERSION__
// coherent(device) (MSL 3.2): M1-class parts else lose stores across
// threadgroups within a dispatch
#if __METAL_VERSION__ >= 320
#define DEV     coherent(device) device
#define DEVL    coherent(device) device
#else
#define DEV     device
#define DEVL    device
#endif
#define GA32    threadgroup atomic_uint
#define THR     thread
#define INLINE  inline
#define OUTLINE static
#define CONSTV  constant
#define DEVICE  1
#define CLZ(x)  clz(x)
#define A32(p)  ((DEV atomic_uint*)(p))
#define RLX     memory_order_relaxed
#define FENCE() atomic_thread_fence(mem_flags::mem_device, memory_order_seq_cst)
#define BAR()   threadgroup_barrier(mem_flags::mem_threadgroup)
#define BARD()  threadgroup_barrier(mem_flags::mem_device \
  | mem_flags::mem_threadgroup)

#define g32_ini(p)    atomic_store_explicit(p, 0, RLX)
#define g32_add(p, v) atomic_fetch_add_explicit(p, v, RLX)
#define g32_get(p)    atomic_load_explicit(p, RLX)
#else
#define DEVL
#define THR
#define INLINE  static inline
#define CONSTV  static const

#define g32_ini(p)    a32_store(p, 0)
#define g32_add(p, v) a32_add(p, v)
#define g32_get(p)    a32_load(p)
#ifdef BEND_RTC
// plain data stays L1-cacheable: cross-lane handoffs go through a32 + FENCE
#define DEV
#define GA32    __shared__ u32
#define OUTLINE static __attribute__((noinline))
#define DEVICE  1
#define CLZ(x)  (u32)__clz((int)(x))
#define FENCE() __threadfence()
#define BAR()   __syncthreads()
#define BARD()  \
  { __threadfence(); __syncthreads(); }
#else
#define DEV
// only clang 19+ has both, and only it compiles preserve_most soundly
#if __has_attribute(preserve_none) && __has_attribute(preserve_most)
#define PRESERVE(A) __attribute__((A))
#else
#define PRESERVE(A)
#endif
#define OUTLINE static __attribute__((noinline, cold)) PRESERVE(preserve_most)
#define DEVICE  0
#define CLZ(x)  (u32)__builtin_clz(x)
#endif
#endif
#define FAR static __attribute__((noinline))

// A segment: a case of the device's switch; on the host, a preserve_none
// function (WL_SIG) left by a musttail call, its words fresh at WL_OPEN.
#if DEVICE
#define LOCK(l)
#define UNLOCK(l)
#define WL_CASE(F) case F:
#define WL_OPEN    {
#define WL_JMP(F)  { fid = (F); break; }
#define WL_DYN     WL_JMP
#else
#define LOCK(l)    while (__atomic_exchange_n(&(l), 1, __ATOMIC_ACQUIRE)) {}
#define UNLOCK(l)  __atomic_store_n(&(l), 0, __ATOMIC_RELEASE)
#define WL_FN      static PRESERVE(preserve_none) __attribute__((noinline)) Reply
#define WL_CASE(F) WL_FN WL_##F(WL_SIG)
#define WL_OPEN    { WL_BANK u32 rn;
#define WL_JMP(F)  __attribute__((musttail)) return WL_##F(WL_ALL)
#define WL_DYN(F)  __attribute__((musttail)) return wl_tab[F](WL_ALL)
#endif
#define WL_SPIN     for (;;) { if (err_spun(e.mem, &wpoll)) { return 0; }
#define WL_SPUN     } break;
#define WL_AGAIN(F) continue
#define WL_POP()    { sp -= LANE_STEP; WL_DYN((Fid)STK(0)); }

#define LANE_STEP (DEVICE ? (int64_t)CUBE : 1)
#define STK(I)    sp[(int64_t)(I) * LANE_STEP]

#define WL_RETN(N)  { rn = (N); WL_POP(); }
#define WL_CONT     STK(-3)
#define WL_IDX      STK(-2)
#define WL_POPN(N)  sp -= N * LANE_STEP
#define WL_PUSHN(N) sp += N * LANE_STEP
#define WL_FRAME(T) \
  Loc wtl = task_tail(T); \
  u64 wtw = e.mem[wtl + 1]; \
  STK(0) = e.mem[wtl]; \
  STK(1) = (wtw >> 32) & 0xFFFF; \
  STK(2) = FID_EXIT; \
  sp += 3 * LANE_STEP;
#define WL_ARGS(A, N) \
  for (u32 wi = 0; wi + 1 < N; wi += 1) { \
    STK(wi) = e.mem[A + wi]; \
  } \
  sp += (N - 1) * LANE_STEP;
#define WL_ROOM(N) \
  if (DEVICE && sp + (N) * CUBE >= e.mem + STAT_OFF + CUBE) { \
    err_post(e.mem, ERR_DEEP); \
    return 0; \
  }

// Types
// =====

#ifdef __METAL_VERSION__
typedef ulong u64;
typedef uint  u32;
typedef uchar u8;
typedef float f32;
#elif defined(BEND_RTC)
typedef unsigned long long u64;
typedef long long          int64_t;
typedef unsigned int       u32;
typedef unsigned char      u8;
typedef float              f32;
#else
typedef uint64_t u64;
typedef uint32_t u32;
typedef uint8_t  u8;
typedef float    f32;
#endif

typedef u64 Loc;
#define LOC_MASK ((1ull << 40) - 1)

typedef u32 Cls;
typedef u32 Fid;

typedef u64 Term;
#define TAG_PAK 1ull
#define TAG_CTR 2ull
#define TAG_CLO 3ull
#define TAG_BUF 4ull
#define TAG_TSK 5ull
#define TAG_ARR 6ull

#define TERM_HOLE (~0ull)

#define RFC_BIT  (1ull << 63)
#define RFC_CNT  ((1u << 24) - 1)

typedef Term Reply;

typedef u32 Err;
#define ERR_RING 1
#define ERR_TAGS 2
#define ERR_HEAP 3
#define ERR_FIDS 4
#define ERR_NATS 5
#define ERR_RFCS 6
#define ERR_DEEP 7
#define ERR_ARRS 8

typedef u32 Ring;

typedef DEV u64* Corpus;

typedef struct {
  Corpus   mem;
  DEV u64* alc;
} Env;

typedef struct {
  u64 off;
  u32 rd;
  u32 wr;
  u32 top;
} Bank;

typedef DEVL Term* Stk;

typedef Term Nat;
#define NAT_IMM ((1ull << 48) - 1)

typedef Term U32;

#if DEVICE
typedef u32 u32a;
#else
typedef u32 __attribute__((may_alias)) u32a;
#endif

#ifdef __METAL_VERSION__
typedef threadgroup atomic_uint* Cur;
#else
typedef u32* Cur;
#endif

// Constants
// =========

#define LINE      16
#define PAGE_BITS 7
#define PAGE_LEN  (1ull << PAGE_BITS)
#define CUBE_T    128
#define CUBE      ((u64)CUBE_T * CUBE_T)
#define CUBE_G    (1u << CUBE_LOG)
#define LANES     ((u64)CUBE_T << CUBE_LOG)
#define RING_LOG  (17 - CUBE_LOG)
#define RING_LEN  (1ull << RING_LOG)
#define STAK_LEN  (1ull << 11)
#define NCLS      8
#define NCLS_ALL  32
#define IO_HELP   64

#define ALC_WORDS NCLS_ALL
#define TG_HOLD   2304
#define CHUNK     256
#define CAP_WORDS 32768
#define QUANTUM   (DEVICE ? PAGE_LEN \
  : KEEP_WORDS < 32 * PAGE_LEN ? KEEP_WORDS : 32 * PAGE_LEN)
#if DEVICE
#define KEEP_WORDS CHUNK
#endif
#define RING_WORDS ((1ull << 10) + 2)

#define H_BUMP       0
#define H_CAP        1
#define H_CURSOR     LINE
#define H_ROOT_DONE  (2 * LINE)
#define H_ERROR_CODE (3 * LINE)
#define H_ROOT_WORD  (4 * LINE)
#define H_BANK       (H_ROOT_WORD + WL_RESW)

#define PAGE_UP(n) (((n) + PAGE_LEN - 1) & ~(PAGE_LEN - 1))
#define ALC_OFF  PAGE_UP(H_BANK + 3 * NCLS_ALL)
#define RING_OFF (ALC_OFF + CUBE * 2 * ALC_WORDS)
#define STAK_OFF (RING_OFF + CUBE * RING_WORDS)
#define STAT_OFF (STAK_OFF + CUBE * STAK_LEN)
#define HEAP_OFF (STAT_OFF + PAGE_UP(STAT_LEN))

// Globals
// =======

#if !DEVICE

typedef pthread_mutex_t lock;

static Corpus CORPUS;
static u64    ALC[CUBE_T + 1][3 * ALC_WORDS] __attribute__((aligned(128)));
static u32    KEEP_WORDS;
// the bag: 2^CUBE_LOG groups of CUBE_T lanes (a -D constant on the device)
static u32    CUBE_LOG = 7;
static u32    bank_lock;

static u32            pool_size;
static _Atomic u32    pool_row;
static bool           pool_grow;
static _Atomic u64    pool_tick;
static _Atomic u32    pool_done;
static lock           pool_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t pool_wake = PTHREAD_COND_INITIALIZER;

// The device program compiles from the binary's own text.
#if BEND_METAL || BEND_CUDA
#pragma clang diagnostic ignored "-Wc23-extensions"
static const char BEND_SRC[] = {
#embed __FILE__
, 0 };
#endif

#ifdef __OBJC__
static id<MTLDevice>               gpu_dev;
static id<MTLCommandQueue>         gpu_que;
static id<MTLComputePipelineState> gpu_pso;
static id<MTLBuffer>               gpu_buf;
static id<MTLComputeCommandEncoder> gpu_enc;
#elif BEND_CUDA
static CUdevice   gpu_dev;
static CUmodule   gpu_lib;
static CUfunction gpu_pso;
#endif
static bool io_gpu;
static Stk  io_stk;

static const char* CLI_HELP =
  "usage: %s [options] [arguments]\n"
  "  --threads N       worker threads, 1 to 128 (default: the CPU count)\n"
  "  --gpu on|off|4GB  run ! calls on the GPU, over this much of its memory\n"
  "                    (default: on if present, over 2GB on Metal)\n"
  "  --gpu-build       write the GPU program and exit\n"
  "  --help            show this text\n"
  "  --                the rest are the program's arguments (IO.args)\n";

#endif

// Tables
// ======

#define TAB_AT(T, S, I) T[S < I ? S : I]

// Fid
// ===

#define fid_arity(x) ((u32)FID_ARITY_T[x])

#define fid_bangs(x) ((bool)(FID_FLAG_T[x] & 1))

#define fid_nofk(x) ((bool)(FID_FLAG_T[x] & 2))

#define fid_seqk(x) (fid_resw(x) != 0)

#define fid_resw(x) ((u32)FID_RESW_T[x])

// Cid
// ===

#define cid_arity(x) ((u32)CID_ARITY_T[x])
#define cid_hot(x) ((bool)CID_HOT_T[x])

// A32
// ===

#define A32_LOOP(k, x) \
  INLINE u32 a32_##k(DEV u32* p, u32 v) { \
    u32 o = a32_load(p); \
    while (!a32_cas(p, &o, x)) { \
    } \
    return o; \
  }

#ifdef __METAL_VERSION__

// via a volatile local: else the M1 backend folds the zext into the atomic
// load, cannot legalize it, and the pipeline build dies
#define a32_load(p)      \
  ({ volatile thread u32 _a32v = atomic_load_explicit(A32(p), RLX); _a32v; })
#define a32_store(p, v)  atomic_store_explicit(A32(p), v, RLX)
${a32_ops((k) => `atomic_fetch_${k}_explicit(A32(p), v, RLX)`)}
#define a32_swp(p, e, v) \
  atomic_compare_exchange_weak_explicit(A32(p), e, v, RLX, RLX)

#elif defined(BEND_RTC)

#define a32_load(p)     (*(volatile u32*)(p))
#define a32_store(p, v) (*(volatile u32*)(p) = (v))
${a32_ops((k) => `atomic${k[0].toUpperCase()}${k.slice(1)}((u32*)(p), v)`)}

INLINE bool a32_swp(DEV u32* p, u32* e, u32 v) {
  u32 x = *e;
  *e = atomicCAS((u32*)p, x, v);
  return *e == x;
}

#endif

#if DEVICE

INLINE u32 a32_sub_rel(DEV u32* p, u32 v) {
  FENCE();
  return a32_sub(p, v);
}

INLINE void a32_store_rel(DEV u32* p, u32 v) {
  FENCE();
  a32_store(p, v);
}

INLINE u32 a32_load_acq(DEV u32* p) {
  u32 v = a32_load(p);
  FENCE();
  return v;
}

#define a32_acq(p) FENCE()

INLINE bool a32_cas(DEV u32* p, THR u32* e, u32 v) {
  FENCE();
  bool ok = a32_swp(p, e, v);
  FENCE();
  return ok;
}

#else

#define a32_load(p)         __atomic_load_n(p, __ATOMIC_RELAXED)
#define a32_store(p, v)     __atomic_store_n(p, v, __ATOMIC_RELAXED)
${a32_ops((k) => `__atomic_fetch_${k}(p, v, __ATOMIC_RELAXED)`)}
#define a32_sub_rel(p, v)   __atomic_fetch_sub(p, v, __ATOMIC_RELEASE)
#define a32_store_rel(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)
#define a32_load_acq(p)     __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define a32_acq(p)          ((void)a32_load_acq(p))

INLINE bool a32_cas(u32* p, u32* e, u32 v) {
  return __atomic_compare_exchange_n(
    p, e, v, 1, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
}

#endif

A32_LOOP(exch, v)

// a weak CAS may fail with the cell still x
INLINE u32 a32_cmpx(DEV u32* p, u32 x, u32 v) {
  u32 o = x;
  while (!a32_cas(p, &o, v) && o == x) {
  }
  return o;
}

#define a32_at(H, word) ((DEV u32*)&(H)[word])

// Err
// ===

#if DEVICE

INLINE void err_post(Corpus H, Err code) {
  u32 seen = 0;
  while (seen == 0 && !a32_cas(a32_at(H, H_ERROR_CODE), &seen, code)) {}
}

#else

static const char* ERR_TEXT[] = { ${ERRS.map((s) => JSON.stringify(s))
  .join(",\n  ")} };

static void err_fail(const char* msg) {
  fflush(stdout);
  fprintf(stderr, "bend: %s\n", msg);
  _exit(1);
}

static void err_post(Corpus H, Err code) {
  err_fail(ERR_TEXT[code]);
}

static void err_trap(int sig) {
  err_post(NULL, ERR_DEEP);
}

#endif

#define err_seen(H)    (DEVICE && a32_load(a32_at(H, H_ERROR_CODE)) != 0)
#define err_spun(H, n) ((++*(n) & 4095) == 0 && err_seen(H))

${NATIVE.C}
A32_LOOP(fadd, f32_rewrap(f32_unbox(o) + f32_unbox(v)))

// Cls
// ===

INLINE Cls cls_fit(u32 words) {
  return words > 1 ? 32 - CLZ(words - 1) : 0;
}

// Bank
// ====

// One stack of exact generations per class; 2 heap_words / max(CHUNK,
// 2^c) entries cover the old ones plus a pass of returns. The host
// pops and pushes at rd under bank_lock; a device pass pops down from
// rd and pushes above top, and the host then compacts [top, wr) onto
// rd, so a pass never sees what it handed.

#define bank_at(H, c) ((DEV Bank*)((H) + H_BANK) + (c))

INLINE Loc bank_pop(Corpus H, Cls c) {
  DEV Bank* b = bank_at(H, c);
  Loc got = 0;
  LOCK(bank_lock);
  u32 t = a32_sub(&b->rd, 1);
  if ((int)t > 0) {
    got = H[b->off + t - 1];
  } else {
    a32_add(&b->rd, 1);
  }
  if (!DEVICE) {
    b->wr = b->top = b->rd;
  }
  UNLOCK(bank_lock);
  return got;
}

INLINE void bank_push(Corpus H, Cls c, Loc head) {
  DEV Bank* b = bank_at(H, c);
  LOCK(bank_lock);
  H[b->off + a32_add(&b->wr, 1)] = head;
  if (!DEVICE) {
    b->rd = b->top = b->wr;
  }
  UNLOCK(bank_lock);
}

// Heap
// ====

// Per lane and class (a tile row on the device): HOT, a LIFO chain of
// free slots (word 0 the head it replaced); LEN, its exact length in
// words, off the chain; on the host COLD, one generation. A free is a
// push and an add. A host free at KEEP_WORDS (a slot for a wide class)
// runs heap_hand: COLD to the bank, HOT parked as COLD, generations
// exact. A miss takes COLD, else a bank entry, else a quantum of at
// most a generation, and sets LEN to what it took: no adoption past a
// generation, no list re-aged. A device lane keeps its frees for the
// pass; at the kernel end dev_cut hands its complete generations,
// walking only those. KEEP_WORDS is CAP_WORDS, or CHUNK with the GPU
// (fixed at boot), so a device lane may adopt every host entry.
// Bounds: a host lane and class under 2 max(KEEP_WORDS, 2^c) words, a
// device one under max(CHUNK, 2^c) after each kernel plus its own
// frees within one, bank entries exact. The bump grows only when this
// lane's HOT and COLD and the class's bank are empty. A zero row is an
// empty lane.

#define ALC_AT(e, i)   (e).alc[(i) * LANE_STEP]
#define ALC_LEN(e, c)  ALC_AT(e, ALC_WORDS + (c))
#define ALC_COLD(e, c) ALC_AT(e, 2 * ALC_WORDS + (c))
#define KEEP(c)        (KEEP_WORDS >> (c) ? KEEP_WORDS >> (c) : 1)

OUTLINE void heap_hand(Env e, Cls cls) {
  Loc cold = ALC_COLD(e, cls);
  if (cold) {
    bank_push(e.mem, cls, cold);
  }
  ALC_COLD(e, cls) = ALC_AT(e, cls);
  ALC_AT(e, cls)   = 0;
  ALC_LEN(e, cls)  = 0;
}

#if DEVICE
#define corpus_grow(H, n) false
#else
static bool corpus_grow(Corpus H, u64 need);
#endif

OUTLINE Loc heap_alloc_miss(Env e, Cls cls) {
  Corpus H = e.mem;
  Loc  got = 0;
  if (!DEVICE) {
    got = ALC_COLD(e, cls);
    ALC_COLD(e, cls) = 0;
  }
  if (!got) {
    got = bank_pop(H, cls);
  }
  u32 n = got ? KEEP(cls) : cls < NCLS ? QUANTUM >> cls : 1;
  if (!got) {
    u32 pages = (n << cls) >> PAGE_BITS;
    u32 p     = a32_add(a32_at(H, H_BUMP), pages);
    if ((u64)p + pages > a32_load_acq(a32_at(H, H_CAP))
      && !corpus_grow(H, (u64)p + pages)) {
      err_post(H, ERR_HEAP);
      return HEAP_OFF;
    }
    got = HEAP_OFF + ((u64)p << PAGE_BITS);
    for (u32 i = 1; i <= n; i += 1) {
      H[got + ((u64)(i - 1) << cls)] = i < n ? got + ((u64)i << cls) : 0;
    }
  }
  ALC_AT(e, cls)  = H[got];
  ALC_LEN(e, cls) = (u64)(n - 1) << cls;
  return got;
}

INLINE Loc heap_alloc(Env e, Cls cls) {
  Loc h = ALC_AT(e, cls);
  if (h) {
    ALC_AT(e, cls)   = e.mem[h];
    ALC_LEN(e, cls) -= 1ull << cls;
    return h;
  }
  return heap_alloc_miss(e, cls);
}

INLINE void heap_free(Env e, Cls cls, Loc loc) {
  if (err_seen(e.mem)) {
    return;
  }
  e.mem[loc]       = ALC_AT(e, cls);
  ALC_AT(e, cls)   = loc;
  ALC_LEN(e, cls) += 1ull << cls;
  if (!DEVICE && ALC_LEN(e, cls) >= KEEP_WORDS) {
    heap_hand(e, cls);
  }
}

// Spare
// =====

INLINE void spare_free(Env e, Cls cls, Loc loc) {
  if (loc >= HEAP_OFF) {
    heap_free(e, cls, loc);
  }
}

// Term
// ====

#define term_make(tag, aux, loc) \
  (((u64)(tag) << 60) | ((u64)(aux) << 40) | (u64)(loc))

#define term_ctr(cid, loc) term_make(TAG_CTR, cid, loc)
#define term_pak(cid, loc) term_make(TAG_PAK, cid, loc)
#define term_clo(fid, loc) term_make(TAG_CLO, fid, loc)
#define term_buf(cls, loc) term_make(TAG_BUF, cls, loc)
#define term_tsk(fid, loc) term_make(TAG_TSK, fid, loc)

INLINE Term term_blk(bool arr, Cls cls, Loc loc) {
  return term_buf(cls, loc) | ((u64)arr << 61);
}

INLINE u64 term_tag(Term t) {
  return (t >> 60) & 0x7;
}

INLINE bool term_rfc(Term t) {
  return (t & RFC_BIT) != 0;
}

INLINE u64 term_aux(Term t) {
  return (t >> 40) & 0xFFFFF;
}

INLINE Loc term_loc(Term t) {
  return t & LOC_MASK;
}

// A static node (below the heap) is trivial, as is a captureless closure.
INLINE bool term_triv(Term t) {
  return term_tag(t) <= TAG_PAK || t == TERM_HOLE || term_loc(t) < HEAP_OFF;
}

OUTLINE Term rfc_wrap(Env e, Term t, u32 cnt) {
  if (term_tag(t) == TAG_CLO || term_tag(t) == TAG_TSK) {
    err_post(e.mem, ERR_RFCS);
    return t;
  }
  Loc r = heap_alloc(e, 0);
  e.mem[r] = ((u64)term_loc(t) << 24) | cnt;
  return (t & ~LOC_MASK) | RFC_BIT | r;
}

INLINE Term rfc_seal(Env e, Term t) {
  if (term_tag(t) != TAG_CTR || term_rfc(t)) {
    return t;
  }
  return rfc_wrap(e, t, 1);
}

INLINE u64 rfc_view(Env e, Loc r) {
  DEV u32* w = a32_at(e.mem, r);
  u64 cell = ((u64)a32_load(w + 1) << 32) | a32_load(w);
  if ((cell & RFC_CNT) == 1) {
    a32_acq(w);
  }
  return cell;
}

INLINE void rfc_bump(Env e, Loc r, u32 k) {
  u32 c = a32_add(a32_at(e.mem, r), k);
  if ((c & RFC_CNT) >= RFC_CNT - k) {
    err_post(e.mem, ERR_RFCS);
  }
}

INLINE Term term_keep(Env e, Term t) {
  if (term_rfc(t)) {
    rfc_bump(e, term_loc(t), 1);
    return t;
  }
  if (term_triv(t)) {
    return t;
  }
  return rfc_wrap(e, t, 2);
}

INLINE Loc term_peek(Env e, Term t) {
  if (term_rfc(t)) {
    return rfc_view(e, term_loc(t)) >> 24;
  }
  return term_loc(t);
}

// A fork's handle (BLK_SHR: an Array binder is hot) is a redirect: a plain
// load, and a match copies it and drops it.
#define blk_shr(t) (BLK_SHR && term_rfc(t))

INLINE Loc blk_loc(Corpus H, Term a) {
  return blk_shr(a) ? H[term_loc(a)] >> 24 : term_loc(a);
}

INLINE Cls blk_cls(Term t) {
  return (u32)term_aux(t) & 31;
}

#define buf_wcls(c) ((c) == 0 ? 0 : (c) - 1)

INLINE Cls blk_span(Term t) {
  Cls c = blk_cls(t);
  return term_tag(t) == TAG_ARR ? c : buf_wcls(c);
}

FAR void term_drop(Env e, Term t) {
  Corpus H = e.mem;
  u64  cur = 0;
  Term c0  = 0;
  u32  step = 0;
  for (;;) {
    if (!term_triv(t) && term_rfc(t)) {
      Loc      r = term_loc(t);
      DEV u32* p = a32_at(H, r);
      if ((a32_sub_rel(p, 1) & RFC_CNT) != 1) {
        t = 0;
      } else {
        a32_acq(p);
        t = (t & ~(RFC_BIT | LOC_MASK)) | (H[r] >> 24);
        heap_free(e, 0, r);
      }
    }
    if (!term_triv(t)) {
      u64 tag = term_tag(t);
      if (tag == TAG_BUF) {
        heap_free(e, blk_span(t), term_loc(t));
      } else {
        u32 aux = (u32)term_aux(t);
        Loc loc = term_loc(t);
        u32 n   = 0;
        Cls cls;
        if (tag == TAG_ARR) {
          cls = 64 | blk_cls(t);
        } else {
          u32 ar;
          if (tag == TAG_CTR) {
            ar = cid_arity(aux);
          } else if (tag == TAG_CLO) {
            ar = fid_arity(aux) - 1;
          } else {
            ar = fid_arity(aux);
          }
          n   = ar;
          cls = cls_fit(tag == TAG_TSK ? ar + 2 : ar);
        }
        c0 = H[loc];
        H[loc] = cur;
        cur = loc | ((u64)n << 48) | ((u64)cls << 56);
      }
    }
    for (;;) {
      if (err_spun(H, &step)) {
        return;
      }
      if (cur == 0) {
        return;
      }
      Loc  loc = cur & LOC_MASK;
      u32  i   = (u8)(cur >> 40);
      u32  n   = (u8)(cur >> 48);
      Cls  cls = (u32)(cur >> 56);
      bool arr = cls > 63;
      u32  j   = i;
      if (arr) {
        cls &= 63;
        n   = 1u << cls;
        if (i == 2) {
          j = (u32)H[loc + 1];
        }
      }
      if (j < n) {
        Term c = j == 0 ? c0 : H[loc + j];
        if (arr && j > 0) {
          H[loc + 1] = j + 1;
        }
        if (!arr || i < 2) {
          cur += 1ull << 40;
        }
        if (!term_triv(c)) {
          t = c;
          break;
        }
      } else {
        u64 up = H[loc];
        heap_free(e, cls, loc);
        cur = up;
      }
    }
  }
}

INLINE void term_sink(Env e, Term t) {
  if (!term_triv(t)) {
    term_drop(e, t);
  }
}

OUTLINE void span_fade(Env e, Term t, Loc src, u32 n) {
  for (u32 j = 0; j < n; j += 1) {
    Term f = e.mem[src + j];
    if (term_rfc(f)) {
      rfc_bump(e, term_loc(f), 1);
    } else if (!term_triv(f)) {
      err_post(e.mem, ERR_RFCS);
    }
  }
  term_drop(e, t);
}

INLINE Loc ctr_take(Env e, Term t, u32 n, THR Term* out) {
  Corpus H = e.mem;
  if (!term_rfc(t)) {
    for (u32 j = 0; j < n; j += 1) {
      out[j] = H[term_loc(t) + j];
    }
    return term_loc(t);
  }
  Loc r    = term_loc(t);
  u64 cell = rfc_view(e, r);
  Loc src  = cell >> 24;
  for (u32 j = 0; j < n; j += 1) {
    out[j] = H[src + j];
  }
  if ((cell & RFC_CNT) == 1) {
    heap_free(e, 0, r);
    return src;
  }
  span_fade(e, t, src, n);
  return 0;
}

INLINE Term term_word(Env e, Term w) {
  u32 x = 0;
  Term t = w;
  for (u32 i = 0; i < 32 && term_aux(t) == CID_WCON; i += 1) {
    Loc l = term_peek(e, t);
    x |= (u32)(e.mem[l] & 1) << i;
    t = e.mem[l + 1];
  }
  term_sink(e, w);
  return x;
}

// Blk
// ===

// A block owns one allocation in its physical class (an ARR of class
// c 2^c Terms in 2^c words, a BUF 2^c u32 in 2^buf_wcls(c) words) and
// blk_free returns it there. A match on ANode is blk_half twice: each
// half allocated in its class and copied, the source freed shallow by
// the high call (its elements moved; the emitter binds the low half
// first). ANode{l, r} is blk_node: the merged class, l and r copied
// and freed shallow. Array.clone is blk_copy: a BUF raw, an ARR's
// elements retained through blk_keep. A match to the leaves copies
// O(n log n) words where a view copied none; get, set, swap, size and
// new open no half.

#define BLK_ALLOC(n, w) \
  Loc n = heap_alloc(e, w); \
  if (err_seen(e.mem)) { \
    return term_buf(0, n); \
  }

INLINE DEV u32a* blk_ptr(Corpus H, Loc loc, u32 i) {
  return (DEV u32a*)(H + loc) + i;
}

INLINE Term blk_read(Corpus H, bool arr, Loc loc, u32 i) {
  if (arr) {
    return H[loc + i];
  }
  return (u64)*blk_ptr(H, loc, i);
}

INLINE void blk_write(Corpus H, bool arr, Loc loc, u32 i, Term v) {
  if (arr) {
    H[loc + i] = v;
  } else {
    *blk_ptr(H, loc, i) = (u32)v;
  }
}

INLINE u32 blk_at(Term a, U32 i, u32 lgs) {
  return ((u32)i & (u32)((1ull << (blk_cls(a) - lgs)) - 1)) << lgs;
}

INLINE Term blk_keep(Env e, Loc at) {
  Term w = e.mem[at];
  Term v = term_keep(e, w);
  if (v != w) {
    e.mem[at] = v;
  }
  return v;
}

INLINE void blk_fill(Env e, Loc dst, Loc src, u64 n, bool keep) {
  for (u64 j = 0; j < n; j += 1) {
    e.mem[dst + j] = keep ? blk_keep(e, src + j) : e.mem[src + j];
  }
}

INLINE void blk_free(Env e, Term t) {
  blk_shr(t) ? term_drop(e, t) : heap_free(e, blk_span(t), term_loc(t));
}

OUTLINE Term blk_copy(Env e, Term a) {
  bool arr = term_tag(a) == TAG_ARR;
  Cls cls = blk_span(a);
  BLK_ALLOC(dst, cls)
  blk_fill(e, dst, blk_loc(e.mem, a), 1ull << cls, arr);
  return term_blk(arr, blk_cls(a), dst);
}

INLINE Term blk_node(Env e, Term l, Term r) {
  Corpus H = e.mem;
  bool arr = term_tag(l) == TAG_ARR;
  Cls c = blk_cls(l);
  if (c != blk_cls(r) || c + 1 >= NCLS_ALL) {
    err_post(H, ERR_TAGS);
    return l;
  }
  Loc pl = blk_loc(H, l);
  Loc pr = blk_loc(H, r);
  BLK_ALLOC(n, arr ? c + 1 : c)
  if (!arr && c == 0) {
    H[n] = (u64)*blk_ptr(H, pl, 0) | ((u64)*blk_ptr(H, pr, 0) << 32);
  } else {
    u64 cw = 1ull << blk_span(l);
    blk_fill(e, n, pl, cw, arr && blk_shr(l));
    blk_fill(e, n + cw, pr, cw, arr && blk_shr(r));
  }
  blk_free(e, l);
  blk_free(e, r);
  return term_blk(arr, c + 1, n);
}

INLINE Term blk_half(Env e, Term a, u32 hi) {
  Corpus H = e.mem;
  bool arr = term_tag(a) == TAG_ARR;
  Cls c = blk_cls(a);
  if (c == 0) {
    err_post(H, ERR_TAGS);
    return a;
  }
  c -= 1;
  Cls cw = arr ? c : buf_wcls(c);
  Loc src = blk_loc(H, a);
  BLK_ALLOC(n, cw)
  if (!arr && c == 0) {
    H[n] = (u64)*blk_ptr(H, src, hi);
  } else {
    blk_fill(e, n, src + ((u64)hi << cw), 1ull << cw, arr && blk_shr(a));
  }
  if (hi) {
    blk_free(e, a);
  }
  return term_blk(arr, c, n);
}

INLINE Term blk_new(Env e, bool arr, Nat d, u32 lgs, u32 n, THR Term* v) {
  Corpus H = e.mem;
  if (d + lgs > 31) {
    err_post(H, ERR_ARRS);
    d = 0;
  }
  Cls c = (u32)d + lgs;
  BLK_ALLOC(l, arr ? c : buf_wcls(c))
  for (u32 j = 0; j < n; j += 1) {
    Term w = v[j];
    if (arr && d > 0 && !term_triv(w)) {
      if (d >= 24) {
        err_post(H, ERR_RFCS);
      } else if (term_rfc(w)) {
        rfc_bump(e, term_loc(w), (1u << d) - 1);
      } else {
        w = rfc_wrap(e, w, 1u << d);
      }
    }
    v[j] = w;
  }
  for (u64 i = 0; i < (1ull << c); i += 1) {
    blk_write(H, arr, l, (u32)i, i % (1u << lgs) < n ? v[i % (1u << lgs)] : 0);
  }
  return term_blk(arr, c, l);
}

// Ring
// ====

// planes LANES wide: a smaller bag has deeper rings in the same region
#define ring_word(H, r, w) ((H) + RING_OFF + (w) * LANES + (r))
#define ring_slot(H, r, p) ring_word(H, r, (p) & (RING_LEN - 1))
#define ring_get(H, r)     ((DEV u32*)ring_word(H, r, RING_LEN))
#define ring_put(H, r)     ((DEV u32*)ring_word(H, r, RING_LEN + 1))

INLINE u32 ring_lap(u32 pos) {
  return ~(u32)(pos / RING_LEN) & 1;
}

INLINE void ring_push(Corpus H, Ring r, Term tsk) {
  u32 pos = a32_add(ring_put(H, r), 1);
  if (pos - a32_load(ring_get(H, r)) >= RING_LEN) {
    err_post(H, ERR_RING);
    return;
  }
  DEV u32* lo = (DEV u32*)ring_slot(H, r, pos);
  a32_store(lo, (u32)tsk);
  a32_store_rel(lo + 1, (u32)(tsk >> 32) | (ring_lap(pos) << 31));
}

INLINE Ring ring_flip(u32 i) {
  return (i % CUBE_T << CUBE_LOG) + i / CUBE_T;
}

#define ring_pick(b, s, c) ((b) + (s) * (g32_add(c, 1) & (CUBE_T - 1)))

// Task
// ====

INLINE Loc task_node(Env e, Fid fid, Term cont, u32 idx, u32 rem) {
  u32 ar  = fid_arity(fid);
  Loc loc = heap_alloc(e, cls_fit(ar + 2));
  for (u32 i = 0; rem && i < ar; i += 1) {
    e.mem[loc + i] = TERM_HOLE;
  }
  e.mem[loc + ar]     = cont;
  e.mem[loc + ar + 1] = ((u64)idx << 32) | rem;
  return loc;
}

INLINE Loc task_tail(Term t) {
  return term_loc(t) + fid_arity((u32)term_aux(t));
}

INLINE Term task_deliver(Corpus H, Term cont, u32 idx, THR Term* v, u32 n) {
  Loc at = cont == TERM_HOLE ? H_ROOT_WORD : term_loc(cont) + idx;
  for (u32 j = 0; j < WL_RESW; j += 1) {
    if (j < n) {
      H[at + j] = v[j];
    }
  }
  if (cont == TERM_HOLE) {
    a32_store_rel(a32_at(H, H_ROOT_DONE), n + 1);
    return 0;
  }
  Loc tl = task_tail(cont);
  if (a32_sub_rel(a32_at(H, tl + 1), 1) == 1) {
    a32_acq(a32_at(H, tl + 1));
    return cont;
  }
  return 0;
}

INLINE void task_deal(Corpus H, Term join, u32 base, u32 stride, Cur cur) {
  Loc loc = term_loc(join);
  u32 ar  = fid_arity((u32)term_aux(join));
  u32 g   = 0;
  if (stride == 0) {
    u32 rem = (u32)H[loc + ar + 1];
    g = a32_add(a32_at(H, H_CURSOR), rem);
  }
  for (u32 i = 0; i < ar; i += 1) {
    Term k = H[loc + i];
    if (term_tag(k) == TAG_TSK) {
      H[loc + i] = TERM_HOLE;
      Ring to;
      if (stride != 0) {
        to = ring_pick(base, stride, cur);
      } else {
        to = ring_flip(g & (u32)(LANES - 1));
        g += 1;
      }
      ring_push(H, to, k);
    }
  }
}

// Root
// ====

INLINE bool root_done(Corpus H) {
  return a32_load_acq(a32_at(H, H_ROOT_DONE)) != 0;
}

static u32 root_take(Corpus H, THR Term* v) {
  u32 n = a32_load_acq(a32_at(H, H_ROOT_DONE)) - 1;
  for (u32 j = 0; j < n; j += 1) {
    v[j] = H[H_ROOT_WORD + j];
  }
  a32_store(a32_at(H, H_ROOT_DONE), 0);
  return n;
}

// Spins
// =====

// Work
// ====

// A host self-jump is a tail call: as a loop, MachineLICM hoisted eleven
// constants into symreg's entry (3.05 s against 2.51 s).
#if !DEVICE
#undef  WL_SPIN
#undef  WL_SPUN
#undef  WL_AGAIN
#define WL_SPIN
#define WL_SPUN
#define WL_AGAIN(F) __attribute__((musttail)) return WL_##F(WL_ALL)

typedef Reply (PRESERVE(preserve_none) *WlFn)(WL_SIG);
#define WL_X(F) WL_FN WL_##F(WL_SIG);
WL_TABLE WL_X(FID_ENTER)
#undef WL_X
#define WL_X(F) WL_##F,
static const WlFn wl_tab[] = { WL_TABLE };
#undef WL_X
#endif

static Reply work_loop(Env e, Stk sp, Term t, u32 seq) {
  WL_BANK
  u32 rn = 0;
  r0 = t;
#if DEVICE
  Fid fid   = FID_ENTER;
  u32 wpoll = 0;
  for (;;) {
  if (err_spun(e.mem, &wpoll)) {
    return 0;
  }
  switch (fid) {
#else
  return WL_FID_ENTER(WL_ALL);
}
#endif

// Segments
// ========

// A task enters through its words: a continuation's results ride r0.. and
// its parameters the stack; any other segment's parameters ride r0...
  WL_CASE(FID_ENTER)
  {
    Term t = r0;
    WL_OPEN
    Fid f   = (u32)term_aux(t);
    Loc a   = term_loc(t);
    u32 war = fid_arity(f);
    WL_FRAME(t)
    seq |= fid_nofk(f) << 1;
    if (fid_seqk(f)) {
      u32 rw = fid_resw(f);
      WL_LOAD(a + war - rw, rw)
      WL_ARGS(a, war - rw + 1)
    } else {
      WL_LOAD(a, war)
    }
    heap_free(e, cls_fit(war + 2), a);
    WL_DYN(f);
  }}

  WL_CASE(FID_IO_EMIT)
  {
    Term x = r0;
    WL_OPEN
    Loc l = heap_alloc(e, 0);
    e.mem[l] = x;
    r0 = term_ctr(CID_EMIT, l);
    WL_RETN(1);
  }}

  WL_CASE(FID_CLO_APPLY)
  {
    Term fun = r0;
    Term arg = r1;
    WL_OPEN
    Fid f    = (Fid)term_aux(fun);
    u32 war  = fid_arity(f) - 1;
    Loc a    = term_loc(fun);
    WL_LOAD(a, war)
    spare_free(e, cls_fit(war), a);
    WL_LAST(arg)
    WL_DYN(f);
  }}

  WL_CASE(FID_EXIT)
  {
    u32  n = rn;
    Term rv[WL_RESW];
    WL_SAVE(rv)
    WL_OPEN
    if (err_seen(e.mem)) {
      return 0;
    }
    sp -= 2 * LANE_STEP;
    Term cont = STK(0);
    u32  idx  = (u32)STK(1);
    if (cont != TERM_HOLE && fid_seqk((u32)term_aux(cont))) {
      Fid wf = (u32)term_aux(cont);
      Loc wa = term_loc(cont);
      u32 wn = fid_arity(wf);
      WL_FRAME(cont)
      seq = (seq & 1) | fid_nofk(wf) << 1;
      WL_ARGS(wa, wn - n + 1)
      heap_free(e, cls_fit(wn + 2), wa);
      WL_TAKE(rv)
      WL_DYN(wf);
    }
    return task_deliver(e.mem, cont, idx, rv, n);
  }}

#if DEVICE
  default: {
    err_post(e.mem, ERR_FIDS);
    return 0;
  }
  }
  }
}
#endif

// Monk
// ====

// One turn on a ring: its head task below put0 runs (a growing lane skips
// a fork-free one). The host grows a row ring by ring and works a ring
// until it drains; a device lane does both.
INLINE u32 monk_step(Env e, Stk stk, Ring rg, u32 put0, bool seq, u32 base,
  u32 stride, Cur cur) {
  Corpus   H   = e.mem;
  DEV u32* get = ring_get(H, rg);
  if (*get == put0) {
    return 0;
  }
  DEV u32* lo = (DEV u32*)ring_slot(H, rg, *get);
  u32      hi = a32_load_acq(lo + 1);
  Term     t  = (((u64)hi << 32) | a32_load(lo)) & ~RFC_BIT;
  if ((hi >> 31) != ring_lap(*get) || (!seq && fid_nofk((u32)term_aux(t)))) {
    return 0;
  }
  a32_store(get, *get + 1);
  u32 spin = 0;
  for (;;) {
    Reply r = work_loop(e, stk, t, seq);
    if (r == 0) {
      return 2;
    }
    if ((u32)H[task_tail(r) + 1] == 0) {
      if (err_spun(H, &spin)) {
        return 2;
      }
      if (stride != 0 && fid_nofk((u32)term_aux(r))) {
        ring_push(H, ring_pick(base, stride, cur), r);
        return 2;
      }
      t      = r;
      seq    = false;
      stride = 0;
      continue;
    }
    task_deal(H, r, base, stride, cur);
    return 1;
  }
}

// Dev
// ===

// TG_HOLD words of threadgroup memory (lane 0's write keeps them) hold
// one group per Apple core: without them bitonic runs 1.35x, kmeans
// 1.19x, matmul 1.13x. A grow pass ends when its group is full or nothing
// grew, as row_grow does, so a spine of forks unrolls whole.

#if DEVICE

INLINE void dev_cut(Env e) {
  if (err_seen(e.mem)) {
    return;
  }
  for (Cls c = 0; c < NCLS_ALL; c += 1) {
    u64 gen = (u64)KEEP(c) << c;
    while (ALC_LEN(e, c) >= gen) {
      Loc head = ALC_AT(e, c);
      Loc tail = head;
      for (u32 i = KEEP(c); --i;) {
        tail = e.mem[tail];
      }
      ALC_AT(e, c)    = e.mem[tail];
      ALC_LEN(e, c)  -= gen;
      e.mem[tail]     = 0;
      bank_push(e.mem, c, head);
    }
  }
}

// Pass 2, one group: each bank's [top, wr) slides onto rd, CUBE_T entries
// a step (loads, barrier, stores: rd <= top), off the host's pages.
INLINE void bank_pack(Corpus H, u32 lane) {
  for (Cls c = 0; c < NCLS_ALL; c += 1) {
    DEV Bank* b  = bank_at(H, c);
    u32       rd = b->rd;
    u32       n  = b->wr - b->top;
    for (u32 i = 0; i < n; i += CUBE_T) {
      Term v = i + lane < n ? H[b->off + b->top + i + lane] : 0;
      BAR();
      if (i + lane < n) {
        H[b->off + rd + i + lane] = v;
      }
    }
    BAR();
    if (lane == 0) {
      b->rd = b->wr = b->top = rd + n;
    }
  }
}

// One kernel, one pipeline: pass 0 grows the frontier (a task a lane a
// turn, votes between barriers), pass 1 works it (a lane drains its
// ring), pass 2 packs the banks; one call of monk_step, so the program
// compiles once.
#ifdef __METAL_VERSION__
kernel void bend_dev(Corpus H [[buffer(0)]], constant u32& pass [[buffer(1)]],
  threadgroup volatile u64* hold [[threadgroup(0)]],
  u32 grids [[threadgroups_per_grid]],
  u32 row [[threadgroup_position_in_grid]],
  u32 lane [[thread_position_in_threadgroup]]) {
#else
extern "C" __global__ void bend_dev(Corpus H, u32 pass) {
  extern __shared__ volatile u64 hold[];
  u32 grids = gridDim.x;
  u32 row   = blockIdx.x;
  u32 lane  = threadIdx.x;
#endif
  if (pass == 2) {
    bank_pack(H, lane);
    return;
  }
  u32  stride = grids == 1 ? CUBE_G : 1;
  u32  me     = row * CUBE_T + stride * lane;
  Ring rg     = pass ? ring_flip(me) : me;
  Env  e      = { H, H + ALC_OFF + me };
  Stk  stk    = (Stk)(H + STAK_OFF + me);
  if (lane == 0) {
    hold[0] = 0;
  }
  GA32 tg_cur, tg_grew, tg_has;
  g32_ini(&tg_cur);
  g32_ini(&tg_grew);
  g32_ini(&tg_has);
  BAR();
  u32 put0      = a32_load(ring_put(H, rg));
  u32 seen_has  = 0;
  u32 seen_grew = 0;
  for (;;) {
    if (pass) {
      if (*ring_get(H, rg) == put0 || err_seen(H)) {
        break;
      }
    } else {
      put0 = a32_load(ring_put(H, rg));
      u32 vote = put0 != a32_load(ring_get(H, rg));
      if (lane == 0 && (err_seen(H) || root_done(H))) {
        vote = CUBE_T;
      }
      g32_add(&tg_has, vote);
      BAR();
      u32 has = g32_get(&tg_has);
      if (has - seen_has >= CUBE_T) {
        break;
      }
      seen_has = has;
    }
    u32 ran = monk_step(e, stk, rg, put0, pass, pass ? rg : row * CUBE_T,
      pass ? 0 : stride, &tg_cur);
    if (!pass) {
      if (ran == 1) {
        g32_add(&tg_grew, 1);
      }
      BARD();
      u32 grew = g32_get(&tg_grew);
      if (grew == seen_grew) {
        break;
      }
      seen_grew = grew;
    }
  }
  dev_cut(e);
}

#endif

// Window
// ======

// The Linux kit's fill, the Mac's window_msl in the runtime's dialect:
// a ! build carries window_dev in its cubin, a host build walks the
// pixels itself. An Image is a quadtree over 2^k x 2^k: a Qua at level
// i splits its square in four (tl, tr, bl, br), a Qua under the pixels
// follows tl, a Pix is 0xRRGGBB.
#if defined(__linux__) || defined(BEND_RTC)

INLINE u32 window_pix(Corpus H, Term t, u32 k, u32 x, u32 y) {
  for (u32 i = k; term_tag(t) == TAG_CTR;) {
    u32 j = 0;
    if (i > 0) {
      i -= 1;
      j = ((y >> i) & 1) * 2 + ((x >> i) & 1);
    }
    Loc l = term_rfc(t) ? H[term_loc(t)] >> 24 : term_loc(t);
    t = H[l + j];
  }
  return (u32)term_loc(t) & 0xFFFFFF;
}

#ifdef BEND_RTC
extern "C" __global__ void window_dev(Corpus H, Term root, u32 w, u32 h,
  u32 k, u32* out) {
  u32 x = blockIdx.x * blockDim.x + threadIdx.x;
  u32 y = blockIdx.y * blockDim.y + threadIdx.y;
  if (x < w && y < h) {
    out[y * w + x] = window_pix(H, root, k, x, y);
  }
}
#endif

#endif

#if !DEVICE

// Row
// ===

static void row_grow(Env e, Stk stk, u32 base, u32 stride, u32 want) {
  Corpus H = e.mem;
  u32 cur = 0;
  for (;;) {
    u32 put0[CUBE_T];
    u32 has = 0;
    for (u32 i = 0; i < CUBE_T; i += 1) {
      put0[i] = *ring_put(H, base + i * stride);
      has += put0[i] != *ring_get(H, base + i * stride);
    }
    if (root_done(H) || has >= want) {
      return;
    }
    u32 grew = 0;
    u32 ran  = 0;
    for (u32 i = 0; i < CUBE_T && ran != 2; i += 1) {
      ran   = monk_step(e, stk, base + i * stride, put0[i], false, base,
        stride, &cur);
      grew += ran == 1;
    }
    if (grew == 0) {
      return;
    }
  }
}

// Pool
// ====

static void* pool_try(void* at, u64 bytes) {
  return mmap(at, bytes, PROT_READ | PROT_WRITE,
    MAP_PRIVATE | MAP_ANON | MAP_NORESERVE, -1, 0);
}

static void* pool_mmap(u64 bytes) {
  void* p = pool_try(NULL, bytes);
  if (p == MAP_FAILED) {
    err_fail("reservation failed");
  }
  return p;
}

static Term* pool_stack(void) {
  u64   len = 1ull << 31;
  char* p   = pool_mmap(len + 16384 + SIGSTKSZ);
  if (mprotect(p + len, 16384, PROT_NONE) != 0) {
    err_fail("stack guard failed");
  }
  stack_t ss = { .ss_sp = p + len + 16384, .ss_size = SIGSTKSZ };
  sigaltstack(&ss, NULL);
  struct sigaction sa = { .sa_handler = err_trap, .sa_flags = SA_ONSTACK };
  sigaction(SIGSEGV, &sa, NULL);
  sigaction(SIGBUS, &sa, NULL);
  return (Term*)p;
}

static void* pool_work(void* arg) {
  Term* stk  = pool_stack();
  u64   seen = 0;
  for (;;) {
    pthread_mutex_lock(&pool_lock);
    while (atomic_load_explicit(&pool_tick, memory_order_acquire) == seen) {
      pthread_cond_wait(&pool_wake, &pool_lock);
    }
    pthread_mutex_unlock(&pool_lock);
    seen = atomic_load_explicit(&pool_tick, memory_order_acquire);
    Env e = { CORPUS, ALC[1 + (u32)(uintptr_t)arg] };
    for (;;) {
      u32 r = atomic_fetch_add_explicit(&pool_row, 1, memory_order_relaxed);
      if (r >= (pool_grow ? CUBE_G : LANES / LINE)) {
        break;
      }
      if (pool_grow) {
        row_grow(e, stk, r * CUBE_T, 1, CUBE_T);
      } else {
        u32  step = CUBE_T / LINE;
        Ring row  = r / step * CUBE_T;
        for (Ring rg = row + r % step; rg < row + CUBE_T; rg += step) {
          u32 put0 = a32_load(ring_put(e.mem, rg));
          while (*ring_get(e.mem, rg) != put0 && !err_seen(e.mem)) {
            monk_step(e, stk, rg, put0, true, rg, 0, NULL);
          }
        }
      }
    }
    u32 done = atomic_fetch_add_explicit(&pool_done, 1, memory_order_release);
    if (done + 1 == pool_size) {
      pthread_mutex_lock(&pool_lock);
      pthread_cond_broadcast(&pool_wake);
      pthread_mutex_unlock(&pool_lock);
    }
  }
}

OUTLINE void pool_open(void) {
  static bool up;
  if (up) {
    return;
  }
  up = true;
  for (u32 w = 0; w < pool_size; w += 1) {
    pthread_t tid;
    if (pthread_create(&tid, NULL, pool_work, (void*)(uintptr_t)w)) {
      err_fail("pthread_create");
    }
  }
}

// The CPUs this process may use: affinity mask under the cgroup quota
static int cpu_read(const char* path, long* a, long* b) {
  FILE* f = fopen(path, "r");
  int   n = f == NULL ? 0 : fscanf(f, "%ld %ld", a, b);
  if (f != NULL) {
    fclose(f);
  }
  return n;
}

static long cpu_count(void) {
  long n = sysconf(_SC_NPROCESSORS_ONLN);
#ifdef __linux__
  cpu_set_t set;
  if (sched_getaffinity(0, sizeof set, &set) == 0) {
    n = CPU_COUNT(&set);
  }
  long q = 0;
  long p = 0;
  if (cpu_read("/sys/fs/cgroup/cpu.max", &q, &p) != 2) {
    cpu_read("/sys/fs/cgroup/cpu/cpu.cfs_quota_us", &q, &p);
    cpu_read("/sys/fs/cgroup/cpu/cpu.cfs_period_us", &p, &p);
  }
  if (q > 0 && p > 0 && (q + p - 1) / p < n) {
    n = (q + p - 1) / p;
  }
#endif
  return n;
}

OUTLINE void pool_turn(bool grow) {
  pool_grow = grow;
  atomic_store_explicit(&pool_row, 0, memory_order_relaxed);
  atomic_store_explicit(&pool_done, 0, memory_order_relaxed);
  pthread_mutex_lock(&pool_lock);
  atomic_fetch_add_explicit(&pool_tick, 1, memory_order_release);
  pthread_cond_broadcast(&pool_wake);
  while (atomic_load_explicit(&pool_done, memory_order_acquire) < pool_size) {
    pthread_cond_wait(&pool_wake, &pool_lock);
  }
  pthread_mutex_unlock(&pool_lock);
}

// Gpu
// ===

// gpu_make compiles the device program and, given a path, writes it as
// <binary>.gpu (--gpu-build, run by bend -o): Metal's binary archive
// of the pipeline (keyed by the compiled function, so a wrong file
// misses), CUDA's cubin behind a hash of the text. A launch loads it,
// else notes and compiles (Metal's OS cache keeps that pipeline; CUDA
// writes the file).

static const char* gpu_path(void) {
  static char path[4096];
  u32 n = sizeof path - 8;
#ifdef __APPLE__
  _NSGetExecutablePath(path, &n);
#else
  path[readlink("/proc/self/exe", path, n)] = 0;
#endif
  return strcat(path, ".gpu");
}

static void gpu_note(const char* path) {
  fprintf(stderr, "bend: compiling the GPU program (%s is missing or"
    " stale)\n", path);
}

#if !BEND_CUDA
#define gpu_map pool_mmap
#endif

#if BEND_METAL || BEND_CUDA

static void gpu_kernel(u32 pass, u32 groups);

static void gpu_run(u32 f) {
  if (f < CUBE_T) {
    gpu_kernel(0, 1);
  }
  if (f < LANES) {
    gpu_kernel(0, CUBE_G);
  }
  gpu_kernel(1, CUBE_G);
  gpu_kernel(2, 1);
}

#endif

#if BEND_CUDA

static u64 gpu_hash(void) {
  u64 key = 14695981039346656037ull ^ CUBE_LOG;
  for (const char* p = BEND_SRC; *p != 0; p += 1) {
    key = (key ^ (u8)*p) * 1099511628211ull;
  }
  return key;
}

#endif

#if BEND_METAL

static bool gpu_probe(void) {
  return (gpu_dev = MTLCreateSystemDefaultDevice()) != nil;
}

static MTLComputePipelineDescriptor* gpu_desc(void) {
  NSError* err = nil;
  MTLCompileOptions* opts = [MTLCompileOptions new];
  opts.mathMode = MTLMathModeSafe;
  opts.preprocessorMacros = @{ @"CUBE_LOG": @(CUBE_LOG) };
  id<MTLLibrary> lib = [gpu_dev newLibraryWithSource:@(BEND_SRC) options:opts
    error:&err];
  if (!lib) {
    err_fail([[err localizedDescription] UTF8String]);
  }
  MTLComputePipelineDescriptor* d = [MTLComputePipelineDescriptor new];
  d.computeFunction = [lib newFunctionWithName:@"bend_dev"];
  return d;
}

static bool gpu_make(const char* path) {
  NSError* err = nil;
  id<MTLBinaryArchive> ar = [gpu_dev
    newBinaryArchiveWithDescriptor:[MTLBinaryArchiveDescriptor new] error:&err];
  if (![ar addComputePipelineFunctionsWithDescriptor:gpu_desc() error:&err]) {
    err_fail([[err localizedDescription] UTF8String]);
  }
  return [ar serializeToURL:[NSURL fileURLWithPath:@(path)] error:&err];
}

static id<MTLComputePipelineState> gpu_pipe(MTLComputePipelineDescriptor* d,
  id<MTLBinaryArchive> ar) {
  NSError* err = nil;
  d.binaryArchives = ar ? @[ar] : @[];
  id<MTLComputePipelineState> pso = [gpu_dev
    newComputePipelineStateWithDescriptor:d
    options:ar ? MTLPipelineOptionFailOnBinaryArchiveMiss : 0 reflection:nil
    error:&err];
  if (!pso && !ar) {
    err_fail([[err localizedDescription] UTF8String]);
  }
  return pso;
}

static u64 gpu_span(void) {
  u64 span = [gpu_dev recommendedMaxWorkingSetSize];
  u64 most = [gpu_dev maxBufferLength];
  span = span < most ? span : most;
  return span < (2ull << 30) ? span : 2ull << 30;
}

static void gpu_load(u64 bytes) {
  gpu_buf = [gpu_dev newBufferWithBytesNoCopy:CORPUS length:bytes
    options:MTLResourceStorageModeShared
      | MTLResourceHazardTrackingModeUntracked deallocator:nil];
  if (!gpu_buf) {
    err_fail("the GPU span is more than the device has");
  }
  @autoreleasepool {
    gpu_que = [gpu_dev newCommandQueue];
    const char* path = gpu_path();
    MTLBinaryArchiveDescriptor* ad = [MTLBinaryArchiveDescriptor new];
    ad.url = [NSURL fileURLWithPath:@(path)];
    MTLComputePipelineDescriptor* d = gpu_desc();
    id<MTLBinaryArchive> ar = [gpu_dev newBinaryArchiveWithDescriptor:ad
      error:nil];
    gpu_pso = ar ? gpu_pipe(d, ar) : nil;
    if (!gpu_pso) {
      gpu_note(path);
      gpu_pso = gpu_pipe(d, nil);
    }
  }
}

static void gpu_kernel(u32 pass, u32 groups) {
  [gpu_enc setComputePipelineState:gpu_pso];
  [gpu_enc setBuffer:gpu_buf offset:0 atIndex:0];
  [gpu_enc setBytes:&pass length:sizeof pass atIndex:1];
  [gpu_enc setThreadgroupMemoryLength:TG_HOLD * 8 atIndex:0];
  [gpu_enc dispatchThreadgroups:MTLSizeMake(groups, 1, 1)
    threadsPerThreadgroup:MTLSizeMake(CUBE_T, 1, 1)];
  [gpu_enc memoryBarrierWithScope:MTLBarrierScopeBuffers];
}

static void gpu_pass(u32 f) {
  @autoreleasepool {
    id<MTLCommandBuffer> cb = [gpu_que commandBuffer];
    gpu_enc = [cb computeCommandEncoder];
    gpu_run(f);
    [gpu_enc endEncoding];
    [cb commit];
    [cb waitUntilCompleted];
    if ([cb error]) {
      err_fail([[[cb error] localizedDescription] UTF8String]);
    }
  }
}

#elif BEND_CUDA

// the bag from the device: a group of 128 lanes per 64 KB of L2, a power of
// two from 16 to 128 groups. Apple keeps the 128 the bag was tuned on: on an
// M4 (10 cores) 32 groups ran bitonic 1.85 -> 1.29 s, but the light one-pass
// benches 1.25x, their lanes four times fewer.
static void gpu_shape(int units) {
  CUBE_LOG = 31 - CLZ(units < 16 ? 16 : units > 128 ? 128 : units);
}

static bool gpu_probe(void) {
  int       managed = 0;
  CUcontext ctx;
  // one stream, so one hardware queue: the default 8 each cost a channel
  // at context creation and teardown, about half of the startup
  setenv("CUDA_DEVICE_MAX_CONNECTIONS", "1", 0);
  if (cuInit(0) == CUDA_SUCCESS && cuDeviceGet(&gpu_dev, 0) == CUDA_SUCCESS) {
    cuDeviceGetAttribute(&managed,
      CU_DEVICE_ATTRIBUTE_CONCURRENT_MANAGED_ACCESS, gpu_dev);
  }
  int l2 = 1 << 23;
  cuDeviceGetAttribute(&l2, CU_DEVICE_ATTRIBUTE_L2_CACHE_SIZE, gpu_dev);
  gpu_shape(l2 >> 16);
  return managed != 0
    && cuDevicePrimaryCtxRetain(&ctx, gpu_dev) == CUDA_SUCCESS
    && cuCtxSetCurrent(ctx) == CUDA_SUCCESS;
}

static Corpus gpu_map(u64 bytes) {
  CUdeviceptr p = 0;
  if (cuMemAllocManaged(&p, bytes, CU_MEM_ATTACH_GLOBAL) != CUDA_SUCCESS) {
    err_fail("corpus reservation failed");
  }
#if CUDA_VERSION >= 13000
  cuMemAdvise(p, bytes, CU_MEM_ADVISE_SET_PREFERRED_LOCATION,
    (CUmemLocation){ CU_MEM_LOCATION_TYPE_DEVICE, gpu_dev });
#else
  cuMemAdvise(p, bytes, CU_MEM_ADVISE_SET_PREFERRED_LOCATION, gpu_dev);
#endif
  return (Corpus)(uintptr_t)p;
}

static bool gpu_make(const char* path) {
  int cc[2] = {0, 0};
  cuDeviceGetAttribute(cc,
    CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MAJOR, gpu_dev);
  cuDeviceGetAttribute(cc + 1,
    CU_DEVICE_ATTRIBUTE_COMPUTE_CAPABILITY_MINOR, gpu_dev);
  char arch[40];
  char bag[24];
  snprintf(arch, sizeof arch, "--gpu-architecture=sm_%d%d", cc[0], cc[1]);
  snprintf(bag, sizeof bag, "-DCUBE_LOG=%u", CUBE_LOG);
  const char* opts[] = { arch, bag, "--fmad=false", "-default-device" };
  nvrtcProgram prog;
  if (nvrtcCreateProgram(&prog, BEND_SRC, "bend.cu", 0, NULL, NULL)
    != NVRTC_SUCCESS) {
    err_fail("cannot compile the CUDA library");
  }
  if (nvrtcCompileProgram(prog, 4, opts) != NVRTC_SUCCESS) {
    size_t n = 0;
    nvrtcGetProgramLogSize(prog, &n);
    char* log = calloc(n + 1, 1);
    if (log != NULL && nvrtcGetProgramLog(prog, log) == NVRTC_SUCCESS) {
      fprintf(stderr, "%s\n", log);
    }
    err_fail("cannot compile the CUDA library");
  }
  size_t len = 0;
  nvrtcGetCUBINSize(prog, &len);
  char* bin = malloc(len);
  if (bin == NULL || nvrtcGetCUBIN(prog, bin) != NVRTC_SUCCESS) {
    err_fail("cannot load the CUDA library");
  }
  nvrtcDestroyProgram(&prog);
  u64   key = gpu_hash();
  FILE* out = path == NULL ? NULL : fopen(path, "wb");
  bool  ok  = out != NULL && fwrite(&key, 8, 1, out) == 1
    && fwrite(bin, 1, len, out) == len && fclose(out) == 0;
  if (cuModuleLoadData(&gpu_lib, bin) != CUDA_SUCCESS) {
    err_fail("cannot load the CUDA library");
  }
  free(bin);
  return path == NULL || ok;
}

static u64 gpu_span(void) {
  size_t span = 0;
  cuDeviceTotalMem(&span, gpu_dev);
  return span;
}

static void gpu_load(u64 bytes) {
  const char* path = gpu_path();
  int         fd   = open(path, O_RDONLY);
  struct stat st   = { 0 };
  u64         key  = 0;
  char*       bin  = fd < 0 || fstat(fd, &st) != 0 || st.st_size <= 8 ? NULL
    : mmap(NULL, st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
  if (bin != NULL && bin != MAP_FAILED) {
    memcpy(&key, bin, 8);
  }
  if (key != gpu_hash()
    || cuModuleLoadData(&gpu_lib, bin + 8) != CUDA_SUCCESS) {
    gpu_note(path);
    gpu_make(path);
  }
  if (cuModuleGetFunction(&gpu_pso, gpu_lib, "bend_dev") != CUDA_SUCCESS) {
    err_fail("cannot load the GPU program");
  }
}

static void gpu_kernel(u32 pass, u32 groups) {
  void* args[] = { &CORPUS, &pass };
  if (cuLaunchKernel(gpu_pso, groups, 1, 1, CUBE_T, 1, 1, TG_HOLD * 8, NULL,
    args, NULL) != CUDA_SUCCESS) {
    err_fail("device launch failed");
  }
}

static void gpu_pass(u32 f) {
  gpu_run(f);
  if (cuCtxSynchronize() != CUDA_SUCCESS) {
    err_fail("device fault");
  }
}

#else

#define gpu_probe() false
#define gpu_make(p) true
#define gpu_span()  0
#define gpu_load(b)
#define gpu_pass(f)

#endif

// Cube
// ====

static void cube_run(Corpus H, bool gpu) {
  for (;;) {
    u32 f = a32_load(a32_at(H, H_CURSOR));
    a32_store(a32_at(H, H_CURSOR), 0);
    if (root_done(H)) {
      return;
    }
    if (f == 0) {
      err_fail("frontier drained without a result");
    }
    if (gpu) {
      gpu_pass(f);
    } else {
      // Under a unit (CUBE_T / LINE a row) per thread, the column grows to
      // the rows that give one; no more: each touches a page of every plane.
      if (f * (CUBE_T / LINE) < pool_size) {
        row_grow((Env){ H, ALC[0] }, io_stk, 0, CUBE_G,
          (pool_size + CUBE_T / LINE - 1) / (CUBE_T / LINE));
      }
      if (f < CUBE) {
        pool_turn(true);
      }
      pool_turn(false);
    }
    u32 ec = a32_load(a32_at(H, H_ERROR_CODE));
    if (ec != 0) {
      err_post(H, ec);
    }
  }
}

// Corpus
// ======

// The cores map 8 GiB at a high base and double it in place, a hint then
// a check (MAP_FIXED would replace a neighbour), so one base holds every
// Loc and a run pays for the room it reaches. The banks lie past the pages
// and move up at each step. The GPU maps its whole span once.

static u64 corpus_size;

static void* corpus_map(u64 size) {
  u64   hint = 1ull << 45;
  void* p    = pool_try((void*)hint, size);
  while (p != (void*)hint && hint > size) {
    if (p != MAP_FAILED) {
      munmap(p, size);
    }
    hint /= 2;
    p     = pool_try((void*)hint, size);
  }
  if (p == MAP_FAILED) {
    err_fail("reservation failed");
  }
  return p;
}

static void corpus_lay(Corpus H, u64 size) {
  u64 span = size / 8;
  u64 cap  = span > HEAP_OFF ? (span - HEAP_OFF) / (PAGE_LEN + 10) : 0;
  if (cap <= CUBE) {
    err_fail("the GPU span is under the rings, stacks and a page per lane");
  }
  cap = cap < ~0u ? cap : ~0u - 1;
  u64 at = HEAP_OFF + (cap << PAGE_BITS);
  for (u32 c = 0; c < NCLS_ALL; c += 1) {
    Bank* b = bank_at(H, c);
    memcpy(H + at, H + b->off, b->wr * sizeof(u64));
    b->off  = at;
    at     += 2 * (cap >> ((c < NCLS ? NCLS : c) - PAGE_BITS));
  }
  corpus_size = size;
  a32_store_rel(a32_at(H, H_CAP), (u32)cap);
}

static bool corpus_grow(Corpus H, u64 need) {
  bool ok = true;
  LOCK(bank_lock);
  while (ok && need > a32_load(a32_at(H, H_CAP))) {
    u64   more = corpus_size;
    char* at   = (char*)H + more;
    void* got  = io_gpu || more >= 1ull << 43 ? MAP_FAILED
      : pool_try(at, more);
    ok = got == at;
    if (ok) {
      corpus_lay(H, more * 2);
    } else if (got != MAP_FAILED) {
      munmap(got, more);
    }
  }
  UNLOCK(bank_lock);
  return ok;
}

static Corpus corpus_setup(bool gpu, long threads, u64 bytes) {
  io_gpu     = gpu;
  KEEP_WORDS = gpu ? CHUNK : CAP_WORDS;
  u64 dflt   = gpu ? gpu_span() : 1ull << 33;
  u64 size   = (gpu && bytes != 0 ? bytes : dflt) & ~16383ull;
  CORPUS     = gpu ? gpu_map(size) : corpus_map(size);
  Corpus H   = CORPUS;
#if BEND_CUDA
  if (gpu) {
    cuMemsetD8((CUdeviceptr)(uintptr_t)H, 0, STAK_OFF * 8);
    cuCtxSynchronize();
  }
#endif
  corpus_lay(H, size);
  memcpy(H + STAT_OFF, STAT_IMG, STAT_LEN * sizeof(u64));
  a32_store(a32_at(H, H_BUMP), 1);
  if (gpu) {
    gpu_load(size);
  }
  pool_size = threads < 1 ? 1 : threads < CUBE_T ? threads : CUBE_T;
  return H;
}

OUTLINE Term corpus_eval(Corpus H, Term t) {
  Env  e = { H, ALC[0] };
  Term rv[WL_RESW];
  for (;;) {
    Reply r = work_loop(e, io_stk, t, !BANGS && pool_size == 1);
    if (r == 0) {
      if (root_done(H)) {
        break;
      }
      err_fail("solo delivery lost");
    }
    if ((u32)H[task_tail(r) + 1] == 0) {
      t = r;
      if (io_gpu && fid_bangs((u32)term_aux(t))) {
        Loc  tl   = task_tail(t);
        Term cont = H[tl];
        u32  idx  = (u32)(H[tl + 1] >> 32) & 0xFFFF;
        H[tl]     = TERM_HOLE;
        a32_store(a32_at(H, H_CURSOR), 1);
        ring_push(H, 0, t);
        cube_run(H, true);
        Term p = task_deliver(H, cont, idx, rv, root_take(H, rv));
        if (root_done(H)) {
          break;
        }
        if (p == 0) {
          err_fail("seam delivery lost");
        }
        t = p;
      }
      continue;
    }
    task_deal(H, r, 0, 0, (Cur)0);
    pool_open();
    cube_run(H, false);
    break;
  }
  root_take(H, rv);
  return rv[0];
}

// Io
// ==

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <sys/socket.h>

#define IO_READ 1
#define IO_TIME 2
#define IO_PARK TERM_HOLE

// Base's opaque, linear handles pack host fds/pointers into aux/loc:
// no forging, copying, reuse or host wrapper.
#define io_hand(v)   term_make(TAG_PAK, (u64)(v) >> 40, (u64)(v) & LOC_MASK)
#define io_hand_v(t) (((u64)term_aux(t) << 40) | term_loc(t))

struct IoWork;
typedef void (*IoCall)(struct IoWork* w);
typedef Term (*IoPack)(Env e, struct IoWork* w);

// IoWork ::=
//   | IoWork(hand, made, word, size, data, text, code, call, pack)
typedef struct IoWork {
  intptr_t hand;
  intptr_t made;
  u32      word;
  u64      size;
  char*    data;
  char*    text;
  u32      code;
  IoCall   call;
  IoPack   pack;
} IoWork;

typedef Term (*Effect)(Env e, Term* f, IoWork* w);

// IoEff ::=
//   | IoEff(run, ask)
typedef struct {
  Effect run;
  u32    ask;
} IoEff;

static IoEff io_eff_rows[1 << 16];
static u32   io_live;

static u64 io_tick(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (u64)ts.tv_sec * 1000000000ull + (u64)ts.tv_nsec;
}

OUTLINE void* io_mem(void* mem) {
  if (mem == NULL) {
    err_fail("host allocation failed");
  }
  return mem;
}

static int io_sys_addr(const char* host, u32 port, struct sockaddr_in* at) {
  memset(at, 0, sizeof(*at));
  at->sin_family = AF_INET;
  at->sin_port   = htons((uint16_t)port);
  for (const char* p = host; *p != 0; p += 1) {
    bool zero = *p == '0' && p[1] >= '0' && p[1] <= '9';
    if ((p == host || p[-1] == '.') && zero) {
      return -1;
    }
  }
  return port > 65535 || inet_pton(AF_INET, host, &at->sin_addr) != 1
    ? -1 : 0;
}

// The program's arguments (IO.args).
static int    io_argc;
static char** io_argv;

static void io_eff(u32 cid, Effect run, u32 need) {
  io_eff_rows[cid] = (IoEff){ run, need };
}

static u64 io_sys_end(IoWork* w, ssize_t n) {
  w->code = n < 0 ? (u32)errno : 0;
  return n < 0 ? 0 : (u64)n;
}

// cont(item) is the next request (run by io_exec). Parked, word/time/evts
// hold fd/deadline/readiness; pack resumes. Leading work permits IoWork*
// to IoAct* casts.
// IoAct ::=
//   | IoAct(work, cont, item, time, evts, next)
typedef struct IoAct {
  IoWork        work;
  Term          cont;
  Term          item;
  u64           time;
  short         evts;
  struct IoAct* next;
} IoAct;

// IoQue ::=
//   | IoQue(head, last)
typedef struct {
  IoAct* head;
  IoAct* last;
} IoQue;

static IoQue io_runs;
static IoQue io_park;
static IoQue io_jobs;

static void io_push(IoQue* q, IoAct* a) {
  a->next = NULL;
  *(q->head == NULL ? &q->head : &q->last->next) = a;
  q->last = a;
}

static IoAct* io_pop(IoQue* q) {
  IoAct* a = q->head;
  q->head  = a->next;
  return a;
}

static void io_spawn(Term m) {
  IoAct* a = io_mem(calloc(1, sizeof(IoAct)));
  a->cont  = m;
  a->item  = term_clo(FID_IO_EMIT, 0);
  io_push(&io_runs, a);
  io_live += 1;
}

// Park until evts (POLLIN/POLLOUT; 0 ignores fd) or time (0: no deadline).
// The loop calls more: a value resumes, IO_PARK re-parks.
static Term io_wait_on(IoWork* w, int fd, short evts, u64 time, IoPack more) {
  IoAct* a     = (IoAct*)w;
  a->work.word = (u32)fd;
  a->work.pack = more;
  a->time      = time;
  a->evts      = evts;
  io_push(&io_park, a);
  return IO_PARK;
}

// Parked deadline (0: none).
static u64 io_wait_time(IoWork* w) {
  return ((IoAct*)w)->time;
}

OUTLINE void io_out(FILE* h, const char* data, u64 len) {
  if (fwrite(data, 1, len, h) != len) {
    err_fail("a short write on a standard stream");
  }
}

OUTLINE void io_sync(void) {
  if (fflush(stdout) != 0) {
    err_fail("a short write on a standard stream");
  }
}

// the edge is UTF-8
static u64 io_utf8(char* buf, u64 c) {
  u64 k = c < 0x80 ? 1 : c < 0x800 ? 2 : c < 0x10000 ? 3 : 4;
  for (u64 i = k; i > 1; i -= 1) {
    buf[i - 1] = (char)(0x80 | (c & 0x3F));
    c >>= 6;
  }
  buf[0] = (char)(k == 1 ? c : (0xF00 >> k) | c);
  return k;
}

OUTLINE char* io_cstr(Env e, Term s, u64* len) {
  u64   cap = 64;
  u64   n   = 0;
  char* buf = io_mem(malloc(cap));
  while (term_aux(s) == CID_SCON) {
    Term fb[2];
    spare_free(e, cls_fit(2), ctr_take(e, s, 2, fb));
    if (n + 5 > cap) {
      cap *= 2;
      buf = io_mem(realloc(buf, cap));
    }
    n += io_utf8(buf + n, fb[0]);
    s = fb[1];
  }
  buf[n] = 0;
  *len = n;
  return buf;
}

OUTLINE void io_errs(Env e, Term s) {
  u64   n    = 0;
  char* text = io_cstr(e, s, &n);
  io_sync();
  io_out(stderr, text, n);
  io_out(stderr, "\n", 1);
  free(text);
}

#define io_nul(s, n) (strlen(s) != (n))

#define io_seal(e, t, cid) (cid_hot(cid) ? rfc_seal(e, t) : (t))

static Term io_node(Env e, u64 cid, Term a, Term b) {
  Loc l = heap_alloc(e, 1);
  e.mem[l]     = io_seal(e, a, cid);
  e.mem[l + 1] = io_seal(e, b, cid);
  return term_ctr(cid, l);
}

// io_str decodes UTF-8 as WHATWG does: the lead byte sets the count of
// continuation bytes and the range of the second; a byte that breaks the
// sequence (or the end) yields one U+FFFD and is read again as a lead.
static Term io_str(Env e, const char* p, u64 n) {
  Term s    = term_pak(CID_SNIL, 0);
  Loc  hole = 0;
  u64  c = 0, need = 0, lo = 0x80, hi = 0xBF;
  for (u64 i = 0; i < n || need > 0; i += 1) {
    u64 b = i < n ? (uint8_t)p[i] : 0x100;
    if (need > 0 && (b < lo || b > hi)) {
      need = 0;
      c    = 0xFFFD;
      i   -= 1;
    } else if (need > 0) {
      lo = 0x80;
      hi = 0xBF;
      c  = (c << 6) | (b & 0x3F);
      if (--need > 0) {
        continue;
      }
    } else if (b < 0x80) {
      c = b;
    } else if (b < 0xC2 || b > 0xF4) {
      c = 0xFFFD;
    } else {
      need = b < 0xE0 ? 1 : b < 0xF0 ? 2 : 3;
      lo   = b == 0xE0 ? 0xA0 : b == 0xF0 ? 0x90 : 0x80;
      hi   = b == 0xED ? 0x9F : b == 0xF4 ? 0x8F : 0xBF;
      c    = b & (0x3F >> need);
      continue;
    }
    Loc  l = heap_alloc(e, 1);
    Term t = term_ctr(CID_SCON, l);
    e.mem[l] = c;
    if (hole == 0) {
      s = t;
    } else {
      e.mem[hole] = io_seal(e, t, CID_SCON);
    }
    hole = l + 1;
  }
  if (hole != 0) {
    e.mem[hole] = io_seal(e, term_pak(CID_SNIL, 0), CID_SCON);
  }
  return s;
}

#define io_tup(e, a, b) io_node(e, CID_TUPLE, a, b)
#define io_done(e, v)   io_box(e, CID_DONE, v)

static Term io_box(Env e, u64 cid, Term v) {
  Loc l = heap_alloc(e, 0);
  e.mem[l] = io_seal(e, v, cid);
  return term_ctr(cid, l);
}

static Term io_fail(Env e, u32 code, const char* text) {
  const char* s = text != NULL ? text : strerror((int)code);
  Term t = io_tup(e, code, io_str(e, s, strlen(s)));
  return io_box(e, CID_FAIL, t);
}

static lock           io_gate = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t io_bell = PTHREAD_COND_INITIALIZER;
static u32            io_busy;
static u32            io_size;
static int            io_wake_fd[2];

static void io_take(Env e) {
  IoAct*  acts[64];
  ssize_t n;
  while ((n = read(io_wake_fd[0], acts, sizeof acts)) > 0) {
    for (u32 i = 0; i < (u32)n / sizeof(IoAct*); i += 1) {
      IoAct* a = acts[i];
      a->item  = a->work.pack(e, &a->work);
      io_push(&io_runs, a);
      io_busy -= 1;
    }
  }
}

static void* io_help(void* arg) {
  for (;;) {
    pthread_mutex_lock(&io_gate);
    while (io_jobs.head == NULL) {
      pthread_cond_wait(&io_bell, &io_gate);
    }
    IoAct* a = io_pop(&io_jobs);
    pthread_mutex_unlock(&io_gate);
    a->work.call(&a->work);
    while (write(io_wake_fd[1], &a, sizeof a) != sizeof a) {
    }
  }
}

// Run call on a helper thread, then pack on the loop to resume the effect.
static Term io_work(IoWork* w, IoCall call, IoPack pack) {
  w->call  = call;
  w->pack  = pack;
  io_busy += 1;
  if (io_busy > io_size && io_size < IO_HELP) {
    pthread_t tid;
    if (pthread_create(&tid, NULL, io_help, NULL)) {
      err_fail("pthread_create");
    }
    pthread_detach(tid);
    io_size += 1;
  }
  pthread_mutex_lock(&io_gate);
  io_push(&io_jobs, (IoAct*)w);
  pthread_cond_signal(&io_bell);
  pthread_mutex_unlock(&io_gate);
  return IO_PARK;
}

// Consume cont's request node; the effect returns a value or IO_PARK.
static Term io_exec(Env e, IoWork* w) {
  IoAct* a = (IoAct*)w;
  Term   fs[256];
  u32    c = (u32)term_aux(a->cont);
  u32    n = cid_arity(c);
  spare_free(e, cls_fit(n), ctr_take(e, a->cont, n, fs));
  a->cont = fs[n - 1];
  return io_eff_rows[c].run(e, fs, w);
}

// macOS poll misses FIFO EOF. Size select sets to the highest fd;
// _DARWIN_UNLIMITED_SELECT allows fds past FD_SETSIZE.
static bool io_bit(u8* set, int fd, bool put) {
  u8* at = set + fd / 8;
  *at |= put << fd % 8;
  return *at >> fd % 8 & 1;
}

static void io_wait(Env e) {
  int top  = io_wake_fd[0];
  u64 soon = 0;
  for (IoAct* a = io_park.head; a != NULL; a = a->next) {
    if (a->time != 0 && (soon == 0 || a->time < soon)) {
      soon = a->time;
    }
    if (a->evts != 0 && (int)a->work.word > top) {
      top = (int)a->work.word;
    }
  }
  u64 len = (u64)top / 64 * 8 + 8;
  u8* set[2] = { io_mem(calloc(2, len)), NULL };
  set[1] = set[0] + len;
  io_bit(set[0], io_wake_fd[0], true);
  for (IoAct* a = io_park.head; a != NULL; a = a->next) {
    if (a->evts != 0) {
      io_bit(set[a->evts == POLLOUT], (int)a->work.word, true);
    }
  }
  u64 tick = io_tick();
  u64 ms = soon > tick ? (soon - tick) / 1000000 + 1 : 0;
  struct timeval tv = { ms / 1000, ms % 1000 * 1000 };
  io_sync();
  while (select(top + 1, (fd_set*)set[0], (fd_set*)set[1], NULL,
    soon == 0 ? NULL : &tv) < 0) {
    if (errno != EINTR) {
      err_fail("the poller failed");
    }
  }
  if (io_bit(set[0], io_wake_fd[0], false)) {
    io_take(e);
  }
  u64   now  = io_tick();
  IoQue todo = io_park;
  io_park = (IoQue){0};
  while (todo.head != NULL) {
    IoAct* a   = io_pop(&todo);
    bool   due = (a->evts != 0
        && io_bit(set[a->evts == POLLOUT], (int)a->work.word, false))
      || (a->time != 0 && a->time <= now);
    if (!due) {
      io_push(&io_park, a);
      continue;
    }
    Term x = a->work.pack(e, &a->work);
    if (x != IO_PARK) {
      a->item = x;
      io_push(&io_runs, a);
    }
  }
  free(set[0]);
}

${NATIVE.IO}
// Show
// ====

#if MAIN_PURE

// A pure main's value, spelled as term_show spells it: d is a node of
// SHOW_DESC (see show_main), w the value's words. A boxed Data reads its
// arm by cid off a Term (packed, or a node), an inline one by tag off
// its words.
static void show_val(Env e, u32 d, const Term* w, char chain);

// char_show: an escape, a \u{hex}, else the code point in UTF-8
static void show_chr(u64 c, char q) {
  char b[4];
  int  k = c == 10 ? 'n' : c == 9 ? 't' : c == 13 ? 'r' : c == 0 ? '0'
    : c == 92 || c == (u64)q ? (int)c : 0;
  if (k != 0) {
    printf("\\%c", k);
  } else if (c < 32 || c == 127 || (c >= 0xD800 && c <= 0xDFFF)
    || c > 0x10FFFF) {
    printf("\\u{%llx}", (unsigned long long)c);
  } else {
    fwrite(b, 1, io_utf8(b, c), stdout);
  }
}

// The shortest text that reads back, as a literal: a point before an e
static void show_f32(u32 x) {
  char  buf[40];
  int   n  = f32_text(buf, f32_unbox(x));
  char* ep = memchr(buf, 'e', n);
  int   m  = ep == NULL ? n : (int)(ep - buf);
  buf[n] = 0;
  if (strpbrk(buf, ".ni") == NULL) {
    printf("%.*s.0%s", m, buf, buf + m);
  } else {
    fputs(buf, stdout);
  }
}

static void show_arr(Env e, u32 d, Term t, u32 lo, u32 c) {
  if (c > SHOW_DESC[d + 2]) {
    c -= 1;
    show_arr(e, d, t, lo, c);
    fputs(", ", stdout);
    show_arr(e, d, t, lo + (1u << c), c);
  } else {
    Term v[1u << c];
    for (u32 j = 0; j < 1u << c; j += 1) {
      v[j] = blk_read(e.mem, term_tag(t) == TAG_ARR, term_peek(e, t), lo + j);
    }
    show_val(e, SHOW_DESC[d + 1], v, 0);
  }
}

// chain is the bracket of the [a, b] or (a, b) this value continues, or
// 0: a Con or Nil spells a list, a Tuple a tuple, their tails continue
static void show_val(Env e, u32 d, const Term* w, char chain) {
  const u32* D = SHOW_DESC;
  Term one;
  char zs[4];
  u32  zn = 0;
  for (bool tail = true; tail;) switch (tail = false, D[d]) {
    case 0: printf("%u", (u32)w[0]); break;
    case 1: show_f32((u32)w[0]); break;
    case 2: printf("%llun", (unsigned long long)w[0]); break;
    case 3:
      putchar('\'');
      show_chr(D[d + 1] != 0 ? term_loc(w[0]) : w[0], '\'');
      putchar('\'');
      break;
    case 4:
      putchar('"');
      for (Term s = w[0]; term_aux(s) == CID_SCON;) {
        Loc l = term_peek(e, s);
        show_chr(e.mem[l], '"');
        s = e.mem[l + 1];
      }
      putchar('"');
      break;
    case 5: fputs("{==}", stdout); break;
    case 6:
      putchar('[');
      show_arr(e, d, w[0], 0, blk_cls(w[0]));
      putchar(']');
      break;
    default: {
      Term t   = w[0];
      bool box = D[d + 1] != 0;
      u32  key = box ? (u32)term_aux(t) : D[d + 2] > 1 ? (u32)t : 0;
      u32  a   = d + 3;
      for (u32 i = 0; box ? D[a + 1] != key : i != key; i += 1) {
        a += 3 + 2 * D[a + 2];
      }
      if (box) {
        one = term_loc(t);
        w   = term_tag(t) == TAG_PAK ? &one : e.mem + term_peek(e, t);
      }
      const char* k = SHOW_NAMES[D[a]];
      char o = '{';
      char z = '}';
      if (strcmp(k, "Con") == 0 || strcmp(k, "Nil") == 0) {
        o = '[';
        z = ']';
      } else if (strcmp(k, "Tuple") == 0) {
        o = '(';
        z = ')';
      }
      if (o == '{') {
        printf("%s{", k);
      } else if (chain != o) {
        putchar(o);
      }
      if (o == '{' || chain != o) {
        zs[zn++] = z;
      }
      for (u32 j = 0; j < D[a + 2]; j += 1) {
        if (o == '[' ? j == 0 && chain == o : j > 0) {
          fputs(", ", stdout);
        }
        if (j == 1 && o != '{') {
          tail  = true;
          chain = o;
          d     = D[a + 4 + 2 * j];
          w     = w + D[a + 3 + 2 * j];
        } else {
          show_val(e, D[a + 4 + 2 * j], w + D[a + 3 + 2 * j], 0);
        }
      }
    }
  }
  while (zn > 0) {
    putchar(zs[--zn]);
  }
}

#endif

// The continuation applied to the item is the next request.
static int io_step(Env e, IoAct* a) {
  for (;;) {
    Loc  ap  = task_node(e, FID_CLO_APPLY, TERM_HOLE, 0, 0);
    e.mem[ap]     = a->cont;
    e.mem[ap + 1] = a->item;
    Term req = corpus_eval(e.mem, term_tsk(FID_CLO_APPLY, ap));
    u32  c   = (u32)term_aux(req);
    Loc  at  = term_peek(e, req);
    if (c == CID_EMIT) {
      term_drop(e, req);
      free(a);
      io_live -= 1;
      return -1;
    }
    if (c == CID_HALT) {
      io_errs(e, e.mem[at + 1]);
      return (int)(u32)e.mem[at];
    }
    if (io_eff_rows[c].run == NULL) {
      err_fail("an alien request");
    }
    u32 need = io_eff_rows[c].ask;
    u32 word = (u32)(need & IO_READ ? io_hand_v(e.mem[at]) : e.mem[at]);
    a->cont  = req;
    if (need != 0) {
      io_wait_on(&a->work, (int)word, need & IO_READ ? POLLIN : 0,
        need & IO_TIME ? io_tick() + (u64)word * 1000000ull : 0, io_exec);
      return -1;
    }
    Term x = io_exec(e, &a->work);
    if (x == IO_PARK) {
      return -1;
    }
    a->item = x;
  }
}

OUTLINE int io_loop(Corpus H) {
  Env e = { H, ALC[0] };
  io_stk = pool_stack();
  signal(SIGPIPE, SIG_IGN);
  if (pipe(io_wake_fd) | fcntl(io_wake_fd[0], F_SETFL, O_NONBLOCK)) {
    err_fail("the event loop failed to open");
  }
  Term m = corpus_eval(H, term_tsk(MAIN_FID, task_node(e, MAIN_FID,
    TERM_HOLE, 0, 0)));
#if MAIN_PURE
  show_val(e, 0, H + H_ROOT_WORD, 0);
  putchar('\n');
  return 0;
#endif
  io_spawn(m);
  for (u32 n = 0;; n += 1) {
    if (io_runs.head == NULL) {
      if (io_live == 0) {
        return 0;
      }
      if (io_park.head == NULL && io_busy == 0) {
        io_sync();
        fprintf(stderr, "bend: deadlock: every computation waits on a"
          " channel\n");
        return 1;
      }
      io_wait(e);
      continue;
    }
    if ((n & 63) == 0 && io_busy != 0) {
      io_take(e);
    }
    int code = io_step(e, io_pop(&io_runs));
    if (code >= 0) {
      return code;
    }
  }
}

// Chan
// ====

// ChanRow ::=
//   | ChanRow(gen, next, room, size, head, live, shut, ring, wait)
typedef struct {
  u32   gen;
  u32   next;
  u32   room;
  u32   size;
  u32   head;
  u32   live;
  u32   shut;
  Term* ring;
  IoQue wait;
} ChanRow;

// A channel is Data: its handle is copied and may outlive the row, so it
// names the row by index and generation, a freed row waits on a list and
// comes back one generation up, and a stale copy finds no row (closed).
static ChanRow* chan_rows;
static u32      chan_len;
static u32      chan_idle = ~0u;

#define chan_some(e, v) io_box(e, CID_SOME, v)
#define chan_bool(b)    term_pak((b) ? CID_TRUE : CID_FALSE, 0)

static Term chan_open(u32 room) {
  u32 i = chan_idle;
  if (i != ~0u) {
    chan_idle = chan_rows[i].next;
  } else {
    if (chan_len == 1u << 24) {
      err_fail("more than 16777216 channels at once");
    }
    if ((chan_len & (chan_len - 1)) == 0) {
      chan_rows = io_mem(realloc(chan_rows,
        (chan_len == 0 ? 1 : 2 * chan_len) * sizeof(ChanRow)));
    }
    i = chan_len;
    chan_len += 1;
    chan_rows[i].gen = 0;
  }
  ChanRow* row = &chan_rows[i];
  row->gen  += 1;
  row->room  = room;
  row->size  = 0;
  row->head  = 0;
  row->live  = 1;
  row->shut  = 0;
  row->ring  = room == 0 ? NULL : io_mem(malloc(room * sizeof(Term)));
  row->wait.head = NULL;
  row->wait.last = NULL;
  return io_hand(((u64)row->gen << 24) | i);
}

static ChanRow* chan_at(Term t) {
  u64      v   = io_hand_v(t);
  u32      i   = (u32)v & 0xFFFFFF;
  ChanRow* row = i < chan_len ? &chan_rows[i] : NULL;
  return row != NULL && row->live && row->gen == (u32)(v >> 24) ? row : NULL;
}

// Parks the effect's activation on row with item: a sent value, or
// TERM_HOLE for a receiver.
static Term chan_park(ChanRow* row, IoWork* w, Term item) {
  IoAct* a = (IoAct*)w;
  a->item  = item;
  io_push(&row->wait, a);
  return IO_PARK;
}

static Term chan_wake(ChanRow* row, Term x) {
  IoAct* a  = io_pop(&row->wait);
  Term item = a->item;
  a->item   = x;
  io_push(&io_runs, a);
  return item;
}

static Term chan_take(ChanRow* row) {
  Term v = row->ring[row->head];
  row->head = (row->head + 1) % row->room;
  row->size -= 1;
  if (row->wait.head != NULL) {
    Term item = chan_wake(row, chan_bool(true));
    row->ring[(row->head + row->size) % row->room] = item;
    row->size += 1;
  }
  return v;
}

static void chan_free(ChanRow* row) {
  free(row->ring);
  row->live = 0;
  row->next = chan_idle;
  chan_idle = (u32)(row - chan_rows);
}

static void chan_shut(Env e, ChanRow* row) {
  row->shut = 1;
  while (row->wait.head != NULL) {
    bool rcv = row->wait.head->item == TERM_HOLE;
    Term x = rcv ? term_pak(CID_NONE, 0) : chan_bool(false);
    term_sink(e, chan_wake(row, x));
  }
  if (row->size == 0) {
    chan_free(row);
  }
}

// Requests
// ========

// Cli
// ===

static void cli_fail(const char* msg, const char* arg) {
  fprintf(stderr, "bend: %s%s\n", msg, arg != NULL ? arg : "");
  exit(1);
}

// Main
// ====

int main(int argc, char** argv) {
  long thr = 0;
  int  gpu = -1;
  u64  mem = 0;
  io_argv = argv + 1;
  for (int i = 1; i < argc; i += 1) {
    const char* a = argv[i];
    const char* v = i + 1 < argc ? argv[i + 1] : NULL;
    if (strcmp(a, "--") == 0) {
      while (i + 1 < argc) {
        io_argv[io_argc++] = argv[++i];
      }
    } else if (strcmp(a, "--help") == 0) {
      printf(CLI_HELP, argv[0]);
      return 0;
    } else if (strcmp(a, "--gpu-build") == 0) {
      if (gpu_probe() && !gpu_make(gpu_path())) {
        cli_fail("cannot write ", gpu_path());
      }
      return 0;
    } else if (strcmp(a, "--threads") == 0) {
      char* end = NULL;
      thr = v != NULL ? strtol(v, &end, 10) : 0;
      if (thr < 1 || end == NULL || *end != '\0') {
        cli_fail("expected a thread count of 1 or more after --threads", NULL);
      }
      i += 1;
    } else if (strcmp(a, "--gpu") == 0) {
      char*  end = NULL;
      double n   = v != NULL ? strtod(v, &end) : 0;
      u64    mul = end == NULL ? 0 : strcmp(end, "GB") == 0 ? 1ull << 30
        : strcmp(end, "MB") == 0 ? 1ull << 20 : 0;
      if (v != NULL && strcmp(v, "off") == 0) {
        gpu = 0;
      } else if (v != NULL && (strcmp(v, "on") == 0 || (mul != 0 && n > 0))) {
        gpu = 1;
        mem = (u64)(n * (double)mul);
      } else {
        cli_fail("expected on, off or a size like 4GB after --gpu", NULL);
      }
      i += 1;
    } else {
      io_argv[io_argc++] = argv[i];
    }
  }
  bool dev = gpu != 0 && BANGS != 0 && gpu_probe();
  if (gpu == 1 && BANGS != 0 && !dev) {
    cli_fail("--gpu on, but this binary found no GPU device", NULL);
  }
  Corpus H  = corpus_setup(dev, thr > 0 ? thr : cpu_count(), mem);
  int code  = io_loop(H);
  io_sync();
  return code;
}

#endif
`.slice(1);

// RuntimeJs
// =========

const RUNTIME: string = String.raw`
${NATIVE.JS}
// Array
// =====

function array_new(d, v) {
  if (d > 31n) {
    throw "bend: ${ERRS[8]}";
  }
  return Array(2 ** Number(d)).fill(v);
}

// An unbalanced tree fails, as in C.
function array_node(a, b) {
  if (a.length !== b.length) {
    throw "bend: ${ERRS[2]}";
  }
  return a.concat(b);
}

function array_rmw(a, i, f) {
  const at = i % a.length;
  const old = a[at];
  a[at] = f(old);
  return {$: "Tuple", fst: a, snd: old};
}

// Run
// ===

function run_jump(f, x) {
  return {$: "$JMP", f: f, x: x};
}

function run_tail(f, x) {
  return {$: "$JMP", f: f.j?.f === f ? f.j : f, x: [x]};
}

function run_clo(j) {
  const f = (x) => run_loop(j(x));
  f.j = j;
  j.f = f;
  return f;
}

function run_loop(r) {
  while (r !== null && typeof r === "object" && r.$ === "$JMP") {
    r = r.f(...r.x);
  }
  return r;
}

function run_lib(f, n) {
  return (...a) => a.length < n ? run_lib((...b) => f(...a, ...b), n - a.length)
    : run_loop(f(...a));
}
`.slice(1);

const RUNTIME_MAIN: string = String.raw`
// Cli
// ===

// A JS program runs one thread and no GPU: --threads and --gpu do nothing.
let cli_args = [];

function cli(argv) {
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === "--") {
      cli_args.push(...argv.slice(i + 1));
      break;
    } else if (argv[i] === "--help") {
      io_out(1, io_bytes("usage: " + process.argv[1] + "\n"));
      process.exit(0);
    } else if (argv[i] === "--threads" || argv[i] === "--gpu") {
      i += 1;
    } else {
      cli_args.push(argv[i]);
    }
  }
}

// Show
// ====

// char_show: an escape, a \u{hex}, else the code point
function show_chr(c, q) {
  const k = { 10: "n", 9: "t", 13: "r", 0: "0", 92: "\\" }[c]
    ?? (c === q.codePointAt(0) ? q : null);
  return k !== null ? "\\" + k : c < 32 || c === 127
    ? "\\u{" + c.toString(16) + "}" : String.fromCodePoint(c);
}

// A pure main's value, spelled as term_show spells it: d is a node of
// the descriptor D over the names N (see show_main), v the value, chain
// the bracket of the [a, b] or (a, b) it continues, or 0.
function show_val(D, N, d, v, chain) {
  if (D[d] === 7) {
    const fs = Object.values(typeof v === "boolean"
      ? { $: v ? "True" : "False" } : v);
    let a = d + 3;
    for (; N[D[a]] !== fs[0]; a += 3 + 2 * D[a + 2]) {}
    let o = "{";
    let z = "}";
    if (fs[0] === "Con" || fs[0] === "Nil") {
      o = "[";
      z = "]";
    } else if (fs[0] === "Tuple") {
      o = "(";
      z = ")";
    }
    let s = o === "{" ? fs[0] + "{" : chain === o ? "" : o;
    for (const [j, f] of fs.slice(1).entries()) {
      if (o === "[" ? j === 0 && chain === o : j > 0) {
        s += ", ";
      }
      s += show_val(D, N, D[a + 4 + 2 * j], f, j === 1 && o !== "{" ? o : 0);
    }
    return o === "{" || chain !== o ? s + z : s;
  }
  return D[d] === 0 ? String(v)
    : D[d] === 1 ? f32_show(v).replace(/^-?\d+(?=e|$)/, "$&.0")
    : D[d] === 2 ? v + "n"
    : D[d] === 3 ? "'" + show_chr(v.codePointAt(0), "'") + "'"
    : D[d] === 4 ? "\"" + [...v].map((c) =>
      show_chr(c.codePointAt(0), "\"")).join("") + "\""
    : D[d] === 5 ? "{==}"
    : "[" + v.map((x) => show_val(D, N, D[d + 1], x, 0)).join(", ") + "]";
}

// Io
// ==

function io_exit(main, show) {
  try {
    if (show !== null) {
      io_out(1, io_bytes(show_val(...show, 0, run_loop(main()), 0) + "\n"));
      process.exit(0);
    }
    process.exit(io_run(main));
  } catch (e) {
    io_errs(String(e));
    process.exit(1);
  }
}

function io_out(fd, data) {
  const fs = require("fs");
  let at = 0;
  while (at < data.length) {
    try {
      at += fs.writeSync(fd, data, at, data.length - at);
    } catch (e) {
      if (e.code === "EAGAIN" || e.code === "EINTR") {
        continue;
      }
      try {
        fs.writeSync(2, "bend: a short write on a standard stream\n");
      } catch (o) {
      }
      process.exit(1);
    }
  }
}

function io_errs(message) {
  io_out(2, io_bytes(message + "\n"));
}

function io_sys() {
  if (globalThis.BEND_SYS === undefined) {
    const ffi = require("bun:ffi");
    const mac = process.platform === "darwin";
    const err = mac ? "__error" : "__errno_location";
    // Darwin's extended select supports high fds.
    const sel = mac ? "select$DARWIN_EXTSN" : "select";
    const T = { i: "i32", u: "u32", U: "u64", I: "i64", p: "ptr",
      c: "cstring" };
    // Apple arm64 stacks variadic fcntl flags: use the ninth fixed arg.
    // Other targets use the third.
    const vari = mac && process.arch === "arm64";
    const lib = ffi.dlopen(mac ? "libSystem.dylib" : "libc.so.6",
      Object.fromEntries(("socket:iii>i bind:ipu>i listen:ii>i connect:ipu>i"
        + " accept:ipp>i send:ipUi>I recv:ipUi>I read:ipU>I pread:ipUI>I"
        + " sendto:ipUipu>I recvfrom:ipUipp>I close:i>i setsockopt:iiipu>i"
        + " " + sel + ":ipppp>i"
        + (vari ? " fcntl:iiiiiiiii>i" : " fcntl:iii>i") + " getsockopt:iiipp>i"
        + " strerror:i>c " + err + ":>p").split(" ").map((s) => {
        const [name, args, ret] = s.split(/[:>]/);
        return [name, { args: [...args].map((a) => T[a]), returns: T[ret] }];
      }))).symbols;
    const fcntl = (fd, cmd, arg) => vari
      ? lib.fcntl(fd, cmd, 0, 0, 0, 0, 0, 0, arg)
      : lib.fcntl(fd, cmd, arg);
    globalThis.BEND_SYS = { ...lib, fcntl, select: lib[sel],
      ptr: ffi.ptr, mac,
      errno: () => ffi.read.i32(lib[err](), 0) };
  }
  return globalThis.BEND_SYS;
}

function io_fail(code) {
  return { $: "Fail",
    error: io_tup(code >>> 0, String(io_sys().strerror(code))) };
}

function io_done(value) {
  return { $: "Done", value };
}

function io_tup(...xs) {
  return xs.reduceRight((snd, fst) => ({ $: "Tuple", fst, snd }));
}

function io_bytes(text) {
  return new TextEncoder().encode(text);
}

function io_text(b, n) {
  return new TextDecoder("utf-8", { ignoreBOM: true }).decode(b.subarray(0, n));
}

function io_addr(host, port) {
  const part = host.split(".");
  const deci = (p) => /^(0|[1-9]\d{0,2})$/.test(p) && Number(p) < 256;
  if (port > 65535 || part.length !== 4 || !part.every(deci)) {
    return null;
  }
  const b = new Uint8Array(16);
  const head = io_sys().mac ? [16, 2] : [2, 0];
  b.set([...head, port >> 8, port & 255, ...part.map(Number)]);
  return b;
}

function io_push(fun, arg, fresh) {
  const io = globalThis.BEND_IO;
  io.runs.push({ fun, arg });
  io.live += fresh ? 1 : 0;
}

function io_wait(io) {
  const soon = io.waits.reduce((m, w) => Math.min(m, w.at ?? m), Infinity);
  const ms = soon === Infinity ? -1
    : Math.max(0, Math.ceil(soon - performance.now()));
  const fds = io.waits.filter((w) => w.fd !== undefined);
  const top = fds.reduce((m, w) => Math.max(m, w.fd), 0);
  const len = (top >> 6 << 3) + 8;
  const set = new Uint8Array(2 * len);
  const at = (w) => (w.out ? len : 0) + (w.fd >> 3);
  for (const w of fds) {
    set[at(w)] |= 1 << (w.fd & 7);
  }
  const tv = new BigInt64Array([BigInt(ms / 1000 | 0),
    BigInt(ms % 1000 * 1000)]);
  const sys = io_sys();
  sys.select(top + 1, sys.ptr(set), sys.ptr(set, len), null,
    ms < 0 ? null : sys.ptr(tv));
  const now = performance.now();
  io.waits = io.waits.filter((w) => {
    const ready = w.at <= now || w.fd !== undefined
      && set[at(w)] & 1 << (w.fd & 7);
    if (ready) {
      io_push(io_wake, w, false);
    }
    return !ready;
  });
}

// Resume k with more's value; undefined means re-parked.
function io_wake(w) {
  const x = w.more();
  return x === undefined ? undefined : w.k(x);
}

// Park for read/write (out) or deadline at (performance.now()).
// Undefined fd/at disables that source.
function io_park_on(fd, out, k, more, at) {
  globalThis.BEND_IO.waits.push({ fd, out, k, more, at });
}

function io_run(m) {
  const io = { runs: [], live: 0, waits: [] };
  globalThis.BEND_IO = io;
  try {
    io_push(run_loop(m()), (x) => ({ $: "Emit", value: x }), true);
    for (;;) {
      if (io.runs.length === 0) {
        if (io.live === 0) {
          return 0;
        }
        if (io.waits.length === 0) {
          io_errs("bend: deadlock: every computation waits on a channel");
          return 1;
        }
        io_wait(io);
        continue;
      }
      const s = io.runs.shift();
      let op = s.fun(s.arg);
      while (op !== undefined) {
        if (op.$ === "Emit") {
          io.live -= 1;
          break;
        }
        if (op.$ === "Halt") {
          io_errs(op.message);
          return op.code;
        }
        const need = op.need?.() ?? {};
        if (need.time || need.read) {
          const more = () => op.run(...op.args, op.kont);
          io_park_on(need.read ? op.args[0] : undefined, false, op.kont, more,
            need.read ? undefined : performance.now() + Number(op.args[0]));
          break;
        }
        const x = op.run(...op.args, op.kont);
        if (x === undefined) {
          break;
        }
        op = op.kont(x);
      }
    }
  } catch (req) {
    if (req instanceof RangeError) {
      throw "bend: ${ERRS[7]}";
    }
    if (req?.$ !== "$FFI") {
      throw req;
    }
    io_errs("bend: ${ERRS[2]}");
    return 1;
  }
}

// Chan
// ====

// A parked receiver holds CHAN_RECV: the C lane parks TERM_HOLE, and a
// program can make neither. A sent value may be null (an erased proof).
const CHAN_RECV = Symbol();

function chan_wake(row, x) {
  const w = row.wait.shift();
  io_push(w.cont, x, false);
  return w.item;
}

function chan_take(row) {
  const v = row.ring.shift();
  if (row.wait.length > 0) {
    row.ring.push(chan_wake(row, true));
  }
  return v;
}

// A handle is the row (a stale copy keeps it, shut).
function chan_shut(row) {
  row.shut = true;
  while (row.wait.length > 0) {
    chan_wake(row, row.wait[0].item === CHAN_RECV ? { $: "None" } : false);
  }
}
`.slice(1);

const TAB_BAD = /\b(?!(?:fround|imul|Number|BigInt)\()\w+\(/;
