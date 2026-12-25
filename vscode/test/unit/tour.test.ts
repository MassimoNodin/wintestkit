import { describe, expect, it } from "vitest";
import { gatherHealth, type HealthProbes, type StepId } from "../../src/setup/health";
import {
  firstOpenStep,
  planTour,
  setupIssue,
  SETUP_STEPS,
  EXTRA_STEPS,
  TOUR_ACTIONS,
  type ChecklistRow,
  type TourContext,
  type TourView,
} from "../../src/setup/tour";
import { SetupTracker } from "../../src/setup/tracker";

const probes = (overrides: Partial<HealthProbes> = {}): HealthProbes => ({
  interpreter: async () => "C:/py/python.exe",
  interpreterExists: () => true,
  packageInfo: async () => ({ installed: true, version: "0.4.0" }),
  doctor: async () => [],
  project: async () => ({ name: "demo", config: { "app.path": "C:/Apps/Demo.exe" } }),
  appRunning: () => true,
  ...overrides,
});

/** A tour context from the same checks the monitor runs. */
async function context(
  overrides: Partial<HealthProbes> = {},
  extra: Partial<TourContext> = {},
  passed: StepId[] = [],
): Promise<TourContext> {
  const health = await gatherHealth(probes(overrides));
  const tracker = new SetupTracker(passed);
  tracker.update(health);
  return {
    health,
    views: tracker.views(health),
    modeConfirmed: false,
    completed: false,
    closed: false,
    installing: false,
    launchMode: "per-test",
    launchFile: "wintestkit.yaml",
    appName: "demo",
    pythonName: ".venv",
    pythonVersion: "3.13.5",
    launchedBefore: false,
    ...extra,
  };
}
const nothing: Partial<HealthProbes> = {
  interpreter: async () => undefined,
  project: async () => undefined,
};

/** The checklist of a view that has one. */
const rowsOf = (view: TourView | undefined): ChecklistRow[] => view?.checklist?.rows ?? [];
const rowFor = (view: TourView | undefined, step: ChecklistRow["step"]): ChecklistRow => rowsOf(view).find((row) => row.step === step)!;
const states = (view: TourView | undefined) => rowsOf(view).map((row) => row.state);
const ids = (row: ChecklistRow) => row.buttons.map((button) => button.id);
const allPassed: StepId[] = ["interpreter", "package", "machine", "project", "app", "launch"];

describe("the setup checklist", () => {
  it("is one card with a row for each of the seven steps and a count of the ones done", async () => {
    const view = planTour(await context(nothing));
    expect(view).toMatchObject({ phase: "setup", step: "interpreter", kind: "todo", checklist: { title: "Set up WinTestKit", done: 0, total: 7 } });
    expect(rowsOf(view).map((row) => row.label)).toEqual([
      "Python", "WinTestKit", "This machine can run UI tests", "Project", "Application", "Testing tab runs", "First launch",
    ]);
    expect(rowsOf(view).map((row) => row.step)).toEqual([...SETUP_STEPS]);
  });

  it("collapses a passed step to a tick and its short value", async () => {
    const view = planTour(await context({}, { modeConfirmed: false }));
    expect(states(view)).toEqual(["done", "done", "done", "done", "done", "open", "done"]);
    expect(view?.checklist?.done).toBe(6);
    expect(rowsOf(view).filter((row) => row.state === "done").map((row) => [row.step, row.value])).toEqual([
      ["interpreter", ".venv \u00b7 3.13.5"],
      ["package", "0.4.0"],
      ["machine", undefined],
      ["project", "demo"],
      ["app", "demo"],
      ["launch", "Running"],
    ]);
    // A step that passed has no explanation and no buttons.
    for (const row of rowsOf(view).filter((entry) => entry.state === "done")) {
      expect(row.text).toBeUndefined();
      expect(row.buttons).toEqual([]);
    }
  });

  it("expands only the first step not done; later steps wait with an empty circle", async () => {
    const view = planTour(await context(nothing));
    expect(states(view)).toEqual(["open", "waiting", "waiting", "waiting", "waiting", "waiting", "waiting"]);
    for (const row of rowsOf(view).filter((entry) => entry.state === "waiting")) {
      expect(row.text).toBeUndefined();
      expect(row.buttons).toEqual([]);
    }
    // A later step that is done still shows its tick while an earlier one is open.
    const gone = planTour(await context({ packageInfo: async () => ({ installed: false }) }, { modeConfirmed: true }));
    expect(gone?.step).toBe("package");
    expect(states(gone)).toEqual(["done", "open", "waiting", "done", "done", "done", "done"]);
    expect(firstOpenStep(await context({ packageInfo: async () => ({ installed: false }) }))).toBe("package");
  });

  it("takes the words of a Python or package problem: same title, message, buttons and details", async () => {
    const python = rowFor(planTour(await context(nothing)), "interpreter");
    expect(python).toMatchObject({ state: "open", title: "Choose Python", text: "WinTestKit needs a Python to run your tests. Choose one to continue." });
    expect(python.problem?.actions.map((action) => action.label)).toEqual(["Choose Python"]);
    expect(python.problem?.details.length).toBeGreaterThan(0);
    const missing = rowFor(planTour(await context({ packageInfo: async () => ({ installed: false }), project: async () => undefined })), "package");
    expect(missing).toMatchObject({ title: "Install WinTestKit", text: ".venv doesn't have WinTestKit yet. Install it, or choose another Python." });
    expect(missing.problem?.actions.map((action) => [action.id, action.label])).toEqual([
      ["installPackage", "Install WinTestKit"], ["interpreter", "Choose Python"],
    ]);
    expect(missing.buttons).toEqual([]);
  });

  it("shows an install in progress, and one that failed with its reason in Details", async () => {
    const missing = { packageInfo: async () => ({ installed: false }), project: async () => undefined };
    const installing = rowFor(planTour(await context(missing, { installing: true })), "package");
    expect(installing.text).toContain("being installed");
    expect(installing.buttons).toEqual([expect.objectContaining({ id: "installPackage", disabled: true, busy: true })]);
    const venv = rowFor(planTour(await context(missing, { installing: true, creatingVenv: true })), "package");
    expect(venv?.buttons).toMatchObject([{ id: "createVenv", busy: true, disabled: true }]);
    const venvFailed = rowFor(planTour(await context(missing, { installError: "no venv", creatingVenv: true })), "package");
    expect(venvFailed?.text).toBe("The .venv couldn't be created. Try again, or choose another Python.");
    expect(venvFailed?.buttons[0]).toMatchObject({ id: "createVenv", label: "Try again" });
    // Installed, and the checks still have the old answer: Install isn't offered a second time.
    const checking = rowFor(planTour(await context(missing, { checkingInstall: true })), "package");
    expect(checking.text).toBe("WinTestKit is installed. Checking that it works\u2026");
    expect(checking.buttons).toEqual([{ id: "installPackage", label: "Checking\u2026", primary: true, disabled: true, busy: true }]);
    const failed = planTour(await context(missing, { installError: "no network" }));
    expect(failed?.kind).toBe("attention");
    expect(rowFor(failed, "package")).toMatchObject({ attention: true, details: ["no network"] });
    expect(ids(rowFor(failed, "package"))).toEqual(["installPackage", "pickInterpreter"]);
    expect(rowFor(failed, "package").text).not.toContain("no network");
  });

  it("explains a machine check that failed, with the technical line in Details", async () => {
    const view = planTour(await context({ doctor: async () => [{ id: "desktop_unlocked", title: "x", status: "fail", detail: "locked" }] }));
    expect(view).toMatchObject({ step: "machine", kind: "attention" });
    expect(rowFor(view, "machine")).toMatchObject({ state: "open", attention: true, details: ["locked"] });
    expect(ids(rowFor(view, "machine"))).toEqual(["showDetails", "recheck"]);
    expect(rowFor(view, "machine").text).not.toContain("locked");
  });

  it("offers Initialize project for a missing project, and Browse / Pick a running app for the application", async () => {
    const project = rowFor(planTour(await context({ project: async () => undefined })), "project");
    expect(project).toMatchObject({ state: "open" });
    expect(ids(project)).toEqual(["initProject"]);
    const noApp = planTour(await context({ project: async () => ({ name: "d", config: {} }) }));
    const app = rowFor(noApp, "app");
    expect(app).toMatchObject({ state: "open", text: "Which app do your tests drive?" });
    expect(app.buttons.map((button) => button.label)).toEqual(["Browse for .exe", "Pick a running app"]);
    expect(ids(app)).toEqual(["browseApp", "pickRunningApp"]);
  });

  it("says the chosen app can't be found only when one is chosen", async () => {
    // The step passed before, for example with another project: there is still nothing to find.
    const none = { project: async () => ({ name: "d", config: {} }) };
    expect(rowFor(planTour(await context(none, {}, allPassed)), "app")).toMatchObject({ attention: false, text: "Which app do your tests drive?", details: undefined });
    expect(setupIssue(await context(none, { completed: true, modeConfirmed: true }, allPassed))).toMatchObject({ step: "app", tone: "warn", text: "Which app do your tests drive?" });
    const gone = { doctor: async () => [{ id: "app_path", title: "App", status: "fail" as const, detail: "C:/Apps/Demo.exe doesn't exist" }] };
    expect(rowFor(planTour(await context(gone, {}, allPassed)), "app")).toMatchObject({
      attention: true, text: "The app chosen for this project can't be found. Choose it again.", details: ["C:/Apps/Demo.exe doesn't exist"],
    });
  });

  it("promises that nothing runs only until the app runs", async () => {
    expect(planTour(await context(nothing))?.checklist?.note).toBe("Nothing runs until you launch.");
    expect(planTour(await context({}, { modeConfirmed: false }))?.checklist?.note).toBeUndefined();
  });

  it("accepts a launch mode that is already set: it says so in plain words and Continue takes it", async () => {
    const fresh = planTour(await context({}, { launchFile: "wintestkit.yaml" }));
    expect(fresh?.step).toBe("mode");
    expect(rowFor(fresh, "mode")).toMatchObject({
      state: "open", text: "Testing tab runs: Start a fresh copy for each test",
    });
    expect(rowFor(fresh, "mode").buttons).toEqual([
      { id: "confirmMode", label: "Continue", primary: true },
      { id: "modeAttach", label: "Use the running app instead" },
    ]);
    const attach = rowFor(planTour(await context({}, { launchMode: "attach", launchFile: "wintestkit.local.yaml" })), "mode");
    expect(attach).toMatchObject({ text: "Testing tab runs: Use the running app" });
    expect(attach.buttons).toEqual([
      { id: "confirmMode", label: "Continue", primary: true },
      { id: "modePerTest", label: "Start a fresh copy instead" },
    ]);
  });

  it("asks which launch mode only when none is set", async () => {
    const view = planTour(await context({}, { launchFile: undefined }));
    expect(rowFor(view, "mode")).toMatchObject({ state: "open", text: "Testing tab runs: Start a fresh copy for each test" });
    expect(rowFor(view, "mode").note).toBeUndefined();
    expect(ids(rowFor(view, "mode"))).toEqual(["confirmMode", "modeAttach"]);
  });

  it("moves past the mode step once it is accepted", async () => {
    const view = planTour(await context({}, { modeConfirmed: true }));
    expect(rowFor(view, "mode")).toMatchObject({ state: "done", value: "Start a fresh copy for each test" });
    expect(rowFor(planTour(await context({}, { modeConfirmed: true, launchMode: "attach" })), "mode").value).toBe("Use the running app");
  });

  it("asks to launch only when the user presses the button; attach mode just waits for the app", async () => {
    const stopped = { appRunning: () => false };
    const launch = rowFor(planTour(await context(stopped, { modeConfirmed: true })), "launch");
    expect(launch).toMatchObject({ state: "open", text: "Launch demo once to check that WinTestKit can see it." });
    expect(launch.buttons).toEqual([{ id: "launch", label: "Launch demo", primary: true }]);
    const attach = rowFor(planTour(await context(stopped, { modeConfirmed: true, launchMode: "attach" })), "launch");
    expect(attach.text).toBe("Start demo yourself. WinTestKit will notice it.");
    expect(ids(attach)).toEqual(["recheck"]);
    const elevated = planTour(await context({ doctor: async () => [{ id: "elevation", title: "x", status: "fail", detail: "pid 5 is elevated" }] }, { modeConfirmed: true }));
    expect(elevated?.kind).toBe("attention");
    expect(rowFor(elevated, "launch")).toMatchObject({ attention: true, details: ["pid 5 is elevated"] });
    expect(rowFor(elevated, "launch").text).toContain("administrator");
    expect(rowFor(elevated, "launch").text).not.toContain("pid 5");
  });

  it("ends with the last row: You're set up, 7 of 7, and what to do next", async () => {
    const running = planTour(await context({}, { modeConfirmed: true }));
    expect(running).toMatchObject({ step: "complete", kind: "done", checklist: { done: 7, total: 7 } });
    expect(states(running)).toEqual(Array(7).fill("done"));
    expect(rowFor(running, "launch")).toMatchObject({ label: "You're set up", value: "7 of 7", text: "demo is running. What next?" });
    expect(rowFor(running, "launch").buttons).toEqual([
      { id: "inspectApp", label: "Inspect the app", primary: true },
      { id: "openTests", label: "Open tests" },
      { id: "close", label: "Hide guide" },
    ]);
    expect(running?.checklist?.note).toBeUndefined();
    // The application ran once and was closed since: nothing is left to do, and the card says so.
    const closed = planTour(await context({ appRunning: () => false }, { modeConfirmed: true, launchedBefore: true }));
    expect(closed?.step).toBe("complete");
    expect(rowFor(closed, "launch")).toMatchObject({ label: "You're set up", text: "demo isn't running yet." });
    expect(ids(rowFor(closed, "launch"))).toEqual(["inspectApp", "openTests", "close"]);
  });

  it("does not hand over to the Spy tour by itself, and never pairs a button with an automatic launch", async () => {
    const view = planTour(await context({}, { modeConfirmed: true }));
    expect(view?.phase).toBe("setup");
    expect(view?.buttons).toEqual([]);
    expect(TOUR_ACTIONS as readonly string[]).not.toContain("continueExtras");
    // Without a click nothing launches: the plan is only data, and the only launch is a button the user presses.
    const offered = rowsOf(planTour(await context({ appRunning: () => false }, { modeConfirmed: true }))).flatMap(ids);
    expect(offered).toEqual(["launch"]);
  });

  it("has no steps of its own once it is closed", async () => {
    expect(planTour(await context(nothing, { closed: true }))).toBeUndefined();
  });

  it("starts at the checklist even when the whole test stack is healthy: the mode is accepted once", async () => {
    const ready = await context({}, { modeConfirmed: false });
    expect(firstOpenStep(ready)).toBe("mode");
    expect(planTour(ready)?.step).toBe("mode");
  });
});

describe("the Spy tour", () => {
  it("introduces each main feature in the extra tutorial, ending with tests", async () => {
    const base = await context({}, { modeConfirmed: true });
    const spy = planTour({ ...base, extra: "spy" });
    expect(spy).toMatchObject({ step: "spy", phase: "extras", lit: ["spy"], progress: { index: 1, total: EXTRA_STEPS.length } });
    expect(spy?.buttons.map((button) => button.id)).toEqual(["next"]);
    expect(spy?.text).toContain("work again when you finish or close it");
    const test = planTour({ ...base, extra: "test" });
    expect(test).toMatchObject({ step: "test", progress: { index: EXTRA_STEPS.length, total: EXTRA_STEPS.length } });
    expect(test?.buttons.map((button) => button.id)).toEqual(["finish"]);
    expect(test?.text).toContain("Test Target in the WinTestKit sidebar then shows the result");
    expect(test?.text).toContain("Testing tab ($(beaker))");
    for (const [index, extra] of EXTRA_STEPS.entries()) {
      const view = planTour({ ...base, extra });
      expect(view).toMatchObject({ step: extra, phase: "extras", progress: { index: index + 1, total: EXTRA_STEPS.length } });
      expect(view?.text.length).toBeGreaterThan(40);
      expect(view?.text.length).toBeLessThanOrEqual(280);
      expect(view?.text).not.toMatch(/—|After the tutorial/i);
      expect(view?.buttons.map((button) => button.id)).toEqual([extra === "test" ? "finish" : "next"]);
    }
  });

  it("follows the eight-step visual sequence with separate selection and properties", async () => {
    const base = await context({}, { modeConfirmed: true });
    const expected = [
      ["spy", "Meet Spy", undefined],
      ["spyPick", "Pick a control", "pick"],
      ["spyBrowse", "Explore Objects", "tree-pane"],
      ["spySelection", "Confirm your selection", "selection-summary"],
      ["spyDefinitions", "Find existing definitions", "definitions-group"],
      ["spyLocators", "Create a locator", "locator-panel"],
      ["spyProperties", "Inspect Properties", "properties-pane"],
      ["test", "Run your tests", undefined],
    ] as const;
    expect(EXTRA_STEPS).toEqual(expected.map(([step]) => step));
    for (const [extra, title, spyTarget] of expected) {
      const view = planTour({ ...base, extra });
      expect(view?.title).toBe(title);
      expect(view?.spyTarget).toBe(spyTarget);
    }
    // Spy's controls are off during the tour, so no card tells the user to use one.
    for (const extra of EXTRA_STEPS) expect(planTour({ ...base, extra })?.text).not.toMatch(/(?:^|[.!] )(?:Click|Expand|Select|Press|Use|Open|Check) /);
  });


  it("only offers actions the sidebar accepts", async () => {
    const offered = new Set<string>();
    for (const probe of [nothing, { project: async () => undefined }, {}, { appRunning: () => false }])
      for (const extra of [{}, { modeConfirmed: true }, { installing: true }, { launchFile: undefined }, { launchMode: "attach" }, { installError: "x" }])
        for (const view of [planTour(await context(probe, extra))])
          rowsOf(view).flatMap(ids).forEach((id) => offered.add(id));
    for (const extra of ["spy", "test"] as const)
      planTour({ ...(await context({}, { modeConfirmed: true })), extra })?.buttons.forEach((button) => offered.add(button.id));
    for (const id of offered) expect(TOUR_ACTIONS as readonly string[]).toContain(id);
    expect(SETUP_STEPS).toHaveLength(7);
  });
});

describe("a step that stopped working after setup", () => {
  const after = { completed: true, modeConfirmed: true, launchedBefore: true };

  it("never brings the checklist back: the setup box shows the step instead", async () => {
    const done = await context({ appRunning: () => false }, after, allPassed);
    // A stopped application is normal once setup is done.
    expect(planTour(done)).toBeUndefined();
    expect(setupIssue(done)).toBeUndefined();
    const broken = await context({ packageInfo: async () => ({ installed: false }) }, after, allPassed);
    expect(planTour(broken)).toBeUndefined();
    expect(firstOpenStep(broken)).toBe("package");
    expect(setupIssue(broken)).toEqual({
      step: "package",
      tone: "warn",
      text: ".venv doesn't have WinTestKit yet. Install it, or choose another Python.",
      // Install is on the Python tile's strip, and the tile itself chooses another Python.
      actions: [],
      details: expect.arrayContaining(["Interpreter: C:/py/python.exe"]),
    });
  });

  it("shows a removed Python in the box with the checklist's words", async () => {
    const gone = await context(nothing, after, allPassed);
    expect(planTour(gone)).toBeUndefined();
    expect(setupIssue(gone)).toMatchObject({
      step: "interpreter",
      text: "WinTestKit needs a Python to run your tests. Choose one to continue.",
      actions: [],
    });
  });

  it("words every other step like its checklist row, with the row's buttons unless a tile has them", async () => {
    const machine = await context({ doctor: async () => [{ id: "desktop_unlocked", title: "Desktop", status: "fail", detail: "The desktop is locked." }] }, after, allPassed);
    expect(setupIssue(machine)).toMatchObject({
      step: "machine", tone: "error", details: ["The desktop is locked."],
      actions: [{ id: "showDetails", label: "See what failed", tour: true }, { id: "recheck", label: "Check again", tour: true }],
    });
    const project = await context({ project: async () => undefined }, after, allPassed);
    expect(setupIssue(project)).toMatchObject({ step: "project", tone: "error", actions: [{ id: "initProject", label: "Initialize project", tour: true }] });
    const app = await context({ doctor: async () => [{ id: "app_path", title: "App", status: "fail", detail: "Demo.exe not found." }] }, after, allPassed);
    // The app tile chooses the app again.
    expect(setupIssue(app)).toMatchObject({ step: "app", actions: [] });
    const elevated = await context({ doctor: async () => [{ id: "elevation", title: "Elevation", status: "fail", detail: "Elevated." }] }, after, allPassed);
    expect(setupIssue(elevated)).toMatchObject({ step: "launch", actions: [{ id: "recheck", label: "Check again", tour: true }] });
  });

  it("never says the package is missing while it installs, and says when the install failed", async () => {
    const missing = { packageInfo: async () => ({ installed: false }) };
    expect(setupIssue(await context(missing, { ...after, installing: true }, allPassed))).toMatchObject({
      text: "WinTestKit is being installed. This can take a minute.",
      // The Python tile's strip spins instead.
      actions: [],
    });
    expect(setupIssue(await context(missing, { ...after, installError: "pip failed" }, allPassed))).toMatchObject({
      tone: "error", text: "WinTestKit couldn't be installed. Try again, or choose another Python.", details: ["pip failed"], actions: [],
    });
  });

  it("leaves a step that was never done alone unless WinTestKit cannot work without it", async () => {
    // Skipped before choosing an application: the Choose app tile is enough.
    const skipped = await context({ project: async () => ({ name: "demo", config: {} }) }, { completed: true });
    expect(setupIssue(skipped)).toBeUndefined();
    // Skipped before creating the project: nothing works without one.
    expect(setupIssue(await context({ project: async () => undefined }, { completed: true }))).toMatchObject({ step: "project", tone: "warn" });
  });

  it("comes back as the whole checklist when the user opens it again", async () => {
    const broken = await context({ packageInfo: async () => ({ installed: false }) }, { ...after, reopened: true }, allPassed);
    const view = planTour(broken);
    expect(view).toMatchObject({ step: "package", phase: "setup", kind: "attention" });
    expect(states(view)).toEqual(["done", "open", "waiting", "done", "done", "done", "done"]);
    const healthy = planTour(await context({}, { ...after, reopened: true }, allPassed));
    expect(healthy?.step).toBe("complete");
  });
});
