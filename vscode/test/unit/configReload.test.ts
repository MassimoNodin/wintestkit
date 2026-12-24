import { mkdtemp, rm, unlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import * as path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type * as vscode from "vscode";
import { ConfigChanges } from "../../src/configChanges";
import { CONFIG_RELOAD_DELAY_MS, ConfigReload } from "../../src/configReload";
import type { Project } from "../../src/server/serverManager";

/** Reads real files, so the tests wait for these reads and not for a time they might take. */
class TrackedChanges extends ConfigChanges {
  private readonly reading = new Set<Promise<unknown>>();

  private track<T>(work: Promise<T>): Promise<T> {
    this.reading.add(work);
    const done = () => { this.reading.delete(work); };
    void work.then(done, done);
    return work;
  }
  override prime(root: string): Promise<void> { return this.track(super.prime(root)); }
  override changed(file: string): Promise<boolean> { return this.track(super.changed(file)); }

  /** Until nothing is read any more and what follows from the last read is done. */
  async idle(): Promise<void> {
    do {
      await Promise.allSettled(this.reading);
      await new Promise((resolve) => setImmediate(resolve));
    } while (this.reading.size);
  }
}

describe("config reload", () => {
  let root: string;
  let project: Project;
  let all: Project[];
  const saving = new Set<string>();
  const servers = { restartIfStarted: vi.fn<(project: Project) => Promise<unknown>>(async () => undefined) };
  const onChanged = vi.fn();
  const onError = vi.fn();
  let reload: ConfigReload;
  let changes: TrackedChanges;
  /** Lets the delay pass and the files be looked at. */
  const settle = async () => {
    await vi.advanceTimersByTimeAsync(CONFIG_RELOAD_DELAY_MS);
    await changes.idle();
  };
  const uri = (name: string) => ({ fsPath: path.join(root, name) }) as vscode.Uri;
  const list = (projects: Project[]) => { all = projects; reload.projectsChanged(); };
  beforeEach(async () => {
    vi.clearAllMocks();
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    changes = new TrackedChanges();
    saving.clear();
    root = await mkdtemp(path.join(tmpdir(), "wintestkit-reload-"));
    await writeFile(path.join(root, "wintestkit.yaml"), "app:\n  path: demo.exe\n");
    project = { name: "demo", root: { fsPath: root, toString: () => "demo" } } as unknown as Project;
    all = [project];
    reload = new ConfigReload({
      projects: { get all() { return all; }, projectFor: () => all[0] },
      servers,
      changes,
      saving: (key) => saving.has(key),
      enabled: () => true,
      onChanged,
      onError,
    });
    reload.projectsChanged();
    await changes.idle();
  });
  afterEach(async () => {
    reload.dispose();
    vi.useRealTimers();
    await rm(root, { recursive: true, force: true });
  });

  it("restarts once for an edit", async () => {
    await writeFile(path.join(root, "wintestkit.yaml"), "app:\n  path: other.exe\n");
    reload.fileChanged(uri("wintestkit.yaml"));
    reload.fileChanged(uri("wintestkit.yaml"));
    await settle();
    expect(servers.restartIfStarted).toHaveBeenCalledExactlyOnceWith(project);
    expect(onChanged).toHaveBeenCalledOnce();
  });

  it("looks at every file that changed during the wait, not only the last", async () => {
    await writeFile(path.join(root, "wintestkit.yaml"), "app:\n  path: other.exe\n");
    reload.fileChanged(uri("wintestkit.yaml"));
    reload.fileChanged(uri("pyproject.toml")); // touched, still missing
    await settle();
    expect(servers.restartIfStarted).toHaveBeenCalledOnce();
  });

  it("does nothing for a project removed during the wait", async () => {
    await unlink(path.join(root, "wintestkit.yaml"));
    reload.fileChanged(uri("wintestkit.yaml"));
    list([]);
    await settle();
    expect(servers.restartIfStarted).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();
  });

  it("notices a local file that returns as it was after the project was removed", async () => {
    const local = path.join(root, "wintestkit.local.yaml");
    await writeFile(local, "launch: attach\n");
    reload.fileChanged(uri("wintestkit.local.yaml"));
    await settle();
    list([]);
    await unlink(local);
    list([project]);
    await changes.idle();
    servers.restartIfStarted.mockClear();
    await writeFile(local, "launch: attach\n");
    reload.fileChanged(uri("wintestkit.local.yaml"));
    await settle();
    expect(servers.restartIfStarted).toHaveBeenCalledOnce();
  });

  it("leaves the restart to the settings page while it saves", async () => {
    await writeFile(path.join(root, "wintestkit.yaml"), "app:\n  path: other.exe\n");
    saving.add("demo");
    reload.fileChanged(uri("wintestkit.yaml"));
    await settle();
    expect(servers.restartIfStarted).not.toHaveBeenCalled();
  });

  it("reports a failed restart, but not one that lost its project", async () => {
    servers.restartIfStarted.mockRejectedValueOnce(new Error("no Python"));
    await writeFile(path.join(root, "wintestkit.yaml"), "a: 1\n");
    reload.fileChanged(uri("wintestkit.yaml"));
    await settle();
    expect(onError).toHaveBeenCalledOnce();
    servers.restartIfStarted.mockImplementationOnce(async () => { list([]); throw new Error("The project was removed"); });
    await writeFile(path.join(root, "wintestkit.yaml"), "a: 2\n");
    reload.fileChanged(uri("wintestkit.yaml"));
    await settle();
    expect(onError).toHaveBeenCalledOnce();
  });
});
