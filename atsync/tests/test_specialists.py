from __future__ import annotations

import unittest
from unittest import mock

from atsync.models import EvolutionFamily, ScenarioSpec, SyncApproach, ValidityStatus
from atsync.specialists import run_specialist


class SpecialistTests(unittest.TestCase):
    def _scenario(self) -> ScenarioSpec:
        return ScenarioSpec(
            scenario_id="SCN-1",
            pair_id="pair-1",
            focal_signature="A.f()",
            test_signature="ATest.testF()",
            focal_file="src/main/A.java",
            test_file="src/test/ATest.java",
            evolution_family=EvolutionFamily.API_TYPE,
            operator_id="TYPE_WIDEN_WRAP",
            operator_contract_id="contract.type_widen_wrap.v1",
            changed_files=["src/main/A.java"],
            impacted_tests=["ATest.testF()"],
            validity_status=ValidityStatus.PENDING,
            invalid_reason="",
            gate_results={},
        )

    @mock.patch(
        "atsync.specialists.run_codex_exec",
        return_value="Patch guidance",
    )
    def test_run_specialist_success(self, _mock_call: mock.Mock) -> None:
        result = run_specialist(self._scenario(), SyncApproach.REGENERATIVE)
        self.assertEqual("ok", result["status"])
        self.assertEqual("codex_cli", result["provider"])
        self.assertIn("Patch guidance", result["response_text"])


if __name__ == "__main__":
    unittest.main()
