from __future__ import annotations

import unittest
from unittest import mock

from atsync.models import EvolutionFamily, ScenarioSpec, SyncApproach, ValidityStatus
from atsync.run_pipeline import _REAL_RUNTIME_CACHE, run_single_scenario
from atsync.runtime import RealRuntimeResult, RuntimeConfig


class RunPipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        _REAL_RUNTIME_CACHE.clear()

    def _scenario(self) -> ScenarioSpec:
        return ScenarioSpec(
            scenario_id="SCN-test",
            pair_id="42949039_429",
            focal_signature="org.example.Foo.bar()",
            test_signature="org.example.FooTest.testBar()",
            focal_file="junit/src/main/java/org/example/Foo.java",
            test_file="junit/src/test/java/org/example/FooTest.java",
            evolution_family=EvolutionFamily.API_TYPE,
            operator_id="TYPE_WIDEN_WRAP",
            operator_contract_id="contract.type_widen_wrap.v1",
            changed_files=["junit/src/main/java/org/example/Foo.java"],
            impacted_tests=["org.example.FooTest.testBar()"],
            validity_status=ValidityStatus.PENDING,
            invalid_reason="",
            gate_results={},
        )

    def test_real_runtime_populates_gates_and_metrics(self) -> None:
        scenario = self._scenario()
        runtime_result = RealRuntimeResult(
            compile_exit_code=0,
            impacted_failures=["org.example.FooTest.testBar"],
            unimpacted_failures=[],
            pass_rate=0.8,
            jacoco_delta=0.12,
            pit_delta=0.44,
            details={"repo_id": "42949039"},
        )

        with mock.patch("atsync.run_pipeline.run_real_measurements", return_value=runtime_result) as mocked_real:
            result = run_single_scenario(
                scenario=scenario,
                approach=SyncApproach.REGENERATIVE,
                real_runtime=True,
                runtime_config=RuntimeConfig(),
                runtime_workspace="C:/Users/osart/ATR_Project",
            )

        self.assertTrue(mocked_real.called)
        self.assertEqual("PASS", result.health["compile_status"])
        self.assertEqual(0.8, result.health["pass_rate"])
        self.assertEqual(0.12, result.coverage["jacoco_delta"])
        self.assertEqual(0.44, result.mutation["pit_delta"])
        self.assertEqual("real", result.gate_context["runtime"]["mode"])
        self.assertEqual(
            ["org.example.FooTest.testBar"],
            result.gate_context["raw"]["impacted_failures"],
        )

    def test_gate_overrides_skip_real_runtime_execution(self) -> None:
        scenario = self._scenario()
        with mock.patch("atsync.run_pipeline.run_real_measurements") as mocked_real:
            result = run_single_scenario(
                scenario=scenario,
                approach=SyncApproach.HEALING,
                gate_context_overrides={
                    "compile_exit_code": 1,
                    "impacted_failures": [],
                    "unimpacted_failures": [],
                    "contract_probes": {scenario.operator_contract_id: False},
                },
                real_runtime=True,
                runtime_config=RuntimeConfig(),
                runtime_workspace="C:/Users/osart/ATR_Project",
            )

        mocked_real.assert_not_called()
        self.assertEqual("FAIL", result.health["compile_status"])
        self.assertEqual("override", result.gate_context["runtime"]["mode"])

    def test_real_runtime_uses_cache_for_identical_inputs(self) -> None:
        scenario = self._scenario()
        runtime_result = RealRuntimeResult(
            compile_exit_code=0,
            impacted_failures=["org.example.FooTest.testBar"],
            unimpacted_failures=[],
            pass_rate=0.9,
            jacoco_delta=0.01,
            pit_delta=0.02,
            details={"repo_id": "42949039"},
        )
        with mock.patch("atsync.run_pipeline.run_real_measurements", return_value=runtime_result) as mocked_real:
            run_single_scenario(
                scenario=scenario,
                approach=SyncApproach.REGENERATIVE,
                real_runtime=True,
                runtime_config=RuntimeConfig(),
                runtime_workspace="C:/Users/osart/ATR_Project",
            )
            run_single_scenario(
                scenario=scenario,
                approach=SyncApproach.HEALING,
                real_runtime=True,
                runtime_config=RuntimeConfig(),
                runtime_workspace="C:/Users/osart/ATR_Project",
            )
        self.assertEqual(1, mocked_real.call_count)


if __name__ == "__main__":
    unittest.main()
