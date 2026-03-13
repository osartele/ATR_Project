from __future__ import annotations

import unittest
from unittest import mock

from atsync.models import RunResult, ScenarioSpec, ValidityStatus
from atsync.orchestration import Budget, SyncCoordinator
from atsync.models import EvolutionFamily, SyncApproach


class OrchestrationTests(unittest.TestCase):
    def _scenario(self) -> ScenarioSpec:
        return ScenarioSpec(
            scenario_id="SCN-test",
            pair_id="pair-test",
            focal_signature="X.f()",
            test_signature="XTest.testF()",
            focal_file="src/main/X.java",
            test_file="src/test/XTest.java",
            evolution_family=EvolutionFamily.API_TYPE,
            operator_id="TYPE_WIDEN_WRAP",
            operator_contract_id="contract.type_widen_wrap.v1",
            changed_files=["src/main/X.java"],
            impacted_tests=["XTest.testF()"],
            validity_status=ValidityStatus.PENDING,
            invalid_reason="",
            gate_results={},
        )

    def test_run_both_returns_two_approach_results_with_equal_budgets(self) -> None:
        scenario = self._scenario()

        coordinator = SyncCoordinator()
        results = coordinator.run_both(scenario=scenario, budget=Budget(max_attempts=2, max_seconds=60.0))

        self.assertIn(SyncApproach.REGENERATIVE, results)
        self.assertIn(SyncApproach.HEALING, results)
        self.assertEqual(2, results[SyncApproach.REGENERATIVE].attempts_used)
        self.assertEqual(2, results[SyncApproach.HEALING].attempts_used)

    def test_run_both_forwards_real_runtime_configuration(self) -> None:
        scenario = self._scenario()
        coordinator = SyncCoordinator()

        with mock.patch("atsync.orchestration.run_single_scenario") as mocked_run:
            def _fake_run_single_scenario(**kwargs) -> RunResult:
                return RunResult(
                    run_id=f"RUN-{scenario.scenario_id}-{kwargs['approach'].value}",
                    scenario_id=scenario.scenario_id,
                    pair_id=scenario.pair_id,
                    approach=kwargs["approach"],
                    evolution_family=scenario.evolution_family,
                    attempts_used=1,
                    wall_clock_seconds=0.0,
                    health={"compile_status": "PASS", "pass_rate": 1.0},
                    coverage={"jacoco_delta": 0.0},
                    mutation={"pit_delta": 0.0},
                    quarantined_tests=[],
                    gate_context={},
                    validity_status=ValidityStatus.VALID,
                    invalid_reason="",
                    validity_eligible_for_scoring=True,
                    agent_context={},
                )

            mocked_run.side_effect = _fake_run_single_scenario
            coordinator.run_both(
                scenario=scenario,
                budget=Budget(max_attempts=1, max_seconds=30.0),
                real_runtime=True,
                runtime_workspace="C:/Users/osart/ATR_Project",
            )

        self.assertEqual(2, mocked_run.call_count)
        for call in mocked_run.call_args_list:
            self.assertTrue(call.kwargs["real_runtime"])
            self.assertEqual("C:/Users/osart/ATR_Project", call.kwargs["runtime_workspace"])


if __name__ == "__main__":
    unittest.main()
