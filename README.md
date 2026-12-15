<!--
SPDX-FileCopyrightText: Copyright (c) 2024-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
SPDX-License-Identifier: Apache-2.0
-->

# Agentic AI 101

Two hands-on courses for NVIDIA Solution Architects, delivered as a web site that works like
a notebook. The first builds an AI agent from scratch in plain Python. The second is a
half-day course on [NemoClaw](https://docs.nvidia.com/nemoclaw/latest/),
[OpenShell](https://docs.nvidia.com/openshell/), and [OpenClaw](https://docs.openclaw.ai/). It
opens by showing where the agent from the first course sits among those three, then takes
you from the install to a policy-constrained agent that calls real APIs.

Course 2 is a distillation of the full `claw-training-assets` course (47 notebooks, about 18
hours). It follows one path: hosted NVIDIA Endpoints inference, with OpenClaw as the agent.

## The Stack

```
┌─────────────────────────┐
│  NemoClaw CLI           │  ← You type commands here (deploy, manage, monitor)
│  (Deploy & Manage)      │
├─────────────────────────┤
│  OpenShell              │  ← Creates sandboxes, enforces policies, routes inference
│  (Sandbox Runtime)      │
├─────────────────────────┤
│  OpenClaw               │  ← The agent harness
│  (Inside the Sandbox)   │
└─────────────────────────┘
```

The managed course unit is NemoClaw `v0.0.145`, OpenShell `0.0.116`, and OpenClaw `2026.10.5`.
[`versions.yaml`](versions.yaml) is the source of truth for every pin.

## Course Map

Course 1, *Agents from Scratch*, is eight lessons under
[`web/courses/01_agents/`](web/courses/01_agents/). Course 2,
*Run Agents Safely with NVIDIA Agent Toolkit*, is seven lessons under
[`web/courses/02_claw/`](web/courses/02_claw/):

| Lesson | What you do | Time |
|---|---|---|
| 1. From Your Agent to an Agent Harness | Name what you built in Course 1, see the ready-made harnesses NemoClaw can install, and place OpenShell and NemoClaw around it | 10m |
| 2. Set Up Your Environment | Install the pinned stack, answer NemoClaw's onboarding wizard to create the `agent` sandbox, prove first inference | 20m |
| 3. What Is OpenShell? | Drive the sandbox runtime from its CLI | 20m |
| 4. Sandbox Policies | Write a filesystem, process, and network policy, then prove each domain | 45m |
| 5. What Makes an OpenClaw Agent: SOUL.md, Skills, and Memory | Change the agent's persona, repair and install a skill, and put a fact in its memory | 35m |
| 6. Build an Agent: NASA APOD | Build a second agent from a persona, one skill, and one network rule | 30m |
| 7. Build Another: Daily Financial Briefing | Build another from the same parts, with five APIs and five rules | 20m |

Run them in order: each one assumes the one before it. Lessons 1 to 4 build the sandbox,
lesson 5 opens the agent inside it, and lessons 6 and 7 build two more agents from the
parts lesson 5 teaches.

## Quick Start

```bash
git clone <this-repo-url> claw-training-distilled
cd claw-training-distilled
```

### Prerequisites

Course 1 needs only uv and an NVIDIA API key. The first lesson of Course 2 needs only uv.
Everything else below is for the rest of Course 2.

- Linux (Ubuntu 24.04 is the validated distro, including a Brev instance) or Apple Silicon macOS
- A running Docker Engine, Docker Desktop, or Colima
- Node.js 22.19 or newer
- [uv](https://docs.astral.sh/uv/), `curl`, `git`, and `strings` (the `binutils` package on
  Ubuntu, the Xcode Command Line Tools on macOS)
- An NVIDIA inference API key (the workshop presenter provides it)
- A host with no other NemoClaw release, and no other NemoClaw sandboxes, on it
- Network access to `ghcr.io` (the sandbox image), `github.com`, and `registry.npmjs.org`
  (the NemoClaw installer builds its CLI from source)

The NemoClaw installer refuses to install into a directory that other users can write to,
and it checks every parent directory too. `setup.sh` removes that access from directories
under your home. Where the directory is one it does not change (your home directory itself,
or anything outside it), it stops before the install and names it. That is the usual case with a Homebrew Node.js on macOS, whose
`/opt/homebrew/bin` is group-writable: run `chmod go-w` on the directories setup lists, or use
a Node.js installed under your home directory (for example with nvm). On Linux, a Node.js
outside your home needs nothing from you: the installer switches npm to `~/.npm-global` by
itself.

### Run setup from a terminal (optional)

```bash
export NVIDIA_API_KEY=<key from the presenter>     # or copy .env.example to .env and fill it in
./setup.sh
```

`setup.sh` checks the host, installs the Python environment, installs the pinned NemoClaw release,
onboards a sandbox named `agent`, verifies the NemoClaw and OpenShell versions, and has NemoClaw
send one model request from inside the sandbox. It is safe to re-run: when the pinned release and the
sandbox already exist, it only re-verifies. You can also skip this step and run setup from the
site's Setup lesson.

NemoClaw sends operation telemetry to NVIDIA by default. `export NEMOCLAW_DISABLE_TELEMETRY=1`
before `./setup.sh`, and before starting the site, turns it off.

### Workshop site

Both courses run as a web site that works like a notebook: every code block is a cell you can
edit and run, with the output underneath.

```bash
uv run python -m web.server      # then open http://127.0.0.1:3000
```

When editing lessons, add `--dev`. Changes to the Markdown files, templates, and static
files then show up when you refresh the page, with no restart. A lesson that fails to parse
is reported in the server log and the last good version keeps being served.

```bash
uv run python -m web.server --dev
```

| Course | What it covers | Cells |
|---|---|---|
| 1. Agents from Scratch | Build an agent in plain Python, one piece at a time: a bare model call, memory, tools, web search, the agent loop, guardrails, and why an agent needs a sandbox | Python, sharing one kernel per lesson |
| 2. Run Agents Safely with NVIDIA Agent Toolkit | Connect the agent from Course 1 to the products that run one in production, then install NemoClaw, put a sandbox around an agent, learn what the agent is made of (SOUL.md, skills, memory), and build two | Shell commands, each run as its own cell; the opening lesson uses Python cells |

- **Lessons** are Markdown files under [`web/courses/`](web/courses/), one folder per course.
  A `bash` block is a shell cell. In a lesson with `kernel: python`, a `python` block is a
  Python cell, and all of a lesson's Python cells share variables. A `check` block is a
  graded check whose grading code stays on the server. A `key` block is a field for an API
  key. A `solution` block renders collapsed. An `agent-map` block draws the agent as it is
  built up through Course 1, and a `stack-map` block draws where that agent sits in the
  NemoClaw stack. Every step in both courses is a cell, except the install step of Course 2's
  Setup lesson, which is a `terminal` block.
  Course 1 sets `shell: false` in its `course.yaml` and has no terminal. Course 2 sets
  `shell: true`: each page has an optional terminal in a drawer at the bottom, closed until
  the learner opens it, and a `terminal` block types its command there. The drawer's
  top edge can be dragged, or moved with the arrow keys, to change the terminal's height.
- **Course 2 lessons share one layout.** Every lesson has the same `##` headings in the same
  order: What you will do, an optional Before you start, numbered steps, What you have, and
  Next.
- **API keys** entered in the page are kept in server memory for that browser until the site
  restarts. They are never written to disk or sent back. They reach that browser's Python cells,
  unless the lesson's front matter narrows them with `keys` (`keys: []` gives none), and
  shell cells only on a lesson that lists them under `keys`. Course 1
  needs an NVIDIA API key; a Tavily key is optional.
- **Course 2 setup happens in the page.** Its Setup lesson runs NemoClaw's installer in the
  page's terminal, and the learner answers its onboarding wizard there. The lesson also keeps
  a key field and a cell that runs `setup.sh` with no questions, so running `./setup.sh`
  beforehand is optional. That lesson is the only one whose shell cells receive the key.
- **Shell cells** in Course 2 run in `lab/`, a scratch folder for the files learners write.
  **`claw`** ([`web/lab.py`](web/lab.py)) is a small helper on their PATH.
- **The server** is one Python process with no build step. It runs code on the host, so it
  binds to loopback and refuses any other address unless `CLAW_WEB_TOKEN` is set or the
  address is a private one behind a login (`--behind-login`, which the Brev Launchable uses).
  With neither, it answers only when the page is opened as `localhost`, `127.0.0.1`, or
  `[::1]`. Under any other host name, such as one a reverse proxy or tunnel passes through,
  every page gets `403: Forbidden` until you set `CLAW_WEB_TOKEN`.

### Notebooks

The Jupyter notebooks in `tracks/` are what most of the Course 2 lessons were converted
from. They have **not** been ported to NemoClaw v0.0.145: they still prove inference through
`inference.local` and attach NemoClaw's provider to a lab sandbox, neither of which works on
this release. The lessons have also been shortened, one has been replaced, and one has been removed since the
conversion, so the notebooks no longer match the site step for step
([What Changed From the Full Course](#what-changed-from-the-full-course)). Use the site. The
policy files, skills, and personas under `tracks/` are still the ones the lessons use.

### Deploy as a Brev Launchable

To hand learners a one-click environment instead, publish the course as a
[Brev Launchable](https://docs.nvidia.com/brev/concepts/launchables).
[`launchable/README.md`](launchable/README.md) lists the builder settings, and
[`launchable/bootstrap.sh`](launchable/bootstrap.sh) is the setup script it runs: it installs the
prerequisites a fresh Brev VM lacks, prepares the host for NemoClaw, calls `setup.sh` when a key
was supplied at launch, starts fetching the sandbox images, and starts the workshop site.

## What Changed From the Full Course

| Course 2 lesson | Source in `claw-training-assets` |
|---|---|
| From Your Agent to an Agent Harness | New in this repository; not taken from the full course |
| `setup.sh` | Replaces the Module 2 onboarding notebooks for one platform path |
| What Is OpenShell? | Module 4's notebook, shortened to 8 cells and 3 checks. Left out: the `cli-demo` sandbox the notebook creates and deletes, the cells that print help text, and most of the reference prose |
| Sandbox Policies | Module 4's filesystem, network, process, and inference policy notebooks, merged into one lesson of 22 cells and 8 checks. Left out: cells that showed what the cell or check beside them already shows |
| What Makes an OpenClaw Agent: SOUL.md, Skills, and Memory | New in this repository. It replaces *NemoClaw with OpenClaw*, the lesson made from Module 5's three OpenClaw-branch notebooks, and keeps three of that lesson's steps: the first message to the agent, the workspace listing, and the skill list. `nemoclaw status` moved to Set Up Your Environment. The rest repeated Setup, What Is OpenShell?, and Sandbox Policies |
| Build an Agent: NASA APOD | Module 6's NASA APOD notebook, rebuilt around the three parts the agent is made from, at 12 cells and 4 checks. Left out: the response-validator exercise and two direct API probes |
| Build Another: Daily Financial Briefing | Module 6's briefing notebook at about half the length, 7 cells and 4 checks. One API probe is a cell, and the check still runs all five. Left out: the two sample briefings and the scheduling walk-through |

These differ in substance, not just in packaging:

- **What Makes an OpenClaw Agent is not in the source notebooks.** It teaches the agent's own
  files (`SOUL.md`, skills, and the memory files) on `main`, the agent the sandbox came with,
  and it is where the learner first talks to the agent. Its exercise is to repair a skill,
  graded by `claw check-skill`. The lesson it replaced inspected the deployment layer by
  layer.
- **What Is OpenShell? creates no sandbox.** The source notebook creates and deletes a
  `cli-demo` sandbox. On the site, the first sandbox a learner creates is `policy-lab`, in
  Sandbox Policies.
- **Sandbox Policies uses one lab sandbox for policy.** The four source notebooks each created
  their own preview sandbox. The merged lesson writes one policy, creates a single `policy-lab`
  sandbox from it, and proves the filesystem, process, and network rules there. The credential
  proof runs against the managed `agent` sandbox, because only NemoClaw's own sandbox has the
  NVIDIA provider attached.
- **NASA APOD and Daily Financial Briefing act when run.** The source notebooks ask for an
  opt-in (`ALLOW_MUTATIONS`, `MUTATION_TARGET`) before they change the sandbox. The lesson
  cells do not; they still never overwrite an agent, skill, or policy entry that exists,
  unless you add `--repair` to the agent or skill cell.
- **NASA APOD has no response-validator exercise.** The source notebook has the learner write
  a Python validator for the API response. The lesson does not, because the agent never runs
  that code. The lesson's own requests are still checked by `claw validate-json apod`.
- **The two skills and two personas are shorter than in the full course.** Each skill's
  `description` is one line of under 160 characters, and each persona keeps its voice and
  its limits: the task steps it repeated are in the skill. These are the rules lesson 5
  teaches. The files are under `tracks/04-integrations/`, and the notebooks read the same
  ones. An agent built from the earlier files no longer matches: rerun its agent cell and
  then its skill cell with `--repair` added.
- **Not carried over:** Module 1's Concepts and Architecture notebooks, the Hermes and Deep
  Agents Code branches, the harness comparison module,
  the OpenShell deep dives, the Infrastructure Evidence Monitor, and production operations.

## Repository Structure

```
claw-training-distilled/
├── setup.sh                 # Install, onboard, first inference (also run by the Setup lesson)
├── launchable/              # Brev Launchable setup script and builder settings
├── web/                     # Workshop site: Markdown lessons, runnable cells, graded checks
├── tracks/                  # Policy files and skills the lessons use, plus the source notebooks
│   ├── 01-concepts-architecture/
│   ├── 02-openshell-runtime/
│   ├── 03-nemoclaw/
│   └── 04-integrations/
├── shared/                  # Notebook helpers: setup(), run_command(), policy utilities
├── manifests/course.yaml    # Graph of the source notebooks (the site's order is the file order in web/courses/)
├── scripts/                 # Structure and manifest validators
├── tests/                   # Pytest suite
├── versions.yaml            # Pinned versions
└── feature_status.yaml      # Upstream support vs. course verification evidence
```

## Development

```bash
uv sync --extra dev

# Validate every notebook and learner Markdown file
find tracks -name '*.ipynb' -o -name '*.md' | xargs uv run python scripts/check_notebooks.py

# Validate the course manifest and version pins
uv run python scripts/validate_manifests.py

# Run tests and lint
uv run pytest tests/ -x -q
uv run ruff check .
```

Notebook conventions are in [`docs/STYLE_GUIDE.md`](docs/STYLE_GUIDE.md). Start a new notebook from
`templates/notebook_template.ipynb`.

## Verification Status

The test suite passes, including `setup.sh` run end to end against stand-ins for the
installer, `nemoclaw`, and `openshell`. The move to NemoClaw v0.0.145 was made from the
upstream source and documentation: **`setup.sh` and the Course 2 lessons have not yet been
run against a live v0.0.145 sandbox.** That includes every cell of What Makes an OpenClaw
Agent, which was written from the pinned sources. Run the course once on a fresh host, and
do one test Launchable deploy, before delivering it. [`docs/UPSTREAM_STATUS.md`](docs/UPSTREAM_STATUS.md)
lists what changed in this release and what the course does about it.

## License

Apache-2.0. See [LICENSE](LICENSE) for details. The NVIDIA Sans font files in
[`web/static/fonts/`](web/static/fonts/) are not covered by that license; see the
[NOTICE](web/static/fonts/NOTICE.txt) beside them.
