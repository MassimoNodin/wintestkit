import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mkdirSync, mkdtempSync, rmSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import * as path from "node:path";
vi.mock("vscode", () => ({
  window: { showErrorMessage: vi.fn(async () => undefined), showInformationMessage: vi.fn(async () => undefined) },
  env: { openExternal: vi.fn(async () => true) },
}));
import { failureMessage, isReportTheme, newestReport, previewHtml, Reports, resultsFile, waitForFile } from "../../src/report";
import type { Project } from "../../src/server/serverManager";

describe("report location", () => {
  const saved = (times: Record<string, number>) => async (file: string) =>
    times[file.replaceAll("\\", "/")];
  it("takes the report whose results were saved last", async () => {
    const files = ["/p/runs/1/index.html", "/p/runs/2/index.html", "/p/index.html"];
    const at = (one: number, two: number, terminal: number) => saved({
      "/p/runs/1/results.json": one, "/p/runs/2/results.json": two, "/p/results.json": terminal,
    });
    expect(await newestReport(files, at(1, 2, 0))).toBe(files[1]);
    expect(await newestReport(files, at(1, 2, 3))).toBe(files[2]);
  });
  it("only counts a report that has saved results", async () => {
    expect(await newestReport(["/gone/index.html", undefined], saved({}))).toBeUndefined();
    expect(await newestReport(["/gone/index.html", "/p/index.html"], saved({ "/p/results.json": 1 }))).toBe("/p/index.html");
    expect(resultsFile("C:/p/r/index.html")).toMatch(/r.results.json$/);
  });
  describe("after a restart", () => {
    let root: string;
    const project = () => ({ root: { fsPath: root, toString: () => "file:///p" }, name: "p" }) as unknown as Project;
    const write = (folder: string, at: number) => {
      mkdirSync(path.join(root, folder), { recursive: true });
      const file = path.join(root, folder, "results.json");
      writeFileSync(file, "{}");
      utimesSync(file, at, at);
    };
    const open = async (run?: string) => {
      const projects = { "file:///p": { label: "p", dir: path.join(root, "wtk-report", "runs", "1") } };
      const state = { get: (key: string) => (key === "wintestkit.runHistory" && run ? { [run]: { name: run, at: 1, projects } } : undefined), update: async () => {} };
      const servers = { get: async () => ({ initialized: { config: { reportDir: "wtk-report" } } }) };
      const reports = new Reports(servers as never, { warn: vi.fn() } as never, state as never);
      const shown = vi.spyOn(reports, "preview").mockResolvedValue();
      await reports.open(project());
      return shown.mock.calls[0]?.[0];
    };
    beforeEach(() => { root = mkdtempSync(path.join(tmpdir(), "wtk-report-")); });
    afterEach(() => rmSync(root, { recursive: true, force: true }));
    it("opens the newest stored run, not an older report from a terminal", async () => {
      write("wtk-report", 100);
      write("wtk-report/runs/1", 200);
      expect(await open("WinTestKit run 1")).toBe(path.join(root, "wtk-report", "runs", "1", "index.html"));
    });
    it("opens the report of a later run in a terminal", async () => {
      write("wtk-report", 300);
      write("wtk-report/runs/1", 200);
      expect(await open("WinTestKit run 1")).toBe(path.join(root, "wtk-report", "index.html"));
    });
    it("says there is no report when none is stored", async () => {
      expect(await open()).toBeUndefined();
    });
  });
  it("points a report's relative paths at its folder in the preview", () => {
    const base = "https://file+.vscode-resource.vscode-cdn.net/c%3A/p/report/";
    expect(previewHtml("<!doctype html><html><head><title>r</title></head></html>", base)).toContain(
      `<head><base href="${base}"><title>`,
    );
    expect(previewHtml("<p>no head</p>", base)).toBe(`<base href="${base}"><p>no head</p>`);
    expect(previewHtml("<head><meta></head>", 'x"y/')).toContain('href="x&quot;y/"');
  });
  it("restricts the preview to its own scripts and the report folder's images", () => {
    const html = previewHtml(
      '<head><title>r</title></head><body><script type="application/json" id="d">{}</script><script>run()</script></body>',
      "b/",
      undefined,
      undefined,
      "https://file+.vscode-resource.vscode-cdn.net",
    );
    const nonce = /script-src 'nonce-([^']+)'/.exec(html)?.[1];
    expect(nonce).toBeTruthy();
    expect(html).toContain("default-src 'none'");
    expect(html).toContain("img-src https://file+.vscode-resource.vscode-cdn.net data: blob:");
    expect(html.match(new RegExp(`<script nonce="${nonce!.replace(/[+/=]/g, "\\$&")}"`, "g"))).toHaveLength(2);
    // The policy comes before anything else in the head, so it covers the whole page.
    expect(html.indexOf("Content-Security-Policy")).toBeLessThan(html.indexOf("<title>"));
    expect(previewHtml("<head></head>", "b/")).not.toContain("Content-Security-Policy");
  });
  it("passes the remembered report theme to the page", () => {
    expect(previewHtml("<head></head>", "b/", "dark")).toBe(
      '<head><base href="b/"><meta name="wtk-theme" content="dark"></head>',
    );
    expect(previewHtml("<head></head>", "b/")).not.toContain("wtk-theme");
    expect(isReportTheme("light")).toBe(true);
    expect(isReportTheme("auto")).toBe(false);
  });
  it("waits for a report that is written after the run announces it", async () => {
    const sizes = [undefined, undefined, 10, 80, 80];
    const size = vi.fn(async () => sizes.shift());
    const sleep = vi.fn(async () => {});
    expect(await waitForFile("r/index.html", 15000, size, sleep)).toBe(true);
    expect(size).toHaveBeenCalledTimes(5);
    expect(await waitForFile("r/index.html", 300, async () => undefined, sleep)).toBe(false);
  });
  it("pluralizes the failure message", () => {
    expect(failureMessage(1)).toBe("1 test failed.");
    expect(failureMessage(3)).toBe("3 tests failed.");
  });
  it("keeps persisted last-run summaries scoped to each project and notifies the view", () => {
    const saved: Record<string, unknown> = {};
    const state = {
      get: (key: string) => saved[key],
      update: async (key: string, value: unknown) => { saved[key] = value; },
    };
    const reports = new Reports({} as never, {} as never, state as never);
    const first = { root: { toString: () => "file:///one", fsPath: "/one" } } as Project;
    const second = { root: { toString: () => "file:///two", fsPath: "/two" } } as Project;
    const changed = vi.fn();
    reports.onDidChange(changed);
    reports.record(first, "/one/report/index.html", 2, 7);
    reports.record(second, undefined, 0, 3);
    expect(reports.lastRun(first)).toMatchObject({ passed: 7, failed: 2, report: "/one/report/index.html" });
    expect(reports.lastRun(second)).toMatchObject({ passed: 3, failed: 0 });
    expect(reports.lastRun(undefined)).toBeUndefined();
    expect(changed).toHaveBeenCalledTimes(2);
    // A new window starts with an empty Testing view, so nothing is restored into it.
    const restored = new Reports({} as never, {} as never, state as never);
    expect(restored.lastRun(first)).toBeUndefined();
    reports.record(first, undefined, 0, 2);
    expect(reports.lastRun(first)).toMatchObject({ passed: 2, failed: 0 });
    expect(reports.lastRun(first)?.report).toBeUndefined();
  });
  it("drops the last-run summary of the projects whose results were cleared", () => {
    const saved: Record<string, unknown> = {};
    const state = {
      get: (key: string) => saved[key],
      update: async (key: string, value: unknown) => { saved[key] = value; },
    };
    const reports = new Reports({} as never, {} as never, state as never);
    const first = { root: { toString: () => "file:///one", fsPath: "/one" } } as Project;
    const second = { root: { toString: () => "file:///two", fsPath: "/two" } } as Project;
    reports.record(first, undefined, 0, 2);
    reports.record(second, undefined, 0, 3);
    const changed = vi.fn();
    reports.onDidChange(changed);
    reports.clearLastRuns([first]);
    reports.clearLastRuns([first]);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(reports.lastRun(first)).toBeUndefined();
    expect(reports.lastRun(second)).toMatchObject({ passed: 3 });
    expect(new Reports({} as never, {} as never, state as never).lastRun(first)).toBeUndefined();
  });
  it("drops the notice of a run whose results were cleared, but not a newer run's", () => {
    const reports = new Reports({} as never, {} as never, undefined);
    const project = { root: { toString: () => "file:///one", fsPath: "/one" } } as Project;
    reports.record(project, undefined, 0, 2, "run a");
    reports.record(project, undefined, 1, 5, "run b");
    reports.clearRun("run a");
    expect(reports.lastRun(project)).toMatchObject({ passed: 5, run: "run b" });
    reports.clearRun("run b");
    expect(reports.lastRun(project)).toBeUndefined();
  });
  it("dismisses a project's last-run notice until the next run", () => {
    const saved: Record<string, unknown> = {};
    const state = {
      get: (key: string) => saved[key],
      update: async (key: string, value: unknown) => { saved[key] = value; },
    };
    const reports = new Reports({} as never, {} as never, state as never);
    const project = { root: { toString: () => "file:///one", fsPath: "/one" } } as Project;
    const changed = vi.fn();
    reports.record(project, "/one/report/index.html", 0, 2);
    reports.onDidChange(changed);
    reports.dismissLastRun(project);
    reports.dismissLastRun(project);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(reports.lastRun(project)).toMatchObject({ passed: 2, dismissed: true });
    reports.record(project, "/one/report/index.html", 0, 2);
    expect(reports.lastRun(project)?.dismissed).toBeUndefined();
  });
});

it("shows a notification instead of opening a report when the preference is off", async () => {
  const reports = new Reports({} as never, {} as never, undefined, undefined, undefined, undefined, { get: () => false } as never);
  const preview = vi.spyOn(reports, "preview").mockResolvedValue();
  const vscode = await import("vscode");
  vi.mocked(vscode.window.showErrorMessage).mockClear();
  reports.record({ root: { toString: () => "file:///one" } } as Project, "/one/index.html", 1);
  await vi.waitFor(() => expect(vscode.window.showErrorMessage).toHaveBeenCalled());
  expect(preview).not.toHaveBeenCalled();
});

