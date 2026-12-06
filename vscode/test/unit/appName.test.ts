import { describe, expect, it } from "vitest";
import { friendlyApp } from "../../src/appName";

describe("application name", () => {
  it("prefers the configured process and otherwise uses the executable name", () => {
    expect(friendlyApp({ "app.process": "Named.exe", "app.path": "C:\\Apps\\Other.exe" })).toBe("Named.exe");
    expect(friendlyApp({ "app.path": "C:\\Apps\\Demo.EXE" })).toBe("Demo");
    expect(friendlyApp({})).toBe("the application");
  });
});
