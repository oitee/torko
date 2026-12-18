"""Shared parts of the LLM steps: the API key, one call to the generative LLM, and the table of model names."""
import json
import os
import time

import requests
from sqlalchemy import text


def api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise SystemExit("GEMINI_API_KEY is not set. Add it to .env, then run: set -a && source .env && set +a")
    return key


class ApiError(Exception):
    pass


THINKING_LEVELS = ("low", "medium", "high")


def generate(model: str, system: str, body_text: str, key: str, schema: dict, retries: int = 8,
             thinking: str | None = None) -> tuple[dict, dict]:
    """One call to the generative LLM with a JSON answer that keeps to the schema. Returns the parsed answer
    and the token counts. It waits and asks again on HTTP 429, on server errors, on a timeout, and on a dropped
    connection.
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
    for attempt in range(retries):
        try:
            resp = requests.post(url, json=body, headers={"x-goog-api-key": key}, timeout=300)
        except (requests.Timeout, requests.ConnectionError) as exc:
            wait = min(60, 5 * 2 ** attempt)
            print(f"  {type(exc).__name__}, wait {wait}s", flush=True)
            time.sleep(wait)
            continue
        if resp.status_code == 429 or resp.status_code >= 500:
            wait = min(60, 5 * 2 ** attempt)
            print(f"  HTTP {resp.status_code}, wait {wait}s", flush=True)
            time.sleep(wait)
            continue
        if resp.status_code != 200:
            raise ApiError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        parts = data["candidates"][0].get("content", {}).get("parts", [])
        raw = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        usage = data.get("usageMetadata", {})
        tokens = {"input": usage.get("promptTokenCount"), "output": usage.get("candidatesTokenCount"),
                  "thinking": usage.get("thoughtsTokenCount")}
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
