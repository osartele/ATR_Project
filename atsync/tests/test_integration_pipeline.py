from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from atsync.models import SyncApproach
from atsync.reporting import build_evaluation_report
from atsync.run_pipeline import run_single_scenario, write_run_result
from atsync.scenarios import generate_scenarios


class IntegrationPipelineTests(unittest.TestCase):
    def test_full_flow_one_scenario_per_family(self) -> None:
        scenarios = generate_scenarios("C:/Users/osart/ATR_Project/Classes2Test")

        api_scenario = next(s for s in scenarios if s.evolution_family.value == "API_TYPE")
        collab_scenario = next(s for s in scenarios if s.evolution_family.value == "COLLAB_PROTOCOL")
        exc_scenario = next(s for s in scenarios if s.evolution_family.value == "EXCEPTION_CONTRACT")

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)

            run_valid = run_single_scenario(
                scenario=api_scenario,
                approach=SyncApproach.REGENERATIVE,
                gate_context_overrides={
                    "compile_exit_code": 0,
                    "impacted_failures": [api_scenario.test_signature],
                    "unimpacted_failures": [],
                    "contract_probes": {api_scenario.operator_contract_id: True},
                },
                metrics_overrides={"pass_rate": 1.0, "jacoco_delta": 0.12, "pit_delta": 0.08},
            )
            write_run_result(run_dir / "run_api_valid.json", run_valid)

            run_invalid_source = run_single_scenario(
                scenario=collab_scenario,
                approach=SyncApproach.HEALING,
                gate_context_overrides={
                    "compile_exit_code": 0,
                    "impacted_failures": [collab_scenario.test_signature],
                    "unimpacted_failures": ["SomeOtherClass.someTest"],
                    "contract_probes": {collab_scenario.operator_contract_id: True},
                },
                metrics_overrides={"pass_rate": 0.0, "jacoco_delta": -0.2, "pit_delta": -0.1},
            )
            write_run_result(run_dir / "run_collab_invalid_source.json", run_invalid_source)

            run_invalid_contract = run_single_scenario(
                scenario=exc_scenario,
                approach=SyncApproach.HEALING,
                gate_context_overrides={
                    "compile_exit_code": 0,
                    "impacted_failures": [exc_scenario.test_signature],
                    "unimpacted_failures": [],
                    "contract_probes": {exc_scenario.operator_contract_id: False},
                },
                metrics_overrides={"pass_rate": 0.0, "jacoco_delta": -0.1, "pit_delta": -0.05},
            )
            write_run_result(run_dir / "run_exc_invalid_contract.json", run_invalid_contract)

            report = build_evaluation_report(run_dir)
            report_json = json.dumps(report)

            self.assertIn("comparative_results_valid_only", report)
            self.assertIn("excluded_invalid_scenarios", report)
            self.assertIn("integrity_tables", report)

            self.assertEqual(1, report["comparative_results_valid_only"]["total_valid_runs"])
            self.assertEqual(2, report["excluded_invalid_scenarios"]["count"])
            self.assertIn("INVALID_SOURCE_EVOLUTION", report_json)
            self.assertIn("INVALID_OPERATOR_CONTRACT", report_json)


if __name__ == "__main__":
    unittest.main()
