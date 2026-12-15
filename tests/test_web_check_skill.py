"""Tests for ``claw check-skill`` and the skill exercise in What Makes an OpenClaw Agent.

The practice skill and its model answer are read from the lesson file, so these tests
break if the lesson changes. Nothing here needs a sandbox or a model.
"""

import asyncio
import os
import re
import sys
from pathlib import Path

import pytest

from web import lab
from web.lessons import parse_lesson
from web.server import run_check

REPO_ROOT = Path(__file__).resolve().parent.parent
LESSON = REPO_ROOT / "web" / "courses" / "02_claw" / "05_what_makes_an_agent.md"
TEXT = LESSON.read_text(encoding="utf-8")
FOLDER = "skill-practice/call-notes"
GOOD = (
    "---\n"
    "name: call-notes\n"
    'description: "Notes from a customer call: decisions and actions."\n'
    "---\n"
    "# Call notes\n"
)


def _fences(language: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```$", TEXT, flags=re.DOTALL | re.MULTILINE)


def _lesson_stub() -> str:
    cell = next(block for block in _fences("bash") if f"{FOLDER}/SKILL.md <<" in block)
    return cell.split("<<'EOF'\n")[1].rsplit("EOF", 1)[0]


def _lesson_solution() -> str:
    (solution,) = _fences("solution")
    return solution


def _skill(tmp_path: Path, text: str | None, folder: str = FOLDER) -> Path:
    directory = tmp_path / folder
    directory.mkdir(parents=True)
    if text is not None:
        (directory / "SKILL.md").write_text(text, encoding="utf-8")
    return directory


def _lesson_check(cwd: Path) -> tuple[bool, str]:
    """Run the lesson's own check on the skill, in bash, with the real ``claw`` on PATH."""
    lesson = parse_lesson(TEXT, "what-makes-an-agent")
    (check,) = [check for check in lesson.checks if "claw check-skill" in check.command]
    env = {
        **os.environ,
        "PATH": os.pathsep.join([str(REPO_ROOT / "web" / "bin"), os.environ["PATH"]]),
        "CLAW_PYTHON": sys.executable,
        "CLAW_COURSE_DIR": str(REPO_ROOT),
    }
    passed, output = asyncio.run(run_check(check.command, env=env, cwd=cwd, timeout=30))
    return passed, output


def test_lesson_stub_fails_with_a_line_for_the_name_and_for_the_description(tmp_path, capsys):
    assert lab.main(["check-skill", str(_skill(tmp_path, _lesson_stub()))]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "The skill needs work:"
    assert "- name: `Helper` must be the same as the folder, `call-notes`" in lines
    assert any(line.startswith("- description:") and '"This skill"' in line for line in lines)
    assert any(line.startswith("- description:") and "`powerful`" in line for line in lines)


def test_lesson_solution_passes(tmp_path, capsys):
    assert lab.main(["check-skill", str(_skill(tmp_path, _lesson_solution()))]) == 0
    assert capsys.readouterr().out.startswith("OK: ")


def test_lesson_check_also_wants_the_voice_and_the_customer_fact_gone(tmp_path):
    skill = _skill(tmp_path, _lesson_stub()) / "SKILL.md"
    assert not _lesson_check(tmp_path)[0]

    skill.write_text(_lesson_solution(), encoding="utf-8")
    assert _lesson_check(tmp_path)[0]

    # A good name and description are not enough while the two misplaced lines remain.
    misplaced = [line for line in _lesson_stub().splitlines() if re.search("pirate|Acme", line)]
    assert len(misplaced) == 2
    skill.write_text(_lesson_solution() + "\n".join(misplaced) + "\n", encoding="utf-8")
    passed, output = _lesson_check(tmp_path)
    assert not passed
    assert "OK: " in output and "They belong somewhere else" in output


@pytest.mark.parametrize(
    ("text", "folder", "expected"),
    [
        (None, FOLDER, "SKILL.md does not exist yet"),
        ("# Call notes\n" + GOOD, FOLDER, "line 1 must be `---`"),
        (GOOD.replace('"', ""), FOLDER, "put the whole description in double quotes"),
        (GOOD.replace("name: call-notes", "name: [call-notes"), FOLDER, "frontmatter: write it"),
        (GOOD.replace("Notes from", 'Notes "from"'), FOLDER, 'with no `"` inside'),
        (GOOD.replace("call-notes", "Call_Notes"), "practice/Call_Notes", "lowercase letters"),
        (GOOD.replace("call-notes", "n" * 65), "practice/" + "n" * 65, "65 characters is too long"),
        (GOOD, "practice/other", "must be the same as the folder, `other`"),
        (GOOD.replace("name: call-notes\n", ""), FOLDER, "add a `name:` line"),
        (re.sub(r"description: .*\n", "", GOOD), FOLDER, "add a `description:` line"),
        (GOOD.replace('description: "', 'description: >\n  "'), FOLDER, "keep it on one line"),
        # 101 characters, 161 bytes: the limit is counted in bytes.
        (GOOD.replace("decisions", "é" * 60), FOLDER, "161 bytes is too long"),
        (GOOD.replace("Notes from", "This skill is for"), FOLDER, 'not with "This skill"'),
        (GOOD.replace("decisions", "robust decisions"), FOLDER, "take out `robust`"),
    ],
)
def test_each_rule_has_a_failing_case(tmp_path, text, folder, expected):
    errors = lab.skill_errors(_skill(tmp_path, text, folder))
    assert len(errors) == 1
    assert expected in errors[0]


def test_good_skill_passes_at_exactly_160_bytes(tmp_path):
    assert lab.skill_errors(_skill(tmp_path, GOOD)) == []
    padded = GOOD.replace("actions.", "actions." + "x" * (160 - 50))
    assert len(re.search(r'description: "(.*)"', padded).group(1)) == 160
    assert lab.skill_errors(_skill(tmp_path / "long", padded)) == []
