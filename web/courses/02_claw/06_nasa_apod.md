---
title: "Build an Agent: NASA APOD"
subtitle: "A persona, one skill and one network rule"
minutes: 30
---

You build a second agent, NASA Explorer, that answers questions about NASA's **Astronomy
Picture of the Day** (APOD). It is a small, real integration: one endpoint,
`api.nasa.gov/planetary/apod`, one method, `GET`, and NASA's public, rate-limited `DEMO_KEY`,
so no credential is involved. You build it from three parts: a persona, a skill, and a
network rule.

The five questions from [What Makes an OpenClaw Agent](/learn/what-makes-an-agent), answered
for this agent:

| The question | This agent |
|---|---|
| Who am I? | The `SOUL.md` you read and install |
| How do I work here? | None. This agent was given only a `SOUL.md` |
| How do I do this task? | One skill, `nasa-apod` |
| What have I learned? | Nothing yet: this agent has no `MEMORY.md`, and no `AGENTS.md` telling it to keep notes |
| What am I allowed to do? | The sandbox policy, plus the one rule this lesson adds |

## What you will do

- Create a second agent from a persona, its [SOUL.md](https://docs.openclaw.ai/concepts/soul)
- Read its [SKILL.md](https://docs.openclaw.ai/tools/creating-skills) and say what the frontmatter and the body are for
- Add a [network policy](https://docs.nvidia.com/openshell/v0.0.116/reference/policy-schema) entry for one API endpoint
- Install the skill in that agent's [workspace](https://docs.openclaw.ai/concepts/agent-workspace) and ask the agent a question
- Say what the skill, the policy, and the install each control

## Before you start

Complete [What Makes an OpenClaw Agent](/learn/what-makes-an-agent) first. This lesson adds an
agent, a network rule, and a skill to the sandbox named in `$CLAW_SANDBOX`. The persona and
the skill come with the course, under `$CLAW_COURSE_DIR/tracks/04-integrations`.

---

## 1. Its soul

The skill is installed for one agent, so that agent comes first. Its persona is a
[SOUL.md](https://docs.openclaw.ai/concepts/soul). Read it:

```bash
cat "$CLAW_COURSE_DIR/tracks/04-integrations/souls/nasa-explorer.md"
```

It is short and it is all voice: tone, how brief, and one line the agent will not cross. How
to call NASA is left to the skill.

`claw agent-create` creates the `nasa-apod` agent through OpenClaw (`openclaw agents add`
and `openclaw agents set-identity`), then writes that SOUL.md into its workspace. If the
agent already exists, the command only checks that its identity (NASA Explorer, 🔭),
workspace, and SOUL.md match.

```bash
claw agent-create "$CLAW_SANDBOX" nasa-apod
```

**Expected result:** an `Agent:` line saying the agent was created, or, on a second run, that
it already matches.

```check
task: The `nasa-apod` agent exists, and its identity, workspace, and SOUL.md match the course's files.
command: claw agent-verify "$CLAW_SANDBOX" nasa-apod
hint: "Run the `claw agent-create` cell above. `claw agent-verify \"$CLAW_SANDBOX\" nasa-apod` names any mismatch. If this lesson created the agent and the run was cut short, run that cell again with `--repair` added at the end."
success: The agent is in place, with the persona you read.
```

Now list the new agent's folder:

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" -- ls -la /sandbox/.openclaw/workspace-nasa-apod
```

**Expected result:** `SOUL.md`, with no `AGENTS.md` and no `MEMORY.md` beside it. A second
agent starts with only what you give it.

---

## 2. Its skill

Every skill lives in its own directory and is defined by
[`SKILL.md`](https://docs.openclaw.ai/tools/creating-skills). The file starts with YAML
frontmatter, whose opening `---` must be on line 1. The frontmatter tells OpenClaw *whether*
to load the skill; the body tells the agent *how* to use it.

Look at the first five lines: the frontmatter, between the two `---` lines. The `name` and
`description` lines are what the model has when it decides whether to use the skill.

```bash
head -n 5 "$CLAW_COURSE_DIR/tracks/04-integrations/skills/nasa-apod/SKILL.md"
```

Then read the whole file:

```bash
cat "$CLAW_COURSE_DIR/tracks/04-integrations/skills/nasa-apod/SKILL.md"
```

**What the file holds:**

- **Frontmatter `description`**: tells the model when the skill applies.
- **`requires.bins: ["curl"]`**: keeps the skill ineligible when its HTTP client is missing.
- **Body**: the API calls, the response fields, presentation rules, and error handling.
- **Key**: NASA's public `DEMO_KEY` only.

---

## 3. The policy

OpenShell [sandboxes](https://docs.nvidia.com/openshell/v0.0.116/sandboxes/manage-sandboxes) run in a **zero-trust networking environment**: outbound access requires an explicit
[network policy](https://docs.nvidia.com/openshell/v0.0.116/reference/policy-schema), which the egress proxy checks before a request leaves the sandbox.

Before you add a rule, make the request once and watch the proxy block it:

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 10 -- curl -4 -sS --max-time 10 'https://api.nasa.gov/planetary/apod?api_key=DEMO_KEY'
```

**Expected result:** curl fails and reports a 403 from the CONNECT proxy, because no APOD
rule exists yet.

This is the narrow entry the course adds: one host, one port, one method, one path, and
two binaries. `node` is the program that runs OpenClaw, so that line covers OpenClaw and
anything it starts; [Sandbox Policies](/learn/sandbox-policies) explains why a rule names
`node` and not `openclaw`.

```yaml
network_policies:
  nasa_apod:
    name: nasa_apod
    endpoints:
      - host: api.nasa.gov
        port: 443
        protocol: rest
        enforcement: enforce
        rules:
          - allow:
              method: GET
              path: /planetary/apod
    binaries:
      - path: /usr/bin/curl
      - path: /usr/local/bin/node
```

`claw agent-policy-add` adds that entry to the live policy. It never replaces an entry
that is already there.

```bash
claw agent-policy-add "$CLAW_SANDBOX" nasa-apod
```

The output shows the `openshell policy update` command the course helper ran, then
`ADDED`. On a second run the entry is already there, so no command runs and the output
starts with `PRESERVED`.

```check
task: The sandbox's policy holds the `nasa_apod` entry shown above, added by you or already there.
command: claw agent-policy-status "$CLAW_SANDBOX" nasa-apod
hint: Run the `claw agent-policy-add` cell above. If the entry is present but differs from the one shown above, the command will not replace it.
success: The sandbox may reach `GET api.nasa.gov/planetary/apod`.
```

With the rule in place, give the proxy a few seconds, then repeat the request. This time
the response is piped through `claw validate-json apod`, which accepts it only if it is a
usable APOD document: the text fields are there, the date is a date, and the media links
are HTTPS.

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 45 -- \
  curl -4 -fsS --max-time 45 'https://api.nasa.gov/planetary/apod?api_key=DEMO_KEY' \
  | claw validate-json apod
```

**Expected result:** the JSON document, then `APOD_OK` with its date, title, and media
type. `DEMO_KEY` allows 30 requests an hour and 50 a day, and every cell, check, and agent
turn that calls NASA spends at least one. On a 429 the quota is used up: continue with
section 4 and come back to this step later.

```check
task: A live APOD request from inside the sandbox returns a usable document.
command: openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 15 -- curl -4 -fsS --max-time 15 'https://api.nasa.gov/planetary/apod?api_key=DEMO_KEY' | claw validate-json apod --quiet
hint: "A 403 means the `nasa_apod` rule is missing. A 429 means the `DEMO_KEY` quota for this address (30 requests an hour, 50 a day) is used up, so continue and check again later. A 5xx is NASA's own outage; wait a few seconds and check again. Each press of Check spends one request."
success: The policy allows the request and the response is usable.
```

A validated response means the live API returned usable APOD data through the `nasa_apod`
rule. Network-policy updates are hot-reloadable, so adding the rule did not require
sandbox recreation.

---

## 4. Install the skill

OpenClaw can install a skill for one agent from a directory inside the sandbox. This is the command, where `<name>` is your sandbox's name:

```text
openshell sandbox exec -n <name> --no-tty -- \
  openclaw skills install /sandbox/path/to/nasa-apod --agent nasa-apod
```

`--agent nasa-apod` puts the skill in that agent's workspace; a shared install takes `--global` instead. `claw agent-skill-deploy` uploads the skill directory into the sandbox, runs this install for the `nasa-apod` agent, and checks the result:

```bash
claw agent-skill-deploy "$CLAW_SANDBOX" nasa-apod
```

**Expected result:** the skill is installed, or on a second run found identical and left
alone, and the command ends with `SKILL_SCOPE_READY`.

Ask OpenClaw how that agent resolves the skill. Look for `"source": "openclaw-workspace"`,
`"eligible": true`, and `"modelVisible": true`:

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 25 --no-tty -- openclaw skills info nasa-apod --agent nasa-apod --json
```

```check
task: The `nasa-apod` skill is installed in the `nasa-apod` agent's workspace and its model can see it.
command: claw agent-skill-status "$CLAW_SANDBOX" nasa-apod
hint: "Run the `claw agent-skill-deploy` cell above. If it printed `NOT READY`, read the line before it for the reason. If it reports an unknown agent id, the running gateway has not loaded the new agent yet: run `nemoclaw \"$CLAW_SANDBOX\" gateway restart` in a cell, then run the deploy cell again. If this lesson installed the skill and the run was cut short, run that cell again with `--repair` added at the end."
success: The skill is in one agent's workspace and matches the course's file.
```

---

## 5. Ask the agent

The agent, the rule, and the skill are in place. Ask the question this lesson was built for.
This cell calls the model; it can take a minute, and the reply appears when the turn has
finished.

```bash
nemoclaw "$CLAW_SANDBOX" agent --agent nasa-apod \
  -m "What is today's Astronomy Picture of the Day?"
```

**Expected result:** a reply in the persona's voice with the picture's title and date, a
short summary, and a link.

If this reports an unknown agent id even though the agent check passed, run `nemoclaw "$CLAW_SANDBOX" gateway restart` and send the prompt again. If the cell errors because the gateway is down, check it with `openshell sandbox exec -n "$CLAW_SANDBOX" -- openclaw gateway health`. If it reports `pairing required` or `scope upgrade pending approval`, wait a few seconds and run it again.

Each run with `--agent nasa-apod` continues the same session.

Wait for the reply above, then print the OpenClaw dashboard address. It carries a sign-in token, so treat it like a password. The dashboard listens on the host the sandbox runs on; to open it from another computer, forward its port first, as the output explains. Then inspect the resulting entry in the Dashboard **Sessions** view.

```bash
claw dashboard-url
```

**Try these prompts** by editing the `-m` text in the agent cell above and running it again:

- *"What's today's Astronomy Picture of the Day?"*
- *"Show me the NASA photo from last Christmas"*
- *"Show me the NASA photo from Christmas 2025"*

> **Why `--agent nasa-apod`?** The skill is installed only for that agent's workspace. An agent turn needs to be told which agent or session it is for: with nothing selected it stops with `No target session selected`, and naming another agent reaches one that cannot see the skill.

---

## 6. What just happened

```text
1. OpenClaw loads SOUL.md         → The persona you read in section 1
2. OpenClaw discovers SKILL.md    → APOD instructions that use DEMO_KEY
3. User asks about APOD           → Agent selects the nasa-apod skill
4. Agent builds the curl command  → HTTPS GET with fail-fast and max-time flags
5. Sandbox runs the request       → Traffic traverses the egress proxy
6. Proxy evaluates policy         → Only GET /planetary/apod is allowed
7. NASA returns JSON              → The skill tells the agent to reject error documents
8. Agent formats the result       → Title, summary, media link, and credit
```

`claw validate-json` ran only in this page's own requests; inside an agent turn, the only guard on the response is the skill's instruction. A skill teaches behavior, policy controls egress, and the install makes the skill visible to one agent; these are separate controls. Only the skill is per agent. The `nasa_apod` rule belongs to the sandbox's policy, so `main` and every other agent in this sandbox can now make the same request to `api.nasa.gov`.

---

## What you have

- A `SOUL.md` and a `SKILL.md` you have read, and what each one is for
- A second agent, `nasa-apod`, with its own workspace
- One narrow network rule, and the same request seen blocked and then allowed
- A skill installed in that one agent's workspace, and an answer from the agent that used it

## Next

Continue to [Build Another: Daily Financial Briefing](/learn/daily-financial-briefing). You
build another agent from the same three parts, with five APIs and less explanation.

---
**Sources:**
[NASA APOD API](https://api.nasa.gov/) ·
[Creating Skills (SKILL.md Spec)](https://docs.openclaw.ai/tools/creating-skills) ·
[SOUL.md](https://docs.openclaw.ai/concepts/soul) ·
[Network Policy Schema](https://docs.nvidia.com/openshell/v0.0.116/reference/policy-schema)
