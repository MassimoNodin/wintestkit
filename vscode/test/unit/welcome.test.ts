import { beforeEach, describe, expect, it, vi } from "vitest";

const open = vi.hoisted(() => ({
  folders: undefined as { name: string; uri: { fsPath: string } }[] | undefined,
  /** Every file in the open folders, with its text. */
  files: {} as Record<string, string>,
}));
vi.mock("vscode", () => {
  class FileSystemError extends Error {
    code = "FileNotFound";
  }
  const uri = (file: string) => {
    const fsPath = file.replaceAll("\\", "/");
    return { fsPath, toString: () => fsPath };
  };
  return {
    FileSystemError,
    Uri: { file: uri, joinPath: (root: { fsPath: string }, ...parts: string[]) => uri([root.fsPath, ...parts].join("/")) },
    workspace: {
      get workspaceFolders() {
        return open.folders;
      },
      findFiles: async (pattern: string) =>
        Object.keys(open.files)
          .filter((file) => (pattern === "**/*.py" ? file.endsWith(".py") : /(pyproject\.toml|wintestkit\.yaml)$/.test(file)))
          .map(uri),
      asRelativePath: (file: { fsPath: string }) => file.fsPath.replaceAll("\\", "/").replace("C:/work/", ""),
      fs: {
        readFile: async (file: { fsPath: string }) => {
          const text = open.files[file.fsPath.replaceAll("\\", "/")];
          if (text === undefined) throw new FileSystemError(file.fsPath);
          return Buffer.from(text);
        },
      },
    },
  };
});
import { filePart, readWorkspace } from "../../src/settings/welcome";

const folder = (fsPath: string) => ({ name: fsPath.split("/").pop()!, uri: { fsPath } });

describe("what the open folders hold", () => {
  beforeEach(() => {
    open.folders = [folder("C:/work")];
    open.files = {};
  });
  it("tells a project's page, flow and test files apart by name and folder", () => {
    expect(filePart("pages\\orders\\main.py")).toBe("pages");
    expect(filePart("flows/checkout.py")).toBe("flows");
    expect(filePart("tests/test_orders.py")).toBe("tests");
    expect(filePart("pages/test_pages.py")).toBe("tests");
    expect(filePart("orders_test.py")).toBe("tests");
    expect(filePart("pages/__init__.py")).toBeUndefined();
    expect(filePart("tests/conftest.py")).toBeUndefined();
    expect(filePart("pages/readme.md")).toBeUndefined();
  });
  it("lists each project with its folder, its app and the files that are its own", async () => {
    open.files = {
      "C:/work/pyproject.toml": "[project]\nname = 'something else'\n",
      "C:/work/tools/build.py": "",
      "C:/work/orders/wintestkit.yaml": "app:\n  path: C:/Apps/Orders.exe\n",
      "C:/work/orders/pages/main.py": "",
      "C:/work/orders/pages/order.py": "",
      "C:/work/orders/flows/checkout.py": "",
      "C:/work/orders/tests/test_orders.py": "",
      "C:/work/apps/stock/pyproject.toml": "[tool.wintestkit.app]\nprocess = 'Stock.exe'\n",
      "C:/work/apps/stock/tests/test_stock.py": "",
      "C:/work/unfinished/wintestkit.yaml": "{}\n",
    };
    const found = await readWorkspace();
    expect(found.folders).toEqual(["work"]);
    expect(found.projects).toMatchObject([
      { name: "stock", folder: "apps/stock", app: "Stock", appSource: "Stock.exe", pages: 0, flows: 0, tests: 1 },
      { name: "orders", folder: undefined, app: "Orders", pages: 2, flows: 1, tests: 1 },
      { name: "unfinished", folder: undefined, pages: 0, flows: 0, tests: 0 },
    ]);
    expect(found.projects[1].appSource?.replaceAll("\\", "/")).toBe("C:/Apps/Orders.exe");
    expect(found.projects[2].app).toBeUndefined();
  });
  it("leaves the folder out when the project is the open folder, and says when its settings can't be read", async () => {
    open.files = { "C:/work/wintestkit.yaml": "app: [\n", "C:/work/tests/test_a.py": "" };
    expect((await readWorkspace()).projects).toEqual([{ name: "work", folder: undefined, invalid: true, pages: 0, flows: 0, tests: 1 }]);
  });
  it("names the open folders when none has a project, and nothing when no folder is open", async () => {
    open.folders = [folder("C:/work/one"), folder("C:/work/two")];
    expect(await readWorkspace()).toEqual({ folders: ["one", "two"], projects: [] });
    open.folders = undefined;
    expect(await readWorkspace()).toEqual({ folders: [], projects: [] });
  });
});
