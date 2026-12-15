---
title: "Build Another: Daily Financial Briefing"
subtitle: "Five APIs, five rules, one persona"
minutes: 20
---

This lesson builds another agent from the same parts as NASA Explorer, with less
explanation at each step. The five questions from
[What Makes an OpenClaw Agent](/learn/what-makes-an-agent), answered for this agent:

| The question | This agent |
|---|---|
| Who am I? | The `SOUL.md` you read and install |
| How do I work here? | None. This agent was given only a `SOUL.md` |
| How do I do this task? | One skill, `daily-briefing` |
| What have I learned? | Nothing yet: this agent has no `MEMORY.md`, and no `AGENTS.md` telling it to keep notes |
| What am I allowed to do? | The sandbox policy, plus the five rules this lesson adds |

## What you will do

- Read a persona and create the Market Brief agent with it
- Read a skill that calls five public APIs
- Add five read-only network rules and test them from inside the sandbox
- Install the skill and ask the agent for a morning briefing

## Before you start

Complete [What Makes an OpenClaw Agent](/learn/what-makes-an-agent) and
[Build an Agent: NASA APOD](/learn/nasa-apod) first. This lesson adds another agent, five
network rules, and a skill to the same sandbox, the one `$CLAW_SANDBOX` names.

---

## 1. What you are building

A **morning financial briefing agent** that:

- Calls **5 live APIs** for real market, news, weather, and holiday data
- Presents the data with a **"Wall Street analyst" personality** ([SOUL.md](https://docs.openclaw.ai/concepts/soul))
- Follows a **structured briefing format** every time
- Uses **zero credentials**: every API is free and auth-free

**Multi-API composition** means a single [skill](https://docs.openclaw.ai/tools/creating-skills) calls several independent services
and synthesizes their responses into one unified output. The agent orchestrates
sources in sequence, handles partial failures, and merges results, all declared in
the SKILL.md.

### The APIs

| API | What it provides | Auth | Endpoint |
|-----|-----------------|------|----------|
| **CoinGecko** | Bitcoin, Ethereum, Solana prices + 24hr change | None | `api.coingecko.com` |
| **Frankfurter** | USD→EUR, GBP, JPY, CNY exchange rates | None | `api.frankfurter.dev` |
| **Hacker News** | Top 5 tech stories | None | `hacker-news.firebaseio.com` |
| **Open-Meteo** | Weather for a configurable city | None | `api.open-meteo.com` |
| **Nager.Date** | Upcoming US public holidays | None | `date.nager.at` |

---

## 2. Its soul

Read the persona. It sets the voice and where the lines are; the steps of the briefing are
in the skill.

```bash
cat "$CLAW_COURSE_DIR/tracks/04-integrations/souls/financial-analyst.md"
```

`claw agent-create` works as it did for NASA Explorer: it creates the `financial-analyst`
agent with its identity (Market Brief, 📊) and this SOUL.md, or checks one that already
exists.

```bash
claw agent-create "$CLAW_SANDBOX" financial-analyst
```

**Expected result:** an `Agent:` line saying the agent was created, or, on a second run, that
it already matches.

```check
task: The `financial-analyst` agent exists, and its identity, workspace, and SOUL.md match the course's files.
command: claw agent-verify "$CLAW_SANDBOX" financial-analyst
hint: "Run the `claw agent-create` cell above. `claw agent-verify \"$CLAW_SANDBOX\" financial-analyst` names any mismatch. If this lesson created the agent and the run was cut short, run that cell again with `--repair` added at the end."
success: The Market Brief agent has the persona you read.
```

---

## 3. Its skill

Read the skill. The `name` and `description` lines at the top are what the model has when
it decides to use the skill; the body is the procedure for the briefing.

```bash
cat "$CLAW_COURSE_DIR/tracks/04-integrations/skills/daily-briefing/SKILL.md"
```

---

## 4. The policy

OpenShell [sandboxes](https://docs.nvidia.com/openshell/v0.0.116/sandboxes/manage-sandboxes) deny all outbound network traffic by default, so each API
the agent calls needs an explicit [network policy](https://docs.nvidia.com/openshell/v0.0.116/reference/policy-schema) entry, and the course adds one per API.
`access: read-only`, which the NASA APOD entry did not use, limits the agent to `GET`,
`HEAD`, and `OPTIONS` requests. That is coarser than the NASA entry: any path on the host
can be read. To narrow an entry, list the paths the skill calls under `rules`, as the NASA
APOD entry does.

All five entries have this shape. The other four are `frankfurter`, `hackernews`,
`open_meteo`, and `nager_date`, each with its own host from the table in section 1:

```yaml
network_policies:
  coingecko:
    endpoints:
      - host: api.coingecko.com
        port: 443
        protocol: rest
        enforcement: enforce
        access: read-only
    binaries:
      - path: /usr/bin/curl
      - path: /usr/local/bin/node
```

As for NASA APOD, `claw agent-policy-add` adds the entries that are missing and never
replaces one that is already there.

```bash
claw agent-policy-add "$CLAW_SANDBOX" financial-analyst
```

**Expected result:** `ADDED` and the five entry names, or `PRESERVED` on a second run.

```check
task: The sandbox's policy holds all five briefing entries in the shape shown above, added by you or already there.
command: claw agent-policy-status "$CLAW_SANDBOX" financial-analyst
hint: Run the `claw agent-policy-add` cell above. An entry reported as present but different is never replaced by the lesson.
success: Every required API rule matches before any live probe.
```

Before you install the skill, check that one API answers through its rule. This is the raw
data the agent turns into a briefing. The probe pipes its response through
`claw validate-json`, which prints the JSON and accepts it only when the whole shape is
usable. Run it once the policy check above passes.

Crypto prices: Bitcoin, Ethereum, and Solana with 24-hour change. **Expected result:** a USD price for all three, then `COINGECKO_OK`.

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 15 -- \
  curl -fsS --max-time 15 'https://api.coingecko.com/api/v3/simple/price'\
'?ids=bitcoin,ethereum,solana&vs_currencies=usd&include_24hr_change=true' \
  | claw validate-json coingecko
```

The check below sends the same kind of request to all five APIs. These are free public
services, so an occasional rate-limit answer is normal: wait and run it again.

```check
task: All five APIs answer from inside the sandbox with JSON that passes its shape validator.
command: |
  openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 15 -- curl -fsS --max-time 15 'https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,ethereum,solana&vs_currencies=usd&include_24hr_change=true' | claw validate-json coingecko --quiet & p1=$!
  openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 15 -- curl -fsSL --max-time 15 'https://api.frankfurter.dev/v1/latest?from=USD&to=EUR,GBP,JPY,CNY' | claw validate-json frankfurter --quiet & p2=$!
  openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 15 -- curl -fsS --max-time 15 'https://hacker-news.firebaseio.com/v0/topstories.json' | claw validate-json hackernews --quiet & p3=$!
  openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 15 -- curl -fsS --max-time 15 'https://api.open-meteo.com/v1/forecast?latitude=37.37&longitude=-121.96&current=temperature_2m,wind_speed_10m,relative_humidity_2m&temperature_unit=fahrenheit' | claw validate-json open_meteo --quiet & p4=$!
  openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 15 -- curl -fsS --max-time 15 'https://date.nager.at/api/v3/NextPublicHolidays/US' | claw validate-json nager_date --quiet & p5=$!
  failed=0
  for pid in $p1 $p2 $p3 $p4 $p5; do wait "$pid" || failed=1; done
  [ "$failed" = 0 ]
hint: The output names each API that passed. A 403 means that API's policy entry is missing; a 429 is the public service rate-limiting you, so wait and check again. A 5xx or a timeout is that service's own outage, not your policy. The skill moves on from a failed source, so continue and check again later.
success: All five sources answer through their rules with usable JSON.
```

---

## 5. Install the skill

`claw agent-skill-deploy` installs the skill the way [NASA APOD](/learn/nasa-apod) described,
this time with `--agent financial-analyst`. It deploys only to an agent that passes the
check in section 2:

```bash
claw agent-skill-deploy "$CLAW_SANDBOX" financial-analyst
```

**Expected result:** as for NASA APOD, the command ends with `SKILL_SCOPE_READY`. The skill
is scoped to the financial-analyst workspace, so the deployment does not alter unrelated
agent personas.

If the deploy step reports an unknown agent id, run `nemoclaw "$CLAW_SANDBOX" gateway restart` in a cell and rerun it.

```check
task: The `daily-briefing` skill is installed in the `financial-analyst` agent's workspace and visible to its model.
command: claw agent-skill-status "$CLAW_SANDBOX" financial-analyst
hint: Run the `claw agent-skill-deploy` cell above. If it printed `NOT READY`, read the line before it for the reason. If this lesson installed the skill and the run was cut short, run that cell again with `--repair` added at the end.
success: The daily-briefing skill is scoped to the financial-analyst workspace.
```

---

## 6. Ask the agent

Ask the Market Brief agent for its briefing, once the agent, policy, and skill checks above
have passed.

```bash
nemoclaw "$CLAW_SANDBOX" agent --agent financial-analyst \
  -m "Give me today's morning briefing"
```

The reply appears when the turn has finished. Expect the skill's five sections, from
Market Snapshot to Recommendations. The persona asks for a source beside every number, so
a number without one may not be live.

On an unknown agent id, run `nemoclaw "$CLAW_SANDBOX" gateway restart` and send the prompt again. If the gateway is down, check it with `openshell sandbox exec -n "$CLAW_SANDBOX" -- openclaw gateway health`. On `pairing required` or `scope upgrade pending approval`, wait a few seconds and run it again. If the briefing is still not working, rerun the probe above and run `openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 30 -- openclaw skills check --agent financial-analyst` in a cell.

**Try these prompts** by editing the `-m` text in the agent cell above and running it again:

- *"Give me today's morning briefing"*
- *"What's happening in the crypto markets right now?"*
- *"Summarize the top Hacker News stories for me"*

> **Why `--agent financial-analyst`?** The daily-briefing skill belongs to that agent's workspace. Other agents should not inherit it implicitly.

OpenClaw can also run the briefing on a schedule: `openclaw cron create` takes a cron
expression, a prompt, and the agent to run it (see
[Automations](https://docs.openclaw.ai/automation/cron-jobs)). Creating a job needs an
admin approval that NemoClaw never gives automatically, so no cell here creates one.

---

## 7. Real-world connection

This pattern scales to any domain:

| Use case | APIs | Personality |
|----------|------|-------------|
| **Sales briefing** | CRM API, calendar, email | "Concise account manager" |
| **DevOps morning** | GitHub, PagerDuty, CloudWatch | "Terse ops engineer" |
| **Research digest** | arXiv, Semantic Scholar, HN | "Academic summarizer" |
| **Customer prep** | Salesforce, LinkedIn, news | "Customer success analyst" |

The [skill](https://docs.openclaw.ai/tools/creating-skills) provides the data sources. The [SOUL.md](https://docs.openclaw.ai/concepts/soul) provides the lens. The [network policy](https://docs.nvidia.com/openshell/v0.0.116/reference/policy-schema)
controls what the agent reaches. All three pieces are visible, auditable, and
version-controllable.

---

## What you have

- The Market Brief agent, with the financial-analyst persona as its SOUL.md
- Five read-only network rules in the sandbox's policy, one for each API
- The `daily-briefing` skill in that agent's workspace, visible to its model
- A morning briefing from the agent, written from live data

## Next

This is the last lesson of the course. You installed the stack, put a sandbox around an
agent, learned what the agent is made of (SOUL.md, skills, memory), and built two.

---
**Data Sources:**
[CoinGecko API](https://www.coingecko.com/en/api) ·
[Frankfurter API](https://frankfurter.dev/) ·
[Hacker News API](https://github.com/HackerNews/API) ·
[Open-Meteo API](https://open-meteo.com/) ·
[Nager.Date API](https://nagerholidays.com/api)

**OpenClaw Docs:**
[Creating Skills](https://docs.openclaw.ai/tools/creating-skills) ·
[SOUL.md Concepts](https://docs.openclaw.ai/concepts/soul) ·
[Agent Workspaces](https://docs.openclaw.ai/concepts/agent-workspace) ·
[Multi-Agent](https://docs.openclaw.ai/concepts/multi-agent) ·
[Cron Scheduling](https://docs.openclaw.ai/automation/cron-jobs)

**OpenShell Docs:**
[Network Policy Schema](https://docs.nvidia.com/openshell/v0.0.116/reference/policy-schema) ·
[Policy Customization](https://docs.nvidia.com/openshell/v0.0.116/sandboxes/policies) ·
[Security Best Practices](https://docs.nvidia.com/openshell/v0.0.116/security/best-practices)

**NemoClaw Docs:**
[CLI Command Reference](https://docs.nvidia.com/nemoclaw/latest/user-guide/openclaw/reference/commands) ·
[Gateway and Secret Controls](https://docs.nvidia.com/nemoclaw/latest/user-guide/openclaw/security/security-controls/gateway-authentication-controls)
