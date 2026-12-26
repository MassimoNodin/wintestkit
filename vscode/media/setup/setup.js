(() => {
  // The page's Pages & Flows script runs first and has already taken the one handle a page may have.
  const vscode = window.vscodeApi ?? acquireVsCodeApi();
  const root = document.getElementById("card");
  const target = document.getElementById("test-target");
  const pages = document.getElementById("pages");
  const guide = document.getElementById("setup-guide");
  const notices = document.getElementById("target-notices");
  const folder = document.getElementById("target-fold");
  /** Test Target folded to two rows: what the user chose, undefined until then. The page's state is shared with the Preview's fold, so it is merged. */
  let folded = vscode.getState?.()?.targetFolded;
  /** Folded because the tiles, their action or a message do not fit the window; only while the user has not chosen. */
  let squeezed = false;
  const isFolded = () => folded ?? squeezed;
  const overflows = () => target.clientHeight > 0 && target.scrollHeight > target.clientHeight + 1;
  let model;
  let shownModel;
  let shownStep;
  let shownMessage;
  /** The checklist row of the step to do now, to scroll to it when it changes. */
  let openRow;
  /** The Details folds the user opened, by key, so that drawing the view again keeps them open. */
  const openFolds = new Set();

  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const codicon = (name) => {
    const icon = el("span", "codicon codicon-" + name);
    icon.setAttribute("aria-hidden", "true");
    return icon;
  };
  /** How many WinTestKit windows, test runs and MCP servers are connected to a program's inspector. */
  const sessionCount = (use) => {
    const node = el("span", "session-count");
    node.title = use.tooltip;
    node.append(codicon("plug"), el("span", "", use.text));
    return node;
  };
  const press = (id) => vscode.postMessage({ type: "tile", id });
  const tour = (action) => vscode.postMessage({ type: "tour", action });

  const tile = (spec) => {
    const node = el("button", "tile");
    node.dataset.area = spec.id;
    if (spec.disabled) node.disabled = true;
    if (spec.busy) {
      node.classList.add("busy");
      node.setAttribute("aria-busy", "true");
    }
    if (spec.tooltip) node.title = spec.tooltip;
    if (spec.alert) node.classList.add("alert");
    if (spec.locked) {
      // aria-disabled instead of disabled so the tooltip still shows on hover.
      node.classList.add("locked");
      node.setAttribute("aria-disabled", "true");
    }
    node.setAttribute(
      "aria-label",
      (spec.overline ? spec.overline + ", " : "") + spec.title + (spec.subtitle ? ", " + spec.subtitle : "") +
        (spec.sessions ? ", " + spec.sessions.label : "") + (spec.shield ? ", " + spec.shield : ""),
    );

    const icon = el("span", "tile-icon");
    if (spec.tone) icon.dataset.tone = spec.tone;
    if (
      spec.icon &&
      /^data:image\/(?:png|svg\+xml);base64,[A-Za-z0-9+/]+={0,2}$/.test(spec.icon)
    ) {
      const image = el("img");
      image.alt = "";
      image.src = spec.icon;
      icon.classList.add("has-image");
      icon.append(image);
    } else {
      icon.append(
        codicon(
          spec.codicon +
            (spec.codicon === "loading" ? " codicon-modifier-spin" : ""),
        ),
      );
    }
    const text = el("span", "tile-text");
    if (spec.overline) text.append(el("span", "tile-overline", spec.overline));
    const title = el("span", "tile-title", spec.title);
    if (spec.shield) {
      const mark = shield();
      mark.title = spec.shield;
      title.append(mark);
    }
    text.append(title);
    if (spec.subtitle) {
      const subtitle = el("span", "tile-subtitle", spec.subtitle);
      if (spec.subtitleTone) subtitle.dataset.tone = spec.subtitleTone;
      if (spec.sessions) {
        const line = el("span", "tile-status");
        line.append(subtitle, sessionCount(spec.sessions));
        text.append(line);
      } else text.append(subtitle);
    }
    node.append(icon, text);
    // A tile with a menu shows the menu button at its edge instead of the decorative icon.
    if (spec.chevron && !spec.menu) node.append(codicon((spec.trailing ?? "chevron-down") + " tile-chevron"));
    node.addEventListener("click", () => {
      if (spec.locked || node.disabled) return;
      if (spec.id === "initProject") {
        node.disabled = true;
        node.setAttribute("aria-busy", "true");
        const title = node.querySelector(".tile-title");
        if (title) title.textContent = "Initializing project…";
        icon.replaceChildren();
        icon.append(codicon("loading codicon-modifier-spin"));
      }
      press(spec.id);
    });
    return node;
  };

  /** A problem's button: the first is the repair, the rest are alternatives. A checklist step's button (`tour`) runs as the checklist's does. */
  const problemButton = (action, primary) => {
    const button = el("button", primary ? "primary" : "secondary", action.label);
    button.disabled = !!action.disabled;
    if (action.busy) {
      button.setAttribute("aria-busy", "true");
      button.append(codicon("loading codicon-modifier-spin"));
    }
    button.addEventListener("click", () => {
      if (button.disabled) return;
      if (action.tour) tour(action.id);
      else press(action.id);
    });
    return button;
  };
  /** A Details fold that stays open when the sidebar is drawn again: `key` names it across redraws. */
  const fold = (className, key) => {
    const details = el("details", className);
    details.dataset.fold = key;
    details.open = openFolds.has(key);
    details.addEventListener("toggle", () => {
      if (details.open) openFolds.add(key);
      else openFolds.delete(key);
    });
    return details;
  };

  const messageHint = (message) => {
    const hint = el("div", "hint");
    hint.dataset.tone = message.tone;
    hint.setAttribute("role", "status");
    if (message.icon) {
      const icon = codicon(message.icon);
      icon.classList.add("hint-icon");
      hint.append(icon);
    }
    hint.append(el("span", "hint-text", message.text));
    if (message.action) {
      const link = el("button", "", message.action.label);
      link.addEventListener("click", () => press(message.action.id));
      hint.append(link);
    }
    if (message.actions?.length || message.details?.length) hint.classList.add("hint-problem");
    if (message.actions?.length) {
      const buttons = el("div", "hint-actions");
      message.actions.forEach((action, index) => buttons.append(problemButton(action, index === 0)));
      hint.append(buttons);
    }
    if (message.details?.length) {
      const details = fold("hint-details", "hint:" + message.text);
      details.append(el("summary", "", "Details"));
      for (const line of message.details) details.append(el("div", "hint-detail", line));
      hint.append(details);
    }
    if (message.dismiss) {
      const close = el("button", "hint-dismiss");
      close.title = "Dismiss";
      close.setAttribute("aria-label", "Dismiss");
      close.append(codicon("close"));
      close.addEventListener("click", () => press(message.dismiss));
      hint.append(close);
    }
    return hint;
  };

  const STRIP_ICONS = {
    ok: "pass-filled",
    missing: "error",
    outdated: "warning",
    busy: "loading codicon-modifier-spin",
    error: "error",
  };
  /** Under the interpreter tile: whether wintestkit is installed there, with the button that fixes it. */
  const strip = (spec) => {
    const node = el("div", "strip");
    node.dataset.area = "package";
    node.dataset.state = spec.state;
    // A problem needs its whole title and a button under it; the other strips stay on one line.
    if (spec.state === "missing" || spec.state === "error") node.classList.add("stacked");
    if (spec.tooltip) node.title = spec.tooltip;
    const icon = codicon(STRIP_ICONS[spec.state] ?? "info");
    icon.classList.add("strip-icon");
    node.append(icon, el("span", "strip-text", spec.text));
    if (spec.action) {
      const button = el("button", "strip-action", spec.action.label);
      button.addEventListener("click", () => press(spec.action.id));
      node.append(button);
    }
    if (spec.other) {
      const other = el("button", "strip-action strip-other", spec.other.label);
      other.addEventListener("click", () => press(spec.other.id));
      node.append(other);
    }
    return node;
  };
  const IMAGE_ICON = /^data:image\/(?:png|svg\+xml);base64,[A-Za-z0-9+/]+={0,2}$/;
  /** Under the application tile: the programs that belong to it, each with its processes. */
  const companions = (rows) => {
    const list = el("div", "companions");
    list.dataset.area = "companions";
    list.setAttribute("role", "list");
    list.setAttribute("aria-label", "Companion processes");
    for (const row of rows) {
      const item = el("button", "companion");
      item.setAttribute("role", "listitem");
      item.dataset.running = String(row.running);
      item.title = row.tooltip;
      item.setAttribute(
        "aria-label",
        row.title + (row.status ? ", " + row.status : "") + (row.sessions ? ", " + row.sessions.label : ""),
      );
      const icon = el("span", "companion-icon");
      if (row.icon && IMAGE_ICON.test(row.icon)) {
        const image = el("img");
        image.alt = "";
        image.src = row.icon;
        icon.append(image);
      } else icon.append(codicon("window"));
      item.append(codicon("indent companion-branch"), icon, el("span", "companion-title", row.title));
      if (row.sessions) item.append(sessionCount(row.sessions));
      if (row.status) item.append(el("span", "companion-status", row.status));
      item.addEventListener("click", () => press("companions"));
      list.append(item);
    }
    return list;
  };
  let shieldIcon;
  /** The shield Windows shows for administrator rights. */
  const shield = () => {
    if (!IMAGE_ICON.test(shieldIcon ?? "")) return codicon("shield administrator-shield");
    const image = el("img", "administrator-shield");
    image.alt = "";
    image.src = shieldIcon;
    return image;
  };
  const checkbox = (on) => {
    const box = el("span", "administrator-box");
    if (on) box.append(codicon("check"));
    return box;
  };
  /**
   * Whether Launch or Restart starts the app as administrator: one area to press. While VS Code isn't one, there is
   * nothing to tick: a press offers to restart VS Code, and the grey shield turns into a restart icon under the mouse.
   */
  const administratorToggle = (spec, className, ...before) => {
    const toggle = el("button", className + " administrator-toggle");
    toggle.dataset.area = "administrator";
    toggle.title = spec.tooltip;
    if (spec.available) {
      toggle.setAttribute("role", "checkbox");
      toggle.setAttribute("aria-checked", String(spec.on));
    }
    toggle.setAttribute("aria-label", spec.tooltip);
    toggle.dataset.available = String(spec.available);
    toggle.append(...(spec.available ? before : [codicon("debug-restart administrator-restart")]), shield());
    toggle.addEventListener("click", () => press("administrator"));
    return toggle;
  };
  const tileGroup = (spec) => {
    const group = el("div", "tile-group");
    if (spec.alert) group.dataset.state = "error";
    else if (["missing", "error", "outdated"].includes(spec.strip?.state)) group.dataset.state = spec.strip.state;
    const row = el("div", "tile-row");
    row.append(tile(spec));
    group.append(row);
    if (spec.menu) {
      // The menu is a button of its own, in the trailing icon's place: the tile still does what pressing it did.
      row.classList.add("has-menu");
      const menu = el("button", "tile-menu");
      menu.dataset.menu = spec.menu.open;
      menu.title = spec.menu.tooltip;
      menu.setAttribute("aria-label", spec.menu.tooltip);
      menu.setAttribute("aria-haspopup", "menu");
      menu.append(codicon("menu"));
      menu.addEventListener("click", () => press(spec.menu.open));
      row.append(menu);
    } else if (spec.administrator) {
      row.classList.add("has-administrator");
      row.append(administratorToggle(spec.administrator, "tile-menu", checkbox(spec.administrator.on)));
    }
    if (spec.strip) group.append(strip(spec.strip));
    if (spec.companions?.length) group.append(companions(spec.companions));
    return group;
  };

  const tileIcon = (spec) => {
    if (!spec.icon || !IMAGE_ICON.test(spec.icon))
      return codicon(spec.codicon + (spec.codicon === "loading" ? " codicon-modifier-spin" : ""));
    const image = el("img");
    image.alt = "";
    image.src = spec.icon;
    return image;
  };
  const RUN_ACTIONS = ["launch", "restart", "close", "refresh"];
  /** A button of the folded view. It does what `spec`'s tile does, and a right click opens the tile's menu. */
  const foldedButton = (className, spec, area, label, tooltip) => {
    const button = el("button", className);
    button.dataset.area = area;
    button.title = tooltip;
    button.setAttribute("aria-label", label);
    button.addEventListener("click", () => {
      if (!button.disabled && !spec.locked) press(area);
    });
    if (spec.menu)
      button.addEventListener("contextmenu", (event) => {
        event?.preventDefault();
        press(spec.menu.open);
      });
    return button;
  };
  /**
   * The tiles folded to two rows: the application with its actions, and under it Python, the companion
   * processes and what the Testing tab does. A package that needs attention keeps a line of its own.
   */
  const foldedTarget = (tiles, status) => {
    const box = el("div", "folded");
    const card = el("div", "folded-card");
    const byId = (id) => tiles.find((spec) => spec.id === id);
    const app = byId("app");
    const actions = tiles.filter((spec) => RUN_ACTIONS.includes(spec.id));
    const busy = actions.find((spec) => spec.busy);

    const head = el("div", "folded-head");
    const state = busy?.title ?? app.subtitle ?? (app.tone === "warn" ? "" : status);
    const sessions = busy ? undefined : app.sessions;
    const name = foldedButton(
      "folded-app", app, "app", [app.title, state, sessions?.label].filter(Boolean).join(", "),
      [app.title + (state ? " (" + state + ")" : ""), app.tooltip].filter(Boolean).join("\n"));
    if (app.tone) name.dataset.tone = app.tone;
    name.append(tileIcon(app), el("span", "folded-name", app.title));
    if (app.shield) {
      const mark = shield();
      mark.title = app.shield;
      name.append(mark);
    }
    if (state) {
      const note = el("span", "folded-state", state);
      if (!busy && app.subtitleTone) note.dataset.tone = app.subtitleTone;
      name.append(note);
    }
    if (sessions) name.append(sessionCount(sessions));
    head.append(name);
    if (app.menu) {
      const menu = el("button", "folded-action");
      menu.title = app.menu.tooltip;
      menu.setAttribute("aria-label", app.menu.tooltip);
      menu.setAttribute("aria-haspopup", "menu");
      menu.append(codicon("menu"));
      menu.addEventListener("click", () => press(app.menu.open));
      head.append(menu);
    }
    for (const spec of actions) {
      const label = spec.title + (spec.subtitle ? ", " + spec.subtitle : "");
      const action = foldedButton("folded-action", spec, spec.id, label, (spec.locked && spec.tooltip) || label);
      if (spec.tone) action.dataset.tone = spec.tone;
      action.disabled = !!spec.disabled;
      if (spec.busy) {
        action.classList.add("busy");
        action.setAttribute("aria-busy", "true");
      }
      action.append(tileIcon(spec));
      head.append(action);
      // Beside Restart and Close it would leave no room for the application's name.
      if (spec.administrator && actions.length === 1) head.append(administratorToggle(spec.administrator, "folded-action"));
    }

    const parts = el("div", "folded-parts");
    const part = (spec, area, text, icon, label, tooltip) => {
      const button = foldedButton("folded-part", spec, area, label, tooltip);
      button.append(icon, el("span", "folded-text", text));
      parts.append(button);
      return button;
    };
    const python = byId("interpreter");
    if (python) {
      const pack = python.strip;
      const button = part(
        python, "interpreter", python.short ?? python.title, tileIcon(python),
        [python.title, python.subtitle, pack?.text].filter(Boolean).join(", "),
        [python.title, pack?.text, python.tooltip].filter(Boolean).join("\n"));
      if (pack) {
        const mark = codicon(STRIP_ICONS[pack.state] ?? "info");
        mark.classList.add("folded-mark");
        mark.dataset.state = pack.state;
        button.append(mark);
      }
    }
    if (app.companions?.length) {
      const running = app.companions.filter((row) => row.running).length;
      const text = running + " of " + app.companions.length + " running";
      part(
        {}, "companions", text, codicon("link"), "Companion processes, " + text,
        ["Companion processes", ...app.companions.map((row) => row.title + (row.status ? ": " + row.status : ""))].join("\n"));
    }
    const mode = byId("mode");
    if (mode) {
      const button = part(
        mode, "mode", mode.short ?? mode.title, codicon(mode.codicon),
        [mode.overline, mode.title, mode.subtitle].filter(Boolean).join(", "),
        [(mode.overline ? mode.overline + ": " : "") + mode.title, mode.tooltip].filter(Boolean).join("\n"));
      if (mode.alert) button.classList.add("alert");
    }
    card.append(head, parts);
    box.append(card);
    if (python?.strip && python.strip.state !== "ok") {
      const line = strip(python.strip);
      line.classList.remove("stacked");
      box.append(line);
    }
    return box;
  };

  /** The Spy tour has moved to the bottom panel; the sidebar only points the way. */
  const handoff = () => {
    const box = el("section", "callout tutorial-handoff");
    box.setAttribute("aria-label", "Tutorial continues in WinTestKit Spy");
    const head = el("div", "callout-head");
    head.append(el("span", "callout-step", "Optional Extra Feature Tutorial"));
    box.append(head,
      el("span", "tutorial-handoff-arrow", "\u2198"),
      el("h2", "callout-title", "Continue in WinTestKit Spy below"),
      el("p", "callout-text", "The tutorial has moved to the bottom panel, beside the controls it introduces. Follow the matching arrow there."));
    const reveal = el("button", "secondary", "Show tutorial in bottom panel");
    reveal.addEventListener("click", () => tour("openSpy"));
    box.append(reveal);
    return box;
  };

  const MARKS = { done: "check", open: "circle-large-filled", waiting: "circle-large-outline", attention: "warning" };
  /** A button of the open step: what it says, and which action it sends. */
  const stepButton = (spec) => {
    const button = el("button", spec.primary ? "primary" : "secondary", spec.label);
    button.disabled = !!spec.disabled;
    if (spec.busy) {
      button.setAttribute("aria-busy", "true");
      button.append(codicon("loading codicon-modifier-spin"));
    }
    button.addEventListener("click", () => {
      if (button.disabled) return;
      if (spec.id === "initProject") {
        button.disabled = true;
        button.textContent = "Initializing project\u2026";
        button.setAttribute("aria-busy", "true");
        button.append(codicon("loading codicon-modifier-spin"));
      }
      tour(spec.id);
    });
    return button;
  };
  /** One line of the checklist. Only the first step not done carries its explanation and buttons. */
  const checkRow = (row) => {
    const item = el("li", "check-row");
    item.dataset.step = row.step;
    const state = row.attention ? "attention" : row.state;
    item.dataset.state = state;
    if (row.state === "open") {
      item.setAttribute("aria-current", "step");
      openRow = item;
    }
    const mark = codicon(MARKS[state] ?? MARKS.waiting);
    mark.classList.add("check-mark");
    const main = el("div", "check-main");
    const line = el("div", "check-line");
    line.append(el("span", "check-label", row.label));
    if (row.value) line.append(el("span", "check-value", row.value));
    main.append(line);
    const lines = row.problem?.details ?? row.details ?? [];
    if (row.text || row.buttons.length || row.problem || lines.length) {
      const body = el("div", "check-body");
      if (row.title) body.append(el("p", "check-title", row.title));
      if (row.text) body.append(el("p", "check-text", row.text));
      if (row.note) body.append(el("p", "check-note", row.note));
      if (row.problem || row.buttons.length) {
        const actions = el("div", "check-actions");
        row.problem?.actions.forEach((action, index) => actions.append(problemButton(action, index === 0)));
        for (const spec of row.buttons) actions.append(stepButton(spec));
        body.append(actions);
      }
      if (lines.length) {
        const details = fold("check-details", "row:" + row.step);
        details.append(el("summary", "", "Details"));
        for (const text of lines) details.append(el("div", "check-detail-line", text));
        body.append(details);
      }
      main.append(body);
    }
    item.append(mark, main);
    return item;
  };
  /** The setup checklist: passed steps are a tick and their value, the first one not done explains itself. */
  const checklist = (view) => {
    const list = view.checklist;
    const box = el("section", "checklist");
    box.dataset.kind = view.kind;
    box.setAttribute("aria-label", list.title);
    const head = el("div", "checklist-head");
    head.append(el("h2", "checklist-title", list.title), el("span", "checklist-count", list.done + " of " + list.total));
    const rows = el("ol", "checklist-rows");
    for (const row of list.rows) rows.append(checkRow(row));
    box.append(head, rows);
    if (view.step !== "complete") {
      const skip = el("button", "checklist-skip", "Skip setup");
      skip.addEventListener("click", () => tour("skip"));
      const foot = el("div", "checklist-foot");
      foot.append(skip);
      if (list.note) foot.append(el("span", "checklist-note", list.note));
      box.append(foot);
    }
    return box;
  };

  /** Above the tiles, with several projects in the workspace: which one they are about. Pressing it changes that. */
  const projectRow = (project) => {
    const row = el("button", "project-row");
    const how = project.pinned ? "Always this project" : "Follows the open file";
    row.title = project.path + "\nChoose which project WinTestKit shows";
    row.setAttribute("aria-label", "Project " + project.name + ", " + how);
    row.append(codicon("folder"), el("span", "project-name", project.name), el("span", "project-how", how), codicon("chevron-down"));
    row.addEventListener("click", () => press("project"));
    return row;
  };

  /** The logo of `activity.svg` in its own blues. Its K has the text's colour, so it shows on any theme. */
  const LOGO = [
    ["#0a9ffa", "M657.9 192.5 993 377.4 876.9 443.5 795.1 398.3 572.5 524.9 401.1 430.3 623.7 303.7 541.8 258.5Z"],
    ["#0057ec", "M223 407 328 463 328 697 223 824Z"],
    ["#004ad5", "M223 824 413 588 414 760 315 876Z"],
    ["#0039b7", "M315 876 414 760 414 792 345 892Z"],
    ["#006bf9", "M493 552 601 607 601 1030 493 973 493 749Z"],
    ["#0085fe", "M413 588 421 591 493 749 493 973 484 968 414 792Z"],
    ["#0043d6", "M493 749 601 948 601 1030 493 973Z"],
    ["currentColor", "M763 775 871 682 1031 790 1031 822 904 893Z"],
    ["currentColor", "M763 672 893 477 1032 403 1032 521 775 779 763 775Z"],
    ["currentColor", "M656 609 763 551 763 972 656 1031Z"],
  ];
  const logo = () => {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "welcome-logo");
    svg.setAttribute("viewBox", "213 182 830 859");
    svg.setAttribute("aria-hidden", "true");
    for (const [fill, d] of LOGO) {
      const path = document.createElementNS(ns, "path");
      path.setAttribute("fill", fill);
      path.setAttribute("d", d);
      svg.append(path);
    }
    return svg;
  };
  /** An icon on a soft square, or a picture (the app's icon) in a frame. */
  const badge = (name, picture) => {
    const node = el("span", "tile-icon");
    if (picture && /^data:image\/png;base64,[A-Za-z0-9+/]+={0,2}$/.test(picture)) {
      const image = el("img");
      image.alt = "";
      image.src = picture;
      node.classList.add("has-image");
      node.append(image);
    } else node.append(codicon(name));
    return node;
  };
  const welcomeCard = (spec) => {
    const card = el("div", "welcome-card");
    const text = el("div", "tile-text");
    text.append(el("span", "tile-title", spec.title));
    if (spec.folder) text.append(el("span", "welcome-folder", spec.folder));
    text.append(el("span", "welcome-text", spec.text));
    if (spec.counts.length) {
      const counts = el("div", "welcome-counts");
      for (const count of spec.counts) {
        const item = el("span", "welcome-count");
        item.append(codicon(count.codicon), el("span", "", count.text));
        counts.append(item);
      }
      text.append(counts);
    }
    card.append(badge(spec.codicon, spec.icon), text);
    return card;
  };
  /** The page while WinTestKit is off: what it is, the button that turns it on, and the projects in the open folders. */
  const welcome = (spec, enable) => {
    const page = el("div", "welcome");
    const head = el("div", "welcome-head");
    const intro = el("div", "welcome-intro");
    intro.append(el("h1", "", spec.title), el("p", "", spec.text));
    head.append(logo(), intro);
    const button = el("button", "welcome-enable");
    button.dataset.area = enable.id;
    button.title = enable.tooltip;
    button.append(codicon(enable.codicon), el("span", "", enable.title));
    button.addEventListener("click", () => press(enable.id));
    page.append(head, button, el("p", "welcome-note", spec.note));

    const workspace = el("section", "welcome-section");
    workspace.append(el("h2", "", spec.workspace.title));
    if (spec.workspace.reading) {
      const reading = el("p", "welcome-reading");
      reading.append(codicon("loading codicon-modifier-spin"), el("span", "", "Looking for projects\u2026"));
      workspace.append(reading);
    }
    for (const card of spec.workspace.cards) workspace.append(welcomeCard(card));

    const features = el("section", "welcome-section");
    features.append(el("h2", "", spec.features.title));
    for (const feature of spec.features.items) {
      const row = el("div", "welcome-feature");
      const text = el("div", "tile-text");
      text.append(el("span", "welcome-name", feature.title), el("span", "welcome-text", feature.text));
      row.append(badge(feature.codicon), text);
      features.append(row);
    }
    page.append(workspace, features);
    return page;
  };

  const drawFolder = () => {
    const label = isFolded() ? "Unfold Test Target" : "Fold Test Target";
    folder.title = label;
    folder.setAttribute("aria-label", label);
    folder.setAttribute("aria-expanded", String(!isFolded()));
    folder.replaceChildren();
    folder.append(codicon(isFolded() ? "chevron-down" : "chevron-up"));
  };
  folder.addEventListener("click", () => {
    folded = !isFolded();
    vscode.setState?.({ ...(vscode.getState?.() || {}), targetFolded: folded });
    render();
  });

  const render = () => {
    const scrollTop = target.scrollTop;
    const guideScroll = guide.children[0]?.scrollTop ?? 0;
    root.replaceChildren();
    guide.replaceChildren();
    notices.replaceChildren();
    if (!model) return;
    const step = model.tour
      ? [model.tour.phase, model.tour.step, model.tour.kind].join(":")
      : undefined;
    const solo = model.kind === "disabled" || model.kind === "blocked";
    document.body.classList.toggle("solo", solo);
    // Until the checklist is done there is nothing to do in Pages & Flows: its room goes to the steps.
    const settingUp = !!model.tour?.checklist && model.tour.step !== "complete";
    document.body.classList.toggle("setting-up", settingUp);
    pages.hidden = solo || settingUp;
    // The checklist points at the tiles, so they stay whole while it is on screen.
    const foldable = model.kind === "app" && !model.tour?.checklist && model.tiles.some((spec) => spec.id === "app");
    folder.hidden = !foldable;
    document.body.classList.toggle("foldable", foldable);
    document.body.classList.toggle("target-folded", foldable && isFolded());
    drawFolder();
    if (model.project) root.append(projectRow(model.project));
    let grid;
    if (model.welcome) root.append(welcome(model.welcome, model.tiles[0]));
    else if (foldable && isFolded()) root.append(foldedTarget(model.tiles, model.status?.label === "Stopped" ? "Not running" : model.status?.label));
    else if (model.tiles.length) {
      grid = el("div");
      grid.id = "tiles";
      if (solo) grid.classList.add("solo");
      for (const spec of model.tiles) grid.append(tileGroup(spec));
      root.append(grid);
    }
    openRow = undefined;
    if (model.tour) {
      const box = model.tour.phase === "extras" ? handoff() : checklist(model.tour);
      guide.append(box);
      if (step === shownStep) box.scrollTop = guideScroll;
    }
    if (model.message) notices.append(messageHint(model.message));
    if (model.lastRun) notices.append(lastRunNotice(model.lastRun));
    // In a short window the action and its messages would be below the edge: fold the tiles instead.
    if (foldable && !isFolded() && folded === undefined && overflows()) {
      squeezed = true;
      return render();
    }
    target.scrollTop = scrollTop;
    // What changed must not be out of sight: the next step, the action that runs, or what is wrong.
    if (step !== shownStep) openRow?.scrollIntoView?.({ block: "nearest" });
    shownStep = step;
    root.querySelector(".busy")?.scrollIntoView?.({ block: "nearest" });
    const message = model.message?.text;
    if (message && message !== shownMessage) notices.children[0]?.scrollIntoView?.({ block: "nearest" });
    shownMessage = message;
  };
  window.addEventListener("resize", () => {
    if (model && folded === undefined && (squeezed || overflows())) {
      squeezed = false;
      render();
    }
    openRow?.scrollIntoView?.({ block: "nearest" });
  });

  /** "Today at 1:09 PM", "Yesterday at 4:30 PM", or the date for anything older. */
  const when = (at) => {
    const date = new Date(at);
    const time = date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const day = (value) => new Date(value.getFullYear(), value.getMonth(), value.getDate()).getTime();
    const apart = Math.round((day(new Date()) - day(date)) / 86400000);
    const label = apart === 0 ? "Today" : apart === 1 ? "Yesterday" : date.toLocaleDateString();
    return label + " at " + time;
  };

  /** An informational notice: blue, closable, with the totals and a link to the report. */
  const lastRunNotice = (run) => {
    const hint = el("div", "hint last-run");
    hint.dataset.tone = "info";
    hint.setAttribute("role", "status");
    const icon = codicon("info");
    icon.classList.add("hint-icon");
    const count = (name, value, noun) => {
      const label = value + " " + (value === 1 ? "test" : "tests") + " " + noun;
      const item = el("span", "run-count " + name);
      item.append(codicon({ passed: "pass", failed: "error", skipped: "circle-slash" }[name]), el("span", "", label));
      return item;
    };
    const unreadable = (files) => {
      const item = el("span", "run-count failed");
      item.append(codicon("error"), el("span", "", files + (files === 1 ? " file" : " files") + " couldn't be imported"));
      return item;
    };
    const text = el("span", "hint-text");
    text.append(
      el("span", "run-label", "Last run was " + when(run.at)),
      // Two zeros would hide what did happen: every test was skipped, or none could be read.
      ...(run.passed || run.failed || !(run.skipped || run.unreadable)
        ? [count("passed", run.passed, "passed"), count("failed", run.failed, "failed")]
        : []),
      ...(run.skipped ? [count("skipped", run.skipped, "skipped")] : []),
      ...(run.unreadable ? [unreadable(run.unreadable)] : []),
    );
    if (run.report) {
      const open = el("span", "run-report");
      const link = el("button", "hint-action");
      link.title = "Open the report";
      link.append(codicon("go-to-file"), el("span", "", "View the Report"));
      link.addEventListener("click", () => press(run.open));
      open.append(link, el("span", "", "to diagnose issues"));
      text.append(open);
    }
    hint.append(icon, text);
    const close = el("button", "hint-dismiss");
    close.title = "Dismiss";
    close.setAttribute("aria-label", "Dismiss");
    close.append(codicon("close"));
    close.addEventListener("click", () => press(run.dismiss));
    hint.append(close);
    return hint;
  };

  window.addEventListener("message", (event) => {
    if (event.data?.type !== "model") return;
    model = event.data.model;
    // Most refreshes change nothing; drawing the same view again would only reset what the user opened.
    const text = JSON.stringify(model);
    if (text === shownModel) return;
    shownModel = text;
    shieldIcon = model.shieldIcon;
    render();
  });
  vscode.postMessage({ type: "ready" });
})();
