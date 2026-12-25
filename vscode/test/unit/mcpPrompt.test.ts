import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as vscode from "vscode";

const mocks = vi.hoisted(() => ({
  trusted: true,
  python: undefined as { path: string; name: string } | undefined,
  output: { error: null as Error | null, stdout: "" },
  execFile: vi.fn(),
  info: vi.fn(),
  copy: vi.fn(async () => {}),
  command: vi.fn(async () => {}),
}));
vi.mock("node:child_process", () => ({
  execFile: (file: string, args: string[], _options: unknown, done: (error: Error | null, stdout: string) => void) => {
    mocks.execFile(file, args);
    done(mocks.output.error, mocks.output.stdout);
  },
}));
vi.mock("vscode", () => ({
  workspace: { get isTrusted() { return mocks.trusted; } },
  window: { showInformationMessage: mocks.info, withProgress: (_options: unknown, task: () => unknown) => task() },
  env: { clipboard: { writeText: mocks.copy } },
  commands: { executeCommand: mocks.command },
}));
vi.mock("../../src/python", () => ({ describeInterpreter: async () => mocks.python }));

import { checkMcp, mcpPrompt, showMcpPrompt } from "../../src/mcpPrompt";
import { PYTHON_MINIMUM } from "../../src/compatibility";

const python = "C:\\demo\\.venv\\Scripts\\python.exe";
const root = "C:\\demo";
const folder = { fsPath: root } as vscode.Uri;

beforeEach(() => {
  vi.clearAllMocks();
  mocks.trusted = true;
  mocks.python = { path: python, name: ".venv" };
  mocks.output = { error: null, stdout: "0.4.0\r\nmcp\r\n" };
  mocks.info.mockResolvedValue(undefined);
});

describe("MCP state", () => {
  it("tells a working server from a missing extra and a missing package", async () => {
    expect(await checkMcp(python)).toEqual({ version: "0.4.0", installed: true });
    mocks.output = { error: new Error("No module named 'mcp'"), stdout: "0.4.0\r\n" };
    expect(await checkMcp(python)).toEqual({ version: "0.4.0", installed: false });
    mocks.output = { error: new Error("No module named 'wintestkit'"), stdout: "" };
    expect(await checkMcp(python)).toEqual({ installed: false });
  });
});

describe("MCP prompt", () => {
  it("only adds the server when it is installed", () => {
    const prompt = mcpPrompt({ version: "0.4.0", installed: true }, python, root);
    expect(prompt).toMatch(/^Add the WinTestKit MCP server for yourself/);
    expect(prompt).not.toContain("pip install");
    expect(prompt).toContain("1. Ask me what the server may do.");
    expect(prompt).toContain(`command: ${python}`);
    expect(prompt).toContain(`args: ["-m","wintestkit","mcp","--stdio","--root","C:\\\\demo"]`);
  });
  it("installs the extra of the version already there, so the package itself is kept", () => {
    const prompt = mcpPrompt({ version: "0.4.0", installed: false }, python, root);
    expect(prompt).toMatch(/^Install the WinTestKit MCP server for yourself/);
    expect(prompt).toContain(`"${python}" -m pip install "wintestkit[mcp]==0.4.0"`);
    expect(prompt).toContain("4. Check that the server starts");
  });
  it.each([true, false])("upgrades a package the extension calls incompatible (server installed: %s)", (installed) => {
    const prompt = mcpPrompt({ version: "0.1.1rc1", installed }, python, root);
    expect(prompt).toMatch(/^Install the WinTestKit MCP server/);
    expect(prompt).toContain("1. Upgrade WinTestKit from 0.1.1rc1 in the Python environment this project uses:");
    expect(prompt).toContain(`-m pip install "wintestkit[inspector,mcp]==${PYTHON_MINIMUM}"`);
    expect(prompt).not.toContain("==0.1.1rc1");
  });
  it("installs the package too when it is missing", () => {
    expect(mcpPrompt({ installed: false }, python, root)).toContain(`"wintestkit[inspector,mcp]==${PYTHON_MINIMUM}"`);
  });
  it("only names permission flags the server has", () => {
    const flags = new Set(mcpPrompt({ version: "0.4.0", installed: true }, python, root).match(/--(?:allow|trust)-[a-z-]+/g));
    const server = readFileSync("../python/src/wintestkit/commands/mcp.py", "utf8");
    expect([...flags]).toEqual(["--allow-inspect", "--allow-managed", "--trust-project", "--allow-run-flow"]);
    for (const flag of flags) expect(server).toContain(`"${flag}"`);
  });
});

describe("MCP button", () => {
  it("shows the prompt and copies exactly what it shows", async () => {
    mocks.info.mockResolvedValueOnce("Copy prompt");
    await showMcpPrompt(folder);
    const [title, options, button] = mocks.info.mock.calls[0];
    const prompt = mcpPrompt({ version: "0.4.0", installed: true }, python, root);
    expect(title).toBe("Add the MCP server to your coding agent");
    expect(options.modal).toBe(true);
    expect(options.detail).toContain("The server is installed in .venv.");
    expect(options.detail.endsWith(prompt)).toBe(true);
    expect(button).toBe("Copy prompt");
    expect(mocks.copy).toHaveBeenCalledExactlyOnceWith(prompt);
  });
  it("offers to install when the server is missing, and copies nothing when dismissed", async () => {
    mocks.output = { error: new Error("missing"), stdout: "0.4.0\r\n" };
    await showMcpPrompt(folder);
    expect(mocks.info.mock.calls[0][0]).toBe("Install the MCP server with your coding agent");
    expect(mocks.info.mock.calls[0][1].detail).toContain("isn't installed in .venv yet");
    expect(mocks.copy).not.toHaveBeenCalled();
  });
  it("says that an old package is upgraded first", async () => {
    mocks.output = { error: null, stdout: "0.1.1rc1\r\nmcp\r\n" };
    await showMcpPrompt(folder);
    expect(mocks.info.mock.calls[0][0]).toBe("Install the MCP server with your coding agent");
    expect(mocks.info.mock.calls[0][1].detail).toContain(`.venv has WinTestKit 0.1.1rc1, and this extension needs ${PYTHON_MINIMUM}.`);
  });
  it("asks for an interpreter first, and runs nothing in an untrusted workspace", async () => {
    mocks.python = undefined;
    mocks.info.mockResolvedValueOnce("Choose Python interpreter");
    await showMcpPrompt(folder);
    expect(mocks.command).toHaveBeenCalledWith("wintestkit.selectInterpreter", folder);
    mocks.trusted = false;
    await expect(showMcpPrompt(folder)).rejects.toThrow("Trust the workspace");
    expect(mocks.execFile).not.toHaveBeenCalled();
  });
  it("sits beside the settings button in the sidebar's title", () => {
    const menu = JSON.parse(readFileSync("package.json", "utf8")).contributes.menus["view/title"] as { command: string; when: string; group: string }[];
    const at = (command: string) => menu.find((entry) => entry.command === command)!;
    expect(at("wintestkit.mcpPrompt")).toMatchObject({ when: at("wintestkit.openSettings").when, group: "navigation@3" });
    expect(at("wintestkit.openSettings").group).toBe("navigation@4");
  });
});
