---
title: "A Bare LLM"
subtitle: "Text in, text out"
minutes: 10
kernel: python
---

Every AI agent is built around a **large language model** (LLM), the kind of AI behind
ChatGPT. Before adding anything to it, look at what a model does on its own: you send it
text, and it sends text back. That is all it does. Everything else in this course is built
around that one simple exchange.

```agent-map
step: llm
```

## What you will do

- Send one question to an AI model, and see what comes back
- Use a shortcut, `call_model`, to ask questions in one line
- Use a **system prompt** to change how the model behaves

## 1. Send one question

The model runs on NVIDIA's servers. Asking it something is like sending a letter to a web
address: the letter says who you are (your key), which model you want, and your question.
Read the comments, then run the cell:

```python
import os     # lets us read the key you saved on the Start Here page
import httpx  # lets us send requests over the internet

# Send our question to NVIDIA's model service
response = httpx.post(
    "https://integrate.api.nvidia.com/v1/chat/completions",               # where to send it
    headers={"Authorization": "Bearer " + os.environ["NVIDIA_API_KEY"]},  # who we are
    json={
        "model": "nvidia/nemotron-3.5-super-vl-120b-a12b",                # which model
        "messages": [                                                     # our question
            {"role": "user", "content": "Say hello in five words."},
        ],
        "max_tokens": 4096,                                               # the longest answer allowed
        "stream": False,                                                  # send the whole answer at once
    },
    timeout=120,                                                          # wait up to 2 minutes
)

# Show everything that came back
response.json()
```

That is the model's full reply. It is a lot, but only two parts matter:

| Part | What it is |
|---|---|
| `choices` | What the model wrote. Look for `content`: that is the answer. Some models also write down their thinking first, in a part marked `reasoning_content`. |
| `usage` | How many **tokens** (pieces of words) went in and came out. Tokens are what you pay for. |

## 2. A shortcut

Nobody wants to write all of that for every question. `call_model` is a ready-made shortcut
that does the same thing, and gives back only the answer text.

```python
# Bring in the shortcut from the workshop's helper file
from workshop import call_model

# Ask a question, and print the answer
reply = call_model([{"role": "user", "content": "Name three planets."}])
print(reply)
```

Notice how the question is written:

- `role` says who is speaking. `user` means you.
- `content` is what they say.

A conversation is a list of these messages, inside square brackets `[ ]`. You will see this
shape in every lesson.

## 3. Steer it with a system prompt

There is a second kind of message. A `system` message goes first and sets the rules for the
whole conversation: the model's role, its tone, what it must and must not do. This is how
businesses turn a general model into a customer service agent or a contract reviewer.

```python
messages = [
    # The rules for the whole conversation
    {"role": "system", "content": "You are a pirate. Answer in one short sentence."},
    # The question
    {"role": "user", "content": "Name three planets."},
]

print(call_model(messages))
```

Same question, different behavior. One more, with a strict rule:

```python
messages = [
    {"role": "system", "content": "Answer with exactly one word and no punctuation."},
    {"role": "user", "content": "What is the capital of Egypt?"},
]

one_word = call_model(messages)
print(one_word)
```

Feel free to change the text inside the quotes and run a cell again, to try your own rules
and questions. Later in the course, the system prompt is also where you will tell the model
which tools it can use.

```check
task: "You asked the model questions, and it followed the one-word rule."
python: |
  assert callable(globals().get("call_model")), "Run the cell in section 2."
  assert isinstance(globals().get("reply"), str) and reply.strip(), "Run the cell in section 2."
  assert isinstance(globals().get("one_word"), str), "Run the one-word cell in section 3."
  assert len(one_word.strip().split()) == 1, (
      f"Expected one word, got: {one_word!r}. Run the one-word cell again."
  )
hint: "Run every cell from the top, in order. If the model answers with more than one word, run the last cell again."
success: "You talked to a model and changed its behavior with a system prompt."
```

## What you have

A way to send text to a model and get its answer back. That is everything a model can do on
its own: no memory, no internet, no actions. Just text in, text out.

That has a serious limit, which you are about to run into.

## Next

Continue to [Memory](/learn/memory).
