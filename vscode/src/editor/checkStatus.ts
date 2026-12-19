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
