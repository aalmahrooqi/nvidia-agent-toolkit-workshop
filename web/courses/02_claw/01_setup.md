---
title: "Set Up Your Environment"
subtitle: "Install NemoClaw and answer its onboarding wizard"
minutes: 20
# This is the one lesson whose shell cells are handed the key.
keys: [NVIDIA_API_KEY]
---

The labs in the rest of this course need the NemoClaw stack and its `agent` sandbox on this
host. On this page you install them the way a new user does: one command, then NemoClaw's
onboarding wizard asks you a few questions. You need one thing: an NVIDIA API key. The
presenter will provide you a key.

## What you will do

- Check that this host is ready for the installer
- Run the installer in the page's terminal and answer the onboarding wizard
- Confirm that the sandbox is Ready and that a model answers through it

## 1. Get the host ready

The installer is strict about the host it runs on. This cell checks the tools the installer
needs and takes away other users' write access to the folders it installs programs into,
which it would otherwise refuse to use. It does not install NemoClaw.

```bash
claw setup --prepare
```

It ends with `Ready for the installer.` If it prints `Already set up` instead, this host was
set up when it was launched, and you can go straight to step 3.

Setup needs a host with no other NemoClaw release on it. A fresh workshop instance is exactly
that.

> NemoClaw reports each completed operation to NVIDIA as telemetry unless it is told not to.
> To opt out for the whole course, the workshop site has to be started with
> `NEMOCLAW_DISABLE_TELEMETRY=1` in its environment; every cell and the terminal inherit it.
> On a workshop instance, whoever launched it made that choice; on your own host, set it when
> you start the site.

## 2. Install and onboard

Press **Run in shell**. A terminal opens at the bottom of the page and runs NemoClaw's
installer, the command its
[Quickstart](https://docs.nvidia.com/nemoclaw/latest/user-guide/openclaw/get-started/quickstart)
gives a new user:

```terminal
curl -fsSL https://www.nvidia.com/nemoclaw.sh | NEMOCLAW_INSTALL_TAG=v0.0.145 NEMOCLAW_SANDBOX_NAME=agent bash
```

`NEMOCLAW_INSTALL_TAG` pins the release this course is written for. `NEMOCLAW_SANDBOX_NAME`
makes `agent` the sandbox name the wizard suggests.

The installer asks one question right away, then installs the `nemoclaw` and `openshell`
commands, which takes a few minutes. After that it starts the onboarding wizard,
`nemoclaw onboard`. Type your answers in the terminal:

| When you see | Do this |
|---|---|
| `Type 'yes' to accept the NemoClaw license and third-party software notice` | Type `yes` and press Enter. This one comes first, before anything is installed |
| `Select your agent:` | Press Enter for OpenClaw |
| `Select your inference provider:` | Press Enter for NVIDIA Endpoints |
| `NVIDIA API Key:` | Paste your key and press Enter. Each character shows as `*` |
| `Choose model` | Press Enter for the suggested model |
| `Sandbox name` | Press Enter to take `agent`, the name in brackets |
| `Choose an action:` | Press Enter to apply the configuration |
| `Enable web search for your agent?` | Press Enter for no web search |
| `Available messaging channels:` | Press Enter to skip them |
| `Resource profiles:` | Press Enter for no profile |
| `Policy tier` | Press Enter for Balanced |
| `Presets` | Press Enter |

To paste in the terminal, use Cmd+V on a Mac, or Ctrl+Shift+V on Windows and Linux.

After `Resource profiles:` the wizard builds the sandbox, which takes 5 to 15 minutes. The
last two questions come after that. After the last one the wizard works for another minute or
two, at times without printing anything. It ends with a long summary that starts with
`OpenClaw is ready`, and the `claw-lab` prompt comes back. Scroll up in the terminal if that
first line is out of view.

Keep this page open until then. The terminal belongs to this page and stops if you leave or
reload it.

### Where your key goes

| Place | Holds your key? |
|---|---|
| The wizard, while it runs | Yes, in memory only |
| OpenShell on this host | Yes. Its gateway stores the key, and OpenShell swaps it in for the placeholder as an approved model request leaves the sandbox |
| The workshop site | Only if you saved the key in a field on a page, as in *Agents from Scratch*. It stays in memory until the site restarts |
| Cells in every later lesson of this course | No |
| The sandbox the agent runs in | No. It sees a placeholder |
| Any file in the course folder | No |

That second-to-last row is the idea the whole course builds on. You will prove it yourself in
[Sandbox Policies](/learn/sandbox-policies).

## 3. Confirm it worked

When the terminal shows `OpenClaw is ready`, check the result:

```bash
openshell sandbox list
```

Then ask NemoClaw what it set up. It lists each sandbox it manages, with the provider and
model that sandbox was set up to use:

```bash
nemoclaw status
```

You should see `agent` with a line that starts `Inference (configured):`. The last lines are about
`cloudflared`, an optional public tunnel that this course does not use. Leave it as it is.

```check
task: "The course sandbox is Ready and a model answers through the sandbox's own route."
command: |
  set -o pipefail
  claw setup-check || exit 1
  openshell sandbox list | awk -v name="$CLAW_SANDBOX" 'NR > 1 && $1 == name' | grep -q Ready || { echo "The $CLAW_SANDBOX sandbox is not Ready yet."; exit 1; }
  claw inference-check
hint: "If the wizard is still running, finish it, then check again. If the check says what to do next, do that. If the wizard was interrupted, see the list below."
success: "The environment is ready. The rest of the course builds on this sandbox."
```

### If something goes wrong

- **The installer stops before the wizard starts:** its last lines say why. Fix the cause,
  then press **Run in shell** again. Use the command on this page, not one the installer
  prints: those leave out the release pin.
- **You left or reloaded the page while the wizard was running:** open the **Terminal** bar at
  the bottom of the page and run `nemoclaw onboard --resume`. It continues from the step that
  was interrupted. If it says there is no session to resume, run the check above: it says
  what to do next.
- **The wizard rejects your key:** it offers `retry`. Press Enter and paste the key again.
- **You cancelled the wizard, or gave an answer you want to change:** in the terminal, run
  `nemoclaw agent destroy --yes`, with the sandbox name you chose in place of `agent`. Then
  run `nemoclaw onboard --fresh` and answer as in the table.

### Set up without the wizard

If the wizard cannot finish on this host, the course can install the same stack without
asking anything: it gives the answers in the table for you. If the wizard already created a
sandbox, remove it first, or the cell only reports `Already set up`: run
`nemoclaw agent destroy --yes` in the terminal. Then save your key and run the cell.

```key
name: NVIDIA_API_KEY
label: NVIDIA API key
placeholder: Paste the key from the presenter
hint: The presenter will provide you a key. The site keeps it in memory for this browser until the site restarts, and never writes it to disk. Setup hands it to OpenShell.
```

```bash
claw setup
```

Setup takes several minutes, mostly downloading sandbox images. It keeps running if you leave
this page, and running the cell again shows its progress. When it prints `Setup complete.`,
run the check in step 3. If it stops with an error, the last lines name the step that failed:
fix the cause, then change the cell to `claw setup --force` and run it. The full log is at
`~/claw-setup.log`, and it never contains your key.

## What you have

- NemoClaw, OpenShell, and OpenClaw installed on this host
- A sandbox named `agent` that is Ready, with a model that answers through it
- Your key held by OpenShell on the host, and a placeholder inside the sandbox

## Next

Continue to [What Is OpenShell?](/learn/what-is-openshell).
