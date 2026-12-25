import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type * as vscode from "vscode";
import type { DiscoveryStore } from "../../src/discovery/store";

const mocks = vi.hoisted(() => ({
  commands: new Map<string, (value: unknown) => Promise<void>>(),
  register: vi.fn(),
  definitions: vi.fn(),
  read: vi.fn(),
  status: vi.fn(),
  info: vi.fn(),
  show: vi.fn(),
  dispose: vi.fn(),
  error: vi.fn(),
  nameAt: vi.fn(),
  byName: vi.fn(),
  trusted: true,
  enabled: true,
}));
vi.mock("vscode", () => ({
  languages: { registerHoverProvider: mocks.register },
  commands: {
    executeCommand: mocks.definitions,
    registerCommand: (name: string, handler: (value: unknown) => Promise<void>) => {
      mocks.commands.set(name, handler);
      return { dispose() {} };
    },
  },
  workspace: { get isTrusted() { return mocks.trusted; } },
  window: { showErrorMessage: mocks.error, showInformationMessage: mocks.info },
  Uri: { file: (fsPath: string) => ({ fsPath }) },
  MarkdownString: class {
    value = "";
    appendText(text: string) { this.value += text; return this; }
    appendMarkdown(text: string) { this.value += text; return this; }
  },
  Hover: class {
    constructor(public contents: unknown, public range: unknown) {}
  },
}));
vi.mock("../../src/spy/objectPreviews", () => ({ readObjectPreview: mocks.read, readObjectPreviewStatus: mocks.status }));
vi.mock("../../src/spy/previewViewer", () => ({
  PreviewViewer: class {
    show = mocks.show;
    dispose = mocks.dispose;
  },
}));
import { ElementPreviews } from "../../src/editor/elementPreviews";

const file = "C:/project/pages/Login.py";
const located = {
  project: { root: { fsPath: "C:/project", toString: () => "file:///C:/project" } },
  page: { file },
  element: { id: "pages/Login.py::Login.submit", qualname: "Login.submit", kind: "element" },
};
const position = { line: 3, character: 5 } as vscode.Position;
const range = { start: position, end: { line: 3, character: 11 } };
const document = {
  uri: { fsPath: file },
  getWordRangeAtPosition: () => range,
  getText: () => "submit",
} as unknown as vscode.TextDocument;
const preview = {
  width: 640, height: 200,
  cropDataUrl: "data:image/webp;base64,AAAA",
  windowDataUrl: "data:image/webp;base64,BBBB",
  capturedAt: "2026-10-23T09:10:11+00:00",
};
const results = new Map<string, { status: "found" | "not_found" | "ambiguous" | "error" }>();
let checkedAt: number | undefined;
let provider: ElementPreviews;
let cancellation: vscode.CancellationToken;
const content = (hover: vscode.Hover | undefined) => hover?.contents as unknown as {
  value: string; supportHtml?: boolean; isTrusted?: { enabledCommands: string[] };
};
const hover = () => provider.provideHover(document, position, cancellation);

beforeEach(() => {
  vi.resetAllMocks();
  vi.spyOn(Date, "now").mockReturnValue(Date.parse(preview.capturedAt) + 25 * 60000);
  mocks.commands.clear();
  results.clear();
  checkedAt = undefined;
  mocks.trusted = true;
  mocks.enabled = true;
  mocks.register.mockReturnValue({ dispose() {} });
  mocks.definitions.mockResolvedValue([]);
  mocks.nameAt.mockReturnValue(located);
  mocks.byName.mockReturnValue(located);
  mocks.read.mockResolvedValue(preview);
  cancellation = { isCancellationRequested: false } as vscode.CancellationToken;
  provider = new ElementPreviews({
    elementNameAt: mocks.nameAt, elementByName: mocks.byName,
  } as unknown as DiscoveryStore, { error: mocks.error } as unknown as vscode.LogOutputChannel, () => mocks.enabled, { results, resultTime: () => checkedAt } as never);
});
afterEach(() => {
  provider.dispose();
  vi.restoreAllMocks();
});

describe("element capture hovers", () => {
  it("shares the saved crop, app context and age with the page-tree preview", async () => {
    expect(await provider.treeCapture(file, "Login.submit")).toEqual({
      qualname: "Login.submit", image: preview.cropDataUrl, width: 640, height: 200,
      contextImage: preview.windowDataUrl, age: "25 min ago",
      message: "Captured by Check Element 25 min ago. Not a live image.",
    });
    expect(mocks.read).toHaveBeenCalledWith("C:/project", located.element.id);
    expect(mocks.definitions).not.toHaveBeenCalled();
  });
  it("explains missing and unreadable tree captures", async () => {
    mocks.read.mockResolvedValueOnce(undefined);
    expect(await provider.treeCapture(file, "Login.submit")).toMatchObject({ message: expect.stringContaining("No picture yet") });
    mocks.read.mockRejectedValueOnce(new Error("Invalid manifest"));
    expect(await provider.treeCapture(file, "Login.submit")).toMatchObject({ message: expect.stringContaining("Saved capture unavailable") });
  });
  it("says what the last check found instead of asking for the check the user just ran", async () => {
    mocks.read.mockResolvedValue(undefined);
    expect(content(await hover()).value).toContain("No picture yet. Choose Check exists above this element to take one.");
    checkedAt = Date.now() - 5000;
    for (const [status, words] of [["not_found", "Not found"], ["ambiguous", "Several controls matched"], ["error", "Couldn't be checked"]] as const) {
      results.set(located.element.id, { status });
      const message = words + " at the last check (just now), so there is no picture.";
      expect(content(await hover()).value).toContain(message);
      expect((await provider.treeCapture(file, "Login.submit"))?.message).toBe(message);
    }
  });
  it("shows the saved reason in the tree, hover and open command", async () => {
    mocks.read.mockResolvedValue(undefined);
    mocks.status.mockResolvedValue("element has no on-screen rectangle");
    expect((await provider.treeCapture(file, "Login.submit"))?.message).toBe("The picture wasn't saved: element has no on-screen rectangle");
    expect(content(await hover()).value).toContain("The picture wasn't saved: element has no on-screen rectangle");
    await mocks.commands.get("wintestkit.openElementCapture")?.({ file, qualname: "Login.submit", view: "element" });
    expect(mocks.info).toHaveBeenCalledWith("The picture wasn't saved: element has no on-screen rectangle");
  });
  it.each(["disabled", "untrusted", "unknown"])("does not read a tree capture when %s", async (state) => {
    if (state === "disabled") mocks.enabled = false;
    if (state === "untrusted") mocks.trusted = false;
    if (state === "unknown") mocks.byName.mockReturnValue(undefined);
    expect(await provider.treeCapture(file, "Login.submit")).toBeUndefined();
    expect(mocks.read).not.toHaveBeenCalled();
  });
  it.each(["disabled", "untrusted"])("discards a tree capture if %s during the read", async (state) => {
    mocks.read.mockImplementation(async () => {
      if (state === "disabled") mocks.enabled = false;
      else mocks.trusted = false;
      return preview;
    });
    expect(await provider.treeCapture(file, "Login.submit")).toBeUndefined();
  });
  it("registers only for Python files", () => {
    expect(mocks.register).toHaveBeenCalledWith({ language: "python", scheme: "file" }, provider);
  });
  it("shows the bounded crop, check timestamp and explicit open links without any RPC", async () => {
    const result = content(await hover());
    expect(result.value).toContain("Login.submit");
    expect(result.value).toContain('width="320" height="100"');
    expect(result.value).toContain(preview.cropDataUrl);
    expect(result.value).not.toContain(preview.windowDataUrl);
    expect(result.value).toContain("**Saved** \u00b7 25 min ago");
    expect(result.value.indexOf("**Saved**")).toBeLessThan(result.value.indexOf("<img"));
    expect(result.value).toContain("Open full image");
    expect(result.value).toContain("Show in window");
    expect(result.isTrusted).toEqual({ enabledCommands: ["wintestkit.openElementCapture"] });
    expect(mocks.read).toHaveBeenCalledWith("C:/project", located.element.id);
    expect(mocks.definitions).not.toHaveBeenCalled();
    expect(mocks.show).not.toHaveBeenCalled();
  });
  it("folds a saved picture after the latest failure and shows it again after a pass", async () => {
    results.set(located.element.id, { status: "not_found" });
    const failed = content(await hover()).value;
    expect(failed).toContain("Last found 25 min ago \u00b7 not the current screen");
    expect(failed).toContain("Show saved picture");
    expect(failed).not.toContain("<img");
    const args = JSON.parse(decodeURIComponent(/command:wintestkit\.openElementCapture\?([^)]*)/.exec(failed)![1]));
    await mocks.commands.get("wintestkit.openElementCapture")?.(args[0]);
    expect(mocks.show).toHaveBeenCalledWith("element", preview.cropDataUrl);
    results.set(located.element.id, { status: "found" });
    expect(content(await hover()).value).toContain("<img");
  });
  it("does not upscale small captures", async () => {
    mocks.read.mockResolvedValue({ ...preview, width: 20, height: 10 });
    expect(content(await hover()).value).toContain('width="20" height="10"');
  });
  it.each([
    [59999, "just now"],
    [60000, "1 min ago"],
    [3599999, "59 min ago"],
    [3600000, "1 h ago"],
    [25 * 3600000, "1 day ago"],
    [49 * 3600000, "2 days ago"],
    [-60000, "just now"],
  ])("shows capture age for %i milliseconds as %s", async (elapsed, label) => {
    vi.mocked(Date.now).mockReturnValue(Date.parse(preview.capturedAt) + elapsed);
    const result = content(await hover()).value;
    expect(result).toContain("**Saved** \u00b7 " + label);
    expect(result).not.toContain(preview.capturedAt);
  });
  it("bounds tall captures", async () => {
    mocks.read.mockResolvedValue({ ...preview, width: 200, height: 1000 });
    expect(content(await hover()).value).toContain('width="40" height="200"');
  });
  it("explains how to create a missing capture without creating one", async () => {
    mocks.read.mockResolvedValue(undefined);
    const result = content(await hover());
    expect(result.value).toContain("Choose Check exists above this element");
    expect(result.value).not.toContain("<img");
    expect(result.isTrusted).toBeUndefined();
  });
  it("handles invalid or unreadable captures without failing the hover", async () => {
    mocks.read.mockRejectedValue(new Error("Unsafe saved preview path"));
    expect(content(await hover()).value).toContain("Saved capture unavailable");
    expect(mocks.error).toHaveBeenCalled();
  });
  const locate = (kind: string) => {
    const target = { ...located, element: { ...located.element, kind } };
    mocks.nameAt.mockReturnValue(target);
    mocks.byName.mockReturnValue(target);
  };
  const openLinks = (value: string) => [...value.matchAll(/\[([^\]]+)\]\(command:wintestkit\.openElementCapture\?([^)]+)\)/g)]
    .map((match) => ({ label: match[1], view: (JSON.parse(decodeURIComponent(match[2])) as { view: string }[])[0].view }));
  it("offers only the whole image for a window definition", async () => {
    locate("window");
    const value = content(await hover()).value;
    expect(value).toContain(preview.cropDataUrl);
    expect(openLinks(value)).toEqual([{ label: "Open full image", view: "element" }]);
    expect(value).not.toContain("Show in window");
    expect(await provider.treeCapture(file, "Login.submit")).toEqual({
      qualname: "Login.submit", image: preview.cropDataUrl, width: 640, height: 200,
      contextImage: undefined, age: "25 min ago",
      message: "Captured by Check Element 25 min ago. Not a live image.",
    });
  });
  it("opens a window's saved image whichever view is asked for", async () => {
    locate("window");
    for (const view of ["element", "window"])
      await mocks.commands.get("wintestkit.openElementCapture")?.({ file, qualname: "Login.submit", view });
    expect(mocks.show.mock.calls).toEqual([["element", preview.cropDataUrl], ["element", preview.cropDataUrl]]);
  });
  it("keeps the app context for elements and collections", async () => {
    for (const kind of ["element", "elements"]) {
      locate(kind);
      expect(openLinks(content(await hover()).value).map((link) => link.view)).toEqual(["element", "window"]);
      expect((await provider.treeCapture(file, "Login.submit"))?.contextImage).toBe(preview.windowDataUrl);
    }
    mocks.show.mockClear();
    await mocks.commands.get("wintestkit.openElementCapture")?.({ file, qualname: "Login.submit", view: "window" });
    expect(mocks.show).toHaveBeenCalledWith("window", preview.windowDataUrl);
  });
  it("says a collection capture is its first of its matches, singular or plural", async () => {
    locate("elements");
    mocks.read.mockResolvedValue({ ...preview, matchCount: 3 });
    expect(content(await hover()).value).toContain("First of 3 matches.");
    expect((await provider.treeCapture(file, "Login.submit"))?.message).toBe("Captured by Check Element 25 min ago. First of 3 matches. Not a live image.");
    mocks.read.mockResolvedValue({ ...preview, matchCount: 1 });
    expect(content(await hover()).value).toContain("First of 1 match.");
  });
  it("does not mention a match count for a single element", async () => {
    mocks.read.mockResolvedValue({ ...preview, matchCount: 3 });
    expect((await provider.treeCapture(file, "Login.submit"))?.message).not.toContain("match");
  });
  it.each(["window", "elements"])("shows the saved reason for %s definitions", async (kind) => {
    locate(kind);
    mocks.read.mockResolvedValue(undefined);
    mocks.status.mockResolvedValue("capture failed");
    expect(content(await hover()).value).toContain("The picture wasn't saved: capture failed");
    expect((await provider.treeCapture(file, "Login.submit"))?.message).toBe("The picture wasn't saved: capture failed");
    await mocks.commands.get("wintestkit.openElementCapture")?.({ file, qualname: "Login.submit", view: "element" });
    expect(mocks.info).toHaveBeenCalledWith("The picture wasn't saved: capture failed");
  });
  it("resolves an element reference through the Python definition provider", async () => {
    mocks.nameAt.mockReturnValueOnce(undefined).mockReturnValueOnce(located);
    mocks.definitions.mockResolvedValue([{ targetUri: { fsPath: file }, targetSelectionRange: range }]);
    expect(content(await hover()).value).toContain(preview.cropDataUrl);
    expect(mocks.definitions).toHaveBeenCalledWith("vscode.executeDefinitionProvider", document.uri, position);
  });
  it("ignores a failed definition lookup without reading captures", async () => {
    mocks.nameAt.mockReturnValue(undefined);
    mocks.definitions.mockRejectedValue(new Error("Provider unavailable"));
    expect(await hover()).toBeUndefined();
    expect(mocks.read).not.toHaveBeenCalled();
    expect(mocks.error).toHaveBeenCalled();
  });
  it.each(["disabled", "untrusted", "cancelled"])("stops when %s during definition lookup", async (state) => {
    mocks.nameAt.mockReturnValueOnce(undefined).mockReturnValueOnce(located);
    mocks.definitions.mockImplementation(async () => {
      if (state === "disabled") mocks.enabled = false;
      if (state === "untrusted") mocks.trusted = false;
      if (state === "cancelled") Object.assign(cancellation, { isCancellationRequested: true });
      return [{ uri: { fsPath: file }, range }];
    });
    expect(await hover()).toBeUndefined();
    expect(mocks.read).not.toHaveBeenCalled();
  });
  it("supports Location results as well as LocationLink results", async () => {
    mocks.nameAt.mockReturnValueOnce(undefined).mockReturnValueOnce(located);
    mocks.definitions.mockResolvedValue([{ uri: { fsPath: file }, range }]);
    expect(content(await hover()).value).toContain(preview.cropDataUrl);
  });
  it("does not guess when a reference resolves to multiple elements", async () => {
    mocks.nameAt.mockReturnValueOnce(undefined).mockReturnValueOnce(located).mockReturnValueOnce({
      ...located, element: { ...located.element, id: "pages/Other.py::Other.submit" },
    });
    mocks.definitions.mockResolvedValue([{ uri: {}, range }, { uri: {}, range }]);
    expect(await hover()).toBeUndefined();
    expect(mocks.read).not.toHaveBeenCalled();
  });
  it("does not show an image for an unrelated symbol", async () => {
    mocks.nameAt.mockReturnValue(undefined);
    expect(await hover()).toBeUndefined();
    expect(mocks.read).not.toHaveBeenCalled();
  });
  it.each(["disabled", "untrusted", "cancelled"])("does no work when %s", async (state) => {
    if (state === "disabled") mocks.enabled = false;
    if (state === "untrusted") mocks.trusted = false;
    if (state === "cancelled") cancellation = { isCancellationRequested: true } as vscode.CancellationToken;
    expect(await hover()).toBeUndefined();
    expect(mocks.read).not.toHaveBeenCalled();
    expect(mocks.definitions).not.toHaveBeenCalled();
  });
  it("honors cancellation while reading a capture", async () => {
    mocks.read.mockImplementation(async () => {
      Object.assign(cancellation, { isCancellationRequested: true });
      return preview;
    });
    expect(await hover()).toBeUndefined();
  });
  it("rereads the capture so successful later checks are immediately visible", async () => {
    await hover();
    mocks.read.mockResolvedValue({ ...preview, capturedAt: new Date(Date.now() - 60000).toISOString() });
    expect(content(await hover()).value).toContain("**Saved** \u00b7 1 min ago");
    expect(mocks.read).toHaveBeenCalledTimes(2);
  });
  it.each(["element", "window"])("opens the validated %s image from a hover link", async (view) => {
    const markdown = content(await hover()).value;
    const links = [...markdown.matchAll(/command:wintestkit\.openElementCapture\?([^)]*)/g)];
    const target = JSON.parse(decodeURIComponent(links[view === "element" ? 0 : 1][1]))[0];
    await mocks.commands.get("wintestkit.openElementCapture")?.(target);
    expect(mocks.byName).toHaveBeenCalledWith({ fsPath: file }, "Login.submit");
    expect(mocks.show).toHaveBeenCalledWith(view, view === "element" ? preview.cropDataUrl : preview.windowDataUrl);
    expect(mocks.read).toHaveBeenCalledTimes(2);
  });
  it.each([null, {}, { file, qualname: "Login.submit", view: "invalid" }])("rejects malformed open arguments %#", async (target) => {
    await mocks.commands.get("wintestkit.openElementCapture")?.(target);
    expect(mocks.read).not.toHaveBeenCalled();
    expect(mocks.show).not.toHaveBeenCalled();
  });
  it("rejects open arguments outside discovered elements", async () => {
    mocks.byName.mockReturnValue(undefined);
    await mocks.commands.get("wintestkit.openElementCapture")?.({ file: "C:/outside.py", qualname: "Login.submit", view: "element" });
    expect(mocks.read).not.toHaveBeenCalled();
  });
  it("disposes the temporary image viewer", () => {
    provider.dispose();
    expect(mocks.dispose).toHaveBeenCalled();
  });
});
