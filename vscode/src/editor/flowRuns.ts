import * as vscode from "vscode";
import { plainFailure } from "../plainFailure";
import type { Projects } from "../projects";
import { registerWhenOn } from "../enablement";
import { normalizedPath } from "../projects";
import type { DiscoveryStore } from "../discovery/store";
import type { FlowFailure, FlowRunResult } from "../protocol/generated";
import type { FlowStatus } from "./lensModel";
import { RpcError } from "../server/jsonrpc";
import type { Project, ServerManager } from "../server/serverManager";
import { friendlyApp } from "../appName";
import { recoverStoppedApp } from "./appRecovery";
import {
  ACTION_LABELS,
  argumentProblem,
  failureActions,
  failureMessage,
  resolveFailure,
  type FailureAction,
} from "./flowFailure";
import { readConfiguration } from "../settings/files";
import { effectiveRunMode } from "../testing/runMode";
import { saveExecutionSources } from "../testing/saveSources";

export interface FlowTarget {
  file: string;
  name: string;
  arguments?: Record<string, string | number | boolean>;
}

/** What to type for a parameter, by its type in Python. */
const ARGUMENT_WORDS: Record<string, string> = { str: "text", int: "a whole number", float: "a number" };

// A flow can run for minutes, far longer than the default request timeout.
const FLOW_TIMEOUT_MS = 10 * 60 * 1000;

export function flowKey(target: FlowTarget): string {
  return normalizedPath(target.file) + "::" + target.name;
}

/** What the Pages & Flows context menu passes: its `data-vscode-context`, which names the flow `flowName`. */
export interface FlowMenuTarget {
  file: string;
  flowName: string;
}

/** The flow to run from a lens, a sidebar button or the context menu; only the keys `flow.run` accepts. */
export function flowTarget(input?: FlowTarget | FlowMenuTarget): FlowTarget | undefined {
  if (!input || typeof input.file !== "string") return undefined;
  const name = "name" in input ? input.name : input.flowName;
  if (typeof name !== "string" || !name) return undefined;
  const target: FlowTarget = { file: input.file, name };
  if ("arguments" in input && input.arguments) target.arguments = input.arguments;
  return target;
}

/** Opens ``file`` with the cursor on a 1-based ``line``. */
export async function openAt(file: string, line: number): Promise<void> {
  const position = new vscode.Position(Math.max(0, line - 1), 0);
  await vscode.window.showTextDocument(vscode.Uri.file(file), { selection: new vscode.Range(position, position) });
}

export class FlowRuns implements vscode.Disposable {
  readonly states = new Map<string, FlowStatus>();
  private readonly prompting = new Set<string>();
  private readonly changed = new vscode.EventEmitter<void>();
  readonly onDidChange = this.changed.event;
  private readonly subscriptions: vscode.Disposable[];
  constructor(
    private readonly projects: Projects,
    private readonly discovery: DiscoveryStore,
    private readonly servers: ServerManager,
    private readonly log: vscode.LogOutputChannel,
    private readonly afterPassed?: (file: string, name: string) => Promise<void>,
  ) {
    this.subscriptions = [
      registerWhenOn(projects, "wintestkit.runFlow", (target?: FlowTarget | FlowMenuTarget) =>
        this.run(target),
      ),
      // Editing a flow makes its last result stale; a running flow keeps its spinner.
      discovery.onDidChange((project) => {
        const root = normalizedPath(project.root.fsPath);
        let cleared = false;
        for (const [key, status] of this.states) {
          if (status.status !== "running" && key.startsWith(root)) {
            this.states.delete(key);
            cleared = true;
          }
        }
        if (cleared) this.changed.fire();
      }),
    ];
  }
  private async run(input?: FlowTarget | FlowMenuTarget): Promise<void> {
    const target = flowTarget(input);
    if (!target) return;
    const project = this.projects.projectFor(vscode.Uri.file(target.file));
    if (!project) return;
    const key = flowKey(target);
    if (this.states.get(key)?.status === "running" || this.prompting.has(key)) {
      void vscode.window.showInformationMessage(
        `${target.name} is already running.`,
      );
      return;
    }
    const flow = this.discovery.get(project)?.flows?.find((item) => item.name === target.name && normalizedPath(item.file) === normalizedPath(target.file));
    // A second click while the parameter prompts are open must not start a second run.
    this.prompting.add(key);
    let arguments_: Record<string, string | number | boolean> | undefined;
    try {
      arguments_ = target.arguments ?? await this.promptArguments(target.name, flow?.parameters ?? [], flow?.summary);
    } finally {
      this.prompting.delete(key);
    }
    if (arguments_ === undefined) return;
    const before = this.states.get(key);
    const pending: FlowStatus = { status: "running" };
    this.set(key, pending);
    try {
      if (!(await saveExecutionSources(this.projects, project))) {
        // Nothing ran, so the last result stands.
        if (before) this.states.set(key, before);
        else this.states.delete(key);
        this.changed.fire();
        return;
      }
      const connection = await this.servers.get(project);
      let result: FlowRunResult;
      try {
        result = await connection.client.request<FlowRunResult>(
          "flow.run",
          Object.keys(arguments_).length ? { ...target, arguments: arguments_ } : target,
          FLOW_TIMEOUT_MS,
        );
      } catch (error) {
        if (!(error instanceof RpcError) || error.code !== -32002) throw error;
        // The flow isn't running while the question about the app waits, which can be for long.
        this.states.delete(key);
        this.changed.fire();
        if (!(await recoverStoppedApp(project, this.servers))) return;
        // It can have been started again meanwhile.
        if (this.states.get(key)?.status === "running") return;
        this.set(key, pending);
        result = await connection.client.request<FlowRunResult>(
          "flow.run",
          Object.keys(arguments_).length ? { ...target, arguments: arguments_ } : target,
          FLOW_TIMEOUT_MS,
        );
      }
      // The server names files relative to the project; the lens and the line mark need real paths.
      const failure = result.failure && resolveFailure(result.failure, project.root.fsPath);
      if (this.states.get(key) === pending)
        this.set(key, failure ? { ...result, failure } : result);
      if (result.status === "passed") {
        await this.afterPassed?.(target.file, target.name);
        vscode.window.setStatusBarMessage(
          `$(pass-filled) Flow ${target.name} passed in ${Math.round(result.durationMs)} ms`,
          5000,
        );
      } else {
        this.log.info(`Flow ${target.name} failed: ${result.message ?? ""}`);
        if (failure) await this.reportFailure(target.name, failure, project);
        else await this.reportUnknownFailure(target.name);
      }
    } catch (error) {
      this.states.delete(key);
      this.changed.fire();
      await plainFailure(`Couldn't run flow ${target.name}. Try again.`, error, this.log);
    }
  }
  /** The notice for a failure the server explained: where it stopped, why, and what to do. */
  private async reportFailure(flow: string, failure: FlowFailure, project: Project): Promise<void> {
    const config = await readConfiguration(project.root);
    const app = friendlyApp(config);
    const actions = failureActions(failure, effectiveRunMode(project.root, config.launch) !== "attach");
    const label = (action: FailureAction) => (action === "start" ? `Start ${app}` : ACTION_LABELS[action]);
    const choice = await vscode.window.showErrorMessage(
      failureMessage(flow, failure),
      ...actions.map(label),
    );
    const action = actions.find((candidate) => label(candidate) === choice);
    if (action === "details") this.log.show();
    else if (action === "diagnostics") await vscode.commands.executeCommand("wintestkit.saveDiagnostics");
    else if (action === "start")
      await vscode.commands.executeCommand("wintestkit.launchAppStrict", { resourceUri: project.root });
    else if (action === "definition" && failure.page)
      await openAt(failure.page.file, failure.page.line);
    else if (action === "line" && failure.file && failure.line) await openAt(failure.file, failure.line);
  }
  /** A server that does not say why the flow stopped gets the generic notice. */
  private async reportUnknownFailure(flow: string): Promise<void> {
    const choice = await vscode.window.showErrorMessage(
      `Flow ${flow} stopped: something went wrong. Check the details and try again.`,
      "Details",
      "Save diagnostics",
    );
    if (choice === "Details") this.log.show();
    if (choice === "Save diagnostics") await vscode.commands.executeCommand("wintestkit.saveDiagnostics");
  }
  private async promptArguments(flow: string, parameters: NonNullable<import("../protocol/generated").FlowEntry["parameters"]>, summary?: string): Promise<Record<string, string | number | boolean> | undefined> {
    const values: Record<string, string | number | boolean> = {};
    const about = summary ? summary.replace(/[.\s]*$/, ". ") : "";
    for (const [index, parameter] of parameters.entries()) {
      const title = `${flow}${parameters.length > 1 ? ` (${index + 1} of ${parameters.length})` : ""}: ${parameter.name}`;
      if (parameter.type === "bool") {
        const options = parameter.required ? ["true", "false"] : [String(parameter.default), "true", "false"];
        const answer = await vscode.window.showQuickPick([...new Set(options)], { title, placeHolder: `${about}Choose true or false` });
        if (answer === undefined) return undefined;
        values[parameter.name] = answer === "true";
        continue;
      }
      const answer = await vscode.window.showInputBox({
        title,
        prompt: `${about}Enter ${ARGUMENT_WORDS[parameter.type] ?? parameter.type} (${parameter.required ? "required" : "optional"}).`,
        value: parameter.default === undefined ? "" : String(parameter.default),
        ignoreFocusOut: true,
        validateInput: (text) => argumentProblem(parameter.type, parameter.required, text),
      });
      if (answer === undefined) return undefined;
      if (answer === "" && !parameter.required) continue;
      if (parameter.type === "str") values[parameter.name] = answer;
      else if (parameter.type === "int" && /^-?\d+$/.test(answer)) values[parameter.name] = Number(answer);
      else if (parameter.type === "float" && answer.trim() && Number.isFinite(Number(answer))) values[parameter.name] = Number(answer);
      else return undefined; // the box already refused it; the run never starts with a bad value
    }
    return values;
  }
  private set(key: string, status: FlowStatus): void {
    this.states.set(key, status);
    this.changed.fire();
  }
  dispose(): void {
    this.subscriptions.forEach((subscription) => subscription.dispose());
    this.changed.dispose();
  }
}
