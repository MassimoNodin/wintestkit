import type { CheckResult } from "../protocol/generated";

export function summarizeChecks(results: readonly CheckResult[], page: string): string {
  const count = (status: CheckResult["status"]) => results.filter((item) => item.status === status).length;
  const parts = [`${count("found")} found`];
  for (const [status, label] of [["not_found", "not found"], ["ambiguous", "matches several"], ["not_responding", "not responding"], ["error", "couldn't be checked"]] as const) {
    const total = count(status);
    if (total) parts.push(`${total} ${label}`);
  }
  return `Checked ${results.length} ${results.length === 1 ? "element" : "elements"} in ${page.split(".").pop()}: ${parts.join(", ")}.`;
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
