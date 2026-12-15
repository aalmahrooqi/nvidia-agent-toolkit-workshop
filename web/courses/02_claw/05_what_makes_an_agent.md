---
title: "What Makes an OpenClaw Agent: SOUL.md, Skills, and Memory"
subtitle: "The files an agent is made of, and what happens when you change them"
minutes: 35
---

In *Agents from Scratch* (Course 1) your agent was one file. An OpenClaw agent is a folder,
and OpenClaw builds the prompt from that folder on every turn.

| The question | In Course 1 | In OpenClaw | The model sees it |
|---|---|---|---|
| Who am I? | `SYSTEM_PROMPT` | `SOUL.md` | Every turn |
| How do I work here? | also `SYSTEM_PROMPT` | `AGENTS.md` | Every turn |
| How do I do this task? | The tool description you typed into the prompt | A skill: `skills/<name>/SKILL.md` | Its name and description; the rest when a task matches |
| What have I learned? | Nothing lasting: the `history` list was gone at restart | `MEMORY.md` and `memory/<date>.md` | `MEMORY.md` every turn; the daily notes when the agent looks them up |
| What am I allowed to do? | Nothing held it ([Why a Sandbox](/learn/why-a-sandbox)) | The OpenShell policy | The rules are not in the prompt. They are enforced from outside |

The agent can rewrite the first four. It cannot change the fifth.

In Linux terms, OpenShell is the kernel, the harness is user space, and NemoClaw is the
installer. The agent fits the same picture:

| On a Linux box | In an OpenClaw agent |
|---|---|
| Your home directory | The workspace |
| Your shell profile | `SOUL.md` and `AGENTS.md` |
| `man` pages: one line in the index, the page when you need it | Skills: the description is always in view, the body is read when needed |
| A notes file | `MEMORY.md` and `memory/` |
| What root set: permissions and the firewall | The OpenShell policy |

## What you will do

- Send the agent its first message
- Change its voice by writing a `SOUL.md`
- Repair a skill, install it, and have the agent use it
- Put a fact in the agent's memory and get it back in a new conversation

## 1. Meet the agent

The sandbox came with one agent, `main`. Everything on this page is done on it.

Three command lines reach the stack. Each answers a different question:

| Command line | Layer | Ask it |
|---|---|---|
| `nemoclaw` | Install and lifecycle | What did the managed deployment set up? |
| `openshell` | The sandbox | Is the sandbox healthy, and what policy applies? |
| `openclaw` | The agent harness | Are the agent's gateway, config and sessions healthy? |

OpenClaw runs its own gateway, a service inside the sandbox that serves the agent's
sessions. It is not the OpenShell gateway, which
runs on the host. `nemoclaw <name> gateway restart` restarts this one.

Send `main` its first message. This cell calls the model; it can take a minute.

```bash
nemoclaw "$CLAW_SANDBOX" agent --agent main \
  -m "Who are you, and how do you like to work? Answer in two sentences."
```

You should see a reply in the agent's stock voice when the turn has finished. If the cell
reports `pairing required` or `scope upgrade pending approval`, wait a few seconds and run
it again. Pairing is OpenClaw's gateway approving a new client, here the `openclaw` command.

Each run with `--agent main` continues the same conversation. That is a session: the
conversation list you kept in [Memory](/learn/memory), saved on disk.

> For a back-and-forth chat, `nemoclaw agent connect` puts you inside the sandbox (`agent`
> is its name) and `openclaw tui` starts OpenClaw's terminal UI. It needs a real terminal,
> so it does not run in a cell.

## 2. The agent's folder

The agent is a folder of Markdown files, its **workspace**. `$CLAW_WORKSPACE` holds the
path of `main`'s. List it:

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" -- ls -la "$CLAW_WORKSPACE"
```

You should see `SOUL.md` and `AGENTS.md`, with `IDENTITY.md`, `USER.md` and `POLICY.md`
beside them. You may also see `TOOLS.md` and `HEARTBEAT.md`. There is no `MEMORY.md` yet.

- `IDENTITY.md` is the agent's name card.
- `USER.md` is what the agent has learned about you. It is loaded with every session, and
  step 5 comes back to it.
- `TOOLS.md` and `HEARTBEAT.md` are leftovers that this OpenClaw release no longer uses.
- `POLICY.md` is a summary of the network rules that NemoClaw wrote at setup for the agent
  to read. The policy itself is enforced by OpenShell, outside this folder.

Config and sessions live in `/sandbox/.openclaw`. The workspace is the folder inside it
that defines the agent.

## 3. SOUL.md: who the agent is

`SOUL.md` is the agent's voice, its persona. Change the file and the next answer changes.

This cell saves the stock persona to your lab folder the first time it runs, then prints
it:

```bash
[ -s soul-original.md ] || openshell sandbox exec -n "$CLAW_SANDBOX" -- cat "$CLAW_WORKSPACE/SOUL.md" > soul-original.md
cat soul-original.md
```

You should see lines such as "Have opinions" and "Remember you're a guest".

A good `SOUL.md` follows three rules:

| Rule | Good line | Bad line |
|---|---|---|
| **Voice only.** Tone, opinions, how brief, where the lines are. Working rules go in `AGENTS.md`, task steps in a skill | "Say plainly when something is a bad idea." | "Fetch the picture with `curl`, then give its title and date." |
| **Short and sharp.** | "Lead with the answer." | "You have many years of experience helping customers succeed." |
| **Every line changes an answer.** | "Skip filler." | "Maintain professionalism at all times." |

This cell writes a five-line persona and puts it in place. Change the lines first if you
like.

```bash
[ -s soul-original.md ] || openshell sandbox exec -n "$CLAW_SANDBOX" -- cat "$CLAW_WORKSPACE/SOUL.md" > soul-original.md
cat > my-soul.md <<'EOF'
# SOUL.md

You are a field engineer who has done this install a hundred times.

- Lead with the answer. Keep it short unless the task sets a format.
- Say plainly when something is a bad idea, and why.
- No greetings and no sign-offs.
EOF
openshell sandbox exec -n "$CLAW_SANDBOX" -- sh -c 'cat > "$1/SOUL.md"' _ "$CLAW_WORKSPACE" < my-soul.md
```

You should see **Done** and no output.

```check
task: The main agent's SOUL.md is the file you wrote.
command: openshell sandbox exec -n "$CLAW_SANDBOX" -- cat "$CLAW_WORKSPACE/SOUL.md" | diff -q - my-soul.md
hint: "Run the cell that writes `my-soul.md` again. It also copies the file into the sandbox, so the two match."
success: "The agent reads your persona on its next turn."
```

Ask the same question again, in a conversation of its own. This cell calls the model.

```bash
nemoclaw "$CLAW_SANDBOX" agent --agent main --session-key soul-check \
  -m "Who are you, and how do you like to work? Answer in two sentences."
```

You should see the same question answered in a different voice. `--session-key` starts a
separate conversation, so the first answer is not in front of the model and the only thing
that changed is the file.

## 4. Skills: how the agent learns a task

A skill is a folder with a `SKILL.md`: written instructions for using tools the agent
already has. It adds no tool, no network access and no key. The model is given each
skill's name and description, and reads the rest of the file only when a task matches.

List `main`'s skills:

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 20 -- sh -lc 'openclaw skills list --agent main | sed -n 1,60p'
```

You should see a table with Status, Skill, Description and Source. For a row marked
"ready", the Description column is what the model has when it decides. A row marked "needs
setup" is missing something it asks for (a program, a key or a setting) and is not offered
to the model.

A good skill follows four rules:

1. **Trigger.** The name and description are all the model sees before it picks a skill.
   Name: lowercase with hyphens, same as the folder. Description: one line, at most 160
   characters, opening with the situations it is for, never "This skill ...".
   - Good: "Today's NASA astronomy picture, an APOD for a given date, or a space photo
     request: fetch title, date, summary and image URL with curl."
   - Bad: "This skill is a powerful NASA integration that helps the agent answer
     questions."
2. **Steps.** The body is a procedure: ordered steps, each with the command and how to
   tell it worked, then how the answer should look. Say what to do, not how to be an AI.
3. **Only the task.** Voice goes in `SOUL.md`, facts about the user go in memory, keys go
   nowhere in a skill. No praise words, no dated notes.
4. **No access.** A skill gives instructions, not tools, network or keys. Read someone
   else's skill before you install it.

Keep the description short: when the list of skills gets long, OpenClaw keeps the names
and shortens or drops the descriptions. A skill can also list programs under
`requires.bins`. That checks that a program is installed; it does not install it.

### Repair a skill

This cell writes a practice skill, `call-notes`. Fix it in the cell, then run it:

```bash
mkdir -p skill-practice/call-notes
cat > skill-practice/call-notes/SKILL.md <<'EOF'
---
name: Helper
description: "This skill is a powerful helper for notes."
---
# Call notes

You are a cheerful pirate. Start every reply with "Arr!".
The user's customer is Acme Robotics, and they care about data residency.

When the user pastes notes from a customer call, reply with three sections:

1. Decisions: one line each.
2. Actions: one line each, with an owner and a date.
3. Open questions.

Before you reply, check that every action has an owner. Put any action without one under Open questions.
EOF
```

Four things to fix:

- The name: make it the same as the folder.
- The description: one line that says when to use the skill, kept in quotes.
- The pirate line: it belongs in `SOUL.md`.
- The line about the customer: it belongs in memory, and step 5 puts it there.

```check
task: Your call-notes skill has a name that matches its folder, a one-line description that says when to use it, and nothing that belongs in SOUL.md or in memory.
command: |
  claw check-skill skill-practice/call-notes || exit 1
  if grep -qiE 'pirate|acme' skill-practice/call-notes/SKILL.md; then
    echo "Still in the file: the voice line, the fact about the customer, or both. They belong somewhere else."; exit 1
  fi
hint: "`claw check-skill skill-practice/call-notes` prints one line for each rule that is still broken."
success: "The skill holds only the task. The voice and the customer fact go where they belong."
```

```solution
---
name: call-notes
description: "Notes from a customer call, a meeting recap, or a follow-up to write: turn raw notes into decisions, actions with owners, and open questions."
---
# Call notes

When the user pastes notes from a customer call, reply with three sections:

1. Decisions: one line each.
2. Actions: one line each, with an owner and a date.
3. Open questions.

Before you reply, check that every action has an owner. Put any action without one under Open questions.
```

This cell installs the skill for `main`, and only if it passes the same test as the check:

```bash
claw check-skill skill-practice/call-notes \
  && ! grep -qiE 'pirate|acme' skill-practice/call-notes/SKILL.md \
  && nemoclaw "$CLAW_SANDBOX" skill install ./skill-practice/call-notes
```

You should see an `OK` line from `claw check-skill`, then
`Validated SKILL.md (name: call-notes, 1 file(s))`. If you see only the `OK` line, one of
the two lines that belong elsewhere is still in the file.

See what the agent now has:

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 25 --no-tty -- openclaw skills info call-notes --agent main
```

You should see your own description, a path under `main`'s `skills/` folder, and "Visible
to model: yes". An agent's own `skills/` folder wins over every other place a skill can
load from.

```check
task: The call-notes skill is installed for the main agent and its model can see it.
command: |
  openshell sandbox exec -n "$CLAW_SANDBOX" --timeout 25 --no-tty -- openclaw skills info call-notes --agent main --json | grep -Eq '"modelVisible": *true'
hint: "Run the install cell above and wait for the `Validated SKILL.md` line, then check again."
success: "The skill's name and description are in the list the model picks from."
```

Ask the agent to use it. This cell calls the model.

```bash
nemoclaw "$CLAW_SANDBOX" agent --agent main --session-key skill-check \
  -m "/skill call-notes Acme call, Tuesday. They want a pilot in Q1. Priya sends the sizing sheet by Friday. Nobody knows who owns the security review."
```

You should see the three sections, with the security review under Open questions. `/skill
call-notes` makes OpenClaw tell the model to read that skill first.

This skill runs no command and reaches no server. The NASA skill in the next lesson calls
an API, so the policy needs a rule first. A skill gives instructions, not access.

### Try it (optional)

Send the same notes with no `/skill`, in a new conversation. This cell calls the model.

```bash
nemoclaw "$CLAW_SANDBOX" agent --agent main --session-key skill-check-2 \
  -m "Acme call, Tuesday. They want a pilot in Q1. Priya sends the sizing sheet by Friday. Nobody knows who owns the security review."
```

You should see the same three sections. Now your description alone has to make the model
pick the skill. If you get something else, the description is the line to fix.

## 5. Memory: what the agent keeps

Three different things get called memory, and only one is carried into a new
conversation.

| | The session | The summary | Memory files |
|---|---|---|---|
| What it is | Every message of one conversation, saved on disk | What OpenClaw writes in place of the older turns when a conversation gets long | Markdown notes in the agent's folder |
| In Course 1 | The `history` list you sent again each time | "Real systems summarize old turns" | "or store facts somewhere searchable" |
| In a new conversation's prompt | No | No | `MEMORY.md` yes; daily notes when the agent looks them up |

Print the memory rules the agent was given. This is your first look inside `AGENTS.md`:

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" -- sh -c 'sed -n "/^## Memory/,/^## Red Lines/p" "$1/AGENTS.md"' _ "$CLAW_WORKSPACE"
```

You should see three files named: daily notes in `memory/YYYY-MM-DD.md`, what the agent
knows about you in `USER.md`, and lasting facts in `MEMORY.md`. You should also see
`Asked to "remember this": update the daily note or relevant file`.

In those rules "main session" means a direct conversation with you, as opposed to a group
chat. Every cell on this page is a direct conversation, so `MEMORY.md` is loaded in all of
them.

The agent writes these files with its ordinary file tools, and `AGENTS.md` tells it when.
OpenClaw also saves notes by itself before it shortens a long conversation, and a nightly
background pass can move things from the daily notes into `MEMORY.md`.

This cell adds one line to `MEMORY.md` unless it is already there, then prints the file.
It is the line you took out of the skill:

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" -- sh -c \
  'grep -q "data residency" "$1/MEMORY.md" 2>/dev/null || echo "- Demo customer: Acme Robotics. They care about data residency." >> "$1/MEMORY.md"; cat "$1/MEMORY.md"' _ "$CLAW_WORKSPACE"
```

You should see the file, with the line.

```check
task: The main agent's MEMORY.md holds the line you added.
command: openshell sandbox exec -n "$CLAW_SANDBOX" -- sh -c 'grep -qi "data residency" "$1/MEMORY.md"' _ "$CLAW_WORKSPACE"
hint: "Run the cell above that adds the line to `MEMORY.md`."
success: "The fact is in a file the agent loads into every direct conversation."
```

Ask in a conversation that was never told. This cell calls the model.

```bash
nemoclaw "$CLAW_SANDBOX" agent --agent main --session-key memory-check \
  -m "Which customer am I preparing a demo for, and what do they care about? One line."
```

You should see Acme Robotics and data residency. The agent knows because `MEMORY.md` is in
the prompt. It may add that the answer comes from its memory file.

Three things to tell a customer. Memory is plain files you can read, edit and copy out;
there is no hidden store. The files survive a restart and a rebuild, and
`nemoclaw <name> destroy` deletes them. Memory does not enforce anything; the sandbox does.

### Try it (optional)

Now the agent does the writing. This cell calls the model.

```bash
nemoclaw "$CLAW_SANDBOX" agent --agent main -m "Remember this for later: the Acme demo is on Friday at 10:00."
```

Find where it wrote:

```bash
openshell sandbox exec -n "$CLAW_SANDBOX" -- sh -c \
  'cd "$1" && { grep -rn "10:00" MEMORY.md USER.md memory 2>/dev/null | grep . || echo "(nothing written: the model answered without saving a note)"; }' _ "$CLAW_WORKSPACE"
```

You should see a line in `memory/<today>.md` or in `MEMORY.md`; the model picks the file.
The daily notes are not in the prompt. The agent finds them by searching, by keyword in
this sandbox.

## 6. The policy around it

The soul, the skills and the memory are files under `/sandbox/.openclaw`, which the policy
lets the agent write. So the agent can rewrite all three, and you just did the same from
outside. The policy is the one part it cannot change, and it is why the next lesson has to
add a network rule before a skill can call NASA.

### Put the stock persona back (optional)

Later lessons do not need this. If nothing was saved, the cell changes nothing.

```bash
[ -s soul-original.md ] && openshell sandbox exec -n "$CLAW_SANDBOX" -- sh -c 'cat > "$1/SOUL.md"' _ "$CLAW_WORKSPACE" < soul-original.md
```

## What you have

- Your own persona in `main`'s `SOUL.md`, and three rules for writing one
- A skill you repaired and installed, and four rules for writing one
- A fact in `MEMORY.md` that the agent recalls in a new conversation
- The line between them: the agent can rewrite its soul, skills and memory, and it cannot
  change the policy

## Next

Continue to [Build an Agent: NASA APOD](/learn/nasa-apod). You build a second agent from
three of these parts: a `SOUL.md`, a skill and a network rule.

**Sources:**
[OpenClaw agent workspace](https://docs.openclaw.ai/concepts/agent-workspace) ·
[OpenClaw SOUL.md guide](https://docs.openclaw.ai/concepts/soul) ·
[OpenClaw skills](https://docs.openclaw.ai/tools/skills) ·
[OpenClaw memory](https://docs.openclaw.ai/concepts/memory) ·
[NemoClaw sandbox state](https://docs.nvidia.com/nemoclaw/latest/user-guide/openclaw/manage-sandboxes/state-and-backups/understand-sandbox-state) ·
[NemoClaw commands](https://docs.nvidia.com/nemoclaw/latest/user-guide/openclaw/reference/commands)
