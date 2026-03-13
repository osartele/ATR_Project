from __future__ import annotations

from .models import EvolutionFamily

DEFAULT_SEED = 20260313

FAMILY_ROTATION: tuple[EvolutionFamily, ...] = (
    EvolutionFamily.API_TYPE,
    EvolutionFamily.COLLAB_PROTOCOL,
    EvolutionFamily.EXCEPTION_CONTRACT,
)

HARD_BANNED_OPERATOR_IDS: set[str] = {
    "BEHAVIOR_BOUNDARY_SHIFT",
}

HARD_BANNED_OPERATOR_TAGS: set[str] = {
    "predicate_flip",
    "boundary_shift",
}

HARD_BANNED_SNIPPETS: tuple[str, ...] = (
    ">=",
    "<=",
    "==",
    "!=",
    ">",
    "<",
)

ALLOWED_OPERATORS_BY_FAMILY: dict[EvolutionFamily, tuple[str, ...]] = {
    EvolutionFamily.API_TYPE: (
        "SIGNATURE_ARITY_SHIFT",
        "TYPE_WIDEN_WRAP",
        "API_COMPAT_BRIDGE_DEPRECATION",
    ),
    EvolutionFamily.COLLAB_PROTOCOL: (
        "COLLAB_SEQUENCE_REORDER",
        "COLLAB_MANDATORY_CALL",
        "COLLAB_PAYLOAD_SHAPE_UPDATE",
    ),
    EvolutionFamily.EXCEPTION_CONTRACT: (
        "EXCEPTION_PATH_INJECTION",
        "EXCEPTION_TYPE_STANDARDIZATION",
        "ERROR_METADATA_ENRICHMENT",
    ),
}
