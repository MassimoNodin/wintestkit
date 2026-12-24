import { describe, expect, it } from "vitest";
import { ALLOW_PRERELEASE, compareReleaseVersions, upgradeRequirement, packageCompatibility, protocolCompatibility, PYTHON_REQUIREMENT } from "../../src/compatibility";

describe("compatibility policy", () => {
  it.each(["0.4.0", "0.4.99", "0.4.0.post1", "0.4.0+local", "0.4.0+rc1"])("accepts supported stable package %s", (version) => {
    expect(packageCompatibility(version)).toBeUndefined();
    expect(protocolCompatibility(version, 1)).toBeUndefined();
  });
  it.each([undefined, "garbage", 1, "0.1.9007199254740992"])("rejects unknown or unstable package %s", (version) => {
    expect(packageCompatibility(version)?.kind).toBe("unknown");
  });
  const prereleases = ["0.4.1a1", "0.4.1b1", "0.4.1rc1", "0.4.1.dev1"];
  it.each(prereleases)("%s follows the release channel", (version) => {
    expect(packageCompatibility(version)?.kind).toBe(ALLOW_PRERELEASE ? undefined : "unknown");
  });
  it("bounds both sides and recommends the correct fix", () => {
    expect(PYTHON_REQUIREMENT).toBe("wintestkit>=0.4.0rc6,<0.5.0");
    expect(packageCompatibility("0.1.0")).toMatchObject({ kind: "older", updateExtension: false });
    expect(packageCompatibility("0.5.0rc1")).toMatchObject({ kind: "newer", updateExtension: true });
    expect(packageCompatibility("0.5.0")).toMatchObject({ kind: "newer", updateExtension: true });
    expect(packageCompatibility("1.0.0")?.message).toContain("Update");
  });
  it("orders prereleases, final releases, post releases and ignores local labels", () => {
    const versions = ["0.4.0.dev0", "0.4.0a1", "0.4.0b1", "0.4.0rc1", "0.4.0rc6", "0.4.0", "0.4.0.post1"];
    for (let index = 1; index < versions.length; index++)
      expect(compareReleaseVersions(versions[index - 1], versions[index])).toBeLessThan(0);
    expect(compareReleaseVersions("0.4.0rc6+local", "0.4.0rc6+other")).toBe(0);
    expect(packageCompatibility("0.1.1rc1")?.kind).toBe("older");
    expect(packageCompatibility("0.1.1rc3", "0.1.1rc1")?.kind).toBe("older");
    expect(packageCompatibility("0.1.1", "0.1.1rc3")?.kind).toBe("older");
    expect(packageCompatibility("0.4.0rc6", "0.4.0rc6+local")).toBeUndefined();
    expect(packageCompatibility("0.4.0rc5")?.kind).toBe("older");
    expect(upgradeRequirement([])).toBe("wintestkit[inspector]==0.4.0rc6");
    expect(upgradeRequirement(["mcp", "web"])).toBe("wintestkit[inspector,mcp,web]==0.4.0rc6");
  });
  it.each([undefined, "1", 0, -1, 1.5, 2])("rejects incompatible protocol %s", (protocol) => {
    const issue = protocolCompatibility("0.4.0", protocol);
    expect(issue?.kind).toBe("protocol");
    expect(issue?.updateExtension).toBe(protocol === 2);
  });
});
