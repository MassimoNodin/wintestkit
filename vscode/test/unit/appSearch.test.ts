import { describe, expect, it, vi } from "vitest";
import { MAX_SEARCH_MATCHES, searchWindow, searchWindows, windowsToSearch } from "../../src/spy/appSearch";
import type { NodeInfo, SearchMatch } from "../../src/protocol/generated";

const window = (nodeId: string, processId: number) => ({ nodeId, info: { processId } }) as unknown as NodeInfo;
const match = (nodeId: string) => ({ node: window(nodeId, 1), path: [] }) as SearchMatch;
const process = { pid: 1, creationTimeUtc: "2026-01-01T00:00:00Z" };

describe("the windows a search looks in", () => {
  const roots = [window("main", 1), window("dialog", 1), window("helper", 2), window("mail", 9)];
  const ids = (appPids: number[], selected?: number) => windowsToSearch(roots, appPids, selected).map((root) => root.nodeId);
  it("are those of the app and its companions", () => {
    expect(ids([1, 2])).toEqual(["main", "dialog", "helper"]);
    expect(ids([1, 2], 2)).toEqual(["main", "dialog", "helper"]);
  });
  it("are those of another app when one of its rows is selected", () => {
    expect(ids([1, 2], 9)).toEqual(["mail"]);
    // Its windows have closed since.
    expect(ids([1, 2], 7)).toEqual(["main", "dialog", "helper"]);
  });
  it("are not guessed when nothing says which app is meant", () => {
    expect(ids([])).toEqual([]);
    expect(windowsToSearch([roots[0], roots[1]], [])).toHaveLength(2);
  });
});

describe("searching a window", () => {
  const found = { matches: [match("save")], complete: true };
  it("asks for the inspector's objects", async () => {
    const request = vi.fn(async () => found), attach = vi.fn(async () => true);
    expect(await searchWindow({ request, attach }, "w")).toEqual(found);
    expect(request.mock.calls).toEqual([["w", true]]);
    expect(attach).not.toHaveBeenCalled();
  });
  it("connects the inspector first when the window wasn't opened yet", async () => {
    const request = vi.fn().mockResolvedValueOnce({ attachRequired: true, process }).mockResolvedValueOnce(found);
    const attach = vi.fn(async () => true);
    expect(await searchWindow({ request, attach }, "w")).toEqual(found);
    expect(attach).toHaveBeenCalledExactlyOnceWith("w", process);
    expect(request.mock.calls).toEqual([["w", true], ["w", true]]);
  });
  it.each([
    ["can't connect", { attachRequired: true, process }],
    ["is blocked", { blocked: { code: "inspectorDisabled", hint: "" } }],
  ])("reads it through UI Automation when the inspector %s", async (_, first) => {
    const request = vi.fn().mockResolvedValueOnce(first).mockResolvedValueOnce(found);
    expect(await searchWindow({ request, attach: async () => false }, "w")).toEqual(found);
    expect(request.mock.calls.at(-1)).toEqual(["w", false]);
  });
});

describe("searching the app", () => {
  const windows = [window("a", 1), window("b", 1)];
  it("joins the matches of its windows", async () => {
    const search = vi.fn().mockResolvedValueOnce({ matches: [match("1")], complete: true }).mockResolvedValueOnce({ matches: [match("2")], complete: false });
    const result = await searchWindows(windows, search, () => true);
    expect(result?.matches.map((item) => item.node.nodeId)).toEqual(["1", "2"]);
    expect(result?.complete).toBe(false);
  });
  it("stops when there is more than anyone reads", async () => {
    const search = vi.fn(async () => ({ matches: Array.from({ length: MAX_SEARCH_MATCHES + 1 }, (_, index) => match(String(index))), complete: true }));
    const result = await searchWindows(windows, search, () => true);
    expect(search).toHaveBeenCalledOnce();
    expect(result?.matches).toHaveLength(MAX_SEARCH_MATCHES);
    expect(result?.complete).toBe(false);
  });
  it("stops when a newer search has started", async () => {
    const search = vi.fn(async () => ({ matches: [match("1")], complete: true }));
    expect(await searchWindows(windows, search, () => false)).toBeUndefined();
    expect(search).toHaveBeenCalledOnce();
  });
});
