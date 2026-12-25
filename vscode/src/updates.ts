import * as vscode from "vscode";

const EXTENSION = "wintestkit.wintestkit";
const MARKETPLACE = "https://marketplace.visualstudio.com/_apis/public/gallery/extensionquery";

export interface PublishedVersion {
  version: string;
  preRelease: boolean;
}

/** Negative when `a` is the older version, positive when it is the newer one. */
function compareVersions(a: string, b: string): number {
  const [left, right] = [a, b].map((version) => version.split(".").map(Number));
  return left.map((part, index) => part - (right[index] ?? 0)).find(Boolean) ?? 0;
}

/**
 * The version to offer to someone who has `installed`, or undefined when that is the newest. A
 * pre-release is offered on top of a pre-release; someone with a stable version hears about one only
 * when no newer stable version exists.
 */
export function newerVersion(installed: string, published: readonly PublishedVersion[]): PublishedVersion | undefined {
  const newer = published
    .filter((item) => compareVersions(item.version, installed) > 0)
    .sort((a, b) => compareVersions(b.version, a.version));
  const preRelease = published.some((item) => item.version === installed && item.preRelease);
  return (preRelease ? undefined : newer.find((item) => !item.preRelease)) ?? newer[0];
}

/** The versions the Marketplace has for this machine. Only the extension's name is sent. */
export async function publishedVersions(): Promise<PublishedVersion[]> {
  const response = await fetch(MARKETPLACE, {
    method: "POST",
    headers: { Accept: "application/json;api-version=3.0-preview.1", "Content-Type": "application/json" },
    // Filter 7 is the extension's full name; flag 1 adds the versions and flag 16 their properties.
    body: JSON.stringify({ filters: [{ criteria: [{ filterType: 7, value: EXTENSION }], pageNumber: 1, pageSize: 1 }], flags: 17 }),
    signal: AbortSignal.timeout(15_000),
  });
  if (!response.ok) throw new Error(`The Marketplace answered ${response.status}.`);
  const answer = (await response.json()) as {
    results?: { extensions?: { versions?: { version: string; targetPlatform?: string; properties?: { key: string; value: string }[] }[] }[] }[];
  };
  const versions = answer.results?.[0]?.extensions?.[0]?.versions;
  if (!versions?.length) throw new Error("The Marketplace has no versions of WinTestKit.");
  return versions
    .filter((item) => !item.targetPlatform || item.targetPlatform === `win32-${process.arch}`)
    .map((item) => ({
      version: item.version,
      preRelease: !!item.properties?.some((property) => property.key === "Microsoft.VisualStudio.Code.PreRelease" && property.value === "true"),
    }));
}

const showExtension = () => vscode.commands.executeCommand("workbench.extensions.action.showExtensionsWithIds", [EXTENSION]);

/** Says whether there is a newer version of the extension, and installs it when the user asks. */
export async function checkForUpdates(installed: string, log: vscode.LogOutputChannel): Promise<void> {
  let newer: PublishedVersion | undefined;
  try {
    newer = newerVersion(
      installed,
      await vscode.window.withProgress(
        { location: vscode.ProgressLocation.Window, title: "Looking for a newer WinTestKit" },
        publishedVersions,
      ),
    );
  } catch (error) {
    log.warn(`Looking for updates failed: ${String(error)}`);
    const open = "Open Extensions";
    if (await vscode.window.showWarningMessage(`Couldn't look for a newer version. You have WinTestKit ${installed}. Check your internet connection, or look in the Extensions view.`, open) === open)
      await showExtension();
    return;
  }
  if (!newer) {
    void vscode.window.showInformationMessage(`WinTestKit ${installed} is the newest version.`);
    return;
  }
  const update = "Update";
  const found = `WinTestKit ${newer.version} is available${newer.preRelease ? " (pre-release)" : ""}. You have ${installed}.`;
  if (await vscode.window.showInformationMessage(found, update) !== update) return;
  try {
    await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: `Updating WinTestKit to ${newer.version}…` },
      () => vscode.commands.executeCommand("workbench.extensions.installExtension", EXTENSION, { installPreReleaseVersion: newer.preRelease }),
    );
  } catch (error) {
    // VS Code says itself what went wrong; its page for the extension has the Update button too.
    log.warn(`Updating the extension failed: ${String(error)}`);
    await showExtension();
    return;
  }
  const restart = "Restart Extensions";
  if (await vscode.window.showInformationMessage(`WinTestKit ${newer.version} is installed. Restart the extensions to use it.`, restart) === restart)
    await vscode.commands.executeCommand("workbench.action.restartExtensionHost");
}
