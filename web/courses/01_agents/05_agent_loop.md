---
title: "The Agent Loop"
subtitle: "Think, act, look at the result, repeat"
minutes: 15
kernel: python
---

So far you have run each tool by hand: ask the model, read its request, run the tool, ask the
model again. In this lesson the code repeats those steps by itself, as many times as the
model needs. That repetition, a **loop**, is what makes something an agent.

```agent-map
step: loop
```

## What you will do

- Ask a question that needs more than one tool
- Read `run_agent`, a loop that keeps going until the model has an answer
- Watch the agent explain each step as it goes

## Setup

```python
# The shortcut to the model, the three tools, and the helper that reads tool requests
from workshop import call_model, get_time, calculate, web_search, read_tool_request

# The menu of tools
TOOLS = {"get_time": get_time, "calculate": calculate, "web_search": web_search}
```

## 1. A question that needs two steps

```text
What year is it, and what is that year to the power of 3?
```

To answer, the model needs two tools, one after the other: `get_time` to find out the year,
then `calculate` using that year. It cannot ask for both at once, because it does not know
the year until the first tool answers. Running tools by hand, one at a time, does not scale.

## 2. Ask the model to think out loud

One addition to the request format: a `thought`, where the model says *why* it wants the
tool. It costs a few extra tokens, and it lets you follow the agent's reasoning.

```python
SYSTEM_PROMPT = """You are a helpful assistant that can use tools.

To use a tool, reply with ONLY this, and nothing else:
{"thought": "<why you need this tool>", "tool": "<tool name>", "input": "<text for the tool>"}

Tools:
- get_time: today's date and the time right now. input: ""
- calculate: work out a sum; write powers with **. input: "2 * (3 + 4)"
- web_search: search the web for current information. input: "what to search for"

Use one tool at a time. After each tool result, decide whether you need another tool.
When you have everything you need, reply with the final answer in plain text.
When your answer uses a search result, include the web address it came from."""
```

## 3. The loop

This is the heart of the whole course. It is the same steps you did by hand, repeated up to
`max_steps` times. Read the comments, then run it:

```python
def run_agent(question, max_steps=6):

    # The conversation starts with the rules and the question
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]

    # Repeat the steps below, at most max_steps times
    for step in range(max_steps):

        # THINK: send the conversation to the model, and see what it wants to do
        reply = call_model(messages)
        request = read_tool_request(reply)

        # FINISHED? If the model gave a normal answer instead of a request, we are done
        if request is None:
            return reply

        # ACT: look up the tool the model asked for, and run it
        tool = TOOLS[request["tool"]]
        result = tool(request["input"])

        # Show what happened in this step
        print("Step", step + 1, "| Thought:", request["thought"])
        print("       | Action: ", request["tool"], request["input"])
        print("       | Result: ", result[:200])

        # OBSERVE: add the request and the result to the conversation, then go around again
        messages.append({"role": "assistant", "content": reply})
        messages.append({"role": "user", "content": "Tool result: " + result})

    # If we get here, the model never finished
    return "Stopped: the step limit was reached before the agent finished."
```

In plain words, each time around the loop:

1. **Think.** Send the model everything so far, and ask what to do next.
2. **Finished?** If it gave a normal answer, stop and return it.
3. **Act.** Otherwise, run the tool it asked for.
4. **Observe.** Add the result to the conversation, and go around again.

The model decides how many times to go around. Your code only sets the maximum.

## 4. Run it

```python
answer = run_agent("What year is it, and what is that year to the power of 3?")
print()
print("Answer:", answer)
```

Read the steps it printed. The model got the date, picked the year out of it, and only then
asked for the calculation, using a number it did not have when you asked the question. Nobody
wrote that plan. It came from the loop giving the model a chance to look at each result
before deciding what to do next.

Try one that mixes a search with a calculation:

```python
answer = run_agent(
    "How tall is Mount Everest in meters according to a web search, "
    "and what is that height divided by 3?"
)
print()
print("Answer:", answer)
```

## What you just built

This pattern has a name: **ReAct**, short for *Reason* and *Act*. The model reasons about what
it needs (the `thought`), acts by asking for a tool, looks at the result, and repeats. Almost
every agent you will meet, from coding assistants to the OpenClaw agent in the next course,
is this loop with more tools and more engineering around it.

| Piece of an agent | In this course |
|---|---|
| The brain | The model, through `call_model` |
| The hands | The `TOOLS` menu |
| The memory | The `messages` list |
| The loop | `run_agent` |

An agent is those four things. There is no fifth.

```check
task: "Your agent used tools, step by step, and returned a final answer."
python: |
  assert callable(globals().get("run_agent")), "Run the cell in section 3."
  assert "thought" in globals().get("SYSTEM_PROMPT", ""), "Run the cell in section 2."
  assert isinstance(globals().get("answer"), str) and answer.strip(), "Run the cells in section 4."
  assert not answer.startswith("Stopped:"), "The agent hit its step limit. Run the cell again."
hint: "Run every cell from the top. If a search step fails, check that your Tavily key is saved in the Web Search lesson; keys are shared across lessons."
success: "You have a working agent: a model, tools, memory, and a loop."
```

## It is fragile

Your agent works when everything goes well. But look at these two lines in the loop again:

```text
tool = TOOLS[request["tool"]]
result = tool(request["input"])
```

They trust the model to name a tool that really exists, and they trust the tool not to fail.
Neither is guaranteed.

## Next

Continue to [When the Loop Goes Wrong](/learn/guardrails).
