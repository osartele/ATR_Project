from __future__ import annotations

import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from .java_ast import (
    JavaAstError,
    build_overload_delegation_graph,
    extract_class_methods,
    extract_method_invocations,
    signature_to_key,
    test_signature_to_arity,
    test_signature_to_method_name,
)
from .labels import load_label_pairs
from .models import LabelPair, MappingRecord

STOP_WORDS = {
    "test",
    "should",
    "when",
    "then",
    "given",
    "returns",
    "return",
    "works",
    "work",
    "with",
    "without",
    "for",
    "and",
    "or",
    "uses",
    "use",
}


@dataclass(frozen=True)
class _Candidate:
    key: str
    method_name: str
    arity: int
    parameter_types: tuple[str, ...]
    static_method: bool
    modifiers: tuple[str, ...]
    signature: str
    score: float
    confidence: float
    evidence: dict[str, Any]


def _camel_tokens(value: str) -> list[str]:
    separated = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value or "")
    tokens = re.findall(r"[A-Za-z0-9]+", separated.lower())
    return [token for token in tokens if token not in STOP_WORDS]


def _normalized_identifier(value: str) -> str:
    return "".join(re.findall(r"[A-Za-z0-9]+", value or "")).lower()


def _test_name_variants(value: str) -> list[str]:
    raw = (value or "").strip()
    if not raw:
        return []

    variants: list[str] = []
    seen: set[str] = set()

    def add(candidate: str) -> None:
        normalized = candidate.strip().strip("_-")
        if not normalized:
            return
        key = normalized.lower()
        if key in seen:
            return
        seen.add(key)
        variants.append(normalized)

    add(raw)
    lowered = raw.lower()
    if lowered.startswith("test") and len(raw) > 4:
        add(raw[4:])
    if lowered.endswith("test") and len(raw) > 4:
        add(raw[:-4])
    if lowered.startswith("test") and lowered.endswith("test") and len(raw) > 8:
        add(raw[4:-4])
    return variants


def _jaccard(left: list[str], right: list[str]) -> float:
    left_set = set(left)
    right_set = set(right)
    if not left_set or not right_set:
        return 0.0
    return len(left_set & right_set) / float(len(left_set | right_set))


def _rank(candidates: list[_Candidate]) -> list[_Candidate]:
    return sorted(candidates, key=lambda candidate: (-candidate.score, candidate.key, candidate.signature))


def _collapse_candidates_by_key(candidates: list[_Candidate]) -> list[_Candidate]:
    grouped: dict[str, list[_Candidate]] = {}
    for candidate in candidates:
        grouped.setdefault(candidate.key, []).append(candidate)

    collapsed: list[_Candidate] = []
    for key, group in grouped.items():
        # Keep the highest-scoring signature for this key and preserve all same-key signatures in evidence.
        representative = sorted(group, key=lambda candidate: (-candidate.score, candidate.signature, candidate.method_name))[0]
        signatures = sorted({candidate.signature for candidate in group})
        evidence = dict(representative.evidence)
        if len(signatures) > 1:
            evidence["candidate_signatures"] = signatures
        collapsed.append(replace(representative, evidence=evidence))

    return _rank(collapsed)


def _mean(values: list[float]) -> float:
    if not values:
        return 0.0
    return round(sum(values) / float(len(values)), 6)


def _normalize_type_name(value: str) -> str:
    normalized = (value or "").strip()
    if not normalized:
        return "unknown"
    normalized = normalized.replace("...", "[]")
    normalized = re.sub(r"<[^>]*>", "", normalized)
    if "." in normalized:
        normalized = normalized.rsplit(".", 1)[-1]
    return normalized.lower()


def _types_equal(left: str, right: str) -> bool:
    return _normalize_type_name(left) == _normalize_type_name(right)


def _signature_fingerprint(signature: str) -> tuple[str, tuple[str, ...]]:
    lparen = signature.find("(")
    rparen = signature.rfind(")")
    if lparen < 0 or rparen < 0 or rparen <= lparen:
        return "", tuple()

    prefix = signature[:lparen]
    dot = prefix.rfind(".")
    if dot < 0:
        return "", tuple()

    method_name = prefix[dot + 1 :]
    params_raw = signature[lparen + 1 : rparen].strip()
    if not params_raw:
        return method_name, tuple()

    params = []
    depth_angle = 0
    current = []
    for char in params_raw:
        if char == "<":
            depth_angle += 1
            current.append(char)
            continue
        if char == ">":
            depth_angle = max(0, depth_angle - 1)
            current.append(char)
            continue
        if char == "," and depth_angle == 0:
            token = "".join(current).strip()
            if token:
                params.append(_normalize_type_name(token))
            current = []
            continue
        current.append(char)
    tail = "".join(current).strip()
    if tail:
        params.append(_normalize_type_name(tail))

    return method_name, tuple(params)


def _candidate_matches_resolved_signature(candidate_signature: str, resolved_signature: str) -> bool:
    candidate_method, candidate_params = _signature_fingerprint(candidate_signature)
    resolved_method, resolved_params = _signature_fingerprint(resolved_signature)
    if not candidate_method or not resolved_method:
        return False
    return candidate_method == resolved_method and candidate_params == resolved_params


def _type_match_score(observed: str, expected: str) -> float:
    observed_normalized = _normalize_type_name(observed)
    expected_normalized = _normalize_type_name(expected)

    if observed_normalized == expected_normalized:
        return 1.0
    if observed_normalized == "unknown":
        return 0.45
    if expected_normalized in {"object", "t", "k", "v", "e"}:
        return 0.55

    numeric = {"byte", "short", "int", "long", "float", "double", "integer"}
    if observed_normalized in numeric and expected_normalized in numeric:
        return 0.65
    if observed_normalized == "null":
        return 0.5

    if observed_normalized.endswith("[]") and expected_normalized.endswith("[]"):
        left_component = observed_normalized[:-2]
        right_component = expected_normalized[:-2]
        if left_component == right_component:
            return 0.9

    return 0.0


def _ordered_type_subset_score(observed_types: tuple[str, ...], expected_types: tuple[str, ...]) -> float:
    if not expected_types:
        return 1.0
    if not observed_types:
        return 0.0

    observed_index = 0
    score = 0.0
    for expected in expected_types:
        best = 0.0
        best_index = -1
        for candidate_index in range(observed_index, len(observed_types)):
            candidate_score = _type_match_score(observed_types[candidate_index], expected)
            if candidate_score > best:
                best = candidate_score
                best_index = candidate_index
        if best_index < 0:
            return score / float(len(expected_types))
        score += best
        observed_index = best_index + 1

    return score / float(len(expected_types))


def _argument_shape_score(observed_types: tuple[str, ...], expected_types: tuple[str, ...], exact_arity: bool) -> float:
    if exact_arity:
        if not expected_types and not observed_types:
            return 1.0
        if len(observed_types) != len(expected_types):
            return 0.0
        if not expected_types:
            return 1.0
        return sum(_type_match_score(observed, expected) for observed, expected in zip(observed_types, expected_types)) / float(
            len(expected_types)
        )

    if len(expected_types) >= len(observed_types):
        return 0.0
    return _ordered_type_subset_score(observed_types, expected_types)


def _receiver_weight(receiver_hint: str, qualifier: str, focal_class: str, test_class: str) -> float:
    if _types_equal(receiver_hint, focal_class) or _types_equal(qualifier, focal_class):
        return 1.0

    normalized_hint = _normalize_type_name(receiver_hint)
    normalized_test_class = _normalize_type_name(test_class)
    normalized_qualifier = (qualifier or "").strip()
    if normalized_qualifier in {"", "this"} and normalized_hint == normalized_test_class:
        return 0.0
    if normalized_hint == "unknown":
        return 0.2
    return 0.0


def _visibility_rank(modifiers: tuple[str, ...]) -> int:
    normalized = {modifier.lower() for modifier in modifiers}
    if "public" in normalized:
        return 0
    if "protected" in normalized:
        return 1
    if "private" in normalized:
        return 3
    return 2


def _canonicalize_selected_candidate(
    selected: _Candidate,
    method_index: list[_Candidate],
    delegation_graph: dict[str, set[str]],
) -> tuple[_Candidate, dict[str, Any]]:
    if not delegation_graph:
        return selected, {"canonicalized": False, "reason": "no_delegation_graph"}

    reverse_graph: dict[str, set[str]] = {}
    for source, targets in delegation_graph.items():
        for target in targets:
            reverse_graph.setdefault(target, set()).add(source)

    by_signature: dict[str, _Candidate] = {candidate.signature: candidate for candidate in method_index}
    if selected.signature not in by_signature:
        return selected, {"canonicalized": False, "reason": "selected_signature_missing"}

    family = selected.method_name
    frontier = [selected.signature]
    visited: set[str] = {selected.signature}
    while frontier:
        current = frontier.pop(0)
        for parent in sorted(reverse_graph.get(current, set())):
            if parent in visited:
                continue
            parent_candidate = by_signature.get(parent)
            if parent_candidate is None or parent_candidate.method_name != family:
                continue
            visited.add(parent)
            frontier.append(parent)

    family_candidates = [by_signature[signature] for signature in visited if signature in by_signature]
    if len(family_candidates) <= 1:
        return selected, {"canonicalized": False, "reason": "no_wrapper_ancestors"}

    same_static = [candidate for candidate in family_candidates if candidate.static_method == selected.static_method]
    if same_static:
        family_candidates = same_static

    min_arity = min(candidate.arity for candidate in family_candidates)
    narrowed = [candidate for candidate in family_candidates if candidate.arity == min_arity]
    canonical = sorted(
        narrowed,
        key=lambda candidate: (
            _visibility_rank(candidate.modifiers),
            candidate.signature,
        ),
    )[0]

    return canonical, {
        "canonicalized": canonical.signature != selected.signature,
        "original_signature": selected.signature,
        "canonical_signature": canonical.signature,
        "ancestor_signatures": sorted(visited),
    }


def _resolve_repo_root(pair: LabelPair, labels_dir: str, repo_base: str | None) -> Path:
    if repo_base:
        base = Path(repo_base).resolve()
        direct_candidate = base
        nested_candidate = base / str(pair.repository_id)

        if (direct_candidate / pair.focal_file).exists() and (direct_candidate / pair.test_file).exists():
            return direct_candidate
        if (nested_candidate / pair.focal_file).exists() and (nested_candidate / pair.test_file).exists():
            return nested_candidate

    labels_parent = Path(labels_dir).resolve().parent
    inferred = labels_parent / "repos" / str(pair.repository_id)
    if (inferred / pair.focal_file).exists() and (inferred / pair.test_file).exists():
        return inferred

    raise FileNotFoundError(
        f"Unable to resolve repository root for pair {pair.pair_id}. "
        f"Checked repo_base='{repo_base}' and inferred path '{inferred}'."
    )


def _build_method_index(focal_methods: dict[str, list[Any]]) -> list[_Candidate]:
    candidates: list[_Candidate] = []
    for key, refs in focal_methods.items():
        for ref in refs:
            candidates.append(
                _Candidate(
                    key=key,
                    method_name=ref.method_name,
                    arity=ref.arity,
                    parameter_types=tuple(ref.parameter_types),
                    static_method="static" in set(ref.modifiers),
                    modifiers=tuple(ref.modifiers),
                    signature=ref.signature,
                    score=0.0,
                    confidence=0.0,
                    evidence={},
                )
            )
    return candidates


def _score_ast_candidates(
    pair: LabelPair,
    method_index: list[_Candidate],
    invocations: list[Any],
) -> tuple[list[_Candidate], list[_Candidate], dict[str, float]]:
    scored: list[_Candidate] = []
    for candidate in method_index:
        total_score = 0.0
        matched_invocations: list[dict[str, Any]] = []
        for invocation in invocations:
            if invocation.method_name != candidate.method_name:
                continue

            resolved_signatures = tuple(getattr(invocation, "resolved_signatures", ()) or ())
            resolved_method_arity_keys = tuple(getattr(invocation, "resolved_method_arity_keys", ()) or ())
            resolution_confidence = float(getattr(invocation, "resolution_confidence", 0.0) or 0.0)

            resolution_signature_hit = any(
                _candidate_matches_resolved_signature(candidate.signature, resolved_signature)
                for resolved_signature in resolved_signatures
            )
            resolution_arity_hit = f"{candidate.method_name}/{candidate.arity}" in resolved_method_arity_keys

            if resolved_signatures and not (resolution_signature_hit or resolution_arity_hit):
                # A concrete symbol-resolution result disagrees with this candidate.
                continue

            receiver_weight = _receiver_weight(
                receiver_hint=getattr(invocation, "receiver_type_hint", "Unknown"),
                qualifier=getattr(invocation, "qualifier", ""),
                focal_class=pair.focal_class,
                test_class=pair.test_class,
            )
            if resolution_signature_hit:
                receiver_weight = max(receiver_weight, 1.0)
            elif resolution_arity_hit:
                receiver_weight = max(receiver_weight, 0.85)
            if receiver_weight <= 0.0:
                continue

            exact_arity = invocation.arity == candidate.arity
            if exact_arity:
                arity_weight = 1.0
            elif candidate.arity < invocation.arity:
                arity_weight = 0.35
            else:
                continue

            observed_types = tuple(getattr(invocation, "argument_type_hints", ()) or ())
            shape_score = _argument_shape_score(
                observed_types=observed_types,
                expected_types=candidate.parameter_types,
                exact_arity=exact_arity,
            )
            if shape_score <= 0.0:
                continue

            depth = int(getattr(invocation, "call_depth", 0) or 0)
            depth_weight = 1.0 / (1.0 + (0.35 * float(depth)))
            path_confidence = float(getattr(invocation, "path_confidence", 1.0) or 1.0)
            resolution_weight = 1.0
            if resolution_signature_hit:
                resolution_weight += 0.85 * max(0.0, min(1.0, resolution_confidence))
            elif resolution_arity_hit:
                resolution_weight += 0.35 * max(0.0, min(1.0, resolution_confidence))

            contribution = (
                receiver_weight
                * arity_weight
                * (0.5 + 0.5 * shape_score)
                * depth_weight
                * path_confidence
                * resolution_weight
            )
            total_score += contribution

            matched_invocations.append(
                {
                    "source_method": getattr(invocation, "source_method", ""),
                    "method": f"{invocation.method_name}/{invocation.arity}",
                    "qualifier": getattr(invocation, "qualifier", ""),
                    "receiver_type_hint": getattr(invocation, "receiver_type_hint", "Unknown"),
                    "argument_type_hints": list(observed_types),
                    "call_depth": depth,
                    "receiver_weight": round(receiver_weight, 4),
                    "arity_weight": round(arity_weight, 4),
                    "shape_score": round(shape_score, 4),
                    "depth_weight": round(depth_weight, 4),
                    "path_confidence": round(path_confidence, 4),
                    "resolution_confidence": round(resolution_confidence, 4),
                    "resolution_signature_hit": resolution_signature_hit,
                    "resolution_arity_hit": resolution_arity_hit,
                    "resolution_weight": round(resolution_weight, 4),
                    "contribution": round(contribution, 6),
                }
            )

        scored.append(
            replace(
                candidate,
                score=round(total_score, 6),
                evidence={
                    "source": "ast_receiver_and_argument_aware",
                    "method_arity": candidate.arity,
                    "parameter_types": list(candidate.parameter_types),
                    "matched_count": len(matched_invocations),
                    "matched_invocations": matched_invocations[:8],
                },
            )
        )

    signature_ranked = _rank(scored)
    key_ranked = _collapse_candidates_by_key(scored)
    key_scores = {candidate.key: round(candidate.score, 6) for candidate in key_ranked if candidate.score > 0}

    top_score = key_ranked[0].score if key_ranked else 0.0
    if top_score <= 0:
        return signature_ranked, key_ranked, key_scores

    normalized_signatures: list[_Candidate] = []
    for candidate in signature_ranked:
        normalized_signatures.append(replace(candidate, confidence=round(candidate.score / top_score, 6)))

    normalized_keys: list[_Candidate] = []
    for candidate in key_ranked:
        normalized_keys.append(replace(candidate, confidence=round(candidate.score / top_score, 6)))

    return normalized_signatures, normalized_keys, key_scores


def _score_naming_candidates(test_method_name: str, method_index: list[_Candidate]) -> list[_Candidate]:
    variants = _test_name_variants(test_method_name) or [test_method_name]
    scored: list[_Candidate] = []

    for method in method_index:
        method_tokens = _camel_tokens(method.method_name)
        best_variant = ""
        best_tokens: list[str] = []
        best_overlap = 0.0

        for variant in variants:
            variant_tokens = _camel_tokens(variant)
            overlap = _jaccard(variant_tokens, method_tokens)
            if overlap > best_overlap:
                best_overlap = overlap
                best_variant = variant
                best_tokens = variant_tokens

        normalized_method_name = _normalized_identifier(method.method_name)
        normalized_test_names = [_normalized_identifier(variant) for variant in variants]
        exact_name_match = normalized_method_name in normalized_test_names
        contains_name_match = any(
            normalized_method_name and normalized_method_name in normalized_test_name
            for normalized_test_name in normalized_test_names
        )

        score = best_overlap
        if exact_name_match:
            score += 1.5
        elif contains_name_match:
            score += 1.0

        scored.append(
            replace(
                method,
                score=round(score, 6),
                evidence={
                    "method_tokens": method_tokens,
                    "test_name_variant": best_variant or test_method_name,
                    "test_name_tokens": best_tokens,
                    "exact_name_match": exact_name_match,
                    "contains_name_match": contains_name_match,
                    "source": "naming_baseline",
                },
            )
        )

    ranked = _collapse_candidates_by_key(scored)
    top_score = ranked[0].score if ranked else 0.0
    if top_score <= 0:
        return ranked

    normalized: list[_Candidate] = []
    for candidate in ranked:
        normalized.append(replace(candidate, confidence=round(candidate.score / top_score, 6)))
    return normalized


def _find_rank(candidates: list[_Candidate], expected_key: str) -> int | None:
    for index, candidate in enumerate(candidates, start=1):
        if candidate.key == expected_key:
            return index
    return None


def _predict_focal_signature_from_ast(
    pair: LabelPair,
    labels_dir: str,
    repo_base: str | None,
) -> dict[str, Any]:
    expected_key = signature_to_key(pair.focal_signature)

    repo_root = _resolve_repo_root(pair, labels_dir, repo_base)
    focal_path = repo_root / Path(pair.focal_file)
    test_path = repo_root / Path(pair.test_file)

    test_method_name = test_signature_to_method_name(pair.test_signature)
    test_arity = test_signature_to_arity(pair.test_signature)

    focal_methods = extract_class_methods(
        focal_path,
        pair.focal_class,
        repo_root=repo_root,
        include_inherited=True,
    )
    delegation_graph = build_overload_delegation_graph(focal_path, pair.focal_class)
    method_index = _build_method_index(focal_methods)
    invocations = extract_method_invocations(
        test_path,
        pair.test_class,
        test_method_name,
        arity=test_arity,
        max_helper_depth=2,
        max_call_depth=3,
        max_call_nodes=512,
        repo_root=repo_root,
    )

    ast_signature_candidates, ast_key_candidates, key_scores = _score_ast_candidates(pair, method_index, invocations)
    naming_candidates = _score_naming_candidates(test_method_name, method_index)

    ast_rank = _find_rank(ast_key_candidates, expected_key)
    naming_rank = _find_rank(naming_candidates, expected_key)

    if not invocations:
        return {
            "predicted_signature": "UNRESOLVED",
            "predicted_key": "UNRESOLVED",
            "confidence": 0.0,
            "ast_rank": ast_rank,
            "naming_rank": naming_rank,
            "evidence": [
                "AST parsed successfully but no method invocations were found in the target test method.",
                f"test_method={pair.test_class}.{test_method_name}/{test_arity}",
                f"expected_key={expected_key}",
            ],
        }

    top_ast_score = ast_key_candidates[0].score if ast_key_candidates else 0.0
    if top_ast_score <= 0:
        return {
            "predicted_signature": "UNRESOLVED",
            "predicted_key": "UNRESOLVED",
            "confidence": 0.0,
            "ast_rank": ast_rank,
            "naming_rank": naming_rank,
            "evidence": [
                "AST parsed successfully but no invocation matched focal-class methods after receiver/type-aware scoring.",
                f"focal_class={pair.focal_class}",
                f"observed_invocations={[f'{i.method_name}/{i.arity}@d{i.call_depth}' for i in invocations]}",
                f"expected_key={expected_key}",
            ],
        }

    top_keys = [candidate for candidate in ast_key_candidates if candidate.score == top_ast_score]
    if len(top_keys) != 1:
        return {
            "predicted_signature": "UNRESOLVED",
            "predicted_key": "UNRESOLVED",
            "confidence": 0.0,
            "ast_rank": ast_rank,
            "naming_rank": naming_rank,
            "evidence": [
                "AST produced multiple equally likely focal keys; mapping kept unresolved.",
                f"candidate_keys={[candidate.key for candidate in top_keys]}",
                f"key_scores={key_scores}",
                f"expected_key={expected_key}",
            ],
        }

    selected_key = top_keys[0].key
    same_key_signatures = [candidate for candidate in ast_signature_candidates if candidate.key == selected_key]
    selected = _rank(same_key_signatures)[0]
    canonical_selected, canonicalization = _canonicalize_selected_candidate(selected, method_index, delegation_graph)
    final_ast_rank = 1 if canonical_selected.key == expected_key else ast_rank
    return {
        "predicted_signature": canonical_selected.signature,
        "predicted_key": canonical_selected.key,
        "confidence": canonical_selected.confidence,
        "ast_rank": final_ast_rank,
        "naming_rank": naming_rank,
        "evidence": [
            "Mapping selected strictly from Java AST receiver/type-aware invocation matching.",
            f"selected_key={canonical_selected.key}",
            f"selected_signature_before_canonicalization={selected.signature}",
            f"selected_signature_after_canonicalization={canonical_selected.signature}",
            f"delegation_canonicalization={canonicalization}",
            f"key_scores={key_scores}",
            f"selected_evidence={selected.evidence}",
            f"expected_key={expected_key}",
            f"naming_top1_key={(naming_candidates[0].key if naming_candidates else 'NONE')}",
        ],
    }


def generate_mapping_records(labels_dir: str, repo_base: str | None = None) -> tuple[list[MappingRecord], dict[str, Any]]:
    pairs = load_label_pairs(labels_dir)

    records: list[MappingRecord] = []
    ast_ranks: list[int | None] = []
    naming_ranks: list[int | None] = []

    for pair in pairs:
        expected_key = "UNRESOLVED"
        try:
            expected_key = signature_to_key(pair.focal_signature)
            prediction = _predict_focal_signature_from_ast(pair, labels_dir, repo_base)
            predicted_signature = str(prediction["predicted_signature"])
            predicted_key = str(prediction["predicted_key"])
            confidence = float(prediction["confidence"])
            evidence = list(prediction["evidence"])
            ast_ranks.append(prediction["ast_rank"])
            naming_ranks.append(prediction["naming_rank"])
        except (JavaAstError, FileNotFoundError, ValueError) as exc:
            predicted_signature = "UNRESOLVED"
            predicted_key = "UNRESOLVED"
            confidence = 0.0
            evidence = [
                "AST mapping failed for this pair and did not use fallback heuristics.",
                f"error={type(exc).__name__}: {exc}",
                f"expected_key={expected_key}",
            ]
            ast_ranks.append(None)
            naming_ranks.append(None)

        record = MappingRecord(
            pair_id=pair.pair_id,
            test_id=pair.test_signature,
            predicted_focal_signature=predicted_signature,
            expected_focal_signature=pair.focal_signature,
            evidence=evidence,
            confidence=confidence,
            is_correct=predicted_key == expected_key,
        )
        records.append(record)

    total = len(records)
    correct = sum(1 for r in records if r.is_correct)
    unresolved = sum(1 for r in records if r.predicted_focal_signature == "UNRESOLVED")
    accuracy = (correct / total) if total else 0.0

    ast_top3 = _mean([1.0 if rank is not None and rank <= 3 else 0.0 for rank in ast_ranks])
    ast_mrr = _mean([1.0 / rank if rank else 0.0 for rank in ast_ranks])
    naming_top1 = _mean([1.0 if rank == 1 else 0.0 for rank in naming_ranks])
    naming_top3 = _mean([1.0 if rank is not None and rank <= 3 else 0.0 for rank in naming_ranks])
    naming_mrr = _mean([1.0 / rank if rank else 0.0 for rank in naming_ranks])

    metrics = {
        "total_pairs": total,
        "correct_predictions": correct,
        "unresolved_predictions": unresolved,
        "mapping_accuracy": round(accuracy, 6),
        "precision": round(accuracy, 6),
        "recall": round(accuracy, 6),
        "f1": round(accuracy, 6),
        "mapping_mode": "ast_only",
        "fallback_used": False,
        "rq1_ast_top1_accuracy": round(accuracy, 6),
        "rq1_ast_top3_accuracy": ast_top3,
        "rq1_ast_mrr": ast_mrr,
        "rq1_naming_top1_accuracy": naming_top1,
        "rq1_naming_top3_accuracy": naming_top3,
        "rq1_naming_mrr": naming_mrr,
        "naming_baseline_mode": "identifier_token_overlap",
    }
    return records, metrics


def mapping_records_to_dict(records: list[MappingRecord]) -> list[dict[str, Any]]:
    return [asdict(record) for record in records]
