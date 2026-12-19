import * as vscode from "vscode";
import type { Preferences } from "../preferences";
import type { Projects } from "../projects";
import type { DiscoveryStore } from "../discovery/store";
import { buildLenses } from "./lensModel";
import type { CheckResultsStore } from "./decorations";
import { flowKey, type FlowRuns } from "./flowRuns";

/** The arguments of `vscode.open` for a file and a 1-based line. */
function openArguments(target: { file: string; line: number }): unknown[] {
  const position = new vscode.Position(Math.max(0, target.line - 1), 0);
  return [vscode.Uri.file(target.file), { selection: new vscode.Range(position, position) }];
}

export class CodeLenses implements vscode.CodeLensProvider, vscode.Disposable {
  private readonly changed = new vscode.EventEmitter<void>();
  readonly onDidChangeCodeLenses = this.changed.event;
  private readonly subscriptions: vscode.Disposable[];
  constructor(
    private readonly projects: Projects,
    private readonly discovery: DiscoveryStore,
    private readonly checks: CheckResultsStore,
    private readonly flows: FlowRuns,
    private readonly preferences: Preferences,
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
    ];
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
    this.subscriptions.forEach((subscription) => subscription.dispose());
    this.changed.dispose();
  }
}
