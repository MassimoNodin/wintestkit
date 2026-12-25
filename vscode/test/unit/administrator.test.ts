import { describe, expect, it } from "vitest";
import { administratorQuestion, blockedText } from "../../src/setup/administrator";

describe("an app that runs as administrator", () => {
  it("is warned about before it starts: VS Code can't read its elements", () => {
    const { message, detail, button } = administratorQuestion("Orders", false, {});
    expect(message).toBe("Start Orders as administrator?");
    expect(detail).toBe(
      "VS Code doesn't run as administrator, so Windows won't let WinTestKit read the elements of Orders: the Spy, checks and tests won't work on it. To use them, start VS Code as administrator instead." +
        "\n\nWindows then asks for your permission.",
    );
    expect(button).toBe("Start as administrator");
  });
  it("says what a restart closes, and which settings Windows doesn't pass on", () => {
    const { message, detail, button } = administratorQuestion("Orders", true, { "app.env": { MODE: "test" }, "app.webview_debug_port": 9223 });
    expect([message, button]).toEqual(["Restart Orders as administrator?", "Restart as administrator"]);
    expect(detail).toContain("The windows of Orders close first, and unsaved work is lost.");
    expect(detail).toContain("Orders starts without the environment variables and the web page debugging port from the settings.");
    expect(administratorQuestion("Orders", false, { "app.env": {} }).detail).not.toContain("from the settings");
  });
  it("says why nothing works on it, and what to do", () => {
    expect(blockedText("the application")).toMatch(/^The application runs as administrator and VS Code doesn't, so Windows blocks the Spy, checks and tests\./);
  });
});
