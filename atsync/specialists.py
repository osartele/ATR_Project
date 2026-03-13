from __future__ import annotations

from pathlib import Path

from .codex_client import CodexCLIError, run_codex_exec
from .models import ScenarioSpec, SyncApproach


def _build_specialist_prompt(scenario: ScenarioSpec, approach: SyncApproach) -> str:
    if approach == SyncApproach.REGENERATIVE:
        role = "Regenerative synchronization specialist"
        objective = (
            "Generate additive synchronized tests for the evolved focal API and flag stale impacted tests that should be quarantined."
        )
    else:
        role = "Iterative healing specialist"
        objective = (
            "Propose minimal patches to failing impacted tests using failure context while preserving non-impacted behavior."
        )

    return (
        f"You are a {role}.\n"
        f"Objective: {objective}\n"
        f"Scenario ID: {scenario.scenario_id}\n"
        f"Evolution family: {scenario.evolution_family.value}\n"
        f"Operator: {scenario.operator_id}\n"
        f"Focal signature: {scenario.focal_signature}\n"
        f"Impacted tests: {', '.join(scenario.impacted_tests)}\n"
        "Return concise actionable patch guidance."
    )


def run_specialist(
    scenario: ScenarioSpec,
    approach: SyncApproach,
    model: str | None = "default",
    dotenv_path: str = ".env",
) -> dict[str, str]:
    _ = dotenv_path
    prompt = _build_specialist_prompt(scenario, approach)
    try:
        text = run_codex_exec(prompt=prompt, model=model, cwd=str(Path.cwd()))
        return {
            "status": "ok",
            "model": model,
            "provider": "codex_cli",
            "prompt": prompt,
            "response_text": text,
        }
    except CodexCLIError as exc:
        return {
            "status": "error",
            "model": model,
            "provider": "codex_cli",
            "prompt": prompt,
            "response_text": "",
            "error": str(exc),
        }
