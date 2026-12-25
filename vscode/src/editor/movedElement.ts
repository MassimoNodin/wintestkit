import type { CheckResult, Move, PageLocation } from "../protocol/generated";

/** Where a check found an element that its page looks for in the wrong place. */
export interface MovedElement {
  /** The page whose window it is in now; undefined when no page describes that window. */
  page?: PageLocation;
  /** What to move so that the definition finds it: the element's line, or that of its component. */
  move?: Move;
  /** It is still in the window of its own page, inside another container. */
  sameWindow: boolean;
  window: string;
  /** Its path in the Spy tree. */
  path: string;
}

type Checked = Pick<CheckResult, "status" | "diagnostic">;

export function movedElement(result: Checked | undefined): MovedElement | undefined {
  if (result?.status !== "not_found") return undefined;
  const found = result.diagnostic?.relocations;
  const place = found?.find((item) => !item.sameWindow) ?? found?.[0];
  if (!place) return undefined;
  const sameWindow = place.sameWindow === true;
  return {
    sameWindow,
    window: place.window,
    path: place.path,
    ...(place.page && !sameWindow ? { page: place.page, move: result.diagnostic?.move } : {}),
  };
}

/** A few words for a CodeLens or a row, such as `Found in ControlsPage`. */
export function movedWords(moved: MovedElement): string {
  if (moved.page) return `Found in ${moved.page.name}`;
  return moved.sameWindow ? "Found in another container" : "Found in another window";
}

/** One sentence for a notification. */
export function movedMessage(qualname: string, moved: MovedElement): string {
  if (moved.sameWindow) return `${qualname} is still in the window, but inside another container.`;
  if (!moved.page) return `${qualname} is now in another window: ${moved.window}.`;
  const component = moved.move?.kind === "mount" ? `, with the rest of ${moved.move.attribute}` : "";
  return `${qualname} is now in ${moved.page.name}${component}.`;
}
