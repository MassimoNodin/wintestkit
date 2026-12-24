import * as vscode from "vscode";
import type { Preferences } from "../preferences";
import type { Projects } from "../projects";
import type { Project } from "../server/serverManager";
import type { DiscoveryStore } from "../discovery/store";
import type { StatusBar } from "../statusBar";
import { ageText } from "./age";
import { buildLenses, type ElementAction, type ResultAge } from "./lensModel";
import type { CheckResultsStore } from "./decorations";
import { flowKey, type FlowRuns } from "./flowRuns";

/** Ages are shown in minutes, so once a minute is often enough to keep them right. */
const AGE_REFRESH_MS = 60_000;

/** The arguments of `vscode.open` for a file and a 1-based line. */
function openArguments(target: { file: string; line: number }): unknown[] {
  const position = new vscode.Position(Math.max(0, target.line - 1), 0);
  return [vscode.Uri.file(target.file), { selection: new vscode.Range(position, position) }];
}

export class CodeLenses implements vscode.CodeLensProvider, vscode.Disposable {
  private readonly changed = new vscode.EventEmitter<void>();
  readonly onDidChangeCodeLenses = this.changed.event;
  private readonly subscriptions: vscode.Disposable[];
  private readonly timer: ReturnType<typeof setInterval>;
  /** When each project's app was first seen closed, by project root; absent while it runs or its state is unknown. */
  private readonly closedAt = new Map<string, number>();
  constructor(
    private readonly projects: Projects,
    private readonly discovery: DiscoveryStore,
    private readonly checks: CheckResultsStore,
    private readonly flows: FlowRuns,
    private readonly preferences: Preferences,
    private readonly status?: Pick<StatusBar, "applicationState" | "onDidChangeApplication">,
  ) {
    this.subscriptions = [
      discovery.onDidChange(() => this.refresh()),
      checks.onDidChange(() => this.refresh()),
      flows.onDidChange(() => this.refresh()),
      preferences.onDidChange((key) => {
        if (key === "codeLens.mode") this.refresh();
      }),
      vscode.languages.registerCodeLensProvider(
        { language: "python", scheme: "file" },
        this,
      ),
      ...(status ? [status.onDidChangeApplication((project) => this.applicationChanged(project))] : []),
    ];
    this.timer = setInterval(() => {
      if (checks.hasTimes && preferences.get("codeLens.mode") === "all") this.refresh();
    }, AGE_REFRESH_MS);
  }
  /** Results stay on screen after the app closes; from then on they say so. */
  private applicationChanged(project: Project): void {
    const key = project.root.toString();
    const state = this.status?.applicationState(project);
    if (state && !state.running && !state.error) {
      if (this.closedAt.has(key)) return;
      this.closedAt.set(key, Date.now());
    } else if (!this.closedAt.delete(key)) return;
    if (this.checks.hasTimes) this.refresh();
  }
  private ageOf(project: Project, elementId: string, action: ElementAction): ResultAge | undefined {
    const at = this.checks.resultTime(elementId, action);
    if (at === undefined) return undefined;
    return { text: ageText(at), appClosed: at <= (this.closedAt.get(project.root.toString()) ?? -1) };
  }
  refresh(): void {
    this.changed.fire();
  }
  provideCodeLenses(document: vscode.TextDocument): vscode.CodeLens[] {
    const mode = this.preferences.get("codeLens.mode");
    if (mode === "off") return [];
    const project = this.projects.projectFor(document.uri);
    const result = project && this.discovery.get(project);
    if (!result) return [];
    return buildLenses(
      result,
      document.uri.fsPath,
      this.checks.feedback,
      (file, name) => this.flows.states.get(flowKey({ file, name })),
      mode === "classes",
      (file, qualname) => this.checks.isPageRunning(file, qualname),
      (elementId, action) => this.ageOf(project, elementId, action),
    ).map(
      (spec) =>
        new vscode.CodeLens(new vscode.Range(spec.line, 0, spec.line, 0), {
          title: spec.title,
          command: spec.command,
          arguments: spec.open ? openArguments(spec.open) : spec.args,
          tooltip: spec.tooltip,
        }),
    );
  }
  dispose(): void {
    clearInterval(this.timer);
    this.subscriptions.forEach((subscription) => subscription.dispose());
    this.changed.dispose();
  }
}
