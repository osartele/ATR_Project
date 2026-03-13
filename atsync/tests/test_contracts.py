from __future__ import annotations

import unittest

from atsync.contracts import build_contract_probe_spec, default_contract_probe_results


class ContractProbeTests(unittest.TestCase):
    def test_build_probe_spec_for_known_operator(self) -> None:
        spec = build_contract_probe_spec("TYPE_WIDEN_WRAP", "SCN-test")
        self.assertEqual("TYPE_WIDEN_WRAP", spec["operator_id"])
        self.assertEqual("SCN-test", spec["scenario_id"])
        self.assertGreaterEqual(len(spec["probes"]), 1)

    def test_default_probe_results_respect_passed_flag(self) -> None:
        passed = default_contract_probe_results("TYPE_WIDEN_WRAP", "SCN-test", True)
        failed = default_contract_probe_results("TYPE_WIDEN_WRAP", "SCN-test", False)

        self.assertTrue(all(passed.values()))
        self.assertTrue(all(not value for value in failed.values()))


if __name__ == "__main__":
    unittest.main()
