import policy from "./compatibility.json";
import type { SetupProblem } from "./setup/problem";

export const EXTENSION_VERSION = policy.extensionVersion;
export const PROTOCOL_VERSION = policy.protocolVersion;
export const ALLOW_PRERELEASE = (policy as { channel?: string }).channel === "prerelease";
export const PYTHON_SPECIFIER = ">=" + policy.python.minimum + ",<" + policy.python.maximumExclusive;
export const PYTHON_MINIMUM = policy.python.minimum;
/** What to install; with the extras that are there already, so that their libraries are upgraded too. */
export const upgradeRequirement = (extras: string[]) => `wintestkit[${["inspector", ...extras].join(",")}]==${PYTHON_MINIMUM}`;
export const PYTHON_REQUIREMENT = "wintestkit" + PYTHON_SPECIFIER;

export interface CompatibilityIssue {
  kind: "older" | "newer" | "unknown" | "protocol";
  message: string;
  updateExtension: boolean;
  /** The installed package version, when it is known. */
  version?: string;
  inspectorVersion?: string;
  /** The package is fine; the installed inspector does not match it. */
  inspector?: boolean;
  /** The protocol number the package reported, when it is a protocol problem. */
  reportedProtocol?: unknown;
}

function release(version: unknown): number[] | undefined {
  if (typeof version !== "string") return;
  const match = /^(\d+)\.(\d+)(?:\.(\d+))?(?:(a|b|rc)(\d+)|\.(dev|post)(\d+))?(?:\+[a-zA-Z0-9]+(?:[._-][a-zA-Z0-9]+)*)?$/.exec(version);
  if (!match) return;
  const stage = match[4] ?? match[6];
  const rank: Record<string, number> = { dev: 0, a: 1, b: 2, rc: 3, post: 5 };
  const parts = [Number(match[1]), Number(match[2]), Number(match[3] ?? 0), stage ? rank[stage] : 4, Number(match[5] ?? match[7] ?? 0)];
  return parts.every(Number.isSafeInteger) ? parts : undefined;
}

export function compareReleaseVersions(first: unknown, second: unknown): number | undefined {
  const left = release(first);
  const right = release(second);
  if (!left || !right) return;
  for (let index = 0; index < left.length; index++) {
    const difference = left[index] - right[index];
    if (difference) return difference;
  }
  return 0;
}

export function packageCompatibility(version: unknown, inspectorVersion?: string): CompatibilityIssue | undefined {
  const minimum = compareReleaseVersions(version, policy.python.minimum);
  const installedRelease = release(version);
  const maximumRelease = release(policy.python.maximumExclusive);
  const maximum = installedRelease && maximumRelease
    ? compareReleaseVersions(installedRelease.slice(0, 3).join("."), maximumRelease.slice(0, 3).join("."))
    : undefined;
  const installed = typeof version === "string" && version ? version : "unknown";
  const context = "WinTestKit extension " + EXTENSION_VERSION + " requires " + PYTHON_REQUIREMENT +
    "; installed Python package: " + installed + ". ";
  const found = { version: typeof version === "string" && version ? version : undefined, inspectorVersion };
  if (minimum === undefined || maximum === undefined)
    return { kind: "unknown", message: context + "The package version is missing or invalid.", updateExtension: false, ...found };
  if (maximum >= 0)
    return { ...found, kind: "newer", message: context + "The Python package is too new. Update the WinTestKit extension, or install a compatible package to keep this extension.", updateExtension: true };
  if ((!ALLOW_PRERELEASE && typeof version === "string" && /^\d+\.\d+(?:\.\d+)?(?:(?:a|b|rc)\d+|\.dev\d+)(?:\+|$)/.test(version)))
    return {
      kind: "unknown",
      message: context + "The package version is missing, invalid, or a prerelease not enabled by this extension's release channel. Install a compatible package or choose another interpreter.",
      updateExtension: false,
      ...found,
    };
  if (minimum < 0)
    return {
      kind: "older",
      message: context + "The Python package is too old. Install a compatible package or choose another interpreter.",
      updateExtension: false,
      ...found,
    };
  if (inspectorVersion !== undefined && (compareReleaseVersions(inspectorVersion, policy.python.minimum) === undefined ||
      compareReleaseVersions(inspectorVersion, policy.python.minimum)! < 0 || compareReleaseVersions(inspectorVersion, version) !== 0))
    return {
      kind: "older",
      message: context + "The installed wintestkit-inspector " + inspectorVersion + " does not match the required package version. Upgrade wintestkit to " + PYTHON_MINIMUM + ".",
      updateExtension: false,
      inspector: true,
      ...found,
    };
}

export function protocolCompatibility(version: unknown, protocol: unknown): CompatibilityIssue | undefined {
  const issue = packageCompatibility(version);
  if (issue) return issue;
  if (protocol === PROTOCOL_VERSION) return;
  const known = typeof protocol === "number" && Number.isSafeInteger(protocol) && protocol > 0;
  const updateExtension = known && protocol > PROTOCOL_VERSION;
  return {
    kind: "protocol",
    message: "WinTestKit extension " + EXTENSION_VERSION + " requires protocol " + PROTOCOL_VERSION +
      " and " + PYTHON_REQUIREMENT + "; Python package " + String(version) + " reports protocol " +
      (known ? protocol : "unknown or invalid") + ". " +
      (updateExtension ? "Update the WinTestKit extension, or install a compatible package." : "Reinstall a compatible Python package or choose another interpreter."),
    updateExtension,
    version: typeof version === "string" ? version : undefined,
    reportedProtocol: protocol,
  };
}

export class CompatibilityError extends Error {
  /** The same problem in plain words, once the interpreter has a name: what to show instead of `message`. */
  problem?: SetupProblem;
  constructor(readonly issue: CompatibilityIssue, readonly python: string) {
    super(issue.message + " Selected interpreter: " + python);
    this.name = "CompatibilityError";
  }
}
