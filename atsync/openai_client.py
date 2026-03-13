from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from .env import get_openai_api_key


OPENAI_RESPONSES_ENDPOINT = "https://api.openai.com/v1/responses"


class OpenAIResponseError(RuntimeError):
    pass


def _redact_sensitive(text: str) -> str:
    # Redact key-like tokens that may appear in upstream error payloads.
    return re.sub(r"sk-[A-Za-z0-9_\-]+", "sk-***REDACTED***", text)


def _extract_text(payload: dict) -> str:
    output = payload.get("output", [])
    if isinstance(output, list):
        chunks: list[str] = []
        for item in output:
            contents = item.get("content", []) if isinstance(item, dict) else []
            for content in contents:
                text = content.get("text") if isinstance(content, dict) else None
                if isinstance(text, str) and text.strip():
                    chunks.append(text)
        if chunks:
            return "\n".join(chunks)

    output_text = payload.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text

    return ""


def call_openai_responses(
    prompt: str,
    model: str = "gpt-5-mini",
    temperature: float | None = None,
    dotenv_path: str = ".env",
) -> dict:
    api_key = get_openai_api_key(dotenv_path)

    body: dict[str, object] = {
        "model": model,
        "input": prompt,
    }
    if temperature is not None:
        body["temperature"] = temperature
    data = json.dumps(body).encode("utf-8")

    request = urllib.request.Request(
        OPENAI_RESPONSES_ENDPOINT,
        data=data,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        message = _redact_sensitive(exc.read().decode("utf-8", errors="ignore"))
        raise OpenAIResponseError(f"OpenAI HTTP {exc.code}: {message}") from exc
    except urllib.error.URLError as exc:
        raise OpenAIResponseError(f"OpenAI connection error: {exc}") from exc

    payload = json.loads(raw)
    payload["_extracted_text"] = _extract_text(payload)
    return payload
