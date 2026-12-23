import * as path from "node:path";
import * as vscode from "vscode";
import { DEFAULT_KEEP_RUNS } from "./runHistory";
import {
  DEFAULT_BASIC_PROPERTIES,
  normalizeBasicProperties,
} from "./spy/basicProperties";

/** Available CodeLens display modes. */
export type CodeLensMode = "all" | "classes" | "off";
/** Types of the editor preferences. */
export interface PreferenceValues {
  "codeLens.mode": CodeLensMode;
  "highlight.durationMs": number;
  "reports.keep": number;
  "reports.openOnFailure": boolean;
  "run.extraArgs": string[];
  "spy.basicProperties": string[];
  "spy.readGettersWithoutAsking": boolean;
  "spy.showTemplateParts": boolean;
  "spy.showParentBoxes": boolean;
  "spy.showPageBoxes": boolean;
  "spy.pageBoxesColor": string;
  "spy.showRefreshCounts": boolean;
  "spy.bringWindowToFront": boolean;
  "spy.markDefinedObjects": boolean;
  "spy.traceFile": string;
  "spy.lastTraceFile": string;
  "pytestPrompt.dontAsk": boolean;
}
/** A stored preference name. */
export type PreferenceKey = keyof PreferenceValues;
/** Where a preference is stored. */
export type PreferenceScope = "personal" | "workspace";
/** Defaults used when no preference is stored. */
export const PREFERENCE_DEFAULTS: Readonly<PreferenceValues> = {
  "codeLens.mode": "all",
  "highlight.durationMs": 1500,
  "reports.keep": DEFAULT_KEEP_RUNS,
  "reports.openOnFailure": true,
  "run.extraArgs": [],
  "spy.basicProperties": [...DEFAULT_BASIC_PROPERTIES],
  "spy.readGettersWithoutAsking": false,
  "spy.showTemplateParts": false,
  "spy.showParentBoxes": false,
  "spy.showPageBoxes": false,
  "spy.pageBoxesColor": "#ff0000",
  "spy.showRefreshCounts": false,
  "spy.bringWindowToFront": false,
  "spy.markDefinedObjects": true,
  "spy.traceFile": "",
  "spy.lastTraceFile": "",
  "pytestPrompt.dontAsk": false,
};
/** Preferences that cannot be stored per workspace. */
export const PERSONAL_ONLY: ReadonlySet<PreferenceKey> = new Set([
  "spy.basicProperties",
  "spy.readGettersWithoutAsking",
  "spy.traceFile",
  "spy.lastTraceFile",
]);
const options = [
  "--report",
  "--no-report",
  "--no-html",
  "--events",
  "--wtk-report",
  "--wtk-no-report",
  "--wtk-no-html",
  "--wtk-events",
];
const takesValue = new Set([
  "--report",
  "--events",
  "--wtk-report",
  "--wtk-events",
]);
/** Separate protected reporting options from permitted run arguments. */
export function splitRunArgs(args: readonly string[]): {
  allowed: string[];
  blocked: string[];
} {
  const allowed: string[] = [],
    blocked: string[] = [];
  for (let i = 0; i < args.length; i++) {
    const arg = args[i],
      name = arg.split("=", 1)[0];
    const matches =
      name.startsWith("--") && name.length > 2
        ? options.filter((option) => option.startsWith(name))
        : [];
    if (!matches.length) {
      allowed.push(arg);
      continue;
    }
    blocked.push(arg);
    if (
      !arg.includes("=") &&
      matches.some((option) => takesValue.has(option)) &&
      i + 1 < args.length
    )
      blocked.push(args[++i]);
  }
  return { allowed, blocked };
}
const labels: Partial<Record<PreferenceKey, string>> = {
  "reports.openOnFailure": "Open reports on failure",
  "spy.readGettersWithoutAsking": "Reading property values without asking",
  "spy.showTemplateParts": "Show template parts",
  "spy.showParentBoxes": "Show parent boxes",
  "spy.showPageBoxes": "Show page boxes",
  "spy.showRefreshCounts": "Show refresh counts",
  "spy.bringWindowToFront": "Bring window to front",
  "spy.markDefinedObjects": "Mark defined objects",
  "pytestPrompt.dontAsk": "Don't ask again",
};
/** Only one kind of boxes is on at a time: turning one on turns the other off. */
const BOXES = ["spy.showParentBoxes", "spy.showPageBoxes"] as const;
/** Return a validation error for an invalid preference value. */
export function validatePreference(
  key: PreferenceKey,
  value: unknown,
): string | undefined {
  if (key === "codeLens.mode")
    return value === "all" || value === "classes" || value === "off"
      ? undefined
      : "CodeLens must be All, Classes only or Off.";
  if (key === "highlight.durationMs")
    return typeof value === "number" &&
      Number.isInteger(value) &&
      value >= 200 &&
      value <= 10000
      ? undefined
      : "Highlight duration must be a whole number from 200 to 10000 milliseconds.";
  if (key === "reports.keep")
    return typeof value === "number" && Number.isInteger(value) && value >= 1
      ? undefined
      : "Reports to retain must be a whole number of at least 1.";
  if (key === "run.extraArgs" || key === "spy.basicProperties") {
    if (
      !Array.isArray(value) ||
      !value.every((item) => typeof item === "string")
    )
      return key === "run.extraArgs"
        ? "Additional run arguments must be a list of text values."
        : "Basic properties must be a list of text values.";
    if (key === "run.extraArgs") {
      const { blocked } = splitRunArgs(value);
      if (blocked.length)
        return `Additional run arguments can't change the report or the event stream. Remove ${blocked.join(" ")}.`;
    }
    return undefined;
  }
  if (key === "spy.traceFile" || key === "spy.lastTraceFile")
    return typeof value === "string" &&
      (!value || path.isAbsolute(value) || path.win32.isAbsolute(value))
      ? undefined
      : "Trace file must be an absolute path or empty.";
  if (key === "spy.pageBoxesColor")
    return typeof value === "string" && /^#[0-9a-f]{6}$/i.test(value)
      ? undefined
      : "The color of the page boxes must look like #ff0000.";
  return typeof value === "boolean"
    ? undefined
    : `${labels[key] ?? key} must be on or off.`;
}
const storageKey = (key: PreferenceKey): string =>
  `wintestkit.preference.${key}`;
/** Stores and observes personal and workspace preferences. */
export class Preferences implements vscode.Disposable {
  private readonly emitter = new vscode.EventEmitter<PreferenceKey>();
  readonly onDidChange = this.emitter.event;
  constructor(
    private readonly personal: vscode.Memento,
    private readonly workspace: vscode.Memento,
  ) {}
  has(key: PreferenceKey, scope: PreferenceScope): boolean {
    return (
      (scope === "personal" ? this.personal : this.workspace).get(
        storageKey(key),
      ) !== undefined
    );
  }
  scopeOf(key: PreferenceKey): PreferenceScope | undefined {
    if (!PERSONAL_ONLY.has(key) && this.has(key, "workspace"))
      return "workspace";
    return this.has(key, "personal") ? "personal" : undefined;
  }
  get<K extends PreferenceKey>(key: K): PreferenceValues[K] {
    const scope = this.scopeOf(key);
    let value: unknown = scope
      ? (scope === "personal" ? this.personal : this.workspace).get(
          storageKey(key),
        )
      : PREFERENCE_DEFAULTS[key];
    // Migrated run arguments may contain protected options; callers filter them before execution.
    const validLegacyArgs =
      key === "run.extraArgs" &&
      Array.isArray(value) &&
      value.every((item) => typeof item === "string");
    if (!validLegacyArgs && validatePreference(key, value))
      value = PREFERENCE_DEFAULTS[key];
    if (key === "spy.basicProperties") value = normalizeBasicProperties(value);
    return (Array.isArray(value) ? [...value] : value) as PreferenceValues[K];
  }
  private async update(
    key: PreferenceKey,
    operation: () => PromiseLike<void>,
  ): Promise<void> {
    const before = JSON.stringify(this.get(key));
    await operation();
    if (before !== JSON.stringify(this.get(key))) this.emitter.fire(key);
  }
  async set<K extends PreferenceKey>(
    key: K,
    value: PreferenceValues[K],
    scope?: PreferenceScope,
  ): Promise<void> {
    const error = validatePreference(key, value);
    if (error) throw new Error(error);
    const target = scope ?? this.scopeOf(key) ?? "personal";
    if (target === "workspace" && PERSONAL_ONLY.has(key))
      throw new Error("This preference can only be saved personally.");
    await this.update(key, () =>
      (target === "personal" ? this.personal : this.workspace).update(
        storageKey(key),
        Array.isArray(value) ? [...value] : value,
      ),
    );
    if (value === true && BOXES.some((boxes) => boxes === key))
      for (const other of BOXES)
        if (other !== key && this.get(other)) await this.set(other, false);
  }
  async reset(key: PreferenceKey): Promise<void> {
    const scope = this.scopeOf(key);
    if (scope)
      await this.update(key, () =>
        (scope === "personal" ? this.personal : this.workspace).update(
          storageKey(key),
          undefined,
        ),
      );
  }
  async clear(key: PreferenceKey): Promise<void> {
    await this.update(key, async () => {
      await this.personal.update(storageKey(key), undefined);
      await this.workspace.update(storageKey(key), undefined);
    });
  }
  snapshot(): Record<
    PreferenceKey,
    { value: unknown; scope: PreferenceScope | "default" }
  > {
    return Object.fromEntries(
      (Object.keys(PREFERENCE_DEFAULTS) as PreferenceKey[]).map((key) => [
        key,
        { value: this.get(key), scope: this.scopeOf(key) ?? "default" },
      ]),
    ) as Record<
      PreferenceKey,
      { value: unknown; scope: PreferenceScope | "default" }
    >;
  }
  dispose(): void {
    this.emitter.dispose();
  }
}
