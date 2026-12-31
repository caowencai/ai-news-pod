from __future__ import annotations

import json
import logging
import os
import time

import httpx

log = logging.getLogger(__name__)


class LLMError(Exception):
    pass


def extract_json(text: str) -> dict:
    if not isinstance(text, str) or not text.strip():
        raise LLMError("empty LLM response")
    s = text.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else s
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
    start, end = s.find("{"), s.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise LLMError(f"no JSON object in response: {text[:200]!r}")
    try:
        data = json.loads(s[start:end + 1])
    except ValueError as exc:
        raise LLMError(f"invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise LLMError("LLM JSON is not an object")
    return data


class LLMClient:
    def __init__(self, cfg: dict, api_key: str | None = None):
        self.cfg = cfg
        self.api_key = api_key or os.environ.get(cfg.get("api_key_env", "DEEPSEEK_API_KEY"), "")
        if not self.api_key:
            raise LLMError(f"missing API key env {cfg.get('api_key_env', 'DEEPSEEK_API_KEY')}")

    def chat_json(self, system: str, user: str) -> dict:
        url = self.cfg["base_url"].rstrip("/") + "/chat/completions"
        payload = {
            "model": self.cfg.get("model", "deepseek-chat"),
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": self.cfg.get("temperature", 0.3),
            "max_tokens": self.cfg.get("max_tokens", 4096),
            "response_format": {"type": "json_object"},
        }
        headers = {"Authorization": f"Bearer {self.api_key}",
                   "Content-Type": "application/json"}
        last: Exception | None = None
        for attempt in range(3):
            try:
                resp = httpx.post(url, json=payload, headers=headers,
                                  timeout=self.cfg.get("timeout", 120))
                if resp.status_code >= 400:
                    raise LLMError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                body = resp.json()
                content = body["choices"][0]["message"]["content"]
                return extract_json(content)
            except Exception as exc:  # noqa: BLE001
                last = exc
                log.warning("LLM call failed (attempt %d/3): %s", attempt + 1, exc)
                if attempt < 2:
                    time.sleep(2 ** attempt)
        raise LLMError(f"LLM call failed after retries: {last}")
