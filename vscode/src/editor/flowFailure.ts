import * as path from "node:path";
import type { FlowFailure } from "../protocol/generated";

/** What a failure notice can offer; `start` is labelled with the app's name by the caller. */
export type FailureAction = "definition" | "line" | "start" | "details" | "diagnostics";

export const ACTION_LABELS: Record<Exclude<FailureAction, "start">, string> = {
  definition: "Open definition",
  line: "Open line",
  details: "Details",
  diagnostics: "Save diagnostics",
};

const LENS_SUMMARY_LIMIT = 60;

/** Kinds that name an element or window the flow could not use. */
function isLocatorKind(kind: FlowFailure["kind"]): boolean {
  return kind === "element_not_found" || kind === "ambiguous" || kind === "window_not_found";
}

/**
 * ``failure`` with its project-relative paths made absolute against ``root``. A path that leaves
 * the project is dropped: nothing outside it is opened or marked.
 */
export function resolveFailure(failure: FlowFailure, root: string): FlowFailure {
  const inside = (file: string): string | undefined => {
    const absolute = path.resolve(root, file);
    const relative = path.relative(root, absolute);
    return relative.startsWith("..") || path.isAbsolute(relative) ? undefined : absolute;
  };
  const resolved: FlowFailure = { ...failure };
  delete resolved.page;
  delete resolved.file;
  const page = failure.page && inside(failure.page.file);
  if (failure.page && page) resolved.page = { ...failure.page, file: page };
  const file = failure.file && inside(failure.file);
  if (file) resolved.file = file;
  if (failure.line) resolved.line = failure.line;
  return resolved;
}

/** The notice text: where the flow stopped, why, and what to do next. */
export function failureMessage(flow: string, failure: FlowFailure): string {
  // The generic summary already says "<flow> stopped at line N", with the reason when it is known.
  const lead =
    failure.kind === "other"
      ? failure.summary
      : `${flow} stopped${failure.line ? ` at line ${failure.line}` : ""}: ${failure.summary}`;
  return failure.next ? `${lead} ${failure.next}` : lead;
}

/** The buttons for a failure, in the order they are shown. */
export function failureActions(failure: FlowFailure, canStart = true): FailureAction[] {
  const actions: FailureAction[] = [];
  if (isLocatorKind(failure.kind)) {
    if (failure.page) actions.push("definition");
  } else if (failure.kind === "app_not_running") {
    if (canStart) actions.push("start");
  } else if (failure.kind === "check_failed" || failure.kind === "other") {
    if (failure.file && failure.line) actions.push("line");
  }
  actions.push("details");
  if (failure.kind === "other") actions.push("diagnostics");
  return actions;
}

/** The summary as the CodeLens shows it: no final period, cut at a word near 60 characters. */
export function shortSummary(summary: string, limit = LENS_SUMMARY_LIMIT): string {
  const text = summary.trim().replace(/[.\s]+$/, "");
  if (text.length <= limit) return text;
  const cut = text.slice(0, limit);
  const space = cut.lastIndexOf(" ");
  return (space > 0 ? cut.slice(0, space) : cut).replace(/[\s,;:.]+$/, "") + "…";
}

/** The failed flow's CodeLens text, without its icon. */
export function failureLensText(failure: FlowFailure): string {
  const where = failure.line ? ` at line ${failure.line}` : "";
  if (failure.kind === "other") {
    // The generic summary repeats where the flow stopped, and only sometimes says why after a colon.
    const reason = / stopped(?: at line \d+)?: (.+)$/s.exec(failure.summary)?.[1];
    return `Flow failed${where}` + (reason ? `: ${shortSummary(reason)}` : "");
  }
  return `Flow failed${where}: ${shortSummary(failure.summary)}`;
}

/** What the CodeLens tooltip says: the plain summary and next step, never the raw error. */
export function failureTooltip(failure: FlowFailure): string {
  return failure.next ? `${failure.summary} ${failure.next}` : failure.summary;
}

const MARK_REASON: Partial<Record<FlowFailure["kind"], string>> = {
  element_not_found: "not found",
  ambiguous: "several matches",
  window_not_found: "window not found",
  check_failed: "check failed",
  app_not_running: "app not running",
};

/** The end-of-line text on the line where the flow stopped. */
export function failureMark(failure: FlowFailure): string {
  const reason = MARK_REASON[failure.kind];
  return "✕ stopped here" + (reason ? `: ${reason}` : "");
}

/** What is wrong with a flow parameter typed into the input box, or undefined when it is fine. */
export function argumentProblem(type: string, required: boolean, text: string): string | undefined {
  if (text === "" && !required) return undefined;
  if (type === "int" && !/^-?\d+$/.test(text)) return "Enter a whole number, like 3.";
  if (type === "float" && !(text.trim() && Number.isFinite(Number(text))))
    return "Enter a number, like 1.5.";
  return undefined;
}
