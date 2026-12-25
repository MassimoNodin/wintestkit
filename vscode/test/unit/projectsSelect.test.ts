import { beforeEach, describe, expect, it, vi } from "vitest";

const found = vi.hoisted(() => ({
  files: [] as { fsPath: string }[],
  workspaceRoot: "C:/work/",
  active: undefined as string | undefined,
  findFiles: vi.fn(),
}));
vi.mock("vscode", () => {
  class EventEmitter {
    private listeners = new Set<(value: unknown) => void>();
    event = (listener: (value: unknown) => void) => {
      this.listeners.add(listener);
      return { dispose: () => this.listeners.delete(listener) };
    };
    fire(value: unknown) {
      this.listeners.forEach((listener) => listener(value));
    }
    dispose() {}
  }
  const noop = () => ({ dispose() {} });
  return {
    EventEmitter,
    Uri: { file: (fsPath: string) => ({ fsPath, toString: () => fsPath }) },
    window: {
      get activeTextEditor() {
        return found.active ? { document: { uri: { fsPath: found.active } } } : undefined;
      },
    },
    commands: { executeCommand: async () => undefined },
    workspace: {
      createFileSystemWatcher: () => ({
        dispose() {},
        onDidCreate: noop,
        onDidChange: noop,
        onDidDelete: noop,
      }),
      onDidChangeWorkspaceFolders: noop,
      findFiles: async (...args: unknown[]) => {
        found.findFiles(...args);
        return found.files;
      },
      asRelativePath: (file: { fsPath: string }) =>
        file.fsPath.replaceAll("\\", "/").slice(found.workspaceRoot.length),
      fs: {
        readFile: async () => Buffer.from("[tool.wintestkit]\n"),
      },
    },
  };
});
import { currentProject, Projects } from "../../src/projects";

beforeEach(() => {
  found.active = undefined;
});

describe("staying on one project", () => {
  const make = async (memento?: { get: () => unknown; update: () => Promise<void> }) => {
    found.workspaceRoot = "C:/work/";
    found.files = [
      { fsPath: "C:/work/alpha/wintestkit.yaml" },
      { fsPath: "C:/work/beta/wintestkit.yaml" },
    ];
    const projects = new Projects({
      debug: vi.fn(),
      error: vi.fn(),
    } as never, undefined, memento as never);
    await projects.refresh();
    return projects;
  };
  it("follows the open file, or the first project, until one is chosen", async () => {
    const projects = await make();
    expect(currentProject(projects)?.name).toBe("alpha");
    found.active = "C:/work/beta/pages/main.py";
    expect(currentProject(projects)?.name).toBe("beta");
    const changed = vi.fn();
    projects.onDidChange(changed);
    await projects.pin(projects.all[0]);
    expect(currentProject(projects)?.name).toBe("alpha");
    expect(changed).toHaveBeenCalledOnce();
    await projects.pin(undefined);
    expect(currentProject(projects)?.name).toBe("beta");
  });
  it("remembers the choice for the workspace, and follows the file again when that project is gone", async () => {
    let stored: unknown;
    const memento = { get: () => stored, update: async (...args: unknown[]) => void (stored = args[1]) };
    const first = await make(memento);
    await first.pin(first.all[1]);
    const next = await make(memento);
    expect(next.pinned?.name).toBe("beta");
    found.files.pop();
    await next.refresh();
    expect(next.pinned).toBeUndefined();
    expect(currentProject(next)?.name).toBe("alpha");
  });
  it("is not loaded until the projects have been found, and again while it looks", async () => {
    found.workspaceRoot = "C:/work/";
    found.files = [{ fsPath: "C:/work/alpha/wintestkit.yaml" }];
    const projects = new Projects({ debug: vi.fn(), error: vi.fn() } as never);
    expect(projects.loaded).toBe(false);
    const loadedWhenAnnounced: boolean[] = [];
    projects.onDidChange(() => loadedWhenAnnounced.push(projects.loaded));
    const refreshing = projects.refresh();
    expect(projects.loaded).toBe(false);
    await refreshing;
    expect(projects.loaded).toBe(true);
    expect(loadedWhenAnnounced).toEqual([true]);
    const again = projects.refresh();
    expect(projects.loaded).toBe(false);
    await again;
    expect(projects.loaded).toBe(true);
  });
  it("is loaded once a failed search has been reported", async () => {
    const error = vi.fn();
    const projects = new Projects({ debug: vi.fn(), error } as never);
    const changed = vi.fn();
    projects.onDidChange(changed);
    found.findFiles.mockImplementationOnce(() => {
      throw new Error("boom");
    });
    await projects.refresh();
    expect(error).toHaveBeenCalled();
    expect(projects.loaded).toBe(true);
    expect(changed).toHaveBeenCalled();
  });
  it("has no projects until WinTestKit is enabled for the workspace, then finds them", async () => {
    found.workspaceRoot = "C:/work/";
    found.files = [{ fsPath: "C:/work/alpha/wintestkit.yaml" }];
    const listeners = new Set<() => void>();
    const enablement = {
      enabled: false,
      onDidChange: (listener: () => void) => {
        listeners.add(listener);
        return { dispose: () => listeners.delete(listener) };
      },
    };
    found.findFiles.mockClear();
    const projects = new Projects({ debug: vi.fn(), error: vi.fn() } as never, enablement as never);
    await projects.refresh();
    expect(projects.all).toEqual([]);
    expect(projects.projectFor({ fsPath: "C:/work/alpha/a.py" } as never)).toBeUndefined();
    expect(found.findFiles).not.toHaveBeenCalled();
    enablement.enabled = true;
    await projects.refresh();
    expect(projects.all.map((project) => project.name)).toEqual(["alpha"]);
    enablement.enabled = false;
    await projects.refresh();
    expect(projects.all).toEqual([]);
  });
  it("keeps the choice when the projects are discovered again", async () => {
    const projects = await make();
    await projects.pin(projects.all[1]);
    await projects.refresh();
    expect(currentProject(projects)?.name).toBe("beta");
  });
  it("ignores projects beneath dot-prefixed workspace folders", async () => {
    const projects = await make();
    found.files.push(
      { fsPath: "C:/work/.pytest-trace-focused/test_copy/wintestkit.yaml" },
      { fsPath: "C:/work/pkg/.custom/project/pyproject.toml" },
      { fsPath: "C:\\work\\pkg\\.cache\\copy\\wintestkit.yaml" },
    );
    await projects.refresh();
    expect(projects.all.map((project) => project.name)).toEqual([
      "alpha",
      "beta",
    ]);
    expect(found.findFiles).toHaveBeenLastCalledWith(
      "**/{pyproject.toml,wintestkit.yaml}",
      "**/{.*,node_modules,venv,site-packages}/**",
    );
  });
  it("allows workspaces whose ancestors are dot-prefixed", async () => {
    const projects = await make();
    found.workspaceRoot = "C:/Users/massi/.t3/projects/wintestkit/";
    found.files = [
      {
        fsPath:
          found.workspaceRoot + "examples/calculator-tests/wintestkit.yaml",
      },
      {
        fsPath:
          found.workspaceRoot +
          "python/.pytest-trace-focused/copy/wintestkit.yaml",
      },
    ];
    await projects.refresh();
    expect(projects.all.map((project) => project.name)).toEqual([
      "calculator-tests",
    ]);
  });
});
