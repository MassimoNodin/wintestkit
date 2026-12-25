import { describe, expect, it } from "vitest";
import { parseSpyRequest, SPY_TOUR_ACTIONS } from "../../src/spy/messages";

describe("Spy message contract", () => {
  it("accepts only navigation actions from the optional tutorial", () => {
    for (const action of SPY_TOUR_ACTIONS)
      expect(parseSpyRequest({ type: "tour", action })).toEqual({ type: "tour", action });
    for (const action of [undefined, "launch", "pickApp", "execute", 12])
      expect(parseSpyRequest({ type: "tour", action })).toBeUndefined();
  });
  it("accepts a definition's place and the mount keyword to open, and nothing else", () => {
    expect(
      parseSpyRequest({ type: "openDefinition", id: "a::B.c", index: 2, target: "override", x: 1 }),
    ).toEqual({ type: "openDefinition", id: "a::B.c", index: 2, target: "override" });
    expect(
      parseSpyRequest({ type: "openDefinition", id: "a::B.c", target: "windowOverride" }),
    ).toEqual({ type: "openDefinition", id: "a::B.c", target: "windowOverride" });
    for (const invalid of [
      { index: -1 },
      { index: 1.5 },
      { index: "1" },
      { index: 100000 },
      { target: "declaration" },
      { target: 1 },
    ])
      expect(parseSpyRequest({ type: "openDefinition", id: "a::B.c", ...invalid })).toBeUndefined();
  });
  it("allows only known message types and validates payloads", () => {
    expect(
      parseSpyRequest({ type: "select", nodeId: "node:1", extra: "ignored" }),
    ).toEqual({ type: "select", nodeId: "node:1" });
    // Every property loads with the selection; there is no request for a button to send.
    expect(
      parseSpyRequest({ type: "loadProperties", nodeId: "node:1" }),
    ).toBeUndefined();
    expect(
      parseSpyRequest({ type: "copy", text: "button = Element()" }),
    ).toBeDefined();
    expect(
      parseSpyRequest({ type: "openDefinition", id: "pages/a.py::A.b", x: 1 }),
    ).toEqual({ type: "openDefinition", id: "pages/a.py::A.b" });
    expect(parseSpyRequest({ type: "ready", showOtherApps: true })).toEqual({
      type: "ready",
      showOtherApps: true,
    });
    expect(parseSpyRequest({ type: "chooseApp" })).toEqual({ type: "chooseApp" });
    expect(parseSpyRequest({ type: "openSpy", x: 1 })).toEqual({ type: "openSpy" });
    expect(parseSpyRequest({ type: "openGettingStarted" })).toBeUndefined();
    expect(parseSpyRequest({ type: "ready", showOtherApps: "yes" })).toEqual({
      type: "ready",
    });
    expect(parseSpyRequest({ type: "showTemplateParts", enabled: true })).toEqual({
      type: "showTemplateParts",
      enabled: true,
    });
    expect(parseSpyRequest({ type: "showTemplateParts", enabled: true })).toEqual({
      type: "showTemplateParts",
      enabled: true,
    });
    expect(parseSpyRequest({ type: "showTemplateParts", enabled: "yes" })).toBeUndefined();
    expect(parseSpyRequest({ type: "showParentBoxes", enabled: true })).toEqual({
      type: "showParentBoxes",
      enabled: true,
    });
    expect(parseSpyRequest({ type: "showParentBoxes" })).toBeUndefined();
    expect(parseSpyRequest({ type: "showPageBoxes", enabled: true })).toEqual({ type: "showPageBoxes", enabled: true });
    expect(parseSpyRequest({ type: "showPageBoxes", enabled: 1 })).toBeUndefined();
    expect(parseSpyRequest({ type: "pageBoxesColor", color: "#00aaFF" })).toEqual({ type: "pageBoxesColor", color: "#00aaFF" });
    expect(parseSpyRequest({ type: "pageBoxesColor", color: "blue" })).toBeUndefined();
    expect(parseSpyRequest({ type: "hoverParentBox", nodeId: "save" })).toEqual({ type: "hoverParentBox", nodeId: "save" });
    expect(parseSpyRequest({ type: "hoverParentBox", nodeId: 7 })).toEqual({ type: "hoverParentBox" });
    expect(parseSpyRequest({ type: "showOtherApps", enabled: false })).toEqual({
      type: "showOtherApps",
      enabled: false,
    });
    for (const invalid of [
      null,
      "pick",
      {},
      { type: "execute" },
      { type: "launchApp" },
      { type: "showOtherApps" },
      { type: "showOtherApps", enabled: "yes" },
      { type: "showTemplateParts" },
      { type: "showTemplateParts", enabled: "yes" },
      { type: "select", nodeId: 1 },
      { type: "loadProperties", nodeId: 1 },
      { type: "select", nodeId: "x".repeat(513) },
      { type: "copy", text: "x".repeat(100001) },
      { type: "openDefinition" },
      { type: "openDefinition", id: 3 },
      { type: "openDefinition", id: "x".repeat(2049) },
    ])
      expect(parseSpyRequest(invalid)).toBeUndefined();
  });
  it("does not accept caller-controlled suggestion code for insertion", () => {
    // The node and code only name what the view showed; the host inserts its own suggestion.
    expect(
      parseSpyRequest({ type: "addToPage", nodeId: "n1", code: "Element()", suggestion: { code: "unsafe" } }),
    ).toEqual({ type: "addToPage", nodeId: "n1", code: "Element()" });
    for (const request of [{}, { nodeId: "n1" }, { code: "Element()" }, { nodeId: "", code: "Element()" }, { nodeId: "n1", code: "" }, { nodeId: 1, code: "Element()" }])
      expect(parseSpyRequest({ type: "addToPage", ...request })).toBeUndefined();
  });
  it("accepts a fold choice only for a named group of a selected object", () => {
    expect(parseSpyRequest({ type: "disclosure", nodeId: "n1", name: "locator", open: false, x: 1 })).toEqual({ type: "disclosure", nodeId: "n1", name: "locator", open: false });
    for (const request of [{ name: "locator", open: true }, { nodeId: "", name: "locator", open: true }, { nodeId: "n1", name: "preview", open: true }, { nodeId: "n1", name: "selection", open: true }, { nodeId: "n1", open: true }])
      expect(parseSpyRequest({ type: "disclosure", ...request })).toBeUndefined();
  });
  it("accepts a Basic view request only for a group-qualified key and a boolean", () => {
    expect(parseSpyRequest({ type: "basicProperty", key: "Standard/Enabled", pinned: true, x: 1 })).toEqual({
      type: "basicProperty", key: "Standard/Enabled", pinned: true,
    });
    for (const key of ["Standard/Enabled", "Extended/AutomationId", ".NET/Content", "Win32 Window/Window Class", "UI Automation/HelpText"])
      expect(parseSpyRequest({ type: "basicProperty", key, pinned: false })).toEqual({ type: "basicProperty", key, pinned: false });
    for (const request of [
      { key: "Enabled", pinned: true }, { key: "Other/Enabled", pinned: true }, { key: "Standard/", pinned: true },
      { key: "Standard/" + "a".repeat(201), pinned: true }, { key: "Standard/a\nb", pinned: true }, { key: 5, pinned: true },
      { key: "Standard/Enabled", pinned: "yes" }, { key: "Standard/Enabled" }, { key: "standard/Enabled", pinned: true },
    ])
      expect(parseSpyRequest({ type: "basicProperty", ...request })).toBeUndefined();
    expect(parseSpyRequest({ type: "pinProperty", name: "HelpText", pinned: true })).toBeUndefined();
  });
  it("accepts a search of the app for a text of reasonable length", () => {
    expect(parseSpyRequest({ type: "searchApp", text: "  Save as ", processId: 42, extra: 1 })).toEqual({ type: "searchApp", text: "Save as", processId: 42 });
    expect(parseSpyRequest({ type: "searchApp", text: "é".repeat(100) })).toEqual({ type: "searchApp", text: "é".repeat(100) });
    expect(parseSpyRequest({ type: "searchApp", text: "a", processId: "42" })).toEqual({ type: "searchApp", text: "a" });
    for (const text of ["", "  ", "a".repeat(101), 5, undefined]) expect(parseSpyRequest({ type: "searchApp", text })).toBeUndefined();
    expect(parseSpyRequest({ type: "openFound", nodeId: "n1", extra: 1 })).toEqual({ type: "openFound", nodeId: "n1" });
    expect(parseSpyRequest({ type: "openFound" })).toBeUndefined();
  });
  it("accepts the reset request", () => {
    expect(parseSpyRequest({ type: "resetBasicProperties", extra: 1 })).toEqual({ type: "resetBasicProperties" });
  });
  it("accepts a tree width in pixels, or null to forget it, and nothing else", () => {
    expect(parseSpyRequest({ type: "treeWidth", width: 412.4 })).toEqual({ type: "treeWidth", width: 412 });
    expect(parseSpyRequest({ type: "treeWidth", width: null })).toEqual({ type: "treeWidth", width: null });
    for (const width of [99, 10001, NaN, Infinity, "400", undefined, -5])
      expect(parseSpyRequest({ type: "treeWidth", width })).toBeUndefined();
  });
});
