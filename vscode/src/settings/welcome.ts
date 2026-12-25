import * as path from "node:path";
import * as vscode from "vscode";
import { friendlyApp } from "../appName";
import { findProjects, LEFT_OUT, pickProject } from "../projects";
import { readConfiguration } from "./files";

/** A WinTestKit project in the open folders, as far as its files tell without a server. */
export interface FoundProject {
  name: string;
  /** Where it is, unless its name already says so. */
  folder?: string;
  /** The name of the app it tests, once one is chosen. */
  app?: string;
  /** What the app's icon is looked up by: its file, or the name of its process. */
  appSource?: string;
  /** Its settings can't be read as they are. */
  invalid?: boolean;
  pages: number;
  flows: number;
  tests: number;
}

/** What is open in this window, for the sidebar before WinTestKit is enabled. */
export interface FoundWorkspace {
  /** The names of the open folders. */
  folders: string[];
  projects: FoundProject[];
}

/** Which part of a project a Python file is, from its name and folder; undefined for anything else. */
export function filePart(relative: string): "pages" | "flows" | "tests" | undefined {
  const folders = relative.split(/[\\/]/);
  const name = folders.pop() ?? "";
  if (/^test_.*\.py$|_test\.py$/.test(name)) return "tests";
  if (!name.endsWith(".py") || name === "__init__.py") return undefined;
  if (folders.includes("pages")) return "pages";
  return folders.includes("flows") ? "flows" : undefined;
}

/** Reads the open folders' files only: it starts no server, runs no Python and changes nothing. */
export async function readWorkspace(): Promise<FoundWorkspace> {
  const folders = vscode.workspace.workspaceFolders ?? [];
  const names = folders.map((folder) => folder.name);
  if (!folders.length) return { folders: names, projects: [] };
  const found = await findProjects();
  if (!found.length) return { folders: names, projects: [] };
  const roots = found.map((project) => project.root.fsPath);
  const counts = new Map(roots.map((root) => [root, { pages: 0, flows: 0, tests: 0 }]));
  for (const file of await vscode.workspace.findFiles("**/*.py", LEFT_OUT)) {
    const root = pickProject(roots, file.fsPath);
    const part = root === undefined ? undefined : filePart(path.relative(root, file.fsPath));
    if (part) counts.get(root!)![part]++;
  }
  const projects = await Promise.all(
    found.map(async ({ name, root }): Promise<FoundProject> => {
      const folder = vscode.workspace.asRelativePath(root);
      const project = {
        name,
        folder: folder === name || folders.some(({ uri }) => uri.fsPath === root.fsPath) ? undefined : folder,
        ...counts.get(root.fsPath)!,
      };
      try {
        const config = await readConfiguration(root);
        const text = (key: string) => (typeof config[key] === "string" ? (config[key] as string).trim() : "");
        const file = text("app.path");
        const appSource = file ? path.resolve(root.fsPath, file) : text("app.process");
        return appSource ? { ...project, app: friendlyApp(config), appSource } : project;
      } catch {
        return { ...project, invalid: true };
      }
    }),
  );
  return { folders: names, projects };
}
