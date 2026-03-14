from __future__ import annotations

import difflib
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .contracts import default_contract_probe_results
from .evolution_apply import apply_evolution, resolve_focal_source_path
from .gates import (
    GateContext,
    evaluate_validity,
    gate_a_policy_for_operator,
    gate_a_requires_impacted_failure,
)
from .models import EvolutionFamily, RunResult, ScenarioSpec, SyncApproach, ValidityStatus
from .runtime import RealRuntimeResult, RuntimeConfig, run_real_measurements
from .specialists import run_specialist


DEFAULT_MAX_ATTEMPTS = 2
DEFAULT_MAX_SECONDS = 300.0
_REAL_RUNTIME_CACHE: dict[tuple[Any, ...], Any] = {}


def _snapshot_file_state(path: Path) -> tuple[dict[str, Any], str | None]:
    if not path.exists():
        return {"exists": False, "path": str(path)}, None

    payload = path.read_bytes()
    stat = path.stat()
    state: dict[str, Any] = {
        "exists": True,
        "path": str(path),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "size_bytes": len(payload),
        "mtime_utc": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
    }
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        state["encoding"] = "binary_or_non_utf8"
        return state, None

    state["encoding"] = "utf-8"
    state["line_count"] = text.count("\n") + (1 if text else 0)
    return state, text


def _collect_evolution_materialization(
    scenario: ScenarioSpec,
    approach: SyncApproach,
    runtime_workspace: str | Path,
) -> dict[str, Any]:
    focal_path = resolve_focal_source_path(scenario, runtime_workspace)
    before_state, before_text = _snapshot_file_state(focal_path)
    apply_stage = apply_evolution(
        scenario=scenario,
        approach=approach,
        runtime_workspace=runtime_workspace,
    )
    after_state, after_text = _snapshot_file_state(focal_path)

    before_hash = before_state.get("sha256")
    after_hash = after_state.get("sha256")
    hash_changed = bool(before_hash and after_hash and before_hash != after_hash)
    materialized = bool(apply_stage.get("materialized")) or hash_changed

    diff_excerpt = ""
    if materialized and before_text is not None and after_text is not None:
        diff_lines = list(
            difflib.unified_diff(
                before_text.splitlines(),
                after_text.splitlines(),
                fromfile="focal_before",
                tofile="focal_after",
                lineterm="",
            )
        )
        max_lines = 120
        if len(diff_lines) > max_lines:
            diff_excerpt = "\n".join(diff_lines[:max_lines]) + f"\n... truncated {len(diff_lines) - max_lines} diff lines ..."
        else:
            diff_excerpt = "\n".join(diff_lines)

    return {
        "focal_file_host_path": str(focal_path),
        "before": before_state,
        "after": after_state,
        "apply_stage": apply_stage,
        "materialized": materialized,
        "verification_status": "materialized" if materialized else "not_materialized",
        "diff_excerpt": diff_excerpt,
    }


def _scenario_from_dict(data: dict[str, Any]) -> ScenarioSpec:
    return ScenarioSpec(
        scenario_id=str(data["scenario_id"]),
        pair_id=str(data["pair_id"]),
        focal_signature=str(data["focal_signature"]),
        test_signature=str(data["test_signature"]),
        focal_file=str(data["focal_file"]),
        test_file=str(data["test_file"]),
        evolution_family=EvolutionFamily(str(data["evolution_family"])),
        operator_id=str(data["operator_id"]),
        operator_contract_id=str(data["operator_contract_id"]),
        changed_files=[str(x) for x in data.get("changed_files", [])],
        impacted_tests=[str(x) for x in data.get("impacted_tests", [])],
        validity_status=ValidityStatus(str(data.get("validity_status", "PENDING"))),
        invalid_reason=str(data.get("invalid_reason", "")),
        gate_results=dict(data.get("gate_results", {})),
    )


def load_scenario_by_id(scenarios_path: str | Path, scenario_id: str) -> ScenarioSpec:
    payload = json.loads(Path(scenarios_path).read_text(encoding="utf-8"))
    for raw in payload.get("scenarios", []):
        if raw.get("scenario_id") == scenario_id:
            return _scenario_from_dict(raw)
    raise ValueError(f"scenario not found: {scenario_id}")


def _default_gate_context(scenario: ScenarioSpec) -> GateContext:
    return GateContext(
        compile_exit_code=0,
        impacted_failures=[f"{scenario.test_signature}:expected_failure_after_evolution"],
        unimpacted_failures=[],
        contract_probes=default_contract_probe_results(
            operator_id=scenario.operator_id,
            scenario_id=scenario.scenario_id,
            passed=True,
        ),
        gate_a_policy=gate_a_policy_for_operator(scenario.operator_id),
        gate_a_requires_impacted_failure=gate_a_requires_impacted_failure(scenario.operator_id),
    )


def _gate_context_from_dict(data: dict[str, Any], scenario: ScenarioSpec) -> GateContext:
    impacted = [str(x) for x in data.get("impacted_failures", [])]
    unimpacted = [str(x) for x in data.get("unimpacted_failures", [])]
    contract_probes = {str(k): bool(v) for k, v in data.get("contract_probes", {}).items()}

    if not contract_probes:
        contract_probes = {scenario.operator_contract_id: False}

    raw_requires = data.get("gate_a_requires_impacted_failure", gate_a_requires_impacted_failure(scenario.operator_id))
    if isinstance(raw_requires, str):
        requires_impacted = raw_requires.strip().lower() in {"1", "true", "yes", "y"}
    else:
        requires_impacted = bool(raw_requires)

    return GateContext(
        compile_exit_code=int(data.get("compile_exit_code", 1)),
        impacted_failures=impacted,
        unimpacted_failures=unimpacted,
        contract_probes=contract_probes,
        gate_a_policy=str(data.get("gate_a_policy", gate_a_policy_for_operator(scenario.operator_id))),
        gate_a_requires_impacted_failure=requires_impacted,
    )


def run_single_scenario(
    scenario: ScenarioSpec,
    approach: SyncApproach,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    max_seconds: float = DEFAULT_MAX_SECONDS,
    gate_context_overrides: dict[str, Any] | None = None,
    metrics_overrides: dict[str, Any] | None = None,
    agent_mode: bool = False,
    agent_model: str | None = "default",
    dotenv_path: str = ".env",
    real_runtime: bool = False,
    runtime_config: RuntimeConfig | None = None,
    runtime_workspace: str | Path = ".",
) -> RunResult:
    start = time.monotonic()

    attempts_used = max(1, min(int(max_attempts), DEFAULT_MAX_ATTEMPTS))
    runtime_timeout = max(1, int(max_seconds))

    measured_metrics: dict[str, float] = {}
    runtime_context: dict[str, Any] = {"mode": "synthetic"}

    if gate_context_overrides:
        context = _gate_context_from_dict(gate_context_overrides, scenario)
        runtime_context = {"mode": "override"}
    elif real_runtime:
        resolved_runtime_config = runtime_config or RuntimeConfig()
        cache_key = (
            scenario.scenario_id,
            scenario.focal_file,
            scenario.test_signature,
            str(Path(runtime_workspace).resolve()),
            runtime_timeout,
            resolved_runtime_config,
        )
        runtime_outcome = _REAL_RUNTIME_CACHE.get(cache_key)
        runtime_cache_hit = runtime_outcome is not None
        runtime_cacheable = True
        if runtime_outcome is None:
            evolution_materialization = _collect_evolution_materialization(
                scenario=scenario,
                approach=approach,
                runtime_workspace=runtime_workspace,
            )
            if not evolution_materialization.get("materialized", False):
                runtime_outcome = RealRuntimeResult(
                    compile_exit_code=1,
                    impacted_failures=[],
                    unimpacted_failures=[],
                    pass_rate=0.0,
                    jacoco_delta=0.0,
                    pit_delta=0.0,
                    details={
                        "execution_status": "skipped_no_materialization",
                        "skip_reason": "Evolution did not materialize; runtime execution skipped.",
                        "evolution_materialization": evolution_materialization,
                        "bootstrap_exit_code": 126,
                    },
                )
            else:
                runtime_outcome = run_real_measurements(
                    scenario=scenario,
                    runtime_config=resolved_runtime_config,
                    host_workspace=runtime_workspace,
                    timeout_seconds=runtime_timeout,
                )
                runtime_outcome.details["evolution_materialization"] = evolution_materialization
            bootstrap_exit = int(runtime_outcome.details.get("bootstrap_exit_code", runtime_outcome.compile_exit_code))
            runtime_cacheable = runtime_outcome.compile_exit_code != 124 and bootstrap_exit != 124
            if runtime_cacheable:
                _REAL_RUNTIME_CACHE[cache_key] = runtime_outcome
        context = GateContext(
            compile_exit_code=runtime_outcome.compile_exit_code,
            impacted_failures=runtime_outcome.impacted_failures,
            unimpacted_failures=runtime_outcome.unimpacted_failures,
            contract_probes=default_contract_probe_results(
                operator_id=scenario.operator_id,
                scenario_id=scenario.scenario_id,
                passed=True,
            ),
            gate_a_policy=gate_a_policy_for_operator(scenario.operator_id),
            gate_a_requires_impacted_failure=gate_a_requires_impacted_failure(scenario.operator_id),
        )
        measured_metrics = {
            "pass_rate": runtime_outcome.pass_rate,
            "jacoco_delta": runtime_outcome.jacoco_delta,
            "pit_delta": runtime_outcome.pit_delta,
        }
        runtime_details = dict(runtime_outcome.details)
        runtime_context = {
            "mode": "real",
            "cache_hit": runtime_cache_hit,
            "cacheable": runtime_cacheable,
            "guard_blocked": runtime_details.get("execution_status") == "skipped_no_materialization",
            "details": runtime_details,
        }
    else:
        context = _default_gate_context(scenario)

    validity = evaluate_validity(context)

    metrics = dict(measured_metrics)
    if metrics_overrides:
        metrics.update(metrics_overrides)
    pass_rate = float(metrics.get("pass_rate", 1.0 if validity.status == ValidityStatus.VALID else 0.0))
    jacoco_delta = float(metrics.get("jacoco_delta", 0.0))
    pit_delta = float(metrics.get("pit_delta", 0.0))

    quarantined_tests: list[str] = []
    if approach == SyncApproach.REGENERATIVE and validity.status != ValidityStatus.VALID:
        quarantined_tests = list(scenario.impacted_tests)

    health = {
        "compile_status": "PASS" if context.compile_exit_code == 0 else "FAIL",
        "pass_rate": pass_rate,
    }
    coverage = {
        "jacoco_delta": jacoco_delta,
    }
    mutation = {
        "pit_delta": pit_delta,
    }

    gate_context = validity.gate_results.to_dict()
    gate_context["raw"] = {
        "compile_exit_code": context.compile_exit_code,
        "impacted_failures": context.impacted_failures,
        "unimpacted_failures": context.unimpacted_failures,
        "contract_probes": context.contract_probes,
        "gate_a_policy": context.gate_a_policy,
        "gate_a_requires_impacted_failure": context.gate_a_requires_impacted_failure,
    }
    gate_context["runtime"] = runtime_context

    agent_context: dict[str, Any] = {}
    if agent_mode:
        agent_context = run_specialist(
            scenario=scenario,
            approach=approach,
            model=agent_model,
            dotenv_path=dotenv_path,
        )

    elapsed = time.monotonic() - start

    return RunResult(
        run_id=f"RUN-{scenario.scenario_id}-{approach.value}",
        scenario_id=scenario.scenario_id,
        pair_id=scenario.pair_id,
        approach=approach,
        evolution_family=scenario.evolution_family,
        attempts_used=attempts_used,
        wall_clock_seconds=round(elapsed, 6),
        health=health,
        coverage=coverage,
        mutation=mutation,
        quarantined_tests=quarantined_tests,
        gate_context=gate_context,
        validity_status=validity.status,
        invalid_reason=validity.reason,
        validity_eligible_for_scoring=validity.status == ValidityStatus.VALID,
        agent_context=agent_context,
    )


def write_run_result(output_path: str | Path, run_result: RunResult) -> None:
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(run_result.to_dict(), indent=2), encoding="utf-8")
