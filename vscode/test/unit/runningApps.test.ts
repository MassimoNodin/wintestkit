import { describe, expect, it, vi } from "vitest";

vi.mock("vscode", () => ({
  Uri: { parse: (value: string) => ({ uri: value }) },
  ThemeIcon: class {
    constructor(readonly id: string) {}
  },
  QuickPickItemKind: { Separator: -1, Default: 0 },
  window: {},
}));
vi.mock("../../src/spy/appIcons", () => ({ readApplicationIcons: vi.fn() }));

import { companionItems, runningAppItems } from "../../src/settings/runningApps";
import { companionList, mainProcess, userCompanionsSetting } from "../../src/settings/companions";

const processes = [
  { name: "ChatGPT.exe", pids: [22976], windowTitle: "ChatGPT" },
  { name: "explorer.exe", pids: [10, 11], windowTitle: "Temp - File Explorer" },
  { name: "TextInputHost.exe", pids: [7952], windowTitle: "" },
];

describe("runningAppItems", () => {
  it("puts applications before Windows' own windows and background processes", () => {
    const items = runningAppItems(processes);
    expect(items.map((item) => item.label)).toEqual([
      "Apps",
      "ChatGPT",
      "Windows, editors and terminals",
      "Temp - File Explorer",
      "Background processes",
      "TextInputHost.exe",
    ]);
    for (const index of [0, 2, 4]) expect(items[index]).toMatchObject({ kind: -1 });
    expect(items[0]).not.toHaveProperty("process");
  });

  it("lists WPF and WinForms apps first when the package tells the toolkit", () => {
    const items = runningAppItems([
      ...processes,
      { name: "Demo.exe", pids: [40], windowTitle: "Orders", framework: "wpf" },
      { name: "devenv.exe", pids: [41], windowTitle: "Demo - Visual Studio", framework: "wpf" },
      { name: "Legacy.exe", pids: [42], windowTitle: "Stock", framework: "winforms" },
      { name: "pwsh.exe", pids: [43], windowTitle: "PowerShell" },
    ]);
    expect(items.map((item) => item.label)).toEqual([
      "WPF and WinForms apps",
      "Orders",
      "Stock",
      "Other apps",
      "ChatGPT",
      "Windows, editors and terminals",
      "Temp - File Explorer",
      "Demo - Visual Studio",
      "PowerShell",
      "Background processes",
      "TextInputHost.exe",
    ]);
  });

  it("leads with the window title and keeps the process name to save", () => {
    const [, chat, , explorer, , host] = runningAppItems(processes);
    expect(chat).toMatchObject({
      label: "ChatGPT",
      description: "ChatGPT.exe  ·  PID 22976",
      process: "ChatGPT.exe",
    });
    expect(explorer?.description).toBe("explorer.exe  ·  2 processes");
    expect(host).toMatchObject({
      label: "TextInputHost.exe",
      description: "PID 7952",
      process: "TextInputHost.exe",
    });
  });

  it("uses the application's icon, taking the first process that has one", () => {
    const items = runningAppItems(processes, {
      "11": "data:image/png;base64,AAAA",
    });
    expect(items[3]?.iconPath).toEqual({ uri: "data:image/png;base64,AAAA" });
    expect(items[1]?.iconPath).toMatchObject({ id: "window" });
  });

  it("puts the currently selected application first and says so", () => {
    const items = runningAppItems(processes, {}, ["explorer.EXE"]);
    expect(items.map((item) => item.label)).toEqual([
      "Current application",
      "Temp - File Explorer",
      "Apps",
      "ChatGPT",
      "Background processes",
      "TextInputHost.exe",
    ]);
    expect(items[1]).toMatchObject({
      process: "explorer.exe",
      description: "explorer.exe  ·  2 processes  ·  currently selected",
    });
    expect(items[3]?.description).not.toContain("currently selected");
  });

  it("adds no current group when the selected application is not running", () => {
    expect(runningAppItems(processes, {}, ["Gone.exe"])).toEqual(
      runningAppItems(processes),
    );
  });

  it("omits a heading with nothing under it", () => {
    expect(runningAppItems([processes[0]!]).map((item) => item.label)).toEqual([
      "Apps",
      "ChatGPT",
    ]);
    expect(runningAppItems([])).toEqual([]);
  });
});

describe("companionItems", () => {
  it("ticks the chosen companions first, running or not, and leaves out the app itself", () => {
    const items = companionItems(processes, ["textinputhost", "Gone.exe"], "ChatGPT.exe");
    expect(items.map((item) => item.label)).toEqual([
      "Companions",
      "TextInputHost",
      "Gone",
      "Windows, editors and terminals",
      "Temp - File Explorer",
    ]);
    expect(items[1]).toMatchObject({ process: "TextInputHost.exe", picked: true });
    expect(items[2]).toMatchObject({
      process: "Gone.exe",
      description: "Gone.exe  ·  not running",
      picked: true,
    });
    expect(items[4]).not.toHaveProperty("picked");
  });

  it("shows a chosen companion that runs without a window as running", () => {
    const items = companionItems(processes, ["TextInputHost.exe"], "ChatGPT.exe");
    expect(items[1]).toMatchObject({
      label: "TextInputHost",
      description: "TextInputHost.exe  ·  PID 7952  ·  no window",
      process: "TextInputHost.exe",
      picked: true,
    });
    expect(items[1]?.description).not.toContain("not running");
  });

  it("lists other windowless processes under Background processes", () => {
    const items = companionItems(processes, [], "ChatGPT.exe");
    expect(items.map((item) => item.label)).toEqual([
      "Windows, editors and terminals",
      "Temp - File Explorer",
      "Background processes",
      "TextInputHost.exe",
    ]);
  });
});

describe("companion settings", () => {
  it("names the app by its process, else by the executable's file name", () => {
    expect(mainProcess({ "app.process": "Main.exe", "app.path": "C:/x/Other.exe" })).toBe("Main.exe");
    expect(mainProcess({ "app.path": String.raw`C:\Apps\Main.exe` })).toBe("Main.exe");
    expect(mainProcess({})).toBeUndefined();
  });
  it("writes User Settings only when the choice differs from what the repository gives", () => {
    expect(userCompanionsSetting(["helper"], ["Helper.exe"])).toBeUndefined();
    expect(userCompanionsSetting([], ["Helper.exe"])).toEqual([]);
    expect(userCompanionsSetting(["Viewer.exe", "Helper.exe"], ["Helper.exe", "Viewer.exe"])).toEqual([
      "Viewer.exe",
      "Helper.exe",
    ]);
    expect(companionList(["A.exe", 3, "", " "])).toEqual(["A.exe"]);
    expect(companionList("A.exe")).toEqual([]);
  });
});
