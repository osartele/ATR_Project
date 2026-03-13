from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class EvolutionFamily(str, Enum):
    API_TYPE = "API_TYPE"
    COLLAB_PROTOCOL = "COLLAB_PROTOCOL"
    EXCEPTION_CONTRACT = "EXCEPTION_CONTRACT"


class ValidityStatus(str, Enum):
    PENDING = "PENDING"
    VALID = "VALID"
    INVALID_SOURCE_EVOLUTION = "INVALID_SOURCE_EVOLUTION"
    INVALID_OPERATOR_CONTRACT = "INVALID_OPERATOR_CONTRACT"


class SyncApproach(str, Enum):
    REGENERATIVE = "regenerative"
    HEALING = "healing"


@dataclass(frozen=True)
class LabelPair:
    pair_id: str
    repository_id: int
    repository_url: str
    focal_class: str
    focal_file: str
    focal_method: str
    focal_signature: str
    test_class: str
    test_file: str
    test_case: str
    test_signature: str
    test_invocations: list[str]
    focal_methods: list[str]
    focal_modifiers: str
    focal_method_body: str


@dataclass(frozen=True)
class MappingRecord:
    pair_id: str
    test_id: str
    predicted_focal_signature: str
    expected_focal_signature: str
    evidence: list[str]
    confidence: float
    is_correct: bool


@dataclass(frozen=True)
class GateResult:
    passed: bool
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GateResults:
    gate_a: GateResult
    gate_b: GateResult
    gate_c: GateResult

    @property
    def overall_valid(self) -> bool:
        return self.gate_a.passed and self.gate_b.passed and self.gate_c.passed

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate_a": {"passed": self.gate_a.passed, "details": self.gate_a.details},
            "gate_b": {"passed": self.gate_b.passed, "details": self.gate_b.details},
            "gate_c": {"passed": self.gate_c.passed, "details": self.gate_c.details},
            "overall_valid": self.overall_valid,
        }


@dataclass(frozen=True)
class ScenarioSpec:
    scenario_id: str
    pair_id: str
    focal_signature: str
    test_signature: str
    focal_file: str
    test_file: str
    evolution_family: EvolutionFamily
    operator_id: str
    operator_contract_id: str
    changed_files: list[str]
    impacted_tests: list[str]
    validity_status: ValidityStatus = ValidityStatus.PENDING
    invalid_reason: str = ""
    gate_results: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "pair_id": self.pair_id,
            "focal_signature": self.focal_signature,
            "test_signature": self.test_signature,
            "focal_file": self.focal_file,
            "test_file": self.test_file,
            "evolution_family": self.evolution_family.value,
            "operator_id": self.operator_id,
            "operator_contract_id": self.operator_contract_id,
            "changed_files": self.changed_files,
            "impacted_tests": self.impacted_tests,
            "validity_status": self.validity_status.value,
            "invalid_reason": self.invalid_reason,
            "gate_results": self.gate_results,
        }


@dataclass(frozen=True)
class RunResult:
    run_id: str
    scenario_id: str
    pair_id: str
    approach: SyncApproach
    evolution_family: EvolutionFamily
    attempts_used: int
    wall_clock_seconds: float
    health: dict[str, Any]
    coverage: dict[str, Any]
    mutation: dict[str, Any]
    quarantined_tests: list[str]
    gate_context: dict[str, Any]
    validity_status: ValidityStatus
    invalid_reason: str
    validity_eligible_for_scoring: bool
    agent_context: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "scenario_id": self.scenario_id,
            "pair_id": self.pair_id,
            "approach": self.approach.value,
            "evolution_family": self.evolution_family.value,
            "attempts_used": self.attempts_used,
            "wall_clock_seconds": self.wall_clock_seconds,
            "health": self.health,
            "coverage": self.coverage,
            "mutation": self.mutation,
            "quarantined_tests": self.quarantined_tests,
            "gate_context": self.gate_context,
            "validity_status": self.validity_status.value,
            "invalid_reason": self.invalid_reason,
            "validity_eligible_for_scoring": self.validity_eligible_for_scoring,
            "agent_context": self.agent_context,
        }
