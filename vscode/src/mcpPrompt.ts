import { execFile } from "node:child_process";
import * as vscode from "vscode";
import { packageCompatibility, PYTHON_MINIMUM } from "./compatibility";
import { describeInterpreter } from "./python";

export interface McpState {
  /** The installed wintestkit version; missing when the package itself isn't installed. */
  version?: string;
  /** Whether `wintestkit mcp` can start. */
  installed: boolean;
}

/** Looks for wintestkit and its MCP server in an interpreter, by importing them there. */
export function checkMcp(python: string): Promise<McpState> {
  const script = "import wintestkit; print(wintestkit.__version__, flush=True); import wintestkit.mcp_server.server; print('mcp')";
  return new Promise((resolve) => {
    execFile(python, ["-c", script], { timeout: 20000, windowsHide: true }, (error, stdout) => {
      const [version, server] = stdout.trim().split(/\r?\n/);
      resolve({ ...(version ? { version } : {}), installed: !error && server === "mcp" });
    });
  });
}

/** Whether the installed package is one this extension asks to upgrade: the prompt must not keep it at that version. */
function needsUpgrade({ version }: McpState): boolean {
  const issue = version ? packageCompatibility(version) : undefined;
  return !!issue && issue.kind !== "newer";
}

/** What the user pastes into a coding agent: the agent installs the server if needed, and adds it to its own MCP list. */
export function mcpPrompt(state: McpState, python: string, root: string): string {
  const upgrade = needsUpgrade(state);
  const requirement = state.version && !upgrade ? `wintestkit[mcp]==${state.version}` : `wintestkit[inspector,mcp]==${PYTHON_MINIMUM}`;
  const inspect = "--allow-inspect --allow-managed --trust-project";
  const steps = [
    ...(state.installed && !upgrade
      ? []
      : [
          [
            upgrade ? `Upgrade WinTestKit from ${state.version} in the Python environment this project uses:` : "Install it in the Python environment this project uses:",
            `"${python}" -m pip install "${requirement}"`,
            `If that environment has no pip: uv pip install --python "${python}" "${requirement}"`,
          ],
        ]),
    [
      "Ask me what the server may do. My answer decides which arguments to add in the next step:",
      "- Read the project's source only: none",
      `- Also read the running app: ${inspect} (this imports the project's Python code)`,
      `- Also run the project's flows, which act on the app: ${inspect} --allow-run-flow`,
    ],
    [
      'Add a stdio server named "wintestkit" to your own MCP configuration, and keep the servers already in it:',
      `command: ${python}`,
      `args: ${JSON.stringify(["-m", "wintestkit", "mcp", "--stdio", "--root", root])}`,
      "These paths only work on this PC, so prefer a configuration file that isn't committed to Git.",
    ],
    ["Check that the server starts and lists its tools. Then tell me if I have to approve it or restart you."],
  ];
  return [
    `${state.installed && !upgrade ? "Add" : "Install"} the WinTestKit MCP server for yourself, so you can use its tools in this project.`,
    "",
    ...steps.map(([first, ...rest], index) => [`${index + 1}. ${first}`, ...rest.map((line) => `   ${line}`)].join("\n")),
  ].join("\n");
}

/** The MCP button: shows the prompt that fits this project's Python environment, and copies it. */
export async function showMcpPrompt(folder: vscode.Uri): Promise<void> {
  if (!vscode.workspace.isTrusted) throw new Error("Trust the workspace before setting up MCP.");
  const python = await describeInterpreter(folder);
  if (!python) {
    const choice = await vscode.window.showInformationMessage("Choose a Python interpreter first.", "Choose Python interpreter");
    if (choice) await vscode.commands.executeCommand("wintestkit.selectInterpreter", folder);
    return;
  }
  const state = await vscode.window.withProgress({ location: { viewId: "wintestkit.sidebar" } }, () => checkMcp(python.path));
  const prompt = mcpPrompt(state, python.path, folder.fsPath);
  const upgrade = needsUpgrade(state);
  const copy = await vscode.window.showInformationMessage(
    state.installed && !upgrade ? "Add the MCP server to your coding agent" : "Install the MCP server with your coding agent",
    {
      modal: true,
      detail:
        (upgrade
          ? `${python.name} has WinTestKit ${state.version}, and this extension needs ${PYTHON_MINIMUM}. Paste this prompt into your agent, and it upgrades WinTestKit and adds the server to its MCP list.`
          : state.installed
          ? `The server is installed in ${python.name}. Paste this prompt into your agent, and it adds the server to its MCP list.`
          : `The server isn't installed in ${python.name} yet. Paste this prompt into your agent, and it installs the server and adds it to its MCP list.`) +
        `\n\n${prompt}`,
    },
    "Copy prompt",
  );
  if (copy !== "Copy prompt") return;
  await vscode.env.clipboard.writeText(prompt);
  void vscode.window.showInformationMessage("Prompt copied. Paste it into your coding agent's chat.");
}
