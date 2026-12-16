---
title: "When the Loop Goes Wrong"
subtitle: "An agent fails in ways a chatbot cannot"
minutes: 15
kernel: python
---

When a chatbot makes a mistake, you get a wrong sentence. When an agent makes a mistake, it
keeps going, and acts on that mistake. In this lesson you break the agent on purpose, in the
ways agents usually break, and add the **guardrails** that keep it standing.

```agent-map
step: guardrails
```

## What you will do

- Crash the agent with a request for a tool that does not exist
- Turn errors into messages the model can read and react to
- See the step limit stop an agent that would otherwise never finish

## Setup

The agent from the last lesson, with one small change: you can now choose which model it
talks to. That way you can plug in a **fake model** that makes a mistake on purpose, every
time, instead of waiting for a real model to slip up.

```python
# The shortcut to the model, the three tools, and the helper that reads tool requests
from workshop import call_model, get_time, calculate, web_search, read_tool_request

# The menu of tools
TOOLS = {"get_time": get_time, "calculate": calculate, "web_search": web_search}

SYSTEM_PROMPT = """You are a helpful assistant that can use tools.

To use a tool, reply with ONLY this, and nothing else:
{"thought": "<why you need this tool>", "tool": "<tool name>", "input": "<text for the tool>"}

Tools:
- get_time: today's date and the time right now. input: ""
- calculate: work out a sum; write powers with **. input: "2 * (3 + 4)"
- web_search: search the web for current information. input: "what to search for"

Use one tool at a time. After each tool result, decide whether you need another tool.
When you have everything you need, reply with the final answer in plain text."""


# The loop from the last lesson. New: "model" lets us swap in a fake model
def run_agent(question, max_steps=6, model=call_model):
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]
    for step in range(max_steps):
        # THINK
        reply = model(messages)
        request = read_tool_request(reply)

        # FINISHED?
        if request is None:
            return reply

        # ACT
        tool = TOOLS[request["tool"]]
        result = tool(request["input"])
        print("Step", step + 1, "| Action:", request["tool"], "| Result:", result[:200])

        # OBSERVE
        messages.append({"role": "assistant", "content": reply})
        messages.append({"role": "user", "content": "Tool result: " + result})

    return "Stopped: the step limit was reached before the agent finished."
```

## 1. Failure one: the agent crashes

Models sometimes ask for a tool you never gave them, usually one with a believable name. Here
is a fake model that always does exactly that: whatever you ask, it requests a weather tool.

```python
# A fake model: it ignores the conversation, and always asks for a tool that does not exist
def confused_model(messages):
    return '{"thought": "I will check the weather.", "tool": "get_weather", "input": "Paris"}'


run_agent("What is the weather in Paris?", model=confused_model)
```

The cell ends in an error (`KeyError` means "there is nothing by that name on the menu").
One bad request from the model brought down the whole agent.

The same happens when a tool itself fails, for example when the model gives the calculator
words instead of numbers:

```python
# A fake model: it asks the calculator for something it cannot work out
def careless_model(messages):
    return '{"thought": "Easy.", "tool": "calculate", "input": "two plus two"}'


run_agent("What is two plus two?", model=careless_model)
```

Another crash, this time from inside the calculator (`ValueError` means "I cannot work with
what you gave me").

## 2. Turn errors into messages

You cannot control what the model writes, so the agent has to cope with anything. The trick:
when something goes wrong, do not crash. Describe the problem in a sentence, and give that
sentence to the model as the tool result. A model that reads "there is no tool called
get_weather" can correct itself on the next step.

`run_tool` does exactly that:

```python
def run_tool(request):

    # Problem 1: the model asked for a tool that is not on the menu
    name = request["tool"]
    if name not in TOOLS:
        return "Error: there is no tool called " + name + ". The tools are: " + ", ".join(TOOLS)

    # Problem 2: the tool fails. "try" means: attempt this, and if it fails...
    try:
        tool = TOOLS[name]
        return tool(request["input"])

    # ...describe what went wrong, instead of crashing
    except Exception as error:
        return "Error: " + str(error)


# Try it on the two mistakes from section 1, and on a request that works
print(run_tool({"tool": "get_weather", "input": "Paris"}))
print(run_tool({"tool": "calculate", "input": "two plus two"}))
print(run_tool({"tool": "calculate", "input": "2 + 2"}))
```

No crashes: each problem came back as a sentence. Now use `run_tool` in the loop. Only the
line marked `CHANGED` is different:

```python
def run_agent(question, max_steps=6, model=call_model):
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]
    for step in range(max_steps):
        # THINK
        reply = model(messages)
        request = read_tool_request(reply)

        # FINISHED?
        if request is None:
            return reply

        # ACT, safely: problems come back as sentences   <-- CHANGED
        result = run_tool(request)
        print("Step", step + 1, "| Action:", request["tool"], "| Result:", result[:200])

        # OBSERVE
        messages.append({"role": "assistant", "content": reply})
        messages.append({"role": "user", "content": "Tool result: " + result})

    return "Stopped: the step limit was reached before the agent finished."
```

Here is why this matters. This fake model makes the same kind of mistake, but it reads what
comes back, like a real model would:

```python
# A fake model that makes a mistake, reads the error, and corrects itself
def recovering_model(messages):
    last_message = messages[-1]["content"]

    # If the last message is an error about a missing tool, try a tool that exists
    if "there is no tool" in last_message:
        return '{"thought": "No such tool. calculate can do this.", "tool": "calculate", "input": "6 * 7"}'

    # If the last message is a good result, give the final answer
    if last_message.startswith("Tool result:"):
        return "6 times 7 is 42."

    # The first attempt: a tool that does not exist
    return '{"thought": "I will multiply.", "tool": "multiply", "input": "6, 7"}'


run_agent("What is 6 times 7?", model=recovering_model)
```

The first step failed, the model read the error, picked a tool that exists, and finished.
The agent recovered on its own. Real models do this all the time, but only if the agent
gives them the error to read.

## 3. Failure two: it never stops

Run the confused model again, now that errors no longer crash the agent:

```python
run_agent("What is the weather in Paris?", model=confused_model)
```

It asks for the same missing tool at every step, and would go on forever. What stops it is
`max_steps`. That limit has been in the loop from the start, and this is what it is for. An
agent with no limit can burn through time and money without end. Real agents also have
limits on time and cost. You can make the limit stricter:

```python
# The same confused model, allowed only 2 steps this time
run_agent("What is the weather in Paris?", model=confused_model, max_steps=2)
```

## 4. Failure three: too much to read

A tool can return far more text than the model can read: a long web page or document can run
to thousands of lines. All of it is added to the conversation and sent again at every later
step. You saw this in the Memory lesson: the model can only read so much at once. The usual
guardrail is to cut long results down to a fixed size before handing them to the model.

```check
task: "The agent survives bad tool requests, and stops at its step limit."
python: |
  for _name in ("run_agent", "run_tool", "confused_model", "recovering_model"):
      assert callable(globals().get(_name)), "Run every cell from the top first."
  assert run_tool({"tool": "nope", "input": ""}).startswith("Error: there is no tool"), "Run the cell in section 2 that defines run_tool."
  assert run_tool({"tool": "calculate", "input": "2 + 2"}) == "4"
  import contextlib, io
  stopped = recovered = None
  with contextlib.redirect_stdout(io.StringIO()), contextlib.suppress(Exception):
      stopped = run_agent("x", model=confused_model, max_steps=2)
      recovered = run_agent("x", model=recovering_model)
  assert isinstance(stopped, str) and isinstance(recovered, str), (
      "run_agent crashed on a bad tool request. Run the cell in section 2 that rewrites the loop."
  )
  assert stopped.startswith("Stopped:"), "run_agent should stop at max_steps."
  assert "42" in recovered, "run_agent should let the model recover from a tool error."
hint: "Run every cell from the top, in order. The two crashes in section 1 are expected."
success: "Your agent now copes with bad requests, failing tools, and runaway loops."
```

## What you have

| Problem | The guardrail |
|---|---|
| The model asks for a tool that does not exist | `run_tool` sends back an error the model can read |
| A tool fails | The same: the error is caught and described |
| The model never finishes | `max_steps` |
| A result is too long | Cut it down before the model reads it |

Each of these is the agent doing its job badly. The next lesson is about a different kind of
problem: an agent doing a job nobody gave it.

## Next

Continue to [Why a Sandbox](/learn/why-a-sandbox).
