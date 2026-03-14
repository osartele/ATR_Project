from __future__ import annotations

import unittest

from atsync.gates import GateContext, evaluate_validity
from atsync.models import ValidityStatus


class ValidityGateTests(unittest.TestCase):
    def test_valid_when_all_gates_pass(self) -> None:
        ctx = GateContext(
            compile_exit_code=0,
            impacted_failures=["A.testOne"],
            unimpacted_failures=[],
            contract_probes={"contract.sig.v1": True},
        )
        decision = evaluate_validity(ctx)
        self.assertEqual(ValidityStatus.VALID, decision.status)
        self.assertTrue(decision.gate_results.gate_a.passed)
        self.assertTrue(decision.gate_results.gate_b.passed)
        self.assertTrue(decision.gate_results.gate_c.passed)

    def test_invalid_source_evolution_when_gate_a_fails(self) -> None:
        ctx = GateContext(
            compile_exit_code=1,
            impacted_failures=[],
            unimpacted_failures=[],
            contract_probes={"contract.sig.v1": True},
        )
        decision = evaluate_validity(ctx)
        self.assertEqual(ValidityStatus.INVALID_SOURCE_EVOLUTION, decision.status)

    def test_invalid_source_evolution_when_gate_b_fails(self) -> None:
        ctx = GateContext(
            compile_exit_code=0,
            impacted_failures=["A.testOne"],
            unimpacted_failures=["B.testTwo"],
            contract_probes={"contract.sig.v1": True},
        )
        decision = evaluate_validity(ctx)
        self.assertEqual(ValidityStatus.INVALID_SOURCE_EVOLUTION, decision.status)

    def test_invalid_contract_when_gate_c_fails(self) -> None:
        ctx = GateContext(
            compile_exit_code=0,
            impacted_failures=["A.testOne"],
            unimpacted_failures=[],
            contract_probes={"contract.sig.v1": False},
        )
        decision = evaluate_validity(ctx)
        self.assertEqual(ValidityStatus.INVALID_OPERATOR_CONTRACT, decision.status)

    def test_valid_when_non_breaking_policy_allows_zero_impacted_failures(self) -> None:
        ctx = GateContext(
            compile_exit_code=0,
            impacted_failures=[],
            unimpacted_failures=[],
            contract_probes={"contract.sig.v1": True},
            gate_a_policy="NON_BREAKING_EXPECTED",
            gate_a_requires_impacted_failure=False,
        )
        decision = evaluate_validity(ctx)
        self.assertEqual(ValidityStatus.VALID, decision.status)
        self.assertTrue(decision.gate_results.gate_a.passed)


if __name__ == "__main__":
    unittest.main()
