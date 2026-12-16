---
title: "Memory"
subtitle: "The model forgets everything, so you remember for it"
minutes: 10
kernel: python
---

Chat assistants seem to remember what you said a moment ago. The model itself does not. In
this lesson you watch it forget, and then see how memory really works.

```agent-map
step: memory
```

## What you will do

- See that the model forgets everything between questions
- Give it a memory by sending the conversation again each time
- See what that memory costs as the conversation grows

## Setup

Each lesson starts fresh, so first bring back the `call_model` shortcut:

```python
# Bring in the shortcut that sends a conversation to the model
from workshop import call_model
```

## 1. Watch it forget

Tell the model your name:

```python
# A brand-new conversation with a single message: introduce yourself
print(call_model([{"role": "user", "content": "Hi! My name is Ada."}]))
```

Now ask it:

```python
# Another brand-new conversation, with a single message: ask for your name
print(call_model([{"role": "user", "content": "What is my name?"}]))
```

It does not know. Nothing is broken. The model is **stateless**: every question is handled
on its own, as if it had never spoken to you before. It only sees what you send it right now.

## 2. Remember for it

If the model only sees what you send, memory is simple: send the earlier conversation
along with the new question. There is a third role here: `assistant`, which marks what the
model said before.

```python
conversation = [
    # What you said first
    {"role": "user", "content": "Hi! My name is Ada."},
    # What the model answered
    {"role": "assistant", "content": "Nice to meet you, Ada!"},
    # Your new question
    {"role": "user", "content": "What is my name?"},
]

# Send the whole conversation, not just the last question
print(call_model(conversation))
```

This time it knows, because the whole conversation was in front of it.

That is the entire trick. There is no memory inside the model. There is a list of messages
that your software sends again with every question. When ChatGPT "remembers" your
conversation, this is what is going on.

## 3. Let it grow by itself

Here is a small helper, `chat`, that does the bookkeeping for you. Each time you call it,
it adds your message to a list, sends the whole list, and adds the answer to the list too.

```python
# The conversation so far: an empty list to start with
history = []


def chat(text):
    # 1. Add your message to the conversation
    history.append({"role": "user", "content": text})

    # 2. Send the WHOLE conversation to the model
    reply = call_model(history)

    # 3. Add the model's answer to the conversation, so it is there next time
    history.append({"role": "assistant", "content": reply})

    return reply
```

Have a short conversation:

```python
print(chat("Hi! My name is Ada."))
print()
print(chat("What is my name?"))
```

And look at the list that made it work:

```python
# Show every message in the conversation so far
history
```

## 4. What memory costs

Every new question sends the whole conversation again, so each request is bigger than the
last one:

```python
# Two more questions, so the conversation grows
chat("Tell me one fact about the moon.")
chat("And one about Mars.")

# Count the characters in the whole conversation
characters = 0
for message in history:
    characters += len(message["content"])

# Report the size (a token is roughly 4 characters)
print(len(history), "messages in the conversation")
print("about", characters // 4, "tokens are sent with the next question")
```

This matters for any AI project:

- **Cost and speed.** You pay for the whole conversation again with every question, and
  bigger requests are slower.
- **A hard limit.** A model can only read so much at once. This is its **context window**.
  A long enough conversation will not fit.

The simplest fix is to forget on purpose, and only send the most recent messages:

```python
# Keep only the last 2 messages of the conversation (the [-2:] means "the last 2")
short_history = history[-2:]

# How many messages are left?
len(short_history)
```

Dropping old messages is crude: the model really does forget them. Real products summarize
older parts of the conversation, or store key facts somewhere they can be looked up. These
are refinements of the same idea: **your software decides what the model gets to see.**

```check
task: "You gave the model a memory, and watched it grow."
python: |
  assert callable(globals().get("call_model")), "Run every cell from the top, in order."
  assert len(globals().get("history", [])) >= 4, (
      "Run the cells in sections 3 and 4 in order, so the conversation has several messages."
  )
  roles = [message["role"] for message in history]
  assert roles[0] == "user" and "assistant" in roles, "Run the cells in section 3 in order."
  assert len(globals().get("short_history", [])) == 2, "Run the last cell in section 4."
hint: "Run every cell from the top, in order."
success: "You built conversation memory, and saw what it costs."
```

## What you have

The model can now hold a conversation, because your software remembers for it.

It still only knows what it learned during training, plus what you tell it. Next you will
ask it something neither of those covers.

## Next

Continue to [A First Tool](/learn/first-tool).
