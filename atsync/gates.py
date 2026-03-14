from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import GateResult, GateResults, ValidityStatus

NON_BREAKING_EXPECTED_OPERATOR_IDS: set[str] = {
    "ERROR_METADATA_ENRICHMENT",
}


def gate_a_policy_for_operator(operator_id: str) -> str:
    if operator_id in NON_BREAKING_EXPECTED_OPERATOR_IDS:
        return "NON_BREAKING_EXPECTED"
    return "BREAKING_EXPECTED"


def gate_a_requires_impacted_failure(operator_id: str) -> bool:
    return operator_id not in NON_BREAKING_EXPECTED_OPERATOR_IDS


@dataclass(frozen=True)
class GateContext:
    compile_exit_code: int
    impacted_failures: list[str]
    unimpacted_failures: list[str]
    contract_probes: dict[str, bool]
    gate_a_policy: str = "BREAKING_EXPECTED"
    gate_a_requires_impacted_failure: bool = True


@dataclass(frozen=True)
class ValidityDecision:
    status: ValidityStatus
    reason: str
    gate_results: GateResults


def parse_surefire_failures(report_dir: str | Path) -> list[str]:
    root = Path(report_dir)
    if not root.exists():
        return []

    failures: list[str] = []
    for xml_file in sorted(root.glob("TEST-*.xml")):
        try:
            tree = ET.parse(xml_file)
        except ET.ParseError:
            continue
        test_suite = tree.getroot()
        for case in test_suite.findall("testcase"):
            failed = case.find("failure") is not None or case.find("error") is not None
            if not failed:
                continue
            classname = case.attrib.get("classname", "")
            name = case.attrib.get("name", "")
            failures.append(f"{classname}.{name}")
    return failures


def evaluate_gate_a(context: GateContext) -> GateResult:
    compile_ok = context.compile_exit_code == 0
    impacted_detected = len(context.impacted_failures) > 0
    requires_impacted = bool(context.gate_a_requires_impacted_failure)
    return GateResult(
        passed=compile_ok and (impacted_detected or not requires_impacted),
        details={
            "compile_ok": compile_ok,
            "impacted_failure_count": len(context.impacted_failures),
            "impacted_failures": context.impacted_failures,
            "gate_a_policy": context.gate_a_policy,
            "requires_impacted_failure": requires_impacted,
        },
    )


def evaluate_gate_b(context: GateContext) -> GateResult:
    unimpacted_pass = len(context.unimpacted_failures) == 0
    return GateResult(
        passed=unimpacted_pass,
        details={
            "unimpacted_failure_count": len(context.unimpacted_failures),
            "unimpacted_failures": context.unimpacted_failures,
        },
    )


def evaluate_gate_c(context: GateContext) -> GateResult:
    if not context.contract_probes:
        return GateResult(
            passed=False,
            details={"message": "no contract probes provided", "contract_probes": {}},
        )

    all_passed = all(bool(value) for value in context.contract_probes.values())
    return GateResult(
        passed=all_passed,
        details={
            "contract_probes": context.contract_probes,
            "failed_contracts": [k for k, v in context.contract_probes.items() if not v],
        },
    )


def evaluate_validity(context: GateContext) -> ValidityDecision:
    gate_a = evaluate_gate_a(context)
    gate_b = evaluate_gate_b(context)
    gate_c = evaluate_gate_c(context)
    gate_results = GateResults(gate_a=gate_a, gate_b=gate_b, gate_c=gate_c)

    if not gate_a.passed or not gate_b.passed:
        return ValidityDecision(
            status=ValidityStatus.INVALID_SOURCE_EVOLUTION,
            reason="Gate A/B failed: source evolution invalid for scoring.",
            gate_results=gate_results,
        )
    if not gate_c.passed:
        return ValidityDecision(
            status=ValidityStatus.INVALID_OPERATOR_CONTRACT,
            reason="Gate C failed: operator contract probe failure.",
            gate_results=gate_results,
        )

    return ValidityDecision(
        status=ValidityStatus.VALID,
        reason="",
        gate_results=gate_results,
    )
