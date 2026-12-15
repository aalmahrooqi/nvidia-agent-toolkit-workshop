---
title: "What Is OpenShell?"
subtitle: "The sandbox runtime that keeps AI agents from going rogue"
minutes: 20
---

![A cartoon lobster on a desk holds up a green shield with a padlock on it, beside a keyboard and a monitor showing code.](/assets/images/openshell-guard.png)

## What you will do

- Say what [OpenShell](https://docs.nvidia.com/openshell/v0.0.116/about/overview) is and where it fits in the NemoClaw stack
- Use the core `openshell` commands for sandboxes, logs, policy, and providers
- List [sandboxes](https://docs.nvidia.com/openshell/v0.0.116/sandboxes/manage-sandboxes) and run commands inside one
- Read sandbox [logs](https://docs.nvidia.com/openshell/v0.0.116/observability/accessing-logs) and recognize a denied request
- View a sandbox [policy](https://docs.nvidia.com/openshell/v0.0.116/reference/policy-schema) and name its four sections
- List [inference providers](https://docs.nvidia.com/openshell/v0.0.116/sandboxes/manage-providers)

## Before you start

Complete [Set Up Your Environment](/learn/setup) first; it creates the course sandbox. Every command block is a cell: press **Run** and its output appears underneath. You can edit a cell before running it. `$CLAW_SANDBOX` holds the name of the course sandbox.


---

## 1. What is OpenShell?

OpenShell is the **sandbox runtime** that creates isolated environments for AI agents and
enforces security policies on everything they do. Think of it as a container runtime
built for AI agent safety.

In [Why a Sandbox](/learn/why-a-sandbox) you saw that an agent without a sandbox has the
same access as the user who launched it. OpenShell removes that implicit trust and replaces
it with explicit, auditable policy controls; see the
[OpenShell Overview](https://docs.nvidia.com/openshell/v0.0.116/about/overview) for the design rationale.

When you run an AI agent inside an OpenShell sandbox:

- The agent **cannot access files** outside its allowed paths
- The agent **cannot reach network endpoints** unless the policy explicitly allows them
- The agent **runs as a non-root user** with restricted system calls
- Every denied network request is **logged** so you can audit what happened

![A user prompt enters an agent sandbox that holds the agent harness. Under the sandbox sits the OpenShell control layer, with filesystem access and network access, on an in-silicon enforcement boundary. Guarded arrows link the sandbox to AI models above and to the internet on the right. Three notes say that all agent actions are monitored, that the agent cannot reach or modify the controls, and that each agent runs under an explicit policy.](/assets/diagrams/openshell-control-layer.png)

The stack map in [the first lesson](/learn/agent-harness) shows where OpenShell fits among
the three products. OpenShell is the **dashed line** on that map: the boundary the harness
runs inside. It doesn't know what the agent does, only what the agent is **allowed** to do.
The policies you write in this course define that boundary.
For how the layers communicate, see
[How OpenShell Works](https://docs.nvidia.com/openshell/v0.0.116/about/how-it-works).

---

## 2. Check the version

Start with the command that confirms OpenShell is installed.

```bash
openshell --version
```

The CLI is organized into **sandbox commands** (`sandbox`, `service`, `forward`, `logs`,
`policy`, `settings`, `provider`) and **gateway commands** (`gateway`, `status`, `whoami`,
`inference`, `doctor`). In this course, you'll use the sandbox commands extensively.

---

## 3. Sandboxes

Each sandbox has its own filesystem, network namespace, and security policy, so one agent
cannot interfere with another. In this section you list sandboxes and run commands in one.
See [Manage Sandboxes](https://docs.nvidia.com/openshell/v0.0.116/sandboxes/manage-sandboxes)
for the full lifecycle documentation.

### List sandboxes

See what's currently running:

```bash
openshell sandbox list
```

You should see the course sandbox, named `agent`. The **Phase** column tells you whether it is ready to use.

```check
task: "OpenShell lists the course sandbox and reports it as Ready."
command: |
  openshell sandbox list | awk -v name="$CLAW_SANDBOX" 'NR > 1 && $1 == name' | grep -q Ready
hint: "Look at the Phase column. If the sandbox is missing, go back to [Set Up Your Environment](/learn/setup) and run its check: it says what to do next."
success: "The course sandbox is Ready."
```

### Run a command inside a sandbox

The most important command — run something inside the isolated environment:

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" -- whoami
```

```check
task: "Commands inside the sandbox run as the `sandbox` user, not `root`."
command: |
  [ "$(openshell sandbox exec -n "$CLAW_SANDBOX" -- whoami | tr -d '[:space:]')" = sandbox ]
hint: "Run the `whoami` command above and read its output."
success: "Privilege is dropped inside the sandbox."
```

List `/sandbox/`, the agent's working directory:

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" -- ls -la /sandbox/
```

You should see `.openclaw` (OpenClaw runtime config) and `.nemoclaw` (NemoClaw state).

### Upload files

`openshell sandbox upload` copies files from your host into a sandbox. This is how skills
(SKILL.md files) and configuration get deployed. The course helper uses it for you in the
last two lessons, when you build real integrations.

---

## 4. Observability: logs

Sandbox logs are your primary debugging tool. Every network decision, SSH connection,
and policy evaluation is logged. When an agent can't reach an endpoint in production,
the logs tell you what happened and why. See [Accessing Logs](https://docs.nvidia.com/openshell/v0.0.116/observability/accessing-logs)
for advanced filtering and streaming options.

```bash
openshell logs "$CLAW_SANDBOX" --since 5m
```

A first line that starts with `Warning: log buffer contains only the last` is a standing notice,
not an error: the command reads the last 200 log lines (`-n` changes the number) and applies
`--since` to those.

### Reading a log line

Each log line follows this structure:

```
[timestamp] [source] [LEVEL] [target] message [key=value ...]
```

Security events, such as network connections, HTTP requests, and policy changes, are OCSF
(Open Cybersecurity Schema Framework) events, printed in a one-line shorthand. This line is a
denied connection:

```text
[1775014132.690] [sandbox] [OCSF ] [ocsf] NET:OPEN [MED] DENIED /usr/bin/curl(64) -> httpbin.org:443 [policy:- engine:opa] [reason:no matching policy]
```

To read the logs, find `DENIED`: the policy blocked something. Then read three things: who
(the binary, `/usr/bin/curl`), where (the destination, `httpbin.org:443`), and why (the
`reason`, `no matching policy`).

---

## 5. Policy management

Policies define what a sandbox can and cannot do. A sandbox's filesystem, process, and network
boundaries are declared in one policy YAML file. If you create a sandbox without `--policy`,
OpenShell applies the default policy built into the sandbox image, which was not written
for your agent. Writing precise policies is
the core skill you'll build in this course. See
[Policy Customization](https://docs.nvidia.com/openshell/v0.0.116/sandboxes/policies) for the
full configuration guide.

### View the current policy

Print the active policy of the course sandbox:

```bash
openshell policy get "$CLAW_SANDBOX" --full
```

You should see the policy's version, hash, and status, then a `---` line and the policy as YAML.

### Incremental policy updates

Current OpenShell builds include `openshell policy update` for targeted runtime edits. Use it when you need to add or remove one network rule without replacing the whole policy document.

```text
openshell policy update agent --add-endpoint api.github.com:443:read-only:rest:enforce
openshell policy update agent --add-allow 'api.github.com:443:GET:/repos/**'
```

Reserve `openshell policy set` for reviewed policy files. Use `openshell policy update` for narrow, auditable runtime changes.

### Policy structure

Every policy in this course has four sections:

| Section | What it controls | Static or Dynamic? |
|---------|-----------------|-------------------|
| `filesystem_policy` | Which paths the sandbox can read/write | **Static** — locked at creation |
| `landlock` | Kernel-level [filesystem enforcement](https://docs.nvidia.com/openshell/v0.0.116/reference/policy-schema) mode | **Static** — locked at creation |
| `process` | User identity (`sandbox` or a numeric non-root ID, never `root`) | **Static** — locked at creation |
| `network_policies` | Which endpoints the sandbox can reach | **Dynamic** — hot-reloadable |

Check them against your own sandbox: in the `--full` output above, the YAML under the `---`
line contains `filesystem_policy`, `landlock`, `process`, and `network_policies`.

OpenShell 0.0.116 also accepts an optional `network_middlewares` section, which this
course does not use.

> 💡 **Next:** the [Sandbox Policies](/learn/sandbox-policies) lesson teaches you how to write each policy
> section from scratch.

---

## 6. Inference providers

A [provider](https://docs.nvidia.com/openshell/v0.0.116/sandboxes/manage-providers) keeps the
real API key for a model on the host. NemoClaw onboarding created the one here,
`nemoclaw-nvidia-prod-v1`, and attached it to the course sandbox. The sandbox holds only a
placeholder, not the key; you see this for yourself in
[Sandbox Policies](/learn/sandbox-policies).

```bash
openshell provider list
```

```check
task: "OpenShell has at least one inference provider configured."
command: |
  [ "$(openshell provider list | awk 'NR > 1 && NF' | wc -l)" -ge 1 ]
hint: "Onboarding creates the provider. If the list is empty, run `nemoclaw status` in a cell to see what NemoClaw reports."
success: "A provider is registered with the gateway."
```

---

## 7. Gateway health

One more command helps when something looks wrong. The OpenShell gateway runs on the host:
it controls the sandboxes, gives each one its policy, and keeps the keys. Check if it is
healthy:

```bash
openshell status
```

---

## 8. CLI quick reference

The local training environment uses the same OpenShell binaries, policies, and CLI as production.

| Command | What it does |
|---------|-------------|
| `openshell --version` | Show installed version |
| `openshell sandbox list` | List all sandboxes |
| `openshell sandbox create --name N --policy P --detach` | Create a sandbox without attaching to it |
| `openshell sandbox exec -n N -- CMD` | Run a command in a sandbox |
| `openshell sandbox delete N` | Delete a sandbox |
| `openshell sandbox upload N SRC DST` | Upload files to sandbox |
| `openshell logs N --since T` | View sandbox logs |
| `openshell policy get N --full` | Show the active policy's version, hash, and status, then the full policy YAML |
| `openshell policy set N --policy F --wait` | Apply a policy (hot-reloads network policies on a running sandbox) |
| `openshell provider list` | List inference providers |
| `openshell status` | Gateway health |
| `openshell policy update N --add-endpoint ...` | Add a targeted runtime policy rule |

---

## What you have

- A way to run any command inside the sandbox: `openshell sandbox exec`
- A way to read the logs: find `DENIED`, then who, where, and why
- The course sandbox's policy, and the names of its four sections
- The provider that keeps the real API key on the host, outside the sandbox

## Next

Continue to [Sandbox Policies](/learn/sandbox-policies) to write a complete security policy
and test each part of it on a live sandbox.

---
**Sources:**
[OpenShell Overview](https://docs.nvidia.com/openshell/v0.0.116/about/overview) ·
[How OpenShell Works](https://docs.nvidia.com/openshell/v0.0.116/about/how-it-works) ·
[Manage Sandboxes](https://docs.nvidia.com/openshell/v0.0.116/sandboxes/manage-sandboxes) ·
[Manage Providers](https://docs.nvidia.com/openshell/v0.0.116/sandboxes/manage-providers) ·
[Policy Customization](https://docs.nvidia.com/openshell/v0.0.116/sandboxes/policies) ·
[Accessing Logs](https://docs.nvidia.com/openshell/v0.0.116/observability/accessing-logs) ·
[GitHub](https://github.com/NVIDIA/OpenShell)
