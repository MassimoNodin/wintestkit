import { readFileSync } from "node:fs";
import * as net from "node:net";
import { describe, expect, it, vi } from "vitest";
import type { RunEvent } from "../../src/protocol/generated";
import { EventMapper, terminalText } from "../../src/testing/eventMapper";
import { EventServer, MAX_EVENT_BYTES } from "../../src/testing/eventServer";

const events = readFileSync(
  "../python/tests/contract/fixtures/events.ndjson",
  "utf8",
)
  .trim()
  .split("\n")
  .map((line) => JSON.parse(line) as RunEvent);
describe("test event mapping", () => {
  it("writes structured messages and warnings to test output", () => {
    const mapper = new EventMapper();
    const entry = { level: "warning" as const, text: "take care", details: {}, timestamp: 1 };
    expect(mapper.consume({ event: "log", time: 1, id: "test", entry })).toEqual([
      { kind: "output", id: "test", text: "Warning: take care\r\n" },
    ]);
    expect(mapper.consume({ event: "log", time: 2, id: "test", entry: { ...entry, level: "info" } })[0]).toMatchObject({ text: "take care\r\n" });
    expect(mapper.consume({ event: "log", time: 3, id: "test", entry: { ...entry, level: "error" } })[0]).toMatchObject({ text: "Error: take care\r\n" });
  });
  it("replays Python events with parameterized children and millisecond durations", () => {
    const mapper = new EventMapper(["tests/test_login.py::test_sign_in"]);
    const actions = events.flatMap((event) => mapper.consume(event));
    expect(actions.map((action) => action.kind)).toEqual([
      "createChild",
      "enqueue",
      "started",
      "output",
      "output",
      "passed",
      "report",
    ]);
    expect(actions[0]).toMatchObject({
      parent: "tests/test_login.py::test_sign_in",
    });
    expect(actions.find((action) => action.kind === "passed")).toMatchObject({
      duration: 200,
    });
    expect(mapper.finish(0)).toEqual([]);
  });
  it("keeps a test that fails and runs again going, with the reason in its output", () => {
    const mapper = new EventMapper(["test"]);
    const end = { time: 1, id: "test", duration: 1, screenshots: [] };
    expect(mapper.consume({ event: "test_rerun", ...end, outcome: "failed", message: "the total was 0\nassert 0" })).toEqual([
      { kind: "output", id: "test", text: "Failed, so it runs again: the total was 0\r\n" },
    ]);
    expect(mapper.consume({ event: "test_start", time: 2, id: "test" })).toEqual([{ kind: "started", id: "test" }]);
    expect(mapper.consume({ event: "test_end", ...end, outcome: "passed" }).map((action) => action.kind)).toEqual(["passed"]);
    expect(mapper.finish(0)).toEqual([]);
  });
  it("reports setup errors, skips cancellations and errors on unexpected exit", () => {
    const mapper = new EventMapper(["test"]);
    expect(
      mapper.consume({
        event: "test_end",
        time: 0,
        id: "test",
        outcome: "error",
        duration: 1,
        error: { type: "RuntimeError", message: "Setup failed" },
        screenshots: [],
      })[0],
    ).toMatchObject({ kind: "errored", duration: 1000 });
    expect(new EventMapper(["test"]).finish(null, true)).toEqual([
      { kind: "skipped", id: "test" },
    ]);
    expect(new EventMapper(["test"]).finish(2)[0]).toMatchObject({
      kind: "errored",
      message: "Test process exited unexpectedly (code 2). See output.",
    });
  });
  it("keeps the attach-not-running error type on the errored action", () => {
    const [action] = new EventMapper(["test"]).consume({
      event: "test_end",
      time: 0,
      id: "test",
      outcome: "error",
      duration: 0,
      message: "THE APP WAS NOT LAUNCHED",
      error: { type: "AttachNotRunningError", message: "THE APP WAS NOT LAUNCHED" },
      screenshots: [],
    });
    expect(action).toMatchObject({ kind: "errored" });
    expect(action.kind === "errored" && action.end?.error?.type).toBe("AttachNotRunningError");
  });
  it("emits last-run totals for successful runs without an HTML report", () => {
    const actions = new EventMapper().consume({
      event: "session_end", time: 1, exitCode: 0,
      summary: { total: 5, passed: 2, failed: 0, errors: 0, skipped: 3, duration: 1 },
    });
    expect(actions).toContainEqual({ kind: "report", path: undefined, failed: 0, passed: 2, skipped: 3, unreadable: 0 });
  });
  const broken = {
    event: "collected" as const,
    time: 0,
    tests: [{ id: "tests/test_good.py::test_a", name: "test_a", file: "/p/tests/test_good.py", line: 0, markers: [], parent: null }],
    errors: [{ file: "/p/tests/test_bad.py", message: "ModuleNotFoundError: No module named 'pages'", line: 2 }],
  };
  const ended = (exitCode: number, passed: number) => ({
    event: "session_end" as const, time: 1, exitCode,
    summary: { total: passed, passed, failed: 0, errors: 0, skipped: 0, duration: 1 },
  });
  const ids = ["tests/test_good.py::test_a", "tests/test_bad.py::test_x", "tests/test_bad.py::test_y"];
  it("puts an import error on the file only when all of its tests were chosen", () => {
    const mapper = new EventMapper(ids, "/p", ["tests/test_good.py", "tests/test_bad.py"]);
    const errored = mapper.consume(broken).filter((action) => action.kind === "errored");
    expect(errored).toEqual([{
      kind: "errored",
      id: "/p/tests/test_bad.py",
      message: "tests/test_bad.py can't be imported: No module named 'pages'",
      line: 2,
    }]);
    mapper.consume({ event: "test_end", time: 1, id: ids[0], outcome: "passed", duration: 1, screenshots: [] });
    expect(mapper.consume(ended(1, 1))).toEqual([
      expect.objectContaining({ kind: "skipped", id: ids[1] }),
      expect.objectContaining({ kind: "skipped", id: ids[2] }),
      { kind: "report", path: undefined, failed: 0, passed: 1, skipped: 0, unreadable: 1 },
    ]);
    expect(mapper.ran).toBe(true);
  });
  it("puts the import error on a test that was chosen by itself and marks the others as not run", () => {
    const chosen = [ids[0], ids[1]];
    const mapper = new EventMapper(chosen, "/p", chosen);
    const errored = mapper.consume({ ...broken, tests: [] }).flatMap((action) => action.kind === "errored" ? [action.id] : []);
    expect(errored).toEqual(["/p/tests/test_bad.py", ids[1]]);
    // pytest stops with a usage error when one of the chosen tests can't be found.
    expect(mapper.consume(ended(4, 0)).filter((action) => action.kind === "errored")).toEqual([]);
    expect(mapper.ran).toBe(false);
  });
  it("still marks every test as errored when a run stops for another reason", () => {
    const mapper = new EventMapper(ids, "/p", ids);
    expect(mapper.consume(ended(4, 0)).filter((action) => action.kind === "errored")).toHaveLength(3);
  });
  it("normalizes newlines without doubling CRLF", () => {
    expect(terminalText("first\nsecond\r\n")).toBe("first\r\nsecond\r\n");
  });
  it("skips one oversized event and keeps reading the events after it", async () => {
    const received: RunEvent[] = [];
    const error = vi.fn();
    const skipped = vi.fn();
    const listener = new EventServer((event) => received.push(event), error, skipped);
    try {
      const url = new URL(await listener.listen());
      const client = net.connect(Number(url.port), url.hostname);
      await new Promise<void>((resolve) => client.once("connect", resolve));
      const line = (event: object) => JSON.stringify(event) + "\n";
      const huge = line({ event: "test_output", time: 0, id: "a", stream: "stdout", text: "x".repeat(MAX_EVENT_BYTES) });
      client.write(line({ event: "test_start", time: 0, id: "a" }));
      // Sent in pieces, as a socket delivers it, so the limit is crossed mid-line.
      for (let start = 0; start < huge.length; start += 1024 * 1024) client.write(huge.slice(start, start + 1024 * 1024));
      client.end(line({ event: "test_end", time: 1, id: "a", outcome: "passed", duration: 1, screenshots: [] }));
      await listener.drain();
      expect(received.map((event) => event.event)).toEqual(["test_start", "test_end"]);
      expect(skipped).toHaveBeenCalledOnce();
      expect(error).not.toHaveBeenCalled();
    } finally {
      listener.dispose();
    }
  });
  it("receives chunked Unicode NDJSON on a loopback ephemeral port", async () => {
    const received: RunEvent[] = [];
    const error = vi.fn();
    const listener = new EventServer((event) => received.push(event), error);
    try {
      const url = new URL(await listener.listen());
      const client = net.connect(Number(url.port), url.hostname);
      await new Promise<void>((resolve) => client.once("connect", resolve));
      const payload = Buffer.from(
        JSON.stringify({
          event: "test_output",
          time: 0,
          id: "test",
          stream: "stdout",
          text: "\u00e9",
        }) + "\n",
      );
      client.write(payload.subarray(0, payload.length - 4));
      client.end(payload.subarray(payload.length - 4));
      await listener.drain();
      expect(received).toHaveLength(1);
      expect(received[0]).toMatchObject({ text: "\u00e9" });
      expect(error).not.toHaveBeenCalled();
    } finally {
      listener.dispose();
    }
  });
});
