import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { randomBytes } from "node:crypto";
import * as vscode from "vscode";
import { checkWintestkit, describeInterpreter, getInterpreter } from "../python";
import { CompatibilityError, packageCompatibility, protocolCompatibility, type CompatibilityIssue } from "../compatibility";
import { compatibilityProblem, type SetupProblem } from "../setup/problem";
import { problemNotices } from "../setup/problemNotice";
import type { InitializeResult } from "../protocol/generated";
import { JsonRpcClient, LineSplitter, RpcError } from "./jsonrpc";

export interface Project {
  root: vscode.Uri;
  name: string;
}
export interface ServerConnection {
  client: JsonRpcClient;
  python: string;
  initialized: InitializeResult;
  hostCapability?: string;
}
export type ServerState = "ready" | "error" | "not-installed" | "stopped";
/** The two halves of a restart, in order. */
export type RestartStep = "stopping" | "starting";
interface Entry {
  project: Project;
  promise?: Promise<ServerConnection>;
  connection?: ServerConnection;
  process?: ChildProcessWithoutNullStreams;
  restart?: ReturnType<typeof setTimeout>;
  crashes: number[];
  generation: number;
  state: ServerState;
  python?: string;
  blocked?: boolean;
  startupError?: Error;
  lastFailure?: Error;
}

export class ServerManager implements vscode.Disposable {
  private readonly entries = new Map<string, Entry>();
  private readonly changed = new vscode.EventEmitter<Project>();
  readonly onDidChange = this.changed.event;
  private disposed = false;
  /**
   * `listed` says whether a project still exists. Work that began before a project was removed (a
   * restart, a status check) must not start a server for it: that server would read no configuration
   * and be reused if the project came back.
   */
  constructor(
    private readonly log: vscode.LogOutputChannel,
    private readonly listed: (project: Project) => boolean = () => true,
  ) {}
  state(project: Project): ServerState {
    return this.entries.get(project.root.toString())?.state ?? "stopped";
  }
  /** Why the server refused to start, in plain words, when the package cannot be used. */
  problem(project: Project): SetupProblem | undefined {
    const error = this.entries.get(project.root.toString())?.startupError;
    return error instanceof CompatibilityError ? error.problem : undefined;
  }
  diagnostics(project: Project): unknown {
    const entry = this.entries.get(project.root.toString());
    const error = (entry?.lastFailure ?? entry?.startupError) as (Error & { code?: number }) | undefined;
    return { state: this.state(project), lastFailure: error ? { code: error.code, message: error.message } : undefined };
  }
  /** The package cannot be used: say so once, in the same words as the sidebar, and refuse to start. */
  private async incompatible(entry: Entry, issue: CompatibilityIssue, python: string): Promise<CompatibilityError> {
    const error = new CompatibilityError(issue, python);
    entry.startupError = error;
    this.log.error(error.message);
    let name: string | undefined;
    try {
      name = (await describeInterpreter(entry.project.root))?.name;
    } catch {
      // Without a name the message says "the selected Python".
    }
    error.problem = compatibilityProblem(issue, { python: name, path: python });
    problemNotices.show(entry.project.root, error.problem, "server", this.log);
    return error;
  }
  async release(project: Project): Promise<void> {
    const key = project.root.toString();
    const entry = this.entries.get(key);
    if (!entry) return;
    this.entries.delete(key);
    await this.stop(entry);
  }
  get(project: Project): Promise<ServerConnection> {
    if (this.disposed)
      return Promise.reject(new Error("server manager stopped"));
    if (!vscode.workspace.isTrusted)
      return Promise.reject(
        new Error("Trust the workspace before running WinTestKit."),
      );
    if (!this.listed(project))
      return Promise.reject(new Error("The project was removed"));
    const key = project.root.toString();
    let entry = this.entries.get(key);
    if (!entry) {
      entry = {
        project,
        crashes: [],
        generation: 0,
        state: "stopped",
      };
      this.entries.set(key, entry);
    }
    if (entry.startupError) return Promise.reject(entry.startupError);
    if (entry.blocked)
      return Promise.reject(
        new Error(
          "WinTestKit server stopped after repeated crashes; restart it manually",
        ),
      );
    if (entry.restart)
      return Promise.reject(new Error("WinTestKit server is restarting"));
    if (!entry.promise) {
      const current = entry;
      const generation = current.generation;
      current.promise = this.start(current).catch((error) => {
        if (generation !== current.generation) throw error;
        current.promise = undefined;
        if (current.state !== "not-installed") current.state = "error";
        if (error instanceof Error) current.lastFailure = error;
        this.changed.fire(project);
        throw error;
      });
    }
    return entry.promise ?? Promise.reject(new Error("server start cancelled"));
  }
  private async start(entry: Entry): Promise<ServerConnection> {
    const generation = entry.generation;
    const python = await getInterpreter(entry.project.root);
    if (!python) throw new Error("Select a Python interpreter first.");
    entry.python = python;
    const packageInfo = await checkWintestkit(python);
    if (this.disposed || generation !== entry.generation)
      throw new Error("server start cancelled");
    if (!packageInfo.installed) {
      entry.state = "not-installed";
      // The guided setup notices this and offers to fix it, so there is no message here.
      throw new Error("wintestkit is not installed");
    }
    const issue = packageCompatibility(packageInfo.version, packageInfo.inspectorVersion);
    if (issue) throw await this.incompatible(entry, issue, python);
    const level = vscode.workspace
      .getConfiguration("wintestkit", entry.project.root)
      .get<string>("server.logLevel", "info");
    const hostCapability = randomBytes(32).toString("base64");
    const processHandle = spawn(
      python,
      [
        "-m",
        "wintestkit",
        "--log-level",
        level.toUpperCase(),
        "serve",
        "--stdio",
      ],
      {
        cwd: entry.project.root.fsPath,
        env: {
          ...process.env,
          WINTESTKIT_SPY_HOST_CAPABILITY: hostCapability,
          PYTHONUNBUFFERED: "1",
          PYTHONIOENCODING: "utf-8",
        },
        windowsHide: true,
      },
    );
    entry.process = processHandle;
    this.log.info(
      "[" +
        entry.project.name +
        "] Starting server for " +
        entry.project.root.fsPath +
        " using " +
        python +
        " (pid " +
        processHandle.pid +
        ")",
    );
    let startupRejected = false;
    const client = new JsonRpcClient((line) => processHandle.stdin.write(line));
    const stdout = new LineSplitter((line) => client.handleLine(line));
    const stderr = new LineSplitter((line) =>
      this.log.info(`[${entry.project.name}] ${line}`),
    );
    processHandle.stdout.on("data", (chunk) => stdout.push(chunk));
    processHandle.stderr.on("data", (chunk) => stderr.push(chunk));
    processHandle.stdin.on("error", (error) => this.log.error(String(error)));
    processHandle.once("error", (error) => {
      this.log.error(String(error));
      client.dispose();
    });
    processHandle.once("close", (code, signal) => {
      stdout.end();
      stderr.end();
      client.dispose();
      if (this.disposed || generation !== entry.generation) return;
      entry.connection = undefined;
      entry.promise = undefined;
      entry.process = undefined;
      entry.state = "error";
      if (startupRejected) return;
      entry.lastFailure = new Error(`Server stopped unexpectedly (exit code ${code}, signal ${signal})`);
      this.log.error(
        "[" +
          entry.project.name +
          "] Server stopped unexpectedly for " +
          entry.project.root.fsPath +
          " (exit code " +
          code +
          ", signal " +
          signal +
          ")",
      );
      entry.crashes = entry.crashes.filter(
        (timestamp) => Date.now() - timestamp < 60000,
      );
      entry.crashes.push(Date.now());
      this.changed.fire(entry.project);
      if (entry.crashes.length >= 3) {
        entry.blocked = true;
        void vscode.window
          .showErrorMessage(
            "WinTestKit server for " +
              entry.project.name +
              " repeatedly stopped.",
            "Show Output",
            "Save diagnostics",
            "Restart",
          )
          .then((choice) => {
            if (choice === "Show Output") this.log.show();
            if (choice === "Save diagnostics") void vscode.commands.executeCommand("wintestkit.saveDiagnostics");
            if (choice === "Restart")
              void this.restart(entry.project).catch((error) =>
                this.log.error(String(error)),
              );
          });
      } else {
        entry.restart = setTimeout(
          () => {
            entry.restart = undefined;
            void this.get(entry.project).catch((error) =>
              this.log.error(String(error)),
            );
          },
          1000 * 2 ** (entry.crashes.length - 1),
        );
      }
    });
    let initialized: InitializeResult;
    try {
      initialized = await client.request<InitializeResult>("initialize", {
        root: entry.project.root.fsPath,
      });
      if (this.disposed || generation !== entry.generation)
        throw new Error("server start cancelled");
      const issue = protocolCompatibility(initialized?.wintestkitVersion, initialized?.protocolVersion);
      if (issue) throw await this.incompatible(entry, issue, python);
    } catch (error) {
      if (error instanceof CompatibilityError) startupRejected = true;
      if (
        !this.disposed &&
        generation === entry.generation &&
        error instanceof RpcError &&
        error.code !== -1
      ) {
        startupRejected = true;
        entry.startupError = error;
        this.log.error(
          "[" +
            entry.project.name +
            "] Server initialization rejected for " +
            entry.project.root.fsPath +
            ": " +
            String(error),
        );
      }
      client.dispose();
      processHandle.kill();
      throw error;
    }
    if (this.disposed || generation !== entry.generation) {
      client.dispose();
      processHandle.kill();
      throw new Error("server start cancelled");
    }
    entry.connection = { client, python, initialized, hostCapability };
    entry.state = "ready";
    problemNotices.clear(entry.project.root, "server");
    this.changed.fire(entry.project);
    return entry.connection;
  }
  async restartIfInterpreterChanged(project: Project): Promise<void> {
    const entry = this.entries.get(project.root.toString());
    if (entry?.startupError instanceof CompatibilityError) {
      const startupError = entry.startupError;
      const python = await getInterpreter(project.root);
      if (!this.disposed && entry.startupError === startupError && python !== startupError.python)
        await this.restart(project);
      return;
    }
    if (!entry?.promise) return;
    let connection: ServerConnection;
    try {
      connection = await entry.promise;
    } catch {
      return;
    }
    const python = await getInterpreter(project.root);
    if (
      !this.disposed &&
      entry.connection === connection &&
      python !== connection.python
    )
      await this.restart(project);
  }
  /** Stops a project's server and starts it again; `progress` hears when each half begins. */
  async restart(project: Project, progress?: (step: RestartStep) => void): Promise<ServerConnection> {
    const entry = this.entries.get(project.root.toString());
    if (entry) {
      progress?.("stopping");
      if (entry.promise && !entry.connection) {
        try { await entry.promise; } catch { /* Restart after a failed startup. */ }
      }
      await this.stop(entry);
      entry.crashes = [];
      entry.blocked = false;
    }
    progress?.("starting");
    return this.get(project);
  }
  /** Restarts a server that was started, so it picks up new settings; one never started is left alone. */
  async restartIfStarted(project: Project, progress?: (step: RestartStep) => void): Promise<ServerConnection | undefined> {
    const entry = this.entries.get(project.root.toString());
    // A server on its first start may already have read the old settings.
    if (!entry || (entry.state === "stopped" && !entry.promise)) return undefined;
    return this.restart(project, progress);
  }
  async restartUsingInterpreter(python: string): Promise<void> {
    const projects = [...this.entries.values()]
      .filter((entry) => entry.python === python && entry.state !== "stopped")
      .map((entry) => entry.project);
    await Promise.all(projects.map((project) => this.restart(project)));
  }
  private async stop(entry: Entry): Promise<void> {
    entry.generation++;
    if (entry.restart) clearTimeout(entry.restart);
    entry.restart = undefined;
    const connection = entry.connection;
    const processHandle = entry.process;
    entry.connection = undefined;
    entry.promise = undefined;
    entry.process = undefined;
    entry.state = "stopped";
    entry.startupError = undefined;
    if (connection) {
      try {
        await connection.client.request("shutdown", {}, 1000);
      } catch {
        this.log.debug("server shutdown grace elapsed");
      }
      connection.client.dispose();
    }
    processHandle?.kill();
  }
  async stopAll(): Promise<void> {
    await Promise.all([...this.entries.values()].map((entry) => this.stop(entry)));
  }
  async shutdown(): Promise<void> {
    if (this.disposed) return;
    this.disposed = true;
    await Promise.all(
      [...this.entries.values()].map((entry) => this.stop(entry)),
    );
    this.changed.dispose();
  }
  dispose(): void {
    void this.shutdown();
  }
}
