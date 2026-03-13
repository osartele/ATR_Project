from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from .models import ValidityStatus


def _load_run_records(run_dir: str | Path) -> list[dict[str, Any]]:
    directory = Path(run_dir)
    if not directory.exists():
        raise FileNotFoundError(f"run directory not found: {directory}")

    records: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if "scenario_id" in payload and "approach" in payload:
            records.append(payload)
    return records


def _average(values: list[float]) -> float:
    if not values:
        return 0.0
    return round(sum(values) / len(values), 6)


def build_evaluation_report(run_dir: str | Path) -> dict[str, Any]:
    records = _load_run_records(run_dir)

    valid_records = [r for r in records if bool(r.get("validity_eligible_for_scoring"))]
    invalid_records = [r for r in records if not bool(r.get("validity_eligible_for_scoring"))]

    by_approach: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in valid_records:
        by_approach[str(record.get("approach", "unknown"))].append(record)

    comparative: dict[str, Any] = {
        "total_valid_runs": len(valid_records),
        "approaches": {},
    }
    for approach, approach_records in by_approach.items():
        comparative["approaches"][approach] = {
            "run_count": len(approach_records),
            "avg_pass_rate": _average([float(r.get("health", {}).get("pass_rate", 0.0)) for r in approach_records]),
            "avg_jacoco_delta": _average([float(r.get("coverage", {}).get("jacoco_delta", 0.0)) for r in approach_records]),
            "avg_pit_delta": _average([float(r.get("mutation", {}).get("pit_delta", 0.0)) for r in approach_records]),
            "quarantine_count": sum(len(r.get("quarantined_tests", [])) for r in approach_records),
        }

    invalid_reason_counts: dict[str, int] = defaultdict(int)
    invalid_list: list[dict[str, Any]] = []
    for record in invalid_records:
        reason = str(record.get("invalid_reason", "UNKNOWN")) or "UNKNOWN"
        invalid_reason_counts[reason] += 1
        invalid_list.append(
            {
                "run_id": record.get("run_id"),
                "scenario_id": record.get("scenario_id"),
                "approach": record.get("approach"),
                "validity_status": record.get("validity_status", ValidityStatus.PENDING.value),
                "invalid_reason": reason,
            }
        )

    gate_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "gate_a_pass": 0, "gate_b_pass": 0, "gate_c_pass": 0})
    for record in records:
        family = str(record.get("evolution_family", "UNKNOWN"))
        ctx = record.get("gate_context", {})
        gate_stats[family]["total"] += 1
        if bool(ctx.get("gate_a", {}).get("passed")):
            gate_stats[family]["gate_a_pass"] += 1
        if bool(ctx.get("gate_b", {}).get("passed")):
            gate_stats[family]["gate_b_pass"] += 1
        if bool(ctx.get("gate_c", {}).get("passed")):
            gate_stats[family]["gate_c_pass"] += 1

    gate_pass_rates: dict[str, Any] = {}
    for family, stats in gate_stats.items():
        total = stats["total"]
        gate_pass_rates[family] = {
            "total_runs": total,
            "gate_a_pass_rate": round(stats["gate_a_pass"] / total, 6) if total else 0.0,
            "gate_b_pass_rate": round(stats["gate_b_pass"] / total, 6) if total else 0.0,
            "gate_c_pass_rate": round(stats["gate_c_pass"] / total, 6) if total else 0.0,
        }

    return {
        "comparative_results_valid_only": comparative,
        "excluded_invalid_scenarios": {
            "count": len(invalid_records),
            "invalid_reason_counts": dict(sorted(invalid_reason_counts.items())),
            "runs": invalid_list,
        },
        "integrity_tables": {
            "gate_pass_rates_by_family": gate_pass_rates,
            "total_runs": len(records),
        },
    }


def write_evaluation_report(output_path: str | Path, report: dict[str, Any]) -> None:
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2), encoding="utf-8")
