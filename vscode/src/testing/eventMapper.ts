import * as path from "node:path";
import type { CollectedTest, RunEvent } from "../protocol/generated";

export type TestEnd = Extract<RunEvent, { event: "test_end" | "test_rerun" }>;
export type RunAction =
  | { kind: "createChild"; id: string; parent?: string; test?: CollectedTest }
  | { kind: "enqueue" | "started" | "skipped"; id: string }
  | {
      kind: "passed" | "failed" | "errored";
      id: string;
      duration?: number;
      end?: TestEnd;
      message?: string;
      /** The line of a file that can't be imported, counted from 0. */
      line?: number;
    }
  | { kind: "output"; id?: string; text: string }
  | { kind: "report"; path?: string; failed: number; passed: number; skipped: number; unreadable: number };

/** A test file that pytest couldn't import, so none of its tests ran. */
export interface UnreadableFile {
  file: string;
  message: string;
  line?: number;
}

/** `tests/test_orders.py can't be imported: No module named 'pages'`. */
function importMessage(id: string, message: string): string {
  return `${id} can't be imported: ${message.replace(/^(?:ModuleNotFoundError|ImportError): /, "")}`;
}

export function terminalText(text: string): string {
  return text.replace(/\r?\n/g, "\r\n");
}
function logPrefix(level: "info" | "warning" | "error"): string {
  return level === "warning" ? "Warning: " : level === "error" ? "Error: " : "";
}
export class EventMapper {
  private readonly pending = new Set<string>();
  private readonly known = new Set<string>();
  readonly unreadable: UnreadableFile[] = [];
  /** Whether a test ran, whatever its outcome. */
  ran = false;
  ended = false;
  /** `targets` are the IDs pytest was given: a file there stands for all of its tests. */
  constructor(ids: string[] = [], private readonly root = "", private readonly targets: readonly string[] = []) {
    ids.forEach((id) => {
      this.pending.add(id);
      this.known.add(id);
    });
  }
  private ensure(id: string, actions: RunAction[], test?: CollectedTest): void {
    if (this.known.has(id)) return;
    const parent = id.includes("[")
      ? id.slice(0, id.indexOf("["))
      : (test?.parent ?? undefined);
    actions.push({ kind: "createChild", id, parent, test });
    if (parent) this.pending.delete(parent);
    this.known.add(id);
  }
  consume(event: RunEvent): RunAction[] {
    if (this.ended) return [];
    const actions: RunAction[] = [];
    switch (event.event) {
      case "collected":
        for (const test of event.tests) {
          this.ensure(test.id, actions, test);
          this.pending.add(test.id);
          actions.push({ kind: "enqueue", id: test.id });
        }
        for (const error of event.errors) this.unreadableFile(error, actions);
        break;
      case "test_start":
        this.ensure(event.id, actions);
        this.pending.add(event.id);
        actions.push({ kind: "started", id: event.id });
        break;
      case "step":
        actions.push({
          kind: "output",
          id: event.id,
          text:
            "  \u25b8 " +
            event.step.action +
            " " +
            event.step.target +
            " (" +
            event.step.duration.toFixed(2) +
            "s)\r\n",
        });
        break;
      case "log":
        actions.push({ kind: "output", id: event.id, text: terminalText(logPrefix(event.entry.level) + event.entry.text + "\n") });
        break;
      case "test_output":
        actions.push({
          kind: "output",
          id: event.id,
          text: terminalText(event.text),
        });
        break;
      case "test_rerun":
        actions.push({
          kind: "output",
          id: event.id,
          text: terminalText(`Failed, so it runs again: ${(event.message ?? "no message").split("\n")[0]}\n`),
        });
        break;
      case "test_end":
        this.ensure(event.id, actions);
        this.pending.delete(event.id);
        this.ran = true;
        actions.push({
          kind: event.outcome === "error" ? "errored" : event.outcome,
          id: event.id,
          duration: event.duration * 1000,
          end: event,
        });
        break;
      case "session_end":
        this.ended = true;
        for (const id of this.pending)
          actions.push({
            // A file that can't be imported explains why the others didn't run.
            kind:
              event.exitCode === 0 || event.exitCode === 1 || this.unreadable.length
                ? "skipped"
                : "errored",
            id,
            message:
              "Test session ended before this test completed (code " +
              event.exitCode +
              "). See output.",
          });
        this.pending.clear();
        const failed = event.summary.failed + event.summary.errors;
        actions.push({
          kind: "report",
          path: event.reportPath,
          failed,
          passed: event.summary.passed,
          skipped: event.summary.skipped,
          unreadable: this.unreadable.length,
        });
        break;
    }
    return actions;
  }
  /**
   * One error on the file, not one on each of its tests: they are marked as not run. A test that was
   * chosen by itself does get the error, because that is the row the user looks at.
   */
  private unreadableFile(error: UnreadableFile, actions: RunAction[]): void {
    const id = path.relative(this.root, error.file).replaceAll("\\", "/");
    const message = importMessage(id, error.message);
    this.unreadable.push({ file: error.file, message, line: error.line });
    const errored = (target: string) =>
      actions.push({ kind: "errored", id: target, message, line: error.line });
    errored(error.file);
    if (this.targets.includes(id)) return;
    for (const test of [...this.pending]) {
      if (!test.startsWith(id + "::")) continue;
      this.pending.delete(test);
      errored(test);
    }
  }
  finish(code: number | null, cancelled = false): RunAction[] {
    if (this.ended) return [];
    this.ended = true;
    const actions: RunAction[] = [...this.pending].map((id) =>
      cancelled
        ? { kind: "skipped", id }
        : {
            kind: "errored",
            id,
            message:
              "Test process exited unexpectedly (code " +
              code +
              "). See output.",
          },
    );
    this.pending.clear();
    return actions;
  }
}
