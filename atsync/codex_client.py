from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path


class CodexCLIError(RuntimeError):
    pass


def resolve_codex_executable() -> str:
    codex_path = shutil.which("codex")
    if codex_path:
        return codex_path

    # Fallback to typical npm global path on Windows.
    fallback = Path.home() / "AppData" / "Roaming" / "npm" / "codex.cmd"
    if fallback.exists():
        return str(fallback)

    raise CodexCLIError("codex CLI not found in PATH.")


def run_codex_exec(
    prompt: str,
    model: str | None = "default",
    cwd: str | None = None,
) -> str:
    codex = resolve_codex_executable()
    run_cwd = cwd or str(Path.cwd())

    with tempfile.NamedTemporaryFile(mode="w+", suffix=".txt", delete=False) as tmp:
        output_path = tmp.name

    command = [
        codex,
        "exec",
        "--skip-git-repo-check",
        "-C",
        run_cwd,
        "-s",
        "read-only",
        "--output-last-message",
        output_path,
    ]
    if model and model != "default":
        command.extend(["-m", model])
    command.append(prompt)

    proc = subprocess.run(command, text=True, capture_output=True, check=False, timeout=300)
    if proc.returncode != 0:
        raise CodexCLIError(
            "codex exec failed with exit code "
            f"{proc.returncode}. stderr: {proc.stderr.strip()} stdout: {proc.stdout.strip()}"
        )

    text = Path(output_path).read_text(encoding="utf-8", errors="ignore").strip()
    return text
