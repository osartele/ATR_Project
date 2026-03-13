from __future__ import annotations

import unittest

from atsync.sampling import select_next_sample_scenario


class SamplingTests(unittest.TestCase):
    def _scenarios(self) -> list[dict[str, str]]:
        return [
            {"scenario_id": "S1", "evolution_family": "API_TYPE"},
            {"scenario_id": "S2", "evolution_family": "API_TYPE"},
            {"scenario_id": "S3", "evolution_family": "COLLAB_PROTOCOL"},
            {"scenario_id": "S4", "evolution_family": "COLLAB_PROTOCOL"},
            {"scenario_id": "S5", "evolution_family": "EXCEPTION_CONTRACT"},
            {"scenario_id": "S6", "evolution_family": "EXCEPTION_CONTRACT"},
        ]

    def test_selects_single_balanced_family_per_sample(self) -> None:
        state = {
            "counts": {
                "API_TYPE": 0,
                "COLLAB_PROTOCOL": 0,
                "EXCEPTION_CONTRACT": 0,
            },
            "used_scenarios": [],
            "samples": [],
        }

        families: list[str] = []
        scenario_ids: list[str] = []
        for _ in range(6):
            selection = select_next_sample_scenario(self._scenarios(), state)
            families.append(selection["evolution_family"])
            scenario_ids.append(selection["scenario_id"])

        self.assertEqual(["API_TYPE", "COLLAB_PROTOCOL", "EXCEPTION_CONTRACT", "API_TYPE", "COLLAB_PROTOCOL", "EXCEPTION_CONTRACT"], families)
        self.assertEqual(6, len(scenario_ids))
        self.assertEqual(6, len(state["samples"]))
        self.assertEqual({"API_TYPE": 2, "COLLAB_PROTOCOL": 2, "EXCEPTION_CONTRACT": 2}, state["counts"])


if __name__ == "__main__":
    unittest.main()
