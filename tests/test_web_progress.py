"""Tests for progress: the row of circles at the top of every lesson page, one per
lesson of the course, and the percentage bar in every course of the course list.

The markup tests read the rendered page. The script tests run the real
``web/static/app.js`` under Node against a stand-in for that page
(``tests/js/progress_harness.js``), so they show which lessons the script marks
complete, not which words the script contains.
"""

import json
import re
import shutil
import subprocess
from dataclasses import replace
from html.parser import HTMLParser

import pytest

from tests.test_web import LESSON_TEXT, REPO_ROOT, _config, _SiteCase
from web.lessons import Course, parse_lesson
from web.server import make_app

STATIC = REPO_ROOT / "web" / "static"
HARNESS = REPO_ROOT / "tests" / "js" / "progress_harness.js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")

READING_TEXT = """---
title: Reading & Notes
minutes: 5
---

Nothing to run on this page.
"""

SAMPLE = "1. Sample Lesson"
READING = "2. Reading & Notes"
ALL_SAMPLE = ["sample/check-1", "sample/check-2", "sample/check-3"]


class _Row(HTMLParser):
    """The progress rows of a page: their class names, their links, and any loose text."""

    def __init__(self, body: str):
        super().__init__()
        self.classes: set[str] = set()
        self.rows: list[list[dict]] = []
        self.loose_text = ""
        self._inside = False
        self._in_name = False
        self.feed(body)

    @property
    def steps(self) -> list[dict]:
        """Every link, across the rows, in page order."""
        return [step for row in self.rows for step in row]

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "nav" and attrs.get("class") == "progress":
            self._inside = True
            self.rows.append([])
        if not self._inside:
            return
        self.classes.update((attrs.get("class") or "").split())
        if tag == "a":
            self.rows[-1].append({**attrs, "name": ""})
        self._in_name = tag == "span" and attrs.get("class") == "progress-name"

    def handle_endtag(self, tag):
        self._in_name = False
        if tag == "nav":
            self._inside = False

    def handle_data(self, data):
        if self._in_name:
            self.rows[-1][-1]["name"] += data
        elif self._inside:
            self.loose_text += data.strip()


class _Bars(HTMLParser):
    """The course bars of a page: each one's lessons, bar attributes, text and parts.

    A part counts only where the script and the stylesheet need it: the bar and the text
    directly inside their ``.course-progress``, and the fill inside the bar.
    """

    PARTS = (".course-bar", ".course-bar-fill", ".course-percent")

    def __init__(self, body: str):
        super().__init__()
        self.bars: list[dict] = []
        self._open: list[str] = []  # the class of each element open inside the current bar
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        kind = attrs.get("class") or ""
        if not self._open:
            if kind == "course-progress":
                lessons = attrs["data-lessons"]
                self.bars.append({"lessons": lessons, "bar": {}, "text": "", "parts": []})
                self._open.append(kind)
            return
        bar = self.bars[-1]
        if kind == "course-bar" and self._open == ["course-progress"]:
            bar["bar"] = attrs
            bar["parts"].append(".course-bar")
        elif kind == "course-percent" and self._open == ["course-progress"]:
            bar["parts"].append(".course-percent")
        elif kind == "course-bar-fill" and self._open == ["course-progress", "course-bar"]:
            bar["parts"].append(".course-bar-fill")
        self._open.append(kind)

    def handle_endtag(self, tag):
        if self._open:
            self._open.pop()

    def handle_data(self, data):
        if self._open == ["course-progress", "course-percent"]:
            self.bars[-1]["text"] += data


def _rule(styles: str, selector: str, declaration: str):
    """Whether the stylesheet's rule for ``selector`` holds a declaration matching the pattern."""
    return re.search(re.escape(selector) + r"\s*\{[^{}]*" + declaration, styles)


def _run_scenario(scenario: dict) -> dict:
    """Run app.js against a stand-in page; ``tests/js/progress_harness.js`` has the format."""
    done = subprocess.run(
        [NODE, str(HARNESS), str(STATIC / "app.js"), json.dumps(scenario)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _run_script(body: str, lesson, *, stored=None, storage="ok", actions=()) -> dict:
    """Run app.js against the progress links and course bars of a rendered page."""
    steps = [
        {
            "slug": step["data-slug"],
            "checks": step["data-checks"],
            "label": step["data-label"],
            "current": step.get("aria-current") == "page",
        }
        for step in _Row(body).steps
    ]
    if stored is not None and not isinstance(stored, str):
        stored = json.dumps(stored)
    return _run_scenario(
        {
            "lesson": lesson,
            "steps": steps,
            "bars": [
                {"lessons": bar["lessons"], "parts": bar["parts"]} for bar in _Bars(body).bars
            ],
            "stored": stored,
            "storage": storage,
            "actions": list(actions),
        }
    )


class _RowCase(_SiteCase):
    config_overrides = {
        "lessons": (parse_lesson(LESSON_TEXT, "sample"), parse_lesson(READING_TEXT, "reading"))
    }

    def page(self, slug: str) -> str:
        return self.fetch(f"/learn/{slug}").body.decode()

    def run_page(self, slug, **browser):
        return _run_script(self.page(slug), slug, **browser)


class TestProgressRowMarkup(_RowCase):
    def test_every_lesson_has_a_link_with_its_name(self):
        steps = _Row(self.page("sample")).steps
        assert [step["href"] for step in steps] == ["/learn/sample", "/learn/reading"]
        assert [step["data-slug"] for step in steps] == ["sample", "reading"]
        assert [step["name"] for step in steps] == ["Sample Lesson", "Reading & Notes"]

    def test_each_link_lists_the_checks_on_that_lesson(self):
        body = self.page("sample")
        sample, reading = _Row(body).steps
        # The script calls a lesson complete from these ids, so they must be the ids
        # the checks on that lesson's own page carry.
        assert sample["data-checks"].split() == re.findall(r'data-check-id="([^"]+)"', body)
        assert len(sample["data-checks"].split()) == 3
        assert reading["data-checks"] == ""

    def test_only_the_open_lesson_is_marked_current(self):
        for slug, position in (("sample", 0), ("reading", 1)):
            current = [step.get("aria-current") for step in _Row(self.page(slug)).steps]
            assert current == ["page" if index == position else None for index in range(2)]

    def test_links_are_named_before_the_script_runs(self):
        body = self.page("sample")
        sample, reading = _Row(body).steps
        for name in ("data-label", "aria-label", "title"):
            assert sample[name] == SAMPLE and reading[name] == READING
        assert "Reading & Notes" not in body and body.count("Reading &amp; Notes") >= 4, (
            "a title is escaped wherever the page prints it"
        )

    def test_row_holds_nothing_but_circles_and_names(self):
        assert _Row(self.page("sample")).loose_text == ""

    def test_page_ends_with_the_pager_the_script_watches(self):
        assert '<nav class="pager"' in self.page("reading")
        assert 'document.querySelector(".pager")' in (STATIC / "app.js").read_text("utf-8")

    def test_markup_and_stylesheet_use_the_same_names(self):
        used = _Row(self.page("sample")).classes
        styles = (STATIC / "style.css").read_text(encoding="utf-8")
        styled = set(re.findall(r"\.(progress[\w-]*)", styles))
        assert used == styled == {"progress", "progress-steps", "progress-dot", "progress-name"}

    def test_stylesheet_draws_the_row_the_tick_the_rim_and_the_pulse(self):
        styles = (STATIC / "style.css").read_text(encoding="utf-8")

        def rule(selector: str, declaration: str):
            return _rule(styles, selector, declaration)

        # One equal column per lesson, side by side: the row is as wide as the lesson's text.
        assert rule(".progress-steps", r"display:\s*grid")
        assert rule(".progress-steps", r"grid-auto-flow:\s*column")
        assert rule(".progress-steps", r"grid-auto-columns:\s*minmax\(0, 1fr\)")
        # The script sets --done on the link; the rim is drawn from it.
        assert rule(".progress-dot", r"conic-gradient\([^;{}]*var\(--done")
        assert rule('a[data-state="done"] .progress-dot::before', r"transform:\s*rotate")

        pulse = 'a[aria-current="page"] .progress-dot::after'
        moving = rule(pulse, r"animation:\s*progress-pulse")
        assert moving and "@keyframes progress-pulse" in styles
        calm = re.search(
            r"@media \(prefers-reduced-motion: reduce\)\s*\{[^{}]*"
            + re.escape(pulse)
            + r"\s*\{\s*animation:\s*none",
            styles,
        )
        assert calm, "the pulse stops for readers who asked for less motion"
        assert calm.start() > moving.start(), "the later of two equal rules wins"

        # Names are hidden by the width of a column, so each column is a container.
        assert rule(".progress-steps li", r"container-type:\s*inline-size")
        assert re.search(
            r"@container \(max-width: [\d.]+rem\)\s*\{\s*\.progress-name\s*\{\s*display:\s*none",
            styles,
        )


@needs_node
class TestProgressRowScript(_RowCase):
    """What ``app.js`` does to the row, given what the browser has saved."""

    def test_new_browser_shows_no_lesson_complete(self):
        sample, reading = self.run_page("sample")["load"]
        assert (sample["state"], sample["done"]) == (None, "0%")
        assert (reading["state"], reading["done"]) == (None, "0%")
        assert sample["label"] == sample["title"] == f"{SAMPLE} (this lesson)"
        assert reading["label"] == reading["title"] == READING

    def test_rim_fills_by_the_share_of_checks_passed(self):
        for passed, share in ((1, "33%"), (2, "67%")):
            sample, _ = self.run_page("sample", stored=ALL_SAMPLE[:passed])["load"]
            assert (sample["state"], sample["done"]) == (None, share)
            assert sample["label"] == f"{SAMPLE} (this lesson, {passed} of 3 checks passed)"

    def test_lesson_is_complete_once_every_check_has_passed(self):
        sample, reading = self.run_page("reading", stored=ALL_SAMPLE)["load"]
        assert (sample["state"], sample["done"]) == ("done", "100%")
        assert sample["label"] == f"{SAMPLE} (completed)"
        assert reading["state"] is None and reading["label"] == f"{READING} (this lesson)"

    def test_saved_entries_that_match_no_check_count_for_nothing(self):
        stored = ["sample/check-1", "sample/check-7", "sample/read", "elsewhere/check-1"]
        stored += ["reading/check-1", 5, None]
        sample, reading = self.run_page("sample", stored=stored)["load"]
        assert (sample["state"], sample["done"]) == (None, "33%")
        assert (reading["state"], reading["done"]) == (None, "0%")

    def test_unreadable_saved_progress_counts_as_none(self):
        for stored in ("not json", '{"sample/check-1": true}', '"sample/check-1"', "null", "7"):
            sample, reading = self.run_page("sample", stored=stored)["load"]
            assert sample["done"] == reading["done"] == "0%", stored

    def test_passing_a_check_moves_the_row_without_a_reload(self):
        actions = [{"check": "check-3", "passed": False}, {"check": "check-3", "passed": True}]
        report = self.run_page("sample", stored=ALL_SAMPLE[:2], actions=actions)
        failed, passed = (after[0] for after in report["after"])
        assert (failed["state"], failed["done"]) == (None, "67%")
        assert (passed["state"], passed["done"]) == ("done", "100%")
        assert passed["label"] == f"{SAMPLE} (this lesson, completed)"
        assert sorted(json.loads(report["stored"])) == ALL_SAMPLE

    def test_row_still_moves_in_a_browser_that_refuses_storage(self):
        actions = [{"check": f"check-{number}", "passed": True} for number in (1, 2, 3)]
        # Some browsers throw from the storage calls, others on reading window.localStorage.
        for storage in ("refused", "blocked"):
            report = self.run_page("sample", storage=storage, actions=actions)
            assert [after[0]["done"] for after in report["after"]] == ["33%", "67%", "100%"]
            assert report["after"][-1][0]["state"] == "done", storage
            assert report["stored"] is None

    def test_lesson_without_checks_is_complete_once_its_end_is_seen(self):
        actions = [{"end": False}, {"end": True}]
        report = self.run_page("reading", actions=actions)
        assert report["load"][1]["state"] is None
        assert report["watched"] == ["pager"], "only the end of the lesson is watched"
        unseen, seen = (after[1] for after in report["after"])
        assert unseen["state"] is None
        assert (seen["state"], seen["done"]) == ("done", "100%")
        assert seen["label"] == f"{READING} (this lesson, completed)"
        assert json.loads(report["stored"]) == ["reading/read"]
        assert report["watching"] == 0, "the page stops watching once the end was seen"

    def test_lesson_with_checks_is_never_completed_by_scrolling(self):
        report = self.run_page("sample", actions=[{"end": True}])
        assert report["watchers"] == 0
        assert report["after"][0][0]["state"] is None and report["stored"] is None

    def test_row_follows_passes_saved_by_another_page(self):
        saved = json.dumps(ALL_SAMPLE)
        for action in ({"storage": saved}, {"pageshow": saved}):
            report = self.run_page("reading", actions=[action])
            assert report["load"][0]["state"] is None
            assert report["after"][0][0]["state"] == "done", action


class _CourseListCase(_SiteCase):
    """Two courses: "one" has a lesson with checks and one without, "two" has one lesson."""

    def get_app(self):
        def lesson(source, slug, course):
            return replace(parse_lesson(source, slug), course=course)

        one = (lesson(LESSON_TEXT, "sample", "one"), lesson(READING_TEXT, "reading", "one"))
        two = (lesson(LESSON_TEXT, "other", "two"),)
        courses = (Course("one", "Course One", "", one), Course("two", "Course Two", "", two))
        app, self.term_manager = make_app(_config(lessons=one + two, courses=courses))
        return app

    def page(self) -> str:
        return self.fetch("/").body.decode()


class TestCourseListBars(_CourseListCase):
    def test_every_course_has_a_bar_that_lists_its_lessons_and_their_checks(self):
        one, two = _Bars(self.page()).bars
        checks = ["check-1", "check-2", "check-3"]
        # The script works out the percentage from these, so they must be each
        # lesson's slug and the ids of the checks on its page.
        assert json.loads(one["lessons"]) == [["sample", checks], ["reading", []]]
        assert json.loads(two["lessons"]) == [["other", checks]]

    def test_bar_is_a_named_progress_bar_that_starts_empty(self):
        one, two = _Bars(self.page()).bars
        assert one["bar"]["role"] == two["bar"]["role"] == "progressbar"
        assert one["bar"]["aria-label"] == "Your progress in Course One"
        assert two["bar"]["aria-label"] == "Your progress in Course Two"
        for bar in (one, two):
            limits = (bar["bar"]["aria-valuemin"], bar["bar"]["aria-valuenow"])
            assert limits + (bar["bar"]["aria-valuemax"],) == ("0", "0", "100")
            assert bar["text"] == "0% complete"

    def test_every_bar_holds_the_parts_the_script_fills_in(self):
        for bar in _Bars(self.page()).bars:
            assert bar["parts"] == list(_Bars.PARTS)

    def test_course_list_shows_bars_not_circles_and_loads_the_script_after_them(self):
        body = self.page()
        assert _Row(body).rows == [] and "progress-dot" not in body
        assert body.count("Start course 1") == body.count("Start course 2") == 1
        script = re.search(r'<script src="/static/app\.js\?v=[0-9a-f]+"></script>', body)
        assert script, "the course list loads the script that fills in the bars"
        # The script looks for the bars as it runs, so it has to come after them.
        assert body.rindex('class="course-progress"') < script.start()

    def test_stylesheet_draws_a_bar_that_fills(self):
        styles = (STATIC / "style.css").read_text(encoding="utf-8")
        assert _rule(styles, ".course-progress", r"display:\s*flex")
        assert _rule(styles, ".course-bar", r"height:\s*\d+px")
        assert _rule(styles, ".course-bar", r"overflow:\s*hidden")
        # The fill is a span: without display: block its width would do nothing.
        assert _rule(styles, ".course-bar-fill", r"display:\s*block")
        assert _rule(styles, ".course-bar-fill", r"height:\s*100%")
        assert _rule(styles, ".course-bar-fill", r"background:\s*var\(--accent-strong\)")
        assert _rule(styles, ".course-percent", r"min-width:\s*[\d.]+em"), (
            "room for the longest text, so every bar is the same length"
        )

    @needs_node
    def test_new_browser_shows_every_course_at_nothing(self):
        report = _run_script(self.page(), None)
        assert report["bars"]["load"] == [{"now": "0", "width": "0%", "text": "0% complete"}] * 2

    @needs_node
    def test_part_done_lesson_counts_by_its_share_of_checks(self):
        stored = ["sample/check-1", "other/check-1", "other/check-2", "other/check-3"]
        one, two = _run_script(self.page(), None, stored=stored)["bars"]["load"]
        # One of three checks on one of two lessons: a sixth of the course.
        assert one == {"now": "17", "width": "17%", "text": "17% complete"}
        assert two == {"now": "100", "width": "100%", "text": "100% complete"}
        # Two of three checks on one of two lessons is a third: rounded to nearest, not up.
        one, _ = _run_script(self.page(), None, stored=ALL_SAMPLE[:2])["bars"]["load"]
        assert one == {"now": "33", "width": "33%", "text": "33% complete"}

    @needs_node
    def test_lesson_without_checks_counts_once_it_was_read(self):
        one, _ = _run_script(self.page(), None, stored=ALL_SAMPLE)["bars"]["load"]
        assert one["text"] == "50% complete"
        read = ALL_SAMPLE + ["reading/read"]
        one, _ = _run_script(self.page(), None, stored=read)["bars"]["load"]
        assert one == {"now": "100", "width": "100%", "text": "100% complete"}

    @needs_node
    def test_bars_follow_passes_saved_by_a_lesson_page(self):
        saved = json.dumps(ALL_SAMPLE + ["reading/read"])
        for action in ({"storage": saved}, {"pageshow": saved}):
            bars = _run_script(self.page(), None, actions=[action])["bars"]
            assert [bar["text"] for bar in bars["load"]] == ["0% complete", "0% complete"]
            assert [bar["text"] for bar in bars["after"][0]] == ["100% complete", "0% complete"]

    @needs_node
    def test_only_a_finished_course_shows_100_and_any_progress_shows_at_least_1(self):
        lessons = json.dumps([[f"lesson-{number}", ["check-1"]] for number in range(300)])
        passed = [f"lesson-{number}/check-1" for number in range(300)]

        def percent(count):
            scenario = {
                "lesson": None,
                "steps": [],
                "bars": [{"lessons": lessons}],
                "stored": json.dumps(passed[:count]),
                "storage": "ok",
            }
            return _run_scenario(scenario)["bars"]["load"][0]

        def shows(number):
            return {"now": str(number), "width": f"{number}%", "text": f"{number}% complete"}

        assert percent(0) == shows(0)
        assert percent(1) == shows(1), "a third of a percent would round to nothing"
        assert percent(299) == shows(99), "all but one lesson would round to everything"
        assert percent(300) == shows(100)
