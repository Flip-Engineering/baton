// Usage: bun bend2/test/compiler/lent_binding_tail_drop.ts
// A definition that owns a parameter and lends it, for the last time, inside an
// argument of its tail call must drop it before the jump. trim_nl of
// bend2/src/git/text.bend has this form: join("\n", split_lines(s)). The emitted
// C called the split loop and jumped to join without a drop, so every call kept
// its argument allocated (issue #1662: an observer reached tens of GB).
import assert from "node:assert/strict";
import * as path from "node:path";

import * as Bend from "../../compiler/upstream/bend.ts";
import * as Comp from "../../compiler/upstream/comp.ts";

const fixture = path.join(import.meta.dir, "fixtures/lent_binding_tail_drop.bend");
const book = Bend.book_nil();
await Bend.book_load(book, fixture, "", new Map());
Bend.book_valid(book);
const source = Comp.compile_book(book);

function segment(name: string): string {
  const start = source.indexOf("WL_CASE(FID_" + name + ")");
  assert.ok(start >= 0, name + " has an entry segment");
  const end = source.indexOf("WL_CASE(", start + 1);
  return source.slice(start, end < 0 ? source.length : end);
}

// The fixture carries its weight only while tail_trim, with trim_nl fused into
// it, lends its argument to a split loop that views its own argument.
const tail = segment("TAIL_TRIM");
const lend = /spin_\w+\(e, _o_\d+, _value_0\)/.exec(tail);
assert.ok(lend, "tail_trim lends its argument to the split loop");
const jump = tail.indexOf("WL_JMP(FID_JOIN)");
assert.ok(jump > lend.index, "tail_trim ends in a jump to join");
assert.match(source, /u64 _sp_\d+ = term_peek\(e, _s_0\);/,
  "the split loop views its argument: split_lines borrows it");

assert.match(tail.slice(lend.index, jump), /term_sink\(e, _value_0\);/,
  "the lent argument is dropped before the jump");
console.log("lent binding tail drop: ok");
