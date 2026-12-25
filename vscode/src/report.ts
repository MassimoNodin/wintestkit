import type { Preferences } from "./preferences";
import { randomBytes } from "node:crypto";
import { existsSync } from "node:fs";
import { readFile, stat, writeFile } from "node:fs/promises";
import * as path from "node:path";
import * as vscode from "vscode";
import { buildReportHtml, readResults } from "./reportPage";
import { ReportedTests } from "./reportedTests";
import { RUN_NAME_PREFIX, RunHistory, type RunEntry, type RunProject } from "./runHistory";
import type { Project, ServerManager } from "./server/serverManager";

/** `results.json` next to a report path (which names `index.html`, written or not). */
export function resultsFile(report: string): string {
  return path.join(path.dirname(report), "results.json");
}

/** The report whose results were saved last, wherever its run was started. */
export async function newestReport(
  files: readonly (string | undefined)[],
  modified: (file: string) => Promise<number | undefined> = async (file) =>
    stat(file).then((info) => info.mtimeMs, () => undefined),
): Promise<string | undefined> {
  let newest: { file: string; at: number } | undefined;
  for (const file of new Set(files)) {
    if (!file) continue;
    const at = await modified(resultsFile(file));
    if (at !== undefined && (!newest || at > newest.at)) newest = { file, at };
  }
  return newest?.file;
}

export type ReportTheme = "light" | "dark";

export function isReportTheme(value: unknown): value is ReportTheme {
  return value === "light" || value === "dark";
}

/**
 * Points the report's relative screenshot and replay-frame paths at the folder it was written to, and
 * passes on the theme the user last picked in the report.
 */
export function previewHtml(html: string, baseHref: string, theme?: ReportTheme, testId?: string, cspSource?: string): string {
  // In the editor the page may load images only from its own folder and run only its own scripts,
  // so text from the app under test can never become a request or a script.
  const nonce = cspSource ? randomBytes(16).toString("base64") : undefined;
  const policy = cspSource
    ? `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; ` +
      `img-src ${cspSource} data: blob:; media-src ${cspSource} data: blob:; font-src ${cspSource} data:; ` +
      `style-src ${cspSource} 'unsafe-inline'; script-src 'nonce-${nonce}';">`
    : "";
  const base =
    policy +
    `<base href="${baseHref.replace(/"/g, "&quot;")}">` +
    (theme ? `<meta name="wtk-theme" content="${theme}">` : "") +
    (testId ? `<meta name="wtk-test" content="${encodeURIComponent(testId)}">` : "");
  const page = nonce ? html.replace(/<script(?=[\s>])/gi, `<script nonce="${nonce}"`) : html;
  return /<head[^>]*>/i.test(page)
    ? page.replace(/<head[^>]*>/i, (head) => head + base)
    : base + page;
}

/**
 * The test run announces its report before the file is written, so wait until it exists and has
 * stopped growing. Resolves false if it never appears.
 */
export async function waitForFile(
  file: string,
  timeoutMs = 15000,
  size: (file: string) => Promise<number | undefined> = async (target) =>
    stat(target).then((info) => info.size, () => undefined),
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
): Promise<boolean> {
  const step = 150;
  let previous: number | undefined;
  for (let waited = 0; waited <= timeoutMs; waited += step) {
    const current = await size(file);
    if (current !== undefined && current > 0 && current === previous) return true;
    previous = current;
    await sleep(step);
  }
  return false;
}

interface ReportMessage {
  type?: unknown;
  theme?: unknown;
  file?: unknown;
  line?: unknown;
  path?: unknown;
}

/**
 * Opens a source file the report links to (where a test failed) at a 1-based line, as a tab in
 * the report's own editor group rather than in a new group beside it.
 */
export async function openReportSource(
  file: unknown,
  line: unknown,
  column: vscode.ViewColumn = vscode.ViewColumn.Active,
): Promise<void> {
  if (typeof file !== "string" || !path.isAbsolute(file)) return;
  const row = typeof line === "number" && Number.isInteger(line) && line > 0 ? line - 1 : 0;
  const position = new vscode.Position(row, 0);
  try {
    await vscode.window.showTextDocument(vscode.Uri.file(file), {
      viewColumn: column,
      selection: new vscode.Range(position, position),
      preview: false,
    });
  } catch (error) {
    void vscode.window.showErrorMessage(`Cannot open ${file}: ${error instanceof Error ? error.message : String(error)}`);
  }
}

const PICTURE = /\.(?:png|jpe?g|gif|webp|bmp)$/i;

/**
 * Opens a picture the report links to, such as one a test logged, as a tab in the report's own
 * editor group. Only an image inside the report folder is opened.
 */
export async function openReportArtifact(
  dir: string,
  relative: unknown,
  column: vscode.ViewColumn = vscode.ViewColumn.Active,
): Promise<void> {
  if (typeof relative !== "string" || !PICTURE.test(relative) || path.isAbsolute(relative)) return;
  const root = path.resolve(dir);
  const file = path.resolve(root, relative);
  if (!file.startsWith(root + path.sep)) return;
  if (!existsSync(file)) {
    void vscode.window.showErrorMessage(`Cannot open ${relative}: it is no longer in the report folder.`);
    return;
  }
  try {
    await vscode.commands.executeCommand("vscode.open", vscode.Uri.file(file), { viewColumn: column, preview: false });
  } catch (error) {
    void vscode.window.showErrorMessage(`Cannot open ${relative}: ${error instanceof Error ? error.message : String(error)}`);
  }
}

/** `1 file couldn't be imported`. */
export function unreadableText(files: number): string {
  return `${files} ${files === 1 ? "file" : "files"} couldn't be imported`;
}

/** How an earlier run ended. Only a run in which a test passed gets the tick: one that ran nothing isn't a success. */
export function runOutcome(projects: readonly RunProject[]): { icon: "error" | "pass" | "circle-slash"; text: string } {
  const total = (count: "failed" | "passed" | "skipped" | "unreadable") =>
    projects.reduce((sum, project) => sum + (project[count] ?? 0), 0);
  const failed = total("failed");
  const passed = total("passed");
  const skipped = total("skipped");
  const unreadable = total("unreadable");
  return {
    icon: failed || unreadable ? "error" : passed ? "pass" : "circle-slash",
    text: [
      ...(unreadable ? [(failed || passed ? "" : "Couldn't start: ") + unreadableText(unreadable)] : []),
      ...(failed ? [`${failed} failed`] : []),
      ...(passed ? [`${passed} passed`] : []),
      ...(skipped ? [`${skipped} skipped`] : []),
    ].join(" · ") || "No test ran",
  };
}

export function failureMessage(failed: number): string {
  return `${failed} ${failed === 1 ? "test" : "tests"} failed.`;
}

export interface LastRunSummary {
  passed: number;
  failed: number;
  skipped?: number;
  /** Test files that couldn't be imported, so none of their tests ran. */
  unreadable?: number;
  report?: string;
  at: number;
  /** The run that produced it, so clearing that run's results clears the notice. */
  run?: string;
  /** The user closed the notice in the Test Target; the next run shows it again. */
  dismissed?: boolean;
}

const LAST_RUNS_KEY = "wintestkit.lastRuns";
const REPORT_THEME_KEY = "wintestkit.reportTheme";

export class Reports {
  private readonly last = new Map<string, string>();
  private latest: string | undefined;
  private readonly summaries = new Map<string, LastRunSummary>();
  private readonly listeners = new Set<() => void>();
  private panel?: vscode.WebviewPanel;
  private panelDir?: string;
  private templateText?: string;
  /** The runs started from the Testing view, each with its own report folder. */
  readonly history: RunHistory;
  private readonly tests = new ReportedTests();
  constructor(
    private readonly servers: ServerManager,
    private readonly log: vscode.LogOutputChannel,
    private readonly state?: vscode.Memento,
    private readonly templateFile?: string,
    private readonly waitMs = 15000,
    /** Where this workspace's runs are kept; preferences such as the report theme stay in `state`. */
    historyState: vscode.Memento | undefined = state,
    private readonly preferences?: Preferences,
  ) {
    this.history = new RunHistory(historyState);
    this.history.onDidChange((removed) => {
      if (removed) this.forget(removed);
      this.listeners.forEach((listener) => listener());
    });
    // The Testing view starts empty in a new window, so the last-run notice does too. Older
    // versions saved these summaries; drop what they left behind.
    if (state?.get(LAST_RUNS_KEY) !== undefined) void state.update(LAST_RUNS_KEY, undefined);
  }

  onDidChange(listener: () => void): vscode.Disposable {
    this.listeners.add(listener);
    return { dispose: () => this.listeners.delete(listener) };
  }
  lastRun(project: Project | undefined): LastRunSummary | undefined {
    return project && this.summaries.get(project.root.toString());
  }
  /** The Testing view's results were cleared, so the notice about them goes too. */
  clearLastRuns(projects: readonly Project[]): void {
    let removed = false;
    for (const project of projects)
      removed = this.summaries.delete(project.root.toString()) || removed;
    if (!removed) return;
    this.listeners.forEach((listener) => listener());
  }
  /** The results of one run were cleared; its notice goes unless a newer run replaced it. */
  clearRun(name: string): void {
    let removed = false;
    for (const [root, summary] of this.summaries)
      if (summary.run === name) removed = this.summaries.delete(root) || removed;
    if (removed) this.listeners.forEach((listener) => listener());
  }
  dismissLastRun(project: Project | undefined): void {
    const key = project?.root.toString();
    const summary = key && this.summaries.get(key);
    if (!key || !summary || summary.dismissed) return;
    this.summaries.set(key, { ...summary, dismissed: true });
    this.listeners.forEach((listener) => listener());
  }
  record(
    project: Project,
    file: string | undefined,
    failed: number,
    passed = 0,
    run?: string,
    unreadable = 0,
    skipped = 0,
  ): void {
    const key = project.root.toString();
    const summary = { passed, failed, ...(skipped ? { skipped } : {}), ...(unreadable ? { unreadable } : {}), report: file, at: Date.now(), run };
    this.summaries.set(key, summary);
    this.listeners.forEach((listener) => listener());
    if (file) {
      this.last.set(key, file);
      this.latest = file;
    } else this.last.delete(key);
    if (failed > 0) void this.onFailure(failed, file);
  }
  /** Opens the report straight away; the toast is only the fallback when that is off or fails. */
  private async onFailure(failed: number, file: string | undefined): Promise<void> {
    if (file) {
      try {
        if ((this.preferences?.get("reports.openOnFailure") ?? true)) {
          await this.preview(file);
          return;
        }
      } catch (error) {
        this.log?.warn?.(`Cannot preview the report: ${String(error)}`);
      }
    }
    await this.notify(failed, file);
  }
  /** The report page drawn from the saved results; an older run's `index.html` is the fallback. */
  private async pageFor(file: string): Promise<string> {
    const dir = path.dirname(file);
    try {
      this.templateText ??= await readFile(this.templateFile ?? "", "utf8");
      return await buildReportHtml(dir, this.templateText);
    } catch (error) {
      if (existsSync(file)) return readFile(file, "utf8");
      throw error;
    }
  }
  /**
   * Shows the report in the main editor area, leaving the side bar as it is, reusing one panel.
   * It is drawn straight from `results.json`, so no HTML file has to exist.
   */
  async preview(file: string, testId?: string): Promise<void> {
    const dir = path.dirname(file);
    const legacyOnly = !existsSync(resultsFile(file)) && existsSync(file);
    if (!legacyOnly && !(await waitForFile(resultsFile(file), this.waitMs)))
      throw new Error(`the report was not written: ${resultsFile(file)}`);
    const html = await this.pageFor(file);
    if (!existsSync(resultsFile(file)) && !existsSync(file))
      throw new Error(`the report was deleted: ${file}`);
    if (this.panel && this.panelDir !== dir) this.panel.dispose();
    if (!this.panel) {
      const panel = vscode.window.createWebviewPanel(
        "wintestkit.report",
        "WinTestKit Report",
        { viewColumn: vscode.ViewColumn.Active, preserveFocus: false },
        {
          enableScripts: true,
          retainContextWhenHidden: true,
          localResourceRoots: [vscode.Uri.file(dir)],
        },
      );
      panel.webview.onDidReceiveMessage((message: ReportMessage) => {
        if (message?.type === "wtk-theme" && isReportTheme(message.theme))
          void this.state?.update(REPORT_THEME_KEY, message.theme);
        else if (message?.type === "wtk-open")
          void openReportSource(message.file, message.line, panel.viewColumn ?? vscode.ViewColumn.Active);
        else if (message?.type === "wtk-open-artifact" && this.panel === panel && this.panelDir)
          void openReportArtifact(this.panelDir, message.path, panel.viewColumn ?? vscode.ViewColumn.Active);
        else if (message?.type === "wtk-export")
          void this.exportHtml().catch((error) =>
            vscode.window.showErrorMessage(`Cannot export the report: ${String(error)}`),
          );
      });
      panel.onDidDispose(() => {
        if (this.panel === panel) {
          this.panel = undefined;
          this.panelDir = undefined;
        }
      });
      this.panel = panel;
      this.panelDir = dir;
    } else this.panel.reveal(vscode.ViewColumn.Active, false);
    const base = this.panel.webview.asWebviewUri(vscode.Uri.file(dir)).toString();
    const theme = this.state?.get<unknown>(REPORT_THEME_KEY);
    this.panel.webview.html = previewHtml(
      html,
      base.endsWith("/") ? base : base + "/",
      isReportTheme(theme) ? theme : undefined,
      testId,
      this.panel.webview.cspSource,
    );
  }

  /** Opens the report of one Testing-view run, named by the button that was clicked on its test row. */
  async openRun(name: string | undefined, projectKey?: string, testId?: string): Promise<void> {
    const entry = this.history.get(name);
    const keys = entry ? Object.keys(entry.projects) : [];
    if (entry && !projectKey && keys.length > 1) {
      const choice = await vscode.window.showQuickPick(
        keys.map((key) => ({ label: entry.projects[key].label, key })),
        { title: "This run covered several projects. Open the report of" },
      );
      if (!choice) return;
      projectKey = choice.key;
    }
    const dir = projectKey ? entry?.projects[projectKey]?.dir : this.history.dirFor(name);
    if (!dir || !existsSync(path.join(dir, "results.json"))) {
      await vscode.window.showInformationMessage(
        name?.startsWith(RUN_NAME_PREFIX)
          ? "The report for that run is no longer available. It may have been cleared or removed by the report retention limit."
          : "No WinTestKit report is stored for this run. Choose a WinTestKit run in Test Results.",
      );
      return;
    }
    await this.preview(path.join(dir, "index.html"), testId);
  }

  async openTest(project: Project | undefined, testId: string | undefined): Promise<void> {
    if (project && testId) {
      for (const run of this.history.list()) {
        const dir = run.projects[project.root.toString()]?.dir;
        if (!dir) continue;
        const matching = new Set((await this.tests.ids(dir)).filter((id) =>
          id === testId || id.startsWith(testId + "::") || id.startsWith(testId + "[")));
        if (!matching.size) continue;
        const selected = matching.has(testId) ? testId : (await this.failedAmong(dir, matching)) ?? [...matching][0];
        await this.preview(path.join(dir, "index.html"), selected);
        return;
      }
    }
    await vscode.window.showInformationMessage("No stored WinTestKit report contains this test. Run it with a report-enabled profile first.");
  }

  /** The first of these tests that failed in a run. */
  private async failedAmong(dir: string, ids: ReadonlySet<string>): Promise<string | undefined> {
    const results = await readResults(dir).catch(() => undefined);
    const tests = Array.isArray(results?.tests) ? results.tests : [];
    return tests.find((test) => ids.has(test?.id) && (test.outcome === "failed" || test.outcome === "error"))?.id;
  }

  /** Every test of the project a stored report covers, with its class and file. */
  async reportedTests(project: Project): Promise<ReadonlySet<string>> {
    const key = project.root.toString();
    return this.tests.names(key, this.history.list().flatMap((run) => run.projects[key]?.dir ?? []));
  }

  private forget(removed: RunEntry): void {
    for (const { dir } of Object.values(removed.projects)) this.tests.forget(dir);
    const directories = new Set(Object.values(removed.projects).map((project) => path.resolve(project.dir)));
    const contains = (file: string | undefined) => !!file && directories.has(path.resolve(path.dirname(file)));
    for (const [root, summary] of this.summaries)
      if (contains(summary.report)) this.summaries.delete(root);
    for (const [root, file] of this.last)
      if (contains(file)) this.last.delete(root);
    if (contains(this.latest)) this.latest = undefined;
    if (this.panelDir && directories.has(path.resolve(this.panelDir))) {
      this.panel?.dispose();
      this.panel = undefined;
      this.panelDir = undefined;
    }
  }

  /** Lets the user pick any earlier Testing-view run whose report is still stored. */
  async openPrevious(): Promise<void> {
    const runs = this.history.list();
    if (!runs.length) {
      await vscode.window.showInformationMessage(
        "No earlier WinTestKit run reports are stored yet.",
      );
      return;
    }
    const picks = runs.map((run) => {
      const projects = Object.values(run.projects);
      const { icon, text } = runOutcome(projects);
      return {
        label: `$(${icon}) ${new Date(run.at).toLocaleString()}`,
        description: text,
        detail: projects.map((p) => p.label).join(", "),
        run,
      };
    });
    const picked = await vscode.window.showQuickPick(picks, {
      title: "Open the report of an earlier run",
    });
    if (picked) await this.openRun(picked.run.name);
  }

  /** Saves the report as one self-contained HTML file, by default into its own report folder. */
  async exportHtml(project?: Project): Promise<void> {
    const file = this.panelDir
      ? path.join(this.panelDir, "index.html")
      : await this.locate(project);
    if (!file) {
      await vscode.window.showInformationMessage(
        "No WinTestKit report found. Run the tests first.",
      );
      return;
    }
    const dir = path.dirname(file);
    this.templateText ??= await readFile(this.templateFile ?? "", "utf8");
    const html = await buildReportHtml(dir, this.templateText);
    const target = await vscode.window.showSaveDialog({
      defaultUri: vscode.Uri.file(file),
      filters: { "HTML report": ["html"] },
      title: "Export the WinTestKit report as HTML",
    });
    if (!target) return;
    await writeFile(target.fsPath, html, "utf8");
    const openIt = "Open in Browser";
    const where =
      path.dirname(target.fsPath) === dir
        ? ""
        : ` Screenshots and replay frames load from ${path.join(dir, "artifacts")}, so keep that folder with it.`;
    const choice = await vscode.window.showInformationMessage(
      `Exported ${path.basename(target.fsPath)}.${where}`,
      openIt,
    );
    if (choice === openIt) await vscode.env.openExternal(target);
  }

  /**
   * The newest report of a project: from this window, from a stored run of an earlier one, or from a
   * run in a terminal, which writes to the report folder itself.
   */
  private async locate(project: Project | undefined): Promise<string | undefined> {
    const key = project?.root.toString();
    const stored = this.history.list().flatMap((run) =>
      (key ? [run.projects[key]] : Object.values(run.projects))
        .flatMap((entry) => (entry ? [path.join(entry.dir, "index.html")] : [])));
    if (!project || !key) return newestReport([this.latest, ...stored]);
    let terminal: string | undefined;
    try {
      const { reportDir } = (await this.servers.get(project)).initialized.config;
      if (reportDir) terminal = path.resolve(project.root.fsPath, reportDir, "index.html");
    } catch (error) {
      this.log.warn(`Cannot read the report directory: ${String(error)}`);
    }
    return newestReport([this.lastRun(project)?.report, this.last.get(key), ...stored, terminal]);
  }

  async open(project: Project | undefined): Promise<void> {
    const file = await this.locate(project);
    if (!file) {
      await vscode.window.showInformationMessage(
        "No WinTestKit report found. Run the tests first.",
      );
      return;
    }
    await this.preview(file);
  }

  private async notify(
    failed: number,
    file: string | undefined,
  ): Promise<void> {
    const openReport = "Open Report";
    const showResults = "Show Test Results";
    const choice = await vscode.window.showErrorMessage(
      failureMessage(failed),
      ...(file ? [openReport] : []),
      showResults,
    );
    if (choice === openReport && file) await this.preview(file);
    else if (choice === showResults)
      await vscode.commands.executeCommand("testing.showMostRecentOutput");
  }
}
