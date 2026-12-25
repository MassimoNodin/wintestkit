import { beforeEach, describe, expect, it, vi } from "vitest";
import { parse } from "yaml";

// Open text documents by path, which the page reads and edits like VS Code would.
const store = vi.hoisted(() => ({
  documents: new Map<string, ReturnType<typeof makeDocument>>(),
  // What the files hold on disk, written by save().
  disk: new Map<string, string>(),
}));
function makeDocument(fsPath: string, text = "{}\n") {
  const doc = {
    uri: { fsPath, toString: () => fsPath },
    version: 1,
    isDirty: false,
    text,
    saves: 0,
    getText: () => doc.text,
    positionAt: (offset: number) => offset,
    save: async () => {
      doc.saves++;
      doc.isDirty = false;
      store.disk.set(fsPath, doc.text);
      return true;
    },
  };
  return doc;
}

vi.mock("vscode", () => {
  const uri = (fsPath: string) => ({ fsPath, toString: () => fsPath });
  class WorkspaceEdit {
    replacements: { uri: { fsPath: string }; text: string }[] = [];
    replace(target: { fsPath: string }, _range: unknown, text: string) {
      this.replacements.push({ uri: target, text });
    }
  }
  return {
    Uri: {
      file: uri,
      joinPath: (base: { fsPath: string }, ...parts: string[]) =>
        uri([base.fsPath, ...parts].join("/")),
    },
    Range: class {
      start: { line: number; character: number };
      constructor(line: number, character: number) { this.start = { line, character }; }
    },
    RelativePattern: class {},
    WorkspaceEdit,
    workspace: {
      isTrusted: true,
      get textDocuments() {
        return [...store.documents.values()];
      },
      onDidChangeTextDocument: () => ({ dispose() {} }),
      onDidSaveTextDocument: () => ({ dispose() {} }),
      createFileSystemWatcher: () => {
        const event = () => ({ dispose() {} });
        return { onDidChange: event, onDidCreate: event, onDidDelete: event, dispose() {} };
      },
      openTextDocument: async (target: { fsPath: string }) => {
        const existing = store.documents.get(target.fsPath);
        if (existing) return existing;
        const created = makeDocument(target.fsPath);
        store.documents.set(target.fsPath, created);
        return created;
      },
      applyEdit: async (edit: WorkspaceEdit) => {
        for (const { uri: target, text } of edit.replacements) {
          const doc = store.documents.get(target.fsPath);
          if (!doc) return false;
          doc.text = text;
          doc.version++;
          doc.isDirty = true;
        }
        return true;
      },
      fs: { writeFile: async () => undefined },
    },
    window: { showWarningMessage: vi.fn(async () => undefined), showErrorMessage: vi.fn(async () => undefined) },
    commands: { executeCommand: vi.fn(async () => undefined) },
  };
});

vi.mock("../../src/settings/files", async () => {
  const model = await import("../../src/settings/model");
  const layer = (text?: string) =>
    text === undefined ? {} : model.flattenSettings(model.parseSettings(text, false).toJS() ?? {});
  const defaults = Object.fromEntries(
    model.settingFields.filter((field) => field.default !== undefined).map((field) => [field.key, field.default]),
  );
  const { configurationNames } = await vi.importActual<typeof import("../../src/settings/files")>("../../src/settings/files");
  return {
    configurationNames,
    ensureLocalIgnores: async () => undefined,
    configurationLayers: async (root: { fsPath: string }, sources: Record<string, string> = {}) => ({
      "pyproject.toml": {},
      "wintestkit.yaml": layer(sources["wintestkit.yaml"] ?? store.disk.get(root.fsPath + "/wintestkit.yaml")),
      "wintestkit.local.toml": {},
      "wintestkit.local.yaml": layer(sources["wintestkit.local.yaml"] ?? store.disk.get(root.fsPath + "/wintestkit.local.yaml")),
    }),
    usableConfiguration: async (_root: unknown, sources: Record<string, string> = {}) => ({
      ...defaults,
      ...layer(sources["wintestkit.yaml"]),
      ...layer(sources["wintestkit.local.yaml"]),
    }),
    readConfigurationState: async () => ({ state: "missing" }),
    readOptional: async (target: { fsPath: string }) => store.disk.get(target.fsPath),
    configurationProblemMessage: () => "",
    openConfigurationProblem: async () => undefined,
  };
});

import { ConfigurationEditor } from "../../src/settings/editor";

function panel() {
  const disposers: (() => void)[] = [];
  const messages: Record<string, unknown>[] = [];
  const received: { listener?: (message: unknown) => void } = {};
  const fake = {
    disposed: false,
    revealed: 0,
    messages,
    received,
    webview: {
      options: {},
      cspSource: "csp",
      html: "",
      asWebviewUri: (uri: unknown) => uri,
      onDidReceiveMessage: (listener: (message: unknown) => void) => {
        received.listener = listener;
        return { dispose() {} };
      },
      postMessage: async (message: Record<string, unknown>) => {
        messages.push(message);
        return true;
      },
    },
    reveal() {
      fake.revealed++;
    },
    onDidDispose: (listener: () => void) => {
      disposers.push(listener);
      return { dispose() {} };
    },
    dispose() {
      if (fake.disposed) return;
      fake.disposed = true;
      for (const listener of disposers) listener();
    },
  };
  return fake;
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

function memento() {
  const values = new Map<string, unknown>();
  return {
    values,
    get: (key: string) => values.get(key),
    update: async (key: string, value: unknown) => {
      values.set(key, value);
    },
  };
}

const quietPreferences = () => ({
  get: () => undefined,
  scopeOf: () => undefined,
  onDidChange: () => ({ dispose() {} }),
});

describe("configuration pages", () => {
  beforeEach(() => {
    store.documents.clear();
    store.disk.clear();
  });

  // Opens the page for a project whose files hold `shared` and `local`, bound to the local file.
  async function project(shared: string, local: string, state = memento(), saveSettings?: unknown) {
    store.documents.set("C:/work/app/wintestkit.yaml", makeDocument("C:/work/app/wintestkit.yaml", shared));
    const bound = makeDocument("C:/work/app/wintestkit.local.yaml", local);
    store.documents.set(bound.uri.fsPath, bound);
    store.disk.set("C:/work/app/wintestkit.yaml", shared);
    store.disk.set(bound.uri.fsPath, local);
    const provider = new ConfigurationEditor({} as never, { fsPath: "ext" } as never, undefined, quietPreferences() as never, state as never, saveSettings as never);
    const page = panel();
    await provider.resolveCustomTextEditor(bound as never, page as never);
    expect(page).toMatchObject({ title: "Project settings" });
    const send = async (message: unknown) => {
      page.received.listener?.(message);
      await tick();
      await tick();
    };
    await send({ type: "ready" });
    const text = (name: string) => store.documents.get("C:/work/app/" + name)!.getText();
    const lastState = () => page.messages.filter((message) => message.type === "state").at(-1) as Record<string, Record<string, unknown>>;
    const doc = (name: string) => store.documents.get("C:/work/app/" + name)!;
    return { page, send, text, lastState, state, doc };
  }

  it("sends both files' values to one page", async () => {
    const { lastState } = await project("timeout: 15\napp:\n  process: Orders.exe\n", "timeout: 30\n");
    expect(lastState().repository).toEqual({ timeout: 15, "app.process": "Orders.exe" });
    expect(lastState().user).toEqual({ timeout: 30 });
    expect(lastState().effective).toMatchObject({ timeout: 30, "app.process": "Orders.exe" });
  });

  it("writes environment variables as a mapping of text", async () => {
    const { send, text } = await project("{}\n", "{}\n");
    await send({ type: "change", side: "user", key: "app.env", value: { MODE: "test", PORT: "8080" }, remove: false });
    expect(parse(text("wintestkit.local.yaml"))).toEqual({ app: { env: { MODE: "test", PORT: "8080" } } });
    await send({ type: "change", side: "user", key: "app.env", value: {}, remove: true });
    expect(text("wintestkit.local.yaml")).not.toContain("env");
  });

  it("writes a change to the file of the side the row edits", async () => {
    const { send, text } = await project("timeout: 15\n", "{}\n");
    await send({ type: "change", side: "git", key: "timeout", value: 20, remove: false });
    expect(text("wintestkit.yaml")).toMatch(/timeout: 20/);
    expect(text("wintestkit.local.yaml")).not.toMatch(/timeout/);
    await send({ type: "change", side: "user", key: "timeout", value: 45, remove: false });
    expect(text("wintestkit.local.yaml")).toMatch(/timeout: 45/);
    expect(text("wintestkit.yaml")).toMatch(/timeout: 20/);
  });

  it("sets your value aside when you follow Git, and brings it back when you use yours", async () => {
    const { send, text, lastState, state } = await project("timeout: 15\n", "timeout: 30\n");
    await send({ type: "use", side: "git", key: "timeout" });
    expect(text("wintestkit.local.yaml")).not.toMatch(/timeout/);
    expect(text("wintestkit.yaml")).toMatch(/timeout: 15/);
    expect(lastState().parked).toEqual({ timeout: 30 });
    expect(state.values.get("wintestkit.settings.parked")).toEqual({ "c:/work/app": { timeout: 30 } });
    await send({ type: "use", side: "user", key: "timeout" });
    expect(text("wintestkit.local.yaml")).toMatch(/timeout: 30/);
    expect(lastState().parked).toEqual({});
  });

  it("starts Git from the value in use when Git has none, and sets yours aside", async () => {
    const { send, text, lastState } = await project("{}\n", "timeout: 30\n");
    await send({ type: "use", side: "git", key: "timeout" });
    expect(text("wintestkit.yaml")).toMatch(/timeout: 30/);
    expect(text("wintestkit.local.yaml")).not.toMatch(/timeout/);
    expect(lastState().parked).toEqual({ timeout: 30 });
  });

  it("starts your value from the one in use", async () => {
    const { send, text } = await project("timeout: 15\n", "{}\n");
    await send({ type: "use", side: "user", key: "timeout" });
    expect(text("wintestkit.local.yaml")).toMatch(/timeout: 15/);
  });

  it("removes a Git value, and your value with it set aside", async () => {
    const { send, text, lastState } = await project("timeout: 15\n", "replay_fps: 10\n");
    await send({ type: "clear", side: "git", key: "timeout" });
    expect(text("wintestkit.yaml")).not.toMatch(/timeout/);
    await send({ type: "clear", side: "user", key: "replay_fps" });
    expect(text("wintestkit.local.yaml")).not.toMatch(/replay_fps/);
    expect(lastState().parked).toEqual({ replay_fps: 10 });
  });

  it("refuses a Git value for a setting that is yours only", async () => {
    const { page, send, text } = await project("{}\n", "{}\n");
    await send({ type: "use", side: "git", key: "app.cwd" });
    expect(page.messages.at(-1)).toMatchObject({ type: "error", key: "app.cwd" });
    expect(text("wintestkit.yaml")).toBe("{}\n");
  });

  it("refuses a change computed from a file that has changed since", async () => {
    const { page, send, text, lastState } = await project("timeout: 15\n", "{}\n");
    const versions = lastState().versions;
    store.documents.get("C:/work/app/wintestkit.yaml")!.version++;
    await send({ type: "change", side: "git", key: "timeout", value: 20, remove: false, versions });
    expect(page.messages.at(-1)).toEqual({
      type: "error", key: "timeout", restore: true,
      message: "wintestkit.yaml was changed outside this page, so your change wasn't made. Check the value and enter it again.",
    });
    expect(text("wintestkit.yaml")).toBe("timeout: 15\n");
  });

  it("doesn't take the page's own previous edit for a change made elsewhere", async () => {
    const { page, send, text, lastState, doc } = await project("timeout: 15\n", "timeout: 5\n");
    const versions = lastState().versions;
    await send({ type: "change", side: "user", key: "timeout", value: 7, remove: false, versions });
    // Back to the saved value: the page puts the file back itself, which changes its version again.
    await send({ type: "change", side: "user", key: "timeout", value: 5, remove: false, versions });
    expect(doc("wintestkit.local.yaml").version).toBeGreaterThan(3);
    await send({ type: "change", side: "user", key: "timeout", value: 9, remove: false, versions });
    expect(text("wintestkit.local.yaml")).toBe("timeout: 9\n");
    expect(page.messages.filter((message) => message.type === "error")).toEqual([]);
    // One made in between still counts.
    doc("wintestkit.local.yaml").version++;
    await send({ type: "change", side: "user", key: "timeout", value: 11, remove: false, versions });
    expect(page.messages.at(-1)).toMatchObject({ type: "error", restore: true });
  });

  it("names a refused setting as the page does", async () => {
    const { page, send } = await project("{}\n", "{}\n");
    await send({ type: "change", side: "user", key: "replay_fps", value: 0, remove: false });
    expect(page.messages.at(-1)).toEqual({ type: "error", key: "replay_fps", message: "Replay capture rate is 0. Use a number greater than 0 and at most 30." });
  });

  it("saves, resets and validates preferences without editing YAML", async () => {
    const preferences = {
      get: (key: string) => ({ "codeLens.mode": "all", "highlight.durationMs": 1500, "reports.keep": 20, "reports.openOnFailure": true, "run.extraArgs": [] })[key],
      scopeOf: () => undefined,
      onDidChange: () => ({ dispose() {} }),
      set: vi.fn(async () => undefined),
      reset: vi.fn(async () => undefined),
    };
    const provider = new ConfigurationEditor({} as never, { fsPath: "ext" } as never, undefined, preferences as never);
    const page = panel();
    const doc = makeDocument("C:/work/app/wintestkit.local.yaml");
    await provider.resolveCustomTextEditor(doc as never, page as never);
    const send = async (message: unknown) => {
      page.received.listener?.(message);
      await tick();
    };
    await send({ type: "ready" });
    expect(page.messages.at(-1)).toMatchObject({ preferences: { "codeLens.mode": { value: "all", default: "all" } } });
    await send({ type: "change", side: "user", key: "codeLens.mode", value: "classes", remove: false });
    // Held on the page until Save.
    expect(preferences.set).not.toHaveBeenCalled();
    expect(page.messages.at(-1)).toMatchObject({ dirty: true, unsaved: { git: 0, user: 1 }, preferences: { "codeLens.mode": { value: "classes", scope: "personal" } } });
    expect(page.messages.some((message) => message.type === "committed" && message.key === "codeLens.mode")).toBe(true);
    await send({ type: "save" });
    expect(preferences.set).toHaveBeenCalledWith("codeLens.mode", "classes");
    expect(page.messages.at(-1)).toMatchObject({ dirty: false });
    preferences.scopeOf = (() => "personal") as never;
    await send({ type: "change", side: "user", key: "codeLens.mode", remove: true });
    await send({ type: "save" });
    expect(preferences.reset).toHaveBeenCalledWith("codeLens.mode");
    await send({ type: "change", side: "user", key: "highlight.durationMs", value: 100, remove: false });
    expect(page.messages.at(-1)).toMatchObject({ type: "error", key: "highlight.durationMs", message: expect.stringContaining("200") });
    await send({ type: "change", side: "user", key: "run.extraArgs", value: ["--report", "x"], remove: false });
    expect(page.messages.at(-1)).toMatchObject({ type: "error", key: "run.extraArgs", message: expect.stringContaining("--report") });
    expect(preferences.set).toHaveBeenCalledTimes(1);
    expect(doc.getText()).toBe("{}\n");
  });

  const editor = () =>
    new ConfigurationEditor({} as never, { fsPath: "ext" } as never, undefined, quietPreferences() as never);
  const open = (
    provider: ConfigurationEditor,
    file: string,
    target: ReturnType<typeof panel>,
  ) =>
    provider.resolveCustomTextEditor(makeDocument(file) as never, target as never);

  it("keeps one page per project, whichever file opens it", async () => {
    const provider = editor();
    const user = panel();
    const repository = panel();
    await open(provider, "C:/work/app/wintestkit.local.yaml", user);
    expect(user.disposed).toBe(false);
    await open(provider, "C:/work/app/wintestkit.yaml", repository);
    expect(user.disposed).toBe(true);
    expect(repository.disposed).toBe(false);
  });

  it("brings the open page forward and sends it to a setting instead of opening another", async () => {
    const provider = editor();
    const page = panel();
    await open(provider, "C:/work/app/wintestkit.local.yaml", page);
    await provider.open({ fsPath: "C:/work/app" } as never, false, "object_previews_share");
    expect(page.revealed).toBe(1);
    expect(page.messages.at(-1)).toEqual({ type: "focus", key: "object_previews_share" });
  });

  it("asks the page it opens to scroll to a setting, once", async () => {
    const provider = editor();
    // What open() records when another view sends you to a setting.
    (provider as unknown as { pendingFocus: unknown }).pendingFocus = {
      folder: "c:/work/app",
      key: "object_previews_share",
    };
    const page = panel();
    await open(provider, "C:/work/app/wintestkit.yaml", page);
    const states = async () => {
      page.received.listener?.({ type: "ready" });
      await tick();
      return page.messages.filter((message) => message.type === "state");
    };
    expect((await states())[0]).toMatchObject({ focus: "object_previews_share" });
    expect((await states())[1]?.focus).toBeUndefined();
  });

  it("does not send another project's pending focus to a page", async () => {
    const provider = editor();
    (provider as unknown as { pendingFocus: unknown }).pendingFocus = {
      folder: "c:/work/other",
      key: "object_previews_share",
    };
    const page = panel();
    await open(provider, "C:/work/app/wintestkit.local.yaml", page);
    page.received.listener?.({ type: "ready" });
    await tick();
    expect(page.messages.find((message) => message.type === "state")?.focus).toBeUndefined();
  });

  it("leaves the pages of another project alone", async () => {
    const provider = editor();
    const first = panel();
    const second = panel();
    await open(provider, "C:/work/one/wintestkit.local.yaml", first);
    await open(provider, "C:/work/two/wintestkit.yaml", second);
    expect(first.disposed).toBe(false);
    expect(second.disposed).toBe(false);
  });

  it("forgets a page that was closed", async () => {
    const provider = editor();
    const user = panel();
    await open(provider, "C:/work/app/wintestkit.local.yaml", user);
    user.dispose();
    const repository = panel();
    await open(provider, "C:/work/app/wintestkit.yaml", repository);
    expect(repository.disposed).toBe(false);
  });

  it("keeps changes in the files until Save, counted for Git and for you", async () => {
    const { send, doc, lastState } = await project("timeout: 15\n", "{}\n");
    await send({ type: "change", side: "git", key: "timeout", value: 20, remove: false });
    await send({ type: "change", side: "user", key: "replay_fps", value: 10, remove: false });
    expect(doc("wintestkit.yaml").saves).toBe(0);
    expect(doc("wintestkit.local.yaml").saves).toBe(0);
    expect(lastState()).toMatchObject({ dirty: true, unsaved: { git: 1, user: 1 } });
    await send({ type: "save" });
    expect(store.disk.get("C:/work/app/wintestkit.yaml")).toMatch(/timeout: 20/);
    expect(store.disk.get("C:/work/app/wintestkit.local.yaml")).toMatch(/replay_fps: 10/);
    expect(lastState()).toMatchObject({ dirty: false, saving: false, unsaved: { git: 0, user: 0 } });
  });

  it("puts the files and your set-aside values back on Discard", async () => {
    const { send, text, lastState } = await project("timeout: 15\n", "timeout: 30\n");
    await send({ type: "use", side: "git", key: "timeout" });
    expect(lastState().parked).toEqual({ timeout: 30 });
    await send({ type: "discard" });
    expect(text("wintestkit.local.yaml")).toBe("timeout: 30\n");
    expect(text("wintestkit.yaml")).toBe("timeout: 15\n");
    expect(lastState()).toMatchObject({ dirty: false, parked: {} });
  });

  it("restarts the server after a save and tells the page each step", async () => {
    const saveSettings = vi.fn(async (_root: unknown, save: () => Promise<void>, progress: (step: string) => void) => {
      await save();
      progress("stopping");
      progress("starting");
      return true;
    });
    const { page, send } = await project("timeout: 15\n", "{}\n", memento(), saveSettings);
    await send({ type: "change", side: "git", key: "timeout", value: 20, remove: false });
    await send({ type: "save" });
    expect(saveSettings).toHaveBeenCalledTimes(1);
    expect(store.disk.get("C:/work/app/wintestkit.yaml")).toMatch(/timeout: 20/);
    expect(page.messages.filter((message) => message.type === "restart").map((message) => message.step)).toEqual(["stopping", "starting", "done"]);
  });

  it("says so when the server doesn't start again, and not when there was nothing to restart", async () => {
    const failing = vi.fn(async (_root: unknown, save: () => Promise<void>, progress: (step: string) => void) => {
      await save();
      progress("stopping");
      throw new Error("python exited");
    });
    const first = await project("timeout: 15\n", "{}\n", memento(), failing);
    await first.send({ type: "change", side: "git", key: "timeout", value: 20, remove: false });
    await first.send({ type: "save" });
    expect(first.page.messages.filter((message) => message.type === "restart").at(-1)).toMatchObject({ step: "failed", message: expect.stringContaining("python exited") });
    const idle = vi.fn(async (_root: unknown, save: () => Promise<void>) => {
      await save();
      return false;
    });
    const second = await project("timeout: 15\n", "{}\n", memento(), idle);
    await second.send({ type: "change", side: "git", key: "timeout", value: 20, remove: false });
    await second.send({ type: "save" });
    expect(second.page.messages.some((message) => message.type === "restart")).toBe(false);
  });

  it("has nothing unsaved after a setting is changed and changed back", async () => {
    const { send, text, lastState } = await project("timeout: 15\n", "{}\n");
    await send({ type: "change", side: "git", key: "timeout", value: 20, remove: false });
    expect(lastState()).toMatchObject({ dirty: true, unsaved: { git: 1, user: 0 } });
    await send({ type: "change", side: "git", key: "timeout", value: 15, remove: false });
    expect(lastState()).toMatchObject({ dirty: false, unsaved: { git: 0, user: 0 } });
    expect(text("wintestkit.yaml")).toBe("timeout: 15\n");
  });
});
