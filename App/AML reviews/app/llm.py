"""Asks the AI model on this laptop for an answer in fixed fields, and asks again when a field is wrong.

Changed from src/kyc_assistant/reading/llm.py of the KYC assistant by 2ineddine, version e66f0b9:
https://github.com/2ineddine/kyc-document-agent
Our changes: it talks to Ollama directly without the openai package, it accepts only this laptop, the thinking mode is off,
our own checks can also refuse an answer, and answers are not kept in a cache.

MIT License

Copyright (c) 2026 2ineddine

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""
import ipaddress
import json
import socket
import urllib.error
import urllib.request
from urllib.parse import urlparse

from pydantic import ValidationError

MODEL = "gemma4:e4b"
ADDRESS = "http://127.0.0.1:11434"
TRIES = 3  # the first try, and 2 more
NOT_FINISHED = "The agent could not finish this step. A person must check it."
NOT_RUNNING = "The AI model is not running. The review has not started."
NOT_RUNNING_NOW = "The AI model is not running. The steps that are done are saved."

_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy


class LocalOnlyError(RuntimeError):
    """The address of the model is not on this laptop."""


class NotFinished(RuntimeError):
    """The model gave no usable answer. problems holds the reason for each try."""

    def __init__(self, problems):
        super().__init__(NOT_FINISHED)
        self.problems = problems


def assert_local(address):
    host = urlparse(address).hostname
    if not host:
        raise LocalOnlyError(f"no host in {address!r}")
    for info in socket.getaddrinfo(host, None):
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_loopback:
            raise LocalOnlyError(f"{host} is not this laptop, so nothing is sent to it")


def is_running(address=ADDRESS):
    """True when Ollama is open and has the model."""
    assert_local(address)
    try:
        with _direct.open(address + "/api/tags", timeout=3) as reply:
            return MODEL in {m["name"] for m in json.load(reply)["models"]}
    except (OSError, ValueError, KeyError):
        return False


def ask(messages, schema, most_tokens):
    """One question to the model. Returns its answer as text. The schema makes Ollama keep to the fixed fields."""
    assert_local(ADDRESS)
    body = {"model": MODEL, "messages": messages, "stream": False, "think": False, "format": schema, "keep_alive": "30m",
            "options": {"temperature": 0, "seed": 1, "num_ctx": 4096, "num_predict": most_tokens}}
    request = urllib.request.Request(ADDRESS + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with _direct.open(request, timeout=300) as reply:
        return json.load(reply)["message"]["content"]


def decoding_schema(model):
    """Every field is required, because small models skip the fields that they may leave out."""
    schema = model.model_json_schema()
    for part in [schema, *schema.get("$defs", {}).values()]:
        if part.get("type") == "object" and "properties" in part:
            part["required"] = list(part["properties"])
            part["additionalProperties"] = False
    return schema


def structured(system, question, model, ask=ask, check=lambda answer: [], most_tokens=900):
    """An answer in the fields of model. check returns what is wrong with an answer, and then the model is asked again."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": question}]
    schema, problems = decoding_schema(model), []
    for _ in range(TRIES):
        content = ask(messages, schema, most_tokens)
        try:
            answer = model.model_validate_json(content)
            wrong = check(answer)
        except ValidationError as error:
            wrong = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()[:10]]
        if not wrong:
            return answer
        problems.append("; ".join(wrong))
        messages += [{"role": "assistant", "content": content},
                     {"role": "user", "content": f"This is not right: {problems[-1]}. Return the corrected JSON."}]
    raise NotFinished(problems)
