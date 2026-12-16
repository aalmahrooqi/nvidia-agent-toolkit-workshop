---
title: "Start Here"
subtitle: "How this page works, and the one key you need"
minutes: 5
kernel: python
---

In this course you build an AI agent yourself, one small piece at a time. Each lesson starts
with something the agent cannot do yet, and fixes it with a few lines of code.

You do not need to be a programmer. Every piece of code is short, and the text around it says
what it does in plain words. The goal is not to learn Python. It is to see for yourself what
is really inside an AI agent, so you can explain it to a client with confidence.

```agent-map
step: none
```

## What you will build

| Lesson | The problem | What you add |
|---|---|---|
| A Bare LLM | Nothing yet | A way to send a question to an AI model |
| Memory | It forgets what you just said | The conversation so far |
| A First Tool | It cannot know what time it is | A way for the model to ask your code for help |
| Web Search | It does not know today's news | A web search tool |
| The Agent Loop | One tool is not always enough | A loop: think, act, look at the result, repeat |
| When the Loop Goes Wrong | It crashes, or never stops | Safety nets |
| Why a Sandbox | It will do whatever it is told | Nothing in the code can fix this |

## How this page works

Each grey box is a **cell**: a small piece of code you can run.

- Press **Run** (or Shift+Enter) to run it. The result appears underneath.
- You can change the code before you run it. **Reset** puts the original back.
- Run the cells in order, top to bottom. A later cell often uses something an earlier cell
  created.
- **Restart kernel**, at the top of the page, makes the page forget everything you ran, so
  you can start the lesson again.

You never have to write code in this course. Every cell is complete: you read it, run it, and
look at what happens. Lines that start with `#` are **comments**: notes in plain English that
explain the code. The computer ignores them.

Try it. Run this cell:

```python
# Store a sentence under the name "greeting", so we can use it again later
greeting = "Cells remember what you ran"

# Show what is stored
greeting
```

Now run this one. It uses `greeting` from the cell above:

```python
# Take the sentence stored in "greeting" and turn it into capital letters
greeting.upper()
```

You see `'CELLS REMEMBER WHAT YOU RAN'`. Each lesson starts fresh, so nothing carries over from
one lesson to the next.

## Your NVIDIA API key

The AI model you will use runs on NVIDIA's servers. To use it you need an **API key**: a
password that identifies you to the service. Get one free at
[build.nvidia.com](https://build.nvidia.com). It starts with `nvapi-`. Paste it here and
press **Save**:

```key
name: NVIDIA_API_KEY
label: NVIDIA API key
placeholder: nvapi-...
hint: Get one free at build.nvidia.com. The site keeps the key in memory only, for this browser, until the site restarts. It is never saved to disk. Your cells can use it, but they never need to show it.
```

Check that your cells can see the key. This answers `True` or `False`, and never shows the
key itself:

```python
# "os" lets your code read settings from this computer, such as the saved key
import os

# Is there a setting called NVIDIA_API_KEY? Answers True or False
"NVIDIA_API_KEY" in os.environ
```

Now ask the service which AI models your key can use:

```python
# "httpx" is a tool for sending requests to websites and online services
import httpx

# Ask NVIDIA's service for its list of models, showing our key so it knows who we are
response = httpx.get(
    "https://integrate.api.nvidia.com/v1/models",
    headers={"Authorization": "Bearer " + os.environ["NVIDIA_API_KEY"]},
    timeout=30,  # give up after 30 seconds
)

# Print the name of each model in the list we got back
for model in response.json()["data"]:
    print(model["id"])
```

You should see a list of model names. If you see an error instead, your network may not be
able to reach the service: tell the presenter. You can still go on with the course.

```check
task: "Your cells can see `NVIDIA_API_KEY`."
python: |
  import os
  assert os.environ.get("NVIDIA_API_KEY", "").startswith("nvapi-"), "The key is not set yet. Paste it in the field above and press Save."
hint: "Paste the key into the field above and press Save, then run the check again. If the site was restarted, the key has to be entered again."
success: "The key is in place. You are ready to talk to a model."
```

## Next

Continue to [A Bare LLM](/learn/bare-llm).
