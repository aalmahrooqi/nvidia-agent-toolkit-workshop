"""Run every cell of the "Agents from Scratch" course against a stand-in model.

No network and no real API key: a prelude replaces ``httpx.post``,
``httpx.get``, and ``requests.post`` inside the kernel with a scripted fake that
speaks the same JSON
protocol the lessons teach. This proves each lesson's code runs top to bottom
and that its graded checks pass once the exercise is solved.
"""

import asyncio
import os
import re
from pathlib import Path

import pytest
import yaml

from web.kernel import Kernel
from web.lessons import load_courses, load_lessons

REPO_ROOT = Path(__file__).resolve().parent.parent
COURSE_DIR = REPO_ROOT / "web" / "courses" / "01_agents"
LESSON_FILES = sorted(COURSE_DIR.glob("*.md"))
# Course 2 opens with one more Python lesson, which connects the agent built here to
# the products that course runs. It gets the same treatment as this course's lessons.
BRIDGE_LESSON = REPO_ROOT / "web" / "courses" / "02_claw" / "00_agent_harness.md"
PYTHON_LESSON_FILES = [*LESSON_FILES, BRIDGE_LESSON]

EXPECTED_ORDER = [
    "start-here",
    "bare-llm",
    "memory",
    "first-tool",
    "web-search",
    "agent-loop",
    "guardrails",
    "why-a-sandbox",
]

# Cells that are meant to end in an error, by lesson: the lesson shows the crash on purpose.
EXPECTED_ERRORS = {
    # Start Here has a cell with a deliberate syntax error for the learner to fix.
    "start-here": ["SyntaxError"],
    "guardrails": ["KeyError", "ValueError"],
}

# An exercise stub is a Python cell the learner has to complete.
_STUB_MARKERS = ("FIXME", "TODO")


def _is_stub(kind: str, code: str) -> bool:
    return kind == "python" and any(marker in code for marker in _STUB_MARKERS)


_FENCE = re.compile(r"^```(python|solution|check)\n(.*?)^```", re.MULTILINE | re.DOTALL)

# Calls the lesson's search tool once, if the lesson defines one.
SEARCH_PROBE = "if 'web_search' in globals():\n    web_search('probe')"

PRELUDE = r"""
import json as _json

# Aliased so the stand-in does not hide a lesson that forgets its own import.
import httpx as _httpx
import requests as _requests


class _Reply:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status

    def json(self):
        return self._payload

    def raise_for_status(self):
        pass


def _chat(text):
    return _Reply(
        {
            "output": [
                {"type": "reasoning", "summary": []},
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": text}],
                },
            ],
            "status": "completed",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
    )


def _fake_post(url, headers=None, json=None, timeout=None):
    if "tavily" in url:
        # A search carries a Tavily key, or says that it has none.
        sent = headers or {}
        assert (
            sent.get("Authorization", "").startswith("Bearer tvly-")
            or sent.get("X-Tavily-Access-Mode") == "keyless"
        ), "a search without a key must send X-Tavily-Access-Mode: keyless"
        result = {
            "title": "Python 9.9 released",
            "url": "https://example.org/python",
            "content": "Python 9.9 is the newest stable release. Everest is 8849 metres tall.",
        }
        return _Reply({"results": [result]})

    assert headers["Authorization"].startswith("Bearer "), "the key was not sent"
    assert url == "https://inference-api.nvidia.com/v1/responses", url
    assert json.get("stream") is False, "the request must send stream: False"
    messages = json["input"]
    system = messages[0]["content"] if messages[0]["role"] == "system" else ""
    last = messages[-1]["content"]
    low = last.lower()

    if "exactly one word" in system.lower():
        return _chat("Paris")
    if '"tool"' in system and not last.startswith("Tool result:"):
        arithmetic = any(word in low for word in ("*", "multiplied", "divided", "times"))
        if "calculate" in system and arithmetic and "year" not in low and "everest" not in low:
            request = {"tool": "calculate", "args": {"expression": "1234 * 5678"}}
        elif "web_search" in system and any(word in low for word in ("newest", "everest")):
            request = {"tool": "web_search", "args": {"query": last}}
        elif "run_shell" in system:
            request = {"tool": "run_shell", "args": {"command": "whoami"}}
        else:
            request = {"tool": "get_time", "args": {}}
        return _chat(_json.dumps({"thought": "stub", **request}))
    return _chat("Stub answer about: " + last[:40])


def _fake_get(url, headers=None, timeout=None, **kwargs):
    return _Reply({"data": [{"id": "nvidia/nemotron-3.5-super-vl-120b-a12b"}]})


# A lesson may use either library; both get the same stand-in.
_httpx.post = _requests.post = _fake_post
_httpx.get = _requests.get = _fake_get
"""


def _blocks(path: Path) -> list[tuple[str, str]]:
    return [(kind, body) for kind, body in _FENCE.findall(path.read_text(encoding="utf-8"))]


def _solved(blocks: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The lesson as a learner who solved every exercise would run it.

    Each exercise stub (a Python cell containing FIXME or TODO) is replaced by the
    solution block that follows it, and the solution blocks themselves are dropped.
    """
    result = []
    for index, (kind, code) in enumerate(blocks):
        if kind == "solution":
            continue
        if _is_stub(kind, code):
            code = next(body for later, body in blocks[index + 1 :] if later == "solution")
        result.append((kind, code))
    return result


async def _run(kernel: Kernel, code: str) -> tuple[str, bool]:
    output, ok = "", False
    async for event in kernel.run(code):
        if "output" in event:
            output += event["output"]
        else:
            ok = event["ok"]
    return output, ok


def test_course_has_every_lesson_in_order_with_a_kernel():
    lessons = load_lessons(COURSE_DIR)
    assert [lesson.slug for lesson in lessons] == EXPECTED_ORDER
    assert all(lesson.kernel == "python" for lesson in lessons)


def test_the_site_serves_agents_before_claw_with_unique_slugs():
    courses = load_courses(REPO_ROOT / "web" / "courses")
    assert [course.slug for course in courses] == ["agents", "claw"]
    agents, claw = courses
    # Every step is a cell, with one exception. NemoClaw's installer ends in an onboarding
    # wizard that asks the learner questions, and a wizard needs a real terminal: a cell
    # has no keyboard. So the Setup lesson has one block that runs in the terminal, and no
    # other lesson has any. The second course offers that terminal as a drawer the learner
    # may open; the first has none.
    with_terminal_blocks = {
        lesson.slug: lesson.terminal_blocks
        for course in courses
        for lesson in course.lessons
        if lesson.terminal_blocks
    }
    assert with_terminal_blocks == {"setup": 1}
    assert not any(lesson.shell for lesson in agents.lessons)
    assert all(lesson.shell for lesson in claw.lessons)
    # Only the setup lesson's shell cells are handed the learner's key.
    assert {lesson.slug: lesson.keys for lesson in claw.lessons if lesson.keys} == {
        "setup": ("NVIDIA_API_KEY",)
    }
    # No cell of the bridge lesson calls a model, so its Python cells are given no key.
    bridge = claw.lessons[0]
    assert bridge.slug == "agent-harness" and bridge.kernel == "python"
    assert bridge.keys_declared and not bridge.kernel_sees("NVIDIA_API_KEY")
    # Course 1's lessons call the model from the learner's own code, so they are given the key.
    assert all(lesson.kernel_sees("NVIDIA_API_KEY") for lesson in agents.lessons)
    slugs = [lesson.slug for course in courses for lesson in course.lessons]
    assert len(slugs) == len(set(slugs))


@pytest.mark.parametrize("path", PYTHON_LESSON_FILES, ids=lambda path: path.stem)
def test_lesson_links_point_at_real_lessons(path):
    known = {lesson.slug for course in load_courses(COURSE_DIR.parent) for lesson in course.lessons}
    for target in re.findall(r"\]\(/learn/([a-z0-9-]+)\)", path.read_text(encoding="utf-8")):
        assert target in known, f"{path.name} links to unknown lesson {target}"


@pytest.mark.parametrize("path", PYTHON_LESSON_FILES, ids=lambda path: path.stem)
def test_every_cell_runs_and_every_check_passes(path, tmp_path):
    slug = re.sub(r"^\d+_", "", path.stem).replace("_", "-")
    expected_errors = list(EXPECTED_ERRORS.get(slug, []))

    async def body():
        env = {**os.environ, "NVIDIA_API_KEY": "nvapi-" + "stubKeyForTests0123456789"}
        env.pop("TAVILY_API_KEY", None)
        kernel = Kernel(cwd=tmp_path, env=env)
        try:
            output, ok = await _run(kernel, PRELUDE)
            assert ok, output
            checks = 0
            for kind, code in _solved(_blocks(path)):
                if kind == "check":
                    grader = yaml.safe_load(code).get("python")
                    assert grader, f"{path.name}: agents-course checks must be Python"
                    output, ok = await _run(kernel, grader)
                    assert ok, f"{path.name}: check failed:\n{output}"
                    checks += 1
                    continue
                output, ok = await _run(kernel, code)
                if not ok and expected_errors and expected_errors[0] in output:
                    expected_errors.pop(0)
                    continue
                assert ok, f"{path.name}: a cell failed:\n{code}\n--- output ---\n{output}"
            assert checks >= 1, f"{path.name} has no graded check"
            # A lesson that defines the search tool must send a request the search service
            # accepts, also when none of its own cells calls the tool (Guardrails).
            output, ok = await _run(kernel, SEARCH_PROBE)
            assert ok, f"{path.name}: web_search sent a request the stand-in refuses:\n{output}"
            assert not expected_errors, f"{path.name}: expected these errors: {expected_errors}"
        finally:
            await kernel.shutdown()

    asyncio.run(asyncio.wait_for(body(), timeout=120))
    assert not (tmp_path / "injected.txt").exists(), "a lesson left a file behind"


@pytest.mark.parametrize("path", PYTHON_LESSON_FILES, ids=lambda path: path.stem)
def test_exercise_stubs_fail_their_check_until_solved(path, tmp_path):
    """An exercise must not pass before the learner does the work."""
    blocks = _blocks(path)
    if not any(_is_stub(kind, code) for kind, code in blocks):
        pytest.skip("no exercise in this lesson")

    async def body():
        env = {**os.environ, "NVIDIA_API_KEY": "nvapi-" + "stubKeyForTests0123456789"}
        kernel = Kernel(cwd=tmp_path, env=env)
        try:
            await _run(kernel, PRELUDE)
            for kind, code in blocks:
                if kind == "solution":
                    continue  # the learner has not solved it yet
                if kind == "check":
                    _, ok = await _run(kernel, yaml.safe_load(code)["python"])
                    assert not ok, f"{path.name}: the check passed with the exercise unsolved"
                    return
                await _run(kernel, code)
        finally:
            await kernel.shutdown()

    asyncio.run(asyncio.wait_for(body(), timeout=120))


@pytest.mark.parametrize("path", PYTHON_LESSON_FILES, ids=lambda path: path.stem)
def test_a_check_pressed_early_answers_with_a_sentence(path, tmp_path):
    """Pressed before the lesson is finished, a check says what to do next.

    The learner sees the last line of the check's output, so it has to be the sentence
    of a failed assert, never a raw NameError or KeyError from a name no cell has made yet.
    """
    blocks = [(kind, code) for kind, code in _blocks(path) if kind != "solution"]
    grader = yaml.safe_load(next(code for kind, code in blocks if kind == "check"))["python"]

    async def body():
        env = {**os.environ, "NVIDIA_API_KEY": "nvapi-" + "stubKeyForTests0123456789"}
        env.pop("TAVILY_API_KEY", None)
        kernel = Kernel(cwd=tmp_path, env=env)
        try:
            await _run(kernel, PRELUDE)
            # Before any cell, then after each cell in page order, exercises unsolved.
            for kind, code in [("python", "pass"), *blocks]:
                if kind != "python":
                    continue
                await _run(kernel, code)
                output, ok = await _run(kernel, grader)
                last = (output.strip().splitlines() or [""])[-1]
                assert ok or last.startswith("AssertionError: "), f"{path.name}: {last}"
        finally:
            await kernel.shutdown()

    asyncio.run(asyncio.wait_for(body(), timeout=120))


@pytest.mark.parametrize("path", PYTHON_LESSON_FILES, ids=lambda path: path.stem)
def test_a_check_pressed_after_a_restart_answers_with_a_sentence(path, tmp_path):
    """After a restart a learner may run one cell again, not all of them, then check.

    Each Python cell is run alone in a kernel of its own, exercises unsolved. The check
    still has to answer with a sentence, never with a raw NameError.
    """
    blocks = _blocks(path)
    cells = [code for kind, code in blocks if kind == "python"]
    grader = yaml.safe_load(next(code for kind, code in blocks if kind == "check"))["python"]

    async def body():
        env = {**os.environ, "NVIDIA_API_KEY": "nvapi-" + "stubKeyForTests0123456789"}
        env.pop("TAVILY_API_KEY", None)
        for index, code in enumerate(cells):
            kernel = Kernel(cwd=tmp_path, env=env)
            try:
                await _run(kernel, PRELUDE)
                await _run(kernel, code)
                output, ok = await _run(kernel, grader)
            finally:
                await kernel.shutdown()
            last = (output.strip().splitlines() or [""])[-1]
            sentence = last.startswith("AssertionError: ")
            assert ok or sentence, f"{path.name}, only cell {index} run: {last}"

    asyncio.run(asyncio.wait_for(body(), timeout=120))


def test_why_a_sandbox_lets_the_real_model_choose_the_commands():
    """The lesson's one demonstration is a real model call: no scripted stand-in model."""
    cells = [code for kind, code in _blocks(_SANDBOX) if kind == "python"]
    assert len(cells) == 2
    assert "run_agent(" in cells[1] and "model=" not in cells[1]


def test_bridge_check_names_the_cell_to_run_in_a_fresh_kernel(tmp_path):
    """Pressing Check before any cell has run answers with a sentence, not a NameError."""
    grader = next(
        yaml.safe_load(code)["python"] for kind, code in _blocks(BRIDGE_LESSON) if kind == "check"
    )

    async def body():
        kernel = Kernel(cwd=tmp_path, env=dict(os.environ))
        try:
            output, ok = await _run(kernel, grader)
        finally:
            await kernel.shutdown()
        assert not ok
        last = output.strip().splitlines()[-1]
        assert last == "AssertionError: Run the Your turn cell above first.", output

    asyncio.run(asyncio.wait_for(body(), timeout=60))


def _check_after(path: Path, steps: list, tmp_path: Path) -> str:
    """Press Check in a new kernel after ``steps``, with the lesson's exercise solved.

    A step is a cell's position on the page, or code to run in a cell's place. Returns the
    last line of the check's output, which is what the learner sees, or "" when it passed.
    """
    blocks = _solved(_blocks(path))
    cells = [code for kind, code in blocks if kind == "python"]
    grader = yaml.safe_load(next(code for kind, code in blocks if kind == "check"))["python"]

    async def body():
        env = {**os.environ, "NVIDIA_API_KEY": "nvapi-" + "stubKeyForTests0123456789"}
        kernel = Kernel(cwd=tmp_path, env=env)
        try:
            await _run(kernel, PRELUDE)
            for step in steps:
                await _run(kernel, cells[step] if isinstance(step, int) else step)
            output, ok = await _run(kernel, grader)
        finally:
            await kernel.shutdown()
        return "" if ok else output.strip().splitlines()[-1]

    return asyncio.run(asyncio.wait_for(body(), timeout=120))


# States a top-down run never reaches, and the sentence the check must answer with instead
# of a raw error. Cells are numbered in page order from 0, with the exercise solved.
_BARE_LLM = COURSE_DIR / "01_bare_llm.md"
_GUARDRAILS = COURSE_DIR / "06_guardrails.md"
_SANDBOX = COURSE_DIR / "07_why_a_sandbox.md"
_FROM_THE_TOP = "Run every cell from the top, in order."
_NO_COMMAND_RUN = "The model answered without running a command. Run the cell in section 1 again."
_REWRITE_THE_LOOP = (
    "run_agent crashed on a bad tool request. Run the cell in section 2 that rewrites the loop."
)
# Two answers a beginner can write: no `return` on the long branch, and messages as text.
_CLIP_WITHOUT_RETURN = (
    "def clip(text, limit=2000):\n"
    "    if len(text) <= limit:\n"
    "        return text\n"
    '    text[:limit] + "\\n[truncated]"\n'
)
_MESSAGES_AS_TEXT = 'messages = ["Answer with exactly one word.", "What is the capital of Egypt?"]'
_TWO_ROLES = "`messages` should hold a system message, then a user message. It has these roles: "
OFF_PATH_CHECK_MESSAGES = [
    # When the Loop Goes Wrong: 0 is Setup, 4 rewrites the loop, 8 is the exercise.
    (_GUARDRAILS, [1, 2, 3, 4, 5, 6, 7, 8], "Run every cell from the top first."),
    (_GUARDRAILS, [0, 1, 2, 3, 5, 6, 7, 8], _REWRITE_THE_LOOP),
    (_GUARDRAILS, [0, 1, 2, 3, 4, 5, 6, 7, 8, 0], _REWRITE_THE_LOOP),  # Setup run again
    (
        _GUARDRAILS,
        [0, 1, 2, 3, 4, 5, 6, 7, _CLIP_WITHOUT_RETURN],
        "clip should keep `limit` characters and add [truncated].",
    ),
    # The kernel was restarted and the first cell was not run again.
    (_BARE_LLM, [3, 4, 5, 6], _FROM_THE_TOP),
    (COURSE_DIR / "02_memory.md", [3, 4, 5, 6, 7, 8], _FROM_THE_TOP),
    (_BARE_LLM, [0, 1, 2, 3, 4, 5, _MESSAGES_AS_TEXT], _TWO_ROLES + "[None, None]"),
    # Why a Sandbox: 0 is Setup, 1 asks the agent a question it needs the shell for.
    (_SANDBOX, [], "Run the Setup cell."),  # nothing run: a sentence, not a NameError
    (_SANDBOX, [0], "Run the cell in section 1."),
    (_SANDBOX, [0, 'answer = "I cannot run commands."'], _NO_COMMAND_RUN),
]


@pytest.mark.parametrize(("path", "steps", "message"), OFF_PATH_CHECK_MESSAGES)
def test_a_check_off_the_usual_path_answers_with_its_sentence(path, steps, message, tmp_path):
    assert _check_after(path, steps, tmp_path) == f"AssertionError: {message}"


@pytest.mark.parametrize("args", ["null", '"1234 * 5678"', '["expression"]', "7"])
def test_first_tool_check_wants_args_as_an_object(args, tmp_path):
    """A request whose args is not a JSON object fails with the written sentence."""
    path = COURSE_DIR / "03_first_tool.md"
    every_cell = range(sum(kind == "python" for kind, _ in _blocks(path)))
    reply = '{"tool": "calculate", "args": ' + args + "}"
    last = _check_after(path, [*every_cell, f"reply = {reply!r}"], tmp_path)
    assert last.startswith("AssertionError: The request should pass an `expression`"), last


def test_lessons_never_contain_a_real_looking_key():
    for path in PYTHON_LESSON_FILES:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"(nvapi|tvly)-[A-Za-z0-9_-]{12,}", text), path.name
