import * as path from "node:path";
import * as vscode from "vscode";
import type { Projects } from "../projects";
import type { DiscoveryStore } from "../discovery/store";
import { formatDiagnostic } from "../editor/diagnostics";
import { getInterpreter } from "../python";
import type { Project, ServerManager } from "../server/serverManager";
import type { TestEntry } from "../protocol/generated";
import { EventMapper, type RunAction, type TestEnd, type UnreadableFile } from "./eventMapper";
import { EventServer } from "./eventServer";
import { readConfiguration } from "../settings/files";
import { pickedRunMode } from "./runMode";
import {
  RUN_CONTEXT_PREFIX,
  runDirectory,
} from "../runHistory";
import { runArguments, runProcess, replaysByDefault, snapshotEnvironment, withSpyPaused } from "./runner";
import { splitRunArgs, type Preferences } from "../preferences";
import { runDebugSession } from "./debug";
import { unreadableText, type Reports } from "../report";
import { disposeRunProfiles } from "./profiles";
import { offerDoctorForRun } from "./environment";
import { appendRelocationAction } from "./failureActions";
import { saveExecutionSources } from "./saveSources";
import { selectTests, withTestTargets, type TestSelection } from "./selection";

interface ItemData {
  project: Project;
  nodeid?: string;
  /** Its cases get results, and it gets none itself. */
  parametrized?: boolean;
}
export function failureMessages(
  end?: TestEnd,
  fallback?: string,
  runName?: string,
): vscode.TestMessage[] {
  const text = end?.message ?? end?.error?.message ?? fallback ?? "Test failed";
  const markdown = new vscode.MarkdownString();
  markdown.appendText(text);
  if (end?.error?.diagnostic) {
    markdown.appendMarkdown("\n\n");
    markdown.appendCodeblock(formatDiagnostic(end.error.diagnostic), "text");
    appendRelocationAction(markdown, end.error.diagnostic);
  }
  for (const screenshot of end?.screenshots ?? []) {
    markdown.appendMarkdown(
      "\n\n[" +
        path.basename(screenshot).replace(/[\[\]]/g, "") +
        "](" +
        vscode.Uri.file(screenshot).toString() +
        ")",
    );
  }
  const message = new vscode.TestMessage(markdown);
  if (end?.location)
    message.location = new vscode.Location(
      vscode.Uri.file(end.location.file),
      new vscode.Position(end.location.line, 0),
    );
  const messages = [message];
  const expected = /^Expected:\s*(.*)$/im.exec(text)?.[1];
  const actual = /^Actual:\s*(.*)$/im.exec(text)?.[1];
  if (expected !== undefined && actual !== undefined) {
    const diff = vscode.TestMessage.diff(
      "Assertion mismatch",
      expected,
      actual,
    );
    diff.location = message.location;
    messages.push(diff);
  }
  if (runName)
    for (const each of messages)
      each.contextValue = RUN_CONTEXT_PREFIX + runName;
  return messages;
}

export class TestController implements vscode.Disposable {
  readonly controller = vscode.tests.createTestController(
    "wintestkit",
    "WinTestKit",
  );
  readonly lastMessages = new Map<string, vscode.TestMessage[]>();
  readonly items = new Map<string, vscode.TestItem>();
  private readonly metadata = new WeakMap<vscode.TestItem, ItemData>();
  private readonly queues = new Map<string, Promise<void>>();
  private readonly active = new Set<vscode.CancellationTokenSource>();
  private readonly activeRunNames = new Set<string>();
  private reportContextVersion = 0;
  /** The test rows VS Code was last told have a report. */
  private reportItems?: readonly string[];
  private readonly subscriptions: vscode.Disposable[];
  private readonly profile: vscode.TestRunProfile;
  private readonly debugProfile: vscode.TestRunProfile;
  private readonly recordingProfile: vscode.TestRunProfile;
  private disposed = false;
  private rebuildPending = false;
  constructor(
    private readonly projects: Projects,
    private readonly discovery: DiscoveryStore,
    private readonly log: vscode.LogOutputChannel,
    private readonly reports: Reports,
    private readonly attachFailures: {
      /** A run is starting, so an earlier attach failure no longer describes the app. */
      cleared(project: Project): void;
      /** A test could not start because attach mode found the app not running. */
      notRunning(project: Project): void;
      /** Variables that tell the run how to start the app. */
      environment(project: Project): Promise<Record<string, string>>;
    } | undefined,
    private readonly servers: ServerManager | undefined,
    private readonly spy: { pauseForTests(project: Project): Promise<() => Promise<void>> } | undefined,
    private readonly preferences: Preferences,
  ) {
    this.profile = this.controller.createRunProfile(
      "Run",
      vscode.TestRunProfileKind.Run,
      (request, token) => this.run(request, token),
      true,
    );
    this.debugProfile = this.controller.createRunProfile(
      "Debug (no report)",
      vscode.TestRunProfileKind.Debug,
      (request, token) => this.run(request, token, true),
      true,
    );
    this.recordingProfile = this.controller.createRunProfile(
      "Run with recording",
      vscode.TestRunProfileKind.Run,
      (request, token) => this.run(request, token, false, true),
      false,
    );
    this.controller.refreshHandler = async () => {
      await projects.refresh();
      for (const project of projects.all) discovery.refresh(project);
    };
    this.subscriptions = [
      discovery.onDidChange(() => this.rebuild()),
      projects.onDidChange(() => this.rebuild()),
      reports.onDidChange(() => { void this.refreshReportContexts(); }),
    ];
    this.rebuild();
  }
  private key(project: Project, nodeid: string): string {
    return project.root.fsPath + "|" + nodeid;
  }
  private rebuild(): void {
    if (this.active.size) {
      this.rebuildPending = true;
      return;
    }
    this.rebuildPending = false;
    const old = new Map(this.items);
    this.items.clear();
    const roots: vscode.TestItem[] = [];
    for (const project of this.projects.all) {
      const data = this.discovery.get(project);
      if (!data) continue;
      const files = new Map<string, vscode.TestItem>();
      const entries = new Map<string, vscode.TestItem>();
      for (const test of data.tests) {
        const nodeid = path
          .relative(project.root.fsPath, test.file)
          .replaceAll("\\", "/");
        if (!files.has(test.file)) {
          const key = this.key(project, nodeid);
          const item =
            old.get(key) ??
            this.controller.createTestItem(
              key,
              nodeid,
              vscode.Uri.file(test.file),
            );
          item.children.replace([]);
          files.set(test.file, item);
          this.items.set(key, item);
          this.metadata.set(item, { project, nodeid });
        }
        const key = this.key(project, test.id);
        const item =
          old.get(key) ??
          this.controller.createTestItem(
            key,
            test.name,
            vscode.Uri.file(test.file),
          );
        item.label = test.name;
        item.range = this.range(test);
        item.children.replace([]);
        entries.set(test.id, item);
        this.items.set(key, item);
        this.metadata.set(item, { project, nodeid: test.id, parametrized: test.parametrized });
      }
      for (const test of data.tests) {
        const parent =
          (test.parent && entries.get(test.parent)) || files.get(test.file);
        const item = entries.get(test.id);
        if (parent && item) parent.children.add(item);
      }
      if (this.projects.all.length > 1) {
        const key = this.key(project, "");
        const root =
          old.get(key) ??
          this.controller.createTestItem(
            key,
            vscode.workspace.asRelativePath(project.root, true),
            project.root,
          );
        root.children.replace([...files.values()]);
        this.metadata.set(root, { project });
        this.items.set(key, root);
        roots.push(root);
      } else roots.push(...files.values());
    }
    this.controller.items.replace(roots);
    void this.refreshReportContexts();
  }
  private async refreshReportContexts(): Promise<void> {
    const version = ++this.reportContextVersion;
    const projects = await Promise.all(this.projects.all.map(async (project) =>
      [project.root.toString(), await this.reports.reportedTests(project)] as const));
    if (this.disposed || version !== this.reportContextVersion) return;
    const available = new Map(projects);
    const reportItems: string[] = [];
    for (const item of this.items.values()) {
      const data = this.metadata.get(item);
      if (data?.nodeid && available.get(data.project.root.toString())?.has(data.nodeid))
        reportItems.push(item.id);
    }
    const told = this.reportItems;
    if (told?.length !== reportItems.length || reportItems.some((id, index) => id !== told[index])) {
      await vscode.commands.executeCommand("setContext", "wintestkit.reportTestIds", reportItems);
      if (this.disposed || version !== this.reportContextVersion) return;
      this.reportItems = reportItems;
    }
    const reported = new Set(reportItems);
    for (const item of this.items.values()) {
      const hasReport = reported.has(item.id);
      const tagId = "wintestkit.reportAvailable";
      if (item.tags.some((tag) => tag.id === tagId) !== hasReport)
        item.tags = hasReport
          ? [...item.tags, new vscode.TestTag(tagId)]
          : item.tags.filter((tag) => tag.id !== tagId);
    }
  }
  prepareClearResults(): () => Promise<void> {
    const projects = [...this.projects.all];
    const roots = projects.map((project) => project.root.toString());
    const names = this.reports.history.all()
      .filter((entry) => !this.activeRunNames.has(entry.name))
      .map((entry) => entry.name);
    return async () => {
      await Promise.all(names.map((name) => this.reports.history.discard(name, roots)));
      this.reports.clearLastRuns(projects);
      const cleared = new Set(names.map((name) => RUN_CONTEXT_PREFIX + name));
      for (const [id, messages] of this.lastMessages)
        if (messages.some((message) => message.contextValue && cleared.has(message.contextValue)))
          this.lastMessages.delete(id);
      await this.refreshReportContexts();
    };
  }
  private range(test: TestEntry): vscode.Range {
    return new vscode.Range(
      test.range.start.line,
      test.range.start.character,
      test.range.end.line,
      test.range.end.character,
    );
  }
  private selected(request: vscode.TestRunRequest): Map<Project, TestSelection> {
    return selectTests(request, this.controller.items, (item) => {
      const data = this.metadata.get(item);
      return data?.nodeid ? data.project : undefined;
    });
  }
  async run(
    request: vscode.TestRunRequest,
    token: vscode.CancellationToken,
    debug = false,
    recording = false,
  ): Promise<void> {
    // Each run gets a unique name so a button on one of its test rows can tell VS Code's history
    // which run it belongs to; debug runs write no report and need none.
    const selected = this.selected(request);
    // Asked before the run exists: creating one clears the results of its tests, which Cancel must keep.
    for (const project of selected.keys())
      if (!(await saveExecutionSources(this.projects, project))) return;
    const name = debug ? undefined : this.reports.history.newName();
    const run = this.controller.createTestRun(request, name);
    if (name) this.activeRunNames.add(name);
    if (name)
      run.onDidDispose(() => {
        if (this.disposed) return;
        this.reports.clearRun(name);
        this.reports.history
          .discard(name)
          .catch((error) => this.log.warn(String(error)));
      });
    const cancellation = new vscode.CancellationTokenSource();
    this.active.add(cancellation);
    const subscriptions = [
      token.onCancellationRequested(() => cancellation.cancel()),
      run.token.onCancellationRequested(() => cancellation.cancel()),
    ];
    if (
      token.isCancellationRequested ||
      run.token.isCancellationRequested ||
      this.disposed
    )
      cancellation.cancel();
    try {
      await Promise.all(
        [...selected].map(([project, selection]) => {
          // A test that waits and gets no result is listed as skipped, so one with cases doesn't wait itself.
          selection.items.forEach((item) => { if (!this.metadata.get(item)?.parametrized) run.enqueued(item); });
          const key = project.root.toString();
          const previous = this.queues.get(key) ?? Promise.resolve();
          const queued = previous
            .catch(() => {})
            .then(() =>
              this.runProject(project, selection, run, cancellation.token, debug, recording),
            );
          this.queues.set(key, queued);
          return queued.finally(() => {
            if (this.queues.get(key) === queued) this.queues.delete(key);
          });
        }),
      );
    } finally {
      subscriptions.forEach((subscription) => subscription.dispose());
      this.active.delete(cancellation);
      cancellation.dispose();
      run.end();
      if (name) this.activeRunNames.delete(name);
      if (!this.disposed && !this.active.size && this.rebuildPending) this.rebuild();
      if (selected.size) {
        const keep = this.preferences.get("reports.keep");
        await this.reports.history.prune(keep, this.activeRunNames)
          .catch((error) => this.log.warn(String(error)));
      }
      await this.refreshReportContexts();
    }
  }
  private apply(
    project: Project,
    run: vscode.TestRun,
    actions: RunAction[],
  ): void {
    for (const action of actions) {
      if (action.kind === "report") {
        this.reports.record(project, action.path, action.failed, action.passed, run.name, action.unreadable, action.skipped);
        this.reports.history.finish(run.name, project.root.toString(), {
          failed: action.failed,
          passed: action.passed,
          ...(action.skipped ? { skipped: action.skipped } : {}),
          ...(action.unreadable ? { unreadable: action.unreadable } : {}),
        });
        const unreadable = action.unreadable ? `, ${unreadableText(action.unreadable)}` : "";
        run.appendOutput(
          `Last run: ${action.passed} passed, ${action.failed} failed${action.skipped ? `, ${action.skipped} skipped` : ""}${unreadable}${action.path ? " · Open Last Report from the WinTestKit status menu" : ""}\r\n`,
        );
        continue;
      }
      const key = action.id && this.key(project, action.id);
      let item = key ? this.items.get(key) : undefined;
      if (!item && action.kind === "errored")
        item = this.items.get(
          this.key(
            project,
            path.relative(project.root.fsPath, action.id).replaceAll("\\", "/"),
          ),
        );
      if (action.kind === "createChild") {
        const file =
          action.test?.file ??
          path.resolve(project.root.fsPath, action.id.split("::")[0]);
        item = this.controller.createTestItem(
          this.key(project, action.id),
          action.test?.name ?? action.id.split("::").at(-1) ?? action.id,
          vscode.Uri.file(file),
        );
        if (action.test)
          item.range = new vscode.Range(
            action.test.line,
            0,
            action.test.line,
            0,
          );
        const parent =
          action.parent && this.items.get(this.key(project, action.parent));
        if (parent) parent.children.add(item);
        else {
          const fileItem = this.items.get(
            this.key(
              project,
              path.relative(project.root.fsPath, file).replaceAll("\\", "/"),
            ),
          );
          if (fileItem) fileItem.children.add(item);
          else this.controller.items.add(item);
        }
        this.items.set(item.id, item);
        this.metadata.set(item, { project, nodeid: action.id });
        continue;
      }
      if (action.kind === "output") {
        run.appendOutput(action.text, undefined, item);
        continue;
      }
      if (!item) {
        if (action.kind === "errored")
          run.appendOutput((action.message ?? "Collection error") + "\r\n");
        continue;
      }
      if (action.kind === "enqueue") run.enqueued(item);
      else if (action.kind === "started") run.started(item);
      else if (action.kind === "skipped") run.skipped(item);
      else if (action.kind === "passed") run.passed(item, action.duration);
      else if (action.kind === "failed" || action.kind === "errored") {
        if (action.end?.error?.type === "AttachNotRunningError")
          this.attachFailures?.notRunning(project);
        const messages = failureMessages(action.end, action.message, run.name);
        if (action.line !== undefined && item.uri)
          messages[0].location = new vscode.Location(item.uri, new vscode.Position(action.line, 0));
        this.lastMessages.set(action.id, messages);
        if (action.kind === "failed")
          run.failed(item, messages, action.duration);
        else run.errored(item, messages, action.duration);
      }
      if (
        action.kind === "passed" ||
        action.kind === "failed" ||
        action.kind === "errored" ||
        action.kind === "skipped"
      ) {
        if (action.kind === "passed" || action.kind === "skipped")
          this.lastMessages.delete(action.id);
      }
    }
  }

  reportTarget(item: vscode.TestItem): ItemData | undefined {
    const known = this.items.get(item.id);
    const data = this.metadata.get(item) ?? (known && this.metadata.get(known));
    if (data) return data;
    for (const project of this.projects.all) {
      const prefix = this.key(project, "");
      if (item.id.startsWith(prefix)) return { project, nodeid: item.id.slice(prefix.length) || undefined };
    }
    return undefined;
  }
  /** Gives this run its own report folder, so earlier runs keep theirs. */
  private async startRunReport(
    project: Project,
    name: string | undefined,
  ): Promise<string | undefined> {
    if (!name) return undefined;
    const config = await readConfiguration(project.root).catch(
      () => ({}) as Record<string, unknown>,
    );
    const configured =
      typeof config.report_dir === "string" && config.report_dir
        ? config.report_dir
        : "wtk-report";
    const dir = runDirectory(project.root.fsPath, configured, name);
    this.reports.history.start(
      name,
      project.root.toString(),
      project.name,
      dir,
    );
    const keep = this.preferences.get("reports.keep");
    void this.reports.history
      .prune(keep, this.activeRunNames)
      .catch((error) => this.log.warn(String(error)));
    return dir;
  }
  /** Says which test file couldn't be imported and opens it at the line that failed. */
  private async offerUnreadable(files: readonly UnreadableFile[], ran: boolean): Promise<void> {
    const [first] = files;
    const others = files.length - 1;
    const more = others ? ` ${others} other ${others === 1 ? "file" : "files"} can't be imported either.` : "";
    const open = "Open File";
    const choice = await vscode.window.showErrorMessage(
      `${first.message.replace(/\.?$/, ".")}${more}${ran ? "" : " No test ran."}`,
      open,
    );
    if (choice !== open) return;
    const position = new vscode.Position(first.line ?? 0, 0);
    await vscode.window.showTextDocument(vscode.Uri.file(first.file), {
      selection: new vscode.Range(position, position),
    });
  }
  private async runProject(
    project: Project,
    { items, targets }: TestSelection,
    run: vscode.TestRun,
    token: vscode.CancellationToken,
    debug = false,
    recording = false,
  ): Promise<void> {
    this.attachFailures?.cleared(project);
    const idOf = (item: vscode.TestItem) => this.metadata.get(item)!.nodeid!;
    const targetIds = targets.map(idOf);
    const mapper = new EventMapper(items.map(idOf), project.root.fsPath, targetIds);
    let ended!: () => void;
    const sessionEnded = new Promise<void>((resolve) => {
      ended = resolve;
    });
    const listener = new EventServer(
      (event) => {
        this.apply(project, run, mapper.consume(event));
        if (event.event === "session_end") ended();
      },
      (error) => {
        // A reset or broken pipe only means the test process ended, e.g. when the run is cancelled.
        const code = (error as NodeJS.ErrnoException | undefined)?.code;
        if (code === "ECONNRESET" || code === "EPIPE") { this.log.info(String(error)); return; }
        this.log.error(String(error));
        run.appendOutput("Lost contact with the test run. Run the tests again.\r\n");
      },
      (message) => {
        this.log.warn(message);
        run.appendOutput(message + "\r\n");
      },
    );
    try {
      if (token.isCancellationRequested || this.disposed) {
        this.apply(project, run, mapper.finish(null, true));
        return;
      }
      if (this.servers) await this.servers.get(project);
      const python = await getInterpreter(project.root);
      // Files can change again while the run waits for an earlier one.
      if (!(await saveExecutionSources(this.projects, project))) {
        this.apply(project, run, mapper.finish(null, true));
        return;
      }
      if (token.isCancellationRequested || this.disposed) {
        this.apply(project, run, mapper.finish(null, true));
        return;
      }
      if (!python) throw new Error("Select a Python interpreter first.");
      const url = await listener.listen();
      const { allowed: extraArgs, blocked } = splitRunArgs(this.preferences.get("run.extraArgs"));
      if (blocked.length) {
        const message = `Ignored ${blocked.join(" ")} from Additional run arguments: the Testing view needs its own report.`;
        run.appendOutput(message + "\r\n");
        this.log.warn(message);
      }
      const reportDir = debug
        ? undefined
        : await this.startRunReport(project, run.name);
      const defaultReplay = replaysByDefault(
        await readConfiguration(project.root, {}, false).catch(() => ({
          replay: undefined,
        })),
        extraArgs,
      );
      const appEnvironment = await this.attachFailures?.environment(project);
      const execute = (nodeids: string[]) => withSpyPaused(
        () => this.spy?.pauseForTests(project) ?? Promise.resolve(async () => {}),
        async () => debug
        ? await runDebugSession(
            project,
            python,
            url,
            nodeids,
            run,
            token,
            sessionEnded,
            {
              extraArgs,
              mode: pickedRunMode(project.root),
              env: appEnvironment,
            },
          )
          : await runProcess(
              project,
              python,
              runArguments(
                url,
                nodeids,
                extraArgs,
                recording,
                defaultReplay,
                reportDir,
                pickedRunMode(project.root),
              ),
              token,
              (text) => run.appendOutput(text),
              { ...snapshotEnvironment(this.preferences.get("spy.basicProperties")), ...appEnvironment },
            ),
        (error) => this.log.warn(String(error)),
      );
      const code = await withTestTargets(targetIds, execute);
      // Not awaited: the notification stays until dismissed, and the run must end meanwhile.
      if (!token.isCancellationRequested)
        void offerDoctorForRun(
          code,
          project,
          (message, action) => vscode.window.showWarningMessage(message, action),
          (command, target) => vscode.commands.executeCommand(command, target),
        ).catch((error) => this.log.warn(String(error)));
      await listener.drain();
      this.apply(
        project,
        run,
        mapper.finish(code, token.isCancellationRequested),
      );
      if (mapper.unreadable.length && !token.isCancellationRequested)
        void this.offerUnreadable(mapper.unreadable, mapper.ran).catch((error) =>
          this.log.warn(String(error)));
    } catch (error) {
      this.log.error(String(error));
      run.appendOutput(String(error) + "\r\n");
      for (const item of items)
        run.errored(item, new vscode.TestMessage(String(error)));
    } finally {
      listener.dispose();
    }
  }
  dispose(): void {
    this.disposed = true;
    this.active.forEach((source) => source.cancel());
    this.subscriptions.forEach((subscription) => subscription.dispose());
    disposeRunProfiles(this.profile, this.debugProfile, this.recordingProfile);
    this.controller.dispose();
  }
}
