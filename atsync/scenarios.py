from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .constants import DEFAULT_SEED, FAMILY_ROTATION
from .contracts import build_contract_probe_spec
from .labels import load_label_pairs
from .models import EvolutionFamily, ScenarioSpec, ValidityStatus
from .operators import get_operator_catalog, pick_operator_for_pair


def assign_family(index: int) -> EvolutionFamily:
    return FAMILY_ROTATION[index % len(FAMILY_ROTATION)]


def generate_scenarios(labels_dir: str, seed: int = DEFAULT_SEED) -> list[ScenarioSpec]:
    # The seed is kept for compatibility and explicit reproducibility metadata,
    # while assignment remains deterministic by sorted label order.
    _ = seed

    pairs = load_label_pairs(labels_dir)
    catalog = get_operator_catalog()

    scenarios: list[ScenarioSpec] = []
    for index, pair in enumerate(pairs):
        family = assign_family(index)
        operator, fallback_chain = pick_operator_for_pair(pair, family, catalog)

        scenario = ScenarioSpec(
            scenario_id=f"SCN-{pair.pair_id}",
            pair_id=pair.pair_id,
            focal_signature=pair.focal_signature,
            test_signature=pair.test_signature,
            focal_file=pair.focal_file,
            test_file=pair.test_file,
            evolution_family=family,
            operator_id=operator.operator_id,
            operator_contract_id=operator.contract_id,
            changed_files=[pair.focal_file],
            impacted_tests=[pair.test_signature],
            validity_status=ValidityStatus.PENDING,
            invalid_reason="",
            gate_results={
                "gate_a": {"passed": False, "details": {}},
                "gate_b": {"passed": False, "details": {}},
                "gate_c": {"passed": False, "details": {}},
                "overall_valid": False,
                "operator_applicability_reason": "applicability-driven selection",
                "fallback_chain": fallback_chain,
                "contract_probe_spec": build_contract_probe_spec(operator.operator_id, f"SCN-{pair.pair_id}"),
            },
        )
        scenarios.append(scenario)

    return scenarios


def write_scenarios(output_path: str | Path, scenarios: list[ScenarioSpec], seed: int = DEFAULT_SEED) -> None:
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    payload: dict[str, Any] = {
        "metadata": {
            "seed": seed,
            "scenario_unit": "pair",
            "distribution": "balanced_stratified_deterministic",
            "scenario_count": len(scenarios),
        },
        "scenarios": [s.to_dict() for s in scenarios],
    }
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load_scenarios(path: str | Path) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return payload["scenarios"]
