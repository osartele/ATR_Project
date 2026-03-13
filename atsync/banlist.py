from __future__ import annotations

from .constants import HARD_BANNED_OPERATOR_IDS, HARD_BANNED_SNIPPETS


def is_banned_operator(operator_id: str) -> bool:
    return operator_id in HARD_BANNED_OPERATOR_IDS


def ensure_not_banned_operator(operator_id: str) -> None:
    if is_banned_operator(operator_id):
        raise ValueError(f"operator is hard-banned: {operator_id}")


def contains_direct_predicate_flip(diff_text: str) -> bool:
    """
    Conservative guard that flags simple comparator-flip edits in patch-like text.
    This intentionally errs on the side of caution for validity safety.
    """
    normalized = diff_text.replace(" ", "")
    disallowed_pairs = (
        (">=", ">"),
        ("<=", "<"),
        (">", ">="),
        ("<", "<="),
        ("==", "!="),
        ("!=", "=="),
    )

    # Quick sentinel check first.
    if not any(token in normalized for token in HARD_BANNED_SNIPPETS):
        return False

    lines = normalized.splitlines()
    removed = [line[1:] for line in lines if line.startswith("-")]
    added = [line[1:] for line in lines if line.startswith("+")]

    for old_line in removed:
        for new_line in added:
            for left, right in disallowed_pairs:
                if left in old_line and right in new_line:
                    return True
    return False
