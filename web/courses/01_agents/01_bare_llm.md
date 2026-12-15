---
title: "A Bare LLM"
subtitle: "One request in, one reply out"
minutes: 15
kernel: python
---

An agent is built around a large language model (LLM). Before adding anything to it, look at
what a model is on its own: a service that takes text and returns text. That is the entire
interface. Everything else in this course is code you write around it.

```agent-map
step: llm
```

## What you will do

- Send one request to a hosted model and read the raw response
- Wrap that request in a small function, `call_model`
- Use a system prompt to change how the model behaves

## 1. Send one request

Calling a model is an ordinary HTTP request. There is a URL, your API key in a header, and a
JSON body that names the model and carries a list of **messages**.

```python
import os

import httpx

API_URL = "https://inference-api.nvidia.com/v1/responses"
MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"

response = httpx.post(
    API_URL,
    headers={"Authorization": f"Bearer {os.environ['NVIDIA_API_KEY']}"},
    json={
        "model": MODEL,
        "input": [{"role": "user", "content": "Say hello in five words."}],
        "max_output_tokens": 4096,
        "stream": False,
    },
    timeout=120,
)
print(f"Response HTTP status: {response.status_code}")
```

`200` means it worked. If you see `401`, the key is wrong: go back to
[Start Here](/learn/start-here) and save it again.

## 2. Read the raw response

Look at everything that came back before hiding it behind a function:

```python
data = response.json()
data
```

Three parts matter:

| Field | What it is |
|---|---|
| `output` | A list of items the model produced. The item with `type` set to `message` holds the reply: its `content` list has an `output_text` part, and that `text` is what you want. |
| `status` | Whether it finished. `completed` means it did; `incomplete` means it ran out of `max_output_tokens`. |
| `usage` | How many tokens went in and came out. Tokens are pieces of words, and they are what you pay for. |

Some models think before they answer. If you see an item with `type` set to `reasoning` in
`output`, that is the model's reasoning, and the `message` item is still the answer.

Pull the reply out:

```python
[part["text"] for item in data["output"] if item["type"] == "message" for part in item["content"]]
```

## 3. Wrap it in a function

You will make this call many times, so give it a name. `call_model` takes a list of messages
and returns the reply text. This one function is the only place in the whole course that
talks to the model.

```python
def output_text(data):
    """Join the text of every message in a Responses API reply."""
    return "".join(
        part.get("text", "")
        for item in data.get("output", [])
        if item.get("type") == "message"
        for part in item.get("content", [])
        if part.get("type") == "output_text"
    )


def call_model(messages):
    """Send messages to the model and return its reply as text."""
    response = httpx.post(
        API_URL,
        headers={"Authorization": f"Bearer {os.environ['NVIDIA_API_KEY']}"},
        json={
            "model": MODEL,
            "input": messages,
            "temperature": 0.2,
            "max_output_tokens": 4096,
            "stream": False,
        },
        timeout=120,
    )
    response.raise_for_status()
    return output_text(response.json())
```

`temperature` controls randomness. A low value such as `0.2` makes replies more repeatable,
which is what you want while learning.

Try it:

```python
reply = call_model([{"role": "user", "content": "Name three planets."}])
print(reply)
```

## 4. Steer it with a system prompt

Each message has a **role**. So far you have used `user`, which is you. A `system` message
comes first and sets the rules the model should follow for the whole conversation.

```python
messages = [
    {"role": "system", "content": "You are a pirate. Answer in one short sentence."},
    {"role": "user", "content": "Name three planets."},
]
print(call_model(messages))
```

Same question, different behavior. The system prompt is how you will later tell the model
which tools it has and how to ask for them.

## Your turn

Add a system message to this cell that makes the model reply with **exactly one word**, and
a user message with a question such as *"What is the capital of Egypt?"*, then run it:

```python
messages = [
    # TODO: ADD SYSTEM AND USER MESSAGES
]
one_word = call_model(messages)
print(one_word)
```

```check
task: "`call_model` works, and `one_word` holds a one-word answer."
python: |
  assert "API_URL" in globals() and "MODEL" in globals(), "Run every cell from the top, in order."
  assert callable(globals().get("call_model")), "Run the cell that defines call_model."
  assert isinstance(globals().get("reply"), str) and reply.strip(), (
      "Run the 'Name three planets' cell first."
  )
  assert isinstance(globals().get("messages"), list), (
      "Run the cell in section 4, then the Your turn cell."
  )
  roles = [message.get("role") if isinstance(message, dict) else None for message in messages]
  assert roles == ["system", "user"], f"`messages` should hold a system message, then a user message. It has these roles: {roles}"
  assert all(str(message.get("content", "")).strip() for message in messages), "Both messages need some content."
  assert isinstance(globals().get("one_word"), str), (
      "Run the Your turn cell so that it sets one_word."
  )
  assert len(one_word.strip().split()) == 1, f"Expected one word, got: {one_word!r}"
hint: 'Put a `system` message first, for example `{"role": "system", "content": "Answer with exactly one word and no punctuation."}`, then a `user` message with your question. If the model still adds words, make the instruction firmer.'
success: "You sent requests to a model and shaped its behavior with a system prompt."
```

```solution
messages = [
    {"role": "system", "content": "Answer with exactly one word and no punctuation."},
    {"role": "user", "content": "What is the capital of Egypt?"},
]
one_word = call_model(messages)
print(one_word)
```

## What you have

A function that sends text to a model and returns text. It is about fifteen lines, and it is
everything a "bare LLM" can do.

It has a serious limit, which you are about to run into.

## Next

Continue to [Memory](/learn/memory).
