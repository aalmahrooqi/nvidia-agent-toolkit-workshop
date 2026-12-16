---
title: "A First Tool"
subtitle: "The model asks, your code acts"
minutes: 15
kernel: python
---

A model can only write text. It cannot look at a clock, search the web, or send an email.
In this lesson you give it a way to ask your software to do those things for it. That one
idea, a **tool**, is what turns a chatbot into the beginning of an agent.

```agent-map
step: tools
```

## What you will do

- Ask the model something it cannot possibly know
- Agree on a simple way for the model to ask for help
- Do what the model asked, and give it the result

## Setup

```python
# Bring in the shortcut that talks to the model
from workshop import call_model
```

## 1. Ask something it cannot know

```python
print(call_model([{"role": "user", "content": "What is the exact time right now?"}]))
```

It either says it cannot know, or it guesses. The model is not broken: it was trained months
ago, and it has no clock. Memory does not help either. It needs information from outside.

Your software, on the other hand, can read the clock easily. Here is a small tool that does
just that:

```python
# "datetime" is Python's built-in clock and calendar
from datetime import datetime


def get_time(text=""):
    # Read the clock, and write the date and time in a friendly format
    return datetime.now().strftime("%A %d %B %Y, %H:%M")


# Try the tool
get_time()
```

Now connect the two: let the model say "I need the time", and have your code run `get_time`
for it.

## 2. Agree on how the model asks

The model can only write text, so its request for help has to be text too. In the system
prompt you tell the model which tools exist, and exactly how to ask for one:

```python
SYSTEM_PROMPT = """You are a helpful assistant that can use tools.

To use a tool, reply with ONLY this, and nothing else:
{"tool": "<tool name>", "input": "<text for the tool>"}

Tools:
- get_time: today's date and the time right now. input: ""

After you receive a tool result, answer the user in plain text."""
```

The `{ }` line is the format of a request, written in **JSON**: a common way of writing
labelled information. That prompt is the whole secret of "tool calling": an agreement, in
plain English, about what the model should write when it wants something.

Ask again, with the prompt in place:

```python
messages = [
    {"role": "system", "content": SYSTEM_PROMPT},                      # the rules, and the tools
    {"role": "user", "content": "What is the exact time right now?"},  # the question
]

reply = call_model(messages)
print(reply)
```

Instead of guessing, the model wrote a request. Notice that nothing has happened yet. The
model did not run `get_time`, because it cannot. It only wrote text saying it would like to.

## 3. Do what it asked

Now your code takes over. Four simple steps:

```python
# A "menu" of tools: the name the model uses, and the tool it stands for
TOOLS = {"get_time": get_time}

# 1. Read the model's request (a ready-made helper finds it in the reply)
from workshop import read_tool_request
request = read_tool_request(reply)
print("The model asked for:", request)

# 2. Look up the tool on the menu, and run it
tool = TOOLS[request["tool"]]
result = tool()
print("The tool returned:  ", result)

# 3. Add the model's request, and the result, to the conversation
messages.append({"role": "assistant", "content": reply})
messages.append({"role": "user", "content": "Tool result: " + result})

# 4. Ask the model again, now that the answer is in front of it
print()
print(call_model(messages))
```

Now the answer is right, because the real time is in the conversation for the model to read.

This is the pattern behind every AI agent: **the model decides what to do; your software
does it.** The model never touches the clock, the internet, or your files. It only ever
writes text, and your software decides what that text is allowed to make happen.

> Most AI services have this built in, and call it "function calling" or "tool use". It is
> the same idea in a stricter format. Building it by hand shows there is no magic underneath.

## 4. A second tool

Models are surprisingly bad at arithmetic, so a calculator is a useful tool. A ready-made one
is in the workshop file. Add it to the menu, describe it in the system prompt, and ask a sum:

```python
# Bring in the ready-made calculator
from workshop import calculate

# Add it to the menu of tools
TOOLS = {"get_time": get_time, "calculate": calculate}

# Describe both tools to the model
SYSTEM_PROMPT = """You are a helpful assistant that can use tools.

To use a tool, reply with ONLY this, and nothing else:
{"tool": "<tool name>", "input": "<text for the tool>"}

Tools:
- get_time: today's date and the time right now. input: ""
- calculate: work out a sum; write powers with **. input: "2 * (3 + 4)"

After you receive a tool result, answer the user in plain text."""

# Ask a sum, and see which tool the model picks
messages = [
    {"role": "system", "content": SYSTEM_PROMPT},
    {"role": "user", "content": "What is 1234 * 5678?"},
]
reply = call_model(messages)
request = read_tool_request(reply)
print("The model asked for:", request)
```

The model picked the right tool on its own, because the system prompt told it what each one
does. Adding a tool is that simple: write it, put it on the menu, describe it.

The calculator checks every character before it does anything, and refuses anything that is
not a number or a + - * / ( ) sign. The sum comes from the model, and a tool should never
blindly trust what it is given. The last lesson shows why that matters.

```check
task: "The model asked for the right tool, and your code ran it."
python: |
  for _name in ("TOOLS", "SYSTEM_PROMPT", "reply"):
      assert _name in globals(), "Run every cell from the top, in order."
  assert set(TOOLS) >= {"get_time", "calculate"}, "Run the cell in section 4."
  from workshop import read_tool_request as _read
  _asked = _read(reply)
  assert _asked and _asked.get("tool") == "calculate", (
      f"The model did not ask for calculate. Run the cell in section 4 again. It said: {reply!r}"
  )
  assert isinstance(_asked.get("input"), str) and _asked["input"].strip(), (
      "The request should give the sum to work out as its input. Run the cell in section 4 again. "
      f"The model sent: {_asked.get('input')!r}"
  )
hint: "Run every cell from the top, in order. If the model did not ask for calculate, run the last cell again."
success: "The model can now choose between two tools, and your code runs the one it picks."
```

## What you have

A model that can ask for help, and software that gives it. Two tools so far.

## Next

Continue to [Web Search](/learn/web-search).
