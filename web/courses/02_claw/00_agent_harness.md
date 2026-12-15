---
title: "From Your Agent to an Agent Harness"
subtitle: "What you built has a name, and this course puts a boundary around it"
minutes: 10
kernel: python
# No cell on this page calls a model, so its cells are given no API key.
keys: []
---

In *Agents from Scratch* you wrote about 70 lines of Python that turn a model into an agent.
This course runs a full-size agent inside a sandbox, using three products:
[OpenClaw](https://docs.openclaw.ai/),
[OpenShell](https://docs.nvidia.com/openshell/v0.0.116/about/overview), and
[NemoClaw](https://docs.nvidia.com/nemoclaw/latest/user-guide/openclaw/about/overview). That
can look like a change of subject. It is the same subject, one level up. This lesson shows
where the code you wrote sits among those three names.

```stack-map
```

## What you will do

- Put a name on the code you wrote: an **agent harness**
- See which ready-made harnesses NemoClaw can install, and when you would pick each one
- Place OpenShell and NemoClaw around the harness

## 1. What you built has a name

A model takes text and returns text. Everything else you wrote in *Agents from Scratch* was
code *around* the model: it keeps the conversation, describes the tools, runs them, and
decides when to stop. That surrounding code is called an **agent harness**.

> **Agent = model + harness.** The model supplies the judgment. The harness supplies
> everything else: "every piece of code, configuration, and execution logic that isn't the
> model itself", in the words of the
> [LangChain article](https://www.langchain.com/blog/the-anatomy-of-an-agent-harness) the formula
> comes from.

![An agent harness drawn as a box of agent logos in the center. A prompt arrives from the left, and arrows link the harness to AI models above, tools below, and a knowledge foundation on the right.](/assets/diagrams/agent-harness-resources.png "A Harness Connects an Agent to Resources")

A production harness such as OpenClaw has the same pieces, each one grown up: conversations saved
on disk, skills you install, instructions kept in files. The difference is size, not kind.

## 2. Ready-made harnesses

You could keep growing your own, and sometimes that is the right call. This course runs a
ready-made harness: a finished agent that you configure instead of code. NemoClaw can install
any of these three:

| Harness | Made by | What it is | Choose it when |
|---|---|---|---|
| [OpenClaw](https://openclaw.ai) | The OpenClaw Foundation, as open source | An always-on assistant. You reach it from a terminal, a web dashboard, or chat apps, and it has skills, memory, and scheduled turns. | You want an assistant that keeps running and meets you where you already are. It is NemoClaw's default and **the one this course uses**. |
| [Hermes Agent](https://hermes-agent.nousresearch.com/docs) | Nous Research, as open source | Another always-on agent. Its makers describe it as self-improving: it writes new skills from experience. | You want an agent that builds up its own skills over time. |
| [Deep Agents Code](https://docs.langchain.com/oss/deepagents/code/overview) | LangChain, as open source | A coding agent you drive from a terminal with the `dcode` command. | The job is writing and changing code. |

All three are the loop you wrote in [The Agent Loop](/learn/agent-loop). LangChain says so
directly about Deep Agents: "the same core tool calling loop as other agent frameworks, but
with built-in capabilities". They differ from each other in what they are *for*, and from
yours in how much comes built in.

You pick one when you install. OpenClaw is the default, and the others are chosen with
`nemoclaw onboard --agent hermes` or `nemoclaw onboard --agent langchain-deepagents-code`.

## 3. What no harness can give you

A better harness makes an agent more capable. It does not make it safer. An agent with a
shell tool, access to your files, and a chat app wired in has more to lose than the one you
built, and it still reads instructions from every web page it fetches.

You saw the answer at the end of [Why a Sandbox](/learn/why-a-sandbox): the control has to
sit **outside** the agent, where nothing the model writes can reach it. That is what the
other two products in this course are for.

| Product | Its job | In the picture at the top |
|---|---|---|
| **OpenShell** | The sandbox. It runs the harness in a container and decides from outside which files it can touch and which servers it can reach. It also keeps your API key away from the agent, adding it to a model request only after the request has left. | The dashed boundary, and the two green dots where requests cross it |
| **NemoClaw** | The installer and operator. It installs a harness and OpenShell in versions that were tested together, sets up the policy and the model connection, and can rebuild the sandbox when something breaks. | The box on the left |

OpenShell has, in NVIDIA's words, "no opinions about what runs inside". That is why the same
sandbox can hold any of the three harnesses above, or the agent you wrote. NemoClaw is the
opinionated part: NVIDIA describes it as an early-preview reference stack for one trusted
operator on one host.
[NVIDIA Agent Toolkit](https://nvidianews.nvidia.com/news/ai-agents), the name in this
course's title, is NVIDIA's collection of open models and software for building and running
agents; OpenShell is part of it.

One distinction is worth carrying into the rest of the course. A harness can ask you before
it does something risky, and that is useful, but it is the agent's own code doing the asking,
so a confused model can sometimes be talked around it. When OpenShell blocks a request to a
server that is not on the approved list, nothing the agent says changes the outcome.

NemoClaw is not the agent, and OpenShell is not the harness. Each of the four things you
asked for at the end of the last course is a lesson in this one. So are three things
OpenClaw keeps as files: the agent's instructions, its skills, and its memory.

| What you want | In this course |
|---|---|
| The agent can write only in its own folder | A filesystem policy, in [Sandbox Policies](/learn/sandbox-policies) |
| The agent can reach only approved servers | A network policy, in [Sandbox Policies](/learn/sandbox-policies) |
| The agent never holds your API key | A placeholder inside the sandbox in place of the key, which you check in [Sandbox Policies](/learn/sandbox-policies) |
| The agent cannot switch any of this off | Enforcement by OpenShell, outside the agent's process, in [What Is OpenShell?](/learn/what-is-openshell) |
| The agent's instructions are a file you can read and edit | `SOUL.md`, in [What Makes an OpenClaw Agent](/learn/what-makes-an-agent) |
| The agent can learn a task without new code | A skill, in [What Makes an OpenClaw Agent](/learn/what-makes-an-agent) |
| The agent keeps what it learned after a restart | `MEMORY.md` and daily notes, in [What Makes an OpenClaw Agent](/learn/what-makes-an-agent) |

## 4. Your turn

For each job, say which layer owns it. Replace every `FIXME` with `"harness"`,
`"OpenShell"`, or `"NemoClaw"`, then run the cell.

```python
owner = {
    "runs the tool the model asked for": "FIXME",
    "keeps the conversation between one message and the next": "FIXME",
    "blocks a request to a server that is not on the approved list": "FIXME",
    "keeps the API key away from the agent": "FIXME",
    "installs the harness and the sandbox in matching versions": "FIXME",
    "rebuilds the sandbox when it is broken": "FIXME",
}

for job, layer in owner.items():
    print(f"{layer:10} {job}")
```

```check
task: "Every job is assigned to the layer that owns it."
python: |
  assert "owner" in globals(), "Run the Your turn cell above first."
  answers = {
      "runs the tool the model asked for": "harness",
      "keeps the conversation between one message and the next": "harness",
      "blocks a request to a server that is not on the approved list": "openshell",
      "keeps the API key away from the agent": "openshell",
      "installs the harness and the sandbox in matching versions": "nemoclaw",
      "rebuilds the sandbox when it is broken": "nemoclaw",
  }
  assert set(owner) == set(answers), "Keep the six jobs as they are and change only the values."

  def _layer(value):
      name = "".join(letter for letter in str(value).lower() if letter.isalpha())
      return {"agentharness": "harness", "theharness": "harness"}.get(name, name)

  given = {job: _layer(layer) for job, layer in owner.items()}
  unknown = sorted({str(owner[job]) for job, name in given.items() if name not in set(answers.values())})
  assert not unknown, 'Use "harness", "OpenShell", or "NemoClaw" for every job. Not one of those: ' + ", ".join(unknown)
  wrong = [job for job, name in given.items() if name != answers[job]]
  assert not wrong, "Look again at: " + "; ".join(wrong)
hint: "The harness is the agent's own code: its loop and its memory. OpenShell is the boundary, so anything about blocking a request or holding a credential is its job. NemoClaw installs and repairs."
success: "You can say which layer owns a job. That question comes up in every lesson of this course."
```

```solution
owner = {
    "runs the tool the model asked for": "harness",
    "keeps the conversation between one message and the next": "harness",
    "blocks a request to a server that is not on the approved list": "OpenShell",
    "keeps the API key away from the agent": "OpenShell",
    "installs the harness and the sandbox in matching versions": "NemoClaw",
    "rebuilds the sandbox when it is broken": "NemoClaw",
}

for job, layer in owner.items():
    print(f"{layer:10} {job}")
```

## What you have

- A name for what you built: an **agent harness**, the code around the model
- Three ready-made harnesses NemoClaw can install: OpenClaw, Hermes Agent, and Deep Agents
  Code
- Three layers with separate jobs: the harness acts, OpenShell enforces, NemoClaw installs
  and repairs

## Next

Continue to [Set Up Your Environment](/learn/setup). It takes about 20 minutes, most of it
waiting while the sandbox builds.

**Sources:**
[The Anatomy of an Agent Harness](https://www.langchain.com/blog/the-anatomy-of-an-agent-harness) (LangChain) ·
[Effective harnesses for long-running agents](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents) (Anthropic) ·
[Unrolling the Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/) (OpenAI) ·
[NemoClaw ecosystem](https://docs.nvidia.com/nemoclaw/latest/user-guide/openclaw/about/ecosystem) ·
[NemoClaw platform support](https://docs.nvidia.com/nemoclaw/latest/user-guide/openclaw/reference/platform-support) ·
[Deep Agents overview](https://docs.langchain.com/oss/python/deepagents/overview)
