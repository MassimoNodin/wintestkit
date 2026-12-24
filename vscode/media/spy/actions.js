(function (root) {
  "use strict";
  // The actions of the Methods tab: what each one does, the options under it and what to say when it is done.
  // The server says which of them an object has (python/src/wintestkit/live_actions.py); the names are LiveActionName
  // in schemas/rpc.schema.json.

  // -- Options -------------------------------------------------------------------------------
  // `name` is the argument an option fills in, or `names` for the two of a pair.
  const choice = (name, label, options, initial) => ({ kind: "choice", name, label, options, initial });
  const text = (name, label, placeholder, hint) => ({ kind: "text", name, label, placeholder, hint });
  const onOff = (name, label, initial) => ({ kind: "switch", name, label, initial });
  const count = (name, label, initial) => ({ kind: "count", name, label, initial });
  /** Two whole numbers. `needs`: "both" of them, "any" of them, or neither when left out. */
  const pair = (label, names, needs, prefixes = ["X", "Y"], placeholders = ["centre", "centre"]) => ({ kind: "pair", names, label, needs, prefixes, placeholders });
  const BUTTON = choice("button", "Button", [["left", "Left"], ["right", "Right"], ["middle", "Middle"]], "left");
  const POSITION = pair("Position", ["x", "y"]), START = pair("Start at", ["x", "y"]);
  const DISTANCE = pair("Distance", ["dx", "dy"], "any", ["\u2192", "\u2193"], ["120", "0"]);
  const KEYS = { kind: "keys", name: "modifiers", label: "Hold keys" };
  const INPUT = choice("mode", "Input", [["", "Default"], ["mouse", "Mouse"], ["pattern", "Pattern"]], "");
  const VALUE = { kind: "range", name: "value", label: "Value" };
  const ITEM_HINT = "A number is a position, counting from 0. Put a name in quotes when it is a number or contains a comma.";
  const item = text("items", "Item", "Name or number", ITEM_HINT);
  const items = text("items", "Items", "Names or numbers", "Separate the items with commas. " + ITEM_HINT);
  const path = (example) => text("path", "Path", example, "Separate the levels with |.");

  // -- Actions -------------------------------------------------------------------------------
  const at = (args) => args.x === undefined && args.y === undefined ? "" : ` at ${args.x ?? "centre"}, ${args.y ?? "centre"}`;
  const held = (args) => args.modifiers ? " with " + args.modifiers : "";
  const quoted = (value) => `"${value.length > 60 ? value.slice(0, 59) + "\u2026" : value}"`;
  const pressed = (verb) => (args) => verb + at(args) + held(args);
  const always = (sentence) => () => sentence;
  /** By name, or by "Type.name" where a type has its own options: what it does, its options, and the sentence for when it is done. */
  const ACTIONS = {
    click: ["Left-click its centre", [BUTTON, POSITION, KEYS, INPUT], (args) => pressed({ right: "Right-clicked", middle: "Middle-clicked" }[args.button] || "Clicked")(args)],
    double_click: ["Double-click its centre", [POSITION, KEYS], pressed("Double-clicked")],
    right_click: ["Right-click its centre", [POSITION, KEYS], pressed("Right-clicked")],
    middle_click: ["Middle-click its centre", [POSITION, KEYS], pressed("Middle-clicked")],
    hover: ["Move the mouse over it", [], always("The mouse is over it")],
    scroll: ["Turn the mouse wheel", [choice("direction", "Direction", [["up", "Up"], ["down", "Down"], ["left", "Left"], ["right", "Right"]], "down"), count("clicks", "Wheel clicks", 3), POSITION], (args) => `Scrolled ${args.direction || "down"} ${args.clicks}`],
    open_context_menu: ["Open its context menu", [INPUT], always("Context menu opened")],
    drag_to: ["Drag onto another object", [{ kind: "object", name: "target", label: "Drop on" }, START, pair("Drop at", ["targetX", "targetY"]), BUTTON, KEYS], (args, values) => "Dragged onto " + values.target.label],
    drag_by: ["Drag by a distance", [DISTANCE, START, BUTTON, KEYS], (args) => `Dragged by ${args.dx ?? 0}, ${args.dy ?? 0}`],
    drag: ["Drag from a point in it", [pair("Start at", ["x", "y"], "both", ["X", "Y"], ["10", "10"]), DISTANCE, BUTTON, KEYS], (args) => `Dragged from ${args.x}, ${args.y} by ${args.dx ?? 0}, ${args.dy ?? 0}`],
    focus: ["Give it keyboard focus", [], always("It has keyboard focus")],
    press: ["Press keys in it", [text("keys", "Keys", "Ctrl+A Delete", "Separate key presses with spaces.")], (args) => "Pressed " + args.keys],
    scroll_into_view: ["Scroll until it shows", [], always("Scrolled into view")],
    activate: ["Bring its window forward", [], always("The window is in front")],
    close: ["Ask its window to close", [], always("Asked the window to close")],
    type: ["Enter text", [text("text", "Text", "Text to enter"), onOff("clear", "Replace text", true), onOff("keys", "Key by key", false)], (args) => "Typed " + quoted(args.text)],
    clear: ["Remove all the text", [], always("Text removed")],
    check: ["Turn it on", [INPUT], always("It is on")],
    uncheck: ["Turn it off", [INPUT], always("It is off")],
    toggle: ["Switch it over", [INPUT], always("Switched over")],
    select: ["Select it", [], always("Selected")],
    expand: ["Open it", [INPUT], always("Expanded")],
    collapse: ["Close it up", [INPUT], always("Collapsed")],
    deselect: ["Deselect items", [items], (args) => "Deselected " + args.items],
    clear_selection: ["Deselect everything", [], always("Nothing is selected")],
    click_path: ["Click an item in the menu", [path("File|Export|PDF")], (args) => "Clicked " + args.path],
    click_button: ["Click one of its buttons", [text("name", "Button", "Name or ID"), INPUT], (args) => "Clicked " + args.name],
    set_value: ["Move it to a value", [VALUE, INPUT], (args) => "Set to " + args.value],
    increase: ["Step up", [count("steps", "Steps", 1)], (args) => "Up " + args.steps],
    decrease: ["Step down", [count("steps", "Steps", 1)], (args) => "Down " + args.steps],
    set_date: ["Enter a date", [{ kind: "date", name: "date", label: "Date" }, INPUT], (args) => "Set to " + args.date],
    maximize: ["Fill the screen", [], always("Maximized")],
    minimize: ["Shrink to the taskbar", [], always("Minimized")],
    restore: ["Back to normal size", [], always("Restored")],
    move: ["Move it on the screen", [pair("Position", ["x", "y"], "both", ["X", "Y"], ["100", "100"])], (args) => `Moved to ${args.x}, ${args.y}`],
    resize: ["Change its size", [pair("Size", ["width", "height"], "both", ["W", "H"], ["1280", "800"])], always("Resized")],
  };
  const selectItem = ["Select an item", [item], (args) => "Selected " + args.items];
  const selectItems = ["Select items", [items, onOff("add", "Keep selection", false)], (args) => "Selected " + args.items];
  Object.assign(ACTIONS, {
    "ComboBox.select": selectItem, "TabControl.select": selectItem, "ListBox.select": selectItems, "DataGrid.select": selectItems,
    "TreeView.select": ["Select a branch", [path("Orders|2026|May")], (args) => "Selected " + args.path],
    "TreeView.expand": ["Open a branch", [path("Orders|2026")], (args) => "Expanded " + args.path],
    "TreeView.collapse": ["Close a branch", [path("Orders|2026")], (args) => "Collapsed " + args.path],
    "ScrollBar.set_value": [ACTIONS.set_value[0], [VALUE], ACTIONS.set_value[2]],
    "Window.activate": ["Bring the window forward", [], ACTIONS.activate[2]],
    "Window.close": ["Ask the window to close", [], ACTIONS.close[2]],
    "Window.press": ["Press keys in the window", ACTIONS.press[1], ACTIONS.press[2]],
    "Window.type": [ACTIONS.type[0], [ACTIONS.type[1][0]], ACTIONS.type[2]],
  });
  const needed = (field) => ["text", "object", "date"].includes(field.kind) || !!field.needs || (field.kind === "range" && !field.range);
  /** How to list an action of an object of that WinTestKit type; undefined for an action this version does not know. */
  function describe(type, action, range) {
    const entry = Object.hasOwn(ACTIONS, type + "." + action) ? ACTIONS[type + "." + action] : Object.hasOwn(ACTIONS, action) ? ACTIONS[action] : undefined;
    if (!entry) return undefined;
    const fields = entry[1].map((field) => field.kind === "range" ? { ...field, range } : field);
    return { name: action, label: action + (fields.some(needed) ? "\u2026" : ""), what: entry[0], fields, done: entry[2] };
  }

  // -- Reading the options -------------------------------------------------------------------
  const isWhole = (value) => /^[+-]?\d+$/.test(value) && Number.isSafeInteger(Number(value));
  const missing = (part, field) => ({ part, missing: true, text: field.kind === "object" ? "Pick the object to drop it on." : `Enter a value for ${field.label}.` });
  const READ = {
    choice: (field, values, args) => { const value = values[field.name] ?? field.initial; if (value !== field.initial) args[field.name] = value; },
    switch: (field, values, args) => { args[field.name] = values[field.name] ?? field.initial; },
    count: (field, values, args) => { args[field.name] = values[field.name] ?? field.initial; },
    keys: (field, values, args) => { if (values[field.name]?.length) args[field.name] = values[field.name].join("+"); },
    object: (field, values, args) => { if (!values[field.name]) return missing(field.name, field); args[field.name] = values[field.name].nodeId; },
    date: (field, values, args) => { if (!values[field.name]) return missing(field.name, field); args[field.name] = values[field.name]; },
    text: (field, values, args) => { if (!values[field.name]?.trim()) return missing(field.name, field); args[field.name] = values[field.name]; },
    range: (field, values, args) => {
      const value = String(values[field.name] ?? field.range?.value ?? "").trim();
      if (!value) return missing(field.name, field);
      if (!Number.isFinite(Number(value))) return { part: field.name, text: `${field.label} must be a number.` };
      args[field.name] = Number(value);
    },
    pair: (field, values, args) => {
      const entered = field.names.map((name) => (values[name] ?? "").trim());
      for (const [index, value] of entered.entries()) {
        if (value && !isWhole(value)) return { part: field.names[index], text: `${field.label} must be whole numbers.` };
        if (value) args[field.names[index]] = Number(value);
      }
      if (field.needs && !entered.some(Boolean)) return missing(field.names[0], field);
      if (field.needs === "both" && !entered.every(Boolean)) return missing(field.names[entered.indexOf("")], field);
    },
  };
  /** The arguments to send, or the `problem`: which option to look at (`part`) and why. An option left alone is not sent. */
  function read(fields, values) {
    const args = {};
    for (const field of fields) {
      const problem = READ[field.kind](field, values, args);
      if (problem) return { problem };
    }
    return { args };
  }

  // -- .NET methods and indexed reads ----------------------------------------------------------
  const NUMBERS = ["System.Int32", "System.Int64", "System.Single", "System.Double", "System.Decimal"];
  const parameterKind = (type) => type === "int" ? "int" : type === "System.String" ? "string" : type === "System.Boolean" ? "boolean" : NUMBERS.includes(type) ? "number" : "enum";
  /** One option per parameter, named by its position. */
  const parameterFields = (parameters) => (parameters || []).map((parameter, index) => {
    const type = parameterKind(parameter.type), short = String(parameter.type).split(/[.+]/).pop(), label = parameter.name || "argument";
    const field = { name: String(index), label, type, hint: `${label} (${parameter.type})` };
    return type === "boolean" ? { ...field, kind: "switch", initial: false }
      : { ...field, kind: type === "string" ? "nullable" : "text", placeholder: type === "enum" ? short + " name or flags" : type === "int" ? "Whole number" : short };
  });
  /** The arguments as the host takes them, or the `problem`. An empty string is a value once its field was `open` to see. */
  function readParameters(fields, values, open) {
    const args = [];
    for (const field of fields) {
      const value = values[field.name];
      if (field.kind === "switch") args.push({ kind: "value", text: String(value ?? field.initial) });
      else if (field.kind === "nullable" && values[field.name + ":null"]) args.push({ kind: "null", text: "" });
      else if (!value && !(field.kind === "nullable" && open)) return { problem: missing(field.name, field) };
      else if (field.type === "int" && !(isWhole(value) && Number(value) >= -2147483648 && Number(value) <= 2147483647)) return { problem: { part: field.name, text: `${field.label} must be a whole number.` } };
      else args.push({ kind: field.type === "enum" ? "enum" : "value", text: value ?? "" });
    }
    return { args };
  }

  // -- Controls --------------------------------------------------------------------------------
  // Each control writes to `values` as it is used. `data-part` names the part that has the focus, so a redraw can give it back.
  const make = (tag, className, content) => {
    const node = document.createElement(tag);
    if (tag === "button") node.type = "button";
    if (className) node.className = className;
    if (content !== undefined) node.textContent = content;
    return node;
  };
  /** One of a few options; the highlight slides from the option chosen before. */
  function segmented(label, options, value, name, change) {
    const group = make("div", "segmented");
    group.setAttribute("role", "radiogroup"); group.setAttribute("aria-label", label);
    const choose = (button, focus) => {
      const before = group.querySelector('[aria-checked="true"]');
      if (before === button) return;
      const from = before.getBoundingClientRect(), to = button.getBoundingClientRect();
      for (const other of group.children) { other.setAttribute("aria-checked", String(other === button)); other.tabIndex = other === button ? 0 : -1; other.classList.remove("slide"); }
      if (to.width) { button.style.setProperty("--from-x", `${from.left - to.left}px`); button.style.setProperty("--from-scale", String(from.width / to.width)); button.classList.add("slide"); }
      if (focus) button.focus();
      change(button.dataset.value);
    };
    for (const [key, title] of options) {
      const button = make("button", "", title);
      button.dataset.value = key; button.dataset.part = name + "=" + key;
      button.setAttribute("role", "radio"); button.setAttribute("aria-checked", String(key === value)); button.tabIndex = key === value ? 0 : -1;
      button.addEventListener("click", () => choose(button));
      button.addEventListener("keydown", (event) => {
        const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
        if (!step) return;
        event.preventDefault();
        choose(group.children[([...group.children].indexOf(button) + step + options.length) % options.length], true);
      });
      group.append(button);
    }
    return group;
  }
  /** A text box; `prefix` is the small letter in front of a number. */
  function box(field, name, values, hooks, { prefix, placeholder, type = "text", initial = "" } = {}) {
    const wrap = make("label", "option-box"), input = make("input");
    input.type = type; input.value = values[name] ?? initial; input.placeholder = placeholder || ""; input.dataset.part = name;
    input.autocomplete = "off"; input.spellcheck = false; input.maxLength = 4096;
    input.setAttribute("aria-label", field.label + (prefix ? " " + prefix : "")); if (field.hint) input.title = field.hint;
    if (hooks.problem?.part === name) { wrap.classList.add("invalid"); input.setAttribute("aria-invalid", "true"); }
    input.addEventListener("input", () => { values[name] = input.value; wrap.classList.remove("invalid"); input.removeAttribute("aria-invalid"); });
    input.addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.isComposing) { event.preventDefault(); hooks.run(); } });
    if (prefix) { const mark = make("span", "option-prefix", prefix); mark.setAttribute("aria-hidden", "true"); wrap.append(mark); }
    wrap.append(input);
    return wrap;
  }
  const pressable = (title, part, on, change) => {
    const button = make("button", "option-key", title);
    button.dataset.part = part; button.setAttribute("aria-pressed", String(on));
    button.addEventListener("click", () => { const next = button.getAttribute("aria-pressed") !== "true"; button.setAttribute("aria-pressed", String(next)); change(next); });
    return button;
  };
  const CONTROL = {
    choice: (field, values) => segmented(field.label, field.options, values[field.name] ?? field.initial, field.name, (value) => { values[field.name] = value; }),
    text: (field, values, hooks) => {
      const wrap = box(field, field.name, values, hooks, { placeholder: field.placeholder });
      if (field.type === "number") wrap.querySelector("input").inputMode = "decimal";
      if (field.type === "int") wrap.querySelector("input").inputMode = "numeric";
      return wrap;
    },
    date: (field, values, hooks) => box(field, field.name, values, hooks, { type: "date" }),
    pair: (field, values, hooks) => {
      const both = make("div", "option-pair");
      field.names.forEach((name, index) => { const wrap = box(field, name, values, hooks, { prefix: field.prefixes[index], placeholder: field.placeholders[index] }); wrap.querySelector("input").inputMode = "numeric"; both.append(wrap); });
      return both;
    },
    nullable: (field, values, hooks) => {
      const both = make("div", "option-keys"), wrap = box(field, field.name, values, hooks, { placeholder: field.placeholder }), input = wrap.querySelector("input");
      input.disabled = !!values[field.name + ":null"];
      const none = pressable("Null", field.name + ":null", input.disabled, (on) => { values[field.name + ":null"] = on; input.disabled = on; wrap.classList.remove("invalid"); });
      none.title = "Pass null instead of text";
      both.append(wrap, none);
      return both;
    },
    keys: (field, values) => {
      const group = make("div", "option-keys"), names = ["Ctrl", "Shift", "Alt"];
      group.setAttribute("role", "group"); group.setAttribute("aria-label", field.label);
      for (const name of names) group.append(pressable(name, field.name + "=" + name, !!values[field.name]?.includes(name), (on) => {
        const down = new Set(values[field.name]);
        if (on) down.add(name); else down.delete(name);
        values[field.name] = names.filter((key) => down.has(key));
      }));
      return group;
    },
    switch: (field, values) => {
      const input = make("input", "option-switch");
      input.type = "checkbox"; input.setAttribute("role", "switch"); input.setAttribute("aria-label", field.label); input.dataset.part = field.name; if (field.hint) input.title = field.hint;
      input.checked = values[field.name] ?? field.initial;
      input.addEventListener("change", () => { values[field.name] = input.checked; });
      return input;
    },
    count: (field, values, hooks) => {
      const group = make("div", "option-count"), input = make("input");
      const set = (value) => { values[field.name] = Math.min(100, Math.max(1, Math.round(Number(value)) || 1)); input.value = String(values[field.name]); };
      const step = (sign, title, change) => { const button = make("button", "", sign); button.dataset.part = field.name + sign; button.setAttribute("aria-label", title + " " + field.label.toLowerCase()); button.addEventListener("click", () => set(Number(input.value) + change)); return button; };
      input.type = "text"; input.inputMode = "numeric"; input.maxLength = 3; input.dataset.part = field.name; input.setAttribute("aria-label", field.label); input.value = String(values[field.name] ?? field.initial);
      input.addEventListener("change", () => set(input.value));
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") { event.preventDefault(); set(input.value); hooks.run(); }
        else if (event.key === "ArrowUp" || event.key === "ArrowDown") { event.preventDefault(); set(Number(input.value) + (event.key === "ArrowUp" ? 1 : -1)); }
      });
      group.append(step("\u2212", "Fewer", -1), input, step("+", "More", 1));
      return group;
    },
    /** A slider with the number beside it, or only the number when the object does not say its limits. */
    range: (field, values, hooks) => {
      const wrap = box(field, field.name, values, hooks, { initial: String(field.range?.value ?? ""), placeholder: "Number" }), number = wrap.querySelector("input");
      number.inputMode = "decimal";
      if (!field.range) return wrap;
      const group = make("div", "option-range"), slider = make("input"), { minimum, maximum } = field.range, span = maximum - minimum;
      slider.type = "range"; slider.min = String(minimum); slider.max = String(maximum); slider.step = String(field.range.step || (span > 20 ? 1 : span / 100)); slider.dataset.part = field.name + ":slider"; slider.setAttribute("aria-label", field.label + " slider");
      const show = (value) => { slider.value = value; slider.style.setProperty("--fill", `${Math.min(100, Math.max(0, (Number(slider.value) - minimum) / span * 100))}%`); };
      show(number.value);
      slider.addEventListener("input", () => { values[field.name] = number.value = slider.value; show(slider.value); });
      number.addEventListener("input", () => { if (number.value.trim() && Number.isFinite(Number(number.value))) show(number.value); });
      group.append(slider, wrap);
      return group;
    },
    object: (field, values, hooks) => {
      const button = make("button", "option-pick" + (hooks.problem?.part === field.name ? " invalid" : "")), icon = make("span", "codicon codicon-inspect"), target = values[field.name];
      const label = make("span", "option-pick-name", hooks.picking ? "Stop picking" : target ? target.label : "Pick element");
      icon.setAttribute("aria-hidden", "true"); button.append(icon, label); button.dataset.part = field.name; button.setAttribute("aria-pressed", String(!!hooks.picking));
      button.title = hooks.picking ? "Ctrl+Click the object to drop it on. Esc stops." : target ? target.label + "\nClick to pick another object" : "Pick the object to drop it on, in the app";
      button.addEventListener("click", () => hooks.pick());
      return button;
    },
  };
  /** The control of an option. `hooks`: `run` the action, the `problem` to mark, `pick` an object, and whether it is `picking`. */
  const control = (field, values, hooks) => CONTROL[field.kind](field, values, hooks);

  const api = { ACTIONS, describe, read, parameterFields, readParameters, segmented, control };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.WtkActions = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
