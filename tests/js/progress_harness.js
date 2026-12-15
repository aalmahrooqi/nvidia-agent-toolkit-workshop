// Runs the site's page script against a small stand-in for a page, and prints what the
// progress row (lesson page) or the progress bars (course list) look like at load and
// after each action, together with the state of the page's cells, checks and buttons.
//
//   node progress_harness.js <path to app.js> '<scenario as JSON>'
//
// scenario = {
//   lesson:  slug of the open lesson, or null for the course list,
//   steps:   [{slug, checks, label, current}], every progress link of the rendered page,
//   bars:    [{lessons, parts}], for every course bar of the rendered page: its
//            data-lessons value and the parts it holds (all three when parts is left out),
//   stored:  the saved passes as the browser holds them (a string), or null,
//   storage: "ok"; "refused" for a browser whose storage calls throw; or "blocked" for
//            one that throws as soon as window.localStorage is read,
//   cells:   [{kind, code}], the runnable cells of the page (none when left out),
//   kernel:  true when the page has a Restart kernel button,
//   address: "plain-http" for a page that is not on HTTPS or localhost: the browser then
//            has no crypto.randomUUID and no navigator.clipboard,
//   actions: [{check: id, passed: bool} | {end: bool} | {storage: string} | {pageshow: string}
//             | {press: "check" | "hint" | "run" | "stop" | "reset" | "copy" | "restart",
//                check: id, cell: index}
//             | {edit: index, value: string} | {release: true} | {later: true}
//             | {resize: width, needs: [height, ...]}],
// }
//
// A press is what the keyboard does: the button takes focus, then it is clicked. A press
// (and the older {check} action) can also say how the server answers it:
//   passed: bool                  the check's result,
//   status: number                a failed answer with that status,
//   message: string               ... whose JSON body carries this message,
//   hold: true                    no answer until a {release: true} action.
// {later: true} lets the page's timers run: a label that changed for a moment changes back.
// {resize: width} makes the window that many pixels wide (it starts at 1280) and tells the
// page so; needs lists the height each cell's text takes at that width, in page order.
//
// A lesson of a course with `shell: true` also has the terminal drawer:
//   drawer:   {saved: "open" | "closed", what the browser holds for the drawer (nothing
//             when left out); cdn: "blocked" when the xterm files cannot be fetched},
//   commands: [text, ...], the page's "Run in shell" blocks (none when left out),
//   address:  "https" for a page served over HTTPS, as it is behind the Brev login.
// Its actions:
//   {press: "terminal" | "new-shell"}   the drawer's two buttons,
//   {press: "shell", block: index}      a block's "Run in shell" button; with
//                                       detail: 2, the second click of a double-click,
//   {socket: "open" | "close"}          the server accepts the page's newest WebSocket if
//                                       it is still waiting, or its connection drops,
//   {output: text}                      the shell prints text, if it has a connection,
//   {type: text}                        the reader types in the terminal,
//   {keys: "Escape" | "Shift+Escape"}   a key pressed in the terminal,
//   {cdn: "ok" | "blocked"}             whether the xterm files can be fetched from now on,
//   {drag: [y, y, ...]}                 the reader presses the open drawer's top edge at
//                                       the first height on the screen and moves to each
//                                       of the others; ends: "pointerup" (when left out),
//                                       "pointercancel", "lostpointercapture", or null
//                                       while the button stays down; button: the mouse
//                                       button (0, the main one, when left out); ctrl:
//                                       true when Control is held,
//   {handle: key | "double-click"}      a key pressed with the keyboard on that edge, or
//                                       a double-click on it,
//   {hover: y}                          the pointer moves over that edge to that height on
//                                       the screen, with no button down,
//   {tall: height}                      the window becomes that many pixels tall (it starts
//                                       at 800) and the page is told,
//   {pagehide: true}                    the reader leaves the page, and the browser keeps
//                                       it for the Back button,
//   {leave: true}                       the reader is about to leave (a link, Reload, the
//                                       tab closed): terminal.asked counts the times the
//                                       page had the browser ask first.
// {pageshow: string, persisted: false} is the pageshow that every ordinary load ends with:
// the browser had not kept the page.
// drawer.height is the terminal height the browser holds from an earlier page. A
// {pageshow} action can carry height: what another page kept before this one is shown
// again.
// As in a browser, xterm's Terminal and FitAddon exist only once the page has added their
// scripts and they have loaded, and a WebSocket that is not open yet refuses to send.
"use strict";

const fs = require("fs");
const vm = require("vm");

const [appPath, scenarioText] = process.argv.slice(2);
const scenario = JSON.parse(scenarioText);
const PASSED = "claw-training:passed";

// ---- storage ---------------------------------------------------------------
const kept = new Map();
if (scenario.stored !== null && scenario.stored !== undefined) kept.set(PASSED, scenario.stored);
const refuse = () => {
  throw new Error("storage is not available");
};
const localStorage =
  scenario.storage === "refused"
    ? { getItem: refuse, setItem: refuse, removeItem: refuse }
    : {
        getItem: (key) => (kept.has(key) ? kept.get(key) : null),
        setItem: (key, value) => kept.set(key, String(value)),
        removeItem: (key) => void kept.delete(key),
      };

// ---- elements ----------------------------------------------------------------
// As in a browser, an element that is disabled or hidden while it has the keyboard's
// focus loses it, and the page's body is then the active element.
const body = { name: "body", dataset: scenario.lesson ? { lesson: scenario.lesson, kernel: "" } : {} };
let focused = body;
// Whether the last focus() let the browser scroll to the element. A script that hands
// the focus on passes { preventScroll: true }; a press with the keyboard passes nothing.
let focusMayScroll = false;

function makeElement(name, classes = [], extra = {}) {
  const attributes = {};
  const listeners = {};
  let disabled = false;
  let hidden = Boolean(extra.hidden);
  const node = {
    name,
    dataset: {},
    style: {},
    textContent: extra.text || "",
    classList: { contains: (item) => classes.includes(item) },
    get disabled() {
      return disabled;
    },
    set disabled(value) {
      disabled = Boolean(value);
      if (disabled && focused === node) focused = body;
    },
    get hidden() {
      return hidden;
    },
    set hidden(value) {
      hidden = Boolean(value);
      if (hidden && focused === node) focused = body;
    },
    getAttribute: (key) => (key in attributes ? attributes[key] : null),
    setAttribute: (key, value) => (attributes[key] = String(value)),
    removeAttribute: (key) => delete attributes[key],
    addEventListener: (type, listener) => (listeners[type] = listeners[type] || []).push(listener),
    listeners,
    focus(options) {
      if (disabled || hidden) return;
      focused = node;
      focusMayScroll = !(options && options.preventScroll);
    },
    blur() {
      if (focused === node) focused = body;
    },
    closest: () => null,
    querySelector: () => null,
  };
  delete extra.hidden;
  delete extra.text;
  return Object.assign(node, extra);
}

const buttonState = (button) => ({
  text: button.textContent,
  disabled: button.disabled,
  busy: button.getAttribute("aria-disabled"),
  hidden: button.hidden,
});

// ---- the progress row --------------------------------------------------------
function makeStep(spec) {
  const attributes = { "aria-label": spec.label };
  if (spec.current) attributes["aria-current"] = "page";
  const properties = {};
  return {
    dataset: { slug: spec.slug, checks: spec.checks, label: spec.label },
    style: { setProperty: (name, value) => (properties[name] = value) },
    title: spec.label,
    getAttribute: (name) => (name in attributes ? attributes[name] : null),
    setAttribute: (name, value) => (attributes[name] = value),
    snapshot() {
      return {
        slug: spec.slug,
        state: this.dataset.state === undefined ? null : this.dataset.state,
        done: properties["--done"] === undefined ? null : properties["--done"],
        label: attributes["aria-label"],
        title: this.title,
      };
    },
  };
}

const steps = (scenario.steps || []).map(makeStep);
const pager = { name: "pager" };

// ---- the course list's bars -----------------------------------------------------
const bars = (scenario.bars || []).map((spec) => {
  const attributes = { "aria-valuenow": "0" };
  const parts = {
    ".course-bar": { setAttribute: (name, value) => (attributes[name] = value) },
    ".course-bar-fill": { style: { width: "" } },
    ".course-percent": { textContent: "0% complete" },
  };
  return {
    dataset: { lessons: spec.lessons },
    // A part the page does not have is not there for the script either.
    querySelector: (selector) =>
      (!spec.parts || spec.parts.includes(selector) ? parts[selector] : null) || null,
    snapshot: () => ({
      now: attributes["aria-valuenow"],
      width: parts[".course-bar-fill"].style.width,
      text: parts[".course-percent"].textContent,
    }),
  };
});

// ---- the open lesson's checks ------------------------------------------------
const own = (scenario.steps || []).find((step) => step.current);
const sections = (own ? own.checks.split(" ").filter(Boolean) : []).map((id) => {
  const section = { dataset: { checkId: id }, text: "" };
  const result = {
    hidden: true,
    replaceChildren(...nodes) {
      section.text = nodes.map((node) => node.text).join("");
    },
    append() {},
  };
  const inSection = (button) => (selector) =>
    selector === "button" ? button : selector === ".check" ? section : null;
  const button = makeElement(`check ${id}`, ["btn", "btn-check"], { text: "Check my work" });
  button.closest = inSection(button);
  const hintButton = makeElement(`hint ${id}`, ["btn", "btn-hint"], { text: "Hint" });
  hintButton.closest = inSection(hintButton);
  const hint = makeElement(`hint text ${id}`, ["check-hint"], { hidden: true });
  section.button = button;
  section.hintButton = hintButton;
  section.hint = hint;
  section.querySelector = (selector) =>
    ({ ".btn-check": button, ".check-result": result, ".check-hint": hint })[selector] || null;
  section.snapshot = () => ({
    id,
    state: section.dataset.state === undefined ? null : section.dataset.state,
    text: section.text,
    button: buttonState(button),
    hint: { expanded: hintButton.getAttribute("aria-expanded"), hidden: hint.hidden },
  });
  return section;
});

// ---- the page's cells ----------------------------------------------------------
const cells = (scenario.cells || []).map((spec, index) => {
  const cell = { dataset: { kind: spec.kind || "python" }, controller: null };
  const inCell = (button) => (selector) =>
    selector === "button" ? button : selector === ".cell" || selector === ".codeblock" ? cell : null;
  const parts = {};
  for (const [selector, label, shown] of [
    [".btn-cell-reset", "Reset", false],
    [".btn-copy", "Copy", true],
    [".btn-cell-stop", "Stop", false],
    [".btn-cell-run", "Run", true],
  ]) {
    const button = makeElement(`${label.toLowerCase()} ${index}`, ["btn", selector.slice(1)], {
      text: label,
      hidden: !shown,
    });
    button.closest = inCell(button);
    parts[selector] = button;
  }
  const area = makeElement(`code ${index}`, ["cell-code"], {
    value: spec.code,
    defaultValue: spec.code,
    scrollHeight: 20,
  });
  area.closest = (selector) => (selector === ".cell" ? cell : null);
  parts[".cell-code"] = area;
  parts[".cell-output"] = makeElement(`output ${index}`, ["cell-output"], { hidden: true, scrollHeight: 0 });
  parts[".cell-foot"] = makeElement(`foot ${index}`, ["cell-foot"], { hidden: true });
  parts[".cell-status"] = makeElement(`status ${index}`, ["cell-status"]);
  parts[".cell-elapsed"] = makeElement(`elapsed ${index}`, ["cell-elapsed"]);
  cell.parts = parts;
  cell.querySelector = (selector) => parts[selector] || null;
  cell.snapshot = () => ({
    state: cell.dataset.state === undefined ? null : cell.dataset.state,
    status: parts[".cell-status"].textContent,
    code: area.value,
    height: area.style.height === undefined ? null : area.style.height,
    output: parts[".cell-output"].textContent,
    run: buttonState(parts[".btn-cell-run"]),
    stop: buttonState(parts[".btn-cell-stop"]),
    reset: buttonState(parts[".btn-cell-reset"]),
    copy: buttonState(parts[".btn-copy"]),
  });
  return cell;
});

const restart = scenario.kernel ? makeElement("restart", ["btn"], { text: "Restart kernel" }) : null;
if (restart) restart.closest = (selector) => (selector === "button" ? restart : null);

// What the page says to screen readers, in the order it said it.
const announced = [];
const announcer = {
  name: "announce",
  get textContent() {
    return announced.length ? announced[announced.length - 1] : "";
  },
  set textContent(value) {
    announced.push(String(value));
  },
};

// ---- the server ----------------------------------------------------------------
const requests = [];
const held = [];
let answer = { passed: false };

function respond(path, options) {
  if (answer.status) {
    return {
      ok: false,
      status: answer.status,
      json: async () => {
        // A failure that Tornado words itself is a page of HTML, not JSON.
        if (answer.message === undefined) throw new SyntaxError("Unexpected token <");
        return { message: answer.message };
      },
    };
  }
  if (path === "/api/run") {
    const lines = ['{"output": "ran\\n"}\n', '{"exit": 0}\n'].map((line) => Buffer.from(line));
    return {
      ok: true,
      status: 200,
      body: {
        getReader: () => ({
          read: async () => {
            if (options.signal && options.signal.aborted) throw new Error("aborted");
            return lines.length ? { value: lines.shift(), done: false } : { done: true };
          },
        }),
      },
    };
  }
  const passed = Boolean(answer.passed);
  return { ok: true, status: 200, json: async () => ({ passed, message: "", output: "" }) };
}

function fetchStub(address, options = {}) {
  const path = String(address).split("?")[0];
  requests.push({ path, body: options.body ? JSON.parse(options.body) : null });
  if (!answer.hold) return Promise.resolve(respond(path, options));
  // The answer waits for a {release: true} action, or for the page to give up on it.
  return new Promise((resolve, reject) => {
    const release = () => resolve(respond(path, options));
    held.push(release);
    if (options.signal) {
      options.signal.addEventListener("abort", () => {
        held.splice(held.indexOf(release), 1);
        reject(new Error("aborted"));
      });
    }
  });
}

// ---- the page ----------------------------------------------------------------
const documentListeners = {};
const windowListeners = {};
const windowHeard = {};
const observers = [];
const timers = [];
const copied = [];
let selected = null;

const plainHttp = scenario.address === "plain-http";
const randomBytes = (bytes) => {
  bytes.forEach((_, index) => (bytes[index] = (index * 37 + 11) % 256));
  return bytes;
};

const page = {
  document: {
    // The course list has no open lesson, and no pager.
    body,
    get activeElement() {
      return focused;
    },
    querySelector: (selector) => (selector === ".pager" && scenario.lesson ? pager : null),
    querySelectorAll: (selector) =>
      ({
        ".check": sections,
        ".progress a[data-slug]": steps,
        ".course-progress": bars,
        ".cell-code": cells.map((cell) => cell.parts[".cell-code"]),
        '.cell[data-kind="python"]': cells.filter((cell) => cell.dataset.kind === "python"),
      })[selector] || [],
    getElementById: (id) =>
      ({ "kernel-restart": restart, announce: scenario.lesson ? announcer : null })[id] ||
      drawerParts[id] ||
      null,
    addEventListener: (type, listener) => (documentListeners[type] = listener),
    createTextNode: (text) => ({ text }),
    // A text box the page makes for itself: selecting it is what the copy command copies.
    createElement: (tag) => {
      const made = makeElement(`made ${tag}`, [], { value: "", remove() {} });
      made.select = () => {
        selected = made;
        made.focus();
      };
      return made;
    },
    execCommand: (command) => {
      if (command !== "copy" || !selected) return false;
      copied.push({ how: "copy command", text: selected.value });
      return true;
    },
  },
  navigator: plainHttp
    ? {}
    : { clipboard: { writeText: async (text) => void copied.push({ how: "clipboard", text }) } },
  crypto: plainHttp
    ? { getRandomValues: randomBytes }
    : { randomUUID: () => "00000000-0000-4000-8000-000000000000", getRandomValues: randomBytes },
  performance: { now: () => 0 },
  innerWidth: 1280,
  innerHeight: 800,
  // Every listener the page adds for an event hears it, in the order they were added.
  addEventListener: (type, listener) => {
    const heard = (windowHeard[type] = windowHeard[type] || []);
    heard.push(listener);
    windowListeners[type] = (event) => heard.forEach((each) => each(event));
  },
  fetch: fetchStub,
  IntersectionObserver: class {
    constructor(callback) {
      this.callback = callback;
      this.watching = null;
      this.targets = [];
      observers.push(this);
    }
    observe(target) {
      this.targets.push(target);
      this.watching = target;
    }
    disconnect() {
      this.watching = null;
    }
  },
  // The page's timers wait for a {later: true} action.
  setTimeout: (callback) => timers.push(callback),
  clearTimeout: () => {},
  setInterval,
  clearInterval,
  AbortController,
  TextDecoder,
  Uint8Array,
  Event: class {
    constructor(type) {
      this.type = type;
    }
  },
  console,
};
page.document.body.append = () => {};
page.window = page;

// ---- the terminal drawer -------------------------------------------------------
// The bar and the panel at the foot of a lesson whose course has a terminal, and what a
// browser gives the page to run them with.
const TERMINAL = "claw-training:terminal";
const XTERM = {
  xtermCss: "https://cdn.test/xterm/css/xterm.css",
  xtermJs: "https://cdn.test/xterm/lib/xterm.js",
  xtermFit: "https://cdn.test/addon-fit/lib/addon-fit.js",
};
// The hash the page names beside each address.
const HASHES = {
  xtermCssIntegrity: "sha384-css",
  xtermJsIntegrity: "sha384-js",
  xtermFitIntegrity: "sha384-fit",
};
const drawerSpec = scenario.drawer || null;
if (drawerSpec && drawerSpec.saved) kept.set(TERMINAL, drawerSpec.saved);

// The page sets the terminal's height as a custom property on the root element. Where
// it sets none the stylesheet's own applies: 40% of the window's height, and between
// 200 and 480 pixels.
const HEIGHT = "claw-training:terminal-height";
if (drawerSpec && drawerSpec.height !== undefined) kept.set(HEIGHT, drawerSpec.height);
const rootStyle = new Map();
page.document.documentElement = {
  style: {
    setProperty: (name, value) => void rootStyle.set(name, String(value)),
    removeProperty: (name) => void rootStyle.delete(name),
    getPropertyValue: (name) => rootStyle.get(name) || "",
  },
};
const panelHeight = () =>
  rootStyle.has("--terminal-height")
    ? Number.parseFloat(rootStyle.get("--terminal-height"))
    : Math.min(Math.max(0.4 * page.innerHeight, 200), 480);
page.getComputedStyle = (element) =>
  element === drawerParts["terminal-panel"] ? { height: `${panelHeight()}px` } : {};
let cdn = (drawerSpec && drawerSpec.cdn) || "ok";
const fetched = [];
const pinned = [];
const terminals = [];
const sockets = [];
const last = (list) => list[list.length - 1];

const drawerParts = {};
if (drawerSpec) {
  const part = (id, name, extra) => (drawerParts[id] = makeElement(name, [], extra));
  part("terminal-drawer", "terminal drawer").dataset = { ...XTERM, ...HASHES };
  // The drawer's top edge. Once pressed, it keeps the pointer until the button is let go,
  // wherever the pointer moves, if the page asks for that.
  part("terminal-resize", "resize handle", {
    captured: false,
    setPointerCapture() {
      this.captured = true;
    },
  });
  part("terminal-panel", "terminal panel", { hidden: true });
  part("terminal", "terminal box");
  part("shell-status", "shell status", { hidden: true });
  for (const button of [
    part("terminal-toggle", "terminal button", { text: "Terminal" }),
    part("shell-reconnect", "new shell", { text: "New shell", hidden: true }),
  ]) {
    button.closest = (selector) => (selector === "button" ? button : null);
  }
  drawerParts["terminal-toggle"].setAttribute("aria-expanded", "false");
}

// The body carries a class while the drawer is open: the stylesheet makes room by it.
const bodyClasses = new Set();
body.classList = {
  toggle: (name, on) => (on ? bodyClasses.add(name) : bodyClasses.delete(name)),
  add: (name) => void bodyClasses.add(name),
  remove: (name) => void bodyClasses.delete(name),
};

// A "Run in shell" block: its command, and the button that types it into the terminal.
const shellButtons = (scenario.commands || []).map((text, index) => {
  const code = { textContent: text };
  const block = { querySelector: (selector) => (selector === "code" ? code : null) };
  const button = makeElement(`shell ${index}`, ["btn", "btn-run"], { text: "Run in shell" });
  button.closest = (selector) =>
    selector === "button" ? button : selector === ".codeblock" ? block : null;
  return button;
});

// What the two xterm scripts define. The terminal's own text box is what takes the
// keyboard, and like anything inside a hidden panel it cannot while the panel is hidden.
class Terminal {
  constructor() {
    this.rows = 24;
    this.cols = 80;
    this.screen = "";
    this.textarea = null;
    this.keyHandler = () => true;
    this.typed = () => {};
    terminals.push(this);
  }
  loadAddon(addon) {
    addon.terminal = this;
  }
  open() {
    const box = makeElement("terminal");
    const take = box.focus;
    box.focus = (options) => {
      if (!drawerParts["terminal-panel"].hidden) take(options);
    };
    this.textarea = box;
  }
  attachCustomKeyEventHandler(handler) {
    this.keyHandler = handler;
  }
  onData(listener) {
    this.typed = listener;
  }
  write(text) {
    this.screen += text;
  }
  reset() {
    this.screen = "";
  }
  focus() {
    this.textarea.focus({ preventScroll: true });
  }
}
// The fit add-on gives the terminal the rows its box has room for. On this page a row is
// 10 pixels tall and the panel keeps 20 for the space around the terminal: 30 rows at the
// stylesheet's height in a window 800 pixels tall.
const rowsThatFit = () => Math.floor((panelHeight() - 20) / 10);
class FitAddon {
  proposeDimensions() {
    const hidden = drawerParts["terminal-panel"].hidden;
    return hidden ? undefined : { rows: rowsThatFit(), cols: 100 };
  }
  fit() {
    Object.assign(this.terminal, { rows: rowsThatFit(), cols: 100 });
  }
}

// The page adds a stylesheet or a script to its head and the browser fetches it: the
// element's onload or onerror runs a moment later, never while it is being added.
page.document.head = {
  appendChild(node) {
    const address = node.src || node.href;
    const arrives = cdn === "ok";
    fetched.push(address.split("/").pop());
    pinned.push([node.integrity || null, node.crossOrigin || null]);
    setImmediate(() => {
      if (arrives && address === XTERM.xtermJs) page.Terminal = Terminal;
      if (arrives && address === XTERM.xtermFit) page.FitAddon = { FitAddon };
      const told = arrives ? node.onload : node.onerror;
      if (told) told();
    });
  },
};

// A WebSocket waits until a {socket: "open"} action has the server accept it.
class Socket {
  constructor(address) {
    this.address = address;
    this.readyState = 0;
    this.sent = [];
    sockets.push(this);
  }
  send(text) {
    if (this.readyState !== Socket.OPEN) throw new Error("the socket is not open");
    this.sent.push(JSON.parse(text));
  }
  close() {
    this.readyState = 3;
    setImmediate(() => this.onclose && this.onclose({}));
  }
}
Socket.OPEN = 1;
page.WebSocket = Socket;
// Only the drawer's panel has a size on this page, and the terminal's own box fills it.
// Their size changes when the drawer opens or closes and when the terminal's height does,
// and the browser then tells whoever watches either of them, a moment later.
const panelWatchers = [];
page.ResizeObserver = class {
  constructor(callback) {
    this.callback = callback;
  }
  observe(target) {
    const sized = [drawerParts["terminal-panel"], drawerParts["terminal"]];
    if (target && sized.includes(target)) panelWatchers.push(this.callback);
  }
};
let panelSize = 0;
// How often the page had the browser ask before the reader leaves.
let leaveAsked = 0;
const tellPanelWatchers = () => {
  const size = drawerParts["terminal-panel"].hidden ? 0 : panelHeight();
  if (size === panelSize) return;
  panelSize = size;
  panelWatchers.forEach((callback) => callback([]));
};
// The keys the page kept from the browser while the keyboard was on the edge.
const keysKept = [];
// The same for keys pressed in the terminal, and for mouse buttons pressed on the edge.
const terminalKeysKept = [];
const pressesKept = [];
page.location =
  scenario.address === "https"
    ? { protocol: "https:", host: "lab.test" }
    : { protocol: "http:", host: "127.0.0.1:3000" };

const heightSnapshot = () => {
  const handle = drawerParts["terminal-resize"];
  const told = (name) => handle.getAttribute(`aria-value${name}`);
  return {
    // The height the page asked for on the root element, the panel's height while it is
    // open, and what the browser holds for the next page.
    asked: rootStyle.get("--terminal-height") || null,
    panel: drawerParts["terminal-panel"].hidden ? null : panelHeight(),
    saved: kept.has(HEIGHT) ? kept.get(HEIGHT) : null,
    // What a screen reader is told about the edge, once the page has said anything.
    told:
      told("now") === null
        ? null
        : { min: told("min"), max: told("max"), now: told("now"), text: told("text") },
    dragging: bodyClasses.has("terminal-resizing"),
    captured: handle.captured,
    keysKept: [...keysKept],
    pressesKept: [...pressesKept],
  };
};

const drawerSnapshot = () => {
  if (!drawerSpec) return null;
  const status = drawerParts["shell-status"];
  const terminal = last(terminals);
  const box = terminal && terminal.textarea;
  return {
    open: !drawerParts["terminal-panel"].hidden,
    asked: leaveAsked,
    expanded: drawerParts["terminal-toggle"].getAttribute("aria-expanded"),
    roomMade: bodyClasses.has("terminal-open"),
    // What the status says, while it is shown.
    status: status.hidden ? null : status.textContent,
    newShell: !drawerParts["shell-reconnect"].hidden,
    // Every file the page asked the CDN for, in order, and beside each the hash it must
    // match and how it is asked for.
    fetched: [...fetched],
    pinned: pinned.map((entry) => [...entry]),
    height: heightSnapshot(),
    terminals: terminals.length,
    screen: terminal ? terminal.screen : null,
    keysHint: box ? box.getAttribute("aria-describedby") : null,
    keysKept: [...terminalKeysKept],
    sockets: sockets.map((socket) => ({
      address: socket.address,
      state: ["connecting", "open", "closing", "closed"][socket.readyState],
      sent: [...socket.sent],
    })),
    saved: kept.has(TERMINAL) ? kept.get(TERMINAL) : null,
  };
};

// A getter that throws has to be defined inside the context: Node's vm does not pass on
// one defined on the object that backs it.
const context = vm.createContext(page);
if (scenario.storage === "blocked") {
  vm.runInContext(
    'Object.defineProperty(globalThis, "localStorage", { get() { throw new Error("storage is not available"); } })',
    context,
  );
} else {
  page.localStorage = localStorage;
}

const settle = () => new Promise((resolve) => setImmediate(resolve));
const snapshot = () => steps.map((step) => step.snapshot());
const barSnapshot = () => bars.map((bar) => bar.snapshot());
const pageSnapshot = () => ({
  focus: focused.name,
  focusMayScroll,
  cells: cells.map((cell) => cell.snapshot()),
  checks: sections.map((section) => section.snapshot()),
  restart: restart ? buttonState(restart) : null,
  announced: [...announced],
  copied: [...copied],
  requests: requests.map((request) => request.path),
  terminal: drawerSnapshot(),
});

// The keyboard's Enter on a button: it has the focus, and it is clicked. A button that is
// hidden or disabled can be neither focused nor pressed.
function press(button, detail = 0) {
  if (button.hidden || button.disabled) return;
  button.focus();
  const event = { target: button, detail };
  for (const listener of button.listeners.click || []) listener(event);
  documentListeners.click(event);
}

function buttonFor(action) {
  if (action.press === "restart") return restart;
  if (action.press === "terminal") return drawerParts["terminal-toggle"];
  if (action.press === "new-shell") return drawerParts["shell-reconnect"];
  if (action.press === "shell") return shellButtons[action.block || 0];
  if (action.press === "check" || action.press === "hint") {
    const section = sections.find((item) => item.dataset.checkId === action.check);
    return action.press === "check" ? section.button : section.hintButton;
  }
  const selector = { run: ".btn-cell-run", stop: ".btn-cell-stop", reset: ".btn-cell-reset", copy: ".btn-copy" };
  return cells[action.cell || 0].parts[selector[action.press]];
}

(async () => {
  vm.runInContext(fs.readFileSync(appPath, "utf8"), context, { filename: appPath });
  const report = {
    load: snapshot(),
    after: [],
    bars: { load: barSnapshot(), after: [] },
    page: { load: pageSnapshot(), after: [] },
  };

  for (const action of scenario.actions || []) {
    if ("check" in action && !("press" in action)) {
      answer = action;
      press(sections.find((item) => item.dataset.checkId === action.check).button);
    } else if ("press" in action) {
      answer = action;
      press(buttonFor(action), action.detail);
    } else if ("edit" in action) {
      const area = cells[action.edit].parts[".cell-code"];
      area.value = action.value;
      documentListeners.input({ target: area });
    } else if ("release" in action) {
      answer = { passed: false };
      while (held.length) held.shift()();
    } else if ("later" in action) {
      while (timers.length) timers.shift()();
    } else if ("resize" in action) {
      page.innerWidth = action.resize;
      (action.needs || []).forEach((height, index) => {
        cells[index].parts[".cell-code"].scrollHeight = height;
      });
      // A page that does not listen for the window's size is told nothing.
      if (windowListeners.resize) windowListeners.resize({});
    } else if ("end" in action) {
      // The end of the lesson scrolls into view (or is reported as still out of view).
      for (const observer of observers) {
        if (observer.watching === pager) observer.callback([{ isIntersecting: action.end, target: pager }]);
      }
    } else if ("storage" in action) {
      // Another tab saved a pass.
      kept.set(PASSED, action.storage);
      windowListeners.storage({ key: PASSED });
    } else if ("pageshow" in action) {
      // The browser shows the page again as it left it, after passes were saved elsewhere.
      // With persisted: false it is the first showing of a page that was just loaded.
      kept.set(PASSED, action.pageshow);
      if ("height" in action) kept.set(HEIGHT, action.height);
      windowListeners.pageshow({ persisted: action.persisted !== false });
    } else if ("socket" in action) {
      // The server accepts the page's newest WebSocket if it is still waiting, or that
      // socket's connection drops.
      const socket = last(sockets);
      if (action.socket === "open" && socket && socket.readyState === 0) {
        socket.readyState = Socket.OPEN;
        if (socket.onopen) socket.onopen({});
      } else if (action.socket === "close" && socket && socket.readyState <= Socket.OPEN) {
        socket.readyState = 3;
        if (socket.onclose) socket.onclose({});
      }
    } else if ("output" in action) {
      const socket = last(sockets);
      if (socket && socket.readyState === Socket.OPEN) {
        socket.onmessage({ data: JSON.stringify(["stdout", action.output]) });
      }
    } else if ("type" in action) {
      if (terminals.length) last(terminals).typed(action.type);
    } else if ("keys" in action) {
      // xterm asks the page's key handler first, and types the key only if that agrees.
      const names = action.keys.split("+");
      const event = {
        type: "keydown",
        key: names.pop(),
        shiftKey: names.includes("Shift"),
        preventDefault: () => void terminalKeysKept.push(action.keys),
      };
      const terminal = last(terminals);
      if (terminal && terminal.keyHandler(event) !== false && event.key === "Escape") {
        terminal.typed("\x1b");
      }
    } else if ("cdn" in action) {
      cdn = action.cdn;
    } else if (
      ("drag" in action || "handle" in action || "hover" in action) &&
      !drawerParts["terminal-panel"].hidden
    ) {
      // The edge is only there to press, or to hold the keyboard, while the drawer is open.
      const handle = drawerParts["terminal-resize"];
      const tell = (type, event) =>
        (handle.listeners[type] || []).forEach((listener) => listener(event));
      const at = (clientY, whenKept = () => {}) => ({
        pointerId: 1,
        button: action.button || 0,
        ctrlKey: Boolean(action.ctrl),
        clientY,
        preventDefault: whenKept,
      });
      if ("drag" in action) {
        const [from, ...moves] = action.drag;
        tell("pointerdown", at(from, () => void pressesKept.push(action.button || 0)));
        for (const clientY of moves) tell("pointermove", at(clientY));
        const ends = action.ends === undefined ? "pointerup" : action.ends;
        if (ends) {
          // However the press ends, the edge no longer has the pointer.
          handle.captured = false;
          tell(ends, at(moves.length ? last(moves) : from));
        }
      } else if ("hover" in action) {
        tell("pointermove", at(action.hover));
      } else if (action.handle === "double-click") {
        tell("dblclick", {});
      } else {
        const key = action.handle;
        tell("keydown", { key, preventDefault: () => void keysKept.push(key) });
      }
    } else if ("tall" in action) {
      page.innerHeight = action.tall;
      if (windowListeners.resize) windowListeners.resize({});
    } else if ("pagehide" in action) {
      if (windowListeners.pagehide) windowListeners.pagehide({ persisted: true });
    } else if ("leave" in action) {
      if (windowListeners.beforeunload) {
        windowListeners.beforeunload({ preventDefault: () => void (leaveAsked += 1) });
      }
    }
    for (let turn = 0; turn < 5; turn += 1) await settle();
    if (drawerSpec) tellPanelWatchers();
    report.after.push(snapshot());
    report.bars.after.push(barSnapshot());
    report.page.after.push(pageSnapshot());
  }

  report.stored = kept.has(PASSED) ? kept.get(PASSED) : null;
  report.sessions = [...new Set(requests.map((request) => request.body && request.body.session))];
  report.watchers = observers.length;
  // Everything the page ever asked to watch.
  report.watched = observers.flatMap((observer) =>
    observer.targets.map((target) => (target === pager ? "pager" : "other")),
  );
  report.watching = observers.filter((observer) => observer.watching).length;
  // Let anything still waiting for an answer finish, so the page's clocks stop.
  answer = { passed: false };
  while (held.length) held.shift()();
  for (let turn = 0; turn < 5; turn += 1) await settle();
  process.stdout.write(JSON.stringify(report));
})().catch((error) => {
  process.stderr.write(`${error.stack || error}\n`);
  process.exit(1);
});
