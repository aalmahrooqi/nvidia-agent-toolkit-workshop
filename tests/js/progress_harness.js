// Runs the site's page script against a small stand-in for a page, and prints what the
// progress row (lesson page) or the progress bars (course list) look like at load and
// after each action.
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
//   actions: [{check: id, passed: bool} | {end: bool} | {storage: string} | {pageshow: string}],
// }
"use strict";

const fs = require("fs");
const vm = require("vm");

const [appPath, scenarioText] = process.argv.slice(2);
const scenario = JSON.parse(scenarioText);
const PASSED = "claw-training:passed";

// ---- storage ---------------------------------------------------------------
const kept = new Map();
if (scenario.stored !== null) kept.set(PASSED, scenario.stored);
const refuse = () => {
  throw new Error("storage is not available");
};
const localStorage =
  scenario.storage === "refused"
    ? { getItem: refuse, setItem: refuse }
    : {
        getItem: (key) => (kept.has(key) ? kept.get(key) : null),
        setItem: (key, value) => kept.set(key, String(value)),
      };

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

const steps = scenario.steps.map(makeStep);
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
const own = scenario.steps.find((step) => step.current);
const sections = (own ? own.checks.split(" ").filter(Boolean) : []).map((id) => {
  const result = { hidden: true, replaceChildren() {}, append() {} };
  const section = { dataset: { checkId: id } };
  const button = {
    disabled: false,
    classList: { contains: (name) => name === "btn-check" },
    closest: (selector) => (selector === "button" ? button : selector === ".check" ? section : null),
  };
  section.button = button;
  section.querySelector = (selector) =>
    ({ ".btn-check": button, ".check-result": result })[selector] || null;
  return section;
});

// ---- the page ----------------------------------------------------------------
const documentListeners = {};
const windowListeners = {};
const observers = [];
let answer = { passed: false };

const page = {
  document: {
    // The course list has no open lesson, and no pager.
    body: { dataset: scenario.lesson ? { lesson: scenario.lesson, kernel: "" } : {} },
    querySelector: (selector) => (selector === ".pager" && scenario.lesson ? pager : null),
    querySelectorAll: (selector) =>
      ({ ".check": sections, ".progress a[data-slug]": steps, ".course-progress": bars })[
        selector
      ] || [],
    getElementById: () => null,
    addEventListener: (type, listener) => (documentListeners[type] = listener),
    createTextNode: (text) => ({ text }),
    createElement: () => ({ textContent: "" }),
  },
  crypto: { randomUUID: () => "00000000-0000-4000-8000-000000000000" },
  performance: { now: () => 0 },
  addEventListener: (type, listener) => (windowListeners[type] = listener),
  fetch: async () => ({ ok: true, status: 200, json: async () => ({ ...answer, message: "", output: "" }) }),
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
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  console,
};
page.window = page;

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

(async () => {
  vm.runInContext(fs.readFileSync(appPath, "utf8"), context, { filename: appPath });
  const report = { load: snapshot(), after: [], bars: { load: barSnapshot(), after: [] } };

  for (const action of scenario.actions || []) {
    if ("check" in action) {
      answer = { passed: action.passed };
      const section = sections.find((item) => item.dataset.checkId === action.check);
      documentListeners.click({ target: section.button });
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
      kept.set(PASSED, action.pageshow);
      windowListeners.pageshow({ persisted: true });
    }
    for (let turn = 0; turn < 5; turn += 1) await settle();
    report.after.push(snapshot());
    report.bars.after.push(barSnapshot());
  }

  report.stored = kept.has(PASSED) ? kept.get(PASSED) : null;
  report.watchers = observers.length;
  // Everything the page ever asked to watch.
  report.watched = observers.flatMap((observer) =>
    observer.targets.map((target) => (target === pager ? "pager" : "other")),
  );
  report.watching = observers.filter((observer) => observer.watching).length;
  process.stdout.write(JSON.stringify(report));
})().catch((error) => {
  process.stderr.write(`${error.stack || error}\n`);
  process.exit(1);
});
