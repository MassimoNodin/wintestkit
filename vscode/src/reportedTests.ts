import { stat } from "node:fs/promises";
import * as path from "node:path";
import { readTestIds } from "./reportPage";

/**
 * The names a test can be asked for by: its own id, the test without its parameters, its class and
 * its file. `a.py::Login::test_ok[user]` also answers to `a.py::Login::test_ok`, `a.py::Login` and `a.py`.
 */
export function* namesOf(id: string): Generator<string> {
  yield id;
  for (let end = 1; end < id.length; end++)
    if (id[end] === "[" || id.startsWith("::", end)) yield id.slice(0, end);
}

interface Stored {
  /** Changes when the report is written again. */
  stamp: string;
  ids: Promise<readonly string[]>;
}

/** Which tests the stored reports cover. Each report is read once, however often this is asked. */
export class ReportedTests {
  private readonly stored = new Map<string, Stored>();
  private readonly known = new Map<string, { stamps: string; names: ReadonlySet<string> }>();
  /** The ids of the tests in one report; empty when it can't be read. */
  async ids(dir: string): Promise<readonly string[]> {
    return (await this.load(dir))?.ids ?? [];
  }
  /** Every test the reports cover, with its class and file. The same set is returned until a report changes. */
  async names(owner: string, dirs: readonly string[]): Promise<ReadonlySet<string>> {
    const loaded = await Promise.all(dirs.map((dir) => this.load(dir)));
    const stamps = dirs.map((dir, index) => `${dir}|${loaded[index]?.stamp}`).join("\n");
    const before = this.known.get(owner);
    if (before?.stamps === stamps) return before.names;
    const names = new Set<string>();
    // Runs of the same suite repeat its ids; only an id that is new can add a name.
    for (const report of loaded)
      for (const id of report?.ids ?? []) if (!names.has(id)) for (const name of namesOf(id)) names.add(name);
    this.known.set(owner, { stamps, names });
    return names;
  }
  forget(dir: string): void {
    this.stored.delete(dir);
  }
  private async load(dir: string): Promise<{ stamp: string; ids: readonly string[] } | undefined> {
    try {
      const { mtimeMs, size } = await stat(path.join(dir, "results.json"));
      const stamp = `${mtimeMs}:${size}`;
      let entry = this.stored.get(dir);
      if (entry?.stamp !== stamp) {
        entry = { stamp, ids: readTestIds(dir) };
        this.stored.set(dir, entry);
      }
      return { stamp, ids: await entry.ids };
    } catch {
      // Missing or half written: it is read again the next time.
      this.stored.delete(dir);
      return undefined;
    }
  }
}
