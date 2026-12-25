import { EXTENSION_VERSION, PROTOCOL_VERSION, PYTHON_MINIMUM, PYTHON_SPECIFIER, type CompatibilityIssue } from "../compatibility";
import type { ConfigurationProblem } from "../settings/files";
import type { Health } from "./health";

/** What a setup problem's button does. The sidebar, the status bar and the pop-up each run it their own way. */
export type SetupActionId = "installPackage" | "createVenv" | "updateExtension" | "interpreter" | "fixConfiguration";

export interface SetupAction {
  label: string;
  command: SetupActionId;
  args?: unknown[];
}

export interface SetupProblem {
  kind: "noPython" | "notInstalled" | "tooOld" | "tooNew" | "inspectorMismatch" | "protocol" | "unsupported" | "invalidSetting";
  /** Names this problem apart from its project, so that it is shown once until it is solved. */
  signature: string;
  /** Short: it fits on one line of the package strip. */
  title: string;
  /** The guide card's title: what to do next, rather than what is wrong. */
  cardTitle: string;
  /** One or two plain sentences: no version ranges, no paths. */
  message: string;
  /** What the one-time pop-up says, when it needs other words than `message`. */
  notice?: string;
  tone: "warn" | "error";
  /** The first one is the repair; the labels are short enough to sit side by side. */
  actions: SetupAction[];
  /** Versions, the required range, the inspector and the interpreter path: for the Details fold and the log. */
  details: string[];
}

const CHOOSE_PYTHON: SetupAction = { label: "Choose Python", command: "interpreter" };

/** Whether a setting problem is corrected in its file: it can't be read, or the settings page has no control for it. */
export function correctedInFile(problem: ConfigurationProblem): boolean {
  return problem.kind === "parseError" || !problem.label || problem.file.endsWith(".toml");
}

/** What is wrong with one setting: where it is, its value, and what to write instead. */
export function configurationProblemMessage(problem: ConfigurationProblem): string {
  return `${problem.file}${problem.line ? `, line ${problem.line}` : ""}: ${problem.detail}`;
}

/** Everything that is wrong in the project's settings, so that it can be corrected in one go. */
export function configurationSetupProblem(problem: ConfigurationProblem): SetupProblem {
  const all = [problem, ...(problem.more ?? [])];
  const others = all.length - 1;
  const title = problem.kind === "parseError" ? `${problem.file} can't be read` : problem.kind === "unknown" ? `${problem.key} is an unknown setting` : `${problem.key} isn't valid`;
  return {
    kind: "invalidSetting",
    // Without the line: moving the setting doesn't make it another problem.
    signature: ["invalidSetting", problem.file, problem.key, problem.detail].join("|"),
    title,
    cardTitle: title,
    message: others
      ? `The settings have ${all.length} problems:\n${all.map((each) => `\u2022 ${configurationProblemMessage(each)}`).join("\n")}`
      : configurationProblemMessage(problem),
    notice: others
      ? `${configurationProblemMessage(problem)} There ${others === 1 ? "is 1 more problem" : `are ${others} more problems`} in the settings.`
      : undefined,
    tone: "error",
    actions: [{ label: correctedInFile(problem) ? `Open ${problem.file.endsWith(".toml") ? "TOML" : "YAML"}` : "Go to setting", command: "fixConfiguration" }],
    details: all.flatMap((each) => [
      `File: ${each.file}`,
      ...(each.key ? [`Setting: ${each.key}`] : []),
      ...(each.key && each.label ? [`On the settings page: ${each.label}`] : []),
    ]),
  };
}

interface Where {
  /** The environment name the package strip shows, such as `venv` or `pythoncore-3.14`; never a path. */
  python?: string;
  /** The interpreter's path: details only. */
  path: string;
  /** Set when other projects use this Python too: what to call it, such as `Python 3.14`. */
  shared?: string;
}

const CREATE_VENV: SetupAction = { label: "Create .venv for this project", command: "createVenv" };

const named = (python?: string) => python || "the selected Python";
/** The environment name, as it starts a sentence. */
const subject = (python?: string) => python || "The selected Python";

function packageDetails(where: Where, version?: string, inspectorVersion?: string): string[] {
  return [
    `Extension ${EXTENSION_VERSION} needs wintestkit ${PYTHON_SPECIFIER.replace(",", ", ")}`,
    `Installed: ${version ? "wintestkit " + version : "wintestkit is not installed"}`,
    `Inspector: ${inspectorVersion || "not installed"}`,
    `Interpreter: ${where.path}`,
  ];
}

/** The problem for an installed package the extension cannot use. */
export function compatibilityProblem(issue: CompatibilityIssue, where: Where): SetupProblem {
  const python = named(where.python);
  const version = issue.version ?? "";
  const shown = version || "(unknown version)";
  const details = packageDetails(where, issue.version, issue.inspectorVersion);
  const signature = (kind: SetupProblem["kind"]) => `${kind}|${where.path}`;
  if (issue.kind === "protocol") {
    const reported = typeof issue.reportedProtocol === "number" ? String(issue.reportedProtocol) : "unknown";
    const protocolDetails = [...details, `Extension protocol: ${PROTOCOL_VERSION}`, `Package protocol: ${reported}`];
    return issue.updateExtension
      ? {
          kind: "protocol", signature: signature("protocol"), tone: "error", title: "WinTestKit needs a newer extension", cardTitle: "The extension needs an update",
          message: `WinTestKit ${shown} in ${python} is newer than this extension supports. Update the extension, or choose another Python.`,
          actions: [{ label: "Update extension", command: "updateExtension" }, CHOOSE_PYTHON], details: protocolDetails,
        }
      : {
          kind: "protocol", signature: signature("protocol"), tone: "error", title: "WinTestKit doesn't match this extension", cardTitle: "WinTestKit needs a reinstall",
          message: `WinTestKit ${shown} in ${python} doesn't work with this extension. Reinstall it, or choose another Python.`,
          actions: [{ label: "Reinstall WinTestKit", command: "installPackage" }, CHOOSE_PYTHON], details: protocolDetails,
        };
  }
  if (issue.kind === "newer")
    return {
      kind: "tooNew", signature: signature("tooNew"), tone: "error", title: `WinTestKit ${shown} is too new`, cardTitle: "The extension needs an update",
      message: `WinTestKit ${shown} in ${python} is newer than this extension supports. Update the extension, or choose another Python.`,
      actions: [{ label: "Update extension", command: "updateExtension" }, CHOOSE_PYTHON], details,
    };
  if (issue.kind === "older" && issue.inspector)
    return {
      kind: "inspectorMismatch", signature: signature("inspectorMismatch"), tone: "error", title: "The inspector needs an update", cardTitle: "The inspector needs an update",
      message: `The inspector doesn't match WinTestKit in ${python}. Update the inspector, or choose another Python.`,
      actions: [{ label: "Update inspector", command: "installPackage" }, CHOOSE_PYTHON], details,
    };
  if (issue.kind === "older")
    return {
      kind: "tooOld", signature: signature("tooOld"), tone: "error", title: `WinTestKit ${shown} is too old`, cardTitle: "WinTestKit needs an upgrade",
      message: `${subject(where.python)} has WinTestKit ${shown}, which this extension can't use. Upgrade it to ${PYTHON_MINIMUM}, or choose another Python.`,
      notice: `WinTestKit ${shown} in ${python} is too old for this extension. Upgrade it, or choose another Python.`,
      // A shared Python that has WinTestKit was chosen for it, so the upgrade stays the first button.
      actions: where.shared
        ? [{ label: `Upgrade in ${where.shared} (shared)`, command: "installPackage" }, CREATE_VENV, CHOOSE_PYTHON]
        : [{ label: "Upgrade WinTestKit", command: "installPackage" }, CHOOSE_PYTHON],
      details,
    };
  return {
    kind: "unsupported", signature: signature("unsupported"), tone: "error", title: version ? `WinTestKit ${version} can't be used` : "WinTestKit can't be used", cardTitle: "WinTestKit can't be used",
    message: `The WinTestKit in ${python} can't be used by this extension. Install a compatible version, or choose another Python.`,
    actions: [{ label: "Install WinTestKit", command: "installPackage" }, CHOOSE_PYTHON], details,
  };
}

/** The problem for a Python that has no WinTestKit at all. */
export function notInstalledProblem(where: Where, inspectorVersion?: string): SetupProblem {
  return {
    kind: "notInstalled", signature: `notInstalled|${where.path}`, tone: "warn", title: "WinTestKit isn't installed", cardTitle: "Install WinTestKit",
    message: where.shared
      ? `${where.shared} doesn't have WinTestKit yet, and your other projects may use it too. A .venv keeps WinTestKit inside this project.`
      : `${subject(where.python)} doesn't have WinTestKit yet. Install it, or choose another Python.`,
    actions: where.shared
      ? [CREATE_VENV, { label: `Install into ${where.shared} (shared)`, command: "installPackage" }, CHOOSE_PYTHON]
      : [{ label: "Install WinTestKit", command: "installPackage" }, CHOOSE_PYTHON],
    details: packageDetails(where, undefined, inspectorVersion),
  };
}

/** The problem when no usable Python is selected. */
export function noPythonProblem(gone: boolean, detail: string): SetupProblem {
  return {
    kind: "noPython", signature: "noPython", tone: "warn", title: "Choose Python", cardTitle: "Choose Python",
    message: gone
      ? "The Python WinTestKit was using is gone. Choose one again."
      : "WinTestKit needs a Python to run your tests. Choose one to continue.",
    actions: [CHOOSE_PYTHON], details: [detail],
  };
}

/** Describes a Python setup failure once, for every place that shows it. */
export function setupProblem(health: Health, pythonName?: string): SetupProblem | undefined {
  const interpreter = health.interpreter;
  if (interpreter.state !== "ok") return noPythonProblem(/no longer exists/.test(interpreter.detail), interpreter.detail);
  const where = { python: pythonName, path: interpreter.detail, shared: interpreter.shared };
  const pkg = health.package;
  if (pkg.state === "ok") return undefined;
  if (pkg.issue) return compatibilityProblem(pkg.issue, where);
  return notInstalledProblem(where, pkg.inspectorVersion);
}
