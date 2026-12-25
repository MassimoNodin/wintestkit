import { describe, expect, it } from "vitest";
import { movedElement, movedMessage, movedWords } from "../../src/editor/movedElement";
import type { CheckResult, Relocation } from "../../src/protocol/generated";

const controls = { name: "ControlsPage", file: "pages/controls.py", line: 3 };
const move = { kind: "element" as const, attribute: "save", owner: "MainPage", file: "pages/main.py", line: 7, endLine: 7 };
const elsewhere: Relocation = { kind: "element", target: "Button", window: "Controls", path: "p1", page: controls };
const result = (relocations?: Relocation[], more: Record<string, unknown> = { move }, status: CheckResult["status"] = "not_found") =>
  ({ status, diagnostic: { relocations, ...more } }) as unknown as CheckResult;

describe("a moved element", () => {
  it("names the page it is in now and what to move", () => {
    const moved = movedElement(result([elsewhere]))!;
    expect(moved).toEqual({ sameWindow: false, window: "Controls", path: "p1", page: controls, move });
    expect(movedWords(moved)).toBe("Found in ControlsPage");
    expect(movedMessage("MainPage.save", moved)).toBe("MainPage.save is now in ControlsPage.");
  });
  it("says so when a whole component moved", () => {
    const moved = movedElement(result([elsewhere], { move: { ...move, kind: "mount", attribute: "toolbar" } }))!;
    expect(movedMessage("MainPage.toolbar.save", moved)).toBe("MainPage.toolbar.save is now in ControlsPage, with the rest of toolbar.");
  });
  it("names the window when no page describes it", () => {
    const moved = movedElement(result([{ ...elsewhere, page: undefined }]))!;
    expect(movedWords(moved)).toBe("Found in another window");
    expect(movedMessage("MainPage.save", moved)).toBe("MainPage.save is now in another window: Controls.");
  });
  it("prefers a place in another window, and says when it is still in its own", () => {
    const inside: Relocation = { ...elsewhere, sameWindow: true, path: "p0" };
    expect(movedElement(result([inside, elsewhere]))?.path).toBe("p1");
    const moved = movedElement(result([inside]))!;
    // Moving the line to another page wouldn't help, so none is named.
    expect(moved).toEqual({ sameWindow: true, window: "Controls", path: "p0" });
    expect(movedWords(moved)).toBe("Found in another container");
    expect(movedMessage("MainPage.save", moved)).toBe("MainPage.save is still in the window, but inside another container.");
  });
  it("is nothing without a place, or when the element was found", () => {
    expect(movedElement(undefined)).toBeUndefined();
    expect(movedElement(result([]))).toBeUndefined();
    expect(movedElement(result(undefined))).toBeUndefined();
    expect(movedElement(result([elsewhere], {}, "ambiguous"))).toBeUndefined();
  });
});
