# SPDX-License-Identifier: MIT
"""The assistant's settings and its bridge to a language model (standard library only).

The settings file's "assistant" section says which model answers and how:

    "assistant": {
        "url": "http://127.0.0.1:11434/v1",   # an OpenAI-compatible API (Ollama, llama.cpp, LM Studio, vLLM...)
        "model": "qwen3:8b",
        "api_key": "",                        # sent as a bearer token when set
        "instructions": "You are a friendly talking rabbit...",
        "length": "short",                    # short (2 sentences), medium (4) or long (no limit)
        "relisten": 6,                        # seconds the rabbit listens again after an answer, 0 for never
        "tools": ["music", "ears_led", "timer"]
    }

Bridge.chat() sends a conversation to <url>/chat/completions and returns the answer's text. The
console tries it (/admin/api/assistant/try) without the rabbit; the assistant application on the
rabbit will use the same settings through the server.
"""

import json
import re
import time
import urllib.error
import urllib.request

LENGTHS = {"short": "Answer in two short sentences at most.", "medium": "Answer in four sentences at most.", "long": ""}
TOOLS = ("music", "ears_led", "timer", "weather", "home")
DEFAULT_INSTRUCTIONS = ("You are a talking rabbit, kind and a little playful. Your answers are spoken aloud: "
                        "no lists, no emoji, no markdown.")
URL_RE = re.compile(r"https?://[A-Za-z0-9.:\[\]_-]+(/[A-Za-z0-9._~/%-]*)?")
MODEL_RE = re.compile(r"[A-Za-z0-9._:/@+-]{1,128}")


class AssistantError(Exception):
    pass


def defaults():
    return {"url": "", "model": "", "api_key": "", "instructions": DEFAULT_INSTRUCTIONS, "length": "short",
            "relisten": 6, "tools": []}


def settings_of(all_settings):
    """The assistant section with its defaults filled in."""
    s = defaults()
    given = all_settings.get("assistant")
    if isinstance(given, dict):
        s.update({k: v for k, v in given.items() if k in s})
    return s


def check(new):
    """The assistant section as the console sends it, checked; raises ValueError(why)."""
    if not isinstance(new, dict):
        raise ValueError("the assistant settings must be an object")
    unknown = set(new) - set(defaults())
    if unknown:
        raise ValueError(f"unknown assistant settings: {', '.join(sorted(unknown))}")
    url = new.get("url", "")
    if not isinstance(url, str) or (url and not URL_RE.fullmatch(url)):
        raise ValueError("the API address is an http:// or https:// URL, such as http://127.0.0.1:11434/v1")
    model = new.get("model", "")
    if not isinstance(model, str) or (model and not MODEL_RE.fullmatch(model)):
        raise ValueError("the model is a name such as qwen3:8b")
    key = new.get("api_key", "")
    if not isinstance(key, str) or len(key) > 256 or any(c in key for c in "\r\n"):
        raise ValueError("the API key is one line of 256 characters at most")
    text = new.get("instructions", "")
    if not isinstance(text, str) or len(text) > 4000:
        raise ValueError("the instructions are 4000 characters at most")
    if new.get("length", "short") not in LENGTHS:
        raise ValueError("the length is short, medium or long")
    relisten = new.get("relisten", 6)
    if not isinstance(relisten, int) or isinstance(relisten, bool) or not 0 <= relisten <= 30:
        raise ValueError("relisten is 0 to 30 seconds")
    tools = new.get("tools", [])
    if not isinstance(tools, list) or any(t not in TOOLS for t in tools):
        raise ValueError(f"the tools are among {', '.join(TOOLS)}")
    return new


class Bridge:
    """Talks to the model the settings name."""

    def __init__(self, apps, timeout=60, opener=urllib.request.urlopen):
        self.apps, self.timeout, self.opener = apps, timeout, opener

    def system_prompt(self, s, lang=None):
        parts = [s["instructions"].strip() or DEFAULT_INSTRUCTIONS]
        if LENGTHS[s["length"]]:
            parts.append(LENGTHS[s["length"]])
        lang = lang or self.apps.settings.get("lang")
        if lang:
            parts.append(f"Answer in the language {lang}.")
        return " ".join(parts)

    def chat(self, messages, lang=None):
        """The model's answer to the conversation (a list of {"role", "content"}), its time and model."""
        s = settings_of(self.apps.settings)
        if not s["url"] or not s["model"]:
            raise AssistantError("set the API address and the model first")
        body = {"model": s["model"], "stream": False,
                "messages": [{"role": "system", "content": self.system_prompt(s, lang)}] + messages}
        headers = {"Content-Type": "application/json"}
        if s["api_key"]:
            headers["Authorization"] = "Bearer " + s["api_key"]
        request = urllib.request.Request(s["url"].rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                         headers=headers, method="POST")
        start = time.monotonic()
        try:
            with self.opener(request, timeout=self.timeout) as r:
                reply = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise AssistantError(f"the model's server answered HTTP {e.code}: {e.read(300).decode(errors='replace')}")
        except (urllib.error.URLError, OSError) as e:
            raise AssistantError(f"the model's server can't be reached ({getattr(e, 'reason', e)})")
        except ValueError:
            raise AssistantError("the model's server didn't answer JSON")
        try:
            text = reply["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise AssistantError("the model's answer has no text")
        # Reasoning models may think aloud first: only the answer is spoken.
        text = re.sub(r"(?s)<think>.*?</think>", "", text).strip()
        return {"text": text, "seconds": round(time.monotonic() - start, 2), "model": reply.get("model", s["model"])}
