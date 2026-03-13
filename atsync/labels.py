from __future__ import annotations

import json
from pathlib import Path

from .models import LabelPair


def _extract_repository_id(repo_obj: dict) -> int:
    value = repo_obj.get("repo_id", 0)
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return 0


def load_label_pairs(labels_dir: str | Path) -> list[LabelPair]:
    path = Path(labels_dir)
    if not path.exists():
        raise FileNotFoundError(f"labels directory not found: {path}")

    pairs: list[LabelPair] = []
    for label_file in sorted(path.glob("*.json")):
        data = json.loads(label_file.read_text(encoding="utf-8"))

        test_case = data["test_case"]
        focal_method = data["focal_method"]
        focal_class = data["focal_class"]
        test_class = data["test_class"]
        repo = data.get("repository", {})

        focal_methods = [m["identifier"] for m in focal_class.get("methods", [])]

        pair = LabelPair(
            pair_id=label_file.stem,
            repository_id=_extract_repository_id(repo),
            repository_url=str(repo.get("url", "")),
            focal_class=str(focal_class["identifier"]),
            focal_file=str(focal_class["file"]),
            focal_method=str(focal_method["identifier"]),
            focal_signature=str(focal_method["class_method_signature"]),
            test_class=str(test_class["identifier"]),
            test_file=str(test_class["file"]),
            test_case=str(test_case["identifier"]),
            test_signature=str(test_case["class_method_signature"]),
            test_invocations=[str(x) for x in test_case.get("invocations", [])],
            focal_methods=focal_methods,
            focal_modifiers=str(focal_method.get("modifiers", "")),
            focal_method_body=str(focal_method.get("body", "")),
        )
        pairs.append(pair)

    return pairs
