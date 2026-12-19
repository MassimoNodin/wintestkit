import * as vscode from "vscode";
import { normalizedPath, type Projects } from "../projects";
import type { DiscoveryStore } from "../discovery/store";
import type { ServerManager } from "../server/serverManager";
import { readConfiguration } from "../settings/files";
import { effectiveRunMode } from "../testing/runMode";
import type { AppStatusResult, FlowEntry, PageCheckResult, PageEntry, FlowRunResult } from "../protocol/generated";
import { pageCheckTimeoutMs } from "./checkTimeout";
import { rememberedPageFlows, type Binding } from "./checkAfterFlow";
import { recoverStoppedApp } from "./appRecovery";
import { RpcError, type JsonRpcClient } from "../server/jsonrpc";
import { saveExecutionSources } from "../testing/saveSources";

const CANCELLED = Symbol("cancelled");

/** Whether a failure came from the app having gone, from its error or by asking the server. */
async function appGone(client: JsonRpcClient, error?: unknown): Promise<boolean> {
  if (error instanceof RpcError && error.code === -32002) return true;
  try {
    return !(await client.request<AppStatusResult>("app.status", {})).running;
  } catch {
    return false;
  }
}

export function classifySweepBindings(
  bindings: readonly Binding[],
  pages: readonly PageEntry[],
  flows: readonly FlowEntry[],
): { supported: Binding[]; skipped: PageEntry[] } {
  const supported = bindings.filter((binding) => {
    const pageExists = pages.some(
      (page) =>
        normalizedPath(page.file) === normalizedPath(binding.file) &&
        page.qualname === binding.page,
    );
    const flow = flows.find(
      (item) =>
        normalizedPath(item.file) === normalizedPath(binding.flowFile) &&
        item.name === binding.flowName,
    );
    return (
      pageExists &&
      flow?.runnable === true &&
      !(flow.parameters ?? []).some((parameter) => parameter.required)
    );
  });
  const boundPages = new Set(
    supported.map(
      (binding) => normalizedPath(binding.file) + "::" + binding.page,
    ),
  );
  return {
    supported,
    skipped: pages.filter(
      (page) =>
        !boundPages.has(normalizedPath(page.file) + "::" + page.qualname),
    ),
  };
}

/** Runs explicitly remembered page navigation flows, then checks their page classes. */
export class ProjectSweep implements vscode.Disposable {
  private readonly diagnostics = vscode.languages.createDiagnosticCollection(
    "wintestkit-sweep",
  );
  private readonly registration: vscode.Disposable;
  constructor(
    private readonly projects: Projects,
    private readonly discovery: DiscoveryStore,
    private readonly servers: ServerManager,
    private readonly state: vscode.Memento,
  ) {
    this.registration = vscode.commands.registerCommand(
      "wintestkit.sweepProject",
      () => this.run(),
    );
  }
  private async run(): Promise<void> {
    const editor = vscode.window.activeTextEditor?.document.uri;
    const project = (editor && this.projects.projectFor(editor)) ?? this.projects.all[0];
    if (!project) return;
    const config = await readConfiguration(project.root);
    if (effectiveRunMode(project.root, config.launch) === "attach") {
      await vscode.window.showWarningMessage(
        "Project sweep needs a fresh app for each test. Choose Start a fresh copy for each test under Testing tab runs, then try again.",
      );
      return;
    }
    const approved = await vscode.window.showWarningMessage(
      "Project sweep will run remembered navigation flows. These flows may change application state. Continue?",
      { modal: true }, "Run sweep");
    if (approved !== "Run sweep") return;
    const discovery = this.discovery.get(project);
    if (!discovery) return;
    const pages = discovery.pages;
    const { supported, skipped } = classifySweepBindings(
      rememberedPageFlows(this.state),
      pages,
      discovery.flows ?? [],
    );
    // Flows run the Python files on disk, as a test run or Run Flow does.
    if (!(await saveExecutionSources(this.projects, project))) return;
    const entries: string[] = [];
    const problems: { uri: vscode.Uri; diagnostic: vscode.Diagnostic }[] = [];
    let cancelled = false;
    let appStopped = false;
    let unvisited = 0;
    await vscode.window.withProgress(
      {
        location: vscode.ProgressLocation.Notification,
        title: "WinTestKit project sweep",
        cancellable: true,
      },
      async (progress, token) => {
      let cancel!: () => void;
      const cancellation = new Promise<typeof CANCELLED>((resolve) => {
        cancel = () => resolve(CANCELLED);
      });
      const subscription = token.onCancellationRequested(() => {
        cancelled = true;
        cancel();
      });
      // Cancel stops waiting at once; a flow already running still finishes in the app.
      const untilCancelled = <T>(request: Promise<T>) => Promise.race([request, cancellation]);
      try {
        const connection = await this.servers.get(project);
        // Another page can only fail the same way once the app has gone, so stop and offer to start it.
        const stopIfGone = async (index: number, error?: unknown): Promise<"retry" | "stop" | "continue"> => {
          if (!(await appGone(connection.client, error))) return "continue";
          // A launch that fails shows its own message; the sweep then stops and still writes its report.
          if (await recoverStoppedApp(project, this.servers, token).catch(() => false)) return "retry";
          appStopped = true;
          unvisited = supported.length - index;
          return "stop";
        };
        for (let index = 0; index < supported.length; index++) {
          if (cancelled) break;
          const binding = supported[index];
          if (!binding) break;
          progress.report({
            message: `Navigating to ${binding.page} (${index + 1}/${supported.length})`,
            increment: supported.length ? 100 / supported.length : 0,
          });
          let flow: FlowRunResult | typeof CANCELLED;
          try {
            flow = await untilCancelled(connection.client.request<FlowRunResult>(
              "flow.run",
              {
                file: binding.flowFile,
                name: binding.flowName,
                arguments: {},
              },
              10 * 60 * 1000,
            ));
          } catch (error) {
            const next = await stopIfGone(index, error);
            if (next === "retry") { index--; continue; }
            if (next === "stop") break;
            entries.push(`- ${binding.page}: flow ${binding.flowName} failed: ${String(error)}`);
            continue;
          }
          if (flow === CANCELLED) {
            entries.push(`- ${binding.page}: cancelled while flow ${binding.flowName} was running; it may still finish in the app.`);
            break;
          }
          if (flow.status !== "passed") {
            entries.push(
              `- ${binding.page}: flow ${binding.flowName} failed: ${flow.message ?? "unknown error"}`,
            );
            if ((await stopIfGone(index + 1)) === "stop") break;
            continue;
          }
          if (cancelled) break;
          let result: PageCheckResult | typeof CANCELLED;
          try {
            result = await untilCancelled(connection.client.request<PageCheckResult>(
              "page.check",
              { file: binding.file, page: binding.page },
              pageCheckTimeoutMs(
                pages.find((page) => normalizedPath(page.file) === normalizedPath(binding.file) && page.qualname === binding.page)?.elements.length ?? 0,
              ),
            ));
          } catch (error) {
            const next = await stopIfGone(index, error);
            if (next === "retry") { index--; continue; }
            if (next === "stop") break;
            entries.push(`- ${binding.page}: check failed: ${String(error)}`);
            continue;
          }
          if (result === CANCELLED) break;
          const busy = result.results.filter((item) => item.status === "not_responding");
          const failures = result.results.filter((item) => item.status !== "found" && item.status !== "not_responding");
          entries.push(
            `- ${binding.page}: ${result.results.length - failures.length - busy.length}/${result.results.length} found${failures.length ? `; ${failures.length} not found or errors` : ""}${busy.length ? `; ${busy.length} app not responding` : ""}`,
          );
          for (const failure of failures) {
            const definition = pages
              .find(
                (page) =>
                  normalizedPath(page.file) === normalizedPath(binding.file) &&
                  page.qualname === binding.page,
              )
              ?.elements.find((item) => item.qualname === failure.qualname);
            const detail = [
              failure.message,
              failure.diagnostic?.hint,
              ...(failure.diagnostic?.relocations ?? []).map((item) =>
                item.kind === "element" ? item.path : item.window,
              ),
            ]
              .filter(Boolean)
              .join("\n");
            const line = definition?.range.start.line ?? 0;
            const diagnostic = new vscode.Diagnostic(
              new vscode.Range(line, 0, line, 1),
              detail || "Not found on the current screen",
              vscode.DiagnosticSeverity.Warning,
            );
            diagnostic.source = "WinTestKit sweep";
            problems.push({ uri: vscode.Uri.file(binding.file), diagnostic });
          }
        }
      } finally {
        subscription.dispose();
      }
      },
    );
    this.diagnostics.clear();
    const grouped = new Map<string, vscode.Diagnostic[]>();
    for (const item of problems) grouped.set(item.uri.toString(), [...(grouped.get(item.uri.toString()) ?? []), item.diagnostic]);
    for (const [uri, items] of grouped) this.diagnostics.set(vscode.Uri.parse(uri), items);
    const report = [
      "# WinTestKit project sweep",
      "",
      `Project: ${project.root.fsPath}`,
      `Completed: ${new Date().toISOString()}`,
      `Status: ${cancelled ? "Cancelled" : appStopped ? `Stopped: the app is not running (${unvisited} of ${supported.length} pages not visited)` : "Complete"}`,
      "",
      "## Results",
      ...(entries.length ? entries : ["- No remembered reach flows were run."]),
      "",
      "## Skipped pages",
      ...(skipped.length
        ? skipped.map(
            (page) =>
              `- ${page.qualname} (${vscode.workspace.asRelativePath(page.file)})`,
          )
        : ["- None"]),
      "",
    ].join("\n");
    const uri = vscode.Uri.joinPath(project.root, "wtk-report", "project-sweep.md");
    await vscode.workspace.fs.createDirectory(vscode.Uri.joinPath(project.root, "wtk-report"));
    await vscode.workspace.fs.writeFile(uri, Buffer.from(report, "utf8"));
    await vscode.window.showInformationMessage(
      `Project sweep ${cancelled ? "cancelled" : appStopped ? "stopped because the app is not running" : "complete"}. ${entries.length} flows run; ${skipped.length} pages skipped. Problems and report updated.`,
    );
    await vscode.commands.executeCommand("vscode.open", uri);
  }
  dispose(): void {
    this.registration.dispose();
    this.diagnostics.dispose();
  }
}
