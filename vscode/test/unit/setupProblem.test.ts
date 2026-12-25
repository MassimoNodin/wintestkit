import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { protocolCompatibility } from "../../src/compatibility";
import { gatherHealth, type HealthProbes } from "../../src/setup/health";
import { compatibilityProblem, configurationSetupProblem, setupProblem, type SetupProblem } from "../../src/setup/problem";
import { planTour, setupIssue, type TourContext } from "../../src/setup/tour";
import { SetupTracker } from "../../src/setup/tracker";
import { buildTestAppModel } from "../../src/settings/testAppModel";

const PATH = "C:/env/python.exe";
const probes = (version?: string, inspectorVersion?: string, overrides: Partial<HealthProbes> = {}): HealthProbes => ({
  interpreter: async () => PATH, interpreterExists: () => true,
  packageInfo: async () => ({ installed: !!version, version, inspectorVersion }),
  doctor: async () => [], project: async () => ({ name: "project", config: {} }), appRunning: () => false,
  ...overrides,
});
const problemFor = async (version?: string, inspector?: string, overrides: Partial<HealthProbes> = {}) =>
  setupProblem(await gatherHealth(probes(version, inspector, overrides)), "venv");

/** Messages are plain: no version range, no path, no jargon. */
const plain = (problem: SetupProblem) => {
  for (const text of [problem.title, problem.message]) {
    expect(text).not.toMatch(/[A-Za-z]:[\\/]|python\.exe|>=|<\d|,<|protocol|payload|PID/i);
  }
  for (const action of problem.actions) expect(action.label.split(" ").length).toBeLessThanOrEqual(2);
};

describe("setup problems", () => {
  it("describes a package that is too old, with a repair and private details", async () => {
    const problem = (await problemFor("0.1.1rc1"))!;
    expect(problem.kind).toBe("tooOld");
    expect(problem.title).toBe("WinTestKit 0.1.1rc1 is too old");
    expect(problem.message).toBe("venv has WinTestKit 0.1.1rc1, which this extension can't use. Upgrade it to 0.4.0rc6, or choose another Python.");
    expect(problem.cardTitle).toBe("WinTestKit needs an upgrade");
    expect(problem.notice).toBe("WinTestKit 0.1.1rc1 in venv is too old for this extension. Upgrade it, or choose another Python.");
    expect(problem.actions.map((action) => [action.label, action.command])).toEqual([["Upgrade WinTestKit", "installPackage"], ["Choose Python", "interpreter"]]);
    expect(problem.details).toEqual([
      "Extension 0.4.6 needs wintestkit >=0.4.0rc6, <0.5.0",
      "Installed: wintestkit 0.1.1rc1",
      "Inspector: not installed",
      `Interpreter: ${PATH}`,
    ]);
    plain(problem);
  });
  it("offers the repair that matches what is wrong", async () => {
    const missing = (await problemFor())!;
    expect(missing).toMatchObject({ kind: "notInstalled", message: "venv doesn't have WinTestKit yet. Install it, or choose another Python." });
    expect(missing.actions.map((action) => action.label)).toEqual(["Install WinTestKit", "Choose Python"]);
    expect(missing.details).toContain("Installed: wintestkit is not installed");
    const newer = (await problemFor("99.0.0"))!;
    expect(newer).toMatchObject({ kind: "tooNew", title: "WinTestKit 99.0.0 is too new" });
    expect(newer.message).toBe("WinTestKit 99.0.0 in venv is newer than this extension supports. Update the extension, or choose another Python.");
    expect(newer.actions.map((action) => [action.label, action.command])).toEqual([["Update extension", "updateExtension"], ["Choose Python", "interpreter"]]);
    const mismatch = (await problemFor("0.4.0rc6", "0.1.0"))!;
    expect(mismatch).toMatchObject({ kind: "inspectorMismatch", message: "The inspector doesn't match WinTestKit in venv. Update the inspector, or choose another Python." });
    expect(mismatch.actions.map((action) => action.label)).toEqual(["Update inspector", "Choose Python"]);
    expect(mismatch.details).toContain("Inspector: 0.1.0");
    const unknown = (await problemFor("not-a-version"))!;
    expect(unknown.kind).toBe("unsupported");
    for (const problem of [missing, newer, mismatch, unknown]) plain(problem);
  });
  it("gives each kind a card title that says what to do next, and a pop-up wording only when it differs", async () => {
    const titles = {
      notInstalled: (await problemFor())!,
      tooNew: (await problemFor("99.0.0"))!,
      inspectorMismatch: (await problemFor("0.4.0rc6", "0.1.0"))!,
      unsupported: (await problemFor("not-a-version"))!,
      protocolNewer: compatibilityProblem(protocolCompatibility("0.4.0rc6", 2)!, { python: "venv", path: PATH }),
      protocolOther: compatibilityProblem(protocolCompatibility("0.4.0rc6", "x")!, { python: "venv", path: PATH }),
    };
    expect(Object.fromEntries(Object.entries(titles).map(([name, problem]) => [name, problem.cardTitle]))).toEqual({
      notInstalled: "Install WinTestKit",
      tooNew: "The extension needs an update",
      inspectorMismatch: "The inspector needs an update",
      unsupported: "WinTestKit can't be used",
      protocolNewer: "The extension needs an update",
      protocolOther: "WinTestKit needs a reinstall",
    });
    for (const problem of Object.values(titles)) expect(problem.notice).toBeUndefined();
  });
  it("covers a package the server could not talk to", () => {
    const newer = compatibilityProblem(protocolCompatibility("0.4.0rc6", 2)!, { python: "venv", path: PATH });
    expect(newer).toMatchObject({ kind: "protocol", title: "WinTestKit needs a newer extension" });
    expect(newer.actions.map((action) => action.label)).toEqual(["Update extension", "Choose Python"]);
    const other = compatibilityProblem(protocolCompatibility("0.4.0rc6", "x")!, { python: "venv", path: PATH });
    expect(other.actions.map((action) => action.label)).toEqual(["Reinstall WinTestKit", "Choose Python"]);
    expect(other.details).toEqual(expect.arrayContaining(["Extension protocol: 1", "Package protocol: unknown", `Interpreter: ${PATH}`]));
    plain(newer);
    plain(other);
  });
  it("names the Python by its environment, or says which one when it has no name", async () => {
    const health = await gatherHealth(probes("0.1.1rc1"));
    expect(setupProblem(health)!.message).toMatch(/^The selected Python has WinTestKit 0\.1\.1rc1/);
    expect(setupProblem(health, "pythoncore-3.14")!.message).toMatch(/^pythoncore-3\.14 has WinTestKit/);
  });
  it("offers a .venv before writing into a Python that other projects share", async () => {
    const health = await gatherHealth(probes());
    health.interpreter.shared = "Python 3.14";
    const missing = setupProblem(health, "Python314")!;
    expect(missing.message).toBe("Python 3.14 doesn't have WinTestKit yet, and your other projects may use it too. A .venv keeps WinTestKit inside this project.");
    expect(missing.actions.map((action) => [action.label, action.command])).toEqual([
      ["Create .venv for this project", "createVenv"], ["Install into Python 3.14 (shared)", "installPackage"], ["Choose Python", "interpreter"],
    ]);
    const old = await gatherHealth(probes("0.1.1rc1"));
    old.interpreter.shared = "Python 3.14";
    expect(setupProblem(old, "Python314")!.actions.map((action) => action.label)).toEqual([
      "Upgrade in Python 3.14 (shared)", "Create .venv for this project", "Choose Python",
    ]);
  });
  it("asks for a Python when none can be used", async () => {
    const none = (await problemFor(undefined, undefined, { interpreter: async () => undefined }))!;
    expect(none).toMatchObject({ kind: "noPython", title: "Choose Python" });
    expect(none.actions.map((action) => action.label)).toEqual(["Choose Python"]);
    const gone = (await problemFor("0.4.0rc6", undefined, { interpreterExists: () => false }))!;
    expect(gone.kind).toBe("noPython");
    expect(gone.message).not.toBe(none.message);
    expect(gone.details.join("\n")).toContain(PATH);
    plain(none);
    plain(gone);
  });
  it("has no problem when the package is usable", async () => {
    expect(await problemFor("0.4.0rc6", "0.4.0rc6")).toBeUndefined();
  });
  it("words an invalid setting with the same shape", () => {
    const fps = { key: "replay_fps", label: "Replay capture rate (FPS)", file: "wintestkit.local.yaml", kind: "notANumber" as const, line: 3, detail: 'replay_fps is "fast". Use a number.' };
    const problem = configurationSetupProblem(fps);
    expect(problem).toMatchObject({ kind: "invalidSetting", title: "replay_fps isn't valid", message: 'wintestkit.local.yaml, line 3: replay_fps is "fast". Use a number.', actions: [{ label: "Go to setting", command: "fixConfiguration" }] });
    expect(problem.notice).toBeUndefined();
    expect(problem.details).toEqual(["File: wintestkit.local.yaml", "Setting: replay_fps", "On the settings page: Replay capture rate (FPS)"]);
    // Moving the setting to another line doesn't make it a new problem.
    expect(configurationSetupProblem({ ...fps, line: 9 }).signature).toBe(problem.signature);
    // A setting that the page has no control for is corrected in its file.
    const unknown = { key: "timeot", label: "", file: "wintestkit.yaml", kind: "unknown" as const, line: 1, detail: "timeot is an unknown setting. Did you mean timeout?" };
    expect(configurationSetupProblem(unknown)).toMatchObject({ title: "timeot is an unknown setting", actions: [{ label: "Open YAML" }] });
    expect(configurationSetupProblem({ ...fps, file: "pyproject.toml" }).actions[0].label).toBe("Open TOML");
    // Several problems are listed together; the pop-up has the first one.
    const both = configurationSetupProblem({ ...fps, more: [unknown] });
    expect(both.message).toBe('The settings have 2 problems:\n\u2022 wintestkit.local.yaml, line 3: replay_fps is "fast". Use a number.\n\u2022 wintestkit.yaml, line 1: timeot is an unknown setting. Did you mean timeout?');
    expect(both.notice).toBe('wintestkit.local.yaml, line 3: replay_fps is "fast". Use a number. There is 1 more problem in the settings.');
    expect(both.signature).toBe(problem.signature);
    const parse = configurationSetupProblem({ key: "", label: "", file: "wintestkit.yaml", kind: "parseError", line: 2, column: 1, detail: "x" });
    expect(parse.actions[0].label).toBe("Open YAML");
  });
});

describe("one problem, every place that shows it", () => {
  /** The first setup (`completed: false`) shows the checklist; after it, the same problem is the setup box. */
  const contextFor = async (version: string | undefined, completed = false): Promise<TourContext> => {
    const health = await gatherHealth(probes(version));
    const tracker = new SetupTracker(["interpreter", "package"]);
    tracker.update(health);
    return {
      health, views: tracker.views(health), modeConfirmed: true, completed, closed: false,
      installing: false, launchMode: "per-test", appName: "demo", pythonName: "venv", launchedBefore: true,
    };
  };
  const tourFor = async (version: string | undefined) => planTour(await contextFor(version));
  const rowOf = (tour: ReturnType<typeof planTour>, step: string) => tour?.checklist?.rows.find((row) => row.step === step);

  it.each(["0.1.1rc1", "99.0.0", undefined])("the guide card, the error box and the strip agree for %s", async (version) => {
    const health = await gatherHealth(probes(version));
    const problem = setupProblem(health, "venv")!;
    const tour = await tourFor(version);
    expect(tour).toMatchObject({ step: "package" });
    const actions = problem.actions.map((action) => ({ id: action.command, label: action.label }));
    expect(rowOf(tour, "package")).toMatchObject({
      state: "open", title: problem.cardTitle, text: problem.message,
      problem: { actions, details: problem.details },
    });
    // The guide card carries everything, so the sidebar adds no second box that says it again.
    const model = buildTestAppModel({ trusted: true, tour, setupProblem: problem, project: { name: "project" }, state: { running: false, error: problem.message } });
    expect(model.message).toBeUndefined();
    // After the first setup there is no checklist: the box explains it in the same words, and the fix is the Python tile's.
    const after = await contextFor(version, true);
    expect(planTour(after)).toBeUndefined();
    const issue = setupIssue(after)!;
    const box = buildTestAppModel({ trusted: true, issue, setupProblem: problem, project: { name: "project" }, state: { running: false, error: problem.message } });
    expect(box.message).toMatchObject({ tone: problem.tone, text: problem.message, actions: [], details: problem.details });
    expect(box.tiles.map((tile) => tile.id)).not.toContain("refresh");
  });
  it("says the interpreter's path in Details only, and offers a retry for an install that failed", async () => {
    const health = await gatherHealth(probes("0.4.0rc6", "0.4.0rc6", { interpreter: async () => undefined }));
    const tracker = new SetupTracker(["interpreter", "package"]);
    tracker.update(health);
    const tour = planTour({
      health, views: tracker.views(health), modeConfirmed: true, completed: false, closed: false,
      installing: false, launchMode: "per-test", appName: "demo", pythonName: "venv", launchedBefore: true,
    });
    expect(tour).toMatchObject({ step: "interpreter" });
    expect(rowOf(tour, "interpreter")).toMatchObject({ problem: { actions: [{ id: "interpreter", label: "Choose Python" }], details: [expect.any(String)] } });
    expect(rowOf(tour, "interpreter")?.text).not.toContain("No Python interpreter is selected");
    const failed = planTour({
      health: await gatherHealth(probes("0.1.1rc1")), views: { interpreter: "ok", package: "attention" } as never, modeConfirmed: true,
      completed: false, closed: false, installing: false, launchMode: "per-test", appName: "demo", pythonName: "venv", installError: "no network",
      launchedBefore: true,
    });
    const retry = rowOf(failed, "package");
    expect(failed).toMatchObject({ step: "package" });
    expect(retry).toMatchObject({ text: expect.stringContaining("couldn't be installed"), details: ["no network"] });
    expect(retry?.problem).toBeUndefined();
  });
  it("never says a package that is installed but too old is missing", async () => {
    const text = rowOf(await tourFor("0.1.1rc1"), "package")?.text;
    expect(text).toContain("has WinTestKit 0.1.1rc1");
    expect(text).not.toMatch(/does not have|doesn't have/);
    expect(text).not.toContain("Click Install");
  });
  it("draws the buttons and the Details fold in the sidebar", () => {
    const script = readFileSync("media/setup/setup.js", "utf8");
    expect(script).toContain("message.actions");
    expect(script).toContain("message.details");
    expect(script).toContain('el("summary", "", "Details")');
  });
  it("draws a problem's actions as buttons: the first primary, the rest secondary, in the box and on the card", () => {
    const script = readFileSync("media/setup/setup.js", "utf8");
    const styles = readFileSync("media/setup/setup.css", "utf8");
    expect(script).toContain('primary ? "primary" : "secondary"');
    expect(script).toContain("message.actions.forEach((action, index) => buttons.append(problemButton(action, index === 0)))");
    expect(script).toContain("row.problem?.actions.forEach((action, index) => actions.append(problemButton(action, index === 0)))");
    expect(script).toContain('fold("check-details", "row:" + row.step)');
    expect(styles).toContain(".hint .hint-actions .primary");
    expect(styles).toContain("var(--vscode-button-secondaryBackground");
  });
  it("colours the complete tile group for errors and warnings", () => {
    const script = readFileSync("media/setup/setup.js", "utf8");
    const styles = readFileSync("media/setup/setup.css", "utf8");
    expect(script).toContain('["missing", "error", "outdated"].includes(spec.strip?.state)');
    expect(styles).toContain('.tile-group[data-state="outdated"] { --problem-color: var(--warn); }');
    expect(styles).toMatch(/\.tile-group\[data-state="error"\][\s\S]*?border: 1px solid var\(--problem-color\)/);
  });
  it("lets a problem strip wrap, with its button under the title, and keeps the other strips on one line", () => {
    const script = readFileSync("media/setup/setup.js", "utf8");
    const styles = readFileSync("media/setup/setup.css", "utf8");
    expect(script).toContain('if (spec.state === "missing" || spec.state === "error") node.classList.add("stacked")');
    expect(script).toContain('el("button", "strip-action", spec.action.label)');
    expect(styles).toMatch(/\.strip\.stacked \.strip-action \{[^}]*margin-left: 20px/);
    expect(styles).toMatch(/\.strip\.stacked \.strip-text \{[^}]*white-space: normal/);
    expect(styles).toMatch(/\.strip-text \{[^}]*white-space: nowrap/);
  });
  it("gives the closed guide's blocked view the same message and details, and leaves the buttons to the Python tile", async () => {
    const problem = (await problemFor("0.1.1rc1"))!;
    const model = buildTestAppModel({ trusted: true, blocker: { title: "The wintestkit package", detail: problem.message }, setupProblem: problem });
    expect(model.kind).toBe("blocked");
    expect(model.message).toMatchObject({ tone: "error", text: problem.message, details: problem.details });
    expect(model.message?.actions).toBeUndefined();
  });
  it("replaces a raw server error with the problem when there is one", async () => {
    const problem = (await problemFor("0.1.1rc1"))!;
    const model = buildTestAppModel({
      trusted: true, project: { name: "project" }, setupProblem: problem,
      state: { running: false, error: "CompatibilityError: ... Selected interpreter: C:/env/python.exe" },
    });
    expect(model.message?.text).toBe(problem.message);
    expect(JSON.stringify(model)).not.toContain("Selected interpreter");
  });
  it("shows an invalid setting from the same object", () => {
    const configuration = { key: "replay_fps", label: "Replay capture rate", file: "wintestkit.local.yaml", kind: "notANumber" as const, detail: "bad" };
    const model = buildTestAppModel({ trusted: true, configurationProblem: configuration });
    expect(model.message).toMatchObject({ text: configurationSetupProblem(configuration).message, details: configurationSetupProblem(configuration).details });
    // No tile fixes a setting, so its button stays in the box.
    expect(model.message?.actions).toEqual([{ id: "fixConfiguration", label: "Go to setting" }]);
  });
});
