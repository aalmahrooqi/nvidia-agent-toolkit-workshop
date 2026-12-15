"""Tests for the shipped workshop lessons and the ``claw`` lab helper."""

import asyncio
import json
import os
import re
import signal
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from web import lab
from web.lessons import load_courses, load_lessons
from web.server import Config, run_check

REPO_ROOT = Path(__file__).resolve().parent.parent
LESSON_DIR = REPO_ROOT / "web" / "courses" / "02_claw"
LESSONS = {lesson.slug: lesson for lesson in load_lessons(LESSON_DIR)}
# Lessons may link across courses: the first one here picks up where Course 1 ends.
ALL_SLUGS = {lesson.slug for course in load_courses(LESSON_DIR.parent) for lesson in course.lessons}

EXPECTED_ORDER = [
    "agent-harness",
    "setup",
    "what-is-openshell",
    "sandbox-policies",
    "what-makes-an-agent",
    "nasa-apod",
    "daily-financial-briefing",
]

_RUNNABLE_FENCE = re.compile(r"^```(?:bash|sh|shell|terminal)\n(.*?)^```", re.MULTILINE | re.DOTALL)
# A block the learner runs in the page's terminal, not as a cell.
_TERMINAL_FENCE = re.compile(r"^```terminal\n(.*?)^```", re.MULTILINE | re.DOTALL)
_LESSON_LINK = re.compile(r"\]\(/learn/([a-z0-9-]+)\)")
# An image may carry a title, which the page shows as its caption.
_ASSET_LINK = re.compile(r"\]\(/assets/([^)\s]+)(?: \"[^\"]*\")?\)")

OPENSHELL_STUB = """#!/usr/bin/env bash
# Stand-in for openshell. Sandboxes come from $STUB_SANDBOXES ("name:phase name:phase").
case "$1 $2" in
  "sandbox list")
    [ "${STUB_FAIL:-0}" = 1 ] && { echo "gateway down" >&2; exit 1; }
    echo "NAME NAMESPACE CREATED PHASE"
    for item in ${STUB_SANDBOXES:-}; do echo "${item%%:*} default 1m ${item##*:}"; done ;;
  "sandbox exec")
    case "$*" in
      # The agent's workspace is a folder on this machine ($CLAW_WORKSPACE, when a test
      # sets $STUB_WORKSPACE to the same path): a command that names it is run for real.
      *"${STUB_WORKSPACE:-no workspace in this test}"*)
        while [ $# -gt 1 ] && [ "$1" != "--" ]; do shift; done
        shift
        "$@"
        exit ;;
      # What `openclaw skills info <name> --json` printed, or nothing for a missing skill.
      *"openclaw skills info"*)
        [ -n "${STUB_SKILL_INFO:-}" ] || { echo "Skill not found." >&2; exit 1; }
        printf '%s\\n' "$STUB_SKILL_INFO" ;;
      # A host the lab policy does not list: curl fails at the proxy.
      *api.openai.com*) [ "${STUB_OPENAI_REACHABLE:-0}" = 1 ] || exit 56 ;;
      *inference-api.nvidia.com/v1/models*) printf '%s' "${STUB_MODELS_STATUS:-200}" ;;
      *httpbin.org*) printf '%s' "${STUB_HTTPBIN_STATUS-200}" ;;
      *KEY=*) echo "KEY=${STUB_SANDBOX_KEY-openshell:resolve:env:v1_NVIDIA_INFERENCE_API_KEY}" ;;
      *) echo "${STUB_WHOAMI:-sandbox}" ;;
    esac ;;
  "provider list") echo "NAME TYPE"; [ -n "${STUB_PROVIDER:-}" ] && echo "$STUB_PROVIDER nvidia" ;;
esac
exit 0
"""

# Stand-in for nemoclaw: `<sandbox> status --json` prints the report in $STUB_STATUS.
NEMOCLAW_STUB = """#!/usr/bin/env bash
case "$*" in
  *"status --json") cat "$STUB_STATUS" ;;
esac
exit 0
"""

HEALTHY_STATUS = {
    "provider": "nvidia-prod",
    "model": "nvidia/example-model",
    "inferenceHealth": {"ok": True, "probed": True},
}


def _source(slug: str) -> str:
    (path,) = [
        p for p in LESSON_DIR.glob("*.md") if p.stem.split("_", 1)[1] == slug.replace("-", "_")
    ]
    return path.read_text(encoding="utf-8")


def _bash_syntax_error(script: str) -> str:
    result = subprocess.run(["bash", "-n", "-c", script], capture_output=True, text=True)
    return result.stderr if result.returncode else ""


# ---- shipped lessons --------------------------------------------------------


def test_course_has_every_lesson_in_order():
    assert list(LESSONS) == EXPECTED_ORDER


# Cells and checks are never added or removed by accident: progress is stored by check
# position, and a block that becomes a cell gets a Run button. (cells, checks) per lesson.
CELLS_AND_CHECKS = {
    "agent-harness": (1, 1),
    "setup": (4, 1),
    "what-is-openshell": (8, 3),
    "sandbox-policies": (22, 8),
    "what-makes-an-agent": (17, 4),
    "nasa-apod": (12, 4),
    "daily-financial-briefing": (7, 4),
}


@pytest.mark.parametrize("slug", EXPECTED_ORDER)
def test_lesson_keeps_its_cells_and_checks(slug):
    lesson = LESSONS[slug]
    assert (lesson.html.count("btn-cell-run"), len(lesson.checks)) == CELLS_AND_CHECKS[slug]


# A tick is stored against a check's position, so a check that moves takes over the tick of
# the one that was there. Every lesson with checks is listed, by a few words of each task.
CHECK_ORDER = {
    "agent-harness": ["layer that owns it"],
    "setup": ["a model answers"],
    "what-is-openshell": ["reports it as Ready", "`sandbox` user", "inference provider"],
    "sandbox-policies": [
        "fs-exercise.policy.yaml",
        "`root-rejected`",
        "exists and is Ready",
        "`/tmp` is writable",
        "`process.run_as_user`",
        "`httpbin.org`",
        "unlisted model service",
        "has been deleted",
    ],
    "what-makes-an-agent": ["SOUL.md", "call-notes skill has", "is installed", "MEMORY.md"],
    "nasa-apod": ["agent exists", "`nasa_apod` entry", "live APOD request", "skill is installed"],
    "daily-financial-briefing": [
        "agent exists",
        "five briefing entries",
        "five APIs answer",
        "skill is installed",
    ],
}


@pytest.mark.parametrize("slug", sorted(CHECK_ORDER))
def test_lesson_checks_keep_their_places(slug):
    tasks = [check.task for check in LESSONS[slug].checks]
    assert len(tasks) == len(CHECK_ORDER[slug])
    for position, (task, words) in enumerate(zip(tasks, CHECK_ORDER[slug], strict=True), start=1):
        assert words in task, f"{slug} check {position} is now: {task}"


@pytest.mark.parametrize("slug", EXPECTED_ORDER)
def test_lesson_commands_are_valid_bash(slug):
    for block in _RUNNABLE_FENCE.findall(_source(slug)):
        assert not _bash_syntax_error(block), block
    for check in LESSONS[slug].checks:
        assert not _bash_syntax_error(check.command), check.command


@pytest.mark.parametrize("slug", EXPECTED_ORDER)
def test_lesson_links_and_images_resolve(slug):
    source = _source(slug)
    for target in _LESSON_LINK.findall(source):
        assert target in ALL_SLUGS, f"{slug} links to unknown lesson {target}"
    for asset in _ASSET_LINK.findall(source):
        assert (REPO_ROOT / "assets" / asset).is_file(), f"{slug} references missing asset {asset}"


@pytest.mark.parametrize("slug", EXPECTED_ORDER)
def test_lesson_has_no_notebook_leftovers(slug):
    source = _source(slug)
    for leftover in ("run_command(", "%%writefile", ".ipynb", "<details", "<p style", "<small>"):
        assert leftover not in source, f"{slug} still contains {leftover!r}"
    assert not re.search(r"nvapi-[A-Za-z0-9_-]{8,}", source), f"{slug} contains a key-shaped value"


def test_no_lesson_in_either_course_links_to_a_lesson_that_is_gone():
    """A lesson that is renamed or replaced takes its address with it."""
    for path in sorted(LESSON_DIR.parent.glob("*/*.md")):
        for target in re.findall(r"\(/learn/([^)\s#]*)", path.read_text(encoding="utf-8")):
            assert target in ALL_SLUGS, f"{path.name} links to unknown lesson {target!r}"


def test_lessons_name_only_claw_commands_the_helper_has():
    """In a cell, in a check, and in the code a hint or a sentence tells the learner to run."""
    known = set(lab.build_parser()._subparsers._group_actions[0].choices)
    for slug, lesson in LESSONS.items():
        source = _source(slug)
        run = [*_RUNNABLE_FENCE.findall(source), *(check.command for check in lesson.checks)]
        used = set(re.findall(r"\bclaw ([a-z][a-z-]*)", "\n".join(run)))
        used |= set(re.findall(r"`claw ([a-z][a-z-]*)", source))
        assert used <= known, f"{slug} names claw commands that do not exist: {used - known}"


@pytest.mark.parametrize("slug", EXPECTED_ORDER)
def test_lesson_follows_the_course_layout(slug):
    """What you will do, an optional Before you start, numbered steps, What you have, Next."""
    prose = re.sub(r"^```.*?^```", "", _source(slug), flags=re.MULTILINE | re.DOTALL)
    headings = re.findall(r"^## (.+)$", prose, re.MULTILINE)
    assert headings[0] == "What you will do"
    assert headings[-2:] == ["What you have", "Next"]
    steps = [heading for heading in headings[1:-2] if heading != "Before you start"]
    assert steps and headings[1:-2] in (steps, ["Before you start", *steps])
    for number, step in enumerate(steps, start=1):
        assert step.startswith(f"{number}. "), f"{slug}: step {number} is headed {step!r}"


def test_setup_lesson_runs_the_pinned_installer_with_its_wizard_left_on():
    """The one command the learner runs in the terminal: NemoClaw's installer, asking its
    questions, at the release the course is written for."""
    (block,) = _TERMINAL_FENCE.findall(_source("setup"))
    assert LESSONS["setup"].terminal_blocks == 1
    (command,) = block.splitlines()
    assert command.startswith("curl -fsSL https://www.nvidia.com/nemoclaw.sh | ")
    download, _, install = command.partition(" | ")

    # The address is the one setup.sh downloads from when it runs the installer itself.
    script = (REPO_ROOT / "setup.sh").read_text(encoding="utf-8")
    (installer_url,) = re.findall(r'^installer_url="([^"]+)"$', script, re.MULTILINE)
    assert download == f"curl -fsSL {installer_url}"

    # Variables set before `curl` would never reach the installer, so they are on the
    # side of the pipe that runs it. Only the two the lesson explains are set: others
    # the installer reads can turn the wizard off or answer one of its questions for
    # the learner, and a key here would stay in the shell's history.
    *settings, shell = install.split()
    assert shell == "bash"
    versions = yaml.safe_load((REPO_ROOT / "versions.yaml").read_text(encoding="utf-8"))
    assert sorted(settings) == [
        f"NEMOCLAW_INSTALL_TAG={versions['cli_tools']['nemoclaw']['install_tag']}",
        "NEMOCLAW_SANDBOX_NAME=agent",
    ]


def test_page_terminal_suggests_the_course_sandbox_to_the_wizard(tmp_path):
    """`nemoclaw onboard` typed in the page's terminal, to resume or to start over, offers
    the name the installer line offers. Without the variable it offers `my-assistant`."""

    def suggested(**names) -> str:
        shell = subprocess.run(
            ["bash", "-c", 'source "$1" >/dev/null && printf %s "$NEMOCLAW_SANDBOX_NAME"', "_"]
            + [str(REPO_ROOT / "web" / "labrc")],
            env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), **names},
            capture_output=True,
            text=True,
            check=True,
        )
        return shell.stdout

    assert suggested() == "agent"
    assert suggested(CLAW_SANDBOX="training-sandbox") == "training-sandbox"


def test_setup_lesson_prepares_the_host_then_installs_and_keeps_the_way_without_the_wizard():
    source = _source("setup")
    cells = re.findall(r"^```bash\n(.*?)^```", source, re.MULTILINE | re.DOTALL)
    assert cells[0] == "claw setup --prepare\n"
    assert cells[-1] == "claw setup\n"
    # The host first, then the installer in the terminal and the check on what it left,
    # and last the cell that asks nothing.
    fences = ("bash\nclaw setup --prepare\n", "terminal\n", "check\n", "bash\nclaw setup\n```")
    places = [source.index(f"```{fence}") for fence in fences]
    assert places == sorted(places)

    # Each `claw` line in a cell or in the check is one the helper accepts, flags included.
    parser = lab.build_parser()
    (check,) = LESSONS["setup"].checks
    lines = "".join(cells).splitlines() + check.command.splitlines()
    calls = [line.split("||")[0].split()[1:] for line in lines if line.startswith("claw ")]
    assert [call[0] for call in calls] == ["setup", "setup", "setup-check", "inference-check"]
    for call in calls:
        parser.parse_args(call)


def test_readme_course_map_gives_each_lesson_its_title_and_minutes():
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| (\d+)\. (.+?) \| .+ \| (\d+)m \|$", readme, re.MULTILINE)
    assert rows == [
        (str(number), lesson.title, str(lesson.minutes))
        for number, lesson in enumerate(LESSONS.values(), start=1)
    ]


# ---- checks, exercised against a stand-in openshell --------------------------


@pytest.fixture
def stub_env(tmp_path):
    stub = tmp_path / "bin" / "openshell"
    stub.parent.mkdir()
    for path, body in ((stub, OPENSHELL_STUB), (stub.with_name("nemoclaw"), NEMOCLAW_STUB)):
        path.write_text(body, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    status_file = tmp_path / "status.json"
    # `claw` reads NemoClaw's list of sandboxes and the setup pid file from the home
    # directory, so a check gets a home of its own, never the developer's.
    home = tmp_path / "home"
    home.mkdir()
    registry_file = home / ".nemoclaw" / "sandboxes.json"
    session_file = registry_file.with_name("onboard-session.json")

    def run(check, *, status=HEALTHY_STATUS, registry=None, session=None, **overrides) -> bool:
        status_file.write_text(json.dumps(status), encoding="utf-8")
        # What NemoClaw recorded about its sandboxes and about its last onboarding run,
        # or no record at all.
        for file, record in ((registry_file, registry), (session_file, session)):
            file.unlink(missing_ok=True)
            if record is not None:
                file.parent.mkdir(exist_ok=True)
                file.write_text(json.dumps(record), encoding="utf-8")
        # The lab environment a check runs in: the stand-ins, then the real `claw`.
        search = [str(stub.parent), str(REPO_ROOT / "web" / "bin"), os.environ["PATH"]]
        env = {
            **os.environ,
            "HOME": str(home),
            "PATH": os.pathsep.join(search),
            "CLAW_SANDBOX": "agent",
            "CLAW_WORKSPACE": "/sandbox/.openclaw/workspace",
            "CLAW_PYTHON": sys.executable,
            "CLAW_COURSE_DIR": str(REPO_ROOT),
            "STUB_STATUS": str(status_file),
            **overrides,
        }
        passed, run.said = asyncio.run(run_check(check.command, env=env, cwd=tmp_path, timeout=30))
        return passed

    run.said = ""  # what the last check printed, as the page shows it
    return run


def _cell(slug: str, marker: str) -> SimpleNamespace:
    """The one cell of a lesson that holds ``marker``, in a form ``stub_env`` can run."""
    (block,) = [block for block in _RUNNABLE_FENCE.findall(_source(slug)) if marker in block]
    return SimpleNamespace(command=block)


def test_openshell_lesson_checks_pass_and_fail_on_the_right_states(stub_env):
    ready, whoami, provider = LESSONS["what-is-openshell"].checks

    assert stub_env(ready, STUB_SANDBOXES="agent:Ready")
    assert not stub_env(ready, STUB_SANDBOXES="agent:Pending")
    assert not stub_env(ready, STUB_SANDBOXES="agent-2:Ready")
    assert not stub_env(ready, STUB_FAIL="1")

    assert stub_env(whoami)
    assert not stub_env(whoami, STUB_WHOAMI="root")

    assert stub_env(provider, STUB_PROVIDER="nemoclaw-nvidia-prod-v1")
    assert not stub_env(provider)


STOCK_SOUL = "# SOUL.md\n\nHave opinions.\n"


def test_agent_lesson_checks_follow_the_cells_that_write_the_files(stub_env, tmp_path):
    """The cells and checks of What Makes an OpenClaw Agent, with a folder as the workspace.

    The second check, on the repaired skill, needs no sandbox: tests/test_web_check_skill.py.
    """
    slug = "what-makes-an-agent"
    soul, _, installed, memory = LESSONS[slug].checks
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "SOUL.md").write_text(STOCK_SOUL, encoding="utf-8")
    agent = {"CLAW_WORKSPACE": str(workspace), "STUB_WORKSPACE": str(workspace)}

    # SOUL.md: the cell saves the stock persona, writes the learner's, and installs it.
    assert not stub_env(soul, **agent)
    assert stub_env(_cell(slug, "cat > my-soul.md"), **agent)
    assert (tmp_path / "soul-original.md").read_text(encoding="utf-8") == STOCK_SOUL
    assert stub_env(soul, **agent)
    (workspace / "SOUL.md").write_text("Something else.\n", encoding="utf-8")
    assert not stub_env(soul, **agent)
    # The optional last cell puts the stock persona back, and a rerun of the first cell
    # does not save the learner's persona over it.
    assert stub_env(_cell(slug, "cat > my-soul.md"), **agent)
    assert stub_env(_cell(slug, "[ -s soul-original.md ] &&"), **agent)
    assert (workspace / "SOUL.md").read_text(encoding="utf-8") == STOCK_SOUL

    # The installed skill: OpenClaw prints the entry as indented JSON.
    visible = json.dumps({"name": "call-notes", "modelVisible": True}, indent=2)
    assert stub_env(installed, STUB_SKILL_INFO=visible)
    assert not stub_env(installed, STUB_SKILL_INFO=visible.replace("true", "false"))
    assert not stub_env(installed)

    # MEMORY.md: the cell adds the line once, however often it runs.
    assert not stub_env(memory, **agent)
    add_line = _cell(slug, '>> "$1/MEMORY.md"')
    assert stub_env(add_line, **agent) and stub_env(add_line, **agent)
    assert (workspace / "MEMORY.md").read_text(encoding="utf-8").count("data residency") == 1
    assert stub_env(memory, **agent)


def test_policy_lesson_sandbox_checks(stub_env):
    checks = {check.task: check for check in LESSONS["sandbox-policies"].checks}
    lab_ready = next(
        c for task, c in checks.items() if task.startswith("The `policy-lab` sandbox exists")
    )
    lab_gone = next(c for task, c in checks.items() if "has been deleted" in task)
    root_gone = next(c for task, c in checks.items() if "`root-rejected`" in task)

    assert stub_env(lab_ready, STUB_SANDBOXES="agent:Ready policy-lab:Ready")
    assert not stub_env(lab_ready, STUB_SANDBOXES="agent:Ready")
    assert stub_env(lab_gone, STUB_SANDBOXES="agent:Ready")
    assert not stub_env(lab_gone, STUB_SANDBOXES="agent:Ready policy-lab:Ready")
    # The check's success line says the course sandbox is untouched, so it has to be listed.
    assert not stub_env(lab_gone, STUB_SANDBOXES="other:Ready")
    assert not stub_env(lab_gone, STUB_FAIL="1")
    assert stub_env(root_gone, STUB_SANDBOXES="agent:Ready")
    assert not stub_env(root_gone, STUB_SANDBOXES="agent:Ready root-rejected:Ready")


def test_policy_lesson_httpbin_check_grades_the_proxy_and_not_the_service(stub_env):
    check = next(c for c in LESSONS["sandbox-policies"].checks if "httpbin.org" in c.task)

    # Any answer from the service itself means the new rule let the request out.
    assert stub_env(check)
    assert stub_env(check, STUB_HTTPBIN_STATUS="503")
    # 403: the proxy refused the request. 000: no answer arrived, because the proxy
    # refused the connection or the service did not respond.
    assert not stub_env(check, STUB_HTTPBIN_STATUS="000")
    assert not stub_env(check, STUB_HTTPBIN_STATUS="403")
    assert not stub_env(check, STUB_HTTPBIN_STATUS="")


UNANSWERED = [
    {
        **HEALTHY_STATUS,
        "inferenceHealth": {"ok": False, "probed": True, "failureLabel": "unhealthy"},
    },
    # "Degraded": NVIDIA's service was unavailable, so nothing was verified.
    {**HEALTHY_STATUS, "inferenceHealth": {"ok": True, "probed": False, "degraded": True}},
    # A status that sent no model request proves nothing.
    {**HEALTHY_STATUS, "inferenceHealth": {"ok": True, "probed": False}},
    {**HEALTHY_STATUS, "inferenceHealth": None},
    {**HEALTHY_STATUS, "inferenceHealth": "not an object"},
    # NemoClaw found the route reachable but sent no model request down it.
    {**HEALTHY_STATUS, "inferenceHealth": {"ok": True, "probed": True, "okLabel": "reachable"}},
    {"found": False, "inferenceHealth": None},
    "not a status report",
]


def _onboarded(*names, tier=None) -> dict:
    """NemoClaw's list of sandboxes after onboarding, with the policy tier it recorded."""
    rows = {name: {"name": name, "createdAt": "2026-11-01T00:00:00Z"} for name in names}
    if tier is not None:
        chosen = {"schemaVersion": 1, "source": "verified_selection", "tier": tier}
        rows[names[0]]["appliedPolicySelection"] = chosen
    return {"sandboxes": rows, "defaultSandbox": names[0] if names else None}


def _session(status="complete", *, name="agent", resumable=None) -> dict:
    """NemoClaw's note of its last onboarding run: the fields `claw setup-check` reads.

    A run that is still going, or stopped part way, can be resumed unless told otherwise.
    """
    if resumable is None:
        resumable = status in ("in_progress", "failed")
    return {"sandboxName": name, "status": status, "resumable": resumable, "steps": {}}


def test_setup_check_needs_a_ready_sandbox_and_a_model_that_answers(stub_env):
    (check,) = LESSONS["setup"].checks
    # The helper that knows what onboarding can leave wrong goes first.
    commands = [line for line in check.command.splitlines() if not line.startswith("set ")]
    assert commands[0] == "claw setup-check || exit 1"

    # On a pass that helper says nothing: the page shows what the model check found.
    answered = "a model answered through the sandbox route"
    assert stub_env(check, STUB_SANDBOXES="agent:Ready")
    assert stub_env.said.startswith(answered) and stub_env.said.count("\n") == 1
    # What the wizard records when the learner presses Enter at Policy tier.
    balanced = _onboarded("agent", tier="balanced")
    finished = _session("complete")
    assert stub_env(check, registry=balanced, session=finished, STUB_SANDBOXES="agent:Ready")
    assert stub_env.said.startswith(answered)

    assert not stub_env(check, STUB_SANDBOXES="agent:Pending")
    assert stub_env.said == "The agent sandbox is not Ready yet.\n"
    for status in UNANSWERED:
        assert not stub_env(check, status=status, STUB_SANDBOXES="agent:Ready"), status


def test_setup_check_says_what_onboarding_left_wrong_and_what_to_run(stub_env):
    """The check's first line is `claw setup-check`: its message is the one the page shows."""
    (check,) = LESSONS["setup"].checks

    def said(**state) -> str:
        assert not stub_env(check, **state)
        # One paragraph, and the check stopped there: nothing after its first line ran.
        assert stub_env.said.count("\n") == 1, stub_env.said
        return stub_env.said

    # No sandbox: the wizard never started, or it stopped before it built one.
    missing = said()
    assert missing.startswith("There is no sandbox yet. If the wizard is still running")
    assert missing.endswith("If it is not, press Run in shell in step 2.\n")
    interrupted = said(session=_session("in_progress", name=None))
    assert interrupted.endswith("If it stopped, run `nemoclaw onboard --resume` there.\n")

    # The page was left at `Policy tier`: the sandbox is Ready and a model answers, and
    # the wizard has not applied its policy yet.
    waiting = said(session=_session("in_progress"), STUB_SANDBOXES="agent:Ready")
    assert waiting.startswith("The wizard has not finished with this sandbox.")
    assert "run `nemoclaw onboard --resume` there" in waiting

    # The learner typed another name at `Sandbox name`.
    renamed = said(registry=_onboarded("my-assistant"), STUB_SANDBOXES="my-assistant:Ready")
    assert renamed.startswith(
        "There is no sandbox named agent, but NemoClaw has one named my-assistant."
    )
    assert "`nemoclaw my-assistant destroy --yes`, then `nemoclaw onboard --fresh`" in renamed

    # The learner moved the tick at `Policy tier`. The sandbox is Ready and a model
    # answers, and the later lessons would still not behave the way they describe.
    opened = said(registry=_onboarded("agent", tier="open"), STUB_SANDBOXES="agent:Ready")
    assert opened.startswith("The sandbox was onboarded with the Open policy tier.")
    assert "run `nemoclaw agent destroy --yes` in the terminal" in opened

    assert said(STUB_FAIL="1").startswith("Could not list the sandboxes: gateway down. If the")


def test_policy_lesson_inference_check(stub_env):
    check = next(c for c in LESSONS["sandbox-policies"].checks if "placeholder" in c.task)

    assert stub_env(check)
    # A sandbox that holds no credential variable at all is fine too.
    assert stub_env(check, STUB_SANDBOX_KEY="")
    assert not stub_env(check, STUB_OPENAI_REACHABLE="1")
    assert not stub_env(check, STUB_MODELS_STATUS="403")
    assert not stub_env(check, STUB_SANDBOX_KEY="nvapi-" + "LeakedKeyForTests0123456789")
    for status in UNANSWERED:
        assert not stub_env(check, status=status), status


def test_no_lesson_still_proves_inference_the_old_way():
    """NemoClaw no longer routes hosted NVIDIA inference through inference.local."""
    for slug, lesson in LESSONS.items():
        for check in lesson.checks:
            assert "inference.local" not in check.command, slug
            assert "openshell:resolve:env:NVIDIA_API_KEY" not in check.command, slug
        for block in _RUNNABLE_FENCE.findall(_source(slug)):
            assert "inference.local" not in block, slug
            assert "--nvidia-provider" not in block, slug
            # OpenShell caps sandbox names at 19 characters.
            for name in re.findall(r"(?:sandbox create --name|sandbox-create) (\S+)", block):
                assert len(name) <= 19, f"{slug}: sandbox name {name!r} is too long"


def test_inference_check_command(stub_env, tmp_path, monkeypatch, capsys):
    stub_env(LESSONS["setup"].checks[0])  # writes the stand-ins and a healthy report
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUB_STATUS", str(tmp_path / "status.json"))

    assert lab.main(["inference-check", "agent"]) == 0
    answered = capsys.readouterr().out
    assert "a model answered through the sandbox route" in answered
    assert "provider nvidia-prod, model nvidia/example-model" in answered

    (tmp_path / "status.json").write_text(json.dumps(UNANSWERED[0]), encoding="utf-8")
    assert lab.main(["inference-check"]) == 1
    assert "failing: unhealthy" in capsys.readouterr().err

    (tmp_path / "status.json").write_text(json.dumps({"found": False}), encoding="utf-8")
    assert lab.main(["inference-check", "agent"]) == 1
    assert "NemoClaw has no sandbox named agent" in capsys.readouterr().err


BUSY_STATUS = {**HEALTHY_STATUS, "inferenceHealth": None, "inferenceProbeSuppressed": True}


def test_inference_check_asks_again_while_another_nemoclaw_command_holds_the_host(monkeypatch):
    reports = [BUSY_STATUS, BUSY_STATUS, HEALTHY_STATUS]
    monkeypatch.setattr(lab, "_status_report", lambda sandbox, timeout: reports.pop(0))
    monkeypatch.setattr(lab.time, "sleep", lambda seconds: None)

    healthy, message = lab.inference_report("agent")
    assert healthy and "a model answered through the sandbox route" in message
    assert not reports

    # Still busy when the wait runs out: say so, and do not call the sandbox broken.
    monkeypatch.setattr(lab, "_status_report", lambda sandbox, timeout: BUSY_STATUS)
    monkeypatch.setattr(lab, "BUSY_WAIT_SECONDS", 0.0)
    healthy, message = lab.inference_report("agent")
    assert not healthy and message.startswith("busy: another nemoclaw command")


def test_inference_check_reports_a_slow_model_in_its_own_words(monkeypatch):
    def too_slow(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(lab.subprocess, "run", too_slow)
    healthy, message = lab.inference_report("agent", timeout=7)
    assert not healthy and message.startswith("slow: NemoClaw did not finish its model request")
    assert "within 7 seconds" in message
    # The default leaves the site room to show this message before it stops a check.
    assert lab.INFERENCE_CHECK_TIMEOUT < Config.__dataclass_fields__["check_timeout"].default


def _status_printed(monkeypatch, stdout="", stderr=""):
    done = subprocess.CompletedProcess([], 1, stdout=stdout, stderr=stderr)
    monkeypatch.setattr(lab.subprocess, "run", lambda command, **kwargs: done)
    return lab.inference_report("agent", timeout=5)


def test_inference_check_reports_nemoclaws_own_error_when_status_fails(monkeypatch):
    # A command that fails prints its error as JSON, which is not a status report.
    said = "The sandbox gateway did not answer."
    for printed in ({"error": {"message": said}}, {"error": said}):
        healthy, message = _status_printed(monkeypatch, stdout=json.dumps(printed))
        assert not healthy and message.startswith("unreadable:") and said in message

    assert _status_printed(monkeypatch, stdout=json.dumps({"error": {}})) == (
        False,
        "unreadable: `nemoclaw agent status --json` reported no status",
    )

    # Or it says why on stderr and prints no JSON at all. The last line is the reason.
    healthy, message = _status_printed(
        monkeypatch, stderr=f"\x1b[31mError:\x1b[0m something broke\n  {said}\n\n"
    )
    assert not healthy and message.endswith(f"did not return a report: {said}")
    assert "something broke" not in message and "\x1b" not in message


def test_inference_check_treats_a_status_refused_for_a_busy_host_as_busy(monkeypatch):
    # NemoClaw refuses a status outright while another of its commands holds the host.
    refused = (
        "Another NemoClaw lifecycle operation is in progress on this host. "
        "Wait for it to finish, then retry status."
    )
    monkeypatch.setattr(lab.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(lab, "BUSY_WAIT_SECONDS", 0.0)

    for printed in (
        {"stderr": f"Error: {refused}\n    at run (status.js:1:1)\n"},
        {"stdout": json.dumps({"error": {"message": refused}})},
    ):
        healthy, message = _status_printed(monkeypatch, **printed)
        assert not healthy and message.startswith("busy: another nemoclaw command"), printed

    # It asks again, and a later answer counts.
    replies = [lab.HOST_BUSY, lab.HOST_BUSY, HEALTHY_STATUS]
    monkeypatch.setattr(lab, "BUSY_WAIT_SECONDS", 45.0)
    monkeypatch.setattr(lab, "_status_report", lambda sandbox, timeout: replies.pop(0))
    healthy, message = lab.inference_report("agent")
    assert healthy and not replies


@pytest.fixture
def running_setup(tmp_path):
    """A stand-in setup.sh that is still running, and a pid file that names it."""
    script = tmp_path / "setup.sh"
    script.write_text("#!/usr/bin/env bash\nsleep 60\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    process = subprocess.Popen([str(script)], stdin=subprocess.DEVNULL, start_new_session=True)
    pid_file = tmp_path / "setup.pid"
    pid_file.write_text(str(process.pid), encoding="utf-8")
    try:
        yield pid_file
    finally:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def test_inference_check_stays_away_while_setup_is_running(
    running_setup, tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(lab, "_setup_paths", lambda: (tmp_path / "setup.log", running_setup))
    asked = []
    monkeypatch.setattr(
        lab, "inference_report", lambda sandbox, timeout: asked.append(timeout) or (True, "ok")
    )

    assert lab.main(["inference-check", "agent"]) == 1
    assert "Setup is still running" in capsys.readouterr().err and not asked
    assert running_setup.exists()
    # setup.sh's own last step is the one caller that may go ahead.
    assert lab.main(["inference-check", "agent", "--timeout", "300", "--during-setup"]) == 0
    assert asked == [300.0]


def test_a_setup_pid_file_left_behind_does_not_block_checks(tmp_path, monkeypatch):
    """Stopping the setup cell leaves the file, and its process id is reused in time."""
    pid_file = tmp_path / "setup.pid"
    monkeypatch.setattr(lab, "_setup_paths", lambda: (tmp_path / "setup.log", pid_file))
    monkeypatch.setattr(lab, "inference_report", lambda sandbox, timeout: (True, "ok"))

    # This test process is alive, but it is not a setup.sh.
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    assert lab.main(["inference-check", "agent"]) == 0
    assert not pid_file.exists()

    ended = subprocess.Popen(["true"])
    ended.wait()
    pid_file.write_text(str(ended.pid), encoding="utf-8")
    assert lab._running_setup_pid(pid_file) is None
    assert not pid_file.exists()


def test_a_setup_that_starts_while_an_old_pid_file_is_checked_keeps_its_file(
    running_setup, tmp_path, monkeypatch
):
    """The file is removed only if it still names the process that was found stale."""
    stale = tmp_path / "stale.pid"
    stale.write_text(str(os.getpid()), encoding="utf-8")
    real_run = subprocess.run

    def new_setup_starts_meanwhile(command, **kwargs):
        listed = real_run(command, **kwargs)
        if stale.read_text(encoding="utf-8") == str(os.getpid()):
            stale.write_text(running_setup.read_text(encoding="utf-8"), encoding="utf-8")
        return listed

    monkeypatch.setattr(lab.subprocess, "run", new_setup_starts_meanwhile)

    assert lab._running_setup_pid(stale) == int(running_setup.read_text(encoding="utf-8"))
    assert stale.exists()


def test_a_setup_pid_file_is_believed_when_ps_cannot_say(tmp_path, monkeypatch):
    pid_file = tmp_path / "setup.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    refused = subprocess.CompletedProcess([], 1, stdout="", stderr="ps: not permitted")
    monkeypatch.setattr(lab.subprocess, "run", lambda command, **kwargs: refused)
    assert lab._running_setup_pid(pid_file) == os.getpid()

    def missing(command, **kwargs):
        raise FileNotFoundError("ps")

    monkeypatch.setattr(lab.subprocess, "run", missing)
    assert lab._running_setup_pid(pid_file) == os.getpid()
    assert pid_file.exists()


# ---- claw -------------------------------------------------------------------

FS_SOLUTION = {
    "version": 1,
    "filesystem_policy": {
        "include_workdir": False,
        "read_only": ["/usr", "/sandbox/reference"],
        "read_write": ["/sandbox/work"],
    },
    "landlock": {"compatibility": "best_effort"},
}


def test_fs_exercise_solution_in_the_lesson_passes_the_grader():
    solution = re.search(r"^```solution\n(.*?)^```", _source("sandbox-policies"), re.M | re.S)
    assert lab.fs_policy_errors(yaml.safe_load(solution.group(1))) == []
    assert lab.fs_policy_errors(FS_SOLUTION) == []


def test_fs_exercise_starter_in_the_lesson_fails_the_grader():
    starter = re.search(
        r"cat > fs-exercise\.policy\.yaml <<'EOF'\n(.*?)^EOF",
        _source("sandbox-policies"),
        re.M | re.S,
    )
    assert lab.fs_policy_errors(yaml.safe_load(starter.group(1)))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda p: p["filesystem_policy"].update(include_workdir=True), "include_workdir"),
        (lambda p: p["filesystem_policy"].update(read_write=["/sandbox"]), "broad write access"),
        (lambda p: p["filesystem_policy"]["read_only"].append("/etc"), "read_only must contain"),
        (lambda p: p["filesystem_policy"].update(read_write=["/usr"]), "must not overlap"),
        (lambda p: p.update(landlock={}), "best_effort"),
        (lambda p: p.update(version=2), "version"),
    ],
)
def test_fs_exercise_grader_rejects_each_mistake(change, expected):
    policy = yaml.safe_load(yaml.safe_dump(FS_SOLUTION))
    change(policy)
    assert any(expected in error for error in lab.fs_policy_errors(policy))


def test_fs_exercise_grader_rejects_non_mappings():
    assert lab.fs_policy_errors(["not", "a", "mapping"]) == ["the policy must be a YAML mapping"]


def test_check_fs_policy_command(tmp_path, capsys):
    good = tmp_path / "good.yaml"
    good.write_text(yaml.safe_dump(FS_SOLUTION), encoding="utf-8")
    assert lab.main(["check-fs-policy", str(good)]) == 0
    assert "FILESYSTEM_POLICY_EXERCISE_OK" in capsys.readouterr().out
    assert lab.main(["check-fs-policy", str(tmp_path / "missing.yaml")]) == 1


def test_sandbox_create_refuses_an_existing_name(tmp_path, monkeypatch, capsys):
    stub = tmp_path / "openshell"
    stub.write_text(OPENSHELL_STUB, encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUB_SANDBOXES", "agent:Ready policy-lab:Ready")
    policy = tmp_path / "p.yaml"
    policy.write_text("version: 1\n", encoding="utf-8")

    assert lab.main(["sandbox-create", "policy-lab", "--policy", str(policy)]) == 1
    assert "already exists" in capsys.readouterr().err
    assert lab.main(["sandbox-create", "new-lab", "--policy", str(tmp_path / "nope.yaml")]) == 1


# What the real CLI prints: a bold header and a coloured phase, even when piped.
COLOURED_OPENSHELL_STUB = r"""#!/usr/bin/env bash
case "$1 $2" in
  "sandbox create") printf '%s\n' "$*" > "$STUB_DIR/create-args"; touch "$STUB_DIR/created" ;;
  "sandbox list")
    printf '\033[1mNAME\033[0m  \033[1mCREATED\033[0m  \033[1mPHASE\033[0m\n'
    printf 'agent  1m  \033[32mReady\033[39m\n'
    phase="${STUB_PHASE:-Ready}"
    [ -f "$STUB_DIR/created" ] && printf 'new-lab  1s  \033[32m%s\033[39m\n' "$phase" ;;
  "sandbox exec") echo ok ;;
esac
exit 0
"""


@pytest.fixture
def coloured_openshell(tmp_path, monkeypatch):
    stub = tmp_path / "openshell"
    stub.write_text(COLOURED_OPENSHELL_STUB, encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUB_DIR", str(tmp_path))
    policy = tmp_path / "p.yaml"
    policy.write_text("version: 1\n", encoding="utf-8")
    return tmp_path, policy


def test_sandbox_create_reads_coloured_tables_and_keeps_the_sandbox_running(
    coloured_openshell, capfd
):
    folder, policy = coloured_openshell

    assert lab.main(["sandbox-create", "new-lab", "--policy", str(policy), "--timeout", "20"]) == 0

    assert "is Ready and accepts commands" in capfd.readouterr().out
    created_with = (folder / "create-args").read_text(encoding="utf-8").split()
    assert created_with[:4] == ["sandbox", "create", "--name", "new-lab"]
    # The sandbox's main process must outlive the command, so none is given: a one-shot
    # command such as `true` would end the sandbox as soon as it exited.
    assert "--detach" in created_with and "--" not in created_with
    assert "true" not in created_with


def test_sandbox_create_reports_a_sandbox_that_ends_in_error(
    coloured_openshell, monkeypatch, capfd
):
    _, policy = coloured_openshell
    monkeypatch.setenv("STUB_PHASE", "Error")

    assert lab.main(["sandbox-create", "new-lab", "--policy", str(policy), "--timeout", "20"]) == 1
    assert "went to the Error phase" in capfd.readouterr().err


# A stand-in openshell whose new-lab sandbox changes phase. Each `sandbox list` shows the
# next line of $STUB_DIR/phases, then keeps showing the last one; "absent" leaves new-lab
# out of the list. `create` and `delete` are only recorded.
PHASED_OPENSHELL_STUB = r"""#!/usr/bin/env bash
case "$1 $2" in
  "sandbox create" | "sandbox delete") echo "$2" >> "$STUB_DIR/calls" ;;
  "sandbox list")
    lists=$(($(cat "$STUB_DIR/lists" 2>/dev/null || echo 0) + 1))
    echo "$lists" > "$STUB_DIR/lists"
    phase=$(sed -n "${lists}p" "$STUB_DIR/phases")
    [ -n "$phase" ] || phase=$(tail -n 1 "$STUB_DIR/phases")
    echo "NAME NAMESPACE CREATED PHASE"
    echo "agent default 1m Ready"
    [ "$phase" = absent ] || echo "new-lab default 1s $phase" ;;
  "sandbox exec") echo ok ;;
esac
exit 0
"""


class _Clock:
    """Stands in for the time module in web.lab: a sleep moves the clock and nothing waits."""

    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class _SlowHost:
    """A host where `openshell sandbox create` outlasts the time it is given."""

    def __init__(self, folder: Path):
        self.folder = folder

    def create(self, *phases: str) -> int:
        """Run `claw sandbox-create new-lab` while new-lab shows these phases in turn."""
        (self.folder / "phases").write_text("\n".join(phases) + "\n", encoding="utf-8")
        policy = self.folder / "p.yaml"
        policy.write_text("version: 1\n", encoding="utf-8")
        return lab.main(["sandbox-create", "new-lab", "--policy", str(policy), "--timeout", "20"])

    @property
    def changes(self) -> list[str]:
        """The `sandbox create` and `sandbox delete` calls openshell received."""
        calls = self.folder / "calls"
        return calls.read_text(encoding="utf-8").split() if calls.exists() else []

    @property
    def listings(self) -> int:
        return int((self.folder / "lists").read_text(encoding="utf-8"))


@pytest.fixture
def slow_host(tmp_path, monkeypatch):
    stub = tmp_path / "openshell"
    stub.write_text(PHASED_OPENSHELL_STUB, encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUB_DIR", str(tmp_path))
    clock = _Clock()
    monkeypatch.setattr(lab, "time", clock)
    real_run = subprocess.run

    def create_outlasts_its_timeout(command, **kwargs):
        if command[:3] != ["openshell", "sandbox", "create"]:
            return real_run(command, **kwargs)
        real_run(command, **kwargs)  # the stand-in records the call
        clock.now += kwargs["timeout"]
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(lab.subprocess, "run", create_outlasts_its_timeout)
    return _SlowHost(tmp_path)


def test_sandbox_create_keeps_waiting_when_the_first_image_pull_outlasts_the_create_command(
    slow_host, capsys
):
    assert slow_host.create("absent", "Provisioning", "Provisioning", "Ready") == 0

    said = capsys.readouterr().out
    assert "Still creating new-lab after 20 seconds" in said and "image to download" in said
    assert "Sandbox new-lab is Ready and accepts commands." in said
    assert slow_host.changes == ["create"]


def test_sandbox_create_reports_error_after_the_create_command_timed_out(slow_host, capsys):
    assert slow_host.create("absent", "Provisioning", "Error") == 1

    said = capsys.readouterr().err
    assert "went to the Error phase" in said and "openshell sandbox delete new-lab" in said
    # It says how to delete the sandbox. It does not delete it.
    assert slow_host.changes == ["create"]


def test_sandbox_create_gives_the_wait_its_own_time_and_says_to_run_the_step_again(
    slow_host, capsys
):
    assert slow_host.create("absent", "Provisioning") == 1

    said = capsys.readouterr().err
    assert "did not become Ready within 20s" in said and "Run this step again" in said
    # The create command used up its 20 seconds. The wait after it gets 20 of its own:
    # one look for the name before creating, then one every two seconds.
    assert slow_host.listings == 11


def test_sandbox_create_run_again_waits_for_a_sandbox_that_is_still_starting(slow_host, capsys):
    assert slow_host.create("Provisioning", "Provisioning", "Ready") == 0

    said = capsys.readouterr().out
    assert "already exists in the Provisioning phase" in said
    assert "Sandbox new-lab is Ready and accepts commands." in said
    assert slow_host.changes == []  # nothing created, nothing replaced


@pytest.mark.parametrize("phase", ["Ready", "Error"])
def test_sandbox_create_run_again_refuses_a_sandbox_that_is_ready_or_in_error(
    slow_host, capsys, phase
):
    """It cannot tell that the sandbox came from this policy file, so it does not say so."""
    assert slow_host.create(phase) == 1

    said = capsys.readouterr()
    assert "Sandbox 'new-lab' already exists. Delete it yourself if it is yours" in said.err
    assert "openshell sandbox delete new-lab" in said.err
    assert "Ready and accepts commands" not in said.out
    assert slow_host.changes == []
    assert slow_host.listings == 1  # refused at once, without waiting


def test_sandbox_create_stops_waiting_for_a_sandbox_that_is_deleted_meanwhile(slow_host, capsys):
    assert slow_host.create("Deleting", "Deleting", "absent") == 1

    assert "no longer listed" in capsys.readouterr().err
    assert slow_host.changes == []
    assert slow_host.listings == 3


def test_policy_add_rejects_a_file_without_entries(tmp_path, capsys):
    empty = tmp_path / "empty.yaml"
    empty.write_text("network_policies: {}\n", encoding="utf-8")
    assert lab.main(["policy-add", "policy-lab", str(empty)]) == 1
    assert "no network policy entries" in capsys.readouterr().err


def _no_openshell(args, **kwargs):
    raise AssertionError(f"openshell was run for a file that cannot be applied: {args}")


def test_policy_add_reports_a_file_that_is_not_yaml(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("shared.utils.policies.subprocess.run", _no_openshell)
    broken = tmp_path / "httpbin.policy.yaml"
    # The lesson's file with one line indented wrongly, as an edit in the cell can leave it.
    broken.write_text(
        "network_policies:\n  httpbin:\n    endpoints:\n      - host: httpbin.org\n     port: 1\n",
        encoding="utf-8",
    )

    assert lab.main(["policy-add", "policy-lab", str(broken)]) == 1
    said = capsys.readouterr()
    assert said.err.startswith(f"{broken} is not valid YAML: ")
    assert "Traceback" not in said.err and said.out == ""


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("network_policies:\n  httpbin:\n", "entry 'httpbin' must be a dictionary"),
        ("httpbin:\n  - host: httpbin.org\n", "entry 'httpbin' must be a dictionary"),
        ("httpbin:\n  since: 2026-01-01\n", "unsupported value type date"),
    ],
)
def test_policy_add_reports_an_entry_of_the_wrong_shape(
    tmp_path, monkeypatch, capsys, text, reason
):
    monkeypatch.setattr("shared.utils.policies.subprocess.run", _no_openshell)
    wrong = tmp_path / "httpbin.policy.yaml"
    wrong.write_text(text, encoding="utf-8")

    assert lab.main(["policy-add", "policy-lab", str(wrong)]) == 1
    said = capsys.readouterr()
    assert said.err.startswith(f"{wrong}: ") and reason in said.err
    assert "Traceback" not in said.err and said.out == ""


def test_policy_add_shows_the_openshell_command_it_runs(tmp_path, monkeypatch, capsys):
    """The lesson says the cell's output starts with the exact command."""
    entry = {
        "endpoints": [
            {
                "host": "httpbin.org",
                "port": 443,
                "protocol": "rest",
                "enforcement": "enforce",
                "access": "read-only",
            }
        ],
        "binaries": [{"path": "/usr/bin/curl"}],
    }
    wanted = tmp_path / "httpbin.policy.yaml"
    wanted.write_text(yaml.safe_dump({"network_policies": {"httpbin": entry}}), encoding="utf-8")
    held = {"existing": {"name": "existing", "endpoints": [{"host": "example.com", "port": 443}]}}
    ran = []

    def openshell(args, **kwargs):
        """Stand-in for the gateway: it keeps the sandbox's network entries in ``held``."""
        ran.append(args)
        if args[:3] == ["openshell", "policy", "update"]:
            held["httpbin"] = {"name": "httpbin", **entry}
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="Policy v2 loaded\n")
        assert args == ["openshell", "policy", "get", "policy-lab", "--base"]
        policy = yaml.safe_dump({"version": 1, "network_policies": held}, sort_keys=False)
        return subprocess.CompletedProcess(args, 0, stdout=f"Version: 1\n---\n{policy}", stderr="")

    monkeypatch.setattr("shared.utils.policies.subprocess.run", openshell)

    assert lab.main(["policy-add", "policy-lab", str(wanted)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "$ openshell policy update policy-lab --add-endpoint "
        "httpbin.org:443:read-only:rest:enforce --rule-name httpbin --binary /usr/bin/curl "
        "--wait --timeout 30",
        "Policy v2 loaded",
        "Added to policy-lab: httpbin",
        "Network policies now: existing, httpbin",
    ]
    assert [args[2] for args in ran] == ["get", "update", "get"]


def test_claw_launcher_runs_from_any_directory(tmp_path):
    result = subprocess.run(
        [str(REPO_ROOT / "web" / "bin" / "claw"), "--help"],
        cwd=tmp_path,
        env={**os.environ, "CLAW_PYTHON": os.sys.executable, "CLAW_COURSE_DIR": str(REPO_ROOT)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "sandbox-create" in result.stdout


def test_claw_launcher_runs_python_unbuffered(tmp_path):
    """A cell shows each line as it is printed, and a stopped cell loses none of them."""
    result = subprocess.run(
        [str(REPO_ROOT / "web" / "bin" / "claw"), "sandbox-create"],
        cwd=tmp_path,
        env={**os.environ, "CLAW_PYTHON": "/bin/echo", "CLAW_COURSE_DIR": str(REPO_ROOT)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.stdout.split() == ["-u", "-m", "web.lab", "sandbox-create"]


# ---- claw setup -------------------------------------------------------------

FAKE_KEY = "nvapi-" + "T3stOnlyKeyValue0123456789"
FAKE_SETUP = """#!/usr/bin/env bash
echo "KEY_LENGTH=${#NVIDIA_API_KEY}"
echo "ARGS=$#"
echo "Setup complete."
"""


class _Terminal:
    def isatty(self):
        return True


class _Pipe:
    def isatty(self):
        return False


@pytest.fixture
def setup_env(tmp_path, monkeypatch):
    course = tmp_path / "course"
    course.mkdir()
    script = course / "setup.sh"
    script.write_text(FAKE_SETUP, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAW_COURSE_DIR", str(course))
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.setattr(lab, "course_is_set_up", lambda: False)
    monkeypatch.setattr(lab.sys, "stdin", _Terminal())
    return tmp_path


def test_setup_passes_the_key_only_through_the_environment(setup_env, monkeypatch, capsys):
    monkeypatch.setattr(lab.getpass, "getpass", lambda prompt: f"  {FAKE_KEY}\n")

    assert lab.main(["setup"]) == 0

    output = capsys.readouterr().out
    assert f"KEY_LENGTH={len(FAKE_KEY)}" in output
    assert "ARGS=0" in output
    assert "Setup complete." in output
    assert FAKE_KEY not in output
    assert FAKE_KEY not in (setup_env / "claw-setup.log").read_text(encoding="utf-8")
    assert not (setup_env / ".claw-setup.pid").exists()
    assert "NVIDIA_API_KEY" not in os.environ


def test_setup_rejects_a_value_that_is_not_a_key(setup_env, monkeypatch, capsys):
    monkeypatch.setattr(lab.getpass, "getpass", lambda prompt: "not-a-key")
    monkeypatch.setattr(lab.subprocess, "Popen", lambda *a, **k: pytest.fail("setup.sh started"))

    assert lab.main(["setup"]) == 1
    assert "does not look like an API key" in capsys.readouterr().out
    assert not (setup_env / "claw-setup.log").exists()


def test_setup_does_nothing_when_the_course_is_already_set_up(setup_env, monkeypatch, capsys):
    monkeypatch.setattr(lab, "course_is_set_up", lambda: True)
    monkeypatch.setattr(lab.getpass, "getpass", lambda prompt: pytest.fail("asked for a key"))

    assert lab.main(["setup"]) == 0
    assert "Already set up" in capsys.readouterr().out


def test_setup_force_reruns_even_when_already_set_up(setup_env, monkeypatch, capsys):
    monkeypatch.setattr(lab, "course_is_set_up", lambda: True)
    monkeypatch.setattr(lab.getpass, "getpass", lambda prompt: FAKE_KEY)

    assert lab.main(["setup", "--force"]) == 0
    assert "Setup complete." in capsys.readouterr().out


def test_setup_reports_a_failed_run(setup_env, monkeypatch, capsys):
    script = setup_env / "course" / "setup.sh"
    script.write_text("#!/usr/bin/env bash\necho boom\nexit 7\n", encoding="utf-8")
    monkeypatch.setattr(lab.getpass, "getpass", lambda prompt: FAKE_KEY)

    assert lab.main(["setup"]) == 7
    assert "boom" in capsys.readouterr().out


def test_setup_shows_how_a_failed_run_ended_before_it_starts_over(setup_env, monkeypatch, capsys):
    log = setup_env / "claw-setup.log"
    log.write_text("[3/8] Configuring inference provider\nboom\n", encoding="utf-8")
    monkeypatch.setattr(lab.getpass, "getpass", lambda prompt: FAKE_KEY)

    assert lab.main(["setup"]) == 0

    output = capsys.readouterr().out
    assert "The previous setup run did not finish" in output
    # The new run replaces the log, so the old ending is printed first.
    assert output.index("boom") < output.index("Setup started.") < output.index("Setup complete.")
    assert "boom" not in log.read_text(encoding="utf-8")


def test_setup_does_not_call_a_failed_run_set_up_because_the_sandbox_exists(
    setup_env, monkeypatch, capsys
):
    log = setup_env / "claw-setup.log"
    log.write_text("Proving first inference\nFirst inference failed\n", encoding="utf-8")
    monkeypatch.setattr(lab, "course_is_set_up", lambda: True)
    monkeypatch.setattr(lab.getpass, "getpass", lambda prompt: pytest.fail("asked for a key"))
    monkeypatch.setattr(lab.subprocess, "Popen", lambda *a, **k: pytest.fail("setup.sh started"))

    assert lab.main(["setup"]) == 1

    output = capsys.readouterr().out
    assert "Already set up" not in output
    assert "the last setup run did not finish" in output
    assert "First inference failed" in output
    assert "claw setup --force" in output
    # Looking does not change the log.
    assert "First inference failed" in log.read_text(encoding="utf-8")

    # Once a run has reached the end, the same cell says so again.
    log.write_text("Proving first inference\nSetup complete.\nTo chat ...\n", encoding="utf-8")
    assert lab.main(["setup"]) == 0
    assert "Already set up" in capsys.readouterr().out


def test_setup_in_a_cell_asks_for_the_key_to_be_saved_first(setup_env, monkeypatch, capsys):
    monkeypatch.setattr(lab.sys, "stdin", _Pipe())
    monkeypatch.setattr(lab.subprocess, "Popen", lambda *a, **k: pytest.fail("setup.sh started"))

    assert lab.main(["setup"]) == 1
    assert "Save your key in the box above" in capsys.readouterr().out


def test_setup_in_a_cell_uses_the_key_the_page_supplied(setup_env, monkeypatch, capsys):
    monkeypatch.setattr(lab.sys, "stdin", _Pipe())
    monkeypatch.setattr(lab.getpass, "getpass", lambda prompt: pytest.fail("asked for a key"))
    monkeypatch.setenv("NVIDIA_API_KEY", FAKE_KEY)

    assert lab.main(["setup"]) == 0

    output = capsys.readouterr().out
    assert f"KEY_LENGTH={len(FAKE_KEY)}" in output and "Setup complete." in output
    assert FAKE_KEY not in output
    assert FAKE_KEY not in (setup_env / "claw-setup.log").read_text(encoding="utf-8")


def test_setup_in_a_cell_rejects_a_malformed_key(setup_env, monkeypatch, capsys):
    monkeypatch.setattr(lab.sys, "stdin", _Pipe())
    monkeypatch.setattr(lab.subprocess, "Popen", lambda *a, **k: pytest.fail("setup.sh started"))
    monkeypatch.setenv("NVIDIA_API_KEY", "not-a-key")

    assert lab.main(["setup"]) == 1
    assert "does not look like an API key" in capsys.readouterr().out


# ---- claw setup --prepare ---------------------------------------------------
# The Setup lesson's first cell. The learner runs NemoClaw's installer afterwards and
# gives its wizard the key, so this run gets no key and installs nothing.

FAKE_PREPARE = """#!/usr/bin/env bash
{
  echo "ARGS=$*"
  echo "COUNT=$#"
  echo "KEY=${NVIDIA_API_KEY-not set}"
} > prepare-ran
echo "Ready for the installer."
exit "${FAKE_PREPARE_EXIT:-0}"
"""


@pytest.fixture
def prepare_env(setup_env, monkeypatch):
    """``setup_env`` with a setup.sh that records how it was started, in the course folder."""
    course = setup_env / "course"
    (course / "setup.sh").write_text(FAKE_PREPARE, encoding="utf-8")
    monkeypatch.delenv("FAKE_PREPARE_EXIT", raising=False)
    # The lesson hands its cells the key the learner saved. A cell has no terminal.
    monkeypatch.setenv("NVIDIA_API_KEY", FAKE_KEY)
    monkeypatch.setattr(lab.sys, "stdin", _Pipe())
    monkeypatch.setattr(lab.getpass, "getpass", lambda prompt: pytest.fail("asked for a key"))
    return course


def _left_behind(home: Path) -> list[str]:
    """The files a full `claw setup` run writes in the home directory."""
    return [name for name in ("claw-setup.log", ".claw-setup.pid") if (home / name).exists()]


def test_setup_prepare_runs_setup_sh_in_the_cell_without_the_key(
    prepare_env, setup_env, monkeypatch, capfd
):
    started = []
    real_run = subprocess.run

    def run(command, **options):
        started.append((command, options))
        return real_run(command, **options)

    monkeypatch.setattr(lab.subprocess, "run", run)

    assert lab.main(["setup", "--prepare"]) == 0

    # One argument, and no key, though the cell itself was given one.
    assert (prepare_env / "prepare-ran").read_text(encoding="utf-8").splitlines() == [
        "ARGS=--prepare",
        "COUNT=1",
        "KEY=not set",
    ]
    ((command, options),) = started
    assert command == [str(prepare_env / "setup.sh"), "--prepare"]
    assert options["cwd"] == prepare_env
    assert "NVIDIA_API_KEY" not in options["env"] and options["env"]["HOME"] == str(setup_env)
    assert os.environ["NVIDIA_API_KEY"] == FAKE_KEY, "only the copy for setup.sh loses the key"
    # It cannot wait for typing, and what it prints goes straight to the cell.
    assert options["stdin"] is subprocess.DEVNULL
    assert not {"stdout", "stderr", "capture_output"} & set(options)
    printed = capfd.readouterr()
    assert printed.out == "Ready for the installer.\n"
    assert FAKE_KEY not in printed.out + printed.err
    # Nothing for a later `claw setup` to mistake for a run of its own.
    assert _left_behind(setup_env) == []


def test_setup_prepare_returns_what_setup_sh_returned(prepare_env, setup_env, monkeypatch, capfd):
    monkeypatch.setenv("FAKE_PREPARE_EXIT", "3")

    assert lab.main(["setup", "--prepare"]) == 3
    assert (prepare_env / "prepare-ran").exists()
    assert _left_behind(setup_env) == []


def test_setup_prepare_does_nothing_when_the_course_is_already_set_up(
    prepare_env, setup_env, monkeypatch, capfd
):
    monkeypatch.setattr(lab, "course_is_set_up", lambda: True)
    # How an earlier full run ended is for `claw setup` to report, not for this cell.
    log = setup_env / "claw-setup.log"
    log.write_text("Proving first inference\nFirst inference failed\n", encoding="utf-8")

    assert lab.main(["setup", "--prepare"]) == 0

    assert capfd.readouterr().out == (
        "Already set up: the course sandbox exists. Go to step 3 and confirm it.\n"
    )
    assert not (prepare_env / "prepare-ran").exists(), "setup.sh was started"
    assert log.read_text(encoding="utf-8").endswith("First inference failed\n")


def test_setup_prepare_stays_out_of_the_way_of_a_setup_that_is_running(
    running_setup, prepare_env, setup_env, monkeypatch, capfd
):
    monkeypatch.setattr(lab, "_setup_paths", lambda: (setup_env / "claw-setup.log", running_setup))
    # The sandbox may exist by now. The run that is making it is still the thing to say.
    monkeypatch.setattr(lab, "course_is_set_up", lambda: True)

    assert lab.main(["setup", "--prepare"]) == 1

    assert capfd.readouterr().out == (
        "Setup is already running on this host. Run `claw setup` to watch it.\n"
    )
    assert not (prepare_env / "prepare-ran").exists(), "setup.sh was started"
    assert running_setup.exists()


def test_setup_prepare_and_force_are_refused_together(prepare_env, capsys):
    for arguments in (["setup", "--prepare", "--force"], ["setup", "--force", "--prepare"]):
        with pytest.raises(SystemExit) as refused:
            lab.main(arguments)
        assert refused.value.code == 2
        assert "not allowed with argument" in capsys.readouterr().err
    assert not (prepare_env / "prepare-ran").exists(), "setup.sh was started"

    help_text = " ".join(lab.build_parser().format_help().split())
    setup_help = " ".join(
        lab.build_parser()._subparsers._group_actions[0].choices["setup"].format_help().split()
    )
    assert "[--force | --prepare]" in setup_help
    assert (
        "check this host and get it ready for NemoClaw's installer; installs nothing" in setup_help
    )
    assert "check that onboarding left the sandbox this course uses" in help_text


# ---- claw setup-check -------------------------------------------------------
# The first line of the Setup lesson's check. It fails only for what it knows to be
# wrong, because a check that fails by mistake stops every learner in the room.

NO_SANDBOX_YET = (
    "There is no sandbox yet. If the wizard is still running in the terminal, finish it, "
    "then check again. If it is not, press Run in shell in step 2.\n"
)
NO_SANDBOX_AND_A_RUN_TO_RESUME = (
    "There is no sandbox yet. If the wizard is still running in the terminal, finish it, "
    "then check again. If it stopped, run `nemoclaw onboard --resume` there.\n"
)
WIZARD_NOT_FINISHED = (
    "The wizard has not finished with this sandbox. If it is still running in the "
    "terminal, answer its last questions and wait for `OpenClaw is ready`. If it "
    "stopped, run `nemoclaw onboard --resume` there.\n"
)
WIZARD_STOPPED = (
    "The wizard stopped before it finished this sandbox. To start over, run `nemoclaw "
    "agent destroy --yes` in the terminal, then `nemoclaw onboard --fresh`, and type "
    "agent as the sandbox name.\n"
)


@pytest.fixture
def onboarding(tmp_path, monkeypatch, capsys):
    """A host as onboarding may leave it: its own HOME, and a stand-in openshell on PATH.

    The call takes the sandboxes OpenShell lists, what NemoClaw's own list holds and
    what its note of the last onboarding run holds (each a mapping, the file's text or
    bytes, or None for no file), runs ``claw setup-check``, and returns its exit code and
    what it printed.
    """
    stub = tmp_path / "bin" / "openshell"
    stub.parent.mkdir()
    stub.write_text(OPENSHELL_STUB, encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("CLAW_SANDBOX", "agent")
    monkeypatch.delenv("STUB_FAIL", raising=False)
    registry_file = home / ".nemoclaw" / "sandboxes.json"
    session_file = registry_file.with_name("onboard-session.json")

    def check(listed="agent:Ready", registry=None, session=None) -> tuple[int, str]:
        monkeypatch.setenv("STUB_SANDBOXES", listed)
        for file, record in ((registry_file, registry), (session_file, session)):
            file.unlink(missing_ok=True)
            if record is not None:
                file.parent.mkdir(exist_ok=True)
                content = record if isinstance(record, str | bytes) else json.dumps(record)
                file.write_bytes(content if isinstance(content, bytes) else content.encode())
        code = lab.main(["setup-check"])
        printed = capsys.readouterr()
        assert printed.err == "", "the message is on stdout, where the page reads it"
        return code, printed.out

    check.home = home
    return check


def test_setup_check_passes_quietly_on_the_sandbox_the_course_expects(onboarding, monkeypatch):
    assert onboarding() == (0, "")
    assert onboarding(registry=_onboarded("agent", tier="balanced")) == (0, "")
    # Sandboxes of other names beside it do not matter, whatever their tier.
    both = _onboarded("my-assistant", "agent", tier="open")
    assert onboarding("agent:Ready my-assistant:Ready", both) == (0, "")
    # Whether it is Ready is the next line of the lesson's check, not this one.
    assert onboarding("agent:Provisioning") == (0, "")

    # The site may name another course sandbox. Without a name, it is `agent`.
    monkeypatch.setenv("CLAW_SANDBOX", "training-sandbox")
    assert onboarding("training-sandbox:Ready") == (0, "")
    assert onboarding("agent:Ready")[0] == 1
    monkeypatch.delenv("CLAW_SANDBOX")
    assert onboarding("agent:Ready") == (0, "")
    assert onboarding("training-sandbox:Ready")[0] == 1


def test_setup_check_before_the_installer_has_run(onboarding, tmp_path, monkeypatch):
    empty = tmp_path / "no-tools"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    assert onboarding() == (1, "NemoClaw is not installed yet. Run the installer in step 2.\n")


def test_setup_check_when_the_sandboxes_cannot_be_listed(onboarding, monkeypatch):
    monkeypatch.setenv("STUB_FAIL", "1")
    assert onboarding() == (
        1,
        "Could not list the sandboxes: gateway down. If the wizard is still running, "
        "finish it, then check again.\n",
    )

    # Everything `course_is_set_up` allows for: a refusal, a missing program, no answer.
    slow = subprocess.TimeoutExpired(["openshell", "sandbox", "list"], 20)
    for error, reason in (
        (RuntimeError("the gateway\n  is not running."), "the gateway is not running"),
        (FileNotFoundError("openshell went away"), "openshell went away"),
        (slow, "timed out after 20 seconds"),
        (RuntimeError(""), "openshell sandbox list failed"),
    ):

        def fails(error=error):
            raise error

        monkeypatch.setattr(lab, "_sandbox_rows", fails)
        code, said = onboarding()
        assert code == 1 and said.count("\n") == 1
        assert said.startswith("Could not list the sandboxes: ")
        assert f"{reason}. If the wizard is still running, finish it" in said, said


# What `openshell sandbox list` printed on a workshop instance where the installer had
# finished and the wizard had stopped at its first question.
NO_GATEWAY = (
    "Error:   × No active gateway.\n  │ Set one with: openshell gateway select <name>\n"
    "  │ Or register one with: openshell gateway add <endpoint>"
)


def test_setup_check_before_the_wizard_has_started_a_gateway(onboarding, monkeypatch):
    def no_gateway():
        raise RuntimeError(NO_GATEWAY)

    # No gateway means no sandbox yet, so the learner is told what to do next and is not
    # shown OpenShell's own advice, which is for another situation.
    monkeypatch.setattr(lab, "_sandbox_rows", no_gateway)
    assert onboarding() == (1, NO_SANDBOX_YET)
    stopped = _session("in_progress", name=None)
    assert onboarding(session=stopped) == (1, NO_SANDBOX_AND_A_RUN_TO_RESUME)
    # A sandbox NemoClaw holds under another name is still named.
    code, said = onboarding(registry=_onboarded("my-assistant"))
    assert code == 1 and said.startswith("There is no sandbox named agent, but NemoClaw has")


@pytest.mark.parametrize(
    "registry",
    [
        None,
        {"sandboxes": {}, "defaultSandbox": None},
        # The wizard reserves the name before it builds the sandbox.
        {"sandboxes": {"agent": {"name": "agent", "pendingRouteReservation": True}}},
        "not json",
        # Lists of a shape this helper does not know name no sandbox.
        "[]",
        pytest.param("[" * 100_000 + "]" * 100_000, id="nested too deep"),
        {"sandboxes": ["my-assistant"]},
        {"sandboxes": None},
    ],
)
def test_setup_check_with_no_sandbox_yet(onboarding, registry):
    assert onboarding("", registry) == (1, NO_SANDBOX_YET)
    # A sandbox of some other course or lab is not NemoClaw's to name either.
    assert onboarding("policy-lab:Ready", registry) == (1, NO_SANDBOX_YET)


def test_setup_check_when_onboarding_used_another_name(onboarding):
    # The learner typed a name at `Sandbox name`, or reran the wizard and pressed Enter.
    assert onboarding("my-assistant:Ready", _onboarded("my-assistant", tier="balanced")) == (
        1,
        "There is no sandbox named agent, but NemoClaw has one named my-assistant. This "
        "course needs the name agent. In the terminal, run `nemoclaw my-assistant destroy "
        "--yes`, then `nemoclaw onboard --fresh`, and type agent as the sandbox name.\n",
    )

    # Every other name is listed, each with its own command. A record of `agent` itself,
    # which OpenShell does not list, is not one of them.
    code, said = onboarding("", _onboarded("my-assistant", "agent", "scratch"))
    assert code == 1 and said.count("\n") == 1
    assert said.startswith(
        "There is no sandbox named agent, but NemoClaw has these: my-assistant, scratch. "
    )
    assert (
        "run `nemoclaw my-assistant destroy --yes` and `nemoclaw scratch destroy --yes`, "
        "then `nemoclaw onboard --fresh`, and type agent as the sandbox name." in said
    )


@pytest.mark.parametrize(
    ("recorded", "tier"),
    [
        ("restricted", "Restricted"),
        ("open", "Open"),
        ("personal", "Personal"),
        ("Open", "Open"),
        ("PERSONAL", "Personal"),
    ],
)
def test_setup_check_names_a_policy_tier_the_course_is_not_written_for(onboarding, recorded, tier):
    assert onboarding(registry=_onboarded("agent", tier=recorded)) == (
        1,
        f"The sandbox was onboarded with the {tier} policy tier. This course is written "
        "for Balanced, and later lessons rely on what Balanced allows and blocks. To start "
        "over, run `nemoclaw agent destroy --yes` in the terminal, then "
        "`nemoclaw onboard --fresh`. Type agent as the sandbox name, and press Enter at "
        "Policy tier.\n",
    )


def _row(**fields) -> dict:
    return {"sandboxes": {"agent": {"name": "agent", **fields}}}


@pytest.mark.parametrize(
    "registry",
    [
        # NemoClaw records the tier after the policy is applied, and may not manage to.
        None,
        "not json",
        "",
        b"\xff\xfe not text",
        pytest.param("[" * 100_000 + "]" * 100_000, id="nested too deep"),
        # A list without the field, or of another shape.
        _row(),
        _row(appliedPolicySelection=None),
        _row(appliedPolicySelection={"schemaVersion": 1, "source": "verified_selection"}),
        _row(appliedPolicySelection="open"),
        _row(appliedPolicySelection=["open"]),
        {"sandboxes": {"agent": "open"}},
        {"sandboxes": {"my-assistant": {"appliedPolicySelection": {"tier": "open"}}}},
        {"sandboxes": ["agent"]},
        {"sandboxes": None},
        {"agent": {"appliedPolicySelection": {"tier": "open"}}},
        ["agent"],
        "null",
        # A value this helper does not know, including a tier a later release might add.
        _row(appliedPolicySelection={"tier": "custom"}),
        _row(appliedPolicySelection={"tier": ""}),
        _row(appliedPolicySelection={"tier": " open "}),
        _row(appliedPolicySelection={"tier": "open-ish"}),
        _row(appliedPolicySelection={"tier": None}),
        _row(appliedPolicySelection={"tier": 3}),
        _row(appliedPolicySelection={"tier": ["open"]}),
        _row(appliedPolicySelection={"tier": {"name": "open"}}),
        # The tier the course is written for, however it is spelled.
        _row(appliedPolicySelection={"tier": "balanced"}),
        _row(appliedPolicySelection={"tier": "Balanced"}),
    ],
)
def test_setup_check_passes_when_the_recorded_tier_is_balanced_or_cannot_be_told(
    onboarding, registry
):
    assert onboarding(registry=registry) == (0, "")


def test_setup_check_copes_when_nemoclaws_list_cannot_be_opened(onboarding, monkeypatch, capsys):
    # A folder where the file should be, for one.
    (onboarding.home / ".nemoclaw" / "sandboxes.json").mkdir(parents=True)

    monkeypatch.setenv("STUB_SANDBOXES", "agent:Ready")
    assert lab.main(["setup-check"]) == 0
    assert capsys.readouterr().out == ""
    # With no sandbox it still has something true to say.
    monkeypatch.setenv("STUB_SANDBOXES", "")
    assert lab.main(["setup-check"]) == 1
    assert capsys.readouterr().out == NO_SANDBOX_YET


@pytest.mark.parametrize("status", ["in_progress", "failed"])
def test_setup_check_with_no_sandbox_names_the_resume_command_only_when_it_would_work(
    onboarding, status
):
    # Left at the key prompt, before a name was typed, or during the build.
    for name in (None, "agent", "my-assistant"):
        told = onboarding("", session=_session(status, name=name))
        assert told == (1, NO_SANDBOX_AND_A_RUN_TO_RESUME)
    # A run NemoClaw will not resume: `--resume` would only say there is nothing to resume.
    assert onboarding("", session=_session(status, resumable=False)) == (1, NO_SANDBOX_YET)
    assert onboarding("", session=_session("complete")) == (1, NO_SANDBOX_YET)


@pytest.mark.parametrize("status", ["in_progress", "failed"])
def test_setup_check_when_the_wizard_has_not_finished_with_the_sandbox(onboarding, status):
    """The sandbox is listed from step 6 of 8. The policy tier and presets come after."""
    unfinished = _session(status)
    assert onboarding("agent:Ready", session=unfinished) == (1, WIZARD_NOT_FINISHED)
    assert onboarding("agent:Provisioning", session=unfinished) == (1, WIZARD_NOT_FINISHED)
    # It comes before the tier: nothing is recorded about one until the wizard is done.
    opened = _onboarded("agent", tier="open")
    assert onboarding(registry=opened, session=unfinished) == (1, WIZARD_NOT_FINISHED)


def test_setup_check_when_the_wizard_stopped_after_it_created_the_sandbox(onboarding):
    # Ctrl+C at `Policy tier`: NemoClaw keeps the sandbox and will not resume the run.
    stopped = _session("recovery_required")
    assert stopped["resumable"] is False
    assert onboarding("agent:Ready", session=stopped) == (1, WIZARD_STOPPED)
    # The sandbox may be gone from OpenShell's list while NemoClaw still holds the name.
    assert onboarding("", _onboarded("agent"), stopped) == (1, WIZARD_STOPPED)


@pytest.mark.parametrize(
    "session",
    [
        # The wizard reached `OpenClaw is ready`, or setup ran without the wizard.
        _session("complete"),
        # A run for another sandbox, started after this one was finished.
        _session("in_progress", name="my-assistant"),
        _session("failed", name="my-assistant"),
        _session("recovery_required", name="my-assistant"),
        _session("in_progress", name=None),
        # A run NemoClaw itself would not resume, such as the start of a rebuild.
        _session("in_progress", resumable=False),
        _session("failed", resumable=False),
        # A note of a shape this helper does not know says nothing.
        None,
        "",
        "not json",
        b"\xff\xfe not text",
        "null",
        "[]",
        pytest.param("[" * 100_000 + "]" * 100_000, id="nested too deep"),
        ["agent"],
        {"status": "in_progress", "resumable": True},
        {"sandboxName": "agent"},
        {"sandboxName": "agent", "status": "in_progress"},
        {"sandboxName": "agent", "status": "in_progress", "resumable": "true"},
        {"sandboxName": "agent", "status": "in_progress", "resumable": 1},
        {"sandboxName": "agent", "status": ["in_progress"], "resumable": True},
        {"sandboxName": "agent", "status": {"now": "failed"}, "resumable": True},
        {"sandboxName": ["agent"], "status": "in_progress", "resumable": True},
        {"sandboxName": "Agent", "status": "in_progress", "resumable": True},
        {"sandboxName": "agent", "status": "paused", "resumable": True},
        {"session": _session("in_progress")},
    ],
)
def test_setup_check_passes_when_the_last_run_is_finished_or_cannot_be_told(onboarding, session):
    assert onboarding(session=session) == (0, "")
    # The tier is still looked at.
    told = onboarding(registry=_onboarded("agent", tier="open"), session=session)
    assert told[0] == 1 and told[1].startswith("The sandbox was onboarded with the Open policy")


def test_setup_check_copes_when_the_note_of_the_last_run_cannot_be_opened(
    onboarding, monkeypatch, capsys
):
    # A folder where the file should be, for one.
    (onboarding.home / ".nemoclaw" / "onboard-session.json").mkdir(parents=True)

    monkeypatch.setenv("STUB_SANDBOXES", "agent:Ready")
    assert lab.main(["setup-check"]) == 0
    assert capsys.readouterr().out == ""
    monkeypatch.setenv("STUB_SANDBOXES", "")
    assert lab.main(["setup-check"]) == 1
    assert capsys.readouterr().out == NO_SANDBOX_YET


def test_setup_check_waits_for_a_setup_that_is_still_running(
    running_setup, onboarding, tmp_path, monkeypatch
):
    """The cell that sets up without the wizard is at work: do not send the learner to it."""
    monkeypatch.setattr(lab, "_setup_paths", lambda: (tmp_path / "setup.log", running_setup))

    # Before the installer has put openshell there, and after the sandbox is listed.
    for listed in ("", "agent:Ready"):
        assert onboarding(listed) == (
            1,
            "Setup is still running. Wait for `Setup complete.` in the setup cell, then "
            "check again.\n",
        )
    assert running_setup.exists()
