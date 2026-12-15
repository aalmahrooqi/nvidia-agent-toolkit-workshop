"""Tests for what the pages do in the browser: buttons, messages, focus, themes, layout.

The script tests run the real ``web/static/app.js`` under Node against a stand-in page
(``tests/js/progress_harness.js``), where an element that is disabled or hidden while it
has the keyboard's focus loses it, as in a browser. The stylesheet tests read the rules
a browser would apply; how the pages look was checked in a browser when they were written.
"""

import json
import re
import subprocess

from tests.test_web import _SiteCase
from tests.test_web_progress import NODE, STATIC, _rule, _run_scenario, needs_node

STYLES = (STATIC / "style.css").read_text(encoding="utf-8")
SCRIPT = (STATIC / "app.js").read_text(encoding="utf-8")

PYTHON_CELL = "print('hi')"
RUN_FAILED = "✗ Could not run the cell. "
CHECK_FAILED = "Could not run the check. "


def _page(**scenario) -> dict:
    """Run app.js on a lesson page with two cells, two checks and a Restart kernel button."""
    page = {
        "lesson": "sample",
        "steps": [
            {
                "slug": "sample",
                "checks": "check-1 check-2",
                "label": "1. Sample Lesson",
                "current": True,
            }
        ],
        "stored": None,
        "storage": "ok",
        "cells": [{"kind": "python", "code": PYTHON_CELL}, {"kind": "bash", "code": "echo hi"}],
        "kernel": True,
    }
    page.update(scenario)
    return _run_scenario(page)


def _after(report: dict) -> list[dict]:
    """The page as it stood after each action."""
    return report["page"]["after"]


@needs_node
class TestPlainHttpPage:
    """A page that is not on HTTPS or localhost has no crypto.randomUUID and no clipboard."""

    def test_script_runs_and_makes_a_session_id_the_server_accepts(self):
        report = _page(address="plain-http", actions=[{"check": "check-1", "passed": True}])
        assert report["load"][0]["done"] == "0%", "the script got as far as the progress row"
        assert report["after"][0][0]["done"] == "50%"
        (session,) = report["sessions"]
        assert re.fullmatch(r"[0-9a-f]{32}", session)

    def test_session_id_comes_from_random_uuid_where_the_browser_has_it(self):
        report = _page(actions=[{"check": "check-1", "passed": True}])
        assert report["sessions"] == ["00000000000040008000000000000000"]

    def test_copy_falls_back_to_the_copy_command_and_keeps_the_keyboard(self):
        actions = [{"press": "copy", "cell": 0}, {"later": True}]
        pressed, later = _after(_page(address="plain-http", actions=actions))
        assert pressed["copied"] == [{"how": "copy command", "text": PYTHON_CELL}]
        assert pressed["cells"][0]["copy"]["text"] == "Copied"
        assert pressed["focus"] == "copy 0", "the text box used for copying gave the focus back"
        assert pressed["focusMayScroll"] is False, "giving it back must not scroll the page"
        assert later["cells"][0]["copy"]["text"] == "Copy"

    def test_copy_uses_the_clipboard_where_the_browser_has_one(self):
        (pressed,) = _after(_page(actions=[{"press": "copy", "cell": 1}]))
        assert pressed["copied"] == [{"how": "clipboard", "text": "echo hi"}]
        assert pressed["cells"][1]["copy"]["text"] == "Copied"


@needs_node
class TestFailedAnswers:
    """A failed answer shows the server's own words when it sent some."""

    SAID = "Too many cells are running. Stop one first."

    def test_failed_run_shows_what_the_server_said(self):
        actions = [{"press": "run", "cell": 0, "status": 429, "message": self.SAID}]
        cell = _after(_page(actions=actions))[0]["cells"][0]
        assert (cell["state"], cell["status"]) == ("fail", RUN_FAILED + self.SAID)

    def test_failed_check_shows_what_the_server_said(self):
        actions = [{"press": "check", "check": "check-1", "status": 429, "message": self.SAID}]
        check = _after(_page(actions=actions))[0]["checks"][0]
        assert (check["state"], check["text"]) == ("fail", CHECK_FAILED + self.SAID)

    def test_failed_answer_without_a_message_names_its_status(self):
        # No JSON body at all (a page of HTML), and a JSON body with nothing to say.
        for answer in ({"status": 502}, {"status": 502, "message": ""}):
            run = {"press": "run", "cell": 0, **answer}
            check = {"press": "check", "check": "check-1", **answer}
            ran, checked = _after(_page(actions=[run, check]))
            assert ran["cells"][0]["status"] == RUN_FAILED + "The server answered 502."
            assert checked["checks"][0]["text"] == CHECK_FAILED + "The server answered 502."


@needs_node
class TestBusyButtonsKeepTheKeyboard:
    """A pressed button must not disable or hide itself while it has the focus."""

    def test_run_keeps_the_focus_and_ignores_a_second_press(self):
        run = {"press": "run", "cell": 0, "hold": True}
        first, second, done, again = _after(_page(actions=[run, run, {"release": True}, run]))
        for running in (first, second):
            assert running["focus"] == "run 0"
            button = running["cells"][0]["run"]
            assert (button["disabled"], button["busy"]) == (False, "true"), "dimmed, not disabled"
            assert running["cells"][0]["state"] == "running"
            assert running["requests"] == ["/api/run"], "a press while running starts nothing"
        assert (done["focus"], done["cells"][0]["state"]) == ("run 0", "pass")
        assert done["cells"][0]["run"]["busy"] is None
        assert again["requests"] == ["/api/run", "/api/run"], "and it runs again once it is done"

    def test_stop_hands_the_focus_to_run(self):
        actions = [{"press": "run", "cell": 0, "hold": True}, {"press": "stop", "cell": 0}]
        running, stopped = _after(_page(actions=actions))
        assert running["cells"][0]["stop"]["hidden"] is False
        assert stopped["cells"][0]["state"] == "stopped"
        assert stopped["cells"][0]["stop"]["hidden"] is True
        assert stopped["focus"] == "run 0"
        assert stopped["focusMayScroll"] is False, "the hand-over must not scroll the page"

    def test_reset_hands_the_focus_to_the_code(self):
        actions = [{"edit": 0, "value": "print('changed')"}, {"press": "reset", "cell": 0}]
        edited, reset = _after(_page(actions=actions))
        assert edited["cells"][0]["reset"]["hidden"] is False
        assert reset["cells"][0]["code"] == PYTHON_CELL
        assert reset["cells"][0]["reset"]["hidden"] is True
        assert reset["focus"] == "code 0"
        assert reset["focusMayScroll"] is False, "the hand-over must not scroll the page"

    def test_check_keeps_the_focus_and_ignores_a_second_press(self):
        check = {"press": "check", "check": "check-1", "hold": True, "passed": True}
        first, second, done = _after(_page(actions=[check, check, {"release": True}]))
        for checking in (first, second):
            assert checking["focus"] == "check check-1"
            button = checking["checks"][0]["button"]
            assert (button["disabled"], button["busy"]) == (False, "true")
            assert checking["requests"] == ["/api/check"]
        assert done["focus"] == "check check-1"
        assert done["checks"][0]["button"]["busy"] is None

    def test_restart_keeps_the_focus_and_ignores_a_second_press(self):
        restart = {"press": "restart"}
        first, second, later, again = _after(
            _page(actions=[restart, restart, {"later": True}, restart])
        )
        for restarted in (first, second):
            assert restarted["focus"] == "restart"
            button = restarted["restart"]
            assert (button["text"], button["disabled"]) == ("Kernel restarted", False)
            assert button["busy"] == "true"
            assert restarted["requests"] == ["/api/kernel"]
        assert (later["restart"]["text"], later["restart"]["busy"]) == ("Restart kernel", None)
        assert later["focus"] == "restart"
        assert again["requests"] == ["/api/kernel", "/api/kernel"]

    def test_stylesheet_dims_a_busy_button_like_a_disabled_one(self):
        dimmed = re.search(r'\.btn:disabled, \.btn\[aria-disabled="true"\]\s*\{([^{}]*)\}', STYLES)
        assert dimmed and "opacity: 0.6" in dimmed.group(1)


@needs_node
class TestWhatScreenReadersAreTold:
    def test_restart_says_whether_it_worked(self):
        actions = [
            {"press": "restart"},
            {"later": True},
            {"press": "restart", "status": 500},
            {"later": True},
        ]
        pages = _after(_page(actions=actions))
        worked, cleared, failed, cleared_again = (page["announced"] for page in pages)
        assert worked == ["Kernel restarted"]
        assert cleared == ["Kernel restarted", ""], "so the same words are news next time"
        assert failed[-1] == "Restart failed"
        assert cleared_again[-1] == ""

    def test_copy_says_copied(self):
        pressed, later = _after(_page(actions=[{"press": "copy", "cell": 0}, {"later": True}]))
        assert pressed["announced"] == ["Copied"]
        assert later["announced"] == ["Copied", ""]

    def test_hint_button_says_whether_the_hint_is_open(self):
        hint = {"press": "hint", "check": "check-1"}
        opened, closed = (page["checks"][0]["hint"] for page in _after(_page(actions=[hint, hint])))
        assert opened == {"expanded": "true", "hidden": False}
        assert closed == {"expanded": "false", "hidden": True}


@needs_node
class TestCellHeights:
    """A cell is as tall as its text. A bash cell wraps, so its height follows its width."""

    def test_cells_are_sized_again_when_the_windows_width_changes(self):
        # At 800 wide the bash cell's command wraps onto three lines.
        narrower = {"resize": 800, "needs": [20, 60]}
        # A phone's toolbar sliding away changes the window's height and not its width.
        same_width = {"resize": 800, "needs": [20, 100]}
        report = _page(actions=[narrower, same_width, {"resize": 1280, "needs": [20, 20]}])
        assert [cell["height"] for cell in report["page"]["load"]["cells"]] == ["22px", "22px"]
        heights = [[cell["height"] for cell in page["cells"]] for page in _after(report)]
        assert heights[0] == ["22px", "62px"]
        assert heights[1] == ["22px", "62px"], "nothing to do when the width is the same"
        assert heights[2] == ["22px", "22px"]


class TestLessonPageMarkup(_SiteCase):
    def page(self) -> str:
        return self.fetch("/learn/sample").body.decode()

    def test_page_opens_with_a_link_that_skips_to_the_lesson(self):
        body = self.page()
        # The first thing in the page, so it is the first stop of the Tab key.
        skip = r'<body[^>]*>\s*<a class="skip" href="#lesson-title">Skip to lesson</a>'
        assert re.search(skip, body)
        # It moves the keyboard to the title, which Tab itself never stops on.
        assert body.count('id="lesson-title"') == 1
        assert '<h1 id="lesson-title" tabindex="-1">Sample Lesson</h1>' in body
        # Out of sight until the keyboard reaches it: moved off the screen, not removed.
        resting = re.search(r"\n\.skip\s*\{([^{}]*)\}", STYLES).group(1)
        assert "position: fixed" in resting and re.search(r"top:\s*-\d", resting)
        assert "display: none" not in resting and "visibility" not in resting
        assert _rule(STYLES, ".skip:focus", r"top:\s*8px")
        assert _rule(STYLES, ".skip:focus", r"outline:\s*2px solid var\(--accent-text\)")
        # Then it is drawn over the top bar, on a background of its own.
        bar = re.search(r"\n\.topbar\s*\{([^{}]*)\}", STYLES).group(1)
        layers = [int(re.search(r"z-index:\s*(\d+)", rule).group(1)) for rule in (resting, bar)]
        assert layers[0] > layers[1] and "background: var(--bg)" in resting
        # The title lands with the line above it in view, and shows no outline of its own.
        assert _rule(STYLES, "\n#lesson-title", r"scroll-margin-top:\s*2rem")
        assert _rule(STYLES, "#lesson-title:focus", r"outline:\s*none")

    def test_stylesheet_wraps_the_bash_cells_the_page_holds(self):
        cell = r'<div class="cell codeblock" data-kind="(\w+)">.*?<textarea class="([\w-]+)"'
        kind, area = re.search(cell, self.page(), re.S).groups()
        assert (kind, area) == ("bash", "cell-code")
        wrapped = f'.cell[data-kind="{kind}"] .{area}'
        assert _rule(STYLES, wrapped, r"white-space:\s*pre-wrap")
        assert _rule(STYLES, wrapped, r"overflow-wrap:\s*anywhere")
        # Python cells keep their lines as written: the rule for every cell does not wrap.
        assert _rule(STYLES, "\n.cell-code", r"white-space:\s*pre;")
        assert 'data-kind="python"' not in STYLES

    def test_page_says_how_to_leave_a_cell_with_the_keyboard(self):
        body = self.page()
        assert body.count('id="cell-keys"') == 1
        assert (
            '<p id="cell-keys" hidden>Shift+Enter runs the cell. Tab indents. '
            "Press Escape, then Tab, to leave the cell.</p>"
        ) in body
        # Whatever a control names as its description is on the page.
        ids = set(re.findall(r'\sid="([^"]+)"', body))
        described = re.findall(r'aria-describedby="([^"]+)"', body)
        assert all(name in ids for names in described for name in names.split())

    def test_page_has_one_status_region_the_script_speaks_through(self):
        body = self.page()
        assert body.count('id="announce"') == 1
        assert '<div id="announce" class="announce" role="status"></div>' in body
        assert 'document.getElementById("announce")' in SCRIPT
        # Out of sight but still read aloud: clipped, not removed from the page.
        hidden = re.search(r"\n\.announce\s*\{([^{}]*)\}", STYLES).group(1)
        assert "clip-path: inset(50%)" in hidden and "position: absolute" in hidden
        assert "display: none" not in hidden and "visibility" not in hidden
        assert 'aria-hidden="true"' not in body

    def test_hint_button_starts_closed(self):
        # The script flips this on each press; before the first press the page has to say it.
        closed = '<button type="button" class="btn btn-hint" aria-expanded="false">Hint</button>'
        assert closed in self.page()


def _tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"(--[\w-]+):\s*([^;]+);", block))


def _luminance(color: str) -> float:
    channels = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(text: str, behind: str) -> float:
    """The WCAG contrast ratio of two ``#rrggbb`` colors."""
    lighter, darker = sorted((_luminance(text), _luminance(behind)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


class TestThemeColors:
    LIGHT = _tokens(re.search(r"\n:root\s*\{([^{}]*)\}", STYLES).group(1))
    DARK = _tokens(re.search(r'\n:root\[data-theme="dark"\]\s*\{([^{}]*)\}', STYLES).group(1))
    DARK_BY_SYSTEM = _tokens(
        re.search(r'\n  :root:not\(\[data-theme="light"\]\)\s*\{([^{}]*)\}', STYLES).group(1)
    )

    def test_light_theme_text_is_dark_enough_to_read(self):
        light = self.LIGHT
        assert _rule(STYLES, "\na", r"color:\s*var\(--accent-text\)")
        assert _rule(STYLES, "details.solution summary", r"color:\s*var\(--accent-text\)")
        assert _rule(STYLES, ".steps a:hover", r"color:\s*var\(--accent-text\)")
        for behind in ("--bg", "--panel", "--code-bg"):
            assert _contrast(light["--accent-text"], light[behind]) >= 4.5, behind
        # The strip under a cell: its result, and the seconds and language beside it.
        for text in ("--pass", "--fail", "--code-dim"):
            assert _contrast(light[text], light["--code-head"]) >= 4.5, text

    def test_light_theme_cell_outline_stands_out_from_the_cell(self):
        assert self.LIGHT["--code-focus"] == "var(--accent-text)"
        assert _rule(STYLES, ".cell-code:focus", r"outline:\s*2px solid var\(--code-focus\)")
        assert _rule(STYLES, ".cell-code", r"caret-color:\s*var\(--code-focus\)")
        assert _contrast(self.LIGHT["--accent-text"], self.LIGHT["--code-surface"]) >= 3

    def test_dark_theme_keeps_its_colors(self):
        assert self.DARK == self.DARK_BY_SYSTEM, "the toggle and the system setting agree"
        assert self.DARK == {
            "--bg": "#111513",
            "--panel": "#181d1a",
            "--line": "#2a322d",
            "--fg": "#e4ebe5",
            "--fg-dim": "#9aa79e",
            "--accent": "#8fd400",
            "--accent-text": "#8fd400",
            "--code-bg": "#1d2420",
            "--pass": "#7bd67f",
            "--fail": "#ff8a80",
            "--code-surface": "#0f1512",
            "--code-head": "#1b231f",
            "--code-out": "#090d0b",
            "--code-fg": "#dfe7e1",
            "--code-dim": "#8b978f",
            "--code-line": "#2a342e",
            # The cell outline and caret stay the brand green they were.
            "--code-focus": "var(--accent-strong)",
        }
        assert self.LIGHT["--accent-strong"] == "#76b900"
        assert "--accent-strong" not in self.DARK


class TestLayoutRules:
    def test_command_for_the_terminal_wraps_like_a_bash_cell(self):
        # A `terminal` block is a <pre> inside <div class="cmd codeblock"> (web/lessons.py).
        assert _rule(STYLES, "\n.cmd pre", r"white-space:\s*pre-wrap")
        assert _rule(STYLES, "\n.cmd pre", r"overflow-wrap:\s*anywhere")

    def test_top_bar_wraps_in_a_narrow_window_and_nowhere_else(self):
        narrow = re.search(r"@media \(max-width: 700px\)\s*\{\n(.*?)\n\}", STYLES, re.S).group(1)
        assert _rule(narrow, ".topbar", r"flex-wrap:\s*wrap")
        assert _rule(narrow, ".topbar", r"height:\s*auto")
        assert _rule(narrow, ".steps", r"flex-wrap:\s*wrap")
        assert "display: none" not in narrow, "every control stays in the bar"
        # A wrapped bar is taller, so what Tab moves to is kept further below it.
        assert _rule(narrow, "html", r"scroll-padding-top:\s*128px")
        assert _rule(narrow, ".topbar :is(a, button)", r"scroll-margin:\s*-128px 0 128px")
        assert "flex-wrap" not in STYLES.replace(narrow, "").split("/* ---- two panes")[0]

    def test_lesson_without_a_shell_scrolls_the_window(self):
        assert _rule(STYLES, "body.no-shell", r"height:\s*auto")
        assert _rule(STYLES, ".no-shell .split", r"height:\s*auto")
        assert _rule(STYLES, ".no-shell .lesson", r"overflow:\s*visible")
        # The window then scrolls under the pinned bar: what Tab moves to stays clear of
        # it, and the bar's own controls do not move the page.
        clear = r"calc\(var\(--topbar\) \+ 16px\)"
        assert _rule(STYLES, "\nhtml", r"scroll-padding-top:\s*" + clear)
        assert _rule(STYLES, ".topbar :is(a, button)", r"scroll-margin:\s*calc\(-1 \* \(var")

    def test_a_rule_straight_before_a_heading_is_not_drawn_twice(self):
        assert _rule(STYLES, "\nhr", r"border-top:\s*1px solid var\(--line\)")
        assert _rule(STYLES, "\nhr:has(+ h2)", r"display:\s*none")

    def test_table_keeps_to_the_text_column(self):
        # A table box cannot scroll sideways, so the table is laid out as a block, which can.
        assert _rule(STYLES, ".lesson table", r"display:\s*block")
        assert _rule(STYLES, ".lesson table", r"overflow-x:\s*auto")
        assert _rule(STYLES, ".lesson table", r"max-width:\s*100%")
        # Only one max-width applies at a time, so each layout gives a table both limits at
        # once: the room there is (100%) and the text column at its widest.
        assert _rule(STYLES, "\n.lesson > table", r"max-width:\s*min\(100%, 46rem\)")
        assert _rule(STYLES, ".no-shell .lesson > table", r"max-width:\s*min\(100%, 54rem\)")
        # Long inline code may break, so it does not widen the page either.
        assert _rule(STYLES, ".lesson :not(pre) > code", r"overflow-wrap:\s*break-word")
        left = r"margin-left:\s*max\(0px, calc\(\(100% - 54rem\) / 2\)\)"
        assert _rule(STYLES, ".no-shell .lesson > table", left)

    def test_a_lessons_duration_is_never_split_over_two_lines(self):
        assert _rule(STYLES, ".course-lessons .minutes", r"white-space:\s*nowrap")

    def test_an_image_link_shows_a_zoom_cursor_and_its_focus_ring_around_the_image(self):
        assert _rule(STYLES, "\n.image-link", r"cursor:\s*zoom-in")
        # The link's own box can be a strip under the image, so the ring is the image's.
        ring = r"outline:\s*2px solid var\(--accent-text\)"
        assert _rule(STYLES, ".image-link:focus-visible img", ring)
        assert _rule(STYLES, "\n.image-link:focus-visible", r"outline:\s*none")

    def test_agent_map_is_as_wide_as_its_cut_down_box(self):
        # web/lessons.py cut the picture's box to the drawing (496 units wide); at the
        # old 620px the drawing would be shown a quarter larger than before.
        assert _rule(STYLES, ".agent-map svg", r"max-width:\s*480px")


THEME_PROBE = r"""
const fs = require("fs");
const vm = require("vm");
const [themePath, scenarioText] = process.argv.slice(1);
const scenario = JSON.parse(scenarioText);
let system = scenario.system;
let ready = null;
const changed = [];
const clicked = [];
const kept = new Map(scenario.saved ? [["claw-training:theme", scenario.saved]] : []);
const button = { textContent: "", addEventListener: (type, listener) => clicked.push(listener) };
const media = {
  get matches() { return system === "dark"; },
  addEventListener: (type, listener) => { if (type === "change") changed.push(listener); },
};
const root = { dataset: {} };
const page = {
  document: {
    documentElement: root,
    addEventListener: (type, listener) => { ready = listener; },
    getElementById: () => button,
  },
  matchMedia: () => media,
  localStorage: {
    getItem: (key) => (kept.has(key) ? kept.get(key) : null),
    setItem: (key, value) => kept.set(key, value),
  },
};
page.window = page;
vm.runInContext(fs.readFileSync(themePath, "utf8"), vm.createContext(page));
ready();
const labels = [button.textContent];
for (const action of scenario.actions) {
  if (action.system) {
    system = action.system;
    for (const listener of changed) listener({ matches: system === "dark" });
  } else {
    for (const listener of clicked) listener({});
  }
  labels.push(button.textContent);
}
process.stdout.write(JSON.stringify({ labels, theme: root.dataset.theme || null }));
"""


def _theme(system: str, saved: str | None, *actions: dict) -> dict:
    """Run theme.js in a page whose system setting is ``system``; report the button's labels."""
    scenario = json.dumps({"system": system, "saved": saved, "actions": list(actions)})
    done = subprocess.run(
        [NODE, "-e", THEME_PROBE, str(STATIC / "theme.js"), scenario],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
class TestThemeButton:
    DARK, LIGHT = "🌙 Dark mode", "☀️ Light mode"

    def test_label_follows_the_system_when_it_switches_while_the_page_is_open(self):
        report = _theme("light", None, {"system": "dark"}, {"system": "light"})
        assert report["labels"] == [self.DARK, self.LIGHT, self.DARK]
        assert report["theme"] is None, "the page still follows the system"

    def test_label_keeps_to_a_saved_choice_when_the_system_switches(self):
        report = _theme("light", "light", {"system": "dark"})
        assert report["labels"] == [self.DARK, self.DARK]

    def test_pressing_the_button_switches_to_what_the_label_named(self):
        report = _theme("light", None, {"system": "dark"}, {"click": True})
        assert report["labels"] == [self.DARK, self.LIGHT, self.DARK]
        assert report["theme"] == "light"


class TestTerminalDrawer:
    """The terminal is a bar at the bottom of the page that the reader may open."""

    def test_drawer_is_pinned_to_the_bottom_and_the_page_ends_above_it(self):
        assert _rule(STYLES, ".terminal-drawer", r"position:\s*fixed")
        assert _rule(STYLES, ".terminal-drawer", r"bottom:\s*0")
        assert _rule(STYLES, "body.has-terminal", r"padding-bottom:\s*var\(--terminal-bar\)")
        both = r"padding-bottom:\s*calc\(var\(--terminal-bar\) \+ var\(--terminal-height\)\)"
        assert _rule(STYLES, "body.has-terminal.terminal-open", both)
        # Whatever Tab moves to is kept clear of the bar, as it is of the top bar.
        assert _rule(STYLES, "html:has(body.has-terminal)", r"scroll-padding-bottom")
        # And of the open drawer, however tall the reader made it.
        clear = r"calc\(var\(--terminal-bar\) \+ var\(--terminal-height\) \+ 16px\)"
        opened = "html:has(body.terminal-open)"
        assert _rule(STYLES, opened, r"scroll-padding-bottom:\s*" + clear)

    def test_hidden_panel_takes_no_room(self):
        # The panel is a flex box when open, so `hidden` needs its own rule to win.
        assert _rule(STYLES, ".terminal-panel[hidden]", r"display:\s*none")

    def test_open_drawers_top_edge_is_a_handle_for_its_height(self):
        assert _rule(STYLES, ".terminal-resize", r"display:\s*none"), "no handle on a closed bar"
        shown = ".terminal-open .terminal-resize"
        assert _rule(STYLES, shown, r"display:\s*block")
        assert _rule(STYLES, shown, r"cursor:\s*ns-resize")
        # A finger that drags the edge moves the edge, not the page under it.
        assert _rule(STYLES, shown, r"touch-action:\s*none")
        # With the keyboard on it, the whole edge is drawn in the accent color.
        focus = ".terminal-resize:focus-visible::before"
        assert _rule(STYLES, focus, r"width:\s*100%")
        assert _rule(STYLES, focus, r"background:\s*var\(--accent-strong\)")
        # The panel and the page's space under the lesson follow the one height.
        assert _rule(STYLES, ".terminal-panel", r"height:\s*var\(--terminal-height\)")
        # It lies across the edge and takes no room of its own in the drawer.
        assert _rule(STYLES, shown, r"position:\s*absolute")
        # A finger gets more of the edge to hold than a pointer does.
        coarse = re.search(r"@media \(pointer: coarse\)\s*\{\n(.*?)\n\}", STYLES, re.S).group(1)
        assert _rule(coarse, shown, r"height:\s*\d+px")
        # While it is dragged, app.js marks the body, and nothing on the page is selected.
        assert _rule(STYLES, "body.terminal-resizing", r"user-select:\s*none")

    def test_space_around_the_terminal_is_the_panels(self):
        # xterm fits its rows to the whole box of #terminal, so padding on that box would
        # push the last row off the bottom of the window.
        assert _rule(STYLES, ".terminal-panel", r"padding:\s*\d")
        boxes = re.findall(r"#terminal\s*\{([^{}]*)\}", STYLES)
        assert boxes and not any("padding" in box for box in boxes)

    def test_drawer_is_left_off_a_printed_page(self):
        printed = re.search(r"@media print\s*\{\n(.*?)\n\}", STYLES, re.S).group(1)
        assert _rule(printed, ".terminal-drawer", r"display:\s*none")
        # Closed or open, the page keeps no room for it either.
        both = "body.has-terminal, body.has-terminal.terminal-open"
        assert _rule(printed, both, r"padding-bottom:\s*0")

    def test_terminal_buttons_focus_ring_shows_on_the_closed_bar_and_on_the_open_one(self):
        # Closed, the bar is the page's light panel in the light theme, so the ring is the
        # darker green of a cell's outline. Open, it is on the terminal's dark surface.
        closed = r"outline:\s*2px solid var\(--code-focus\)"
        assert _rule(STYLES, "\n.terminal-toggle:focus-visible", closed)
        bright = r"outline-color:\s*var\(--accent-strong\)"
        assert _rule(STYLES, ".terminal-open .terminal-toggle:focus-visible", bright)

    def test_bar_stays_one_line_however_long_the_status(self):
        one_line = ("min-width: 0", "overflow: hidden", "text-overflow: ellipsis")
        for declaration in (*one_line, "white-space: nowrap"):
            assert _rule(STYLES, "\n.shell-status", re.escape(declaration)), declaration
        assert _rule(STYLES, ".terminal-bar .btn", r"flex:\s*none")
        assert _rule(STYLES, ".terminal-bar .btn", r"white-space:\s*nowrap")

    def test_closed_bar_wears_the_page_colors_and_the_open_one_the_terminal_colors(self):
        assert _rule(STYLES, ".terminal-drawer", r"background:\s*var\(--panel\)")
        assert _rule(STYLES, ".terminal-open .terminal-drawer", r"background:\s*var\(--shell-bg\)")

    def test_no_pane_beside_the_lesson_is_left_in_the_stylesheet(self):
        assert not re.search(r"(?m)^\.shell\s*\{", STYLES)
        assert ".shell-bar" not in STYLES and ".shell-title" not in STYLES

    def test_script_starts_nothing_until_the_drawer_is_opened(self):
        block = SCRIPT.split("// ---- terminal drawer")[1].split("// ---- cells")[0]
        # xterm is added to the page by the script, from the addresses the page names.
        assert 'document.createElement("script")' in block
        assert "drawer.dataset.xtermJs" in block and "drawer.dataset.xtermFit" in block
        # A shell is started in one place only, and nothing at load reaches it unless the
        # reader left the drawer open on an earlier page.
        assert block.count("new WebSocket(") == 1
        at_load = "    if (remembered()) setOpen(true, { focus: false, save: false });"
        assert block.rstrip().splitlines()[-2:] == [at_load, "  }"]
        assert 'const OPEN_KEY = "claw-training:terminal";' in block

    def test_keyboard_can_leave_the_terminal(self):
        block = SCRIPT.split("// ---- terminal drawer")[1].split("// ---- cells")[0]
        assert 'event.key === "Escape" && event.shiftKey' in block
        assert "toggle.focus();" in block


PRESS, NEW_SHELL = {"press": "terminal"}, {"press": "new-shell"}
ACCEPT, DROP = {"socket": "open"}, {"socket": "close"}
XTERM_FILES = ["xterm.css", "xterm.js", "addon-fit.js"]
SIZE = ["set_size", 30, 100]


def _drawer(*actions: dict, **scenario) -> list[dict]:
    """Run app.js on a lesson page that has the terminal drawer.

    Returns the page at load and after each action; ``["terminal"]`` is the drawer.
    """
    scenario.setdefault("drawer", {})
    report = _page(actions=list(actions), **scenario)
    return [report["page"]["load"], *_after(report)]


def _sockets(page: dict, field: str) -> list:
    return [socket[field] for socket in page["terminal"]["sockets"]]


@needs_node
class TestTerminalDrawerScript:
    """What app.js does with the drawer: the real script, run against a stand-in page."""

    def test_starts_closed_and_loads_nothing(self):
        # At load, and again once anything the page started has had time to happen.
        for page in _drawer({"later": True}):
            drawer = page["terminal"]
            assert not drawer["open"] and drawer["expanded"] == "false"
            assert drawer["fetched"] == [], "nothing is asked of the CDN"
            assert drawer["sockets"] == [] and drawer["terminals"] == 0, "and no shell is started"
            assert (drawer["status"], drawer["newShell"]) == (None, False), "only the bar shows"
            assert not drawer["roomMade"] and drawer["saved"] is None
            assert page["focus"] == "body"

    def test_click_opens_it_loads_xterm_and_connects(self):
        typing = {"type": "ls\r"}
        _, opened, connected, printed, typed = _drawer(PRESS, ACCEPT, {"output": "$ "}, typing)
        drawer = opened["terminal"]
        assert (drawer["open"], drawer["expanded"], drawer["roomMade"]) == (True, "true", True)
        assert drawer["fetched"] == XTERM_FILES and drawer["terminals"] == 1
        address = "ws://127.0.0.1:3000/ws/term"
        assert drawer["sockets"] == [{"address": address, "state": "connecting", "sent": []}]
        assert (drawer["status"], drawer["newShell"]) == ("connecting", True)
        assert opened["focus"] == "terminal", "the reader opened it, so it takes the keyboard"
        assert connected["terminal"]["status"] == "connected"
        assert _sockets(connected, "sent") == [[SIZE]]
        assert printed["terminal"]["screen"] == "$ "
        assert _sockets(typed, "sent") == [[SIZE, ["stdin", "ls\r"]]]

    def test_page_behind_https_connects_with_wss(self):
        _, opened = _drawer(PRESS, address="https")
        assert _sockets(opened, "address") == ["wss://lab.test/ws/term"]

    def test_closing_keeps_the_shell_and_reopening_starts_nothing_new(self):
        still = {"output": "still here"}
        *_, closed, printed, reopened = _drawer(PRESS, ACCEPT, PRESS, still, PRESS)
        drawer = closed["terminal"]
        assert (drawer["open"], drawer["expanded"], drawer["roomMade"]) == (False, "false", False)
        assert (drawer["status"], drawer["newShell"]) == (None, False), "only the bar is left"
        assert _sockets(closed, "state") == ["open"], "the shell runs on behind the closed drawer"
        assert printed["terminal"]["screen"] == "still here"
        drawer = reopened["terminal"]
        assert (drawer["open"], drawer["expanded"], drawer["status"]) == (True, "true", "connected")
        assert drawer["fetched"] == XTERM_FILES, "xterm is not fetched twice"
        assert drawer["terminals"] == 1 and _sockets(reopened, "state") == ["open"], "same shell"
        assert reopened["focus"] == "terminal"

    def test_open_or_closed_is_remembered(self):
        _, opened, closed = _drawer(PRESS, PRESS)
        assert opened["terminal"]["saved"] == "open"
        assert closed["terminal"]["saved"] == "closed"

    def test_drawer_left_open_reopens_on_the_next_page_without_taking_the_keyboard(self):
        saved = _drawer(PRESS)[-1]["terminal"]["saved"]
        loaded, settled = _drawer({"later": True}, drawer={"saved": saved})
        assert (loaded["terminal"]["open"], loaded["terminal"]["expanded"]) == (True, "true")
        drawer = settled["terminal"]
        assert drawer["fetched"] == XTERM_FILES and drawer["terminals"] == 1
        assert _sockets(settled, "state") == ["connecting"]
        assert settled["focus"] == "body", "the reader is reading the new page, not typing"
        assert drawer["saved"] == "open"

    def test_drawer_left_closed_stays_closed_on_the_next_page(self):
        saved = _drawer(PRESS, PRESS)[-1]["terminal"]["saved"]
        for page in _drawer({"later": True}, drawer={"saved": saved}):
            drawer = page["terminal"]
            assert (drawer["open"], drawer["fetched"], drawer["sockets"]) == (False, [], [])

    def test_run_in_shell_opens_the_drawer_and_waits_for_the_socket(self):
        run = {"press": "shell", "block": 0}
        _, pressed, connected, again = _drawer(run, ACCEPT, run, commands=["echo one\necho two\n"])
        assert pressed["terminal"]["open"] and pressed["terminal"]["fetched"] == XTERM_FILES
        assert _sockets(pressed, "sent") == [[]], "the socket is not open yet"
        typed = ["stdin", "echo one\recho two\r"]
        assert _sockets(connected, "sent") == [[SIZE, typed]]
        # With the shell connected, the next press goes straight in, on the same socket.
        assert _sockets(again, "sent") == [[SIZE, typed, typed]]

    def test_second_click_of_a_double_click_types_nothing_more(self):
        # Typed twice, the second copy would answer whatever the command asks first.
        run = {"press": "shell", "block": 0}
        *_, connected = _drawer(run, {**run, "detail": 2}, ACCEPT, commands=["echo one\n"])
        assert _sockets(connected, "sent") == [[SIZE, ["stdin", "echo one\r"]]]

    def test_second_press_while_the_first_waits_for_a_shell_types_nothing_more(self):
        # The terminal takes a moment to load the first time, and a learner presses again.
        run = {"press": "shell", "block": 0}
        *_, loaded = _drawer(run, run, ACCEPT, commands=["echo one\n"])
        assert _sockets(loaded, "sent")[-1] == [SIZE, ["stdin", "echo one\r"]]
        *_, connecting = _drawer(PRESS, run, run, ACCEPT, commands=["echo one\n"])
        assert _sockets(connecting, "sent")[-1] == [SIZE, ["stdin", "echo one\r"]]
        # With a shell open, a second press is the learner running the command again.
        *_, again = _drawer(run, ACCEPT, run, commands=["echo one\n"])
        assert _sockets(again, "sent") == [
            [SIZE, ["stdin", "echo one\r"]] + [["stdin", "echo one\r"]]
        ]

    def test_browser_asks_before_leaving_while_a_lessons_command_may_still_run(self):
        """Leaving ends the shell. From Run in shell until a check passes, the browser asks."""
        run, leave = {"press": "shell", "block": 0}, {"leave": True}
        passes = {"check": "check-1", "passed": True}
        pages = _drawer(leave, PRESS, ACCEPT, leave, run, leave, passes, leave, commands=["x\n"])
        asked = [page["terminal"]["asked"] for page in pages]
        # Not before the command is typed, even with a shell open. Once after. Not again
        # when the lesson's check has passed.
        assert asked == [0, 0, 0, 0, 0, 0, 1, 1, 1]

        # A check that fails leaves the question on, and a shell that is gone has nothing to lose.
        fails = {"check": "check-1", "passed": False}
        *_, still_on, _, gone = _drawer(run, ACCEPT, fails, leave, DROP, leave, commands=["x\n"])
        assert (still_on["terminal"]["asked"], gone["terminal"]["asked"]) == (1, 1)
        # Typed, and the socket never opened: no shell ran the command.
        *_, unopened = _drawer(run, leave, commands=["x\n"])
        assert unopened["terminal"]["asked"] == 0

        # A new shell has nothing of the lesson's in it: New shell, or Back to a kept page.
        *_, replaced = _drawer(run, ACCEPT, NEW_SHELL, ACCEPT, leave, commands=["x\n"])
        assert replaced["terminal"]["asked"] == 0
        back = ({"pagehide": True}, {"pageshow": "[]"}, ACCEPT, leave)
        *_, shown = _drawer(run, ACCEPT, *back, commands=["x\n"])
        assert shown["terminal"]["asked"] == 0
        # A command typed into the new shell brings the question back, and so does one
        # that had to wait for a shell to start.
        *_, again = _drawer(run, ACCEPT, NEW_SHELL, ACCEPT, run, leave, commands=["x\n"])
        assert again["terminal"]["asked"] == 1
        *_, waited = _drawer(PRESS, ACCEPT, DROP, run, ACCEPT, leave, commands=["x\n"])
        assert waited["terminal"]["asked"] == 1

    def test_browser_that_refuses_storage_still_gets_a_working_drawer(self):
        for storage in ("refused", "blocked"):
            loaded, opened, connected, closed = _drawer(PRESS, ACCEPT, PRESS, storage=storage)
            assert loaded["terminal"]["open"] is False
            heights = [cell["height"] for cell in loaded["cells"]]
            assert heights == ["22px", "22px"], "the rest of the page's script still ran"
            assert opened["terminal"]["open"] and opened["terminal"]["terminals"] == 1
            assert connected["terminal"]["status"] == "connected"
            assert closed["terminal"]["open"] is False and _sockets(closed, "state") == ["open"]

    def test_shift_escape_leaves_the_terminal_and_escape_alone_goes_to_the_shell(self):
        *_, escape, left = _drawer(PRESS, ACCEPT, {"keys": "Escape"}, {"keys": "Shift+Escape"})
        assert escape["focus"] == "terminal"
        assert _sockets(escape, "sent") == [[SIZE, ["stdin", "\x1b"]]]
        assert left["focus"] == "terminal button"
        assert _sockets(left, "sent") == [[SIZE, ["stdin", "\x1b"]]], "and nothing was typed"
        # The browser does not act on Shift+Escape as well: on Windows and Linux it would
        # open its task manager.
        assert left["terminal"]["keysKept"] == ["Shift+Escape"]
        # The page says how to leave, on the terminal's own text box.
        assert left["terminal"]["keysHint"] == "terminal-keys"

    def test_new_shell_replaces_the_shell_and_clears_the_screen(self):
        *_, printed, fresh = _drawer(PRESS, ACCEPT, {"output": "old"}, NEW_SHELL)
        assert printed["terminal"]["screen"] == "old"
        drawer = fresh["terminal"]
        assert _sockets(fresh, "state") == ["closed", "connecting"]
        assert (drawer["screen"], drawer["status"], drawer["terminals"]) == ("", "connecting", 1)
        assert fresh["focus"] == "terminal"

    def test_dropped_connection_says_so_and_new_shell_recovers(self):
        *_, dropped, fresh, connected = _drawer(PRESS, ACCEPT, DROP, NEW_SHELL, ACCEPT)
        assert dropped["terminal"]["status"] == "disconnected"
        assert _sockets(fresh, "state") == ["closed", "connecting"]
        assert connected["terminal"]["status"] == "connected"
        assert _sockets(connected, "sent") == [[SIZE], [SIZE]]

    def test_failed_load_says_so_and_new_shell_tries_again(self):
        blocked = {"cdn": "blocked"}
        _, failed, _, retried = _drawer(PRESS, {"cdn": "ok"}, NEW_SHELL, drawer=blocked)
        drawer = failed["terminal"]
        assert drawer["open"] and drawer["status"] == "could not load the terminal"
        assert (drawer["terminals"], drawer["sockets"], drawer["newShell"]) == (0, [], True)
        drawer = retried["terminal"]
        assert drawer["fetched"] == ["xterm.css", "xterm.js", *XTERM_FILES], "the stylesheet too"
        assert (drawer["terminals"], drawer["status"]) == (1, "connecting")
        assert _sockets(retried, "state") == ["connecting"] and retried["focus"] == "terminal"

    def test_run_in_shell_starts_a_new_shell_when_the_old_one_dropped_behind_a_closed_drawer(self):
        run = {"press": "shell", "block": 0}
        actions = [PRESS, ACCEPT, PRESS, DROP, run, ACCEPT]
        *_, pressed, connected = _drawer(*actions, commands=["echo one"])
        assert pressed["terminal"]["open"]
        assert _sockets(pressed, "state") == ["closed", "connecting"], "not left disconnected"
        assert _sockets(connected, "sent")[1] == [SIZE, ["stdin", "echo one\r"]]

    def test_each_cdn_file_must_match_the_hash_the_page_names(self):
        _, opened = _drawer(PRESS)
        hashes = ["sha384-css", "sha384-js", "sha384-fit"]
        assert opened["terminal"]["pinned"] == [[each, "anonymous"] for each in hashes]

    def test_shell_ends_when_the_page_is_left_and_back_starts_a_new_one(self):
        # A browser can keep a page it has left, for the Back button, with its socket open.
        leave, back = {"pagehide": True}, {"pageshow": "[]"}
        *_, left, shown, connected = _drawer(PRESS, ACCEPT, {"output": "old"}, leave, back, ACCEPT)
        assert _sockets(left, "state") == ["closed"], "no shell runs on for a page nobody sees"
        assert _sockets(shown, "state") == ["closed", "connecting"]
        assert (shown["terminal"]["terminals"], shown["terminal"]["screen"]) == (1, "")
        assert connected["terminal"]["status"] == "connected"

    def test_leaving_and_coming_back_starts_nothing_where_the_drawer_was_never_opened(self):
        *_, shown = _drawer({"pagehide": True}, {"pageshow": "[]"})
        assert shown["terminal"]["sockets"] == [] and shown["terminal"]["terminals"] == 0

    def test_ordinary_load_of_a_page_with_the_drawer_left_open_starts_one_shell(self):
        # Every load ends with a pageshow; only a page the browser had kept needs a new shell.
        first_showing = {"pageshow": "[]", "persisted": False}
        *_, shown = _drawer({"later": True}, first_showing, drawer={"saved": "open"})
        assert _sockets(shown, "state") == ["connecting"]
        assert shown["terminal"]["terminals"] == 1


UP = {"handle": "ArrowUp"}
RESET = {"handle": "double-click"}
USUAL = 320  # the stylesheet's height: 40% of the stand-in window's 800 pixels


def _height(page: dict, *fields: str):
    """What the page holds about the terminal's height: one field, or several as a tuple."""
    height = page["terminal"]["height"]
    return height[fields[0]] if len(fields) == 1 else tuple(height[field] for field in fields)


@needs_node
class TestTerminalHeight:
    """The open drawer's top edge is a handle: dragging it, or the arrow keys, set the height."""

    def test_height_is_the_stylesheets_until_the_reader_changes_it(self):
        loaded, opened = _drawer(PRESS)
        assert _height(loaded, "asked", "panel", "saved", "told") == (None, None, None, None)
        assert _height(opened, "asked", "panel", "saved") == (None, USUAL, None)
        told = {"min": "120", "max": "680", "now": "320", "text": "320 pixels"}
        assert _height(opened, "told") == told, "a screen reader hears where the edge is"
        # The stand-in page gives the panel the height this declaration gives it in a browser.
        assert "--terminal-height: clamp(200px, 40vh, 480px);" in STYLES

    def test_dragging_the_edge_up_makes_the_terminal_taller(self):
        *_, dragged = _drawer(PRESS, {"drag": [400, 350, 250]})
        assert _height(dragged, "asked", "panel", "saved") == ("470px", 470, "470")
        assert _height(dragged, "told")["now"] == "470"
        assert _height(dragged, "dragging", "captured") == (False, False)

    def test_dragging_the_edge_down_makes_it_shorter(self):
        *_, dragged = _drawer(PRESS, {"drag": [400, 500]})
        assert _height(dragged, "asked", "saved") == ("220px", "220")

    def test_edge_follows_the_pointer_and_nothing_is_kept_until_it_is_let_go(self):
        *_, held = _drawer(PRESS, {"drag": [400, 300], "ends": None})
        assert _height(held, "asked", "saved") == ("420px", None)
        # The edge holds on to the pointer, so the drag goes on over the terminal itself.
        assert _height(held, "dragging", "captured") == (True, True)
        # The press starts nothing else: no text is selected, and the keyboard stays put.
        assert _height(held, "pressesKept") == [0]

    def test_edge_stays_where_it_was_let_go(self):
        # The pointer is still on the edge when the button comes up, and moves on from there.
        *_, moved = _drawer(PRESS, {"drag": [400, 300]}, {"hover": 350})
        assert _height(moved, "asked", "saved", "dragging") == ("420px", "420", False)

    def test_kept_height_is_a_whole_number_of_pixels(self):
        # A pointer can be between two pixels, and the next page takes only a whole number.
        *_, dragged = _drawer(PRESS, {"drag": [400.25, 300]})
        assert _height(dragged, "asked", "saved") == ("420px", "420")

    def test_shell_is_told_its_new_size_when_the_height_changes(self):
        *_, taller, shorter, usual = _drawer(PRESS, ACCEPT, UP, {"drag": [400, 500]}, RESET)
        # The stand-in terminal has a row for every 10 pixels of the panel: 30 as it opens.
        sizes = [SIZE, ["set_size", 32, 100], ["set_size", 22, 100], SIZE]
        assert _sockets(taller, "sent") == [sizes[:2]]
        assert _sockets(shorter, "sent") == [sizes[:3]]
        assert _sockets(usual, "sent") == [sizes], "xterm's rows follow the panel"

    def test_drag_that_the_browser_ends_keeps_the_height_it_reached(self):
        for ends in ("pointercancel", "lostpointercapture"):
            *_, ended = _drawer(PRESS, {"drag": [400, 300], "ends": ends})
            assert _height(ended, "asked", "saved", "dragging") == ("420px", "420", False), ends

    def test_drag_stops_at_the_shortest_and_the_tallest(self):
        *_, tallest, shortest = _drawer(PRESS, {"drag": [400, -5000]}, {"drag": [400, 5000]})
        assert _height(tallest, "asked", "saved") == ("680px", "680"), "the page's top stays"
        assert _height(shortest, "asked", "saved") == ("120px", "120")

    def test_press_without_a_move_changes_nothing(self):
        *_, pressed = _drawer(PRESS, {"drag": [400]})
        assert _height(pressed, "asked", "saved", "dragging") == (None, None, False)
        # A height chosen earlier is not forgotten by it either.
        *_, pressed = _drawer(PRESS, UP, {"drag": [400]})
        assert _height(pressed, "asked", "saved") == ("344px", "344")

    def test_second_press_during_a_drag_keeps_what_the_first_one_reached(self):
        held = {"drag": [400, 300], "ends": None}
        *_, pressed = _drawer(PRESS, held, {"drag": [300]})
        assert _height(pressed, "asked", "saved", "dragging") == ("420px", "420", False)

    def test_only_the_main_button_drags(self):
        *_, dragged = _drawer(PRESS, {"drag": [400, 200], "button": 2})
        assert _height(dragged, "asked", "saved", "dragging") == (None, None, False)

    def test_press_with_control_held_is_left_to_the_browsers_menu(self):
        # On a Mac that press opens the menu, and the page never hears it let go.
        *_, pressed = _drawer(PRESS, {"drag": [400, 200], "ctrl": True, "ends": None})
        assert _height(pressed, "asked", "saved", "dragging") == (None, None, False)

    def test_arrow_keys_move_the_edge_a_step_and_page_keys_five(self):
        keys = ["ArrowUp", "ArrowDown", "ArrowDown", "PageUp", "PageDown", "End", "Home"]
        _, _, *pages = _drawer(PRESS, *({"handle": key} for key in keys))
        heights = [_height(page, "asked") for page in pages]
        assert heights == ["344px", "320px", "296px", "416px", "296px", "680px", "120px"]
        assert [_height(page, "saved") for page in pages] == [each[:-2] for each in heights]
        # A step past the tallest or the shortest goes nowhere, and nothing else is kept.
        past = ["End", "ArrowUp", "Home", "ArrowDown"]
        *_, over, _, under = _drawer(PRESS, *({"handle": key} for key in past))
        assert _height(over, "asked", "saved") == ("680px", "680")
        assert _height(under, "asked", "saved") == ("120px", "120")
        told = {"min": "120", "max": "680", "now": "120", "text": "120 pixels"}
        assert _height(pages[-1], "told") == told
        assert _height(pages[-1], "keysKept") == keys, "none of them also scrolls the page"

    def test_other_keys_are_left_to_the_browser(self):
        *_, pressed = _drawer(PRESS, {"handle": "Tab"}, {"handle": "Enter"}, {"handle": "a"})
        assert _height(pressed, "asked", "saved", "keysKept") == (None, None, [])

    def test_double_click_gives_back_the_usual_height(self):
        *_, taller, usual = _drawer(PRESS, UP, RESET)
        assert _height(taller, "saved") == "344"
        assert _height(usual, "asked", "panel", "saved") == (None, USUAL, None)
        assert _height(usual, "told")["now"] == "320"

    def test_height_is_kept_for_the_next_page(self):
        saved = _height(_drawer(PRESS, UP, UP)[-1], "saved")
        assert saved == "368"
        left_open = {"saved": "open", "height": saved}
        loaded, settled = _drawer({"later": True}, drawer=left_open)
        assert _height(loaded, "asked", "panel") == ("368px", 368), "from the first drawing on"
        assert _height(settled, "told")["now"] == "368"
        # A drawer left closed keeps it too, for when it is opened.
        loaded, opened = _drawer(PRESS, drawer={"height": saved})
        assert _height(loaded, "asked", "panel") == ("368px", None)
        assert _height(opened, "panel") == 368

    def test_page_shown_again_by_back_takes_the_height_kept_since_it_was_left(self):
        left_open = {"saved": "open", "height": "300"}
        back = {"pageshow": "[]", "height": "500"}
        *_, left, shown = _drawer({"pagehide": True}, back, drawer=left_open)
        assert _height(left, "asked") == "300px"
        assert _height(shown, "asked", "panel", "saved") == ("500px", 500, "500")

    def test_kept_height_that_is_not_a_whole_number_of_pixels_is_ignored(self):
        for kept in ("", "tall", "-300", "3e2", "300px", "300.5", " 300"):
            loaded, opened = _drawer(PRESS, drawer={"height": kept})
            assert _height(loaded, "asked") is None, kept
            assert _height(opened, "panel") == USUAL, kept

    def test_kept_height_is_brought_within_what_the_window_allows(self):
        assert _height(_drawer(drawer={"height": "5000"})[0], "asked") == "680px"
        assert _height(_drawer(drawer={"height": "10"})[0], "asked") == "120px"

    def test_short_window_shortens_the_terminal_and_a_tall_one_gives_the_height_back(self):
        left_open = {"saved": "open", "height": "600"}
        *_, short, tall = _drawer({"tall": 500}, {"tall": 800}, drawer=left_open)
        assert _height(short, "asked", "saved") == ("380px", "600")
        told = {"min": "120", "max": "380", "now": "380", "text": "380 pixels"}
        assert _height(short, "told") == told
        assert _height(tall, "asked", "saved") == ("600px", "600")

    def test_window_too_short_for_the_page_still_gets_the_shortest_terminal(self):
        *_, tiny = _drawer({"tall": 150}, drawer={"saved": "open", "height": "600"})
        assert _height(tiny, "asked") == "120px"

    def test_windows_height_is_the_stylesheets_business_until_the_reader_chooses(self):
        *_, short = _drawer(PRESS, {"tall": 500})
        assert _height(short, "asked", "saved") == (None, None)
        assert _height(short, "panel") == 200, "the stylesheet's own 40% of the window"
        assert _height(short, "told")["now"] == "200"
        # Where the stylesheet's shortest is past what the window allows, the tallest a
        # screen reader hears of is where the edge is, never a height below it.
        *_, tiny = _drawer(PRESS, {"tall": 300})
        told = {"min": "120", "max": "200", "now": "200", "text": "200 pixels"}
        assert _height(tiny, "told") == told

    def test_browser_that_refuses_storage_can_still_resize(self):
        for storage in ("refused", "blocked"):
            *_, moved, usual = _drawer(PRESS, UP, RESET, storage=storage)
            assert _height(moved, "asked", "panel") == ("344px", 344), storage
            assert _height(usual, "asked", "panel") == (None, USUAL), storage
