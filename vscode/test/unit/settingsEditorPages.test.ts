import { describe, expect, it, vi } from "vitest";

vi.mock("vscode", () => {
  const uri = (fsPath: string) => ({ fsPath, toString: () => fsPath });
  return {
    Uri: {
      file: uri,
      joinPath: (base: { fsPath: string }, ...parts: string[]) =>
        uri([base.fsPath, ...parts].join("/")),
    },
    workspace: {
      isTrusted: true,
      onDidChangeTextDocument: () => ({ dispose() {} }),
      onDidSaveTextDocument: () => ({ dispose() {} }),
    },
    window: {},
    commands: {},
  };
});

vi.mock("../../src/settings/files", () => ({
  ensureLocalIgnores: async () => undefined,
  readConfiguration: async () => ({}),
  readConfigurationState: async () => ({ state: "missing" }),
  readOptional: async () => undefined,
}));

import { ConfigurationEditor } from "../../src/settings/editor";

function panel() {
  const disposers: (() => void)[] = [];
  const messages: Record<string, unknown>[] = [];
  const received: { listener?: (message: unknown) => void } = {};
  const fake = {
    disposed: false,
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

function document(fsPath: string) {
  return {
    uri: { fsPath, toString: () => fsPath },
    version: 1,
    isDirty: false,
    getText: () => "{}\n",
  };
}

describe("configuration pages", () => {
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
    const doc = document("C:/work/app/wintestkit.local.yaml");
    await provider.resolveCustomTextEditor(doc as never, page as never);
    const send = async (message: unknown) => {
      page.received.listener?.(message);
      await new Promise((resolve) => setTimeout(resolve, 0));
    };
    await send({ type: "ready" });
    expect(page.messages.at(-1)).toMatchObject({ preferences: { "codeLens.mode": { value: "all", default: "all" } } });
    await send({ type: "change", key: "codeLens.mode", value: "classes", remove: false, version: -1 });
    expect(preferences.set).toHaveBeenCalledWith("codeLens.mode", "classes");
    expect(page.messages.some((message) => message.type === "committed" && message.key === "codeLens.mode")).toBe(true);
    await send({ type: "change", key: "codeLens.mode", remove: true, version: -1 });
    expect(preferences.reset).toHaveBeenCalledWith("codeLens.mode");
    await send({ type: "change", key: "highlight.durationMs", value: 100, remove: false });
    expect(page.messages.at(-1)).toMatchObject({ type: "error", key: "highlight.durationMs", message: expect.stringContaining("200") });
    await send({ type: "change", key: "run.extraArgs", value: ["--report", "x"], remove: false });
    expect(page.messages.at(-1)).toMatchObject({ type: "error", key: "run.extraArgs", message: expect.stringContaining("--report") });
    expect(preferences.set).toHaveBeenCalledTimes(1);
    expect(doc.getText()).toBe("{}\n");
  });
  const editor = () =>
    new ConfigurationEditor({} as never, { fsPath: "ext" } as never, undefined, { get: () => undefined, scopeOf: () => undefined, onDidChange: () => ({ dispose() {} }) } as never);
  const open = (
    provider: ConfigurationEditor,
    file: string,
    target: ReturnType<typeof panel>,
  ) =>
    provider.resolveCustomTextEditor(document(file) as never, target as never);

  it("closes the other page when User or Repository Settings opens", async () => {
    const provider = editor();
    const user = panel();
    const repository = panel();
    await open(provider, "C:/work/app/wintestkit.local.yaml", user);
    expect(user.disposed).toBe(false);
    await open(provider, "C:/work/app/wintestkit.yaml", repository);
    expect(user.disposed).toBe(true);
    expect(repository.disposed).toBe(false);
    const again = panel();
    await open(provider, "C:/work/app/wintestkit.local.yaml", again);
    expect(repository.disposed).toBe(true);
    expect(again.disposed).toBe(false);
  });

  it("asks the page it opens to scroll to a setting, once", async () => {
    const provider = editor();
    // What open() records when User Settings send you to a repository setting.
    (provider as unknown as { pendingFocus: unknown }).pendingFocus = {
      file: "c:/work/app/wintestkit.yaml",
      key: "object_previews_share",
    };
    const repository = panel();
    await open(provider, "C:/work/app/wintestkit.yaml", repository);
    const states = async () => {
      repository.received.listener?.({ type: "ready" });
      await new Promise((resolve) => setTimeout(resolve, 0));
      return repository.messages.filter((message) => message.type === "state");
    };
    expect((await states())[0]).toMatchObject({ focus: "object_previews_share" });
    expect((await states())[1]?.focus).toBeUndefined();
  });

  it("does not send another file's pending focus to a page", async () => {
    const provider = editor();
    (provider as unknown as { pendingFocus: unknown }).pendingFocus = {
      file: "c:/work/app/wintestkit.yaml",
      key: "object_previews_share",
    };
    const user = panel();
    await open(provider, "C:/work/app/wintestkit.local.yaml", user);
    user.received.listener?.({ type: "ready" });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(user.messages.find((message) => message.type === "state")?.focus).toBeUndefined();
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
});
