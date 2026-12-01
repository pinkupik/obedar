"""Minimal client for an OpenAI-compatible chat API."""

import time

import httpx

from obedar.config import Llm

RETRY_AFTER_HEADER = "Retry-After"


class LlmError(Exception):
    """The model could not be reached or gave an unusable answer."""


def complete(llm: Llm, system: str, user: str) -> str:
    payload = {
        "model": llm.model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    try:
        response = _post_with_retries(llm, payload)
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"] or ""
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as error:
        raise LlmError(f"{llm.model}: {type(error).__name__}: {error}") from error


def _post_with_retries(llm: Llm, payload: dict) -> httpx.Response:
    key = llm.key_file.read_text(encoding="utf-8").strip()
    for attempt in range(1, llm.max_attempts + 1):
        response = httpx.post(
            f"{llm.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json=payload,
            timeout=llm.timeout_s,
        )
        if response.status_code != httpx.codes.TOO_MANY_REQUESTS or attempt == llm.max_attempts:
            return response
        time.sleep(_wait_s(response, llm.retry_wait_s * attempt))
    raise ValueError("max_attempts must be at least 1")


def _wait_s(response: httpx.Response, default_s: float) -> float:
    requested = response.headers.get(RETRY_AFTER_HEADER, "")
    return max(float(requested), default_s) if requested.isdigit() else default_s
