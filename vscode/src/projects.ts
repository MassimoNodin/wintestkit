import * as path from "node:path";
import * as vscode from "vscode";
import type { Enablement } from "./enablement";
import { normalizedPath } from "./paths";
import type { Project } from "./server/serverManager";

export { normalizedPath };

export function pickProject(
  roots: string[],
  file: string,
  insensitive = process.platform === "win32",
): string | undefined {
  const target = normalizedPath(file, insensitive);
  return roots
    .filter((root) => {
      const prefix = normalizedPath(root, insensitive);
      return target === prefix || target.startsWith(prefix + "/");
    })
    .sort(
      (first, second) =>
        normalizedPath(second).length - normalizedPath(first).length,
    )[0];
}

/** The workspace-state key of the project the user chose to stay on. */
const PINNED_KEY = "wintestkit.pinnedProject";

/**
 * The project the sidebar, Spy and the status bar work with: the one the user chose, else the one the
 * open file belongs to, else the first.
 */
export function currentProject(
  projects: Pick<Projects, "all" | "projectFor"> & { readonly pinned?: Project },
): Project | undefined {
  if (projects.pinned) return projects.pinned;
  const active = vscode.window.activeTextEditor?.document.uri;
  return (active && projects.projectFor(active)) || projects.all[0];
}

/** The folders no project is looked for in: hidden ones, and other people's code. */
export const LEFT_OUT = "**/{.*,node_modules,venv,site-packages}/**";

/** The projects in the open folders, by path: every folder with a wintestkit.yaml, or with WinTestKit's settings in its pyproject.toml. */
export async function findProjects(log?: Pick<vscode.LogOutputChannel, "debug">): Promise<Project[]> {
  const files = await vscode.workspace.findFiles("**/{pyproject.toml,wintestkit.yaml}", LEFT_OUT);
  const projects: Project[] = [];
  for (const file of files) {
    if (
      vscode.workspace
        .asRelativePath(file, false)
        .split(/[\\/]/)
        .slice(0, -1)
        .some((segment) => segment.startsWith("."))
    )
      continue;
    try {
      const source = Buffer.from(await vscode.workspace.fs.readFile(file)).toString("utf8");
      if (
        path.basename(file.fsPath) === "wintestkit.yaml" ||
        /^\s*\[tool\.wintestkit(?:\.app)?\]\s*(?:#.*)?$/m.test(source)
      ) {
        const root = vscode.Uri.file(path.dirname(file.fsPath));
        if (!projects.some((project) => normalizedPath(project.root.fsPath) === normalizedPath(root.fsPath)))
          projects.push({ root, name: path.basename(root.fsPath) });
      }
    } catch (error) {
      log?.debug(`Cannot read project ${file.fsPath}: ${String(error)}`);
    }
  }
  return projects.sort((first, second) => first.root.fsPath.localeCompare(second.root.fsPath));
}

export class Projects implements vscode.Disposable {
  private projects: Project[] = [];
  private pinnedRoot?: string;
  private revision = 0;
  private loadedProjects = false;
  private disposed = false;
  private readonly changed = new vscode.EventEmitter<readonly Project[]>();
  readonly onDidChange = this.changed.event;
  private readonly subscriptions: vscode.Disposable[];
  constructor(
    private readonly log: vscode.LogOutputChannel,
    private readonly enablement?: Enablement,
    private readonly memento?: Pick<vscode.Memento, "get" | "update">,
  ) {
    this.pinnedRoot = memento?.get<string>(PINNED_KEY);
    const watcher = vscode.workspace.createFileSystemWatcher(
      "**/{pyproject.toml,wintestkit.yaml,wintestkit.local.yaml,wintestkit.local.toml}",
    );
    const refresh = () => {
      void this.refresh();
    };
    this.subscriptions = [
      watcher,
      watcher.onDidCreate(refresh),
      watcher.onDidChange(refresh),
      watcher.onDidDelete(refresh),
      vscode.workspace.onDidChangeWorkspaceFolders(refresh),
      ...(enablement ? [enablement.onDidChange(refresh)] : []),
    ];
  }
  /**
   * Whether the list is current. It starts empty and is filled in a moment later, and is stale
   * again while a refresh runs, so "no project" means nothing until this is true.
   */
  get loaded(): boolean {
    return this.loadedProjects;
  }
  /** No projects at all until WinTestKit is enabled for the workspace, so nothing else starts. */
  get all(): readonly Project[] {
    return this.off ? [] : this.projects;
  }
  /** WinTestKit isn't enabled for the workspace. */
  get off(): boolean {
    return !!this.enablement && !this.enablement.enabled;
  }
  /** The project the user chose to stay on, while it is in the workspace; undefined follows the open file. */
  get pinned(): Project | undefined {
    return this.pinnedRoot === undefined
      ? undefined
      : this.all.find((project) => normalizedPath(project.root.fsPath) === this.pinnedRoot);
  }
  /** Stays on ``project`` whichever file is open, or follows the open file again when it is undefined. */
  async pin(project: Project | undefined): Promise<void> {
    this.pinnedRoot = project && normalizedPath(project.root.fsPath);
    this.changed.fire(this.all);
    await this.memento?.update(PINNED_KEY, this.pinnedRoot);
  }
  projectFor(uri: vscode.Uri): Project | undefined {
    const root = pickProject(
      this.projects.map((project) => project.root.fsPath),
      uri.fsPath,
    );
    return this.all.find((project) => project.root.fsPath === root);
  }
  async refresh(): Promise<void> {
    const revision = ++this.revision;
    this.loadedProjects = false;
    if (this.enablement && !this.enablement.enabled) {
      await vscode.commands.executeCommand("setContext", "wintestkit.hasProject", false);
      if (revision !== this.revision) return;
      this.loadedProjects = true;
      this.changed.fire(this.all);
      return;
    }
    try {
      const projects = await findProjects(this.log);
      if (this.disposed || revision !== this.revision) return;
      this.projects = projects;
      await vscode.commands.executeCommand(
        "setContext",
        "wintestkit.hasProject",
        projects.length > 0,
      );
      this.loadedProjects = true;
      this.changed.fire(this.projects);
    } catch (error) {
      this.log.error(`Project discovery failed: ${String(error)}`);
      if (revision === this.revision) {
        this.loadedProjects = true;
        this.changed.fire(this.projects);
      }
    }
  }
  dispose(): void {
    this.disposed = true;
    this.revision++;
    this.subscriptions.forEach((subscription) => subscription.dispose());
    this.changed.dispose();
  }
}
