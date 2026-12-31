"""Shared parts of the LLM steps: the API key, one call to the generative LLM, and the table of model names."""
import json
import os
import time

import requests
from sqlalchemy import text

from torko.llm import usage


def api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise SystemExit("GEMINI_API_KEY is not set. Add it to .env, then run: set -a && source .env && set +a")
    return key


class ApiError(Exception):
    pass


THINKING_LEVELS = ("low", "medium", "high")
TIER_VARIABLE = "TORKO_LLM_TIER"
TIERS = ("standard", "flex")
TIMEOUTS = {"standard": 300, "flex": 900}   # seconds; a flex call has a target of 1 to 15 minutes
FLEX_PATIENCE = 30 * 60                     # seconds that a step waits for flex capacity before it pays the standard price
_flex_down_since: dict[str, float] = {}     # model -> the time of its first failed flex try after its last flex answer


def price_tier() -> str:
    """The price tier of the calls: `standard`, or `flex` for half the price and slower answers."""
    tier = os.environ.get(TIER_VARIABLE) or "standard"
    if tier not in TIERS:
        raise SystemExit(f"{TIER_VARIABLE} is {tier!r}. It must be one of: {', '.join(TIERS)}")
    return tier


def flex_is_down(model: str) -> bool:
    """True when the flex tier gave this process no answer from the model for FLEX_PATIENCE."""
    since = _flex_down_since.get(model)
    return since is not None and time.monotonic() - since >= FLEX_PATIENCE


def generate(model: str, system: str, body_text: str, key: str, schema: dict, retries: int = 8,
             thinking: str | None = None) -> tuple[dict, dict]:
    """One call to the generative LLM with a JSON answer that keeps to the schema. Returns the parsed answer
    and the token counts. It waits and asks again on HTTP 429, on server errors, on a timeout, and on a dropped
    connection.
    With the tier `flex`, a call asks again for FLEX_PATIENCE, then it goes to the standard price. One timeout also
    sends it there. When flex gave no answer to any call of the step for FLEX_PATIENCE, the other calls of the step do
    not wait again. So a lack of flex capacity makes a step dearer, but it does not stop the job.
    thinking: one of THINKING_LEVELS, or None for the default level of the model."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": body_text}]}],
        "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema},
    }
    if thinking is not None:
        if thinking not in THINKING_LEVELS:
            raise ValueError(f"unknown thinking level {thinking!r}")
        body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": thinking}
    tier = price_tier()
    if tier == "flex" and flex_is_down(model):
        tier = "standard"
    if tier == "flex":
        body["serviceTier"] = "flex"
    attempt, started = 0, time.monotonic()
    while tier == "flex" or attempt < retries:
        wait = min(60, 5 * 2 ** attempt)
        attempt += 1
        timed_out = False
        try:
            resp = requests.post(url, json=body, headers={"x-goog-api-key": key}, timeout=TIMEOUTS[tier])
            problem = f"HTTP {resp.status_code}" if resp.status_code == 429 or resp.status_code >= 500 else None
        except (requests.Timeout, requests.ConnectionError) as exc:
            problem, timed_out = type(exc).__name__, isinstance(exc, requests.Timeout)
        if problem:
            if tier == "flex":
                _flex_down_since.setdefault(model, time.monotonic())
            if tier == "flex" and (timed_out or flex_is_down(model) or time.monotonic() - started >= FLEX_PATIENCE):
                print(f"  {problem} on the flex tier, ask at the standard price", flush=True)
                tier, attempt = "standard", 0
                del body["serviceTier"]
                continue
            print(f"  {problem}, wait {wait}s", flush=True)
            time.sleep(wait)
            continue
        if resp.status_code != 200:
            raise ApiError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        if tier == "flex":
            _flex_down_since.pop(model, None)
        data = resp.json()
        meta = data.get("usageMetadata", {})
        tokens = {"input": meta.get("promptTokenCount"), "output": meta.get("candidatesTokenCount"),
                  "thinking": meta.get("thoughtsTokenCount")}
        # Before the answer is read: a refused or broken answer also costs money.
        usage.record(model, tier, (meta.get("serviceTier") or "").lower() or None, tokens)
        parts = data["candidates"][0].get("content", {}).get("parts", [])
        raw = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        return json.loads(raw), tokens
    raise ApiError(f"no answer after {retries} attempts (rate limit, server error, or network)")


def model_id(conn, name: str) -> int:
    """The id of the model name. A new name is added to the table models.

    The function reads first. An INSERT with ON CONFLICT uses one number of the SMALLINT sequence on each call,
    also when the name exists, so many calls would use up the sequence.
    """
    found = conn.execute(text("SELECT id FROM models WHERE name = :n"), {"n": name}).scalar()
    if found is not None:
        return found
    conn.execute(text("INSERT INTO models (name) VALUES (:n) ON CONFLICT (name) DO NOTHING"), {"n": name})
    return conn.execute(text("SELECT id FROM models WHERE name = :n"), {"n": name}).scalar()
