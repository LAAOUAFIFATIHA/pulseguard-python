"""Hybrid AI in Python: a local model on this computer, or Gemini in the cloud.

Each job picks a routing mode, like Firebase AI Logic does in the browser:

    PREFER_LOCAL  local model first, cloud if it is not available
    PREFER_CLOUD  cloud first, local model if the cloud call fails
    ONLY_LOCAL    never leaves the computer
    ONLY_CLOUD    cloud only

Local model: Ollama (https://ollama.com), for example `ollama pull gemma3:1b`.
Cloud model: Gemini through the google-genai SDK, with GEMINI_API_KEY set.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from enum import Enum


class Mode(str, Enum):
    PREFER_LOCAL = "prefer_local"
    PREFER_CLOUD = "prefer_cloud"
    ONLY_LOCAL = "only_local"
    ONLY_CLOUD = "only_cloud"


class Source(str, Enum):
    LOCAL = "local"
    CLOUD = "cloud"


class AIUnavailable(RuntimeError):
    """Neither side could answer."""


@dataclass
class Answer:
    text: str
    source: Source
    model: str
    ms: int


OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
LOCAL_MODEL = os.environ.get("LOCAL_MODEL", "gemma3:1b")
CLOUD_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")


# ── Local model (Ollama) ─────────────────────────────────────────────────────
def _ollama(path: str, payload: dict | None = None, timeout: float = 60):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(OLLAMA_URL + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def local_status() -> str:
    """'available', 'missing-model' (Ollama runs but the model is not pulled) or 'unavailable'."""
    try:
        tags = _ollama("/api/tags", timeout=2)
    except (OSError, ValueError):
        return "unavailable"
    names = {m.get("name", "") for m in tags.get("models", [])}
    base = LOCAL_MODEL.split(":")[0]
    return "available" if LOCAL_MODEL in names or any(n.split(":")[0] == base for n in names) else "missing-model"


def _local(prompt: str, schema: dict | None) -> str:
    payload = {"model": LOCAL_MODEL, "prompt": prompt, "stream": False}
    if schema:
        payload["format"] = schema  # Ollama structured output: the answer follows the JSON schema
    return _ollama("/api/generate", payload)["response"]


# ── Cloud model (Gemini) ─────────────────────────────────────────────────────
_client = None


def cloud_status() -> str:
    return "available" if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") else "no-api-key"


def _cloud(prompt: str, schema: dict | None) -> str:
    global _client
    if cloud_status() != "available":
        raise AIUnavailable("No GEMINI_API_KEY set.")
    from google import genai  # imported only when needed
    from google.genai import types

    if _client is None:
        _client = genai.Client()
    config = None
    if schema:
        config = types.GenerateContentConfig(response_mime_type="application/json", response_json_schema=schema)
    resp = _client.models.generate_content(model=CLOUD_MODEL, contents=prompt, config=config)
    return resp.text or ""


# ── Routing ──────────────────────────────────────────────────────────────────
def _order(mode: Mode) -> list[Source]:
    return {
        Mode.PREFER_LOCAL: [Source.LOCAL, Source.CLOUD],
        Mode.PREFER_CLOUD: [Source.CLOUD, Source.LOCAL],
        Mode.ONLY_LOCAL: [Source.LOCAL],
        Mode.ONLY_CLOUD: [Source.CLOUD],
    }[mode]


def generate(prompt: str, mode: Mode, schema: dict | None = None) -> Answer:
    """Runs the prompt where the mode says; reports which side answered and how long it took."""
    errors = []
    for source in _order(mode):
        if source is Source.LOCAL and local_status() != "available":
            errors.append("local model not available")
            continue
        started = time.perf_counter()
        try:
            text = _local(prompt, schema) if source is Source.LOCAL else _cloud(prompt, schema)
        except Exception as err:  # network, quota, model errors: try the other side
            errors.append(f"{source.value}: {err}")
            continue
        model = LOCAL_MODEL if source is Source.LOCAL else CLOUD_MODEL
        return Answer(text.strip(), source, model, round((time.perf_counter() - started) * 1000))
    raise AIUnavailable("; ".join(errors) or "no model")


def parse_json(text: str):
    """JSON from a model answer, even when it is wrapped in ``` fences."""
    return json.loads(re.sub(r"^```(json)?|```$", "", text.strip()).strip())


# ── One function per job, each with its own routing ──────────────────────────
def coach(prompt: str) -> Answer:
    """Short, frequent tips: fast and private on the local model."""
    return generate(prompt, Mode.PREFER_LOCAL)


def safety_check(prompt: str) -> Answer:
    return generate(prompt, Mode.PREFER_LOCAL)


def report(prompt: str) -> Answer:
    """Long doctor report: the bigger cloud model first."""
    return generate(prompt, Mode.PREFER_CLOUD)


SYMPTOM_TAGS = ["chest_pain", "palpitations", "dizziness", "shortness_of_breath", "fatigue", "none"]
SYMPTOM_SCHEMA = {
    "type": "object",
    "properties": {
        "tags": {"type": "array", "items": {"type": "string", "enum": SYMPTOM_TAGS}},
        "severity": {"type": "string", "enum": ["low", "medium", "high"]},
        "summary": {"type": "string"},
    },
    "required": ["tags", "severity", "summary"],
}


def symptoms(prompt: str, allow_cloud: bool) -> tuple[dict, Answer]:
    """Private notes stay on this computer; the cloud is used only if the user agreed."""
    try:
        ans = generate(prompt, Mode.ONLY_LOCAL, SYMPTOM_SCHEMA)
    except AIUnavailable:
        if not allow_cloud:
            raise
        ans = generate(prompt, Mode.ONLY_CLOUD, SYMPTOM_SCHEMA)
    return parse_json(ans.text), ans


def plan(prompt: str, schema: dict) -> tuple[dict, Answer]:
    """Run plan as strict JSON; one retry if the answer can't be read."""
    last = None
    for _ in range(2):
        try:
            ans = generate(prompt, Mode.PREFER_CLOUD, schema)
            return parse_json(ans.text), ans
        except (ValueError, AIUnavailable) as err:
            last = err
    raise AIUnavailable(str(last))
