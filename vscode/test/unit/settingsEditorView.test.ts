import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";
import { describe, expect, it } from "vitest";
import { settingFields, settingSections } from "../../src/settings/model";

const here = dirname(fileURLToPath(import.meta.url));
const script = readFileSync(join(here, "../../media/settings/editor.js"), "utf8");
// The page's own markup, as the extension writes it.
const body = /<body>(.*?)<script nonce=/s.exec(readFileSync(join(here, "../../src/settings/editor.ts"), "utf8"))![1];

const defaults = Object.fromEntries(
  settingFields.filter((field) => field.default !== undefined).map((field) => [field.key, field.default]),
);

interface Layers {
  repository?: Record<string, unknown>;
  pyproject?: Record<string, unknown>;
  user?: Record<string, unknown>;
  localToml?: Record<string, unknown>;
  parked?: Record<string, unknown>;
  preferences?: Record<string, { value?: unknown; scope?: string }>;
  problems?: Record<string, unknown>[];
  dirty?: boolean;
  saving?: boolean;
  unsaved?: { git: number; user: number };
  focus?: string;
}

// A state message from the extension for these files.
function state(layers: Layers = {}) {
  const { repository = {}, pyproject = {}, user = {}, localToml = {}, parked = {}, preferences = {}, ...rest } = layers;
  return {
    type: "state",
    name: "orders-tests",
    dirty: false,
    saving: false,
    fields: settingFields,
    sections: settingSections("local"),
    versions: { "wintestkit.yaml": 1, "wintestkit.local.yaml": 1 },
    preferences: Object.fromEntries(
      settingFields
        .filter((field) => field.preference)
        .map((field) => [field.key, { value: field.default, default: field.default, scope: undefined, ...preferences[field.key] }]),
    ),
    repository,
    pyproject,
    user,
    localToml,
    parked,
    effective: { ...defaults, ...pyproject, ...repository, ...localToml, ...user },
    ...rest,
  };
}

function boot(layers: Layers = {}) {
  const dom = new JSDOM("<!DOCTYPE html><body>" + body + "</body>", { runScripts: "outside-only", pretendToBeVisual: true });
  const posts: Record<string, unknown>[] = [];
  Object.assign(dom.window, {
    acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posts.push(JSON.parse(JSON.stringify(message))) }),
  });
  dom.window.eval(script);
  const doc = dom.window.document;
  const emit = (data: unknown) => dom.window.dispatchEvent(new dom.window.MessageEvent("message", { data }));
  const must = <T extends HTMLElement = HTMLElement>(id: string) => {
    const node = doc.getElementById(id);
    if (!node) throw new Error("Missing #" + id);
    return node as T;
  };
  const change = (id: string, value: string) => {
    const input = must<HTMLInputElement>(id);
    input.value = value;
    input.dispatchEvent(new dom.window.Event("change"));
  };
  const status = (key: string) => must(key + "-status").querySelector(".badge")!;
  const slot = (key: string, side: "git" | "user") => must(key + "-" + side);
  emit(state(layers));
  return { dom, doc, posts, emit, must, change, status, slot, last: () => posts.at(-1) };
}

describe("project settings page", () => {
  it("names where each value comes from", () => {
    const view = boot({
      repository: { "app.process": "Orders.exe", timeout: 15, object_previews_share: true },
      user: { timeout: 30, "app.args": ["--demo"], slow_mo_ms: 250 },
      preferences: { "codeLens.mode": { value: "classes", scope: "workspace" } },
    });
    expect(view.status("app.process").textContent).toBe("Follows Git");
    expect(view.status("app.process").className).toBe("badge git");
    expect(view.status("timeout").textContent).toBe("User Setting (Overriding Git)");
    expect(view.status("timeout").className).toBe("badge user");
    expect(view.status("app.args").textContent).toBe("User Setting");
    expect(view.status("slow_mo_ms").textContent).toBe("User Setting");
    // Where Git sets nothing the value is yours, at the default.
    expect(view.status("backend").textContent).toBe("User Setting · default");
    expect(view.status("backend").className).toBe("badge user");
    expect(view.must("backend-row").className).toBe("setting tone-user");
    expect(view.status("object_previews_share").textContent).toBe("Follows Git");
    // A setting only Git decides, which Git leaves unset, is dulled.
    expect(view.status("inspector.writes.allow").textContent).toBe("Not set in Git");
    expect(view.must("inspector.writes.allow-row").classList.contains("unset")).toBe(true);
    expect(view.must("backend-row").classList.contains("unset")).toBe(false);
    expect(view.status("codeLens.mode").textContent).toBe("User Setting · this workspace");
  });

  it("does not animate the first render", () => {
    const view = boot({ repository: { timeout: 15 }, user: { timeout: 30 } });
    expect(view.must("timeout-row").classList.contains("switching")).toBe(false);
    expect(view.slot("timeout", "user").classList.contains("arrive")).toBe(false);
  });

  it("shows two slots per setting: in use, set but not in use, not set, or not available", () => {
    const view = boot({
      repository: { timeout: 15, "app.process": "Orders.exe" },
      user: { timeout: 30 },
      parked: { "app.process": "Other.exe" },
    });
    expect(view.slot("timeout", "git").className).toBe("slot git stored");
    expect(view.slot("timeout", "user").className).toBe("slot user on");
    expect(view.slot("app.process", "git").className).toBe("slot git on clear");
    // Your value set aside while you follow Git.
    expect(view.slot("app.process", "user").className).toBe("slot user stored");
    expect(view.slot("backend", "git").className).toBe("slot git unset");
    // Your side is lit at the default; there is nothing to go back to.
    expect(view.slot("backend", "user").className).toBe("slot user on");
    expect(view.slot("backend", "user").getAttribute("data-tip")).toBeNull();
    expect(view.slot("backend", "user").title).toContain("User Setting: the default");
    expect(view.slot("app.cwd", "git").className).toBe("slot na");
    expect(view.slot("app.cwd", "git").textContent).toBe("–");
    expect(view.slot("inspector.writes.allow", "user").className).toBe("slot na");
    expect(view.slot("reports.keep", "git").className).toBe("slot na");
    expect(view.must("legend").textContent).toBe("User setGit setUser set but Git in useGit set but overridden–Not available");
    // The slots come first in each row, and the row is washed in the colour of the value in use.
    expect(view.must("timeout-row").firstElementChild!.className).toBe("slots");
    expect(view.must("timeout-row").className).toBe("setting tone-user");
    expect(view.must("app.process-row").className).toBe("setting tone-git");
    // A default is your User Setting, so its row is washed blue too.
    expect(view.must("app.cwd-row").className).toBe("setting tone-user");
    expect(view.must("backend-row").className).toBe("setting tone-user");
  });

  it("edits the side in use: Git when following it, yours when overriding or only the default applies", () => {
    const view = boot({ repository: { "app.process": "Orders.exe", timeout: 15 }, user: { timeout: 30 } });
    expect(view.must("app.process").parentElement!.className).toBe("controls edits-git");
    view.change("app.process", "Billing.exe");
    expect(view.last()).toMatchObject({ type: "change", side: "git", key: "app.process", value: "Billing.exe", remove: false });
    view.emit(state({ repository: { "app.process": "Billing.exe", timeout: 15 }, user: { timeout: 30 } }));
    view.change("timeout", "45");
    expect(view.last()).toMatchObject({ type: "change", side: "user", key: "timeout", value: 45 });
    view.emit(state({ repository: { "app.process": "Billing.exe", timeout: 15 }, user: { timeout: 45 } }));
    view.must("backend-uia").click();
    expect(view.last()).toMatchObject({ type: "change", side: "user", key: "backend", value: "uia" });
    view.emit(state({ repository: { "app.process": "Billing.exe", timeout: 15 }, user: { timeout: 45, backend: "uia" } }));
    view.change("inspector.writes.allow", "A.B.C");
    expect(view.last()).toMatchObject({ type: "change", side: "git", key: "inspector.writes.allow", value: ["A.B.C"] });
  });

  it("switches a row to Git or to your value from its slots", () => {
    const view = boot({ repository: { timeout: 15 }, user: { timeout: 30 } });
    view.slot("timeout", "git").click();
    expect(view.last()).toEqual({ type: "use", side: "git", key: "timeout" });
    // Shown at once, before the save is confirmed, and held until it is.
    expect(view.status("timeout").textContent).toBe("Follows Git");
    expect(view.must<HTMLInputElement>("timeout").value).toBe("15");
    expect(view.must("timeout-row").classList.contains("pending")).toBe(true);
    expect(view.slot("timeout", "user").title).toBe("Updating…");
    view.slot("timeout", "user").click();
    expect(view.last()).toEqual({ type: "use", side: "git", key: "timeout" });
    view.emit({ type: "committed", key: "timeout" });
    view.emit(state({ repository: { timeout: 15 }, parked: { timeout: 30 } }));
    expect(view.must("timeout-row").classList.contains("pending")).toBe(false);
    expect(view.status("timeout").textContent).toBe("Follows Git");
    expect(view.slot("timeout", "user").title).toBe("User Setting: 30 · use it again");
    // The switch animates: Git's tab grows in, the User Setting's folds back, the row tint fades.
    expect(view.must("timeout-row").classList.contains("switching")).toBe(true);
    expect(view.must("timeout-row").style.getPropertyValue("--wash-from")).toBe("var(--wash-user)");
    expect(view.slot("timeout", "git").classList.contains("arrive")).toBe(true);
    expect(view.slot("timeout", "user").classList.contains("leave")).toBe(true);
    expect(view.must("backend-row").classList.contains("switching")).toBe(false);
    view.slot("timeout", "user").click();
    expect(view.last()).toEqual({ type: "use", side: "user", key: "timeout" });
  });

  it("keeps a switch held through unrelated updates and puts it back if the save fails", () => {
    const view = boot({ repository: { timeout: 15 }, user: { timeout: 30 } });
    view.slot("timeout", "git").click();
    // Another update before the save is confirmed still shows the switch, held.
    view.emit(state({ repository: { timeout: 15 }, user: { timeout: 30 } }));
    expect(view.status("timeout").textContent).toBe("Follows Git");
    expect(view.must("timeout-row").classList.contains("pending")).toBe(true);
    view.emit({ type: "error", message: "Save or close wintestkit.yaml in the text editor first.", key: "timeout" });
    expect(view.status("timeout").textContent).toBe("User Setting (Overriding Git)");
    expect(view.must("timeout-row").classList.contains("pending")).toBe(false);
    expect(view.must("status").textContent).toContain("Save or close");
  });

  it("removes your value at once, and says what is used instead", () => {
    const view = boot({ repository: { timeout: 15 }, user: { timeout: 30, slow_mo_ms: 250 } });
    // An arrow beside the name takes your value back to the default; the slot stays as it is.
    expect(view.must("timeout-reset").title).toBe("Return to default");
    expect(view.must("slow_mo_ms-reset").title).toBe("Return to default");
    expect(view.must("slow_mo_ms-reset").getAttribute("aria-label")).toMatch(/^Return to default: /);
    expect(view.slot("slow_mo_ms", "user").hasAttribute("data-tip")).toBe(false);
    expect(view.slot("slow_mo_ms", "user").querySelector(".cross")).toBeNull();
    // Nothing to take back where Git or the default is in use.
    expect(view.doc.getElementById("backend-reset")).toBeNull();
    view.slot("slow_mo_ms", "user").click();
    expect(view.last()).not.toEqual({ type: "clear", side: "user", key: "slow_mo_ms" });
    view.must("slow_mo_ms-reset").click();
    expect(view.last()).toEqual({ type: "clear", side: "user", key: "slow_mo_ms" });
    // Where Git sets a value, yours becomes the default and still comes first.
    const other = boot({ repository: { timeout: 15 }, user: { timeout: 30 } });
    other.must("timeout-reset").click();
    expect(other.last()).toMatchObject({ type: "change", side: "user", key: "timeout", value: 10, remove: false });
  });

  it("asks before removing a Git value", () => {
    const view = boot({ repository: { "app.close_existing": true } });
    const dialog = view.must("confirm");
    expect(view.slot("app.close_existing", "git").getAttribute("data-tip")).toBe("Remove the Git value and use the default");
    view.slot("app.close_existing", "git").click();
    expect(dialog.hasAttribute("open")).toBe(true);
    expect(view.must("confirm-text").textContent).toBe(
      "The Git value of Close running copy before launch will be deleted from wintestkit.yaml for everyone. The default (off) will be used.",
    );
    expect(view.doc.activeElement?.id).toBe("confirm-cancel");
    view.must("confirm-cancel").click();
    expect(dialog.hasAttribute("open")).toBe(false);
    expect(view.last()).toEqual({ type: "ready" });
    view.slot("app.close_existing", "git").click();
    view.must("confirm-remove").click();
    expect(dialog.hasAttribute("open")).toBe(false);
    expect(view.last()).toEqual({ type: "clear", side: "git", key: "app.close_existing" });
  });

  it("keeps a pyproject.toml value, which this page can't remove", () => {
    const view = boot({ pyproject: { python_paths: [".", "pages"] } });
    const git = view.slot("python_paths", "git");
    expect(view.status("python_paths").textContent).toBe("Follows Git");
    expect(git.className).toBe("slot git on");
    expect(git.getAttribute("data-tip")).toBeNull();
    expect(git.title).toBe('Git: ., pages · Set in pyproject.toml. Edits here go to wintestkit.yaml, which comes first.');
    git.click();
    expect(view.last()).toEqual({ type: "ready" });
    view.change("python_paths", ".");
    expect(view.last()).toMatchObject({ type: "change", side: "git", key: "python_paths", value: ["."] });
  });

  it("edits a list with one item per line", () => {
    const view = boot({ repository: { "app.companions": ["Viewer.exe"] }, user: { "app.args": ["--demo", "--fast"] } });
    const args = view.must<HTMLTextAreaElement>("app.args");
    expect(args.tagName).toBe("TEXTAREA");
    expect(args.value).toBe("--demo\n--fast");
    expect(args.rows).toBe(2);
    view.change("app.args", "--demo\n\n  --slow \n");
    expect(view.last()).toMatchObject({ type: "change", side: "user", key: "app.args", value: ["--demo", "--slow"], remove: false });
    // An emptied box takes your value away where that means the same, and is an empty list for Git.
    const other = boot({ repository: { "app.companions": ["Viewer.exe"] }, user: { "app.args": ["--demo"] } });
    other.change("app.args", "");
    expect(other.last()).toMatchObject({ type: "change", side: "user", key: "app.args", remove: true });
    const git = boot({ repository: { "app.companions": ["Viewer.exe"] } });
    git.change("app.companions", "");
    expect(git.last()).toMatchObject({ type: "change", side: "git", key: "app.companions", value: [], remove: false });
  });

  it("edits environment variables with one NAME=value per line", () => {
    const view = boot({ user: { "app.env": { MODE: "test", QUERY: "a=b" } } });
    const box = view.must<HTMLTextAreaElement>("app.env");
    expect(box.value).toBe("MODE=test\nQUERY=a=b");
    view.change("app.env", "MODE = live\n\nQUERY=a=b\nEMPTY=");
    expect(view.last()).toMatchObject({ type: "change", side: "user", key: "app.env", value: { MODE: "live", QUERY: "a=b", EMPTY: "" }, remove: false });
    const wrong = boot();
    const posts = wrong.posts.length;
    wrong.change("app.env", "MODE");
    expect(wrong.must("status").textContent).toContain("“MODE” has no = sign.");
    wrong.change("app.env", "=x");
    expect(wrong.must("status").textContent).toContain("has no name.");
    wrong.change("app.env", "A=1\nA=2");
    expect(wrong.must("status").textContent).toContain("A is there twice.");
    expect(wrong.posts).toHaveLength(posts);
    const cleared = boot({ user: { "app.env": { MODE: "test" } } });
    cleared.change("app.env", "");
    expect(cleared.last()).toMatchObject({ key: "app.env", remove: true });
    // The box is read line by line, so a value of several lines is left to the file.
    expect(boot({ user: { "app.env": { CERT: "one\ntwo" } } }).must<HTMLTextAreaElement>("app.env").disabled).toBe(true);
  });

  it("shows a size in MB and keeps it in bytes", () => {
    const view = boot();
    expect(view.must<HTMLInputElement>("replay_max_bytes").value).toBe("100");
    view.change("replay_max_bytes", "1.5");
    expect(view.last()).toMatchObject({ type: "change", side: "user", key: "replay_max_bytes", value: 1572864, remove: false });
    const wrong = boot({ user: { replay_max_bytes: 5 * 1048576 } });
    expect(wrong.must<HTMLInputElement>("replay_max_bytes").value).toBe("5");
    const posts = wrong.posts.length;
    wrong.change("replay_max_bytes", "0");
    expect(wrong.must("status").textContent).toContain("Enter a number above 0, like 100.");
    expect(wrong.posts).toHaveLength(posts);
  });

  it("takes the debugging port away when its box is emptied", () => {
    const view = boot({ user: { "app.webview_debug_port": 9223 } });
    view.change("app.webview_debug_port", "70000");
    expect(view.must("status").textContent).toContain("Enter a number from 1 to 65535.");
    view.change("app.webview_debug_port", "");
    expect(view.last()).toMatchObject({ type: "change", side: "user", key: "app.webview_debug_port", remove: true });
    // Git's value is only removed with the Git icon.
    const git = boot({ repository: { "app.webview_debug_port": 9223 } });
    git.change("app.webview_debug_port", "");
    expect(git.must("status").textContent).toContain("To remove it from Git, use the Git icon.");
    expect(git.must<HTMLInputElement>("app.webview_debug_port").value).toBe("9223");
  });

  it("takes your own property names line by line, and says that they are added to the ones in Git", () => {
    const view = boot({ repository: { property_aliases: { Status: "DataContext.Status" } }, user: { property_aliases: { Total: "DataContext.Total" } } });
    expect(view.status("property_aliases").textContent).toBe("User Setting (Added to Git)");
    expect(view.must<HTMLTextAreaElement>("property_aliases").value).toBe("Total=DataContext.Total");
    view.change("property_aliases", "Total = DataContext.Sum");
    expect(view.last()).toMatchObject({ type: "change", side: "user", key: "property_aliases", value: { Total: "DataContext.Sum" } });
    const wrong = boot();
    wrong.change("property_aliases", "Total");
    expect(wrong.must("status").textContent).toContain("Write one name=property per line.");
  });

  it("words each choice plainly and keeps the file's own values", () => {
    const view = boot();
    const choices = (key: string) => [...view.must(key).querySelectorAll("button")].map((button) => button.textContent);
    expect(view.must("launch-label").textContent).toBe("How terminal and CI runs get the app");
    expect(choices("launch")).toEqual(["Start a fresh copy", "Use the running app"]);
    expect(choices("actionability")).toEqual(["is there", "can be used"]);
    expect(choices("backend")).toEqual(["Automatic", "UI Automation only"]);
    view.must("launch-attach").click();
    expect(view.last()).toMatchObject({ type: "change", key: "launch", value: "attach" });
  });

  it("waits for a value when a slot has nothing to start from", () => {
    const view = boot();
    view.slot("app.path", "git").click();
    expect(view.last()).toEqual({ type: "ready" });
    expect(view.slot("app.path", "git").classList.contains("draft")).toBe(true);
    expect(view.must("app.path").parentElement!.className).toBe("controls edits-git");
    expect(view.doc.activeElement?.id).toBe("app.path");
    expect(view.must<HTMLInputElement>("app.path").placeholder).toBe("bin/Debug/Orders.exe");
    view.change("app.path", "bin/Release/Orders.exe");
    expect(view.last()).toMatchObject({ type: "change", side: "git", key: "app.path", value: "bin/Release/Orders.exe" });
    view.emit(state({ repository: { "app.path": "bin/Release/Orders.exe" } }));
    expect(view.slot("app.path", "git").className).toMatch(/^slot git on clear/);
  });

  it("removes your text value when its box is emptied, but never a Git value", () => {
    const view = boot({ repository: { "app.process": "Orders.exe" }, user: { report_dir: "out" } });
    view.change("report_dir", "");
    expect(view.last()).toEqual({ type: "change", side: "user", key: "report_dir", value: "", remove: true, versions: { "wintestkit.yaml": 1, "wintestkit.local.yaml": 1 } });
    view.emit(state({ repository: { "app.process": "Orders.exe" } }));
    const before = view.posts.length;
    view.change("app.process", "  ");
    expect(view.posts.length).toBe(before);
    expect(view.must<HTMLInputElement>("app.process").value).toBe("Orders.exe");
    expect(view.must("status").textContent).toContain("To remove it from Git, use the Git icon.");
  });

  it("keeps the click that ends an edit", async () => {
    const view = boot({ repository: { timeout: 5, launch: "per-test" } });
    const press = (name: string) => view.dom.window.dispatchEvent(new view.dom.window.Event(name));
    const choice = view.must("launch-attach");
    press("pointerdown"); // on the choice: the number box loses the focus and reports its change
    view.must("timeout").focus();
    view.change("timeout", "7");
    view.must("timeout").blur();
    view.emit(state({ repository: { timeout: 7, launch: "per-test" }, dirty: true }));
    await new Promise((resolve) => setTimeout(resolve));
    expect(view.doc.contains(choice)).toBe(true);
    press("pointerup");
    choice.click();
    expect(view.posts.filter((post) => post.type === "change")).toMatchObject([
      { key: "timeout", value: 7 }, { key: "launch", value: "attach" },
    ]);
    expect(view.must("launch-attach").getAttribute("aria-checked")).toBe("true");
    // Pressing and releasing somewhere without a button draws what came in meanwhile.
    press("pointerdown");
    view.emit({ type: "committed", key: "timeout" });
    view.emit(state({ repository: { timeout: 9, launch: "attach" }, dirty: true }));
    expect(view.must<HTMLInputElement>("timeout").value).toBe("7");
    press("pointerup");
    await new Promise((resolve) => setTimeout(resolve));
    expect(view.must<HTMLInputElement>("timeout").value).toBe("9");
  });

  it("switches a setting's side while another change is on its way", () => {
    const view = boot({ repository: { timeout: 5, launch: "attach" } });
    view.change("timeout", "7");
    view.slot("launch", "user").click();
    expect(view.posts.slice(-2)).toMatchObject([{ type: "change", key: "timeout" }, { type: "use", key: "launch", side: "user" }]);
  });

  it("shows quick further edits at once and sends the latest of each when it is its turn", () => {
    const view = boot();
    const sent = () => view.posts.filter((post) => post.type === "change").map((post) => [post.key, post.value]);
    view.change("timeout", "20");
    view.change("timeout", "25");
    view.change("slow_mo_ms", "50");
    view.change("timeout", "30");
    expect(sent()).toEqual([["timeout", 20]]);
    expect(view.must<HTMLInputElement>("timeout").value).toBe("30");
    expect(view.must<HTMLInputElement>("slow_mo_ms").value).toBe("50");
    // Any reply ends the page-wide wait, but this setting waits until its own save is confirmed.
    view.emit(state({ user: { timeout: 20 } }));
    expect(sent()).toEqual([["timeout", 20], ["slow_mo_ms", 50]]);
    view.emit({ type: "committed", key: "timeout" });
    view.emit(state({ user: { timeout: 20 } }));
    expect(sent()).toEqual([["timeout", 20], ["slow_mo_ms", 50], ["timeout", 30]]);
    view.emit({ type: "committed", key: "slow_mo_ms" });
    view.emit({ type: "committed", key: "timeout" });
    view.emit(state({ user: { timeout: 30, slow_mo_ms: 50 } }));
    expect(sent()).toHaveLength(3);
    expect(view.must<HTMLInputElement>("timeout").value).toBe("30");
  });

  it("never leaves an unsaved value on screen without saying why", () => {
    const view = boot({ user: { timeout: 5 } });
    const box = () => view.must<HTMLInputElement>("timeout");
    view.change("timeout", "-3");
    // Refused on the page, in its own words, and marked red with what was typed.
    expect(view.posts.filter((post) => post.type === "change")).toEqual([]);
    expect(view.must("status").textContent).toBe("Enter a number above 0, like 10.✕");
    expect([box().value, box().className, box().title]).toEqual(["-3", "invalid", "Enter a number above 0, like 10."]);
    // Saving something else keeps both.
    view.change("slow_mo_ms", "50");
    view.emit({ type: "committed", key: "slow_mo_ms" });
    view.emit(state({ user: { timeout: 5, slow_mo_ms: 50 } }));
    expect(view.must("status").hidden).toBe(false);
    expect(box().value).toBe("-3");
    // Without the message the saved value is back.
    view.must("dismiss").click();
    expect([box().value, box().className]).toEqual(["5", ""]);
    // A good value the extension couldn't save is taken back, with the reason.
    view.change("timeout", "7");
    view.emit({ type: "error", message: "wintestkit.local.yaml was changed outside this page.", key: "timeout", restore: true });
    expect([box().value, box().className]).toEqual(["5", ""]);
    expect(view.must("status").textContent).toContain("changed outside this page");
  });

  it("shows a new value at once and holds the setting until its save is confirmed", () => {
    const view = boot({ repository: { input_mode: "pattern" } });
    view.must("input_mode-mouse").click();
    expect(view.last()).toMatchObject({ type: "change", side: "git", key: "input_mode", value: "mouse" });
    expect(view.must("input_mode-mouse").getAttribute("aria-checked")).toBe("true");
    expect(view.must("input_mode-row").classList.contains("pending")).toBe(true);
    // A failed save puts the saved value back.
    view.emit({ type: "error", message: "wintestkit.yaml was changed outside this page.", key: "input_mode", restore: true });
    expect(view.must("input_mode-pattern").getAttribute("aria-checked")).toBe("true");
    expect(view.must("input_mode-row").classList.contains("pending")).toBe(false);
    // Turning a switch on shows at once too, as your value over the default.
    view.must("app.close_existing").click();
    expect(view.must("app.close_existing").getAttribute("aria-checked")).toBe("true");
    expect(view.status("app.close_existing").textContent).toBe("User Setting");
  });

  it("keeps unfinished typing and the selection across a refresh", () => {
    const view = boot({ repository: { "app.process": "Orders.exe" } });
    const input = view.must<HTMLInputElement>("app.process");
    input.focus();
    input.value = "Orders.e";
    input.setSelectionRange(2, 4);
    view.emit(state({ repository: { "app.process": "Orders.exe" }, user: { timeout: 12 } }));
    const again = view.must<HTMLInputElement>("app.process");
    expect(again).not.toBe(input);
    expect(view.doc.activeElement).toBe(again);
    expect(again.value).toBe("Orders.e");
    expect([again.selectionStart, again.selectionEnd]).toEqual([2, 4]);
  });

  it("moves through a choice with the arrow keys, one tab stop per group", () => {
    const view = boot();
    const pattern = view.must("input_mode-pattern");
    expect(pattern.tabIndex).toBe(-1);
    expect(view.must("input_mode-mouse").tabIndex).toBe(0);
    view.must("input_mode-mouse").dispatchEvent(new view.dom.window.KeyboardEvent("keydown", { key: "ArrowLeft" }));
    expect(view.last()).toMatchObject({ type: "change", side: "user", key: "input_mode", value: "pattern" });
  });

  it("keeps sharing captures off until Git saves them", () => {
    const view = boot({ repository: { object_previews: false } });
    expect(view.must<HTMLButtonElement>("object_previews_share").disabled).toBe(true);
    expect(view.must("object_previews_share-requires").textContent).toBe("Turn on “Save Check Element captures” first.");
    expect(view.must("object_previews_share-requires").previousElementSibling?.className).toBe("separator");
    // Your own value does not decide for the repository.
    view.emit(state({ repository: { object_previews: false }, user: { object_previews: true } }));
    expect(view.must<HTMLButtonElement>("object_previews_share").disabled).toBe(true);
    view.emit(state());
    expect(view.must<HTMLButtonElement>("object_previews_share").disabled).toBe(false);
  });

  it("warns about an absolute executable path in Git only", () => {
    const view = boot({ repository: { "app.path": "C:\\Apps\\Orders.exe" } });
    expect(view.must("app.path-machine-warning").textContent).toContain("absolute path in Git");
    // The sign is enough: no separator dot between the status and the warning.
    expect(view.must("app.path-machine-warning").previousElementSibling?.className).toBe("badge git");
    view.emit(state({ repository: { "app.path": "bin/Orders.exe" }, user: { "app.path": "C:\\Apps\\Orders.exe" } }));
    expect(view.doc.getElementById("app.path-machine-warning")).toBeNull();
  });

  it("browses for the executable into the side the row edits", () => {
    const view = boot({ user: { "app.path": "C:\\Apps\\Orders.exe" } });
    view.must("app.path-browse").click();
    expect(view.last()).toEqual({ type: "browse", side: "user" });
  });

  it("opens either YAML file from the header", () => {
    const view = boot();
    expect(view.must("project-name").textContent).toBe("orders-tests");
    view.must("source-shared").click();
    expect(view.last()).toEqual({ type: "source", file: "wintestkit.yaml" });
    view.must("source-local").click();
    expect(view.last()).toEqual({ type: "source", file: "wintestkit.local.yaml" });
  });

  it("describes each setting under its name for the side it edits, and to screen readers", () => {
    const view = boot({ repository: { "app.path": "bin/Orders.exe" } });
    expect(view.must("app.path-description").textContent).toBe("The .exe to start for tests. A path relative to the project folder is recommended.");
    expect(view.must("app.path").getAttribute("aria-describedby")).toBe("app.path-status app.path-description");
  });

  it("floats an error above its setting until dismissed", () => {
    const view = boot();
    view.change("timeout", "abc");
    const status = view.must("status");
    expect(status.hidden).toBe(false);
    expect(status.textContent).toContain("Enter a number.");
    view.must("dismiss").click();
    expect(status.hidden).toBe(true);
    view.emit({ type: "error", message: "This setting is kept in Git only, for everyone.", key: "timeout" });
    expect(status.hidden).toBe(false);
  });

  it("marks an invalid value and says which file it is in", () => {
    const problem = { key: "replay_fps", label: "Replay capture rate", file: "wintestkit.local.yaml", kind: "outOfRange", rule: { minimum: 0, maximum: 30, default: 15 }, title: "Replay capture rate (FPS)", message: "wintestkit.local.yaml, line 1: replay_fps is 99." };
    const other = { key: "timeot", label: "", file: "wintestkit.yaml", kind: "unknown", inFile: true, title: "timeot is an unknown setting", message: "wintestkit.yaml, line 4: timeot is an unknown setting. Did you mean timeout?" };
    const view = boot({ user: { replay_fps: 99 }, problems: [problem, other] });
    expect(view.must("replay_fps-row").classList.contains("setting-invalid")).toBe(true);
    expect(view.must("replay_fps-problem").textContent).toBe("Enter a number from 0 to 30, like 15. It's in wintestkit.local.yaml.");
    // Each problem has the setting's name on this page, what is wrong in the file, and its own button.
    expect(view.must("configuration-problem-title").textContent).toBe(problem.title);
    expect(view.must("configuration-problem-text").textContent).toBe(problem.message);
    expect(view.must("configuration-problem-text-2").textContent).toBe(other.message);
    expect(view.must("configuration-problem-action-2").textContent).toBe("Open YAML");
    view.must("configuration-problem-action-2").click();
    expect(view.last()).toEqual({ type: "openProblem", file: "wintestkit.yaml", key: "timeot" });
    view.must("configuration-problem-action").click();
    expect(view.doc.activeElement?.id).toBe("replay_fps");
  });

  it("offers to open a YAML file that can't be read", () => {
    const parse = { key: "", label: "Settings", file: "wintestkit.yaml", kind: "parseError", inFile: true, title: "wintestkit.yaml can't be read", message: "wintestkit.yaml, line 4: a tab isn't allowed here. Use spaces." };
    const view = boot({ problems: [parse] });
    expect(view.doc.getElementById("timeout")).toBeNull();
    expect(view.must("fields").textContent).toBe("Open YAML to fix wintestkit.yaml before editing settings.");
    view.must("configuration-problem-action").click();
    expect(view.last()).toEqual({ type: "openProblem", file: "wintestkit.yaml", key: "" });
  });

  it("scrolls to a setting another view sends you to", () => {
    const view = boot();
    view.emit({ type: "focus", key: "object_previews_share" });
    expect(view.must("object_previews_share-row").className).toContain("revealed");
  });

  it("styles the slots and keeps invalid rows out of the reveal accent", () => {
    const css = readFileSync(join(here, "../../media/settings/editor.css"), "utf8");
    expect(css).toContain(".setting.revealed:not(.setting-invalid)");
    expect(css).toContain(".slot.clear:hover .cross");
    expect(css).toContain(".controls.edits-git input");
    expect(css).toContain(".setting.tone-user");
    expect(css).toContain("@keyframes arrive");
    expect(css).toMatch(/prefers-reduced-motion[\s\S]*\.slots > \.slot\.arrive/);
    expect(css).not.toContain("8b5cf6");
  });

  it("shows unsaved changes in a bar along the bottom, counted for Git and for you", () => {
    const view = boot();
    expect(view.must("unsaved").hidden).toBe(true);
    view.emit(state({ dirty: true, unsaved: { git: 1, user: 2 } }));
    expect(view.must("unsaved").hidden).toBe(false);
    expect(view.must("unsaved-count").textContent).toBe("3 unsaved changes");
    const chips = [...view.must("unsaved-where").querySelectorAll(".unsaved-chip")];
    expect(chips.map((chip) => chip.textContent)).toEqual(["1 Git", "2 User"]);
    expect(chips.map((chip) => chip.querySelector("svg") !== null)).toEqual([true, true]);
    view.emit(state({ dirty: true, unsaved: { git: 0, user: 1 } }));
    expect(view.must("unsaved-count").textContent).toBe("1 unsaved change");
    expect(view.must("unsaved-where").textContent).toBe("1 User");
  });

  it("saves with the button or Ctrl+S, and discards with Discard", () => {
    const view = boot({ dirty: true, unsaved: { git: 1, user: 0 } });
    view.must("unsaved-save").click();
    expect(view.last()).toEqual({ type: "save" });
    view.doc.dispatchEvent(new view.dom.window.KeyboardEvent("keydown", { key: "s", ctrlKey: true }));
    expect(view.posts.filter((post) => post.type === "save")).toHaveLength(2);
    view.must("unsaved-discard").click();
    expect(view.last()).toEqual({ type: "discard" });
    // While saving, both buttons wait.
    view.emit(state({ dirty: true, saving: true, unsaved: { git: 1, user: 0 } }));
    expect(view.must<HTMLButtonElement>("unsaved-save").disabled).toBe(true);
    expect(view.must("unsaved-save").textContent).toContain("Saving…");
    view.must("unsaved-save").click();
    expect(view.posts.filter((post) => post.type === "save")).toHaveLength(2);
  });

  it("does not save with Ctrl+S when nothing changed", () => {
    const view = boot();
    view.doc.dispatchEvent(new view.dom.window.KeyboardEvent("keydown", { key: "s", ctrlKey: true }));
    expect(view.posts.some((post) => post.type === "save")).toBe(false);
  });

  it("holds the page while the server restarts and lets go once it is ready", async () => {
    const view = boot({ dirty: true, unsaved: { git: 1, user: 0 } });
    const restart = view.must("restart");
    view.emit({ type: "restart", step: "stopping" });
    expect(restart.hidden).toBe(false);
    expect(view.must("fields").hasAttribute("inert")).toBe(true);
    expect(view.must("restart-saved").className).toBe("ok");
    expect(view.must("restart-stopping").className).toBe("run");
    view.emit({ type: "restart", step: "starting" });
    expect(view.must("restart-stopping").className).toBe("ok");
    expect(view.must("restart-starting").className).toBe("run");
    view.emit({ type: "restart", step: "done" });
    expect(view.must("restart-starting").className).toBe("ok");
    expect(view.must("restart-title").textContent).toBe("Ready");
    await new Promise((resolve) => setTimeout(resolve, 1100));
    expect(restart.hidden).toBe(true);
    expect(view.must("fields").hasAttribute("inert")).toBe(false);
  });

  it("keeps the card up with the log when the server doesn't start", () => {
    const view = boot();
    view.emit({ type: "restart", step: "stopping" });
    view.emit({ type: "restart", step: "starting" });
    view.emit({ type: "restart", step: "failed", message: "Error: python exited." });
    expect(view.must("restart-title").textContent).toBe("The server didn't start");
    expect(view.must("restart-text").textContent).toContain("python exited");
    expect(view.must("restart-starting").className).toBe("bad");
    expect((view.must("restart").querySelector(".restart-actions") as HTMLElement).hidden).toBe(false);
    view.must("restart-log").click();
    expect(view.last()).toEqual({ type: "showLog" });
  });

  it("shows only the settings that hold every searched word, and all of them again when it is cleared", () => {
    const view = boot();
    const labels = () => [...view.doc.querySelectorAll(".setting .title label")].map((label) => label.textContent);
    const groups = () => [...view.doc.querySelectorAll("#fields h3")].map((title) => title.textContent);
    const all = labels();
    const search = view.must<HTMLInputElement>("search");
    const type = (text: string) => { search.value = text; search.dispatchEvent(new view.dom.window.Event("input")); };
    type("  Slow_MO ");
    expect(labels()).toEqual([settingFields.find((field) => field.key === "slow_mo_ms")!.label]);
    expect(groups()).toHaveLength(1);
    type("fresh copy");
    expect(view.doc.getElementById("app.path")).toBeNull();
    expect(labels().length).toBeGreaterThan(0);
    type("no such thing");
    expect(view.must("fields").textContent).toBe("No settings match “no such thing”. Clear the search");
    view.must("search-clear").click();
    expect([labels(), search.value, view.doc.activeElement]).toEqual([all, "", search]);
    // What is typed stays when the page is rebuilt, and Escape clears it.
    type("timeout");
    view.emit(state({ user: { timeout: 40 } }));
    expect(labels().length).toBeLessThan(all.length);
    search.dispatchEvent(new view.dom.window.KeyboardEvent("keydown", { key: "Escape" }));
    expect(labels()).toEqual(all);
  });

  it("goes to the search with Ctrl+F, and out of it to show a setting it hides", () => {
    const view = boot();
    const search = view.must<HTMLInputElement>("search");
    view.doc.dispatchEvent(new view.dom.window.KeyboardEvent("keydown", { key: "f", ctrlKey: true }));
    expect(view.doc.activeElement).toBe(search);
    search.value = "slow_mo";
    search.dispatchEvent(new view.dom.window.Event("input"));
    view.emit({ type: "focus", key: "app.path" });
    expect([search.value, view.doc.activeElement?.id]).toEqual(["", "app.path"]);
  });

  it("shows the end of a path that doesn't fit, and all of it in the tooltip", () => {
    const path = "C:\\Program Files\\Orders\\bin\\Orders.exe";
    const view = boot({ user: { "app.path": path } });
    Object.defineProperty(view.dom.window.HTMLElement.prototype, "scrollWidth", { get: () => 480 });
    view.dom.window.dispatchEvent(new view.dom.window.Event("resize"));
    expect(view.must("app.path")).toMatchObject({ title: path, scrollLeft: 480 });
    // Not while it is being typed in.
    const box = view.must("app.path");
    box.focus();
    box.scrollLeft = 0;
    view.dom.window.dispatchEvent(new view.dom.window.Event("resize"));
    expect(box.scrollLeft).toBe(0);
  });

  it("never shows your slot as empty: with no value of yours it offers the default", () => {
    const view = boot({ repository: { "app.process": "Orders.exe", timeout: 30 } });
    expect(view.slot("app.process", "user").className).toBe("slot user stored");
    expect(view.slot("app.process", "user").title).toBe("User Setting · use it instead of Git");
    expect(view.slot("timeout", "user").className).toBe("slot user stored");
    expect(view.slot("timeout", "user").title).toMatch(/^User Setting: the default, .+ · use it instead of Git$/);
    // Git can still be empty.
    expect(view.slot("backend", "git").className).toBe("slot git unset");
  });
});
