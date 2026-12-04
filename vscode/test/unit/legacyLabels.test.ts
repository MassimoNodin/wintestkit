import { createRequire } from "node:module";
import { describe, expect, it } from "vitest";

const { legacyLabel, legacyProcessLabel } = createRequire(import.meta.url)("../../media/spy/treeLabels.js");

describe("legacy labels", () => {
  it("formats WinForms names and unnamed controls", () => {
    const node = { source: "winforms", info: { controlType: "Pane", name: "Caption", automationId: "" }, identity: { type: "Example.Panel" }, wpfOrdinal: 2 };
    expect(legacyLabel(node)).toBe('WinFormsObject("Panel", "Caption", 2)');
    expect(createRequire(import.meta.url)("../../media/spy/treeLabels.js").formatAdapter(2)).toBe('WinFormsObject("WinFormsAdapter", "", 2)');
    expect(legacyLabel({ ...node, info: { ...node.info, automationId: "named" } })).toBe('WinFormsObject("named")');
  });
  it("formats window and WPF steps with their own rules", () => {
    const node = { source: "wpf", info: { controlType: "Window" }, identity: { type: "Example.Window" }, wpfText: "Title", wpfNameText: "", wpfOrdinal: 2 };
    expect(legacyLabel({ ...node, windowNode: true })).toBe('WPFObject("HwndSource: Window", "Title")');
    expect(legacyLabel({ ...node, windowNode: true, identity: { type: "Example.Window", xName: "Main" } })).toBe('WPFObject("HwndSource: Main")');
    expect(legacyLabel(node)).toBe('WPFObject("Window", "", 2)');
    expect(legacyLabel({ ...node, identity: { type: "Example.Window", xName: "Main" } })).toBe('WPFObject("Main")');
    expect(legacyProcessLabel("sample.EXE")).toBe('Process("sample")');
  });
});
