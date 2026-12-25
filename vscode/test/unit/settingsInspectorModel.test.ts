import { parse as parseToml } from "smol-toml";
import { describe, expect, it } from "vitest";
import { flattenSettings, parseSettings, settingFields, updateSetting, validateSettings } from "../../src/settings/model";

describe("pyproject.toml settings", () => {
  // The TOML parser builds tables without a prototype; they are still mappings.
  it("accepts app, inspector and their nested tables", () => {
    const parsed = parseToml([
      "[tool.wintestkit]",
      "replay_fps = 10",
      "[tool.wintestkit.app]",
      "path = 'C:\\Windows\\System32\\calc.exe'",
      'process = "CalculatorApp.exe"',
      "[tool.wintestkit.app.env]",
      'LANG = "en"',
      "[tool.wintestkit.inspector.writes]",
      'allow = ["My.Type.Name"]',
    ].join("\n")) as { tool: { wintestkit: Record<string, unknown> } };
    const config = parsed.tool.wintestkit;
    expect(Object.getPrototypeOf(config.app)).toBeNull();
    expect(() => validateSettings(config)).not.toThrow();
    expect(flattenSettings(config)).toMatchObject({
      "app.path": "C:\\Windows\\System32\\calc.exe",
      "app.process": "CalculatorApp.exe",
      "app.env": { LANG: "en" },
      "inspector.writes.allow": ["My.Type.Name"],
    });
  });
  it("still refuses an app that is not a table", () => {
    const parsed = parseToml('[tool.wintestkit]\napp = "calc"') as { tool: { wintestkit: Record<string, unknown> } };
    expect(() => validateSettings(parsed.tool.wintestkit)).toThrow('app is "calc". Put its settings below it, indented.');
  });
});

describe("inspector settings", () => {
  it("exposes all five keys in both scopes", () => {
    for (const key of ["enabled", "attach", "attach_timeout", "request_timeout", "redact_names"]) {
      const field = settingFields.find((item) => item.key === `inspector.${key}`);
      expect(field).toBeDefined(); expect(field?.localOnly).not.toBe(true); expect(field?.repositoryOnly).not.toBe(true);
    }
    for (const scope of ["shared", "local"] as const) expect(updateSetting("", scope, "inspector.enabled", true, false)).toContain("enabled: true");
  });
  it("exposes Python backend and inspector defaults", () => {
    for (const [key, value] of [["backend", "auto"], ["input_mode", "mouse"], ["inspector.enabled", true], ["inspector.attach", "on-launch"]] as const) {
      expect(settingFields.find((field) => field.key === key)?.default).toBe(value);
    }
    expect(settingFields.find((field) => field.key === "backend")?.choices).toEqual(["auto", "uia"]);
    for (const scope of ["shared", "local"] as const) {
      for (const backend of ["auto", "uia"]) expect(updateSetting("", scope, "backend", backend, false)).toContain(`backend: ${backend}`);
      expect(() => updateSetting("", scope, "backend", "other", false)).toThrow();
    }
  });
  it("exposes a repository-only, empty-by-default write allowlist", () => {
    const field = settingFields.find((item) => item.key === "inspector.writes.allow");
    expect(field).toMatchObject({ kind: "list", default: [], repositoryOnly: true, group: "Debugging" });
    expect(field?.description.repository).toContain("exact runtime type");
    expect(field?.description.repository).toContain("empty list denies all writes");
    expect(() => updateSetting("", "local", "inspector.writes.allow", [], false)).toThrow("kept in Git only");
  });
  it("round-trips nested write permissions without losing other inspector settings", () => {
    const entries = ["Example.View.Title", "Example.View.Update(System.String,System.Int64)"];
    const edited = updateSetting("inspector:\n  enabled: true\n", "shared", "inspector.writes.allow", entries, false);
    const parsed = parseSettings(edited).toJS();
    expect(parsed).toEqual({ inspector: { enabled: true, writes: { allow: entries } } });
    expect(flattenSettings(parsed)["inspector.writes.allow"]).toEqual(entries);
    expect(parseSettings(updateSetting(edited, "shared", "inspector.writes.allow", null, true)).toJS()).toEqual({ inspector: { enabled: true } });
    expect(() => validateSettings({ inspector: { writes: { allow: [1] } } })).toThrow("Use a list of texts");
    expect(() => validateSettings({ inspector: { writes: { other: [] } } })).toThrow("unknown setting");
  });
  it("keeps the connection limit in User Settings, as a whole number from 1 to 16", () => {
    const key = "inspector.max_connections";
    expect(settingFields.find((item) => item.key === key)).toMatchObject({
      kind: "number", default: 4, minimum: 1, maximum: 16, integer: true, localOnly: true, group: "Debugging",
    });
    const saved = updateSetting("inspector:\n  enabled: true\n", "local", key, 6, false);
    expect(parseSettings(saved).toJS()).toEqual({ inspector: { enabled: true, max_connections: 6 } });
    expect(() => updateSetting("", "shared", key, 6, false)).toThrow("yours only");
    for (const bad of [0, 17, 2.5, "4"]) expect(() => updateSetting("", "local", key, bad, false)).toThrow("whole number");
  });
  it("validates types, bounds and messages", () => {
    validateSettings({ inspector: { enabled: true, attach: "on-demand", attach_timeout: 10, request_timeout: 2, redact_names: ["x".repeat(128)] } });
    for (const [key, value, message] of [["enabled", 1, "true or false"], ["attach", "auto", "Use manual, on-demand or on-launch."], ["attach_timeout", 0, "greater than 0 and at most 10"], ["attach_timeout", 10.1, "greater than 0 and at most 10"], ["request_timeout", 0, "greater than 0 and at most 2"], ["request_timeout", 2.1, "greater than 0 and at most 2"], ["redact_names", [""], "at most 32"], ["redact_names", ["x".repeat(129)], "128 characters"], ["redact_names", Array(33).fill("x"), "at most 32"]] as const) {
      expect(() => validateSettings({ inspector: { [key]: value } })).toThrow(message);
    }
  });
});
