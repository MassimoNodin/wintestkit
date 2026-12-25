import { mkdtemp, rm, writeFile } from "node:fs/promises";
import * as os from "node:os";
import * as path from "node:path";
import type * as vscode from "vscode";

/** The chosen tests of one project. */
export interface TestSelection {
  /** Every chosen test. */
  items: vscode.TestItem[];
  /** The same tests in the fewest rows: a file or class of which every test was chosen stands for them. */
  targets: vscode.TestItem[];
}

/**
 * The tests a run asks for, per project. `owner` gives the project of a row, or nothing for a row
 * that pytest doesn't know, such as the one that groups a project's files.
 */
export function selectTests<P>(
  request: Pick<vscode.TestRunRequest, "include" | "exclude">,
  roots: vscode.TestItemCollection,
  owner: (item: vscode.TestItem) => P | undefined,
): Map<P, TestSelection> {
  const result = new Map<P, TestSelection>();
  const complete = new Map<string, boolean>();
  const excluded = new Set(request.exclude?.map((item) => item.id));
  const selectionOf = (project: P): TestSelection => {
    const known = result.get(project) ?? { items: [], targets: [] };
    result.set(project, known);
    return known;
  };
  /** Collects the tests under `item`; true when all of them were chosen. */
  const visit = (item: vscode.TestItem, targets: vscode.TestItem[]): boolean => {
    if (excluded.has(item.id)) return false;
    const known = complete.get(item.id);
    if (known !== undefined) return known;
    const project = owner(item);
    let whole = true;
    if (item.children.size) {
      const inner: vscode.TestItem[] = [];
      item.children.forEach((child) => { whole = visit(child, inner) && whole; });
      targets.push(...(whole && project ? [item] : inner));
    } else if (project) {
      selectionOf(project).items.push(item);
      targets.push(item);
    } else whole = false;
    complete.set(item.id, whole);
    return whole;
  };
  const start = (item: vscode.TestItem): void => {
    for (let parent = item.parent; parent; parent = parent.parent)
      if (excluded.has(parent.id)) return;
    const targets: vscode.TestItem[] = [];
    visit(item, targets);
    for (const target of targets) selectionOf(owner(target)!).targets.push(target);
  };
  if (request.include) request.include.forEach(start);
  else roots.forEach(start);
  for (const selection of result.values()) {
    // A file chosen after one of its tests already covers that test.
    const chosen = new Set(selection.targets);
    selection.targets = selection.targets.filter((item) => {
      for (let parent = item.parent; parent; parent = parent.parent)
        if (chosen.has(parent)) return false;
      return true;
    });
  }
  return result;
}

/** Windows starts no process with more than 32,767 characters of arguments; leave room for the others. */
export const MAX_TARGET_CHARACTERS = 24_000;

/**
 * Calls `run` with the test IDs, or with one `@file` that lists them when they don't fit on a
 * command line. The file is removed when `run` ends.
 */
export async function withTestTargets<T>(
  targets: readonly string[],
  run: (targets: string[]) => Promise<T>,
  limit = MAX_TARGET_CHARACTERS,
): Promise<T> {
  // Each argument can get two quotes and a space.
  const length = targets.reduce((sum, target) => sum + target.length + 3, 0);
  if (length <= limit) return run([...targets]);
  const directory = await mkdtemp(path.join(os.tmpdir(), "wintestkit-run-"));
  try {
    const file = path.join(directory, "tests.txt");
    await writeFile(file, targets.join("\n") + "\n", "utf8");
    return await run(["@" + file]);
  } finally {
    await rm(directory, { recursive: true, force: true }).catch(() => {});
  }
}
