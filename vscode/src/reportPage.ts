import { open, readFile } from "node:fs/promises";
import * as path from "node:path";

/** The most UI tree text embedded per test, matching the Python report. */
export const TREE_TEXT_LIMIT = 512 * 1024;
/** The largest WPF object snapshot embedded per test; a bigger one is left out whole, as in Python. */
export const OBJECTS_LIMIT = 4 * 1024 * 1024;

type Json = Record<string, unknown>;

/** `results.json` as written by a run; throws when it is missing or not a version 1 object. */
export async function readResults(dir: string): Promise<Json> {
  const parsed: unknown = JSON.parse(await readFile(path.join(dir, "results.json"), "utf8"));
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed))
    throw new Error("results.json is not a JSON object");
  const results = parsed as Json;
  if (results.version !== 1) throw new Error("results.json is not version 1");
  return results;
}

/**
 * The ids of the tests in the results saved in `dir`. They are also in `tests.json`, a small file
 * beside `results.json`, which holds every step of every test and can be over 100 MB.
 */
export async function readTestIds(dir: string): Promise<string[]> {
  const listed: unknown = await readFile(path.join(dir, "tests.json"), "utf8").then(JSON.parse).catch(() => undefined);
  if (Array.isArray(listed)) return listed.filter((id): id is string => typeof id === "string");
  const { tests } = await readResults(dir);
  return (Array.isArray(tests) ? (tests as Json[]) : []).flatMap((test) => (typeof test?.id === "string" ? [test.id] : []));
}

async function readLimited(file: string, limit: number): Promise<Buffer> {
  const handle = await open(file, "r");
  try {
    const buffer = Buffer.alloc(limit + 1);
    const { bytesRead } = await handle.read(buffer, 0, buffer.length, 0);
    return buffer.subarray(0, bytesRead);
  } finally {
    await handle.close();
  }
}

/** A path saved in results.json, resolved only when it stays inside the report folder. */
function inside(root: string, relative: unknown): string | undefined {
  if (typeof relative !== "string" || !relative) return undefined;
  const source = path.resolve(root, relative);
  const within = path.relative(root, source);
  return within.startsWith("..") || path.isAbsolute(within) ? undefined : source;
}

/** Adds the UI tree text and WPF object snapshot of each test and of its earlier attempts, read from inside `dir` only, as the Python report does. */
async function withTrees(results: Json, dir: string): Promise<Json> {
  const root = path.resolve(dir);
  const tests = Array.isArray(results.tests) ? (results.tests as Json[]) : [];
  const withTree = async (test: Json): Promise<Json> => {
    let result = test;
    const tree = inside(root, test?.treeDump);
    if (tree)
      try {
        const content = await readLimited(tree, TREE_TEXT_LIMIT);
        result = {
          ...result,
          treeText: content.subarray(0, TREE_TEXT_LIMIT).toString("utf8"),
          treeTextTruncated: content.length > TREE_TEXT_LIMIT,
        };
      } catch {
        // No tree text: the panel says so.
      }
    const objects = inside(root, test?.objectsSnapshot);
    if (objects)
      try {
        const content = await readLimited(objects, OBJECTS_LIMIT);
        if (content.length <= OBJECTS_LIMIT)
          result = { ...result, objectsTree: JSON.parse(content.toString("utf8")) as unknown };
      } catch {
        // A missing or damaged snapshot leaves the WPF view out.
      }
    if (Array.isArray(test?.attempts))
      result = { ...result, attempts: await Promise.all((test.attempts as Json[]).map(withTree)) };
    return result;
  };
  return { ...results, tests: await Promise.all(tests.map(withTree)) };
}

/** JSON that can sit inside a `<script>` element without ever ending it. */
export function scriptSafeJson(value: unknown): string {
  return JSON.stringify(value).replace(/<\//g, "<\\/").replace(/</g, "\\u003c");
}

/** The self-contained report page for the results saved in `dir`. */
export async function buildReportHtml(dir: string, template: string): Promise<string> {
  const results = await withTrees(await readResults(dir), dir);
  const data = scriptSafeJson(results);
  return template.replace("__WTK_DATA__", () => data);
}
