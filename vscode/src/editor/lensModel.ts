import type {
  DiscoveryResult,
  ElementHighlightResult,
  FlowRunResult,
  LocatorData,
  Matcher,
  WindowLocatorData,
} from "../protocol/generated";
import { normalizedPath } from "../paths";
import { failureLensText, failureTooltip } from "./flowFailure";
import { movedElement, movedWords } from "./movedElement";

export interface LensSpec {
  line: number;
  title: string;
  command: string;
  args: unknown[];
  tooltip: string;
  /** Opens this 1-based line of a file; the provider turns it into the arguments of `vscode.open`. */
  open?: { file: string; line: number };
}
export type ElementAction = "highlight" | "check";
export type ActionStatus = ElementHighlightResult | { status: "running" };
export type ActionFeedback = Partial<Record<ElementAction, ActionStatus>>;
/** How old a shown result is ("12 min ago"), and whether the app has closed since. */
export interface ResultAge {
  text: string;
  appClosed: boolean;
}
export type FlowStatus = FlowRunResult | { status: "running" };

function flowLabel(status?: FlowStatus): string {
  if (!status) return "$(play) Run flow";
  if (status.status === "running") return "$(loading~spin) Running flow…";
  if (status.status === "passed") return "$(pass-filled) Flow passed";
  return status.failure
    ? "$(error) " + failureLensText(status.failure)
    : "$(error) Flow failed";
}

function actionLabel(action: ElementAction, result?: ActionStatus, age?: ResultAge): string {
  if (!result) return "";
  const label = resultLabel(action, result);
  if (!age || result.status === "running") return label;
  // A CodeLens has no colour of its own to dim, so a result from a closed app says so and loses its pass or fail icon.
  return age.appClosed
    ? label.replace(/^\$\([^)]+\)/, "$(history)") + " " + age.text + ", app closed"
    : label + " " + age.text;
}

function resultLabel(action: ElementAction, result: ActionStatus): string {
  if (result.status === "running")
    return (
      "$(loading~spin) " +
      (action === "highlight" ? "Highlighting…" : "Checking…")
    );
  if (result.status === "found")
    return (
      "$(pass-filled) " +
      (action === "highlight" ? "Highlighted" : "Found")
    );
  if (result.status === "not_responding") return "$(info) App not responding";
  if (result.status === "ambiguous")
    return (
      "$(warning) " +
      (action === "highlight" ? "Highlight: " : "") +
      (result.diagnostic?.matchCount ?? "Multiple") +
      " matches"
    );
  const moved = movedElement(result);
  if (moved) return "$(warning) " + (action === "highlight" ? "Highlight: " : "") + movedWords(moved);
  return (
    "$(error) " +
    (result.status === "not_found"
      ? (action === "highlight" ? "Highlight: " : "") + "Not found"
      : (action === "highlight" ? "Highlight" : "Check") + " failed")
  );
}

function actionTooltip(
  result: ActionStatus | undefined,
  fallback: string,
): string {
  if (!result || result.status === "running") return fallback;
  return result.message ?? result.diagnostic?.message ?? fallback;
}
const matcher = (value: Matcher): string =>
  typeof value === "string"
    ? JSON.stringify(value)
    : "/" + value.regex + "/" + (value.flags ?? "");
type WhereData = NonNullable<LocatorData["where"]>;
const valueText = (value: WhereData[string] | Matcher): string =>
  typeof value === "boolean" || typeof value === "number"
    ? JSON.stringify(value)
    : typeof value === "object" && "asText" in value
      ? "AsText(" + JSON.stringify(value.asText) + ")"
      : matcher(value);
// The public spelling of a property nobody wrote down (see written_name in names.py).
const FALLBACK_NAMES: Record<string, string> = {
  automationId: "AutomationId",
  name: "Name",
  title: "Name",
  className: "ClassName",
  controlType: "ControlType",
};
type Property = [key: string, value: string];
/** Written properties in declaration order, the others after them in their usual order. */
function propertyParts(
  properties: Property[],
  written: Record<string, string> | undefined,
): string[] {
  const parts: string[] = [];
  const pending = [...properties];
  for (const [key, name] of Object.entries(written ?? {})) {
    const at = pending.findIndex(([candidate]) => candidate === key);
    if (at < 0) continue;
    parts.push(name + "=" + pending[at][1]);
    pending.splice(at, 1);
  }
  for (const [key, value] of pending)
    parts.push(
      (FALLBACK_NAMES[key] ?? key.replace(/^clr:/, "")) + "=" + value,
    );
  return parts;
}
const whereProperties = (where: LocatorData["where"]): Property[] =>
  Object.entries(where ?? {}).map(([key, value]) => [key, valueText(value)]);
const matcherProperty = (
  key: string,
  value: Matcher | undefined,
): Property[] => (value === undefined ? [] : [[key, matcher(value)]]);
export function describeWindow(window: WindowLocatorData): string {
  const parts = propertyParts(
    [
      ...matcherProperty("automationId", window.automationId),
      ...matcherProperty("title", window.title),
      ...matcherProperty("className", window.className),
      ...whereProperties(window.where),
    ],
    window.written,
  );
  if (window.process !== undefined)
    parts.push("process=" + JSON.stringify(window.process));
  if (window.index !== undefined) parts.push("index=" + window.index);
  return "Window" + (parts.length ? "[" + parts.join(", ") + "]" : "");
}
const locatorProperties = (
  locator: LocatorData,
  withControlType: boolean,
): Property[] => [
  ...matcherProperty("automationId", locator.automationId),
  ...matcherProperty("name", locator.name),
  ...matcherProperty("className", locator.className),
  ...(withControlType && locator.controlType !== undefined
    ? [["controlType", JSON.stringify(locator.controlType)] as Property]
    : []),
  ...whereProperties(locator.where),
];
const alternativeParts = (alternative: LocatorData): string =>
  propertyParts(locatorProperties(alternative, true), alternative.written).join(
    ", ",
  );
function describeLink(
  locator: LocatorData,
  includeWithin = false,
  kind?: string,
): string {
  // The control type is the element kind: it names the link instead of being a property.
  const parts = propertyParts(
    locatorProperties(locator, false),
    locator.written,
  );
  if (locator.index !== undefined) parts.push("index=" + locator.index);
  if (locator.depth !== undefined) parts.push("depth=" + locator.depth);
  if (locator.tree !== undefined) parts.push("tree=" + locator.tree);
  if (locator.anyOf?.length)
    parts.push("any_of=(" + locator.anyOf.map(alternativeParts).join(" | ") + ")");
  if (locator.has) parts.push("has=" + describeLink(locator.has));
  if (includeWithin && locator.within)
    parts.push("within=" + describeLink(locator.within, true));
  let result =
    (kind && kind !== "Element" && kind !== "Elements"
      ? kind
      : (locator.controlType ?? "Element")) +
    (parts.length ? "[" + parts.join(", ") + "]" : "");
  if (locator.item) {
    const item = locator.item;
    result +=
      item.kind === "row"
        ? " > row(" + item.row + ")"
        : " > cell(" + item.row + ", " + JSON.stringify(item.column) + ")";
  }
  return result;
}
/** ``kind`` is the element type the declaration knows (``Button``); generic kinds are ignored. */
export function describeLocator(locator: LocatorData, kind?: string): string {
  const result = describeLink(locator, true, kind);
  return locator.window
    ? describeWindow(locator.window) + " >> " + result
    : result;
}
/** Identifies a page for the "Check all elements" progress state. */
export function pageKey(file: string, qualname: string): string {
  return normalizedPath(file) + "::" + qualname;
}
export function buildLenses(
  discovery: DiscoveryResult,
  file: string,
  feedback: ReadonlyMap<string, ActionFeedback> = new Map(),
  flowStatus: (file: string, name: string) => FlowStatus | undefined = () =>
    undefined,
  classOnly = false,
  pageRunning: (file: string, qualname: string) => boolean = () => false,
  ageOf: (elementId: string, action: ElementAction) => ResultAge | undefined = () => undefined,
): LensSpec[] {
  const lenses: LensSpec[] = [];
  const add = (
    line: number,
    title: string,
    command: string,
    args: unknown,
    tooltip: string,
  ) =>
    lenses.push({
      line,
      title: title.replace(/(\$\([^)]+\)) /g, "$1\u00a0\u00a0"),
      command,
      args: command ? [args] : [],
      tooltip,
    });
  const target = normalizedPath(file);
  for (const page of discovery.pages) {
    if (normalizedPath(page.file) !== target) continue;
    add(
      page.range.start.line,
      pageRunning(page.file, page.qualname)
        ? "$(loading~spin) Checking all elements…"
        : "$(checklist) Check all elements in this class exist",
      "wintestkit.checkPage",
      { file, page: page.qualname },
      "Checks these elements against the app's current screen. Elements on screens that are not open may be reported as not found.",
    );
    if (!classOnly) for (const element of page.elements) {
      const status = feedback.get(element.id);
      const tooltip =
        element.kind === "window"
          ? describeWindow(element.locator.window ?? {})
          : describeLocator(element.locator, element.elementType);
      add(
        element.range.start.line,
        actionLabel("highlight", status?.highlight, ageOf(element.id, "highlight")) ||
          "$(eye) Highlight " +
            (element.kind === "window" ? "window" : "element"),
        "wintestkit.highlightElement",
        { file, qualname: element.qualname },
        actionTooltip(status?.highlight, tooltip),
      );
      add(
        element.range.start.line,
        actionLabel("check", status?.check, ageOf(element.id, "check")) || "$(check) Check exists",
        "wintestkit.checkElement",
        { file, qualname: element.qualname },
        actionTooltip(status?.check, tooltip),
      );
    }
  }
  for (const flow of discovery.flows ?? []) {
    if (!flow.runnable || normalizedPath(flow.file) !== target) continue;
    const status = flowStatus(flow.file, flow.name);
    const failed = status?.status === "failed" ? status : undefined;
    const failure = failed?.failure;
    // A failure the server explained shows its plain summary, never the raw error text.
    const tooltip = failure
      ? failureTooltip(failure)
      : failed?.message;
    add(
      flow.range.start.line,
      flowLabel(status),
      "wintestkit.runFlow",
      { file, name: flow.name },
      tooltip ?? "Run " + flow.name + " with the running application",
    );
    if (!failure) continue;
    const locatorKind =
      failure.kind === "element_not_found" ||
      failure.kind === "ambiguous" ||
      failure.kind === "window_not_found";
    if (locatorKind && failure.page)
      lenses.push({
        line: flow.range.start.line,
        title: "$(go-to-file)\u00a0\u00a0Open definition",
        command: "vscode.open",
        args: [],
        tooltip: "Open " + failure.page.name,
        open: { file: failure.page.file, line: failure.page.line },
      });
    add(
      flow.range.start.line,
      "$(debug-rerun) Run again",
      "wintestkit.runFlow",
      { file, name: flow.name },
      "Run " + flow.name + " again",
    );
  }
  return lenses;
}
