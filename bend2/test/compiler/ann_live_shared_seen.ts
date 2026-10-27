// Usage: bun bend2/test/compiler/ann_live_shared_seen.ts [REPOSITORY_ROOT]
// v_live traverses every source definition's annotation body with one visited
// set. Compare that pass with the per-definition set it replaced, on the same
// fixtures: the emitted C must be byte-identical, the shared copy must
// construct one set per compile, and the per-definition copy must construct
// one set per annotated definition.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { pathToFileURL } from "node:url";

import * as Bend from "../../compiler/upstream/bend.ts";

type Comp = {
  compile_book(book: Bend.Book): string;
  test_ann_seen_news: number[];
};

function replaceOnce(source: string, before: string, after: string): string {
  assert.equal(source.split(before).length, 2, `expected one source anchor: ${before}`);
  return source.replace(before, after);
}

const creation = "  // Annotation bodies share one identity set too: a node visited for one\n"
  + "  // definition already contributed its names to `live`.\n"
  + "  const ann_seen = new WeakSet<HTerm>();\n";

// count the shared set without changing the traversal.
function shared(source: string): string {
  let out = replaceOnce(source, "function v_live(cb: Carb): Set<Bend.Name> {",
    "export const test_ann_seen_news: number[] = [];\n"
    + "function v_live(cb: Carb): Set<Bend.Name> {");
  out = replaceOnce(out, "const ann_seen = new WeakSet<HTerm>();",
    "const ann_seen = (test_ann_seen_news.push(1), new WeakSet<HTerm>());");
  return out;
}

// the pre-change pass: every annotated definition constructs its own set.
function perDefinition(source: string): string {
  let out = replaceOnce(source, creation, "");
  out = replaceOnce(out, "ann_live(tld.h, live, ann_seen, 0, type_seen);",
    "ann_live(tld.h, live, new WeakSet(), 0, type_seen);");
  out = replaceOnce(out, "function v_live(cb: Carb): Set<Bend.Name> {",
    "export const test_ann_seen_news: number[] = [];\n"
    + "function v_live(cb: Carb): Set<Bend.Name> {");
  out = replaceOnce(out, "ann_live(tld.h, live, new WeakSet(), 0, type_seen);",
    "ann_live(tld.h, live, (test_ann_seen_news.push(1), new WeakSet()), 0, type_seen);");
  return out;
}

const fixtures = [
  "native_arm_collision.bend",
  "u32_table_bitvar.bend",
  "arm_nonflat_call.bend",
  "compiler776_capture_default.bend",
  "ref_bang_marked.bend",
];

const root = path.resolve(process.argv[2] ?? path.join(import.meta.dir, "../../.."));
const upstream = path.join(root, "bend2/compiler/upstream");
const temp = fs.mkdtempSync(path.join(os.tmpdir(), "bend-ann-live-shared-seen-"));
try {
  for (const name of ["bend.ts", "base.bend"]) {
    fs.copyFileSync(path.join(upstream, name), path.join(temp, name));
  }
  const source = fs.readFileSync(path.join(upstream, "comp.ts"), "utf8");
  fs.writeFileSync(path.join(temp, "shared.ts"), shared(source));
  fs.writeFileSync(path.join(temp, "per-definition.ts"), perDefinition(source));
  // The temp directory is selected at run time, so these imports cannot be static.
  const shared_comp = await import(pathToFileURL(path.join(temp, "shared.ts")).href) as Comp;
  const per_definition = await import(pathToFileURL(path.join(temp, "per-definition.ts")).href) as Comp;

  const load = async (file: string): Promise<Bend.Book> => {
    const book = Bend.book_nil();
    await Bend.book_load(book, file, "", new Map());
    Bend.book_valid(book);
    return book;
  };
  const hash = (c: string): string =>
    createHash("sha256").update(c).digest("hex");

  for (const name of fixtures) {
    const file = path.join(import.meta.dir, "fixtures", name);
    shared_comp.test_ann_seen_news.length = 0;
    const shared_c = shared_comp.compile_book(await load(file));
    const shared_sets = shared_comp.test_ann_seen_news.length;
    per_definition.test_ann_seen_news.length = 0;
    const per_definition_c = per_definition.compile_book(await load(file));
    const per_definition_sets = per_definition.test_ann_seen_news.length;
    assert.equal(shared_sets, 1, `${name}: one annotation set per compile`);
    assert.ok(per_definition_sets > 1,
      `${name}: the fixture has more than one annotated definition`);
    assert.equal(hash(shared_c), hash(per_definition_c),
      `${name}: shared annotation visits change the emitted C`);
    console.log(`PASS ${name}: ${per_definition_sets} per-definition sets -> `
      + `${shared_sets}, emitted C ${hash(shared_c)}`);
  }
} finally {
  fs.rmSync(temp, { recursive: true, force: true });
}
