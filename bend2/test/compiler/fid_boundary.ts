// Usage: bun bend2/test/compiler/fid_boundary.ts
// The term tag/aux/loc split, the task-word index, the FID arity table and
// the FID dispatch table must carry an actual FID above 65,535. Compile the
// exact macro text from comp.ts with clang-19 and exercise index 65,536.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

const root = path.resolve(import.meta.dir, "../..");
const source = fs.readFileSync(path.join(root, "compiler/upstream/comp.ts"), "utf8");

function must(pattern: RegExp, what: string): string {
  const m = pattern.exec(source);
  assert.ok(m !== null, `comp.ts has ${what}`);
  return m[0];
}

const termMake = must(/#define term_make\(tag, aux, loc\) \\\n  \(\(\(u64\)\(tag\) << 57\) \| \(\(u64\)\(aux\) << 40\) \| \(u64\)\(loc\)\)/, "the 57/40 term split");
const termAux = must(/INLINE u64 term_aux\(Term t\) \{\n  return \(t >> 40\) & 0x1FFFF;\n\}/, "the 17-bit aux read");
const termTag = must(/INLINE u64 term_tag\(Term t\) \{\n  return \(t >> 57\) & 0x3f;\n\}/, "the 6-bit tag read");
const stk = must(/STK\(1\) = \(wtw >> 32\) & 0xFFFFFFFF;/, "the 32-bit task-word index");

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "bend-fid-boundary-"));
try {
  const c = `
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
typedef uint64_t Term;
typedef uint64_t Loc;
typedef uint32_t Fid;
typedef uint32_t Cls;
#define u64 uint64_t
#define u32 uint32_t
#define INLINE static inline
#define RFC_BIT (1ull << 63)
#define TAG_CLO 3ull
#define TAG_TSK 5ull
#define LOC_MASK ((1ull << 40) - 1)
#define HEAP_OFF (1ull << 39)
${termMake}
#define term_clo(fid, loc) term_make(TAG_CLO, fid, loc)
#define term_tsk(fid, loc) term_make(TAG_TSK, fid, loc)
${termTag}
INLINE Loc term_loc(Term t) { return t & LOC_MASK; }
${termAux}
INLINE bool term_rfc(Term t) { return (t & RFC_BIT) != 0; }
/* the actual table pattern from compile_tables: CONSTV u8 FID_ARITY_T[] = { ... } */
#define FID_LEN 65537
static const uint8_t FID_ARITY_T[FID_LEN] = { [65536] = 7 };
#define fid_arity(x) ((u32)FID_ARITY_T[x])
static int hit(Fid f) { return f == 65536 ? 1 : 0; }
static int (*const wl_tab[FID_LEN])(Fid) = { [65536] = hit };
int main(void) {
  const Fid f = 65536;
  Term c = term_clo(f, 0);
  assert(term_aux(c) == 65536);
  assert(term_tag(c) == TAG_CLO);
  assert(term_loc(c) == 0);
  Term t = term_tsk(f, 0);
  assert(term_aux(t) == 65536);
  assert(term_tag(t) == TAG_TSK);
  /* the 40-bit Loc is not constrained by the wider aux */
  Loc loc = LOC_MASK - HEAP_OFF;
  Term deep = term_clo(f, loc);
  assert(term_loc(deep) == loc);
  assert(term_aux(deep) == 65536);
  /* the task word carries the full 32-bit continuation index */
  static uint64_t stack[3];
  #define STK(I) stack[(I)]
  uint64_t wtw = ((uint64_t)f << 32) | 1;
  uint32_t idx;
  ${stk}
  idx = (uint32_t)STK(1);
  assert(idx == 65536);
  assert(fid_arity(f) == 7);
  assert(wl_tab[f](f) == 1);
  printf("PASS fid %u aux %llu tag %llu loc %llu idx %u arity %u dispatch %d\\n",
    f, (unsigned long long)term_aux(c), (unsigned long long)term_tag(c),
    (unsigned long long)term_loc(deep), idx, fid_arity(f), wl_tab[f](f));
  return 0;
}
`;
  const cfile = path.join(dir, "fid_boundary.c");
  const bin = path.join(dir, "fid_boundary");
  fs.writeFileSync(cfile, c);
  execFileSync("clang-19", ["-std=c11", "-O2", cfile, "-o", bin], { stdio: "inherit" });
  const out = execFileSync(bin, [], { encoding: "utf8" });
  assert.match(out, /PASS fid 65536 aux 65536 tag 3 loc 549755813887 idx 65536 arity 7 dispatch 1/);
  console.log(out.trim());
} finally {
  fs.rmSync(dir, { recursive: true, force: true });
}
