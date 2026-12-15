"""``claw``: helper commands for the workshop's lab shell.

The lessons teach the real ``nemoclaw``, ``openshell``, and ``openclaw`` CLIs.
This command covers only the steps that are more than one CLI call in the
notebooks: creating a sandbox and waiting until it accepts commands, merging
network rules into a running sandbox, and grading an exercise file.

    claw sandbox-create policy-lab --policy sandbox-lab.policy.yaml
    claw policy-add policy-lab httpbin.policy.yaml
    claw inference-check
    claw check-fs-policy exercise.policy.yaml
    claw check-skill skill-practice/call-notes

Other modules add their own subcommands by exposing ``add_commands(subparsers)``
and being listed in ``COMMAND_MODULES``. A handler takes the parsed arguments
and returns a process exit code.
"""

import argparse
import getpass
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import yaml

COMMAND_MODULES = ("web.lab_agents",)

REPO_ROOT = Path(__file__).resolve().parent.parent
API_KEY_RE = re.compile(r"[A-Za-z0-9_.~+/=-]{16,}")
SETUP_DONE_MARKER = "Setup complete."

FS_EXERCISE_READ_ONLY = {"/usr", "/sandbox/reference"}
FS_EXERCISE_READ_WRITE = {"/sandbox/work"}

# openshell colours its tables even when its output is piped, so a phase arrives as
# "\x1b[32mReady\x1b[39m". Strip the colour codes before reading any column.
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _sandbox_rows() -> list[list[str]]:
    """The rows of ``openshell sandbox list`` as plain words: name first, phase last."""
    listing = subprocess.run(
        ["openshell", "sandbox", "list"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=20,
    )
    if listing.returncode != 0:
        raise RuntimeError(listing.stderr.strip() or "openshell sandbox list failed")
    lines = _ANSI_RE.sub("", listing.stdout).splitlines()[1:]
    return [line.split() for line in lines if line.split()]


def _sandbox_accepts_commands(name: str) -> bool:
    try:
        probe = subprocess.run(
            ["openshell", "sandbox", "exec", "-n", name, "--", "echo", "ok"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except subprocess.TimeoutExpired:
        return False
    return probe.returncode == 0


def nvidia_provider() -> str | None:
    from shared.utils.platform import resolve_nvidia_provider_name

    return resolve_nvidia_provider_name()


def cmd_nvidia_provider(args: argparse.Namespace) -> int:
    name = nvidia_provider()
    if not name:
        print(
            "No NVIDIA-backed provider found. NemoClaw registers one when it creates the "
            "course sandbox, so finish the Set Up Your Environment lesson first.",
            file=sys.stderr,
        )
        return 1
    print(name)
    return 0


def cmd_sandbox_create(args: argparse.Namespace) -> int:
    """Create a sandbox from a policy file and wait until it accepts commands.

    Run again while the sandbox is still starting, it creates nothing and waits for
    the one that is there.
    """
    policy = Path(args.policy)
    if not policy.is_file():
        print(f"Policy file not found: {policy}", file=sys.stderr)
        return 1

    # A fixed name is not proof of ownership, so never replace an existing sandbox.
    # One that is still starting is waited for below: that is what a second run of this
    # step finds when the first stopped waiting during the image download. One that is
    # already Ready or in Error is refused, on a second run of this step too. Nothing
    # here can tell whether it was made from this policy file, so reporting success
    # could tell a learner that an edited policy is in force when it is not. A lesson's
    # check passes on a Ready sandbox without this step's help.
    phase = {row[0]: row[-1] for row in _sandbox_rows()}.get(args.name)
    if phase in ("Ready", "Error"):
        print(
            f"Sandbox {args.name!r} already exists. Delete it yourself if it is yours:\n"
            f"  openshell sandbox delete {args.name}",
            file=sys.stderr,
        )
        return 1

    listed = phase is not None
    if listed:
        print(
            f"Sandbox {args.name} already exists in the {phase} phase. Creating nothing; "
            f"waiting up to {args.timeout} seconds for it to become Ready.",
            flush=True,
        )
    else:
        # With no trailing command, OpenShell starts a login shell as the sandbox's main
        # process and keeps it running; --detach returns without attaching to it. A
        # command that exits, such as `true`, would end the sandbox: when the main
        # process stops, the sandbox goes to the Error phase.
        command = ["openshell", "sandbox", "create", "--name", args.name]
        command += ["--policy", str(policy), "--detach"]
        if args.provider:
            command += ["--provider", args.provider]
        print("$ " + " ".join(command), flush=True)

        try:
            created = subprocess.run(command, stdin=subprocess.DEVNULL, timeout=args.timeout)
        except subprocess.TimeoutExpired:
            # Only this command stopped waiting. OpenShell may still be pulling the image,
            # so keep watching for the sandbox below.
            print(
                f"Still creating {args.name} after {args.timeout} seconds; the first sandbox "
                f"on a host has an image to download. Waiting up to {args.timeout} more "
                "seconds for it to become Ready.",
                flush=True,
            )
        else:
            if created.returncode != 0:
                print(
                    f"openshell sandbox create exited with {created.returncode}.", file=sys.stderr
                )
                return created.returncode

    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        phase = {row[0]: row[-1] for row in _sandbox_rows()}.get(args.name)
        if phase == "Ready" and _sandbox_accepts_commands(args.name):
            print(f"Sandbox {args.name} is Ready and accepts commands.")
            return 0
        if phase == "Error":
            print(
                f"Sandbox {args.name} went to the Error phase. Read `openshell logs {args.name}`, "
                f"then remove it with `openshell sandbox delete {args.name}` before retrying.",
                file=sys.stderr,
            )
            return 1
        if phase is None and listed:
            # It was listed and now is not, so there is nothing left to wait for.
            print(
                f"Sandbox {args.name} is no longer listed: it was deleted while this step "
                "waited. Run this step again to create it.",
                file=sys.stderr,
            )
            return 1
        listed = listed or phase is not None
        time.sleep(2)
    print(
        f"Sandbox {args.name} did not become Ready within {args.timeout}s. Run this step "
        "again: it waits for a sandbox that is still starting.",
        file=sys.stderr,
    )
    return 1


# A graded check is stopped by the site after Config.check_timeout seconds (90), so the
# default here is shorter: a slow model then gets this helper's own message.
INFERENCE_CHECK_TIMEOUT = 70.0
# NemoClaw sends no model request while another nemoclaw command holds the host. Ask
# again this often, and for at most this long, before reporting that it is busy.
BUSY_RETRY_SECONDS = 3.0
BUSY_WAIT_SECONDS = 45.0
# What `_status_report` returns for that case, and the words NemoClaw uses when it
# refuses a status outright because another command holds the host.
HOST_BUSY = "busy"
_LIFECYCLE_BUSY = "lifecycle operation is in progress"


def _status_report(sandbox: str, timeout: float) -> dict | str:
    """One ``nemoclaw <sandbox> status --json`` report, or the reason there is none."""
    try:
        done = subprocess.run(
            ["nemoclaw", sandbox, "status", "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        return "unreadable: nemoclaw is not installed"
    except subprocess.TimeoutExpired:
        return (
            f"slow: NemoClaw did not finish its model request within {timeout:.0f} seconds. "
            f"NVIDIA's service may be slow. Run this again, or run `nemoclaw {sandbox} status` "
            "to see what it reports."
        )

    # The exit code is not the verdict: a failing probe still prints a full report.
    start = done.stdout.find("{")
    try:
        report, _ = json.JSONDecoder().raw_decode(done.stdout[start:]) if start >= 0 else (None, 0)
    except json.JSONDecodeError:
        report = None
    # A command that fails says why on stderr, or as a JSON error object on stdout.
    # Pass that reason on instead of reading the object as a report with nothing in it.
    if not isinstance(report, dict):
        heard = _ANSI_RE.sub("", done.stderr or "")
        lines = [line.strip() for line in heard.splitlines()]
        said = next((line for line in reversed(lines) if line), "")
        problem = "did not return a report"
    elif "found" not in report and "inferenceHealth" not in report:
        error = report.get("error")
        said = error.get("message") if isinstance(error, dict) else error
        heard = said = said if isinstance(said, str) else ""
        problem = "reported no status"
    else:
        return report
    if _LIFECYCLE_BUSY in heard:
        return HOST_BUSY
    return f"unreadable: `nemoclaw {sandbox} status --json` {problem}" + (
        f": {said[:300]}" if said else ""
    )


def inference_report(sandbox: str, timeout: float = INFERENCE_CHECK_TIMEOUT) -> tuple[bool, str]:
    """Ask NemoClaw whether a model answers through the sandbox's own route.

    ``nemoclaw <name> status --json`` sends one model request from inside the
    sandbox, down the path the agent itself uses, and reports the outcome. A
    status that sent no request is not proof, so it does not count as healthy.
    That includes ``degraded``, which NemoClaw reports when NVIDIA's service was
    unavailable and the request could not be verified, and a route NemoClaw only
    found reachable.
    """
    deadline = time.monotonic() + timeout
    busy_until = time.monotonic() + min(BUSY_WAIT_SECONDS, timeout)
    while True:
        report = _status_report(sandbox, max(1.0, deadline - time.monotonic()))
        # Another nemoclaw command (an agent turn, a second check) is using the host, so
        # this status sent no request. That says nothing about the sandbox: ask again.
        if report != HOST_BUSY:
            if isinstance(report, str):
                return False, report
            if report.get("inferenceProbeSuppressed") is not True:
                break
        if time.monotonic() + BUSY_RETRY_SECONDS >= busy_until:
            return False, (
                "busy: another nemoclaw command is using this host, so NemoClaw sent no model "
                "request. Wait for it to finish and run this again."
            )
        time.sleep(BUSY_RETRY_SECONDS)

    if report.get("found") is False:
        return False, f"failing: NemoClaw has no sandbox named {sandbox}"
    health = report.get("inferenceHealth")
    if not isinstance(health, dict):
        health = {}
    provider, model = report.get("provider") or "unknown", report.get("model") or "unknown"
    route = f"provider {provider}, model {model}"
    answered = health.get("ok") is True and health.get("probed") is True
    if answered and health.get("okLabel") != "reachable":
        return True, f"a model answered through the sandbox route ({route})"
    if answered:
        reason = "the route is reachable, but no model request was sent"
    elif health.get("degraded") is True:
        reason = "the model service was unavailable, so the request was not verified"
    else:
        reason = health.get("failureLabel") or (
            "not probed" if health else "no inference check ran"
        )
    return False, f"failing: {reason} ({route})"


def cmd_inference_check(args: argparse.Namespace) -> int:
    """Report whether a model answers through a sandbox's own route."""
    sandbox = args.sandbox or os.environ.get("CLAW_SANDBOX") or "agent"
    # `nemoclaw status` is not a passive read: it can restart parts of a sandbox it
    # finds down. Keep it away from a sandbox that setup is still building.
    if not args.during_setup and _running_setup_pid(_setup_paths()[1]):
        print(
            "Setup is still running. Wait for `Setup complete.` in the setup cell, then "
            "run this again.",
            file=sys.stderr,
        )
        return 1
    healthy, message = inference_report(sandbox, args.timeout)
    print(message, file=sys.stdout if healthy else sys.stderr)
    return 0 if healthy else 1


def _setup_paths() -> tuple[Path, Path]:
    return Path.home() / "claw-setup.log", Path.home() / ".claw-setup.pid"


def _running_setup_pid(pid_file: Path) -> int | None:
    """The process id of a setup.sh run that is still going, or None.

    The file can outlive its run: stopping the cell that started setup kills the
    process that would have removed it. A process id is reused sooner or later, so
    a live one counts only while it is still a setup.sh. A file that names anything
    else is removed.
    """
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    if _is_alive(pid):
        try:
            listed = subprocess.run(
                ["ps", "-ww", "-o", "command=", "-p", str(pid)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            return pid  # No `ps` to ask, so take the file's word for it.
        if "setup.sh" in listed.stdout:
            return pid
        if listed.returncode != 0 and _is_alive(pid):
            return pid  # `ps` could not say what the process is. Same again.
    # A new setup may have started, and written its own id, while this was looking.
    try:
        if int(pid_file.read_text(encoding="utf-8").strip()) != pid:
            return _running_setup_pid(pid_file)
    except (OSError, ValueError):
        return None
    pid_file.unlink(missing_ok=True)
    return None


def _is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _follow_setup(log: Path, pid: int, process: "subprocess.Popen | None" = None) -> int:
    """Print the setup log as it grows until setup ends. Returns its exit code."""
    with log.open("r", encoding="utf-8", errors="replace") as stream:
        while True:
            chunk = stream.read()
            if chunk:
                print(chunk, end="", flush=True)
                continue
            finished = process.poll() is not None if process else not _is_alive(pid)
            if finished:
                print(stream.read(), end="", flush=True)
                break
            time.sleep(0.5)
    if process is not None:
        return process.returncode
    # Re-attached to a run this process did not start, so judge by its log.
    return 0 if SETUP_DONE_MARKER in log.read_text(encoding="utf-8", errors="replace") else 1


def _unfinished_setup_tail(log: Path, lines: int) -> str | None:
    """The last lines of the log of a setup run that did not finish, or None.

    None means there is nothing to report: no log, or a log that reached the end.
    A launch-time install (launchable/bootstrap.sh) writes its setup.sh output to the
    same log, so a run that failed at launch is reported too.
    """
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if SETUP_DONE_MARKER in text:
        return None
    return "\n".join(text.splitlines()[-lines:]) or "(the log is empty)"


def course_is_set_up() -> bool:
    """True when the course sandbox already exists on this host."""
    if not shutil.which("openshell"):
        return False
    sandbox = os.environ.get("CLAW_SANDBOX", "agent")
    try:
        return any(row[0] == sandbox for row in _sandbox_rows())
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return False


def _prepare_host(course_dir: Path, pid_file: Path) -> int:
    """Run ``setup.sh --prepare``: get this host ready for NemoClaw's own installer.

    The learner runs that installer and gives its wizard the key, so this run is
    handed no key. It is short and installs nothing, so it runs in the foreground
    and writes to the cell, and leaves no log or pid file behind.
    """
    if _running_setup_pid(pid_file):
        print("Setup is already running on this host. Run `claw setup` to watch it.")
        return 1
    if course_is_set_up():
        print("Already set up: the course sandbox exists. Go to step 3 and confirm it.")
        return 0
    environment = {name: value for name, value in os.environ.items() if name != "NVIDIA_API_KEY"}
    prepared = subprocess.run(
        [str(course_dir / "setup.sh"), "--prepare"],
        cwd=course_dir,
        env=environment,
        stdin=subprocess.DEVNULL,
    )
    return prepared.returncode


def cmd_setup(args: argparse.Namespace) -> int:
    """Run setup.sh with the learner's NVIDIA API key, detached from the cell or shell.

    The key comes from the environment when the Setup lesson's cell supplies it
    (the learner saved it in the page), or from a hidden prompt in a terminal.

    With ``--prepare`` it only gets the host ready for NemoClaw's installer, which
    the learner then runs themselves: no key, and nothing detached.
    """
    log, pid_file = _setup_paths()
    course_dir = Path(os.environ.get("CLAW_COURSE_DIR") or REPO_ROOT)

    if args.prepare:
        return _prepare_host(course_dir, pid_file)

    running = _running_setup_pid(pid_file)
    if running:
        print(f"Setup is already running; following {log}.\n")
        return _follow_setup(log, running)

    if not args.force and course_is_set_up():
        # setup.sh can fail after the sandbox exists, at the version check or at first
        # inference. The sandbox being listed does not mean that run succeeded.
        unfinished = _unfinished_setup_tail(log, lines=25)
        if unfinished is not None:
            print("The course sandbox exists, but the last setup run did not finish.")
            print(f"It ended like this:\n\n{unfinished}\n")
            print("Change this cell to `claw setup --force` to run setup again.")
            return 1
        print("Already set up: the course sandbox exists. Run `claw setup --force` to redo it.")
        return 0

    key = os.environ.get("NVIDIA_API_KEY", "").strip()
    if not key:
        if not sys.stdin.isatty():
            print(
                "No NVIDIA API key yet. Save your key in the box above this cell, "
                "then run the cell again."
            )
            return 1
        key = getpass.getpass("Paste your NVIDIA API key (input stays hidden), then press Enter: ")
        key = key.strip()
    if not API_KEY_RE.fullmatch(key):
        print("That does not look like an API key. Nothing was started; save the key again and re-run.")
        return 1

    # A new run starts the log again, so show how the last one ended before it is gone.
    unfinished = _unfinished_setup_tail(log, lines=30)
    if unfinished is not None:
        print(f"The previous setup run did not finish. It ended like this:\n\n{unfinished}\n")
        print("Starting setup again.\n", flush=True)

    # The key goes only into the environment of this one setup.sh run. It is not
    # written to disk or passed on a command line.
    # start_new_session detaches the run, so leaving this page does not stop it.
    with log.open("wb") as output:
        process = subprocess.Popen(
            [str(course_dir / "setup.sh")],
            cwd=course_dir,
            env={**os.environ, "NVIDIA_API_KEY": key},
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    del key
    pid_file.write_text(str(process.pid), encoding="utf-8")
    print("Setup started. Leaving this page will not stop it; run this again to watch.\n")
    try:
        return _follow_setup(log, process.pid, process)
    finally:
        if process.poll() is not None:
            pid_file.unlink(missing_ok=True)


# The policy tiers the onboarding wizard offers besides Balanced, the one this course
# is written for.
OTHER_POLICY_TIERS = ("restricted", "open", "personal")


def _other_registered_sandboxes(sandbox: str) -> list[str]:
    """The sandboxes in NemoClaw's own list (~/.nemoclaw/sandboxes.json) besides ``sandbox``."""
    from shared.utils.platform import _list_registered_sandbox_names

    try:
        names = _list_registered_sandbox_names()
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
        # A list of a shape this does not know names nothing.
        return []
    return [name for name in names if name != sandbox]


def _recorded_policy_tier(sandbox: str) -> str | None:
    """The policy tier NemoClaw recorded for ``sandbox`` when it was onboarded, or None.

    NemoClaw notes the tier in its own list of sandboxes after it has applied the
    policy, and carries on when it cannot. So a missing note is not a fault, and
    neither is a list this cannot read: both are None.
    """
    try:
        text = (Path.home() / ".nemoclaw" / "sandboxes.json").read_text(encoding="utf-8")
        tier = json.loads(text)["sandboxes"][sandbox]["appliedPolicySelection"]["tier"]
    except (OSError, ValueError, LookupError, TypeError, RuntimeError):
        return None
    return tier if isinstance(tier, str) else None


def _onboarding_record() -> dict:
    """NemoClaw's note of its last onboarding run (~/.nemoclaw/onboard-session.json).

    Empty when there is none, or when it is not something this can read.
    """
    try:
        text = (Path.home() / ".nemoclaw" / "onboard-session.json").read_text(encoding="utf-8")
        record = json.loads(text)
    except (OSError, ValueError, RuntimeError):
        return {}
    return record if isinstance(record, dict) else {}


def _can_resume(record: dict) -> bool:
    """True for a run that stopped part way, or is still going, and can be continued."""
    return record.get("status") in ("in_progress", "failed") and record.get("resumable") is True


def cmd_setup_check(args: argparse.Namespace) -> int:
    """Check that onboarding left the sandbox this course uses.

    This is the first line of the Setup lesson's check. It names the mistakes the
    wizard lets a learner make, each with what to run next, in one short paragraph.
    Whatever it cannot tell, it lets pass: the rest of that check still asks for a
    Ready sandbox and a model that answers.
    """
    sandbox = os.environ.get("CLAW_SANDBOX") or "agent"
    # The cell that sets up without the wizard is still at work. The messages below
    # are about the wizard, and following one now would start a second install.
    if _running_setup_pid(_setup_paths()[1]):
        print(
            "Setup is still running. Wait for `Setup complete.` in the setup cell, then "
            "check again."
        )
        return 1
    if not shutil.which("openshell"):
        print("NemoClaw is not installed yet. Run the installer in step 2.")
        return 1
    try:
        listed = {row[0] for row in _sandbox_rows()}
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        reason = " ".join(str(exc).split())[:300].rstrip(".") or "openshell sandbox list failed"
        # OpenShell has no gateway until the wizard starts one, and says so in place of a
        # list. That is a host with no sandbox yet, and the messages below cover it.
        if "no active gateway" not in reason.lower():
            print(
                f"Could not list the sandboxes: {reason}. If the wizard is still running, "
                "finish it, then check again."
            )
            return 1
        listed = set()

    record = _onboarding_record()
    ours = record.get("sandboxName") == sandbox
    # --fresh in every start-over command: a plain `nemoclaw onboard` continues a run
    # that was interrupted, with the answers and the name that run already has.
    start_over = (
        f"run `nemoclaw {sandbox} destroy --yes` in the terminal, then "
        f"`nemoclaw onboard --fresh`, and type {sandbox} as the sandbox name."
    )
    # The wizard was cancelled, or failed, after it had created the sandbox. NemoClaw
    # keeps what is there and will not resume the run.
    if ours and record.get("status") == "recovery_required":
        print(f"The wizard stopped before it finished this sandbox. To start over, {start_over}")
        return 1

    if sandbox not in listed:
        others = _other_registered_sandboxes(sandbox)
        if not others:
            still_running = (
                "There is no sandbox yet. If the wizard is still running in the terminal, "
                "finish it, then check again."
            )
            if _can_resume(record):
                print(f"{still_running} If it stopped, run `nemoclaw onboard --resume` there.")
            else:
                print(f"{still_running} If it is not, press Run in shell in step 2.")
            return 1
        named = f"one named {others[0]}" if len(others) == 1 else f"these: {', '.join(others)}"
        destroy = " and ".join(f"`nemoclaw {name} destroy --yes`" for name in others)
        print(
            f"There is no sandbox named {sandbox}, but NemoClaw has {named}. This course "
            f"needs the name {sandbox}. In the terminal, run {destroy}, then "
            f"`nemoclaw onboard --fresh`, and type {sandbox} as the sandbox name."
        )
        return 1

    # The sandbox is listed while the wizard still has its policy to apply. The record
    # says `complete` only once the wizard has reached `OpenClaw is ready`.
    if ours and _can_resume(record):
        print(
            "The wizard has not finished with this sandbox. If it is still running in the "
            "terminal, answer its last questions and wait for `OpenClaw is ready`. If it "
            "stopped, run `nemoclaw onboard --resume` there."
        )
        return 1

    tier = (_recorded_policy_tier(sandbox) or "").lower()
    if tier in OTHER_POLICY_TIERS:
        print(
            f"The sandbox was onboarded with the {tier.capitalize()} policy tier. This "
            "course is written for Balanced, and later lessons rely on what Balanced "
            f"allows and blocks. To start over, run `nemoclaw {sandbox} destroy --yes` in "
            f"the terminal, then `nemoclaw onboard --fresh`. Type {sandbox} as the sandbox "
            "name, and press Enter at Policy tier."
        )
        return 1
    return 0


def cmd_policy_add(args: argparse.Namespace) -> int:
    """Merge the network entries in a YAML file into a running sandbox's policy."""
    from shared.utils.policies import upsert_network_policies

    try:
        document = yaml.safe_load(Path(args.file).read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        print(f"{args.file} is not valid YAML: {exc}", file=sys.stderr)
        return 1
    entries = document.get("network_policies", document) if isinstance(document, dict) else None
    if not isinstance(entries, dict) or not entries:
        print(f"{args.file} holds no network policy entries.", file=sys.stderr)
        return 1

    try:
        # render=True: the output starts with the openshell command this runs.
        policy = upsert_network_policies(args.sandbox, entries, timeout=30, render=True)
    except TypeError as exc:
        # An entry of the wrong shape, for example one left empty.
        print(f"{args.file}: {exc}", file=sys.stderr)
        return 1
    print(f"Added to {args.sandbox}: {', '.join(entries)}")
    print(f"Network policies now: {', '.join(policy.get('network_policies', {}))}")
    return 0


def fs_policy_errors(policy: object) -> list[str]:
    """Grade the least-privilege filesystem exercise. Empty list means correct."""
    if not isinstance(policy, dict):
        return ["the policy must be a YAML mapping"]

    errors = []
    filesystem = policy.get("filesystem_policy")
    landlock = policy.get("landlock")
    if policy.get("version") != 1:
        errors.append("version must be 1")
    if not isinstance(filesystem, dict):
        errors.append("filesystem_policy must be a mapping")
        filesystem = {}
    if not isinstance(landlock, dict):
        errors.append("landlock must be a mapping")
        landlock = {}

    if filesystem.get("include_workdir") is not False:
        errors.append("include_workdir must be false")

    paths = {}
    for key, required in (
        ("read_only", FS_EXERCISE_READ_ONLY),
        ("read_write", FS_EXERCISE_READ_WRITE),
    ):
        value = filesystem.get(key, [])
        if not isinstance(value, list) or not all(isinstance(path, str) for path in value):
            errors.append(f"{key} must be a list of path strings")
            paths[key] = set()
            continue
        paths[key] = set(value)
        if paths[key] != required:
            errors.append(f"{key} must contain only {' and '.join(sorted(required))}")

    if paths["read_only"] & paths["read_write"]:
        errors.append("read_only and read_write must not overlap")
    if {"/", "/sandbox"} & paths["read_write"]:
        errors.append("do not grant broad write access to / or /sandbox")
    if landlock.get("compatibility") != "best_effort":
        errors.append("landlock compatibility must be best_effort")
    return errors


def cmd_check_fs_policy(args: argparse.Namespace) -> int:
    path = Path(args.file)
    if not path.is_file():
        print(f"{path} does not exist yet.", file=sys.stderr)
        return 1
    try:
        policy = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        print(f"{path} is not valid YAML: {exc}", file=sys.stderr)
        return 1

    errors = fs_policy_errors(policy)
    if errors:
        print("Policy design needs work:")
        for error in errors:
            print(f"- {error}")
        return 1
    print("FILESYSTEM_POLICY_EXERCISE_OK")
    return 0


# What OpenClaw's own skill lint asks of a description (src/skills/workshop/skill-lint.ts
# in the pinned OpenClaw release): at most 160 bytes, and not opening with "This skill".
# The word list is that file's NO_OP_WORDS. The name rule is from OpenClaw's
# docs/tools/creating-skills.md; 64 characters is the limit of NemoClaw's skill installer.
SKILL_DESCRIPTION_BYTES = 160
SKILL_NAME_LENGTH = 64
_SKILL_NAME_RE = re.compile(r"[a-z0-9-]+")
_SKILL_OPENS_WITH_ITSELF_RE = re.compile(r"(?:this|a|the) skill\b", re.IGNORECASE)
_SKILL_PRAISE_RE = re.compile(
    r"\b(?:powerful|comprehensive|robust|seamless(?:ly)?|cutting-edge|state-of-the-art"
    r"|be thorough|make sure to)\b",
    re.IGNORECASE,
)
# A description written without quotes that has a colon and a space inside it.
_SKILL_BARE_COLON_RE = re.compile(r"^description:[ \t]*[^\"'|>\s][^\n]*: ", re.MULTILINE)


def skill_errors(folder: Path) -> list[str]:
    """Check the name and description of the skill in ``folder``.

    Returns one plain line for each rule broken. An empty list means none.
    """
    path = folder / "SKILL.md"
    if not path.is_file():
        return [f"{path} does not exist yet"]
    lines = path.read_text(encoding="utf-8").splitlines()
    closing = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if not lines or lines[0].strip() != "---" or closing is None:
        return ["frontmatter: line 1 must be `---`, with a second `---` line to close it"]
    block = "\n".join(lines[1:closing])
    try:
        document = yaml.compose(block, Loader=yaml.SafeLoader)
        fields = yaml.safe_load(block)
    except yaml.YAMLError:
        if _SKILL_BARE_COLON_RE.search(block):
            return [
                "description: it has a colon followed by a space, so put the whole "
                "description in double quotes"
            ]
        return [
            'frontmatter: write it as `name: ...` and `description: "..."`, one per line, '
            'with no `"` inside the description'
        ]
    if not isinstance(fields, dict):
        return ["frontmatter: it needs a `name:` line and a `description:` line"]

    errors = []
    expected = folder.resolve().name
    name = "" if fields.get("name") is None else str(fields["name"]).strip()
    if not name:
        errors.append("name: add a `name:` line")
    else:
        if not _SKILL_NAME_RE.fullmatch(name):
            errors.append(f"name: `{name}` must be lowercase letters, digits and hyphens only")
        if len(name) > SKILL_NAME_LENGTH:
            errors.append(
                f"name: {len(name)} characters is too long; the limit is {SKILL_NAME_LENGTH}"
            )
        if name != expected:
            errors.append(f"name: `{name}` must be the same as the folder, `{expected}`")

    description = fields.get("description")
    if not isinstance(description, str) or not description.strip():
        errors.append("description: add a `description:` line that says when to use the skill")
        return errors
    description = description.strip()
    value = next((v for k, v in document.value if k.value == "description"), None)
    if value is not None and value.end_mark.line > value.start_mark.line:
        errors.append("description: keep it on one line")
    size = len(description.encode("utf-8"))
    if size > SKILL_DESCRIPTION_BYTES:
        errors.append(
            f"description: {size} bytes is too long; keep it to {SKILL_DESCRIPTION_BYTES} "
            "or fewer, with the situations first"
        )
    if _SKILL_OPENS_WITH_ITSELF_RE.match(description):
        errors.append(
            'description: open with the situations the skill is for, not with "This skill"'
        )
    praise = sorted({word.lower() for word in _SKILL_PRAISE_RE.findall(description)})
    if praise:
        errors.append(
            f"description: take out `{'`, `'.join(praise)}`; say when to use the skill instead"
        )
    return errors


def cmd_check_skill(args: argparse.Namespace) -> int:
    folder = Path(args.folder)
    errors = skill_errors(folder)
    if errors:
        print("The skill needs work:")
        for error in errors:
            print(f"- {error}")
        return 1
    print(f"OK: the name and description of `{folder.resolve().name}` follow the rules.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="claw", description="Lab helpers for the workshop shell.")
    subparsers = parser.add_subparsers(dest="command", required=True, metavar="command")

    setup = subparsers.add_parser("setup", help="ask for the NVIDIA API key and install the course")
    setup_mode = setup.add_mutually_exclusive_group()
    setup_mode.add_argument("--force", action="store_true", help="run again even if already set up")
    setup_mode.add_argument(
        "--prepare",
        action="store_true",
        help="check this host and get it ready for NemoClaw's installer; installs nothing",
    )
    setup.set_defaults(func=cmd_setup)

    onboarded = subparsers.add_parser(
        "setup-check", help="check that onboarding left the sandbox this course uses"
    )
    onboarded.set_defaults(func=cmd_setup_check)

    create = subparsers.add_parser("sandbox-create", help="create a sandbox and wait until Ready")
    create.add_argument("name")
    create.add_argument("--policy", required=True, help="policy YAML file")
    create.add_argument("--provider", help="attach this OpenShell provider")
    create.add_argument("--timeout", type=int, default=180, help="seconds to wait (default 180)")
    create.set_defaults(func=cmd_sandbox_create)

    probe = subparsers.add_parser(
        "inference-check", help="check that a model answers through a sandbox's own route"
    )
    probe.add_argument("sandbox", nargs="?", help="sandbox name (default: the course sandbox)")
    probe.add_argument(
        "--timeout",
        type=float,
        default=INFERENCE_CHECK_TIMEOUT,
        help="seconds to wait for NemoClaw's model request (default: %(default)s)",
    )
    probe.add_argument(
        "--during-setup",
        action="store_true",
        help="run even while setup is running (setup.sh uses this for its own last step)",
    )
    probe.set_defaults(func=cmd_inference_check)

    name = subparsers.add_parser("nvidia-provider", help="print the NVIDIA-backed provider name")
    name.set_defaults(func=cmd_nvidia_provider)

    add = subparsers.add_parser("policy-add", help="merge network entries into a running sandbox")
    add.add_argument("sandbox")
    add.add_argument("file", help="YAML file with network policy entries")
    add.set_defaults(func=cmd_policy_add)

    check = subparsers.add_parser("check-fs-policy", help="grade the filesystem policy exercise")
    check.add_argument("file")
    check.set_defaults(func=cmd_check_fs_policy)

    skill = subparsers.add_parser("check-skill", help="check a skill's name and description")
    skill.add_argument("folder", help="the folder that holds SKILL.md")
    skill.set_defaults(func=cmd_check_skill)

    for module_name in COMMAND_MODULES:
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError as exc:
            if exc.name != module_name:
                raise
            continue
        module.add_commands(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"claw {args.command}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
