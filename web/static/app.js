// Lesson page behaviour: runnable cells, graded checks, API key fields, and the terminal drawer.
// The course list loads this file too: its progress bars read the same saved passes.
(() => {
  "use strict";

  const lesson = document.body.dataset.lesson;
  const API_HEADERS = { "Content-Type": "application/json", "X-Requested-With": "claw-web" };

  // ---- browser session ----------------------------------------------------
  // A random id that ties this browser to its Python kernels and to the API keys
  // it entered. It is not a login; the keys themselves stay on the server.
  // crypto.randomUUID exists only on HTTPS and localhost pages; getRandomValues works on
  // plain HTTP too, which is how the site is reached when it is served with CLAW_WEB_TOKEN.
  function randomId() {
    if (typeof crypto.randomUUID === "function") return crypto.randomUUID().replaceAll("-", "");
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  }

  function sessionId() {
    const KEY = "claw-training:session";
    try {
      let id = window.localStorage.getItem(KEY);
      if (!id) {
        id = randomId();
        window.localStorage.setItem(KEY, id);
      }
      return id;
    } catch {
      // Storage is unavailable: keep one id for as long as this page lives.
      if (!sessionId.fallback) sessionId.fallback = randomId();
      return sessionId.fallback;
    }
  }
  const session = sessionId();

  function post(path, body) {
    return fetch(path, { method: "POST", headers: API_HEADERS, body: JSON.stringify(body) });
  }

  // Why the server refused: the "message" of its answer when it sent one, else the status.
  async function failureText(response) {
    const body = await response.json().catch(() => null);
    const message = body && typeof body.message === "string" ? body.message : "";
    return message || `The server answered ${response.status}.`;
  }

  // A button that is busy stays in the tab order, so the keyboard keeps its place on it:
  // it is dimmed by attribute, not disabled, and a press while it is busy does nothing.
  function setBusy(button, busy) {
    if (busy) button.setAttribute("aria-disabled", "true");
    else button.removeAttribute("aria-disabled");
  }
  const isBusy = (button) => button.getAttribute("aria-disabled") === "true";

  // Says to screen readers what a button did, where the page shows it only as a label
  // that changes for a moment. Emptied when the label changes back, so the same words
  // are news the next time.
  const announcer = document.getElementById("announce");
  function announce(text) {
    if (announcer) announcer.textContent = text;
  }

  // ---- terminal drawer (only on lessons whose course has one) ----------------
  // A bar at the bottom of the page that opens into a real shell. It starts closed:
  // xterm is not loaded and no shell is started until the reader opens it. The server
  // speaks terminado's protocol: JSON arrays such as ["stdin", text] and
  // ["set_size", rows, cols] going up, ["stdout", text] coming down.
  const drawer = document.getElementById("terminal-drawer");
  let runInShell = () => {};
  // True from the press of a Run in shell button until a check on the page passes or a
  // new shell replaces the one it was typed into. What the lesson typed can run for
  // minutes and ask questions on the way.
  let lessonCommandTyped = false;

  if (drawer) {
    const OPEN_KEY = "claw-training:terminal";
    const toggle = document.getElementById("terminal-toggle");
    const panel = document.getElementById("terminal-panel");
    const terminalEl = document.getElementById("terminal");
    const statusEl = document.getElementById("shell-status");
    const reconnect = document.getElementById("shell-reconnect");

    let term = null;
    let fit = null;
    let socket = null;
    let loading = null;
    let styled = false;
    const queued = [];

    const setStatus = (state, text = state) => {
      statusEl.textContent = text;
      statusEl.dataset.state = state;
    };

    // Whether the drawer was left open, so it stays open from lesson to lesson.
    const remember = (open) => {
      try {
        window.localStorage.setItem(OPEN_KEY, open ? "open" : "closed");
      } catch (error) {
        // No storage in this browser: the drawer starts closed on the next page.
      }
    };
    const remembered = () => {
      try {
        return window.localStorage.getItem(OPEN_KEY) === "open";
      } catch (error) {
        return false;
      }
    };

    // The page names a hash beside each CDN address. With it the browser refuses a file
    // that is not byte for byte the one the hash was taken from.
    const pin = (element, integrity) => {
      if (!integrity) return;
      element.integrity = integrity;
      element.crossOrigin = "anonymous";
    };

    const loadScript = (src, integrity) =>
      new Promise((resolve, reject) => {
        const script = document.createElement("script");
        pin(script, integrity);
        script.src = src;
        script.onload = () => resolve();
        script.onerror = () => {
          script.remove();
          reject(new Error(`could not load ${src}`));
        };
        document.head.appendChild(script);
      });

    // xterm comes from the CDN the first time the drawer opens, once per page.
    const loadXterm = () => {
      if (!styled) {
        const sheet = document.createElement("link");
        sheet.rel = "stylesheet";
        pin(sheet, drawer.dataset.xtermCssIntegrity);
        sheet.href = drawer.dataset.xtermCss;
        // One that failed to load is asked for again on the next try.
        sheet.onerror = () => {
          sheet.remove();
          styled = false;
        };
        document.head.appendChild(sheet);
        styled = true;
      }
      if (!loading) {
        loading = loadScript(drawer.dataset.xtermJs, drawer.dataset.xtermJsIntegrity)
          .then(() => loadScript(drawer.dataset.xtermFit, drawer.dataset.xtermFitIntegrity))
          .catch((error) => {
            loading = null;
            throw error;
          });
      }
      return loading;
    };

    const send = (message) => {
      if (socket && socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify(message));
        return true;
      }
      return false;
    };

    const resize = () => {
      if (!term || panel.hidden) return;
      // Ignore the near-zero sizes reported while the page is still laying out;
      // sending them would make the shell wrap its prompt one character per line.
      const size = fit.proposeDimensions();
      if (!size || size.cols < 20 || size.rows < 5) return;
      fit.fit();
      send(["set_size", term.rows, term.cols]);
    };

    const connect = () => {
      if (socket) {
        socket.onclose = null;
        socket.close();
      }
      // A new shell has nothing of the lesson's in it yet: only a command still waiting
      // to be typed goes into this one.
      lessonCommandTyped = queued.length > 0;
      setStatus("connecting");
      const scheme = window.location.protocol === "https:" ? "wss" : "ws";
      const current = new WebSocket(`${scheme}://${window.location.host}/ws/term`);
      socket = current;

      current.onopen = () => {
        setStatus("connected");
        resize();
        while (queued.length) send(["stdin", queued.shift()]);
      };
      current.onmessage = (event) => {
        const [kind, data] = JSON.parse(event.data);
        if (kind === "stdout") term.write(data);
      };
      current.onclose = () => {
        if (socket === current) setStatus("disconnected");
      };
    };

    // Load xterm, put a terminal in the panel, and start a shell behind it.
    const start = () => {
      setStatus("connecting", "loading");
      return loadXterm().then(
        () => {
          if (!term) {
            term = new Terminal({
              cursorBlink: true,
              fontSize: 13,
              fontFamily: 'ui-monospace, "SF Mono", Menlo, Consolas, monospace',
              scrollback: 5000,
              theme: { background: "#0d1110", foreground: "#d7e0d8", cursor: "#76b900" },
            });
            fit = new FitAddon.FitAddon();
            term.loadAddon(fit);
            term.open(terminalEl);
            // The terminal keeps Tab for the shell, so the keyboard needs another way out.
            if (term.textarea) term.textarea.setAttribute("aria-describedby", "terminal-keys");
            term.attachCustomKeyEventHandler((event) => {
              if (event.type === "keydown" && event.key === "Escape" && event.shiftKey) {
                // Handled here, so the browser does not also act on it (Shift+Escape opens
                // the browser's task manager on Windows and Linux).
                event.preventDefault();
                toggle.focus();
                return false;
              }
              return true;
            });
            term.onData((data) => send(["stdin", data]));
            new ResizeObserver(() => resize()).observe(terminalEl);
          }
          connect();
        },
        () => setStatus("disconnected", "could not load the terminal"),
      );
    };

    const setOpen = (open, { focus = true, save = true } = {}) => {
      panel.hidden = !open;
      statusEl.hidden = !open;
      reconnect.hidden = !open;
      toggle.setAttribute("aria-expanded", String(open));
      document.body.classList.toggle("terminal-open", open);
      if (save) remember(open);
      if (!open) return;
      // The shell keeps running while the drawer is closed, so reopening shows it as it was.
      (term ? Promise.resolve() : start()).then(() => {
        resize();
        if (focus && term) term.focus();
      });
    };

    // ---- the drawer's height ----
    // The open drawer's top edge is a handle. Dragging it, or the arrow keys while it has
    // the keyboard, makes the terminal taller or shorter, and a double-click gives back the
    // usual height. The height is kept, so it is the same from lesson to lesson.
    const HEIGHT_KEY = "claw-training:terminal-height";
    const MIN_HEIGHT = 120;
    const HEIGHT_STEP = 24;
    const resizer = document.getElementById("terminal-resize");
    const root = document.documentElement;
    // The height the reader chose, in pixels, or null while the stylesheet decides it.
    let chosen = null;
    let drag = null;

    // However tall the terminal is asked to be, the top of the page stays in view.
    const maxHeight = () => Math.max(MIN_HEIGHT, window.innerHeight - 120);
    const clampHeight = (height) =>
      Math.round(Math.min(Math.max(height, MIN_HEIGHT), maxHeight()));
    const panelHeight = () => Number.parseFloat(window.getComputedStyle(panel).height) || 0;

    // What a screen reader is told about the handle: where it is, and how far it can go.
    const describeHandle = () => {
      if (panel.hidden) return;
      const height = Math.round(panelHeight());
      resizer.setAttribute("aria-valuemin", String(Math.min(MIN_HEIGHT, height)));
      resizer.setAttribute("aria-valuemax", String(Math.max(maxHeight(), height)));
      resizer.setAttribute("aria-valuenow", String(height));
      resizer.setAttribute("aria-valuetext", `${height} pixels`);
    };

    // The page's space under the lesson and the terminal's rows both follow this one value.
    const setHeight = (height) => {
      chosen = height;
      if (height === null) root.style.removeProperty("--terminal-height");
      else root.style.setProperty("--terminal-height", `${clampHeight(height)}px`);
      describeHandle();
    };
    const rememberHeight = () => {
      try {
        if (chosen === null) window.localStorage.removeItem(HEIGHT_KEY);
        else window.localStorage.setItem(HEIGHT_KEY, String(chosen));
      } catch (error) {
        // No storage in this browser: the terminal is its usual height on the next page.
      }
    };
    const rememberedHeight = () => {
      try {
        const stored = window.localStorage.getItem(HEIGHT_KEY);
        return stored !== null && /^\d+$/.test(stored) ? Number(stored) : null;
      } catch (error) {
        return null;
      }
    };

    // The panel also changes size when the drawer opens and when the window does.
    new ResizeObserver(describeHandle).observe(panel);

    resizer.addEventListener("pointerdown", (event) => {
      // The main button only, and not with Control held: on a Mac that press opens the
      // browser's menu, and the page never hears the button let go.
      if (event.button !== 0 || event.ctrlKey) return;
      // Nothing else starts with this press: no text selection, no focus ring on the edge.
      event.preventDefault();
      resizer.setPointerCapture(event.pointerId);
      // A second finger on the edge starts over: what the first one reached is kept first.
      endDrag();
      drag = { from: event.clientY, height: panelHeight(), moved: false };
      document.body.classList.add("terminal-resizing");
    });
    resizer.addEventListener("pointermove", (event) => {
      if (!drag) return;
      drag.moved = true;
      // Up is taller: the edge follows the pointer.
      setHeight(clampHeight(drag.height + drag.from - event.clientY));
    });
    const endDrag = () => {
      if (!drag) return;
      const { moved } = drag;
      drag = null;
      document.body.classList.remove("terminal-resizing");
      if (moved) rememberHeight();
    };
    resizer.addEventListener("pointerup", endDrag);
    resizer.addEventListener("pointercancel", endDrag);
    resizer.addEventListener("lostpointercapture", endDrag);

    resizer.addEventListener("dblclick", () => {
      setHeight(null);
      rememberHeight();
    });

    resizer.addEventListener("keydown", (event) => {
      const height = panelHeight();
      let target;
      if (event.key === "ArrowUp") target = height + HEIGHT_STEP;
      else if (event.key === "ArrowDown") target = height - HEIGHT_STEP;
      else if (event.key === "PageUp") target = height + 5 * HEIGHT_STEP;
      else if (event.key === "PageDown") target = height - 5 * HEIGHT_STEP;
      else if (event.key === "Home") target = MIN_HEIGHT;
      else if (event.key === "End") target = maxHeight();
      else return;
      event.preventDefault();
      setHeight(clampHeight(target));
      rememberHeight();
    });

    // A smaller window can ask for a shorter terminal; a larger one gives the height back.
    window.addEventListener("resize", () => {
      if (chosen !== null) setHeight(chosen);
    });
    // Back and Forward can show this page again as it was. The height may have been
    // changed on another lesson since then.
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) setHeight(rememberedHeight());
    });

    setHeight(rememberedHeight());

    toggle.addEventListener("click", () => setOpen(panel.hidden));
    reconnect.addEventListener("click", () => {
      if (!term) {
        start().then(() => term && term.focus());
        return;
      }
      term.reset();
      connect();
      term.focus();
    });

    // The browser may keep a page the reader has left, to show it again as it was on Back or
    // Forward. Its shell ends when the page is left, so no shell runs for a page nobody is
    // looking at, and a new one starts when the page is shown again.
    window.addEventListener("pagehide", () => {
      if (!socket) return;
      socket.onclose = null;
      socket.close();
    });
    window.addEventListener("pageshow", (event) => {
      if (!event.persisted || !term) return;
      term.reset();
      connect();
    });

    // Leaving the page ends its shell, and with it a command the lesson typed there. So
    // the browser asks first: for a link, Next, Reload, or closing the tab.
    window.addEventListener("beforeunload", (event) => {
      if (!lessonCommandTyped || !socket || socket.readyState !== WebSocket.OPEN) return;
      event.preventDefault();
      // Browsers from before 2024 ask only when this is set too.
      event.returnValue = true;
    });

    // Type a command block into the shell, one Enter per line. Opens the drawer if needed.
    runInShell = (text) => {
      lessonCommandTyped = true;
      const input = text.replace(/\s+$/, "").replace(/\r?\n/g, "\r") + "\r";
      if (!send(["stdin", input])) {
        // A second press while the first still waits for a shell types nothing more.
        if (!queued.includes(input)) queued.push(input);
        if (term) connect();
      }
      if (panel.hidden) setOpen(true);
      else if (term) term.focus();
    };

    if (remembered()) setOpen(true, { focus: false, save: false });
  }

  // ---- cells --------------------------------------------------------------
  // A cell is editable code with a Run button. The server runs it and streams
  // the output back as newline-delimited JSON: {"output": text} ... {"exit": code}.
  // Bash cells each run on their own; Python cells share one kernel per lesson.
  const MAX_OUTPUT_CHARS = 200000;

  function autosize(area) {
    area.style.height = "auto";
    area.style.height = `${area.scrollHeight + 2}px`;
  }

  function setCellState(cell, state, text) {
    cell.dataset.state = state;
    cell.querySelector(".cell-foot").hidden = false;
    cell.querySelector(".cell-status").textContent = text;
  }

  async function runCell(cell) {
    if (cell.controller) return;
    const output = cell.querySelector(".cell-output");
    const runButton = cell.querySelector(".btn-cell-run");
    const stopButton = cell.querySelector(".btn-cell-stop");
    const controller = new AbortController();
    const started = performance.now();
    let text = "";
    let exitCode = null;

    cell.controller = controller;
    output.hidden = false;
    output.textContent = "";
    setBusy(runButton, true);
    stopButton.hidden = false;
    setCellState(cell, "running", "Running…");
    // Count the seconds, so a cell that prints nothing for a while still shows it is alive.
    // The count sits beside the status, not in it: the status is announced by screen
    // readers whenever it changes, and a count would be announced every second.
    const clock = cell.querySelector(".cell-elapsed");
    const ticker = setInterval(() => {
      if (clock) clock.textContent = ` ${Math.floor((performance.now() - started) / 1000)}s`;
    }, 1000);

    try {
      const response = await fetch("/api/run", {
        method: "POST",
        headers: API_HEADERS,
        body: JSON.stringify({
          code: cell.querySelector(".cell-code").value,
          kind: cell.dataset.kind || "bash",
          lesson,
          session,
        }),
        signal: controller.signal,
      });
      if (!response.ok) throw new Error(await failureText(response));

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let pending = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        pending += decoder.decode(value, { stream: true });
        let newline;
        while ((newline = pending.indexOf("\n")) >= 0) {
          const line = pending.slice(0, newline);
          pending = pending.slice(newline + 1);
          if (!line) continue;
          const event = JSON.parse(line);
          if (typeof event.output === "string") {
            text = (text + event.output).slice(-MAX_OUTPUT_CHARS);
            output.textContent = text;
            output.scrollTop = output.scrollHeight;
          }
          if (typeof event.exit === "number") exitCode = event.exit;
        }
      }

      // The footer always reports the run, so a cell that prints nothing still visibly ran.
      const seconds = ((performance.now() - started) / 1000).toFixed(1);
      const quiet = text ? "" : " · no output";
      if (!text) output.hidden = true;
      if (exitCode === 0) setCellState(cell, "pass", `✓ Done in ${seconds}s${quiet}`);
      else if (exitCode === null) setCellState(cell, "fail", "✗ The run ended without a result.");
      else if (cell.dataset.kind === "python") setCellState(cell, "fail", `✗ Error after ${seconds}s`);
      else setCellState(cell, "fail", `✗ Exit code ${exitCode} after ${seconds}s`);
    } catch (error) {
      if (controller.signal.aborted) setCellState(cell, "stopped", "■ Stopped");
      else setCellState(cell, "fail", `✗ Could not run the cell. ${error.message}`);
    } finally {
      clearInterval(ticker);
      if (clock) clock.textContent = "";
      cell.controller = null;
      setBusy(runButton, false);
      // Stop is about to go: if it has the focus, hand that to Run.
      if (document.activeElement === stopButton) runButton.focus({ preventScroll: true });
      stopButton.hidden = true;
    }
  }

  for (const area of document.querySelectorAll(".cell-code")) autosize(area);

  // A bash cell wraps its long lines, so its height depends on its width: the cells are
  // sized again when the window's width changes. A phone's toolbar sliding away changes
  // only the height, and nothing needs doing then.
  let sizedAtWidth = window.innerWidth;
  window.addEventListener("resize", () => {
    if (window.innerWidth === sizedAtWidth) return;
    sizedAtWidth = window.innerWidth;
    for (const area of document.querySelectorAll(".cell-code")) autosize(area);
  });

  document.addEventListener("input", (event) => {
    if (!event.target.classList.contains("cell-code")) return;
    const area = event.target;
    autosize(area);
    area.closest(".cell").querySelector(".btn-cell-reset").hidden = area.value === area.defaultValue;
  });

  document.addEventListener("keydown", (event) => {
    if (!event.target.classList.contains("cell-code")) return;
    const area = event.target;
    if (event.key === "Enter" && event.shiftKey) {
      // Shift+Enter runs the cell, as in a notebook.
      event.preventDefault();
      runCell(area.closest(".cell"));
    } else if (event.key === "Tab" && !event.shiftKey && !event.metaKey && !event.ctrlKey) {
      // Tab indents instead of leaving the cell; Escape then Tab moves on.
      event.preventDefault();
      area.setRangeText("    ", area.selectionStart, area.selectionEnd, "end");
      area.dispatchEvent(new Event("input", { bubbles: true }));
    } else if (event.key === "Escape") {
      area.blur();
    }
  });

  // ---- Python kernel ------------------------------------------------------
  const restartButton = document.getElementById("kernel-restart");
  if (restartButton) {
    restartButton.addEventListener("click", async () => {
      if (isBusy(restartButton)) return;
      setBusy(restartButton, true);
      try {
        const response = await post("/api/kernel", { lesson, session });
        if (!response.ok) throw new Error(`The server answered ${response.status}.`);
        for (const cell of document.querySelectorAll('.cell[data-kind="python"]')) {
          delete cell.dataset.state;
          cell.querySelector(".cell-status").textContent = "";
          cell.querySelector(".cell-foot").hidden = true;
          const output = cell.querySelector(".cell-output");
          output.textContent = "";
          output.hidden = true;
        }
        restartButton.textContent = "Kernel restarted";
      } catch (error) {
        restartButton.textContent = "Restart failed";
      } finally {
        announce(restartButton.textContent);
        window.setTimeout(() => {
          restartButton.textContent = "Restart kernel";
          setBusy(restartButton, false);
          announce("");
        }, 1500);
      }
    });
  }

  // ---- API key fields -----------------------------------------------------
  const keyForms = [...document.querySelectorAll(".key-form")];

  function showKeyStatus(form, state, text) {
    form.dataset.state = state;
    form.querySelector(".key-status").textContent = text;
  }

  if (keyForms.length) {
    fetch(`/api/keys?session=${encodeURIComponent(session)}`, { headers: API_HEADERS })
      .then((response) => (response.ok ? response.json() : { keys: {} }))
      .then(({ keys }) => {
        for (const form of keyForms) {
          if (keys[form.dataset.keyName]) showKeyStatus(form, "saved", "Saved for this session");
        }
      })
      .catch(() => {});
  }

  for (const form of keyForms) {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const input = form.querySelector(".key-input");
      showKeyStatus(form, "saving", "Saving…");
      try {
        const response = await post("/api/keys", {
          session,
          name: form.dataset.keyName,
          value: input.value,
        });
        const body = await response.json().catch(() => ({}));
        if (response.ok && body.saved) {
          input.value = "";
          showKeyStatus(form, "saved", "Saved for this session");
        } else {
          showKeyStatus(form, "error", body.message || `The server answered ${response.status}.`);
        }
      } catch (error) {
        showKeyStatus(form, "error", `Could not save the key. ${error.message}`);
      }
    });
  }

  // ---- graded checks ------------------------------------------------------
  const STORE_KEY = "claw-training:passed";
  // What passed on this page is also kept here, so the progress row still moves in a
  // browser that refuses storage.
  const passedHere = new Set();

  function passedChecks() {
    let stored = [];
    try {
      stored = JSON.parse(window.localStorage.getItem(STORE_KEY) || "[]");
    } catch {
      // Storage is unavailable or holds something unreadable.
    }
    return new Set([...(Array.isArray(stored) ? stored : []), ...passedHere]);
  }

  function rememberPass(key) {
    passedHere.add(key);
    // What the lesson typed into the shell has done its work.
    lessonCommandTyped = false;
    try {
      window.localStorage.setItem(STORE_KEY, JSON.stringify([...passedChecks()]));
    } catch {
      // Progress is a convenience; the page works without storage.
    }
    renderProgress();
  }

  function showResult(section, state, message, output) {
    const result = section.querySelector(".check-result");
    result.hidden = false;
    result.replaceChildren(document.createTextNode(message));
    if (output && output.trim()) {
      const detail = document.createElement("pre");
      detail.textContent = output.trim();
      result.append(detail);
    }
    section.dataset.state = state;
  }

  async function runCheck(section) {
    const button = section.querySelector(".btn-check");
    if (isBusy(button)) return;
    setBusy(button, true);
    showResult(section, "running", "Checking…", "");
    try {
      const response = await post("/api/check", { lesson, id: section.dataset.checkId, session });
      if (!response.ok) throw new Error(await failureText(response));
      const body = await response.json();
      if (body.passed) {
        rememberPass(`${lesson}/${section.dataset.checkId}`);
        showResult(section, "pass", body.message, "");
      } else {
        showResult(section, "fail", body.message, body.output);
      }
    } catch (error) {
      showResult(section, "fail", `Could not run the check. ${error.message}`, "");
    } finally {
      setBusy(button, false);
    }
  }

  const alreadyPassed = passedChecks();
  for (const section of document.querySelectorAll(".check")) {
    if (alreadyPassed.has(`${lesson}/${section.dataset.checkId}`)) {
      showResult(section, "pass", "Passed earlier in this browser.", "");
    }
  }

  // ---- course progress ----------------------------------------------------
  // A lesson is complete when every check on it has passed in this browser. A lesson
  // with no checks is complete once its last line has been on screen. A lesson page
  // opens with a row of circles, one per lesson of its course; the course list shows a
  // percentage bar in every course.
  const READ_MARK = "read";
  const steps = [...document.querySelectorAll(".progress a[data-slug]")];
  const bars = [...document.querySelectorAll(".course-progress")];

  // How far one lesson is: checks passed, whether it is complete, and its share from 0 to 1.
  function lessonProgress(slug, checks, passed) {
    const done = checks.filter((id) => passed.has(`${slug}/${id}`)).length;
    const finished = checks.length ? done === checks.length : passed.has(`${slug}/${READ_MARK}`);
    return { done, finished, share: finished ? 1 : done / (checks.length || 1) };
  }

  function renderProgress() {
    const passed = passedChecks();
    for (const step of steps) {
      const checks = step.dataset.checks.split(" ").filter(Boolean);
      const { done, finished, share } = lessonProgress(step.dataset.slug, checks, passed);

      let state = "";
      if (finished) state = "completed";
      else if (done) state = `${done} of ${checks.length} checks passed`;
      const here = step.getAttribute("aria-current") ? "this lesson" : "";
      const notes = [here, state].filter(Boolean).join(", ");
      const label = notes ? `${step.dataset.label} (${notes})` : step.dataset.label;
      step.title = label;
      step.setAttribute("aria-label", label);
      // The stylesheet draws a tick for "done", and otherwise fills the circle's rim
      // by the share of the checks passed.
      if (finished) step.dataset.state = "done";
      else delete step.dataset.state;
      step.style.setProperty("--done", `${Math.round(share * 100)}%`);
    }

    // Every lesson of a course counts the same, and a lesson that is part done counts
    // by its share. Only a course with every lesson complete shows 100%, and any
    // progress at all shows at least 1%.
    for (const bar of bars) {
      const lessons = JSON.parse(bar.dataset.lessons);
      let total = 0;
      for (const [slug, checks] of lessons) total += lessonProgress(slug, checks, passed).share;
      let percent = lessons.length ? Math.round((total / lessons.length) * 100) : 0;
      if (total > 0) percent = Math.max(1, percent);
      if (total < lessons.length) percent = Math.min(99, percent);
      bar.querySelector(".course-bar").setAttribute("aria-valuenow", String(percent));
      bar.querySelector(".course-bar-fill").style.width = `${percent}%`;
      bar.querySelector(".course-percent").textContent = `${percent}% complete`;
    }
  }

  renderProgress();
  // Another tab of the same course passed a check.
  window.addEventListener("storage", (event) => {
    if (event.key === STORE_KEY || event.key === null) renderProgress();
  });
  // Back and Forward can show this page again as it was, without running this script.
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) renderProgress();
  });

  const ownStep = steps.find((step) => step.getAttribute("aria-current"));
  const lessonEnd = document.querySelector(".pager");
  if (ownStep && !ownStep.dataset.checks && lessonEnd && "IntersectionObserver" in window) {
    const watcher = new IntersectionObserver((entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return;
      watcher.disconnect();
      rememberPass(`${lesson}/${READ_MARK}`);
    });
    watcher.observe(lessonEnd);
  }

  // ---- buttons ------------------------------------------------------------
  // navigator.clipboard exists only on HTTPS and localhost pages. Elsewhere the older
  // copy command still works on text selected in a text box, so one is made for a moment.
  function copyText(text) {
    if (navigator.clipboard) return navigator.clipboard.writeText(text);
    const pressed = document.activeElement;
    const box = document.createElement("textarea");
    box.value = text;
    // Fixed in place and out of sight, so the page does not scroll to it.
    box.style.position = "fixed";
    box.style.top = "0";
    box.style.opacity = "0";
    document.body.append(box);
    box.select();
    const copied = document.execCommand("copy");
    box.remove();
    // Selecting the box took the focus: give it back to the button that was pressed.
    if (pressed && pressed.focus) pressed.focus({ preventScroll: true });
    return copied ? Promise.resolve() : Promise.reject(new Error("The browser did not copy."));
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;

    if (button.classList.contains("btn-cell-run")) {
      runCell(button.closest(".cell"));
    } else if (button.classList.contains("btn-cell-stop")) {
      const cell = button.closest(".cell");
      if (cell.controller) cell.controller.abort();
    } else if (button.classList.contains("btn-cell-reset")) {
      const area = button.closest(".cell").querySelector(".cell-code");
      area.value = area.defaultValue;
      autosize(area);
      // Reset is about to go: if it has the focus, hand that to the code it restored.
      if (document.activeElement === button) area.focus({ preventScroll: true });
      button.hidden = true;
    } else if (button.classList.contains("btn-run") || button.classList.contains("btn-copy")) {
      const holder = button.closest(".codeblock");
      const area = holder.querySelector(".cell-code");
      const code = area ? area.value : holder.querySelector("code").textContent;
      if (button.classList.contains("btn-run")) {
        // The second click of a double-click would type the command again, as the answer
        // to whatever the first one asks.
        if (event.detail > 1) return;
        runInShell(code);
      } else {
        copyText(code).then(
          () => {
            button.textContent = "Copied";
            announce("Copied");
            window.setTimeout(() => {
              button.textContent = "Copy";
              announce("");
            }, 1200);
          },
          // Nothing was copied, and the label still says so.
          () => {},
        );
      }
    } else if (button.classList.contains("btn-check")) {
      if (button.closest(".check")) runCheck(button.closest(".check"));
    } else if (button.classList.contains("btn-hint")) {
      const hint = button.closest(".check").querySelector(".check-hint");
      hint.hidden = !hint.hidden;
      button.setAttribute("aria-expanded", String(!hint.hidden));
    }
  });
})();
