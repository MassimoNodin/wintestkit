import { beforeEach, expect, it, vi } from "vitest";

const execution = vi.hoisted(() => ({ run: vi.fn<(...args: unknown[]) => Promise<{ stdout: string }>>() }));
vi.mock("node:child_process", () => ({
  execFile: Object.assign(vi.fn(), { [Symbol.for("nodejs.util.promisify.custom")]: execution.run }),
}));
vi.mock("vscode", () => ({ Uri: { parse: (value: string) => ({ toString: () => value }) } }));
import { executableIcon } from "../../src/settings/appIcon";

/** The file name the script gets, which it receives in Base64. */
const asked = () => {
  const args = execution.run.mock.lastCall![1] as string[];
  const script = Buffer.from(args.at(-1)!, "base64").toString("utf16le");
  return Buffer.from(/FromBase64String\('([^']+)'\)/.exec(script)![1], "base64").toString("utf8");
};

beforeEach(() => execution.run.mockReset().mockResolvedValue({ stdout: "AA==\r\n" }));

it.runIf(process.platform === "win32")("asks for a path the way Windows writes it, and for a process by its name", async () => {
  expect((await executableIcon("C:/Apps/Orders.exe"))?.toString()).toBe("data:image/png;base64,AA==");
  expect(asked()).toBe("C:\\Apps\\Orders.exe");
  await executableIcon("Orders.exe");
  expect(asked()).toBe("Orders.exe");
});
