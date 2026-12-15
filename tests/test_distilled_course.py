"""Structural checks for the distilled course as a whole."""

import os
import re
import subprocess
from pathlib import Path

import nbformat
import pytest
import yaml

from scripts.check_notebooks import check_notebook
from shared.models.course import CourseManifest

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = CourseManifest.model_validate(
    yaml.safe_load((REPO_ROOT / "manifests" / "course.yaml").read_text(encoding="utf-8"))
)
NOTEBOOK_PATHS = [entry.path for entry in MANIFEST.entries]

# Names that only exist in the full course. A hit means a cross-reference was
# carried over without being repointed.
STALE_REFERENCES = re.compile(
    r"Module [5-7]\b|02-onboarding|04-openshell-runtime|05-nemoclaw|06-integrations"
    r"|deep-dives/|fs-preview|network-preview|process-preview|inference-preview"
    r"|Module 2 onboarding"
)


def _cells(path: str):
    return nbformat.read(REPO_ROOT / path, as_version=4).cells


def test_manifest_is_complete_and_ordered():
    assert MANIFEST.filesystem_errors(REPO_ROOT) == []
    assert [entry.module for entry in MANIFEST.entries] == sorted(
        entry.module for entry in MANIFEST.entries
    )
    (path,) = MANIFEST.learning_paths
    (variant,) = path.variants
    assert variant.entry_ids == [entry.id for entry in MANIFEST.entries]
    assert variant.calculated_duration == sum(entry.duration for entry in MANIFEST.entries)


@pytest.mark.parametrize("path", NOTEBOOK_PATHS)
def test_notebook_passes_structure_checks(path):
    assert check_notebook(REPO_ROOT / path, repo_root=REPO_ROOT) == []


@pytest.mark.parametrize("path", NOTEBOOK_PATHS)
def test_notebook_has_no_stale_full_course_references(path):
    hits = [
        (index, match.group(0))
        for index, cell in enumerate(_cells(path))
        for match in STALE_REFERENCES.finditer(cell.source)
    ]
    assert hits == []


@pytest.mark.parametrize("path", NOTEBOOK_PATHS)
def test_notebook_is_committed_without_outputs(path):
    for cell in _cells(path):
        if cell.cell_type == "code":
            assert cell.outputs == []
            assert cell.execution_count is None


def test_student_exercise_notebooks_carry_a_complete_exercise():
    for entry in MANIFEST.entries:
        roles = {
            tag
            for cell in _cells(entry.path)
            for tag in cell.metadata.get("tags", [])
            if tag.startswith("exercise-")
        }
        expected = (
            {"exercise-stub", "exercise-validator", "exercise-fallback"}
            if entry.activity_type == "student-exercise"
            else set()
        )
        assert roles == expected, entry.id


def test_policy_files_match_the_notebook_that_writes_them():
    notebook_dir = REPO_ROOT / "tracks" / "02-openshell-runtime"
    written = {}
    for cell in _cells("tracks/02-openshell-runtime/02_sandbox_policies.ipynb"):
        if cell.cell_type == "code" and cell.source.startswith("%%writefile "):
            first_line, _, body = cell.source.partition("\n")
            written[first_line.split(maxsplit=1)[1].strip()] = body.rstrip("\n") + "\n"

    assert set(written) == {
        "policies/sandbox-lab.policy.yaml",
        "policies/root-rejected.policy.yaml",
    }
    for relative, body in written.items():
        assert (notebook_dir / relative).read_text(encoding="utf-8") == body
        yaml.safe_load(body)


@pytest.mark.parametrize("script", ["setup.sh", "launchable/bootstrap.sh"])
def test_shell_script_parses_and_is_executable(script):
    path = REPO_ROOT / script
    assert os.access(path, os.X_OK), f"{script} is not executable"
    result = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_bootstrap_keeps_the_api_key_out_of_jupyter_and_off_disk():
    script = (REPO_ROOT / "launchable" / "bootstrap.sh").read_text(encoding="utf-8")
    assert "env -u NVIDIA_API_KEY setsid nohup uv run jupyter lab" in script
    assert ".env" not in script
    # Every process that outlives the script starts without the key: learners' cells run
    # as the same user and could read it from that process's environment.
    detached = [line for line in script.splitlines() if "setsid nohup" in line]
    assert len(detached) == 3
    assert all("env -u NVIDIA_API_KEY setsid nohup" in line for line in detached)
    # A non-loopback bind without a token must be refused, not started.
    assert "set CLAW_JUPYTER_TOKEN before exposing JupyterLab" in script


def test_bootstrap_hands_the_key_between_users_on_stdin_only():
    script = (REPO_ROOT / "launchable" / "bootstrap.sh").read_text(encoding="utf-8")
    passthrough = re.search(r'^passthrough_env="([^"]+)"', script, re.MULTILINE).group(1)
    assert "NVIDIA_API_KEY" not in passthrough.split(",")
    assert "--key-stdin" in script
    # The value must never be interpolated into a command line or echoed.
    assert not re.search(r"env\s+NVIDIA_API_KEY=", script)
    assert not re.search(r"echo[^\n]*\$\{?NVIDIA_API_KEY", script)


def test_setup_script_reads_pins_that_exist():
    versions = yaml.safe_load((REPO_ROOT / "versions.yaml").read_text(encoding="utf-8"))
    script = (REPO_ROOT / "setup.sh").read_text(encoding="utf-8")
    pins = re.findall(r"read_pin ([a-z_.]+)\)", script)
    assert pins, "setup.sh no longer reads any pin from versions.yaml"
    for dotted in pins:
        value = versions
        for key in dotted.split("."):
            assert isinstance(value, dict) and key in value, dotted
            value = value[key]
        assert value, dotted


def test_bootstrap_installs_the_uv_release_that_versions_yaml_pins():
    versions = yaml.safe_load((REPO_ROOT / "versions.yaml").read_text(encoding="utf-8"))
    script = (REPO_ROOT / "launchable" / "bootstrap.sh").read_text(encoding="utf-8")
    # One installer address, with the release in it. Without one, the address installs
    # whatever uv is current on launch day.
    releases = re.findall(r"https://astral\.sh/uv/(?:([^/\s]+)/)?install\.sh", script)
    assert releases == [versions["tooling"]["uv"]["pinned"]]


def test_bootstrap_serves_the_site_on_the_private_network_only():
    script = (REPO_ROOT / "launchable" / "bootstrap.sh").read_text(encoding="utf-8")
    choose = script[script.index("choose_web_host() {") : script.index("start_web() {")]
    # Loopback plus Brev's private-network address, where a Brev login is in front.
    assert 'web_host="127.0.0.1,${private_address}"' in choose
    assert "web_behind_login=1" in choose
    # Never every address: the port can answer on the public one without a login.
    assert "0.0.0.0" not in script.split("start_web() {")[1]
    assert not re.search(r"web_host=\S*0\.0\.0\.0", script)
    start_web = script[script.index("start_web() {") : script.index('case "${1:-}" in')]
    assert 'CLAW_WEB_BEHIND_LOGIN="${web_behind_login}"' in start_web
    # No access code is generated, stored, or printed.
    assert "claw-web-token" not in script
    assert not re.search(r"(echo|ok|step|printf)[^\n]*\$\{?CLAW_WEB_TOKEN", script)


def test_bootstrap_prepares_the_host_before_setup_and_fetches_images_after():
    script = (REPO_ROOT / "launchable" / "bootstrap.sh").read_text(encoding="utf-8")
    before_modes, full_run = script.split('case "${1:-}" in')
    home = full_run.index('chmod go-w "${home_dir}"')
    linger = full_run.index("loginctl enable-linger")
    # The output goes to the log that `claw setup` reads, with no pipe to wait on.
    setup = full_run.index('./setup.sh >"${HOME}/claw-setup.log" 2>&1 ||')
    pull = full_run.index("\n  prepull_images\n")
    site = full_run.index("\n  start_web\n")
    # setup.sh may run at launch. The installer it starts needs the closed home
    # directory, and the gateway it starts needs the user's service manager.
    assert home < setup and linger < setup
    # The pull starts after a launch-time setup, so it does not compete with onboarding.
    assert setup < pull < site
    # Nothing on the host changes on a --web-only or --jupyter-only restart, and never
    # as root on root's own home: both paths leave the script before this part.
    for change in ("chmod go-w", "enable-linger", "docker pull", "apt-get"):
        assert change not in before_modes, change
    assert "sudo chmod" not in script and "chmod -R" not in script
    passthrough = re.search(r'^passthrough_env="([^"]+)"', script, re.MULTILINE).group(1)
    assert "CLAW_PREPULL_IMAGES" in passthrough.split(",")


def test_bootstrap_never_waits_for_a_password():
    script = (REPO_ROOT / "launchable" / "bootstrap.sh").read_text(encoding="utf-8")
    full_run = script.split('case "${1:-}" in')[1]
    # Nothing can answer a prompt at launch, so every sudo there fails instead of asking.
    for line in full_run.splitlines():
        code = line.split("#")[0]
        if re.search(r"\bsudo\b", code) and "printf" not in code:
            assert "sudo -n " in code, line
    apt = script[script.index("apt_install() {") : script.index("# The NemoClaw installer uses")]
    # A fresh VM may have no package lists, so they are refreshed before the install.
    assert apt.index("apt-get update") < apt.index("apt-get install -y")
    assert "loginctl --no-ask-password enable-linger" in full_run


def test_bootstrap_installs_the_course_outside_a_temporary_clone():
    script = (REPO_ROOT / "launchable" / "bootstrap.sh").read_text(encoding="utf-8")
    # Run from any copy other than the install location, it installs there and
    # continues from that copy instead of serving from where it was started.
    assert '! "${own_root}" -ef "${course_dir}"' in script
    assert script.count('exec bash "${course_dir}/launchable/bootstrap.sh" "$@"') == 1
