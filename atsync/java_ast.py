from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

import javalang


class JavaAstError(RuntimeError):
    pass


@dataclass(frozen=True)
class MethodRef:
    class_name: str
    method_name: str
    arity: int
    signature: str
    parameter_types: tuple[str, ...] = ()
    modifiers: tuple[str, ...] = ()
    return_type: str = "void"

    @property
    def key(self) -> str:
        return f"{self.class_name}.{self.method_name}/{self.arity}"


@dataclass(frozen=True)
class InvocationRef:
    method_name: str
    arity: int
    qualifier: str = ""
    receiver_type_hint: str = "Unknown"
    argument_type_hints: tuple[str, ...] = ()
    source_method: str = ""
    call_depth: int = 0
    path_confidence: float = 1.0
    resolved_signatures: tuple[str, ...] = ()
    resolved_method_arity_keys: tuple[str, ...] = ()
    resolution_confidence: float = 0.0


def _type_to_str(type_node: object | None) -> str:
    if type_node is None:
        return "Unknown"

    # Basic type (int, boolean, etc.)
    if hasattr(type_node, "name") and type(type_node).__name__ == "BasicType":
        name = str(type_node.name)
        dimensions = getattr(type_node, "dimensions", None) or []
        return name + "[]" * len(dimensions)

    # Reference type (classes, generics, arrays)
    if hasattr(type_node, "name"):
        base = str(type_node.name)
        args = getattr(type_node, "arguments", None) or []
        if args:
            rendered: list[str] = []
            for arg in args:
                arg_type = getattr(arg, "type", None)
                if arg_type is None:
                    rendered.append("?")
                else:
                    rendered.append(_type_to_str(arg_type))
            base = f"{base}<{', '.join(rendered)}>"

        sub_type = getattr(type_node, "sub_type", None)
        if sub_type is not None:
            base = f"{base}.{_type_to_str(sub_type)}"

        dimensions = getattr(type_node, "dimensions", None) or []
        if dimensions:
            base += "[]" * len(dimensions)

        return base

    return str(type_node)


def _identifier_tokens(value: str) -> list[str]:
    separated = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value or "")
    return [token for token in re.findall(r"[A-Za-z0-9]+", separated) if token]


def _normalize_type_name(value: str) -> str:
    normalized = (value or "").strip()
    if not normalized:
        return "unknown"

    normalized = normalized.replace("...", "[]")
    normalized = re.sub(r"<[^>]*>", "", normalized)
    normalized = normalized.strip()

    if "." in normalized:
        normalized = normalized.rsplit(".", 1)[-1]

    wrapper_map = {
        "Integer": "int",
        "Long": "long",
        "Short": "short",
        "Byte": "byte",
        "Double": "double",
        "Float": "float",
        "Boolean": "boolean",
        "Character": "char",
    }
    return wrapper_map.get(normalized, normalized).lower()


def _is_numeric(type_name: str) -> bool:
    return type_name in {"byte", "short", "int", "long", "float", "double", "char"}


def _approximate_method_match(
    class_decl: javalang.tree.ClassDeclaration,
    method_name: str,
    arity: int | None,
) -> javalang.tree.MethodDeclaration | None:
    candidates = list(class_decl.methods)
    if arity is not None:
        candidates = [method for method in candidates if len(method.parameters) == arity]
    if not candidates:
        return None

    wanted_tokens = {token.lower() for token in _identifier_tokens(method_name)}
    if not wanted_tokens:
        return None

    best: javalang.tree.MethodDeclaration | None = None
    best_score = 0.0
    for method in candidates:
        method_tokens = {token.lower() for token in _identifier_tokens(method.name)}
        if not method_tokens:
            continue
        overlap = len(wanted_tokens & method_tokens) / float(len(wanted_tokens | method_tokens))
        if overlap > best_score:
            best_score = overlap
            best = method

    # Keep this conservative: only apply when overlap is very strong.
    if best_score >= 0.6:
        return best
    return None


def _find_method_in_class(
    class_decl: javalang.tree.ClassDeclaration,
    class_name: str,
    method_name: str,
    arity: int | None = None,
) -> javalang.tree.MethodDeclaration:
    matches = [m for m in class_decl.methods if m.name == method_name]
    if arity is not None:
        matches = [m for m in matches if len(m.parameters) == arity]

    if not matches:
        approximate = _approximate_method_match(class_decl, method_name, arity)
        if approximate is not None:
            return approximate
        if arity is None:
            raise JavaAstError(f"Method '{class_name}.{method_name}' not found")
        raise JavaAstError(f"Method '{class_name}.{method_name}/{arity}' not found")

    if len(matches) == 1:
        return matches[0]

    if arity is None:
        zero_arg = [m for m in matches if len(m.parameters) == 0]
        if len(zero_arg) == 1:
            return zero_arg[0]

    raise JavaAstError(f"Method '{class_name}.{method_name}' is ambiguous; provide arity")


def _collect_field_types(class_decl: javalang.tree.ClassDeclaration) -> dict[str, str]:
    field_types: dict[str, str] = {}
    for field in class_decl.fields:
        resolved = _type_to_str(field.type)
        for declarator in field.declarators:
            field_types[declarator.name] = resolved
    return field_types


def _collect_method_return_types(class_decl: javalang.tree.ClassDeclaration) -> dict[tuple[str, int], list[str]]:
    return_types: dict[tuple[str, int], list[str]] = {}
    for method in class_decl.methods:
        key = (method.name, len(method.parameters))
        resolved = _type_to_str(method.return_type) if method.return_type is not None else "void"
        return_types.setdefault(key, []).append(resolved)
    return return_types


def _collect_local_type_hints(
    method: javalang.tree.MethodDeclaration,
    field_types: dict[str, str],
) -> dict[str, str]:
    local_types: dict[str, str] = dict(field_types)

    for parameter in method.parameters:
        local_types[parameter.name] = _type_to_str(parameter.type)

    for _, declaration in method.filter(javalang.tree.LocalVariableDeclaration):
        declared_type = _type_to_str(declaration.type)
        for declarator in declaration.declarators:
            local_types[declarator.name] = declared_type

    for _, catch_parameter in method.filter(javalang.tree.CatchClauseParameter):
        if getattr(catch_parameter, "types", None):
            local_types[catch_parameter.name] = str(catch_parameter.types[0])
        elif getattr(catch_parameter, "type", None) is not None:
            local_types[catch_parameter.name] = _type_to_str(catch_parameter.type)

    return local_types


def _infer_literal_type(value: str | None) -> str:
    literal = (value or "").strip()
    if not literal:
        return "Unknown"
    if literal == "null":
        return "null"
    if literal.startswith('"') and literal.endswith('"'):
        return "String"
    if literal in {"true", "false"}:
        return "boolean"
    if literal.endswith(("L", "l")):
        return "long"
    if literal.endswith(("F", "f")):
        return "float"
    if literal.endswith(("D", "d")):
        return "double"
    if "." in literal:
        return "double"
    if literal.isdigit():
        return "int"
    if literal.startswith("'") and literal.endswith("'"):
        return "char"
    return "Unknown"


def _resolve_method_return_type(
    method_returns: dict[tuple[str, int], list[str]],
    method_name: str,
    arity: int,
) -> str:
    matches = method_returns.get((method_name, arity), [])
    if len(matches) == 1:
        return matches[0]
    return "Unknown"


def _infer_expression_type(
    expression: object,
    local_types: dict[str, str],
    class_name: str,
    method_returns: dict[tuple[str, int], list[str]],
) -> str:
    if expression is None:
        return "Unknown"

    if isinstance(expression, javalang.tree.Literal):
        return _infer_literal_type(expression.value)

    if isinstance(expression, javalang.tree.MemberReference):
        if expression.member in local_types:
            return local_types[expression.member]
        return "Unknown"

    if isinstance(expression, javalang.tree.ClassReference):
        return _type_to_str(expression.type)

    if isinstance(expression, javalang.tree.Cast):
        return _type_to_str(expression.type)

    if isinstance(expression, javalang.tree.ClassCreator):
        return _type_to_str(expression.type)

    if isinstance(expression, javalang.tree.This):
        return class_name

    if isinstance(expression, javalang.tree.MethodInvocation):
        qualifier = str(expression.qualifier or "").strip()
        if qualifier in {"", "this", class_name}:
            return _resolve_method_return_type(method_returns, expression.member, len(expression.arguments or []))
        return "Unknown"

    if isinstance(expression, javalang.tree.SuperMethodInvocation):
        return _resolve_method_return_type(method_returns, expression.member, len(expression.arguments or []))

    if isinstance(expression, javalang.tree.BinaryOperation):
        left_type = _infer_expression_type(expression.operandl, local_types, class_name, method_returns)
        right_type = _infer_expression_type(expression.operandr, local_types, class_name, method_returns)
        if expression.operator == "+" and ("String" in {left_type, right_type}):
            return "String"
        return "Unknown"

    if isinstance(expression, javalang.tree.TernaryExpression):
        if_true = _infer_expression_type(expression.if_true, local_types, class_name, method_returns)
        if_false = _infer_expression_type(expression.if_false, local_types, class_name, method_returns)
        if if_true == if_false:
            return if_true
        return "Unknown"

    if isinstance(expression, javalang.tree.ArrayCreator):
        return f"{_type_to_str(expression.type)}[]"

    return "Unknown"


def _resolve_receiver_type_hint(
    qualifier: str,
    local_types: dict[str, str],
    class_name: str,
) -> str:
    normalized = qualifier.strip()
    if not normalized or normalized == "this":
        return class_name
    if normalized == "super":
        return "super"
    if normalized in local_types:
        return local_types[normalized]

    root = normalized.split(".", 1)[0]
    if root in local_types:
        return local_types[root]

    if normalized[0].isupper():
        return normalized.rsplit(".", 1)[-1]

    return "Unknown"


def _is_same_class_helper_call(qualifier: str, class_name: str) -> bool:
    normalized = qualifier.strip()
    if not normalized:
        return True
    if normalized == "this":
        return True
    if normalized == class_name:
        return True
    return False


def _simple_type_name(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    raw = raw.replace("...", "[]")
    raw = re.sub(r"<[^>]*>", "", raw)
    if "." in raw:
        raw = raw.rsplit(".", 1)[-1]
    return raw.strip()


@dataclass(frozen=True)
class _ClassInfo:
    class_name: str
    super_class: str | None
    methods: tuple[MethodRef, ...]


class ProjectSymbolResolver:
    """
    Lightweight project-level symbol resolver for method calls.
    It resolves overloads with argument types and follows class inheritance when sources are available.
    """

    def __init__(self, repo_root: str | Path) -> None:
        self.repo_root = Path(repo_root).resolve()
        self._class_path_cache: dict[str, Path | None] = {}
        self._class_info_cache: dict[str, _ClassInfo | None] = {}

    def _find_class_path(self, class_name: str) -> Path | None:
        target = class_name.strip()
        if not target:
            return None

        if target in self._class_path_cache:
            return self._class_path_cache[target]

        candidate_name = f"{target}.java"
        matches = list(self.repo_root.rglob(candidate_name))
        if not matches:
            self._class_path_cache[target] = None
            return None

        selected = sorted(matches, key=lambda path: (len(path.parts), len(str(path))))[0]
        self._class_path_cache[target] = selected
        return selected

    def _load_class_info(self, class_name: str) -> _ClassInfo | None:
        target = class_name.strip()
        if not target:
            return None
        if target in self._class_info_cache:
            return self._class_info_cache[target]

        path = self._find_class_path(target)
        if path is None:
            self._class_info_cache[target] = None
            return None

        try:
            unit = parse_compilation_unit(path)
            class_decl = find_class(unit, target)
        except JavaAstError:
            self._class_info_cache[target] = None
            return None

        super_class: str | None = None
        if getattr(class_decl, "extends", None) is not None:
            super_class = _simple_type_name(_type_to_str(class_decl.extends))
            if not super_class:
                super_class = None

        methods: list[MethodRef] = []
        for method in class_decl.methods:
            param_types = tuple(_type_to_str(param.type) for param in method.parameters)
            methods.append(
                MethodRef(
                    class_name=target,
                    method_name=method.name,
                    arity=len(param_types),
                    signature=f"{target}.{method.name}({', '.join(param_types)})",
                    parameter_types=param_types,
                    modifiers=tuple(sorted(str(modifier) for modifier in (method.modifiers or set()))),
                    return_type=_type_to_str(method.return_type) if method.return_type is not None else "void",
                )
            )

        info = _ClassInfo(
            class_name=target,
            super_class=super_class,
            methods=tuple(methods),
        )
        self._class_info_cache[target] = info
        return info

    def _lineage(self, class_name: str, max_depth: int = 8) -> list[str]:
        chain: list[str] = []
        seen: set[str] = set()
        current = class_name.strip()
        depth = 0
        while current and current not in seen and depth < max_depth:
            seen.add(current)
            chain.append(current)
            info = self._load_class_info(current)
            if info is None:
                break
            current = info.super_class or ""
            depth += 1
        return chain

    def _is_assignable(self, observed_type: str, expected_type: str) -> bool:
        observed = _normalize_type_name(observed_type)
        expected = _normalize_type_name(expected_type)

        if observed == expected:
            return True
        if observed == "unknown":
            return True
        if observed == "null" and expected not in {"boolean", "byte", "short", "int", "long", "float", "double", "char"}:
            return True
        if expected == "object":
            return True
        if _is_numeric(observed) and _is_numeric(expected):
            ordering = ["byte", "short", "char", "int", "long", "float", "double"]
            return ordering.index(observed) <= ordering.index(expected)

        observed_simple = _simple_type_name(observed_type)
        expected_simple = _simple_type_name(expected_type)
        if observed_simple and expected_simple:
            lineage = {_normalize_type_name(name) for name in self._lineage(observed_simple)}
            if _normalize_type_name(expected_simple) in lineage:
                return True
        return False

    def _parameter_match_score(self, observed_type: str, expected_type: str) -> float:
        observed = _normalize_type_name(observed_type)
        expected = _normalize_type_name(expected_type)
        if observed == expected:
            return 1.0
        if observed == "unknown":
            return 0.55
        if observed == "null":
            return 0.5
        if expected == "object":
            return 0.8
        if self._is_assignable(observed_type, expected_type):
            return 0.7
        return 0.0

    def resolve_method(
        self,
        receiver_type: str,
        method_name: str,
        argument_types: tuple[str, ...],
    ) -> list[tuple[MethodRef, float]]:
        receiver = _simple_type_name(receiver_type)
        if not receiver:
            return []

        matches: list[tuple[MethodRef, float]] = []
        for depth, owner in enumerate(self._lineage(receiver)):
            info = self._load_class_info(owner)
            if info is None:
                continue

            for method in info.methods:
                if method.method_name != method_name:
                    continue
                if method.arity != len(argument_types):
                    continue

                if method.arity == 0:
                    param_score = 1.0
                else:
                    parts = [
                        self._parameter_match_score(observed, expected)
                        for observed, expected in zip(argument_types, method.parameter_types)
                    ]
                    if any(score <= 0.0 for score in parts):
                        continue
                    param_score = sum(parts) / float(len(parts))

                inheritance_decay = 1.0 / (1.0 + (0.2 * float(depth)))
                total_score = round(param_score * inheritance_decay, 6)
                adapted = MethodRef(
                    class_name=receiver,
                    method_name=method.method_name,
                    arity=method.arity,
                    signature=f"{receiver}.{method.method_name}({', '.join(method.parameter_types)})",
                    parameter_types=method.parameter_types,
                    modifiers=method.modifiers,
                    return_type=method.return_type,
                )
                matches.append((adapted, total_score))

        deduped: dict[str, tuple[MethodRef, float]] = {}
        for ref, score in matches:
            existing = deduped.get(ref.signature)
            if existing is None or score > existing[1]:
                deduped[ref.signature] = (ref, score)

        return sorted(deduped.values(), key=lambda item: (-item[1], item[0].signature))

    def collect_methods_with_inheritance(self, class_name: str, max_depth: int = 8) -> list[MethodRef]:
        collected: list[MethodRef] = []
        seen_signatures: set[str] = set()
        for owner in self._lineage(class_name, max_depth=max_depth):
            info = self._load_class_info(owner)
            if info is None:
                continue
            for method in info.methods:
                adapted = MethodRef(
                    class_name=class_name,
                    method_name=method.method_name,
                    arity=method.arity,
                    signature=f"{class_name}.{method.method_name}({', '.join(method.parameter_types)})",
                    parameter_types=method.parameter_types,
                    modifiers=method.modifiers,
                    return_type=method.return_type,
                )
                if adapted.signature in seen_signatures:
                    continue
                seen_signatures.add(adapted.signature)
                collected.append(adapted)
        return collected


_SYMBOL_RESOLVER_CACHE: dict[Path, ProjectSymbolResolver] = {}


def _get_symbol_resolver(repo_root: str | Path | None) -> ProjectSymbolResolver | None:
    if repo_root is None:
        return None

    root = Path(repo_root).resolve()
    cached = _SYMBOL_RESOLVER_CACHE.get(root)
    if cached is not None:
        return cached

    resolver = ProjectSymbolResolver(root)
    _SYMBOL_RESOLVER_CACHE[root] = resolver
    return resolver


def parse_compilation_unit(java_path: str | Path) -> javalang.tree.CompilationUnit:
    path = Path(java_path)
    if not path.exists():
        raise JavaAstError(f"Java file not found: {path}")

    source = path.read_text(encoding="utf-8", errors="ignore")
    try:
        return javalang.parse.parse(source)
    except (javalang.parser.JavaSyntaxError, javalang.tokenizer.LexerError) as exc:
        raise JavaAstError(f"Failed to parse Java AST for {path}: {exc}") from exc


def find_class(unit: javalang.tree.CompilationUnit, class_name: str) -> javalang.tree.ClassDeclaration:
    for _, node in unit.filter(javalang.tree.ClassDeclaration):
        if node.name == class_name:
            return node
    raise JavaAstError(f"Class '{class_name}' not found in compilation unit")


def extract_class_methods(
    java_path: str | Path,
    class_name: str,
    repo_root: str | Path | None = None,
    include_inherited: bool = False,
) -> dict[str, list[MethodRef]]:
    unit = parse_compilation_unit(java_path)
    class_decl = find_class(unit, class_name)

    methods_by_key: dict[str, list[MethodRef]] = {}
    for method in class_decl.methods:
        arity = len(method.parameters)
        param_types = [_type_to_str(param.type) for param in method.parameters]
        signature = f"{class_name}.{method.name}({', '.join(param_types)})"
        ref = MethodRef(
            class_name=class_name,
            method_name=method.name,
            arity=arity,
            signature=signature,
            parameter_types=tuple(param_types),
            modifiers=tuple(sorted(str(modifier) for modifier in (method.modifiers or set()))),
            return_type=_type_to_str(method.return_type) if method.return_type is not None else "void",
        )
        methods_by_key.setdefault(ref.key, []).append(ref)

    if include_inherited and repo_root is not None:
        resolver = _get_symbol_resolver(repo_root)
        if resolver is not None:
            seen = {method.signature for methods in methods_by_key.values() for method in methods}
            for method in resolver.collect_methods_with_inheritance(class_name):
                if method.signature in seen:
                    continue
                seen.add(method.signature)
                methods_by_key.setdefault(method.key, []).append(method)

    return methods_by_key


def find_method(
    java_path: str | Path,
    class_name: str,
    method_name: str,
    arity: int | None = None,
) -> javalang.tree.MethodDeclaration:
    unit = parse_compilation_unit(java_path)
    class_decl = find_class(unit, class_name)
    return _find_method_in_class(class_decl, class_name, method_name, arity=arity)


def extract_method_invocations(
    java_path: str | Path,
    class_name: str,
    method_name: str,
    arity: int | None = None,
    max_helper_depth: int = 0,
    max_call_depth: int | None = None,
    max_call_nodes: int = 256,
    repo_root: str | Path | None = None,
) -> list[InvocationRef]:
    if max_call_depth is None:
        max_call_depth = max_helper_depth
    max_call_depth = max(0, int(max_call_depth))
    max_call_nodes = max(1, int(max_call_nodes))

    unit = parse_compilation_unit(java_path)
    class_decl = find_class(unit, class_name)
    method = _find_method_in_class(class_decl, class_name, method_name, arity=arity)

    methods_by_key: dict[tuple[str, int], list[javalang.tree.MethodDeclaration]] = {}
    for declaration in class_decl.methods:
        key = (declaration.name, len(declaration.parameters))
        methods_by_key.setdefault(key, []).append(declaration)

    field_types = _collect_field_types(class_decl)
    method_returns = _collect_method_return_types(class_decl)
    resolver = _get_symbol_resolver(repo_root)
    invocations: list[InvocationRef] = []

    queue: deque[tuple[javalang.tree.MethodDeclaration, int, float, set[tuple[str, int]]]] = deque()
    queue.append((method, 0, 1.0, {(method.name, len(method.parameters))}))

    expanded_nodes = 0
    while queue and expanded_nodes < max_call_nodes:
        declaration, depth, path_confidence, stack = queue.popleft()
        expanded_nodes += 1
        local_types = _collect_local_type_hints(declaration, field_types)

        for _, invocation in declaration.filter(javalang.tree.MethodInvocation):
            args = invocation.arguments or []
            qualifier = str(invocation.qualifier or "")
            receiver_type_hint = _resolve_receiver_type_hint(qualifier, local_types, class_name)
            argument_type_hints = tuple(
                _infer_expression_type(arg, local_types, class_name, method_returns) for arg in args
            )

            resolved_signatures: tuple[str, ...] = ()
            resolved_method_arity_keys: tuple[str, ...] = ()
            resolution_confidence = 0.0
            if resolver is not None:
                resolved = resolver.resolve_method(receiver_type_hint, invocation.member, argument_type_hints)
                if resolved:
                    top_score = resolved[0][1]
                    selected = [(method_ref, score) for method_ref, score in resolved if score >= (top_score * 0.95)]
                    resolved_signatures = tuple(method_ref.signature for method_ref, _ in selected)
                    resolved_method_arity_keys = tuple(
                        f"{method_ref.method_name}/{method_ref.arity}" for method_ref, _ in selected
                    )
                    resolution_confidence = top_score

            invocations.append(
                InvocationRef(
                    method_name=invocation.member,
                    arity=len(args),
                    qualifier=qualifier,
                    receiver_type_hint=receiver_type_hint,
                    argument_type_hints=argument_type_hints,
                    source_method=declaration.name,
                    call_depth=depth,
                    path_confidence=round(path_confidence, 6),
                    resolved_signatures=resolved_signatures,
                    resolved_method_arity_keys=resolved_method_arity_keys,
                    resolution_confidence=round(float(resolution_confidence), 6),
                )
            )

            if depth >= max_call_depth:
                continue
            if not _is_same_class_helper_call(qualifier, class_name):
                continue

            helper_key = (invocation.member, len(args))
            helpers = methods_by_key.get(helper_key, [])
            if not helpers:
                continue

            edge_confidence = 1.0 / float(len(helpers))
            next_path_confidence = path_confidence * edge_confidence * 0.92
            if next_path_confidence < 0.05:
                continue

            for helper in helpers:
                helper_marker = (helper.name, len(helper.parameters))
                if helper_marker in stack:
                    continue
                queue.append((helper, depth + 1, next_path_confidence, set(stack) | {helper_marker}))

        for _, invocation in declaration.filter(javalang.tree.SuperMethodInvocation):
            args = invocation.arguments or []
            argument_type_hints = tuple(_infer_expression_type(arg, local_types, class_name, method_returns) for arg in args)
            invocations.append(
                InvocationRef(
                    method_name=invocation.member,
                    arity=len(args),
                    qualifier="super",
                    receiver_type_hint="super",
                    argument_type_hints=argument_type_hints,
                    source_method=declaration.name,
                    call_depth=depth,
                    path_confidence=round(path_confidence, 6),
                )
            )

    return invocations


def build_overload_delegation_graph(
    java_path: str | Path,
    class_name: str,
) -> dict[str, set[str]]:
    """
    Build directed edges between overloads where one method delegates to another overload
    of the same method family inside the same class.
    Edge: source_signature -> target_signature
    """
    unit = parse_compilation_unit(java_path)
    class_decl = find_class(unit, class_name)

    methods_by_key: dict[tuple[str, int], list[javalang.tree.MethodDeclaration]] = {}
    signatures_by_key: dict[tuple[str, int], list[str]] = {}
    source_signatures: dict[int, str] = {}
    for method in class_decl.methods:
        marker = (method.name, len(method.parameters))
        methods_by_key.setdefault(marker, []).append(method)
        param_types = ", ".join(_type_to_str(param.type) for param in method.parameters)
        signature = f"{class_name}.{method.name}({param_types})"
        signatures_by_key.setdefault(marker, []).append(signature)
        source_signatures[id(method)] = signature

    graph: dict[str, set[str]] = {}
    for method in class_decl.methods:
        source_signature = source_signatures.get(id(method))
        if not source_signature:
            continue

        for _, invocation in method.filter(javalang.tree.MethodInvocation):
            if invocation.member != method.name:
                continue
            qualifier = str(invocation.qualifier or "")
            if not _is_same_class_helper_call(qualifier, class_name):
                continue

            target_marker = (invocation.member, len(invocation.arguments or []))
            target_signatures = signatures_by_key.get(target_marker, [])
            for target_signature in target_signatures:
                if target_signature == source_signature:
                    continue
                graph.setdefault(source_signature, set()).add(target_signature)

    return graph


def count_signature_params(signature: str) -> int:
    lparen = signature.find("(")
    rparen = signature.rfind(")")
    if lparen < 0 or rparen < 0 or rparen <= lparen:
        raise JavaAstError(f"Invalid method signature format: {signature}")

    params_str = signature[lparen + 1 : rparen].strip()
    if not params_str:
        return 0

    depth_angle = 0
    depth_paren = 0
    param_count = 1

    for ch in params_str:
        if ch == "<":
            depth_angle += 1
        elif ch == ">":
            depth_angle = max(0, depth_angle - 1)
        elif ch == "(":
            depth_paren += 1
        elif ch == ")":
            depth_paren = max(0, depth_paren - 1)
        elif ch == "," and depth_angle == 0 and depth_paren == 0:
            param_count += 1

    return param_count


def signature_to_key(signature: str) -> str:
    lparen = signature.find("(")
    if lparen < 0:
        raise JavaAstError(f"Invalid method signature format: {signature}")

    prefix = signature[:lparen]
    dot = prefix.rfind(".")
    if dot < 0:
        raise JavaAstError(f"Invalid method signature format: {signature}")

    class_name = prefix[:dot]
    method_name = prefix[dot + 1 :]
    arity = count_signature_params(signature)
    return f"{class_name}.{method_name}/{arity}"


def test_signature_to_method_name(signature: str) -> str:
    lparen = signature.find("(")
    if lparen < 0:
        raise JavaAstError(f"Invalid test signature format: {signature}")

    prefix = signature[:lparen]
    dot = prefix.rfind(".")
    if dot < 0:
        raise JavaAstError(f"Invalid test signature format: {signature}")

    return prefix[dot + 1 :]


def test_signature_to_arity(signature: str) -> int:
    return count_signature_params(signature)
