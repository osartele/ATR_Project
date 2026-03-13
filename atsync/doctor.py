from __future__ import annotations

from pathlib import Path

from .codex_client import CodexCLIError, resolve_codex_executable
from .env import get_openai_api_key, load_dotenv
from .runtime import RuntimeConfig


def run_system_checks(dotenv_path: str = ".env") -> dict:
    checks: dict[str, dict[str, str]] = {}

    path = Path(dotenv_path)
    checks["dotenv_file"] = {
        "status": "ok" if path.exists() else "missing",
        "detail": str(path.resolve()),
    }

    try:
        codex_path = resolve_codex_executable()
        checks["codex_cli"] = {
            "status": "ok",
            "detail": codex_path,
        }
    except CodexCLIError as exc:
        checks["codex_cli"] = {
            "status": "error",
            "detail": str(exc),
        }

    # Optional informational check; Codex CLI is the primary execution backend.
    try:
        load_dotenv(path)
        _ = get_openai_api_key(path)
        checks["openai_api_key_optional"] = {
            "status": "ok",
            "detail": "OPENAI_API_KEY resolved",
        }
    except ValueError:
        checks["openai_api_key_optional"] = {
            "status": "warn",
            "detail": "OPENAI_API_KEY not set (not required when using Codex CLI backend).",
        }

    runtime = RuntimeConfig()
    try:
        docker_path = runtime.resolve_docker_executable()
        checks["docker"] = {
            "status": "ok",
            "detail": docker_path,
        }
    except FileNotFoundError as exc:
        checks["docker"] = {
            "status": "error",
            "detail": str(exc),
        }

    overall_ok = all(entry["status"] in {"ok", "warn"} for entry in checks.values())
    return {
        "overall_status": "ok" if overall_ok else "error",
        "checks": checks,
    }
