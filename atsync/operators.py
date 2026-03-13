from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Callable

from .constants import (
    ALLOWED_OPERATORS_BY_FAMILY,
    HARD_BANNED_OPERATOR_IDS,
    HARD_BANNED_OPERATOR_TAGS,
)
from .models import EvolutionFamily, LabelPair


@dataclass(frozen=True)
class OperatorDefinition:
    operator_id: str
    family: EvolutionFamily
    contract_id: str
    description: str
    tags: tuple[str, ...]
    is_applicable: Callable[[LabelPair], bool]


def _has_parameters(pair: LabelPair) -> bool:
    signature = pair.focal_signature
    start = signature.find("(")
    end = signature.rfind(")")
    if start < 0 or end < 0 or end <= start + 1:
        return False
    params = signature[start + 1 : end].strip()
    return bool(params)


def _has_multiple_invocations(pair: LabelPair) -> bool:
    return len(pair.test_invocations) >= 2


def _is_static(pair: LabelPair) -> bool:
    return " static" in f" {pair.focal_modifiers.lower()} "


def _has_throw_path(pair: LabelPair) -> bool:
    body = pair.focal_method_body.lower()
    return "throw " in body or "exception" in body


def _always(_: LabelPair) -> bool:
    return True


_OPERATOR_DEFINITIONS: tuple[OperatorDefinition, ...] = (
    OperatorDefinition(
        operator_id="SIGNATURE_ARITY_SHIFT",
        family=EvolutionFamily.API_TYPE,
        contract_id="contract.signature_arity_shift.v1",
        description="Introduce a new required-argument shape with compatibility migration path.",
        tags=("api_shift", "arity", "signature"),
        is_applicable=lambda pair: not _is_static(pair),
    ),
    OperatorDefinition(
        operator_id="TYPE_WIDEN_WRAP",
        family=EvolutionFamily.API_TYPE,
        contract_id="contract.type_widen_wrap.v1",
        description="Migrate parameter or return flow to widened or wrapped representation.",
        tags=("api_shift", "type_widen", "wrapper"),
        is_applicable=_has_parameters,
    ),
    OperatorDefinition(
        operator_id="API_COMPAT_BRIDGE_DEPRECATION",
        family=EvolutionFamily.API_TYPE,
        contract_id="contract.api_compat_bridge_deprecation.v1",
        description="Keep compatibility bridge and deprecation metadata while shifting canonical API.",
        tags=("api_shift", "compat_bridge"),
        is_applicable=_always,
    ),
    OperatorDefinition(
        operator_id="COLLAB_SEQUENCE_REORDER",
        family=EvolutionFamily.COLLAB_PROTOCOL,
        contract_id="contract.collab_sequence_reorder.v1",
        description="Reorder collaborator call sequence while preserving high-level contract.",
        tags=("collaboration", "ordering"),
        is_applicable=_has_multiple_invocations,
    ),
    OperatorDefinition(
        operator_id="COLLAB_MANDATORY_CALL",
        family=EvolutionFamily.COLLAB_PROTOCOL,
        contract_id="contract.collab_mandatory_call.v1",
        description="Inject an additional required collaborator interaction.",
        tags=("collaboration", "mandatory_call"),
        is_applicable=lambda pair: len(pair.test_invocations) >= 1,
    ),
    OperatorDefinition(
        operator_id="COLLAB_PAYLOAD_SHAPE_UPDATE",
        family=EvolutionFamily.COLLAB_PROTOCOL,
        contract_id="contract.collab_payload_shape_update.v1",
        description="Change collaborator payload shape and expectations.",
        tags=("collaboration", "payload"),
        is_applicable=_has_parameters,
    ),
    OperatorDefinition(
        operator_id="EXCEPTION_PATH_INJECTION",
        family=EvolutionFamily.EXCEPTION_CONTRACT,
        contract_id="contract.exception_path_injection.v1",
        description="Inject explicit new exception path under evolved preconditions.",
        tags=("exception", "contract_guard"),
        is_applicable=_always,
    ),
    OperatorDefinition(
        operator_id="EXCEPTION_TYPE_STANDARDIZATION",
        family=EvolutionFamily.EXCEPTION_CONTRACT,
        contract_id="contract.exception_type_standardization.v1",
        description="Normalize exception type for a known failure condition.",
        tags=("exception", "type_standardization"),
        is_applicable=_has_throw_path,
    ),
    OperatorDefinition(
        operator_id="ERROR_METADATA_ENRICHMENT",
        family=EvolutionFamily.EXCEPTION_CONTRACT,
        contract_id="contract.error_metadata_enrichment.v1",
        description="Add stable structured error metadata to raised exceptions.",
        tags=("exception", "metadata"),
        is_applicable=_always,
    ),
)


def get_operator_catalog() -> dict[str, OperatorDefinition]:
    catalog = {op.operator_id: op for op in _OPERATOR_DEFINITIONS}
    validate_operator_catalog(catalog)
    return catalog


def validate_operator_catalog(catalog: dict[str, OperatorDefinition]) -> None:
    for operator_id, definition in catalog.items():
        if operator_id in HARD_BANNED_OPERATOR_IDS:
            raise ValueError(f"banned operator is present in catalog: {operator_id}")
        if any(tag in HARD_BANNED_OPERATOR_TAGS for tag in definition.tags):
            raise ValueError(f"operator has banned tag: {operator_id}")

    for family, allowed_ids in ALLOWED_OPERATORS_BY_FAMILY.items():
        for operator_id in allowed_ids:
            if operator_id not in catalog:
                raise ValueError(f"missing required operator in catalog: {operator_id}")
            if catalog[operator_id].family != family:
                raise ValueError(
                    f"operator family mismatch for {operator_id}: expected {family.value}, got {catalog[operator_id].family.value}"
                )


def pick_operator_for_pair(
    pair: LabelPair,
    family: EvolutionFamily,
    catalog: dict[str, OperatorDefinition],
) -> tuple[OperatorDefinition, list[str]]:
    allowed_ids = list(ALLOWED_OPERATORS_BY_FAMILY[family])
    if not allowed_ids:
        raise ValueError(f"no operators configured for family {family.value}")

    digest = hashlib.sha256(pair.pair_id.encode("utf-8")).hexdigest()
    start_index = int(digest[:8], 16) % len(allowed_ids)

    fallback_chain: list[str] = []
    for offset in range(len(allowed_ids)):
        operator_id = allowed_ids[(start_index + offset) % len(allowed_ids)]
        fallback_chain.append(operator_id)
        definition = catalog[operator_id]
        if definition.is_applicable(pair):
            return definition, fallback_chain

    first = catalog[allowed_ids[0]]
    return first, fallback_chain
