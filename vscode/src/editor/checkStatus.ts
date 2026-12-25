import type { CheckResult } from "../protocol/generated";

type Status = CheckResult["status"];
/** What to do about a result: a locator to correct, or a check that couldn't be made. */
const TO_FIX = [["not_found", "not found"], ["ambiguous", "matches several"]] as const;
const NOT_CHECKED = [["not_responding", "not responding"], ["error", "couldn't be checked"]] as const;

/** How many elements need something, and the words for it: the page's row and the pop-up use the same. */
function outcome(statuses: readonly Status[]) {
  const count = (status: Status) => statuses.filter((item) => item === status).length;
  const split = (kinds: readonly (readonly [Status, string])[]) =>
    kinds.map(([status, label]) => [count(status), label] as const).filter(([total]) => total);
  const toFix = split(TO_FIX);
  const notChecked = split(NOT_CHECKED);
  const sum = (kinds: typeof toFix) => kinds.reduce((total, [number]) => total + number, 0);
  const list = (kinds: typeof toFix) => kinds.map(([number, label]) => `${number} ${label}`).join(", ");
  const onlyMissing = toFix.length === 1 && toFix[0][1] === "not found";
  return { fix: sum(toFix), fixes: list(toFix), unchecked: sum(notChecked), reasons: list(notChecked), label: onlyMissing ? "not found" : toFix.length ? "to fix" : "not checked", onlyMissing };
}

/** The pop-up after a whole-page check: the row's count first, then what it is made of. */
export function summarizeChecks(results: readonly CheckResult[], page: string): string {
  const { fix, fixes, unchecked, reasons, label, onlyMissing } = outcome(results.map((item) => item.status));
  const where = `${results.length} ${results.length === 1 ? "element" : "elements"} in ${page.split(".").pop()}`;
  if (!fix && !unchecked) return `Checked ${where}: ${results.length} found.`;
  if (!fix) return `${unchecked} of ${where} ${label}: ${reasons}.`;
  return `${fix} of ${where} ${label}${onlyMissing ? "" : ": " + fixes}.` + (unchecked ? ` ${unchecked} not checked: ${reasons}.` : "");
}

/** The result of a whole-page check in a few words for the page's row: "12 found", "2 of 9 not found" or "3 of 11 to fix". */
export function pageCheckWords(statuses: readonly Status[]): { text: string; failed: boolean } {
  const { fix, unchecked, label } = outcome(statuses);
  if (!fix && !unchecked) return { text: `${statuses.length} found`, failed: false };
  return { text: `${fix || unchecked} of ${statuses.length} ${label}`, failed: true };
}

/**
 * A `page.checkProgress` notification from the server, if it belongs to this page's check: how far
 * it has got (`done` of `total`) and the line the progress notification shows, such as "3 of 12 · Submit".
 */
export function pageCheckProgress(value: unknown, file: string, page: string): { done: number; total: number; message: string } | undefined {
  const update = value as { file?: unknown; page?: unknown; done?: unknown; total?: unknown; element?: unknown } | undefined;
  if (!update || update.file !== file || update.page !== page) return undefined;
  const { done, total, element } = update;
  if (typeof done !== "number" || typeof total !== "number" || !Number.isFinite(done) || !(total > 0) || done < 0 || done > total) return undefined;
  const name = typeof element === "string" ? element.split(".").slice(1).join(".") || element : "";
  return { done, total, message: `${Math.min(done + 1, total)} of ${total}` + (name ? " · " + name : "") };
}
