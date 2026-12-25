import {
  execFile,
  spawn,
  type ChildProcessWithoutNullStreams,
} from "node:child_process";
import { StringDecoder } from "node:string_decoder";
import * as vscode from "vscode";
import type { Project } from "../server/serverManager";
import { launchArguments, type RunMode } from "./runMode";
import { terminalText } from "./eventMapper";

/** One file that can't be imported must not keep the tests in the others from running. */
export const CONTINUE_WITHOUT_BROKEN_FILES = "--continue-on-collection-errors";

export function runArguments(
  url: string,
  nodeids: string[],
  extraArgs: string[],
  recording = false,
  defaultReplay = false,
  reportDir?: string,
  mode?: RunMode,
): string[] {
  const separator = extraArgs.indexOf("--");
  const options = separator < 0 ? extraArgs : extraArgs.slice(0, separator);
  const pytestArgs = separator < 0 ? [] : extraArgs.slice(separator + 1);
  return [
    "-m",
    "wintestkit",
    "run",
    "--events",
    url,
    "--no-html",
    ...(reportDir ? ["--report", reportDir] : []),
    ...(defaultReplay ? ["--replay", "on"] : []),
    ...launchArguments(mode, extraArgs),
    ...options,
    ...(recording ? ["--replay", "retain-on-failure"] : []),
    "--",
    CONTINUE_WITHOUT_BROKEN_FILES,
    ...pytestArgs,
    ...nodeids,
  ];
}
/**
 * The environment that hands the user's Spy Basic view to a run, so a failing test's WPF object
 * snapshot captures the same rows (the variable the Python side reads).
 */
export function snapshotEnvironment(basicProperties: readonly string[]): Record<string, string> {
  return { WTK_SNAPSHOT_PROPERTIES: JSON.stringify(basicProperties) };
}
/** Testing-tab runs record a replay unless the project, environment or extra args choose a mode. */
export function replaysByDefault(
  configured: Record<string, unknown>,
  extraArgs: string[],
  env: NodeJS.ProcessEnv = process.env,
): boolean {
  return (
    !("replay" in configured) &&
    !env.WTK_REPLAY &&
    !extraArgs.some((arg) => /^--(wtk-)?replay(=|$)/.test(arg))
  );
}
export function killProcessTree(child: ChildProcessWithoutNullStreams): void {
  if (!child.pid) return;
  if (process.platform === "win32")
    execFile(
      "taskkill",
      ["/PID", String(child.pid), "/T", "/F"],
      { windowsHide: true },
      () => {
        child.kill();
      },
    );
  else child.kill("SIGTERM");
}
export async function runProcess(
  project: Project,
  python: string,
  args: string[],
  token: vscode.CancellationToken,
  output: (text: string) => void,
  extraEnv: Record<string, string> = {},
): Promise<number | null> {
  if (token.isCancellationRequested) return null;
  if (!vscode.workspace.isTrusted)
    throw new Error("Trust the workspace before running WinTestKit.");
  const child = spawn(python, args, {
    cwd: project.root.fsPath,
    windowsHide: true,
    env: { ...process.env, ...extraEnv, PYTHONUNBUFFERED: "1", PYTHONIOENCODING: "utf-8" },
  });
  const subscription = token.onCancellationRequested(() =>
    killProcessTree(child),
  );
  const decoders = [new StringDecoder("utf8"), new StringDecoder("utf8")];
  [child.stdout, child.stderr].forEach((stream, index) =>
    stream.on("data", (chunk: Buffer) =>
      output(terminalText(decoders[index].write(chunk))),
    ),
  );
  try {
    return await new Promise<number | null>((resolve, reject) => {
      child.once("error", reject);
      child.once("close", (code) => {
        decoders.forEach((decoder) => {
          const text = decoder.end();
          if (text) output(terminalText(text));
        });
        resolve(code);
      });
      if (token.isCancellationRequested) killProcessTree(child);
    });
  } finally {
    subscription.dispose();
  }
}

/** Release Spy for the entire execution, even when execution throws or is cancelled. */
export async function withSpyPaused<T>(pause: () => Promise<() => Promise<void>>, run: () => Promise<T>, onResumeError: (error: unknown) => void): Promise<T> {
  let resume: () => Promise<void> = async () => {};
  try { resume = await pause(); } catch (error) { onResumeError(error); }
  try { return await run(); } finally { await resume().catch(onResumeError); }
}
