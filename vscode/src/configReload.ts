import type * as vscode from "vscode";
import type { ConfigChanges } from "./configChanges";
import type { Project } from "./server/serverManager";

/** How long config file events are collected before the server is restarted once for all of them. */
export const CONFIG_RELOAD_DELAY_MS = 350;

interface ReloadDependencies {
  projects: { readonly all: readonly Project[]; projectFor(uri: vscode.Uri): Project | undefined };
  servers: { restartIfStarted(project: Project): Promise<unknown> };
  changes: Pick<ConfigChanges, "changed" | "prime" | "forget">;
  /** The settings page is saving this project and restarts its server itself. */
  saving(key: string): boolean;
  enabled(): boolean;
  onChanged(): void;
  onError(error: unknown): void;
}

/**
 * Restarts a project's server when what its config files contain has changed.
 *
 * A branch switch can delete `wintestkit.yaml` and bring it back later. The project leaves the list
 * and returns, so nothing decided before the wait may be acted on after it: a server started for a
 * project that is gone would read no configuration and be reused when the project returns.
 */
export class ConfigReload {
  private readonly pending = new Map<string, { timer: ReturnType<typeof setTimeout>; files: Set<string> }>();
  private known = new Map<string, Project>();
  constructor(private readonly dependencies: ReloadDependencies) {}

  /** Follows the project list: remembers the files of new projects and forgets those of removed ones. */
  projectsChanged(): void {
    const { projects, changes, onError } = this.dependencies;
    const current = new Map(projects.all.map((project) => [project.root.toString(), project]));
    for (const [key, project] of this.known) {
      if (current.has(key)) continue;
      this.cancel(key);
      changes.forget(project.root.fsPath);
    }
    this.known = current;
    for (const project of current.values())
      void changes.prime(project.root.fsPath).catch(onError);
  }

  /** A watcher reported this config file as created, changed or deleted. */
  fileChanged(uri: vscode.Uri): void {
    const project = this.dependencies.projects.projectFor(uri);
    if (!project) return;
    const key = project.root.toString();
    // Every file reported during the wait is looked at: a pull can change several at once.
    const files = this.pending.get(key)?.files ?? new Set<string>();
    files.add(uri.fsPath);
    this.cancel(key);
    this.pending.set(key, {
      files,
      timer: setTimeout(() => {
        this.pending.delete(key);
        void this.reload(key, files).catch((error) => {
          if (this.find(key)) this.dependencies.onError(error);
        });
      }, CONFIG_RELOAD_DELAY_MS),
    });
  }

  private find(key: string): Project | undefined {
    return this.dependencies.projects.all.find((project) => project.root.toString() === key);
  }

  private async reload(key: string, files: ReadonlySet<string>): Promise<void> {
    const { changes, servers, saving, enabled, onChanged } = this.dependencies;
    if (saving(key) || !this.find(key)) return;
    let changed = false;
    for (const file of files) if (await changes.changed(file)) changed = true;
    if (!changed) return;
    onChanged();
    const project = this.find(key);
    if (project && enabled()) await servers.restartIfStarted(project);
  }

  private cancel(key: string): void {
    const pending = this.pending.get(key);
    if (pending) clearTimeout(pending.timer);
    this.pending.delete(key);
  }

  dispose(): void {
    for (const key of [...this.pending.keys()]) this.cancel(key);
  }
}
