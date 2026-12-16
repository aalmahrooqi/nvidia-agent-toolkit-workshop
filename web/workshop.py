"""Ready-made building blocks for the "Agents from Scratch" lessons.

The lessons show the ideas. This file holds the technical plumbing behind them, so the
lesson cells can stay short. A lesson brings a block in with one line, for example:

    from workshop import call_model

You never need to change this file. Reading it is optional.
"""

import json
import os
import subprocess
from datetime import datetime

import httpx

MODEL_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"


def call_model(messages):
    """Send a conversation to the AI model and return its answer as text."""
    response = httpx.post(
        MODEL_URL,
        headers={"Authorization": "Bearer " + os.environ["NVIDIA_API_KEY"]},
        json={
            "model": MODEL,
            "messages": messages,
            "temperature": 0.2,  # low randomness, so answers are more repeatable
            "max_tokens": 4096,  # the longest answer the model may write
            "stream": False,  # send the whole answer at once
        },
        timeout=120,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"] or ""


def get_time(text=""):
    """Today's date and the time right now."""
    return datetime.now().strftime("%A %d %B %Y, %H:%M")


def calculate(expression):
    """Work out a sum such as 17 * (4 + 9). Refuses anything that is not arithmetic."""
    for character in expression:
        if character not in "0123456789+-*/(). ":
            raise ValueError("calculate only accepts numbers and + - * / ( )")
    return str(eval(expression))


def web_search(query):
    """Search the web with Tavily and return the top three results as text."""
    key = os.environ.get("TAVILY_API_KEY")
    if key:
        headers = {"Authorization": "Bearer " + key}
    else:
        headers = {"X-Tavily-Access-Mode": "keyless"}  # no key: use the small free allowance
    response = httpx.post(
        "https://api.tavily.com/search",
        headers=headers,
        json={"query": query, "max_results": 3},
        timeout=30,
    )
    response.raise_for_status()
    text = ""
    for result in response.json()["results"]:
        text += result["title"] + "\n" + result["url"] + "\n" + result["content"][:400] + "\n\n"
    return text or "No results found."


def run_shell(command):
    """Run a command on this computer and return what it printed."""
    done = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=30)
    return (done.stdout + done.stderr).strip() or "(no output)"


def read_tool_request(reply):
    """If the model's reply asks for a tool, return that request. Otherwise return None."""
    start = reply.find("{")
    end = reply.rfind("}")
    if start == -1 or end == -1:
        return None
    try:
        request = json.loads(reply[start : end + 1])
    except ValueError:
        return None
    if isinstance(request, dict) and "tool" in request:
        return request
    return None


def run_tool(request, tools):
    """Run the tool the model asked for. Any problem comes back as a sentence, not a crash."""
    name = request.get("tool")
    if name not in tools:
        return "Error: there is no tool called " + str(name) + ". The tools are: " + ", ".join(tools)
    try:
        return str(tools[name](request.get("input", "")))
    except Exception as error:
        return "Error: " + str(error)


def run_agent(question, tools, system_prompt, max_steps=6):
    """The finished agent from the course: the loop, with its safety nets."""
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": question},
    ]
    for step in range(max_steps):
        reply = call_model(messages)
        request = read_tool_request(reply)
        if request is None:
            return reply
        result = run_tool(request, tools)
        print("Step", step + 1, "| Thought:", request.get("thought", ""))
        print("       | Action: ", request.get("tool"), request.get("input", ""))
        print("       | Result: ", result[:200])
        messages.append({"role": "assistant", "content": reply})
        messages.append({"role": "user", "content": "Tool result: " + result})
    return "Stopped: the step limit was reached before the agent finished."
