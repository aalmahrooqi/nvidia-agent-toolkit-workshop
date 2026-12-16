---
title: "Web Search"
subtitle: "Answers based on today's facts, not old training data"
minutes: 15
kernel: python
---

A model's knowledge stops on the day its training data was collected. Ask about anything
after that, and it either says it does not know or, worse, answers confidently with
out-of-date information. In this lesson you give it a tool that searches the live web.

```agent-map
step: search
```

## What you will do

- See the model answer from out-of-date knowledge
- Try a web search tool
- Have the model answer from search results, and say where they came from

## Setup

Bring back what you used so far:

```python
# The shortcut to the model, the two tools, and the helper that reads tool requests
from workshop import call_model, get_time, calculate, read_tool_request
```

## 1. Ask about something recent

```python
question = "What is the newest stable version of Python, and when was it released?"

# Ask the model directly, with no tools
print(call_model([{"role": "user", "content": question}]))
```

Whatever it says, it describes the world as it was when the model was trained. It cannot
know about anything newer, and it may not tell you that. In business settings, this is what
"hallucination" usually looks like: not wild invention, but a confident answer that used to
be true.

## 2. A search key

The search tool uses [Tavily](https://tavily.com), a search service built for AI agents. To
use it you need a Tavily API key. Get a free one at app.tavily.com, paste it here and press
**Save**:

```key
name: TAVILY_API_KEY
label: Tavily API key
placeholder: tvly-...
optional: true
hint: Free at app.tavily.com. Like the NVIDIA key, it stays in the site's memory for this browser until the site restarts.
```

## 3. Try the search tool

A ready-made search tool is in the workshop file. It sends your search words to Tavily, and
returns the top three results as text: each page's title, its web address, and the start of
the page. Try it yourself before handing it to the model:

```python
# Bring in the ready-made web search tool
from workshop import web_search

# Search, and print what comes back
print(web_search("newest stable Python version release date"))
```

If you get an error mentioning `401` or `429`, your Tavily key is missing or wrong: save it
above and run the cell again.

## 4. Give it to the model

Put the search tool on the menu, and describe it in the system prompt. The prompt also asks
the model to name its sources, so you can check where each answer came from.

```python
# The menu now has three tools
TOOLS = {"get_time": get_time, "calculate": calculate, "web_search": web_search}

SYSTEM_PROMPT = """You are a helpful assistant that can use tools.

To use a tool, reply with ONLY this, and nothing else:
{"tool": "<tool name>", "input": "<text for the tool>"}

Tools:
- get_time: today's date and the time right now. input: ""
- calculate: work out a sum; write powers with **. input: "2 * (3 + 4)"
- web_search: search the web for current information. input: "what to search for"

Use web_search for anything recent, or anything you are not sure of.
After you receive a tool result, answer the user in plain text.
When your answer uses a search result, include the web address it came from."""
```

Ask the same question again. First, the model decides what to do:

```python
messages = [
    {"role": "system", "content": SYSTEM_PROMPT},  # the rules, and the tools
    {"role": "user", "content": question},         # the same question as before
]

# The model replies with a request for a tool
reply = call_model(messages)
request = read_tool_request(reply)
print("The model asked for:", request)
```

Then your code does what it asked, exactly as in the last lesson:

```python
# Look up the tool on the menu, and run it with the model's search words
tool = TOOLS[request["tool"]]
result = tool(request["input"])

# Add the request and the search results to the conversation
messages.append({"role": "assistant", "content": reply})
messages.append({"role": "user", "content": "Tool result: " + result})

# For the final answer, swap the rules (the first message) for ones that offer no tools,
# so the model has to answer from the search results it already has
messages[0] = {
    "role": "system",
    "content": "Answer the user's question in plain text, using the search results in the "
    "conversation. Include the web address your answer came from.",
}

# Ask the model again, now with the search results in front of it
answer = call_model(messages)
print(answer)
```

Why swap the rules? With its tools still on offer, the model often asks for a second search
to double-check, instead of answering. That is a sensible instinct, but here you are running
one tool by hand, so there is nobody to run the second one. The next lesson fixes that
properly.

Now the answer comes from web pages that exist today, and it tells you which ones. This is
called **grounding**: instead of recalling facts from memory, the model reads facts you put
in front of it, which it is far better at. Most business AI assistants that answer questions
about company documents work this way, with a document search in place of a web search. You
may have heard this called **RAG** (retrieval-augmented generation).

Grounding does not guarantee a correct answer. The model can still misread a page, and a page
can be wrong. What it gives you is an answer you can check.

```check
task: "The model used web search to answer."
python: |
  assert "TOOLS" in globals() and "request" in globals(), "Run every cell from the top, in order."
  assert "web_search" in TOOLS, "Run the first cell in section 4."
  assert request and request.get("tool") == "web_search", "The model did not ask for web_search. Run the cells in section 4 again."
  assert isinstance(globals().get("answer"), str) and answer.strip(), "Run the last cell in section 4."
  assert read_tool_request(answer) is None, "The model asked for another tool instead of answering, so `answer` holds a request, not an answer. Run the last two cells in section 4 again."
hint: "Run the cells in section 4 in order. If the search itself fails, check that your Tavily key is saved in section 2."
success: "The model answered from live search results instead of its training data."
```

## What you have

Three tools, and a model that knows when to use each one. But look at how you ran them: by
hand, one cell at a time, for exactly one tool. Real questions often need several steps.

## Next

Continue to [The Agent Loop](/learn/agent-loop).
