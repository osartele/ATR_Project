from __future__ import annotations

import json
import tempfile
from pathlib import Path
import unittest

from atsync.mapping import generate_mapping_records


class MappingTests(unittest.TestCase):
    def test_mapping_runs_on_classes2test(self) -> None:
        records, metrics = generate_mapping_records("C:/Users/osart/ATR_Project/Classes2Test")
        self.assertEqual(100, len(records))
        self.assertEqual(100, metrics["total_pairs"])
        self.assertGreater(metrics["mapping_accuracy"], 0.0)
        self.assertEqual("ast_only", metrics["mapping_mode"])
        self.assertFalse(metrics["fallback_used"])
        self.assertIn("rq1_ast_top1_accuracy", metrics)
        self.assertIn("rq1_naming_top1_accuracy", metrics)
        self.assertIn("rq1_ast_mrr", metrics)
        self.assertIn("rq1_naming_mrr", metrics)
        self.assertEqual("identifier_token_overlap", metrics["naming_baseline_mode"])

    def test_mapping_does_not_fallback_when_ast_has_no_focal_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            labels_dir = root / "Classes2Test"
            repo_root = root / "repos" / "1"
            labels_dir.mkdir(parents=True, exist_ok=True)

            focal_rel = "src/main/java/org/example/Foo.java"
            test_rel = "src/test/java/org/example/FooTest.java"
            focal_path = repo_root / focal_rel
            test_path = repo_root / test_rel
            focal_path.parent.mkdir(parents=True, exist_ok=True)
            test_path.parent.mkdir(parents=True, exist_ok=True)

            focal_path.write_text(
                "package org.example; public class Foo { public void target() {} }",
                encoding="utf-8",
            )
            test_path.write_text(
                "package org.example; public class FooTest { public void testNoCall() { int x = 1; } }",
                encoding="utf-8",
            )

            label = {
                "test_class": {
                    "identifier": "FooTest",
                    "file": focal_rel.replace("main", "test").replace("Foo.java", "FooTest.java"),
                },
                "test_case": {
                    "identifier": "testNoCall",
                    "class_method_signature": "FooTest.testNoCall()",
                    "invocations": [],
                },
                "focal_class": {
                    "identifier": "Foo",
                    "file": focal_rel,
                    "methods": [
                        {"identifier": "target"},
                    ],
                },
                "focal_method": {
                    "identifier": "target",
                    "class_method_signature": "Foo.target()",
                    "modifiers": "public",
                    "body": "public void target() {}",
                },
                "repository": {
                    "repo_id": 1,
                    "url": "https://example.com/repo",
                },
            }
            (labels_dir / "1_1.json").write_text(json.dumps(label), encoding="utf-8")

            records, metrics = generate_mapping_records(str(labels_dir), repo_base=str(root / "repos"))
            self.assertEqual(1, len(records))
            self.assertEqual("UNRESOLVED", records[0].predicted_focal_signature)
            self.assertFalse(records[0].is_correct)
            evidence_text = " ".join(records[0].evidence)
            self.assertNotIn("Falling back", evidence_text)
            self.assertFalse(metrics["fallback_used"])

    def test_mapping_expands_helper_calls_within_test_class(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            labels_dir = root / "Classes2Test"
            repo_root = root / "repos" / "1"
            labels_dir.mkdir(parents=True, exist_ok=True)

            focal_rel = "src/main/java/org/example/Foo.java"
            test_rel = "src/test/java/org/example/FooTest.java"
            focal_path = repo_root / focal_rel
            test_path = repo_root / test_rel
            focal_path.parent.mkdir(parents=True, exist_ok=True)
            test_path.parent.mkdir(parents=True, exist_ok=True)

            focal_path.write_text(
                "package org.example; public class Foo { public void target() {} }",
                encoding="utf-8",
            )
            test_path.write_text(
                (
                    "package org.example; "
                    "public class FooTest { "
                    "private Foo foo = new Foo(); "
                    "public void testViaHelper() { invokeHelper(); } "
                    "private void invokeHelper() { foo.target(); } "
                    "}"
                ),
                encoding="utf-8",
            )

            label = {
                "test_class": {"identifier": "FooTest", "file": test_rel},
                "test_case": {
                    "identifier": "testViaHelper",
                    "class_method_signature": "FooTest.testViaHelper()",
                    "invocations": [],
                },
                "focal_class": {
                    "identifier": "Foo",
                    "file": focal_rel,
                    "methods": [{"identifier": "target"}],
                },
                "focal_method": {
                    "identifier": "target",
                    "class_method_signature": "Foo.target()",
                    "modifiers": "public",
                    "body": "public void target() {}",
                },
                "repository": {"repo_id": 1, "url": "https://example.com/repo"},
            }
            (labels_dir / "1_1.json").write_text(json.dumps(label), encoding="utf-8")

            records, _ = generate_mapping_records(str(labels_dir), repo_base=str(root / "repos"))
            self.assertEqual(1, len(records))
            self.assertEqual("Foo.target()", records[0].predicted_focal_signature)
            self.assertTrue(records[0].is_correct)

    def test_mapping_uses_argument_types_to_pick_overload_signature(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            labels_dir = root / "Classes2Test"
            repo_root = root / "repos" / "1"
            labels_dir.mkdir(parents=True, exist_ok=True)

            focal_rel = "src/main/java/org/example/Foo.java"
            test_rel = "src/test/java/org/example/FooTest.java"
            focal_path = repo_root / focal_rel
            test_path = repo_root / test_rel
            focal_path.parent.mkdir(parents=True, exist_ok=True)
            test_path.parent.mkdir(parents=True, exist_ok=True)

            focal_path.write_text(
                (
                    "package org.example; "
                    "public class Foo { "
                    "public void target(String value) {} "
                    "public void target(Integer value) {} "
                    "}"
                ),
                encoding="utf-8",
            )
            test_path.write_text(
                (
                    "package org.example; "
                    "public class FooTest { "
                    "private Foo foo = new Foo(); "
                    "public void testStringOverload() { foo.target(\"abc\"); } "
                    "}"
                ),
                encoding="utf-8",
            )

            label = {
                "test_class": {"identifier": "FooTest", "file": test_rel},
                "test_case": {
                    "identifier": "testStringOverload",
                    "class_method_signature": "FooTest.testStringOverload()",
                    "invocations": [],
                },
                "focal_class": {
                    "identifier": "Foo",
                    "file": focal_rel,
                    "methods": [{"identifier": "target"}],
                },
                "focal_method": {
                    "identifier": "target",
                    "class_method_signature": "Foo.target(String value)",
                    "modifiers": "public",
                    "body": "public void target(String value) {}",
                },
                "repository": {"repo_id": 1, "url": "https://example.com/repo"},
            }
            (labels_dir / "1_1.json").write_text(json.dumps(label), encoding="utf-8")

            records, _ = generate_mapping_records(str(labels_dir), repo_base=str(root / "repos"))
            self.assertEqual(1, len(records))
            self.assertEqual("Foo.target(String)", records[0].predicted_focal_signature)

    def test_mapping_resolves_inherited_focal_method_signature(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            labels_dir = root / "Classes2Test"
            repo_root = root / "repos" / "1"
            labels_dir.mkdir(parents=True, exist_ok=True)

            base_rel = "src/main/java/org/example/BaseFoo.java"
            focal_rel = "src/main/java/org/example/Foo.java"
            test_rel = "src/test/java/org/example/FooTest.java"
            base_path = repo_root / base_rel
            focal_path = repo_root / focal_rel
            test_path = repo_root / test_rel
            base_path.parent.mkdir(parents=True, exist_ok=True)
            focal_path.parent.mkdir(parents=True, exist_ok=True)
            test_path.parent.mkdir(parents=True, exist_ok=True)

            base_path.write_text(
                "package org.example; public class BaseFoo { public void target(String value) {} }",
                encoding="utf-8",
            )
            focal_path.write_text(
                "package org.example; public class Foo extends BaseFoo {}",
                encoding="utf-8",
            )
            test_path.write_text(
                (
                    "package org.example; "
                    "public class FooTest { "
                    "private Foo foo = new Foo(); "
                    "public void testInheritedTarget() { foo.target(\"abc\"); } "
                    "}"
                ),
                encoding="utf-8",
            )

            label = {
                "test_class": {"identifier": "FooTest", "file": test_rel},
                "test_case": {
                    "identifier": "testInheritedTarget",
                    "class_method_signature": "FooTest.testInheritedTarget()",
                    "invocations": [],
                },
                "focal_class": {
                    "identifier": "Foo",
                    "file": focal_rel,
                    "methods": [{"identifier": "target"}],
                },
                "focal_method": {
                    "identifier": "target",
                    "class_method_signature": "Foo.target(String value)",
                    "modifiers": "public",
                    "body": "public void target(String value) {}",
                },
                "repository": {"repo_id": 1, "url": "https://example.com/repo"},
            }
            (labels_dir / "1_1.json").write_text(json.dumps(label), encoding="utf-8")

            records, _ = generate_mapping_records(str(labels_dir), repo_base=str(root / "repos"))
            self.assertEqual(1, len(records))
            self.assertEqual("Foo.target(String)", records[0].predicted_focal_signature)
            self.assertTrue(records[0].is_correct)

    def test_mapping_call_graph_cycle_guard_still_finds_focal_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            labels_dir = root / "Classes2Test"
            repo_root = root / "repos" / "1"
            labels_dir.mkdir(parents=True, exist_ok=True)

            focal_rel = "src/main/java/org/example/Foo.java"
            test_rel = "src/test/java/org/example/FooTest.java"
            focal_path = repo_root / focal_rel
            test_path = repo_root / test_rel
            focal_path.parent.mkdir(parents=True, exist_ok=True)
            test_path.parent.mkdir(parents=True, exist_ok=True)

            focal_path.write_text(
                "package org.example; public class Foo { public void target() {} }",
                encoding="utf-8",
            )
            test_path.write_text(
                (
                    "package org.example; "
                    "public class FooTest { "
                    "private Foo foo = new Foo(); "
                    "public void testCycle() { helperA(); } "
                    "private void helperA() { helperB(); } "
                    "private void helperB() { foo.target(); helperA(); } "
                    "}"
                ),
                encoding="utf-8",
            )

            label = {
                "test_class": {"identifier": "FooTest", "file": test_rel},
                "test_case": {
                    "identifier": "testCycle",
                    "class_method_signature": "FooTest.testCycle()",
                    "invocations": [],
                },
                "focal_class": {
                    "identifier": "Foo",
                    "file": focal_rel,
                    "methods": [{"identifier": "target"}],
                },
                "focal_method": {
                    "identifier": "target",
                    "class_method_signature": "Foo.target()",
                    "modifiers": "public",
                    "body": "public void target() {}",
                },
                "repository": {"repo_id": 1, "url": "https://example.com/repo"},
            }
            (labels_dir / "1_1.json").write_text(json.dumps(label), encoding="utf-8")

            records, _ = generate_mapping_records(str(labels_dir), repo_base=str(root / "repos"))
            self.assertEqual(1, len(records))
            self.assertEqual("Foo.target()", records[0].predicted_focal_signature)
            self.assertTrue(records[0].is_correct)

    def test_mapping_canonicalizes_delegate_overload_to_wrapper_signature(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            labels_dir = root / "Classes2Test"
            repo_root = root / "repos" / "1"
            labels_dir.mkdir(parents=True, exist_ok=True)

            focal_rel = "src/main/java/org/example/Foo.java"
            test_rel = "src/test/java/org/example/FooTest.java"
            focal_path = repo_root / focal_rel
            test_path = repo_root / test_rel
            focal_path.parent.mkdir(parents=True, exist_ok=True)
            test_path.parent.mkdir(parents=True, exist_ok=True)

            focal_path.write_text(
                (
                    "package org.example; "
                    "public class Foo { "
                    "public int target(String input) { return target(input, false); } "
                    "public int target(String input, boolean strict) { return 1; } "
                    "}"
                ),
                encoding="utf-8",
            )
            test_path.write_text(
                (
                    "package org.example; "
                    "public class FooTest { "
                    "private Foo foo = new Foo(); "
                    "public void testCanonicalizedWrapper() { foo.target(\"abc\", true); } "
                    "}"
                ),
                encoding="utf-8",
            )

            label = {
                "test_class": {"identifier": "FooTest", "file": test_rel},
                "test_case": {
                    "identifier": "testCanonicalizedWrapper",
                    "class_method_signature": "FooTest.testCanonicalizedWrapper()",
                    "invocations": [],
                },
                "focal_class": {
                    "identifier": "Foo",
                    "file": focal_rel,
                    "methods": [{"identifier": "target"}],
                },
                "focal_method": {
                    "identifier": "target",
                    "class_method_signature": "Foo.target(String input)",
                    "modifiers": "public",
                    "body": "public int target(String input) { return target(input, false); }",
                },
                "repository": {"repo_id": 1, "url": "https://example.com/repo"},
            }
            (labels_dir / "1_1.json").write_text(json.dumps(label), encoding="utf-8")

            records, _ = generate_mapping_records(str(labels_dir), repo_base=str(root / "repos"))
            self.assertEqual(1, len(records))
            self.assertEqual("Foo.target(String)", records[0].predicted_focal_signature)
            self.assertTrue(records[0].is_correct)


if __name__ == "__main__":
    unittest.main()
