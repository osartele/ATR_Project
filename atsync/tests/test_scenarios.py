from __future__ import annotations

import unittest
from collections import Counter

from atsync.scenarios import generate_scenarios


class ScenarioGenerationTests(unittest.TestCase):
    def test_generates_expected_distribution_and_fields(self) -> None:
        scenarios = generate_scenarios("C:/Users/osart/ATR_Project/Classes2Test")

        self.assertEqual(100, len(scenarios))

        family_counts = Counter(s.evolution_family.value for s in scenarios)
        self.assertEqual(34, family_counts["API_TYPE"])
        self.assertEqual(33, family_counts["COLLAB_PROTOCOL"])
        self.assertEqual(33, family_counts["EXCEPTION_CONTRACT"])

        operator_ids = {s.operator_id for s in scenarios}
        self.assertNotIn("BEHAVIOR_BOUNDARY_SHIFT", operator_ids)

        for scenario in scenarios:
            data = scenario.to_dict()
            self.assertIn("validity_status", data)
            self.assertIn("invalid_reason", data)
            self.assertIn("gate_results", data)
            self.assertIn("operator_contract_id", data)
            self.assertIn("contract_probe_spec", data["gate_results"])


if __name__ == "__main__":
    unittest.main()
