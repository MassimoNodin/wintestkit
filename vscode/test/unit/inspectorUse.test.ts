import { describe, expect, it, vi } from "vitest";
import { inspectorUse, readSessionCounts } from "../../src/inspectorUse";

const able = { managedInspector: true, inspectorSessions: true };

describe("inspector connection counts", () => {
  it("asks once for each process and keeps the ones that are inspected", async () => {
    const request = vi.fn(async () => ({ sessions: [{ processId: 12, count: 2, limit: 4 }] }));
    expect(await readSessionCounts({ request } as never, able, [12, 40, 12, 0])).toEqual({ 12: { count: 2, limit: 4 } });
    expect(request).toHaveBeenCalledExactlyOnceWith("inspect.sessions", { processIds: [12, 40] });
  });
  it("shows nothing for a package that can't count, without asking it", async () => {
    const request = vi.fn();
    expect(await readSessionCounts({ request } as never, { managedInspector: true }, [12])).toEqual({});
    expect(await readSessionCounts({ request } as never, able, [])).toEqual({});
    expect(request).not.toHaveBeenCalled();
  });
  it("treats a failed read as no counts", async () => {
    const request = vi.fn(async () => { throw new Error("busy"); });
    expect(await readSessionCounts({ request } as never, able, [12])).toEqual({});
  });
  it("words one process, and names each of several", () => {
    const counts = { 12: { count: 1, limit: 4 }, 13: { count: 2, limit: 4 } };
    expect(inspectorUse([40], counts)).toBeUndefined();
    expect(inspectorUse([12], undefined)).toBeUndefined();
    expect(inspectorUse([12], counts)).toEqual({
      text: "1/4",
      label: "1 of 4 inspector connections in use",
      tooltip: "1 of 4 inspector connections in use\nEach VS Code window, test run and MCP server inspecting this process uses one.\nChange the limit in the project settings, under Debugging.",
    });
    expect(inspectorUse([12, 13, 40], counts)).toMatchObject({
      text: "3/8",
      label: "3 of 8 inspector connections in use",
      tooltip: expect.stringMatching(/^PID 12: 1 of 4 .+\nPID 13: 2 of 4 /),
    });
  });
});
