from __future__ import annotations

import os
from pathlib import Path


DEFAULT_DOTENV_PATH = Path(".env")


def load_dotenv(dotenv_path: str | Path = DEFAULT_DOTENV_PATH) -> dict[str, str]:
    path = Path(dotenv_path)
    loaded: dict[str, str] = {}

    if not path.exists():
        return loaded

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key:
            continue
        os.environ.setdefault(key, value)
        loaded[key] = value

    return loaded


def get_openai_api_key(dotenv_path: str | Path = DEFAULT_DOTENV_PATH) -> str:
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if api_key:
        return api_key

    loaded = load_dotenv(dotenv_path)
    api_key = loaded.get("OPENAI_API_KEY", "").strip()
    if api_key:
        return api_key

    raise ValueError(
        "OPENAI_API_KEY was not found. Add it to environment variables or the .env file as OPENAI_API_KEY=..."
    )
