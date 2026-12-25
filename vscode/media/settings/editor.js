(function () {
  const vscode = acquireVsCodeApi();
  const fields = document.getElementById("fields");
  const status = document.getElementById("status");
  const GIT_FILE = "wintestkit.yaml";
  const USER_FILE = "wintestkit.local.yaml";
  let state;
  // The page shows a change (a new value, or a switch between Git and the User Setting) as soon as
  // it is made: state is the extension's last state with those changes applied. Until the
  // extension confirms the save, that setting can't be switched, and another change to it waits.
  let confirmedState;
  const optimistic = new Map();
  let busy = false;
  // Changes made while another is on its way, the latest for each setting. They are shown at once and
  // sent when it is their turn.
  const waiting = new Map();
  const renderedValues = new WeakMap();
  // Settings whose slot was chosen while there is no value to start from: the row waits for one.
  const drafts = new Map();
  // Which side each setting used at the last render, and switches still animating. The page is
  // rebuilt on every update, so a switch caught mid-way carries on from where it was.
  const shownSides = new Map();
  const switches = new Map();
  const SWITCH_MS = 650;
  // The choice each option group showed at the last render, so a new one can slide across.
  const shownChoices = new Map();
  const highlightColors = [
    ["Red", "#FF0000"],
    ["Orange", "#FF8C00"],
    ["Yellow", "#FFD600"],
    ["Green", "#00C853"],
    ["Blue", "#1E90FF"],
    ["Purple", "#AA00FF"],
    ["White", "#FFFFFF"],
  ];
  // Replay outlines sit on a white edge, so white and yellow would barely show there.
  const colorPalettes = {
    replay_color: [
      ["Blue", "#0064C2"],
      ["Pink", "#D6409F"],
      ["Red", "#FF0000"],
      ["Orange", "#FF8C00"],
      ["Green", "#00C853"],
      ["Purple", "#AA00FF"],
    ],
  };
  const sliders = {
    "app.startup_timeout": { min: 1, max: 120, step: 1, unit: "s" },
    "app.close_timeout": { min: 1, max: 60, step: 1, unit: "s" },
    timeout: { min: 1, max: 120, step: 1, unit: "s" },
    slow_mo_ms: { min: 0, max: 2000, step: 50, unit: "ms" },
    replay_fps: { min: 1, max: 30, step: 1, unit: "fps" },
  };
  function post(message) {
    vscode.postMessage(message);
  }
  // Errors float above the setting they are about, with a button to dismiss them; one that is
  // about no setting in particular floats at the top right.
  let errorKey;
  // The setting last edited, which is what an error from the extension is about.
  let lastKey;
  // Text boxes whose value was not saved, with what was typed and why it was refused: they stay red,
  // and keep that text, until a change to the setting is saved or the message is dismissed.
  const invalid = new Map();
  function markInvalid(input, key) {
    input.className = "invalid";
    input.setAttribute("aria-invalid", "true");
    input.value = invalid.get(key).text;
    input.title = invalid.get(key).message;
  }
  const dismiss = document.createElement("button");
  dismiss.id = "dismiss";
  dismiss.className = "dismiss";
  dismiss.textContent = "✕";
  dismiss.title = "Dismiss";
  dismiss.setAttribute("aria-label", "Dismiss error");
  dismiss.onclick = () => {
    status.hidden = true;
    // Without its message a value that wasn't saved looks like one that was: the saved one comes back.
    if (invalid.delete(errorKey) && state) render();
  };
  function placeError() {
    const target = errorKey ? document.getElementById(errorKey) : undefined;
    status.className = "error";
    if (!target || typeof target.getBoundingClientRect !== "function") {
      status.style.setProperty("top", "");
      status.style.setProperty("left", "");
      return;
    }
    const box = target.getBoundingClientRect();
    const scrollX = window.scrollX || 0;
    const scrollY = window.scrollY || 0;
    const height = status.offsetHeight || 0;
    const width = status.offsetWidth || 0;
    const above = box.top - height - 12 >= 12;
    status.className = "error anchored" + (above ? "" : " below");
    status.style.setProperty(
      "top",
      (above ? box.top + scrollY - height - 12 : box.bottom + scrollY + 12) + "px",
    );
    status.style.setProperty("left", Math.max(12, box.right + scrollX - width) + "px");
  }
  // `typed` is what the box held when it was refused; without `keep` the box shows the saved value again.
  function showError(message, key, typed, keep = true) {
    errorKey = key;
    const box = key ? document.getElementById(key) : undefined;
    if (keep && box && ["INPUT", "TEXTAREA"].includes(box.tagName) && !box.disabled) {
      invalid.set(key, { text: typed ?? box.value, message });
      markInvalid(box, key);
    }
    status.textContent = message;
    status.append(dismiss);
    status.hidden = false;
    placeError();
  }
  if (typeof window.addEventListener === "function")
    window.addEventListener("resize", () => {
      if (!status.hidden) placeError();
      fields.querySelectorAll("input[type='text']").forEach(showEnd);
    });
  document.getElementById("source-shared").onclick = () => post({ type: "source", file: GIT_FILE });
  document.getElementById("source-local").onclick = () => post({ type: "source", file: USER_FILE });
  function send(message) {
    busy = true;
    // What says why a box is red stays with it.
    if (!invalid.has(errorKey) || errorKey === message.key) status.hidden = true;
    post(message);
  }

  // Changes wait in the files until Save. The bar along the bottom says how many, for Git and for you.
  const unsavedBar = document.getElementById("unsaved");
  const saveButton = document.getElementById("unsaved-save");
  const discardButton = document.getElementById("unsaved-discard");
  let unsavedTimer;
  function unsavedChip(side, count) {
    const chip = element("span", "unsaved-chip " + side);
    chip.append(icon(side === "git" ? "git" : "person"), document.createTextNode(count + (side === "git" ? " Git" : " User")));
    return chip;
  }
  function renderUnsaved() {
    const counts = state.unsaved || { git: 0, user: 0 };
    const total = counts.git + counts.user;
    const show = !!state.dirty || !!state.saving;
    document.getElementById("unsaved-count").textContent = total
      ? total + " unsaved change" + (total === 1 ? "" : "s")
      : "Unsaved changes";
    const where = document.getElementById("unsaved-where");
    where.replaceChildren();
    if (counts.git) where.append(unsavedChip("git", counts.git));
    if (counts.user) where.append(unsavedChip("user", counts.user));
    saveButton.disabled = !!state.saving;
    discardButton.disabled = !!state.saving;
    saveButton.firstChild.textContent = state.saving ? "Saving… " : "Save ";
    document.body.classList.toggle("has-unsaved", show);
    if (unsavedTimer !== undefined && typeof clearTimeout === "function") clearTimeout(unsavedTimer);
    unsavedTimer = undefined;
    if (show) {
      unsavedBar.hidden = false;
      // On the next frame, so the bar slides in from below instead of appearing in place.
      const raise = () => unsavedBar.classList.add("on");
      if (typeof requestAnimationFrame === "function") requestAnimationFrame(raise);
      else raise();
    } else if (!unsavedBar.hidden) {
      unsavedBar.classList.remove("on");
      if (typeof setTimeout === "function")
        unsavedTimer = setTimeout(() => {
          unsavedTimer = undefined;
          unsavedBar.hidden = true;
        }, 450);
      else unsavedBar.hidden = true;
    }
  }
  function saveAll() {
    if (!state || (!state.dirty && !state.saving) || state.saving) return;
    status.hidden = true;
    post({ type: "save" });
  }
  saveButton.onclick = saveAll;
  discardButton.onclick = () => {
    status.hidden = true;
    post({ type: "discard" });
  };
  // The search box shows the settings whose name, description, choices, group or YAML key hold every word.
  const search = document.getElementById("search");
  function searched(field, group) {
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    const text = [field.label, field.key, group, ...Object.values(field.description ?? {}), ...Object.values(field.choiceLabels ?? {})].join("\n").toLowerCase();
    return words.every((word) => text.includes(word));
  }
  function setSearch(text) {
    search.value = text;
    if (state) render();
  }
  search.oninput = () => setSearch(search.value);
  search.onkeydown = (event) => {
    if (event.key === "Escape" && search.value) {
      event.preventDefault();
      setSearch("");
    }
  };
  document.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey) {
      const key = event.key.toLowerCase();
      if (key !== "s" && key !== "f") return;
      event.preventDefault();
      if (key === "s") saveAll();
      else {
        search.focus();
        search.select();
      }
    }
  });

  // After a save the server restarts to use the new settings; the page waits behind this card.
  const restart = document.getElementById("restart");
  let restartTimers = [];
  function restartStep(id, mark) {
    document.getElementById("restart-" + id).className = mark;
  }
  function clearRestartTimers() {
    if (typeof clearTimeout === "function") for (const timer of restartTimers) clearTimeout(timer);
    restartTimers = [];
  }
  function lockPage(locked) {
    for (const id of ["fields", "unsaved"]) {
      const node = document.getElementById(id);
      if (locked) node.setAttribute("inert", "");
      else node.removeAttribute("inert");
    }
  }
  function showRestart(message) {
    const title = document.getElementById("restart-title");
    const text = document.getElementById("restart-text");
    const actions = restart.querySelector(".restart-actions");
    if (message.step === "stopping" || message.step === "starting") {
      if (restart.hidden || restart.classList.contains("failed") || restart.classList.contains("done")) {
        clearRestartTimers();
        restart.className = "";
        restart.hidden = false;
        title.textContent = "Restarting WinTestKit";
        text.textContent = "Your settings are saved. The test server is restarting so it uses them. This page unlocks when it's ready.";
        actions.hidden = true;
        restartStep("saved", "ok");
        restartStep("stopping", "");
        restartStep("starting", "");
        document.getElementById("restart-slow").hidden = true;
        lockPage(true);
        const raise = () => restart.classList.add("on");
        if (typeof requestAnimationFrame === "function") requestAnimationFrame(raise);
        else raise();
        if (typeof setTimeout === "function")
          restartTimers.push(setTimeout(() => { document.getElementById("restart-slow").hidden = false; }, 8000));
      }
      if (message.step === "stopping") restartStep("stopping", "run");
      else {
        restartStep("stopping", "ok");
        restartStep("starting", "run");
      }
      return;
    }
    if (restart.hidden) return;
    document.getElementById("restart-slow").hidden = true;
    if (message.step === "done") {
      restartStep("stopping", "ok");
      restartStep("starting", "ok");
      restart.classList.add("done");
      title.textContent = "Ready";
      const close = () => closeRestart();
      if (typeof setTimeout === "function") restartTimers.push(setTimeout(close, 700));
      else close();
      return;
    }
    restartStep("starting", "bad");
    restart.classList.add("failed");
    title.textContent = "The server didn't start";
    text.textContent = "Your settings are saved, but WinTestKit couldn't start with them. Check the log, or change the setting back. " + (message.message || "");
    actions.hidden = false;
    document.getElementById("restart-log").focus();
  }
  function closeRestart() {
    clearRestartTimers();
    restart.classList.remove("on");
    lockPage(false);
    const hide = () => { restart.hidden = true; restart.className = ""; };
    if (typeof setTimeout === "function") restartTimers.push(setTimeout(hide, 250));
    else hide();
  }
  document.getElementById("restart-log").onclick = () => post({ type: "showLog" });
  document.getElementById("restart-close").onclick = closeRestart;
  function numberGuidance(rule) {
    let text = "Enter a number";
    if (rule.minimum > 0 && rule.minimum < 0.01) text += " above 0" + (rule.maximum !== undefined ? " and up to " + rule.maximum : ""); // a limit of 0.001 only says "not 0"
    else if (rule.minimum !== undefined && rule.maximum !== undefined) text += " from " + rule.minimum + " to " + rule.maximum;
    else if (rule.minimum !== undefined) text += " of at least " + rule.minimum;
    else if (rule.maximum !== undefined) text += " up to " + rule.maximum;
    return text + (rule.default !== undefined ? ", like " + rule.default + "." : ".");
  }
  // A number as the page shows it: bytes as MB, for example.
  const shownNumber = (field, value) => field.scale && typeof value === "number" ? Number((value / field.scale).toPrecision(6)) : value;
  function scaled(field, rule) {
    const part = (name) => rule[name] === undefined ? {} : { [name]: shownNumber(field, rule[name]) };
    return { ...rule, ...part("minimum"), ...part("maximum"), ...part("default") };
  }
  // Sends the changes that were made meanwhile, one at a time.
  function sendWaiting() {
    for (const [key, next] of [...waiting]) {
      if (busy) return;
      if (!optimistic.has(key)) change(next.field, next.raw, next.remove, next.side);
    }
  }
  // Saves a value to the side the row edits: Git (wintestkit.yaml) or yours (wintestkit.local.yaml,
  // or VS Code for a preference).
  function change(field, raw, remove, side) {
    lastKey = field.key;
    waiting.delete(field.key);
    try {
      let value = raw;
      if (!remove && field.kind === "number") {
        if (!value.trim()) throw new Error("Enter a number.");
        value = Number(value);
        if (!Number.isFinite(value)) throw new Error("Enter a finite number.");
        if (field.integer && !field.scale && !Number.isInteger(value)) throw new Error("Enter a whole number.");
        const limits = scaled(field, { ...field, minimum: field.minimum ?? 0 });
        if (value < limits.minimum || value > limits.maximum) throw new Error(numberGuidance(limits));
        if (field.scale) value = Math.max(field.minimum ?? 0, Math.round(value * field.scale));
      }
      if (!remove && field.kind === "boolean") value = raw === "true";
      if (!remove && field.kind === "list") value = raw.split("\n").map((line) => line.trim()).filter(Boolean);
      if (!remove && field.kind === "map") value = readMap(field, raw);
      const input = document.getElementById(field.key);
      if (input && renderedValues.has(input)) renderedValues.set(input, raw);
      if (busy || optimistic.has(field.key)) waiting.set(field.key, { type: "change", field, raw, side, value, remove });
      else {
        // Shown at once; the setting is held until the save is confirmed.
        optimistic.set(field.key, { type: "change", raw, side, value, remove, committed: false });
        send({ type: "change", side, key: field.key, value, remove, versions: state.versions });
      }
      state = predict(confirmedState);
      render();
    } catch (error) {
      showError(error.message, field.key, raw);
    }
  }
  // A mapping is typed as one NAME=value per line; the value is everything after the first =.
  function readMap(field, text) {
    const map = {};
    for (const line of text.split("\n")) {
      if (!line.trim()) continue;
      const at = line.indexOf("=");
      const name = line.slice(0, at).trim();
      if (at < 0 || !name) throw new Error("Write one " + field.line + " per line. “" + line.trim() + "” has no " + (at < 0 ? "= sign." : "name."));
      if (Object.hasOwn(map, name)) throw new Error(name + " is there twice. Keep one of them.");
      map[name] = line.slice(at + 1).trim();
    }
    return map;
  }
  function mapLines(value) {
    return Object.entries(value ?? {}).map(([name, text]) => name + "=" + text);
  }
  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function display(value) {
    return typeof value === "object" ? JSON.stringify(value) : String(value);
  }
  // What is wrong in the settings files, and which of it belongs to one setting.
  function problems() {
    return state.problems || [];
  }
  function problemOf(field) {
    return problems().find((problem) => problem.kind !== "parseError" && problem.key === field.key);
  }
  // A value in the words the page uses for it, for tooltips and messages.
  function words(field, value) {
    if (Array.isArray(value)) return value.length ? value.join(", ") : "none";
    if (field.kind === "map") return Object.keys(value ?? {}).join(", ") || "none";
    if (typeof value === "boolean") return value ? "on" : "off";
    return field.choiceLabels?.[value] ?? display(shownNumber(field, value));
  }
  // Drive, UNC and rooted paths only make sense where the file is in the same place.
  function isMachinePath(value) {
    return /^(?:[a-zA-Z]:|[\\/])/.test(String(value).trim());
  }
  const has = (object, key) => !!object && Object.hasOwn(object, key);

  // Where each setting's value comes from.
  function canGit(field) {
    return !field.localOnly && !field.preference;
  }
  function canUser(field) {
    return !field.repositoryOnly;
  }
  // The Git value: wintestkit.yaml, or pyproject.toml below it.
  function gitValue(field) {
    if (!canGit(field)) return undefined;
    if (has(state.repository, field.key)) return { value: state.repository[field.key], file: GIT_FILE };
    if (has(state.pyproject, field.key)) return { value: state.pyproject[field.key], file: "pyproject.toml" };
    return undefined;
  }
  // Your value: a VS Code preference, wintestkit.local.yaml, or wintestkit.local.toml below it.
  function userValue(field) {
    if (!canUser(field)) return undefined;
    if (field.preference) {
      const preference = state.preferences[field.key];
      return preference.scope ? { value: preference.value, file: "VS Code", scope: preference.scope } : undefined;
    }
    if (has(state.user, field.key)) return { value: state.user[field.key], file: USER_FILE };
    if (has(state.localToml, field.key)) return { value: state.localToml[field.key], file: "wintestkit.local.toml" };
    return undefined;
  }
  function origin(field) {
    return userValue(field) ? "user" : gitValue(field) ? "git" : "app";
  }
  // The value in use: yours, else Git's, else the default.
  function current(key) {
    const field = state.fields.find((item) => item.key === key);
    if (field?.preference) return state.preferences[key].value;
    const value = state.effective[key];
    return value === undefined ? field?.default : value;
  }
  // The side a row's control edits: the one in use, or yours when only the default applies.
  function editSide(field) {
    if (drafts.has(field.key)) return drafts.get(field.key);
    const from = origin(field);
    if (from !== "app") return from;
    return canUser(field) ? "user" : "git";
  }

  // Previews: small illustrations that show what a setting does.
  function miniWindow(body, className) {
    const win = element("div", "mini-window" + (className ? " " + className : ""));
    const bar = element("div", "mini-bar");
    for (let index = 0; index < 3; index++) bar.append(element("span", "dot"));
    win.append(bar, body);
    return win;
  }
  function inputPreview() {
    const mode = current("input_mode");
    const wrap = element("div", "compare");
    for (const [choice, caption] of [
      ["pattern", "Invokes the control through UI Automation. No pointer movement."],
      ["mouse", "Moves the real mouse pointer and clicks, as a person would."],
    ]) {
      const body = element("div", "demo-body");
      body.append(
        element("span", "mini-line wide"),
        element("span", "mini-line"),
        element("span", "mini-button target", "Save"),
        element("span", "cursor"),
      );
      const card = element("div", "option" + (choice === mode ? " selected" : ""));
      card.setAttribute("data-mode", choice);
      card.append(miniWindow(body), element("span", "caption", caption));
      wrap.append(card);
    }
    return wrap;
  }
  function scopePreview() {
    const scope = current("replay_scope");
    const wrap = element("div", "compare");
    for (const [choice, caption] of [
      ["window", "Records only the application window, with its open lists, menus and dialogs."],
      ["desktop", "Records the whole screen, including other windows and the taskbar."],
    ]) {
      const body = element("div", "demo-body");
      body.append(element("span", "mini-line wide"), element("span", "mini-line"));
      const frame = element("div", "screen " + choice);
      frame.append(
        element("span", "other"),
        miniWindow(body),
        element("span", "taskbar"),
      );
      const card = element("div", "option" + (choice === scope ? " selected" : ""));
      card.setAttribute("data-mode", choice);
      card.append(frame, element("span", "caption", caption));
      wrap.append(card);
    }
    return wrap;
  }
  function highlightPreview() {
    const color = String(current("highlight_color") ?? "#FF0000");
    const wrap = element("div", "highlight-demo");
    const body = element("div", "demo-body row");
    ["Open", "Save", "Close"].forEach((name) => {
      const button = element(
        "span",
        "mini-button" + (name === "Save" ? " highlighted" : ""),
        name,
      );
      if (name === "Save") button.style.setProperty("--highlight", color);
      body.append(button);
    });
    wrap.append(
      miniWindow(body),
      element(
        "span",
        "caption",
        current("highlight_actions") === true
          ? "Each element is outlined like this just before a test acts on it."
          : "Spy and the highlight commands outline an element like this. Turn on Flash elements during test runs to outline every action too.",
      ),
    );
    return wrap;
  }
  function replayColorPreview() {
    const color = String(current("replay_color") ?? "#0064C2");
    const wrap = element("div", "highlight-demo");
    const body = element("div", "demo-body row");
    ["Open", "Apply", "Close"].forEach((name) => {
      const button = element("span", "mini-button" + (name === "Apply" ? " replay-outlined" : ""), name);
      if (name === "Apply") button.style.setProperty("--act", color);
      body.append(button);
    });
    wrap.append(
      miniWindow(body),
      element(
        "span",
        "caption",
        "The report's replay outlines the element each action used like this, dashed just before the input and solid once it went out.",
      ),
    );
    return wrap;
  }
  const previews = {
    input_mode: inputPreview,
    replay_scope: scopePreview,
    replay_color: replayColorPreview,
    highlight_color: highlightPreview,
  };

  // Controls. Each takes the field and a view of its value: what to show, the side it edits, and
  // whether it is waiting for a first value.
  function textControl(field, view) {
    const input = document.createElement("input");
    input.id = field.key;
    input.type = "text";
    input.spellcheck = false;
    input.disabled = view.locked;
    input.value = view.blank ? "" : display(view.value ?? "");
    if (!input.value && field.placeholder)
      input.placeholder = field.placeholder[view.side === "git" ? "repository" : "user"];
    if (invalid.has(field.key) && !view.locked) markInvalid(input, field.key);
    else if (isPath(input)) input.title = input.value;
    renderedValues.set(input, input.value);
    // The browser goes back to the start of the text when the box is left.
    input.onblur = () => setTimeout(() => showEnd(input));
    input.onchange = () => input.value.trim() ? change(field, input.value, false, view.side) : emptied(field, view, input);
    return [input, input];
  }
  // An emptied box: your value is removed; a Git value is only removed with the Git icon.
  function emptied(field, view, input) {
    invalid.delete(field.key);
    input.className = "";
    input.setAttribute("aria-invalid", "false");
    if (view.side === "user" && userValue(field)?.file === USER_FILE) return change(field, "", true, "user");
    if (view.side === "git" && !view.blank) {
      input.value = renderedValues.get(input) ?? "";
      showError("Enter a value. To remove it from Git, use the Git icon.", field.key);
    }
  }
  // A path that doesn't fit shows its end, where the file's name is.
  const isPath = (input) => /[\\/]/.test(input.value);
  function showEnd(input) {
    if (input !== document.activeElement && isPath(input)) input.scrollLeft = input.scrollWidth;
  }
  // A list is typed one item to a line, and the box grows with it. A mapping is one NAME=value to a line.
  function listControl(field, view) {
    const map = field.kind === "map";
    const lines = view.blank ? [] : map ? mapLines(view.value) : (view.value ?? []);
    const input = document.createElement("textarea");
    input.id = field.key;
    input.spellcheck = false;
    // A value of several lines has no place in a box that is read line by line.
    const several = map && lines.some((line) => /[\r\n]/.test(line));
    input.disabled = view.locked || several;
    if (several) input.title = "A value has several lines. Edit it in the file.";
    input.value = lines.join("\n");
    if (field.placeholder) input.placeholder = field.placeholder[view.side === "git" ? "repository" : "user"];
    if (invalid.has(field.key) && !view.locked) markInvalid(input, field.key);
    renderedValues.set(input, input.value);
    fitList(input);
    input.oninput = () => fitList(input);
    input.onchange = () => {
      // An emptied box that would only repeat the default takes your value away; else it is an empty list.
      const mine = view.side === "user" && !gitValue(field) && [USER_FILE, "VS Code"].includes(userValue(field)?.file);
      const remove = !input.value.trim() && mine && !(map ? Object.keys(field.default ?? {}) : field.default ?? []).length;
      change(field, input.value, remove, view.side);
    };
    return [input, input];
  }
  function fitList(input) {
    input.rows = Math.min(8, input.value.split("\n").length);
  }
  function numberControl(field, view) {
    const wrap = element("div", "number");
    const config = sliders[field.key];
    const input = document.createElement("input");
    input.id = field.key;
    input.type = problemOf(field) ? "text" : "number";
    input.min = String(field.minimum ?? 0);
    if (field.maximum !== undefined) input.max = String(field.maximum);
    input.step = field.integer && !field.scale ? "1" : "any";
    input.value = view.blank ? "" : String(shownNumber(field, view.value) ?? "");
    if (field.placeholder) input.placeholder = field.placeholder[view.side === "git" ? "repository" : "user"];
    input.disabled = view.locked;
    if (invalid.has(field.key) && !view.locked) markInvalid(input, field.key);
    renderedValues.set(input, input.value);
    let range;
    if (config) {
      range = document.createElement("input");
      range.type = "range";
      range.id = field.key + "-slider";
      range.min = String(config.min);
      range.max = String(config.max);
      range.step = String(config.step);
      range.value = input.value;
      range.disabled = view.locked;
      range.setAttribute("aria-label", field.label + " slider");
      fillSlider(range);
      range.oninput = () => {
        input.value = range.value;
        fillSlider(range);
      };
      range.onchange = () => change(field, range.value, false, view.side);
      wrap.append(range);
    }
    input.onchange = () => {
      if (range) {
        range.value = input.value;
        fillSlider(range);
      }
      // A number without a default is optional, so its box can be emptied.
      if (field.default === undefined && !input.value.trim()) emptied(field, view, input);
      else change(field, input.value, false, view.side);
    };
    wrap.append(input);
    if (config) wrap.append(element("span", "unit", config.unit));
    return [wrap, input];
  }
  // How far along the slider is, for the coloured part of its track.
  function fillSlider(range) {
    const min = Number(range.min), max = Number(range.max), value = Number(range.value);
    const share = max > min ? Math.min(1, Math.max(0, (value - min) / (max - min))) : 0;
    range.style.setProperty("--fill", (share * 100).toFixed(2) + "%");
  }
  // Slides an option group's highlight from the option it showed before to the one it shows now.
  function slideChoices() {
    for (const group of fields.querySelectorAll(".segmented[data-slide-from]")) {
      const from = document.getElementById(group.id + "-" + group.dataset.slideFrom);
      const to = group.querySelector("[aria-checked='true']");
      if (!from || !to || !to.offsetWidth) continue;
      to.style.setProperty("--from-x", from.offsetLeft - to.offsetLeft + "px");
      to.style.setProperty("--from-scale", String(from.offsetWidth / to.offsetWidth));
      to.classList.add("slide");
    }
  }
  function radioKeyboard(group) {
    const buttons = Array.from(group.children).filter(
      (button) => button.getAttribute("role") === "radio",
    );
    const selected = buttons.find(
      (button) => button.getAttribute("aria-checked") === "true",
    ) || buttons[0];
    for (const button of buttons) {
      button.tabIndex = button === selected ? 0 : -1;
      button.onkeydown = (event) => {
        const offset = {
          ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1,
        }[event.key];
        if (offset === undefined && event.key !== "Home" && event.key !== "End") return;
        event.preventDefault();
        if (button.disabled) return;
        const index = buttons.indexOf(button);
        const targetIndex = event.key === "Home" ? 0
          : event.key === "End" ? buttons.length - 1
          : (index + offset + buttons.length) % buttons.length;
        const target = buttons[targetIndex];
        for (const option of buttons) option.tabIndex = option === target ? 0 : -1;
        target.focus();
        target.click();
      };
    }
  }
  function choiceControl(field, view) {
    const selected = view.blank ? undefined : String(view.value);
    const group = element("div", "segmented");
    group.id = field.key;
    const before = shownChoices.get(field.key);
    shownChoices.set(field.key, selected);
    if (before !== undefined && selected !== undefined && before !== selected) group.dataset.slideFrom = before;
    group.setAttribute("role", "radiogroup");
    group.tabIndex = -1;
    for (const choice of field.choices) {
      const button = element("button", "", field.choiceLabels?.[choice] ?? choice);
      button.id = field.key + "-" + choice;
      button.disabled = view.locked;
      button.setAttribute("role", "radio");
      button.setAttribute("aria-checked", String(choice === selected));
      button.onclick = () => {
        if (choice === selected && !view.blank && view.saved) return;
        change(field, choice, false, view.side);
      };
      group.append(button);
    }
    radioKeyboard(group);
    return [group, group];
  }
  function switchControl(field, view) {
    const on = view.value === true;
    const toggle = element("button", "switch");
    toggle.id = field.key;
    toggle.disabled = view.locked;
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-checked", String(on));
    toggle.onclick = () => change(field, String(!on), false, view.side);
    return [toggle, toggle];
  }
  function colorControl(field, view) {
    const selected = String(view.value ?? "").toUpperCase();
    const wrap = element("div", "colors");
    wrap.setAttribute("role", "radiogroup");
    wrap.setAttribute("aria-label", field.label);
    for (const [name, hex] of colorPalettes[field.key] ?? highlightColors) {
      const swatch = element("button", "swatch");
      swatch.id = field.key + "-" + name.toLowerCase();
      swatch.title = name;
      swatch.disabled = view.locked;
      swatch.setAttribute("role", "radio");
      swatch.setAttribute("aria-label", name);
      swatch.setAttribute("aria-checked", String(hex === selected));
      swatch.style.setProperty("--swatch", hex);
      swatch.onclick = () => {
        if (hex === selected && view.saved) return;
        change(field, hex, false, view.side);
      };
      wrap.append(swatch);
    }
    radioKeyboard(wrap);
    const custom = document.createElement("input");
    custom.type = "color";
    custom.id = field.key;
    custom.title = "Custom color";
    custom.disabled = view.locked;
    custom.setAttribute("aria-label", "Custom " + field.label.toLowerCase());
    custom.value = (selected || "#000000").toLowerCase();
    custom.onchange = () => change(field, custom.value.toUpperCase(), false, view.side);
    wrap.append(custom);
    return [wrap, custom];
  }
  function control(field, view) {
    if (field.kind === "color") return colorControl(field, view);
    if (field.kind === "number") return numberControl(field, view);
    if (field.kind === "select") return choiceControl(field, view);
    if (field.kind === "boolean") return switchControl(field, view);
    if (field.kind === "list" || field.kind === "map") return listControl(field, view);
    return textControl(field, view);
  }

  // Icons, drawn in the current text colour.
  // The Git logo (Simple Icons, CC0).
  const gitLogoPath =
    "M23.546 10.93L13.067.452c-.604-.603-1.582-.603-2.188 0L8.708 2.627l2.76 2.76c.645-.215 1.379-.07 1.889.441.516.515.658 1.258.438 1.9l2.658 2.66c.645-.223 1.387-.078 1.9.435.721.72.721 1.884 0 2.604-.719.719-1.881.719-2.6 0-.539-.541-.674-1.337-.404-1.996L12.86 8.955v6.525c.176.086.342.203.488.348.713.721.713 1.883 0 2.6-.719.721-1.889.721-2.609 0-.719-.719-.719-1.879 0-2.598.182-.18.387-.316.605-.406V8.835c-.217-.091-.424-.222-.6-.401-.545-.545-.676-1.342-.396-2.009L7.636 3.7.45 10.881c-.6.605-.6 1.584 0 2.189l10.48 10.477c.604.604 1.582.604 2.186 0l10.43-10.43c.605-.603.605-1.582 0-2.187";
  const personPath = "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21v-2a5 5 0 0 1 5-5h6a5 5 0 0 1 5 5v2";
  const crossPath = "M6 6l12 12M6 18 18 6";
  // A curved arrow back, as beside a changed setting in VS Code.
  const resetPath = "M4 9h10.5a5 5 0 0 1 0 10H9M8 5 4 9l4 4";
  function icon(name, className) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "icon" + (className ? " " + className : ""));
    const path = document.createElementNS(ns, "path");
    if (name === "git") {
      svg.setAttribute("fill", "currentColor");
      path.setAttribute("d", gitLogoPath);
    } else {
      svg.setAttribute("fill", "none");
      svg.setAttribute("stroke", "currentColor");
      svg.setAttribute("stroke-width", "1.8");
      svg.setAttribute("stroke-linecap", "round");
      svg.setAttribute("stroke-linejoin", "round");
      path.setAttribute("d", name === "person" ? personPath : name === "reset" ? resetPath : crossPath);
    }
    svg.append(path);
    return svg;
  }

  // Removing a Git value changes it for everyone, so it is confirmed first.
  const dialog = document.getElementById("confirm");
  let confirmed;
  function closeDialog() {
    if (typeof dialog.close === "function" && dialog.open) dialog.close();
    else dialog.removeAttribute("open");
  }
  function confirmRemoval(field) {
    const below = has(state.pyproject, field.key);
    const text = document.getElementById("confirm-text");
    text.replaceChildren(
      document.createTextNode("The Git value of "),
      element("strong", "", field.label),
      document.createTextNode(
        " will be deleted from wintestkit.yaml for everyone. " +
          (below
            ? "The value in pyproject.toml will be used."
            : field.default !== undefined
              ? "The default (" + words(field, field.default) + ") will be used."
              : "The setting will then be empty."),
      ),
    );
    confirmed = () => switchSide(field, "clear", "git");
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
    document.getElementById("confirm-cancel").focus();
  }
  document.getElementById("confirm-cancel").onclick = () => {
    confirmed = undefined;
    closeDialog();
  };
  document.getElementById("confirm-remove").onclick = () => {
    const action = confirmed;
    confirmed = undefined;
    closeDialog();
    action?.();
  };
  if (typeof dialog.addEventListener === "function")
    dialog.addEventListener("close", () => {
      confirmed = undefined;
    });

  // What the extension will do for a switch, applied to a copy of its state (mirrors editor.ts).
  function predict(base) {
    if (!base || !(optimistic.size + waiting.size)) return base;
    const next = {
      ...base,
      repository: { ...base.repository },
      user: { ...base.user },
      parked: { ...base.parked },
      preferences: { ...base.preferences },
      effective: { ...base.effective },
    };
    for (const [key, move] of [...optimistic, ...waiting]) {
      const field = base.fields.find((item) => item.key === key);
      if (!field) continue;
      const preference = field.preference ? next.preferences[key] : undefined;
      const mine = field.preference ? (preference?.scope ? preference.value : undefined) : next.user[key];
      const putMineAside = () => {
        if (mine === undefined) return;
        next.parked[key] = mine;
        if (field.preference) next.preferences[key] = { ...preference, value: preference.default, scope: undefined };
        else delete next.user[key];
      };
      if (move.type === "change") {
        if (field.preference) {
          next.preferences[key] = move.remove
            ? { ...preference, value: preference.default, scope: undefined }
            : { ...preference, value: move.value, scope: preference.scope || "global" };
        } else {
          const target = move.side === "git" ? next.repository : next.user;
          if (move.remove) delete target[key];
          else target[key] = move.value;
        }
        if (move.side === "user") delete next.parked[key];
      } else if (move.type === "use" && move.side === "git") {
        if (!has(next.repository, key) && !has(next.pyproject, key))
          next.repository[key] = has(next.effective, key) ? next.effective[key] : field.default;
        putMineAside();
      } else if (move.type === "use") {
        const value = has(next.parked, key)
          ? next.parked[key]
          : field.preference ? preference.value : has(next.effective, key) ? next.effective[key] : field.default;
        delete next.parked[key];
        if (field.preference) next.preferences[key] = { ...preference, value, scope: preference.scope || "global" };
        else next.user[key] = value;
      } else if (move.side === "git") delete next.repository[key];
      else putMineAside();
      const layers = [next.user, next.localToml, next.repository, next.pyproject];
      const layer = layers.find((values) => has(values, key));
      if (layer) next.effective[key] = layer[key];
      else delete next.effective[key];
    }
    return next;
  }
  // Sends a switch and shows it at once.
  function switchSide(field, type, side) {
    if (optimistic.has(field.key)) return;
    lastKey = field.key;
    optimistic.set(field.key, { type, side, committed: false });
    send({ type, side, key: field.key });
    state = predict(confirmedState);
    render();
  }
  // Picks a side for a setting: its value if it has one, else whatever is in use now.
  function useSide(field, side) {
    const startsFrom = side === "git"
      ? gitValue(field)?.value ?? current(field.key)
      : has(state.parked, field.key) ? state.parked[field.key] : current(field.key);
    if (startsFrom === undefined) {
      // Nothing to start from: the row waits for a value, which is then saved to this side.
      drafts.set(field.key, side);
      render();
      document.getElementById(field.key)?.focus();
      return;
    }
    drafts.delete(field.key);
    switchSide(field, "use", side);
  }
  // Your own value in use goes back to the default with the arrow beside its name. Where Git sets
  // nothing that removes yours; where it does, yours becomes the default and still comes first
  // (the Git slot is the way back to Git).
  function canReturn(field) {
    if (!canUser(field) || drafts.has(field.key) || origin(field) !== "user") return false;
    const value = userValue(field);
    if (!value || (value.file !== USER_FILE && value.file !== "VS Code")) return false;
    if (!gitValue(field)) return true;
    return field.default !== undefined && display(value.value) !== display(field.default);
  }
  function returnToDefault(field) {
    if (!gitValue(field)) switchSide(field, "clear", "user");
    else change(field, field.kind === "list" ? field.default.join("\n") : field.kind === "map" ? mapLines(field.default).join("\n") : String(field.default), false, "user");
  }
  // The two slots, Git then yours: flaps on the card edge beside each setting.
  function slot(field, side) {
    const isGit = side === "git";
    const who = isGit ? "Git" : "User Setting";
    if (!(isGit ? canGit(field) : canUser(field))) {
      const why = isGit
        ? field.preference
          ? "Not in Git: saved in VS Code for you"
          : "Not in Git: this machine only"
        : "No User Setting: decided for the whole repository";
      const none = element("span", "slot na", "–");
      none.id = field.key + "-" + side;
      none.setAttribute("role", "img");
      none.setAttribute("aria-label", field.label + ": " + why);
      none.title = why;
      return none;
    }
    const value = isGit ? gitValue(field) : userValue(field);
    const parked = !isGit && !value && has(state.parked, field.key);
    // Where Git sets nothing the value is yours, at the default until you change it.
    const atDefault = !isGit && origin(field) === "app" && !drafts.has(field.key);
    const inUse = origin(field) === side || atDefault;
    const drafting = drafts.get(field.key) === side;
    const button = element("button", "slot " + side);
    button.id = field.key + "-" + side;
    button.setAttribute("aria-pressed", String(inUse || drafting));
    button.append(icon(isGit ? "git" : "person", "mark"));
    const shown = value ? ": " + words(field, value.value) : parked ? ": " + words(field, state.parked[field.key]) : "";
    if (atDefault) {
      button.className += " on";
      const tip = "User Setting: the default, " + words(field, current(field.key));
      button.title = tip;
      button.setAttribute("aria-label", field.label + ", " + tip);
      button.onclick = () => document.getElementById(field.key)?.focus();
      return button;
    }
    if (inUse) {
      button.className += " on";
      // Git's value in use turns into a cross, removed after a confirmation. Yours goes back with
      // the arrow beside the setting's name (kept aside, so it comes back when you use yours again).
      if (isGit && value.file === GIT_FILE) {
        button.className += " clear";
        button.append(icon("cross", "cross"));
        const tip = has(state.pyproject, field.key)
          ? "Remove from wintestkit.yaml and use pyproject.toml"
          : "Remove the Git value and use the default";
        button.setAttribute("data-tip", tip);
        button.setAttribute("aria-label", field.label + ", " + who + shown + ". " + tip);
        button.onclick = () => confirmRemoval(field);
      } else if (!isGit && userValue(field) && (userValue(field).file === USER_FILE || userValue(field).file === "VS Code")) {
        button.title = who + shown;
        button.setAttribute("aria-label", field.label + ", " + who + shown);
        button.onclick = () => document.getElementById(field.key)?.focus();
      } else {
        const where = "Set in " + value.file + ". Edits here go to " + (isGit ? GIT_FILE : USER_FILE) + ", which comes first.";
        button.title = who + shown + " · " + where;
        button.setAttribute("aria-label", field.label + ", " + who + shown + ". " + where);
        button.onclick = () => document.getElementById(field.key)?.focus();
      }
      return button;
    }
    // Your side always has a value to go back to: yours, the one set aside, or the default. Only
    // Git can be empty.
    button.className += drafting ? " draft" : value || parked || !isGit ? " stored" : " unset";
    const action = isGit ? "use the Git value" : parked ? "use it again" : "use it instead of Git";
    const fallback = !isGit && !value && !parked
      ? field.default !== undefined ? ": the default, " + words(field, field.default) : ""
      : shown;
    button.title = who + fallback + " · " + (drafting ? "enter a value" : action);
    button.setAttribute("aria-label", field.label + ", " + who + shown + ", " + (drafting ? "waiting for a value" : action));
    button.onclick = () => (drafting ? document.getElementById(field.key)?.focus() : useSide(field, side));
    return button;
  }
  // Whether the setting a gated one depends on is on. A repository decision goes by Git (or the
  // default when Git does not set it), not by your own override.
  function requirementMet(field) {
    if (!field.requires) return true;
    const needed = state.fields.find((item) => item.key === field.requires);
    const git = needed && gitValue(needed);
    const value = field.repositoryOnly ? (git ? git.value : needed?.default) : current(field.requires);
    return value === true;
  }
  function requirementNote(field) {
    const needed = state.fields?.find((item) => item.key === field.requires);
    return "Turn on “" + (needed?.label ?? field.requires) + "” first.";
  }
  function statusLabel(field) {
    const git = gitValue(field);
    const mine = userValue(field);
    // Three states: Follows Git, User Setting (Overriding Git) and User Setting. Where Git sets
    // nothing the value is yours, and says so while it is still the default. Only a setting decided for
    // the whole repository can be unset, and then it is dulled.
    if (field.repositoryOnly) return git ? ["git", "Follows Git"] : ["", "Not set in Git"];
    if (mine && git) return ["user", field.merged ? "User Setting (Added to Git)" : "User Setting (Overriding Git)"];
    if (mine?.scope === "workspace") return ["user", "User Setting · this workspace"];
    if (mine) return ["user", "User Setting"];
    if (!git) return ["user", "User Setting · default"];
    return ["git", "Follows Git"];
  }
  // Plays the switch between Git and the User Setting: the chosen tab grows out and fills, the
  // other folds back, and the row's tint and status fade across.
  function animateSwitch(key, now, row, slots, badge) {
    const before = shownSides.get(key);
    shownSides.set(key, now);
    if (before !== undefined && before !== now) switches.set(key, { from: before, at: Date.now() });
    const move = switches.get(key);
    if (!move) return;
    const elapsed = Date.now() - move.at;
    if (elapsed >= SWITCH_MS || move.from === now) {
      switches.delete(key);
      return;
    }
    row.style.setProperty("--switch-delay", -elapsed + "ms");
    row.style.setProperty("--wash-from", move.from ? "var(--wash-" + move.from + ")" : "transparent");
    row.classList.add("switching");
    badge.classList.add("switching");
    const tab = (side) => slots.querySelector(".slot." + side);
    if (now) tab(now)?.classList.add("arrive");
    if (move.from) tab(move.from)?.classList.add("leave");
  }
  function settingRow(field) {
    const side = editSide(field);
    const drafting = drafts.get(field.key) === side;
    const gated = !requirementMet(field);
    const view = {
      side,
      blank: drafting,
      locked: gated,
      saved: !drafting && origin(field) !== "app",
      value: current(field.key),
    };
    const row = element("div", "setting");
    row.id = field.key + "-row";
    const info = element("div", "info");
    const label = element("label", "", field.label);
    label.id = field.key + "-label";
    label.htmlFor = field.key;
    const ids = [];
    const title = element("div", "title");
    title.append(label);
    let reset;
    if (canReturn(field)) {
      reset = element("button", "reset");
      reset.id = field.key + "-reset";
      reset.append(icon("reset"));
      reset.title = "Return to default";
      reset.setAttribute("aria-label", "Return to default: " + field.label);
      reset.onclick = () => returnToDefault(field);
      title.append(reset);
    }
    info.append(title);
    const [tone, words] = statusLabel(field);
    const wash = drafting ? side : tone;
    if (wash) row.className += " tone-" + wash;
    const sub = element("p", "sub");
    sub.id = field.key + "-status";
    const badge = element("span", "badge" + (tone ? " " + tone : ""));
    if (tone) badge.append(icon(tone === "git" ? "git" : "person"));
    badge.append(document.createTextNode(words));
    sub.append(badge);
    ids.push(sub.id);
    const note = (className, message, id) => {
      if (className !== "warning") sub.append(element("span", "separator", "·")); // a warning has its own sign
      const span = element("span", className, message);
      span.id = field.key + "-" + id;
      sub.append(span);
    };
    if (gated) note("", requirementNote(field), "requires");
    if (field.key === "app.path" && gitValue(field)?.file === GIT_FILE && isMachinePath(gitValue(field).value))
      note("warning", "⚠ An absolute path in Git only works where the .exe is in the same place on every machine.", "machine-warning");
    info.append(sub);
    const text = field.description?.[side === "git" ? "repository" : "user"];
    if (text) {
      const description = element("p", "description", text);
      description.id = field.key + "-description";
      ids.push(description.id);
      info.append(description);
    }
    const [node, primary] = control(field, view);
    const problem = problemOf(field);
    const problemNotes = [];
    if (problem) {
      row.className += " setting-invalid";
      primary.className += (primary.className ? " " : "") + "configuration-invalid";
      primary.setAttribute("aria-invalid", "true");
      const rule = problem.rule || {};
      const guidance = field.kind === "number" ? numberGuidance(scaled(field, rule)) : field.kind === "select" ? "Choose one of: " + (rule.choices || []).map((choice) => words(field, choice)).join(", ") + "." : field.kind === "boolean" ? "Choose on or off." : field.kind === "list" ? "Enter one item per line." : field.kind === "map" ? "Enter one " + field.line + " per line." : "Enter text.";
      const guide = element("p", "configuration-guidance", guidance + " It's in " + problem.file + ".");
      guide.id = field.key + "-problem";
      ids.push(guide.id);
      const layer = problem.file === GIT_FILE ? state.repository : problem.file === USER_FILE ? state.user : undefined;
      if ((field.kind === "select" || field.kind === "boolean") && has(layer, field.key))
        problemNotes.push(element("p", "configuration-raw", "Current value: " + display(layer[field.key])));
      problemNotes.push(guide);
    }
    primary.setAttribute("aria-describedby", ids.join(" "));
    if (node === primary && !["INPUT", "TEXTAREA"].includes(primary.tagName))
      primary.setAttribute("aria-labelledby", label.id);
    const slots = element("div", "slots");
    slots.setAttribute("role", "group");
    slots.setAttribute("aria-label", field.label + " sources");
    slots.append(slot(field, "git"), slot(field, "user"));
    animateSwitch(field.key, wash, row, slots, badge);
    const held = optimistic.has(field.key);
    if (held) {
      row.classList.add("pending");
      row.setAttribute("aria-busy", "true");
      for (const tab of slots.querySelectorAll("button.slot")) {
        tab.onclick = null;
        tab.removeAttribute("data-tip");
        tab.setAttribute("aria-disabled", "true");
        tab.title = "Updating…";
      }
      if (reset) {
        reset.onclick = null;
        reset.setAttribute("aria-disabled", "true");
        reset.title = "Updating…";
      }
    }
    // Only a repository setting that Git leaves unset shows its value as not chosen; a default
    // anywhere else is your User Setting.
    const unset = !drafting && origin(field) === "app" && !canUser(field);
    if (unset) row.className += " unset";
    const controls = element("div", "controls edits-" + side + (unset ? " is-default" : "") + (gated ? " locked" : ""));
    controls.append(node);
    if (field.key === "app.path") {
      const browse = element("button", "", "Browse…");
      browse.id = field.key + "-browse";
      browse.disabled = gated;
      browse.setAttribute("aria-label", "Browse for " + field.label);
      browse.onclick = () => {
        lastKey = field.key;
        post({ type: "browse", side });
      };
      controls.append(browse);
    }
    if (field.key === "app.companions") {
      const choose = element("button", "", "Choose…");
      choose.id = field.key + "-choose";
      choose.disabled = gated;
      choose.setAttribute("aria-label", "Choose companion processes from the running programs");
      choose.onclick = () => {
        lastKey = field.key;
        post({ type: "chooseCompanions", side });
      };
      controls.append(choose);
    }
    if (problemNotes.length) {
      controls.className += " has-problem";
      controls.append(...problemNotes);
    }
    row.append(slots, info, controls);
    // A diagram only makes sense while the setting can be edited.
    const preview = gated ? undefined : previews[field.key];
    if (preview) {
      const box = element("div", "preview");
      box.append(preview());
      row.append(box);
    }
    return row;
  }
  function card(rows) {
    const box = element("div", "card");
    box.append(...rows);
    return box;
  }
  function groups() {
    const sections = state.sections
      .map((group) => ({ group: group.group, fields: group.fields.filter((field) => searched(field, group.group)) }))
      .filter((group) => group.fields.length);
    if (!sections.length) {
      const none = element("p", "no-match", "No settings match “" + search.value.trim() + "”. ");
      none.setAttribute("role", "status");
      const clear = element("button", "link", "Clear the search");
      clear.id = "search-clear";
      clear.onclick = () => {
        setSearch("");
        search.focus();
      };
      none.append(clear);
      return [none];
    }
    return sections.map((group) => {
      const section = element("section", "group");
      const id = "group-" + group.group.toLowerCase().replace(/\W+/g, "-");
      section.setAttribute("aria-labelledby", id);
      const title = element("h3", "", group.group);
      title.id = id;
      section.append(
        title,
        card(group.fields.map((field) => settingRow(field))),
      );
      return section;
    });
  }
  function legend() {
    const box = document.getElementById("legend");
    const sample = (side, className) => {
      const mark = element("span", "slot sample " + side + " " + className);
      mark.setAttribute("aria-hidden", "true");
      mark.append(icon(side === "git" ? "git" : "person", "mark"));
      return mark;
    };
    const item = (text, ...marks) => {
      const span = element("span", "legend-item");
      span.append(...marks, document.createTextNode(text));
      return span;
    };
    const none = element("span", "slot sample na", "–");
    none.setAttribute("aria-hidden", "true");
    box.replaceChildren(
      item("User set", sample("user", "on")),
      item("Git set", sample("git", "on")),
      // Your value is kept aside while the Git one applies; it comes back when you use yours again.
      item("User set but Git in use", sample("user", "stored")),
      item("Git set but overridden", sample("git", "stored")),
      item("Not available", none),
    );
  }
  // Pressing a button ends the edit of the box before it, which redraws the page. That waits for the
  // release: a button that is replaced while it is pressed never gets its click.
  let pressed = false;
  let redraw = false;
  window.addEventListener("pointerdown", () => { pressed = true; }, true);
  for (const name of ["pointerup", "pointercancel", "blur"])
    window.addEventListener(name, (event) => {
      if (name === "blur" && event.target !== window) return; // a box lost the focus, not the page
      pressed = false;
      if (redraw) setTimeout(() => redraw && !pressed && render()); // after the click, which may redraw by itself
    }, true);
  function render() {
    redraw = pressed;
    if (redraw) return;
    const active = document.activeElement;
    const focused = active?.id;
    const pending = renderedValues.has(active) && active.value !== renderedValues.get(active);
    const selection = ["text", "textarea"].includes(active?.type)
      ? [active.selectionStart, active.selectionEnd, active.selectionDirection]
      : undefined;
    const broken = problems().find((problem) => problem.kind === "parseError" && (problem.file === GIT_FILE || problem.file === USER_FILE));
    fields.replaceChildren(...(broken ? [element("p", "unreadable", "Open YAML to fix " + broken.file + " before editing settings.")] : groups()));
    slideChoices();
    fields.querySelectorAll("input[type='text']").forEach(showEnd);
    const target = focused && fields.querySelector("[id='" + focused + "']");
    if (target && !target.disabled) {
      if (pending && renderedValues.has(target)) {
        target.value = active.value;
        if (target.tagName === "TEXTAREA") fitList(target);
        const slider = document.getElementById(focused + "-slider");
        if (slider) {
          slider.value = active.value;
          fillSlider(slider);
        }
      }
      target.focus({ preventScroll: true });
      if (selection && typeof target.setSelectionRange === "function")
        target.setSelectionRange(...selection);
    }
  }
  // Brings a setting into view, as when another page sends you to it, and marks it for a moment.
  function reveal(key) {
    if (search.value && !document.getElementById(key + "-row")) setSearch("");
    const row = document.getElementById(key + "-row");
    if (!row) return;
    if (typeof row.scrollIntoView === "function") row.scrollIntoView({ block: "center" });
    const target = document.getElementById(key);
    if (target && typeof target.focus === "function") target.focus();
    row.className += " revealed";
    if (typeof setTimeout === "function")
      setTimeout(() => {
        row.className = row.className.replace(" revealed", "");
      }, 2000);
  }
  window.addEventListener("message", (event) => {
    const message = event.data;
    busy = false;
    if (message.type === "focus") { reveal(message.key); return; }
    if (message.type === "error") {
      if (typeof message.key === "string") lastKey = message.key;
      const key = lastKey;
      const typed = optimistic.get(key)?.raw;
      if (message.restore) invalid.delete(key);
      // A change that failed goes back to what is saved.
      if (optimistic.delete(key) && confirmedState) {
        state = predict(confirmedState);
        render();
      }
      showError(message.message, key, typed, !message.restore);
      sendWaiting();
      return;
    }
    if (message.type === "restart") {
      showRestart(message);
      return;
    }
    if (message.type === "committed") {
      invalid.delete(message.key);
      const move = optimistic.get(message.key);
      if (move) move.committed = true;
      return;
    }
    if (message.type !== "state") return;
    // The first state after a save is confirmed shows that save; until then the switch stays held.
    for (const [key, move] of [...optimistic]) if (move.committed) optimistic.delete(key);
    confirmedState = message;
    state = predict(message);
    // A draft ends once its side has a value.
    for (const [key, side] of [...drafts]) {
      const field = state.fields.find((item) => item.key === key);
      if (!field || (side === "git" ? gitValue(field) : userValue(field))) drafts.delete(key);
    }
    // A message about a box that is still red stays; any other was about an earlier state.
    const explains = !status.hidden && invalid.has(errorKey);
    if (!explains) {
      status.className = "";
      status.textContent = "";
      status.hidden = true;
    }
    document.getElementById("project-name").textContent = state.name;
    legend();
    renderUnsaved();
    let banner = document.getElementById("configuration-problem");
    if (banner) banner.remove();
    if (problems().length) {
      banner = element("div", "configuration-problem");
      banner.id = "configuration-problem";
      banner.setAttribute("role", "alert");
      problems().forEach((problem, index) => {
        const suffix = index ? "-" + (index + 1) : "";
        const title = element("p", "configuration-problem-title", problem.title);
        title.id = "configuration-problem-title" + suffix;
        const text = element("p", "", problem.message);
        text.id = "configuration-problem-text" + suffix;
        const button = element("button", "", problem.inFile ? (problem.file.endsWith(".toml") ? "Open TOML" : "Open YAML") : "Go to setting");
        button.id = "configuration-problem-action" + suffix;
        button.setAttribute("aria-describedby", title.id);
        button.onclick = () => {
          if (problem.inFile) post({ type: "openProblem", file: problem.file, key: problem.key });
          else reveal(problem.key);
        };
        banner.append(title, text, button);
      });
      if (!problems().some((problem) => problem.kind === "parseError"))
        banner.append(element("p", "configuration-problem-effect", "Tests and the app won't start until " + (problems().length > 1 ? "these are" : "it's") + " fixed. The rest of your settings are fine."));
      fields.before(banner);
    }
    render();
    if (explains) placeError();
    sendWaiting();
    if (typeof message.focus === "string") reveal(message.focus);
  });
  post({ type: "ready" });
})();
