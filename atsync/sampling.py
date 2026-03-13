from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .constants import FAMILY_ROTATION
from .models import EvolutionFamily


def _default_counts() -> dict[str, int]:
    return {family.value: 0 for family in FAMILY_ROTATION}


def load_selection_state(path: str | Path) -> dict[str, Any]:
    state_path = Path(path)
    if not state_path.exists():
        return {
            "counts": _default_counts(),
            "used_scenarios": [],
            "samples": [],
        }

    state = json.loads(state_path.read_text(encoding="utf-8"))
    counts = _default_counts()
    counts.update({k: int(v) for k, v in state.get("counts", {}).items()})

    return {
        "counts": counts,
        "used_scenarios": [str(x) for x in state.get("used_scenarios", [])],
        "samples": [dict(x) for x in state.get("samples", [])],
    }


def save_selection_state(path: str | Path, state: dict[str, Any]) -> None:
    state_path = Path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def choose_next_family(counts: dict[str, int]) -> EvolutionFamily:
    min_count = min(counts.get(family.value, 0) for family in FAMILY_ROTATION)
    for family in FAMILY_ROTATION:
        if counts.get(family.value, 0) == min_count:
            return family
    return FAMILY_ROTATION[0]


def pick_single_scenario(
    scenarios: list[dict[str, Any]],
    target_family: EvolutionFamily,
    used_scenarios: list[str],
) -> dict[str, Any]:
    family_candidates = sorted(
        [
            s
            for s in scenarios
            if str(s.get("evolution_family", "")) == target_family.value
        ],
        key=lambda x: str(x.get("scenario_id", "")),
    )

    if not family_candidates:
        raise ValueError(f"No scenarios found for family {target_family.value}")

    for scenario in family_candidates:
        if str(scenario.get("scenario_id", "")) not in used_scenarios:
            return scenario

    # If all family scenarios were already used, recycle deterministically.
    return family_candidates[0]


def select_next_sample_scenario(
    scenarios: list[dict[str, Any]],
    selection_state: dict[str, Any],
) -> dict[str, Any]:
    counts = selection_state["counts"]
    used = selection_state["used_scenarios"]

    family = choose_next_family(counts)
    scenario = pick_single_scenario(scenarios, family, used)
    scenario_id = str(scenario["scenario_id"])

    counts[family.value] = int(counts.get(family.value, 0)) + 1
    if scenario_id not in used:
        used.append(scenario_id)

    selection_state["samples"].append(
        {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "scenario_id": scenario_id,
            "evolution_family": family.value,
        }
    )

    return {
        "scenario_id": scenario_id,
        "evolution_family": family.value,
        "counts": dict(counts),
    }
