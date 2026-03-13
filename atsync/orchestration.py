from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import RunResult, ScenarioSpec, SyncApproach
from .runtime import RuntimeConfig
from .run_pipeline import run_single_scenario


@dataclass(frozen=True)
class Budget:
    max_attempts: int
    max_seconds: float


class SyncCoordinator:
    """
    Coordinator for the two specialist flows:
    - regenerative synchronization
    - iterative healing

    Enforces equal attempt/time budgets for fairness.
    """

    def run_both(
        self,
        scenario: ScenarioSpec,
        budget: Budget,
        gate_context_by_approach: dict[SyncApproach, dict[str, Any] | None] | None = None,
        metrics_by_approach: dict[SyncApproach, dict[str, Any] | None] | None = None,
        agent_mode: bool = False,
        agent_model: str | None = "default",
        dotenv_path: str = ".env",
        real_runtime: bool = False,
        runtime_config: RuntimeConfig | None = None,
        runtime_workspace: str | Path = ".",
    ) -> dict[SyncApproach, RunResult]:
        gate_context_by_approach = gate_context_by_approach or {}
        metrics_by_approach = metrics_by_approach or {}

        results: dict[SyncApproach, RunResult] = {}
        for approach in (SyncApproach.REGENERATIVE, SyncApproach.HEALING):
            result = run_single_scenario(
                scenario=scenario,
                approach=approach,
                max_attempts=budget.max_attempts,
                max_seconds=budget.max_seconds,
                gate_context_overrides=gate_context_by_approach.get(approach),
                metrics_overrides=metrics_by_approach.get(approach),
                agent_mode=agent_mode,
                agent_model=agent_model,
                dotenv_path=dotenv_path,
                real_runtime=real_runtime,
                runtime_config=runtime_config,
                runtime_workspace=runtime_workspace,
            )
            results[approach] = result

        return results
