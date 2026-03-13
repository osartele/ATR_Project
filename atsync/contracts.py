from __future__ import annotations

from typing import Any


_OPERATOR_PROBE_SPECS: dict[str, tuple[str, ...]] = {
    "SIGNATURE_ARITY_SHIFT": (
        "legacy_entrypoint_deprecated",
        "new_arity_entrypoint_executes",
        "main_callsites_use_new_signature",
    ),
    "TYPE_WIDEN_WRAP": (
        "new_type_contract_roundtrip",
        "legacy_type_bridge_behavior",
        "serialization_shape_compatible",
    ),
    "API_COMPAT_BRIDGE_DEPRECATION": (
        "compat_bridge_present",
        "canonical_api_path_used",
        "deprecation_metadata_emitted",
    ),
    "COLLAB_SEQUENCE_REORDER": (
        "new_collaboration_sequence_observed",
        "sequence_guard_assertions_updated",
    ),
    "COLLAB_MANDATORY_CALL": (
        "mandatory_call_occurs",
        "missing_call_raises_contract_error",
    ),
    "COLLAB_PAYLOAD_SHAPE_UPDATE": (
        "payload_schema_updated",
        "consumer_assertions_match_new_shape",
    ),
    "EXCEPTION_PATH_INJECTION": (
        "new_exception_path_triggered_on_invalid_input",
        "valid_path_behavior_unchanged",
    ),
    "EXCEPTION_TYPE_STANDARDIZATION": (
        "exception_type_matches_standard",
        "error_contract_mapping_preserved",
    ),
    "ERROR_METADATA_ENRICHMENT": (
        "error_metadata_fields_present",
        "metadata_values_stable",
    ),
}


def build_contract_probe_spec(operator_id: str, scenario_id: str) -> dict[str, Any]:
    probes = _OPERATOR_PROBE_SPECS.get(operator_id)
    if not probes:
        probes = ("generic_contract_probe",)

    return {
        "operator_id": operator_id,
        "scenario_id": scenario_id,
        "probes": [f"{operator_id}.{probe}" for probe in probes],
    }


def default_contract_probe_results(operator_id: str, scenario_id: str, passed: bool) -> dict[str, bool]:
    spec = build_contract_probe_spec(operator_id, scenario_id)
    return {probe_name: passed for probe_name in spec["probes"]}
