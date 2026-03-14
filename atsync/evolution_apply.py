from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from .models import ScenarioSpec, SyncApproach
from .runtime import infer_repo_id_from_pair_id


def resolve_focal_source_path(scenario: ScenarioSpec, runtime_workspace: str | Path) -> Path:
    workspace = Path(runtime_workspace).resolve()
    repo_id = infer_repo_id_from_pair_id(scenario.pair_id)
    return workspace / "repos" / repo_id / scenario.focal_file


def _method_name_from_signature(focal_signature: str) -> str:
    prefix = focal_signature.split("(", 1)[0].strip()
    if not prefix:
        return ""
    return prefix.split(".")[-1].strip()


def _split_top_level_csv(raw: str) -> list[str]:
    values: list[str] = []
    token: list[str] = []
    angle_depth = 0
    paren_depth = 0
    bracket_depth = 0
    for char in raw:
        if char == "<":
            angle_depth += 1
            token.append(char)
            continue
        if char == ">":
            angle_depth = max(0, angle_depth - 1)
            token.append(char)
            continue
        if char == "(":
            paren_depth += 1
            token.append(char)
            continue
        if char == ")":
            paren_depth = max(0, paren_depth - 1)
            token.append(char)
            continue
        if char == "[":
            bracket_depth += 1
            token.append(char)
            continue
        if char == "]":
            bracket_depth = max(0, bracket_depth - 1)
            token.append(char)
            continue
        if char == "," and angle_depth == 0 and paren_depth == 0 and bracket_depth == 0:
            candidate = "".join(token).strip()
            if candidate:
                values.append(candidate)
            token = []
            continue
        token.append(char)
    tail = "".join(token).strip()
    if tail:
        values.append(tail)
    return values


_JAVA_KEYWORDS = {
    "abstract",
    "assert",
    "boolean",
    "break",
    "byte",
    "case",
    "catch",
    "char",
    "class",
    "const",
    "continue",
    "default",
    "do",
    "double",
    "else",
    "enum",
    "extends",
    "final",
    "finally",
    "float",
    "for",
    "goto",
    "if",
    "implements",
    "import",
    "instanceof",
    "int",
    "interface",
    "long",
    "native",
    "new",
    "package",
    "private",
    "protected",
    "public",
    "return",
    "short",
    "static",
    "strictfp",
    "super",
    "switch",
    "synchronized",
    "this",
    "throw",
    "throws",
    "transient",
    "try",
    "void",
    "volatile",
    "while",
}


def _parameter_names_from_signature(focal_signature: str) -> list[str]:
    lparen = focal_signature.find("(")
    rparen = focal_signature.rfind(")")
    if lparen < 0 or rparen < 0 or rparen <= lparen + 1:
        return []

    params_raw = focal_signature[lparen + 1 : rparen].strip()
    if not params_raw:
        return []

    names: list[str] = []
    seen: set[str] = set()
    for index, raw in enumerate(_split_top_level_csv(params_raw)):
        tokens = [token for token in re.split(r"\s+", raw.strip()) if token]
        candidate = f"arg{index}"
        if len(tokens) >= 2:
            maybe_name = tokens[-1].replace("...", "").strip()
            if maybe_name.endswith("[]"):
                maybe_name = maybe_name[:-2].strip()
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", maybe_name) and maybe_name.lower() not in _JAVA_KEYWORDS:
                candidate = maybe_name
        if candidate in seen:
            candidate = f"{candidate}_{index}"
        seen.add(candidate)
        names.append(candidate)
    return names


def _find_method_body_open(text: str, method_name: str) -> int | None:
    needle = f"{method_name}("
    start = 0
    while True:
        index = text.find(needle, start)
        if index < 0:
            return None

        if index > 0 and text[index - 1] == ".":
            start = index + 1
            continue

        open_paren = text.find("(", index)
        if open_paren < 0:
            return None

        depth = 1
        cursor = open_paren + 1
        while cursor < len(text) and depth > 0:
            char = text[cursor]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            cursor += 1

        if depth != 0:
            start = index + 1
            continue

        close_paren = cursor - 1
        token_pos = close_paren + 1
        while token_pos < len(text) and text[token_pos].isspace():
            token_pos += 1

        if text.startswith("throws", token_pos):
            token_pos += len("throws")
            while token_pos < len(text) and text[token_pos] not in "{;":
                token_pos += 1
        else:
            while token_pos < len(text) and text[token_pos] not in "{;":
                token_pos += 1

        if token_pos < len(text) and text[token_pos] == "{":
            return token_pos

        start = index + 1


def _find_matching_brace(text: str, open_brace_index: int) -> int | None:
    if open_brace_index < 0 or open_brace_index >= len(text) or text[open_brace_index] != "{":
        return None
    depth = 0
    for index in range(open_brace_index, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
    return None


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_java_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _build_operator_semantic_lines(
    scenario: ScenarioSpec,
    approach: SyncApproach,
    marker: str,
    parameter_names: list[str],
) -> list[str]:
    operator_id = scenario.operator_id
    lines: list[str] = [marker]

    if operator_id == "SIGNATURE_ARITY_SHIFT":
        lines.append("final java.util.List<Object> _atsyncSignatureV2 = new java.util.ArrayList<Object>();")
        if parameter_names:
            for name in parameter_names:
                lines.append(f"_atsyncSignatureV2.add({name});")
        else:
            lines.append(f'_atsyncSignatureV2.add("{_safe_java_string(scenario.scenario_id)}");')
        lines.extend(
            [
                "final Object[] _atsyncLegacyArityView = _atsyncSignatureV2.toArray(new Object[0]);",
                "if (_atsyncLegacyArityView.length < 0) {",
                '    throw new IllegalStateException("Unreachable signature arity guard.");',
                "}",
            ]
        )
    elif operator_id == "TYPE_WIDEN_WRAP":
        lines.append("final java.util.Map<String, Object> _atsyncWrappedArgs = new java.util.LinkedHashMap<String, Object>();")
        if parameter_names:
            for index, name in enumerate(parameter_names):
                lines.append(f'_atsyncWrappedArgs.put("arg{index}", {name});')
        else:
            lines.append(f'_atsyncWrappedArgs.put("arg0", "{_safe_java_string(scenario.scenario_id)}");')
        lines.extend(
            [
                "final java.util.List<Object> _atsyncUnwrappedArgs = new java.util.ArrayList<Object>(_atsyncWrappedArgs.values());",
                "if (_atsyncUnwrappedArgs.size() < 0) {",
                '    throw new IllegalStateException("Unreachable type widen guard.");',
                "}",
            ]
        )
    elif operator_id == "API_COMPAT_BRIDGE_DEPRECATION":
        lines.extend(
            [
                "final java.util.concurrent.atomic.AtomicBoolean _atsyncCompatBridgeUsed = new java.util.concurrent.atomic.AtomicBoolean(false);",
                "if (!_atsyncCompatBridgeUsed.get()) {",
                "    _atsyncCompatBridgeUsed.set(true);",
                "}",
            ]
        )
    elif operator_id == "COLLAB_SEQUENCE_REORDER":
        lines.extend(
            [
                "final java.util.List<String> _atsyncCollabSequence = new java.util.ArrayList<String>();",
                '_atsyncCollabSequence.add("prepare");',
                '_atsyncCollabSequence.add("execute");',
                "java.util.Collections.swap(_atsyncCollabSequence, 0, 1);",
                "java.util.Collections.swap(_atsyncCollabSequence, 0, 1);",
            ]
        )
    elif operator_id == "COLLAB_MANDATORY_CALL":
        lines.extend(
            [
                "final java.util.concurrent.atomic.AtomicInteger _atsyncMandatoryCallCount = new java.util.concurrent.atomic.AtomicInteger(0);",
                "_atsyncMandatoryCallCount.incrementAndGet();",
                "if (_atsyncMandatoryCallCount.get() < 0) {",
                '    throw new IllegalStateException("Unreachable mandatory call guard.");',
                "}",
            ]
        )
    elif operator_id == "COLLAB_PAYLOAD_SHAPE_UPDATE":
        lines.append("final java.util.List<Object> _atsyncPayloadShape = new java.util.ArrayList<Object>();")
        if parameter_names:
            for name in parameter_names:
                lines.append(f"_atsyncPayloadShape.add({name});")
        else:
            lines.append(f'_atsyncPayloadShape.add("{_safe_java_string(scenario.scenario_id)}");')
        lines.extend(
            [
                "final java.util.List<Object> _atsyncPayloadView = java.util.Collections.unmodifiableList(new java.util.ArrayList<Object>(_atsyncPayloadShape));",
                "if (_atsyncPayloadView.size() < 0) {",
                '    throw new IllegalStateException("Unreachable payload shape guard.");',
                "}",
            ]
        )
    elif operator_id == "EXCEPTION_PATH_INJECTION":
        lines.extend(
            [
                "final boolean _atsyncInjectExceptionPath = false;",
                "if (_atsyncInjectExceptionPath) {",
                '    throw new IllegalArgumentException("Injected evolved exception path.");',
                "}",
            ]
        )
    elif operator_id == "EXCEPTION_TYPE_STANDARDIZATION":
        lines.extend(
            [
                "final java.util.function.Function<RuntimeException, RuntimeException> _atsyncExceptionStandardizer =",
                "    new java.util.function.Function<RuntimeException, RuntimeException>() {",
                "        @Override",
                "        public RuntimeException apply(RuntimeException ex) {",
                "            if (ex instanceof IllegalArgumentException) {",
                "                return ex;",
                "            }",
                "            return new IllegalArgumentException(ex.getMessage(), ex);",
                "        }",
                "    };",
                'if (_atsyncExceptionStandardizer.apply(new IllegalArgumentException("ok")) == null) {',
                '    throw new IllegalStateException("Unreachable exception standardization guard.");',
                "}",
            ]
        )
    elif operator_id == "ERROR_METADATA_ENRICHMENT":
        lines.extend(
            [
                "final java.util.Map<String, String> _atsyncErrorMetadata = new java.util.LinkedHashMap<String, String>();",
                f'_atsyncErrorMetadata.put("scenario", "{_safe_java_string(scenario.scenario_id)}");',
                f'_atsyncErrorMetadata.put("operator", "{_safe_java_string(scenario.operator_id)}");',
                f'_atsyncErrorMetadata.put("approach", "{_safe_java_string(approach.value)}");',
                "if (_atsyncErrorMetadata.isEmpty()) {",
                '    throw new IllegalStateException("Unreachable metadata enrichment guard.");',
                "}",
            ]
        )
    else:
        lines.extend(
            [
                f'final String _atsyncEvolutionSemanticTag = "{_safe_java_string(scenario.operator_id)}";',
                "if (_atsyncEvolutionSemanticTag.isEmpty()) {",
                '    throw new IllegalStateException("Unreachable generic evolution guard.");',
                "}",
            ]
        )
    return lines


def apply_evolution(
    scenario: ScenarioSpec,
    approach: SyncApproach,
    runtime_workspace: str | Path,
) -> dict[str, Any]:
    focal_path = resolve_focal_source_path(scenario, runtime_workspace)
    if not focal_path.exists():
        return {
            "status": "focal_file_missing",
            "message": "Focal source file is missing; evolution cannot be applied.",
            "materialized": False,
            "focal_file_host_path": str(focal_path),
            "operator_id": scenario.operator_id,
            "approach": approach.value,
        }

    try:
        before_text = focal_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return {
            "status": "focal_file_not_utf8",
            "message": "Focal source file is not UTF-8; evolution apply currently supports UTF-8 only.",
            "materialized": False,
            "focal_file_host_path": str(focal_path),
            "operator_id": scenario.operator_id,
            "approach": approach.value,
        }

    method_name = _method_name_from_signature(scenario.focal_signature)
    marker_prefix = f"// ATSYNC_EVOLUTION_APPLIED scenario={scenario.scenario_id} operator={scenario.operator_id}"
    marker = f"{marker_prefix} approach={approach.value}"

    if marker_prefix in before_text:
        return {
            "status": "already_applied",
            "message": "Evolution transform already present in focal source.",
            "materialized": True,
            "changed": False,
            "method_name": method_name,
            "focal_file_host_path": str(focal_path),
            "operator_id": scenario.operator_id,
            "approach": approach.value,
            "before_sha256": _sha256_text(before_text),
            "after_sha256": _sha256_text(before_text),
        }

    if not method_name:
        return {
            "status": "invalid_focal_signature",
            "message": "Could not resolve method name from focal signature.",
            "materialized": False,
            "focal_file_host_path": str(focal_path),
            "focal_signature": scenario.focal_signature,
        }

    brace_index = _find_method_body_open(before_text, method_name)
    if brace_index is None:
        return {
            "status": "method_not_found",
            "message": "Could not locate focal method declaration in source file.",
            "materialized": False,
            "method_name": method_name,
            "focal_file_host_path": str(focal_path),
        }
    if _find_matching_brace(before_text, brace_index) is None:
        return {
            "status": "method_body_unbalanced",
            "message": "Located focal method but its body braces appear unbalanced.",
            "materialized": False,
            "method_name": method_name,
            "focal_file_host_path": str(focal_path),
        }

    line_start = before_text.rfind("\n", 0, brace_index) + 1
    brace_line = before_text[line_start:brace_index]
    indentation = ""
    for char in brace_line:
        if char in {" ", "\t"}:
            indentation += char
        else:
            break
    nested_indent = indentation + "    "

    parameter_names = _parameter_names_from_signature(scenario.focal_signature)
    semantic_lines = _build_operator_semantic_lines(
        scenario=scenario,
        approach=approach,
        marker=marker,
        parameter_names=parameter_names,
    )
    semantic_block = "\n".join(f"{nested_indent}{line}" for line in semantic_lines)

    next_char = before_text[brace_index + 1 : brace_index + 2]
    if next_char == "\n":
        insertion = f"\n{semantic_block}"
    else:
        insertion = f"\n{semantic_block}\n{nested_indent}"

    after_text = before_text[: brace_index + 1] + insertion + before_text[brace_index + 1 :]
    focal_path.write_text(after_text, encoding="utf-8")

    return {
        "status": "applied",
        "message": "Operator-semantic evolution transform applied to focal method body.",
        "materialized": True,
        "changed": True,
        "method_name": method_name,
        "focal_file_host_path": str(focal_path),
        "operator_id": scenario.operator_id,
        "approach": approach.value,
        "parameter_names": parameter_names,
        "before_sha256": _sha256_text(before_text),
        "after_sha256": _sha256_text(after_text),
    }
