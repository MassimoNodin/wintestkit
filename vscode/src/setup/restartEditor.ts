import { spawn } from "node:child_process";
import * as os from "node:os";
import * as path from "node:path";
import * as vscode from "vscode";

const START_MS = 20_000;
/** How long VS Code may still be here after it agreed to close. */
const CLOSE_MS = 15_000;

/** The options VS Code needs to open the same settings and extensions, where they aren't in the usual place. */
export function editorArguments(
  globalStorage: string,
  extension: string,
  env: NodeJS.ProcessEnv = process.env,
  home = os.homedir(),
): string[] {
  // A portable VS Code finds its data beside its program.
  if (env.VSCODE_PORTABLE) return [];
  const same = (left: string, right: string) => path.win32.normalize(left).toLowerCase() === path.win32.normalize(right).toLowerCase();
  const data = /^(.*?)[\\/]User[\\/](?:profiles[\\/][^\\/]+[\\/])?globalStorage[\\/][^\\/]+$/i.exec(globalStorage)?.[1];
  const extensions = path.win32.dirname(extension);
  return [
    ...(data && env.APPDATA && !same(path.win32.dirname(data), env.APPDATA) ? ["--user-data-dir", data] : []),
    ...(path.win32.basename(extensions).toLowerCase() === "extensions" && !same(path.win32.dirname(path.win32.dirname(extensions)), home)
      ? ["--extensions-dir", extensions]
      : []),
  ];
}

/** VS Code's own variables would make the new VS Code start as one of its parts. */
export const cleanEnvironment = (env: NodeJS.ProcessEnv): NodeJS.ProcessEnv =>
  Object.fromEntries(Object.entries(env).filter(([name]) => !/^(VSCODE_|ELECTRON_)/i.test(name)));

let restarting = false;
/**
 * Closes every window of VS Code; a process outside it then starts it again as administrator, or as it was
 * when the user says No to Windows. VS Code brings back its windows and unsaved files by itself.
 */
export async function restartAsAdministrator(python: string, context: vscode.ExtensionContext): Promise<void> {
  const main = process.env.VSCODE_PID;
  if (!main) throw new Error("VS Code's process id is not known.");
  if (restarting) return;
  restarting = true;
  const helper = spawn(
    python,
    [
      "-m", "wintestkit.restart_editor", main, process.execPath,
      ...editorArguments(context.globalStorageUri.fsPath, context.extensionPath),
    ],
    { cwd: path.dirname(process.execPath), env: cleanEnvironment(process.env), detached: true, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] },
  );
  try {
    await ready(helper);
    helper.unref();
    await vscode.commands.executeCommand("workbench.action.quit");
    // Still here: the user kept VS Code open, such as to save a file. It must not restart later by surprise.
    await new Promise((resolve) => setTimeout(resolve, CLOSE_MS));
  } finally {
    helper.kill();
    restarting = false;
  }
}

/** Resolves once the process outside VS Code waits for it to close, so that it surely opens again. */
function ready(helper: ReturnType<typeof spawn>): Promise<void> {
  return new Promise((resolve, reject) => {
    let output = "", errors = "";
    const timer = setTimeout(() => reject(new Error("The restart didn't get ready in time.")), START_MS);
    helper.stderr?.on("data", (chunk: Buffer) => { errors += String(chunk); });
    helper.stdout?.on("data", (chunk: Buffer) => {
      output += String(chunk);
      if (/^(ready|waiting)\b/m.test(output)) { clearTimeout(timer); resolve(); }
    });
    helper.once("error", (error) => { clearTimeout(timer); reject(error); });
    helper.once("close", (code) => { clearTimeout(timer); reject(new Error(errors.trim() || `The restart ended with code ${code}.`)); });
  });
}
