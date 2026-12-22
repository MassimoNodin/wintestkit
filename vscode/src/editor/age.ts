/** How long ago something happened, in one coarse unit: "just now", "12 min ago", "3 h ago", "1 day ago". */
export function ageText(at: number, now = Date.now()): string {
  const elapsed = Math.max(0, now - at);
  if (!Number.isFinite(elapsed)) return "at an unknown time";
  for (const [unit, duration] of [["days", 86400000], ["h", 3600000], ["min", 60000]] as const) {
    const count = Math.floor(elapsed / duration);
    if (count >= 1) return count + " " + (unit === "days" && count === 1 ? "day" : unit) + " ago";
  }
  return "just now";
}
