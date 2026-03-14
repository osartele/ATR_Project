from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from atsync.evolution_apply import apply_evolution, resolve_focal_source_path
from atsync.models import EvolutionFamily, ScenarioSpec, SyncApproach, ValidityStatus


def _scenario(operator_id: str = "ERROR_METADATA_ENRICHMENT", focal_signature: str = "org.example.Foo.bar()") -> ScenarioSpec:
    return ScenarioSpec(
        scenario_id="SCN-42949039_1",
        pair_id="42949039_1",
        focal_signature=focal_signature,
        test_signature="org.example.FooTest.testBar()",
        focal_file="module/src/main/java/org/example/Foo.java",
        test_file="module/src/test/java/org/example/FooTest.java",
        evolution_family=EvolutionFamily.API_TYPE,
        operator_id=operator_id,
        operator_contract_id=f"contract.{operator_id.lower()}.v1",
        changed_files=["module/src/main/java/org/example/Foo.java"],
        impacted_tests=["org.example.FooTest.testBar()"],
        validity_status=ValidityStatus.PENDING,
        invalid_reason="",
        gate_results={},
    )


class EvolutionApplyTests(unittest.TestCase):
    def test_apply_evolution_inserts_operator_semantic_transform(self) -> None:
        scenario = _scenario()
        with tempfile.TemporaryDirectory() as tmp:
            focal = resolve_focal_source_path(scenario, tmp)
            focal.parent.mkdir(parents=True, exist_ok=True)
            focal.write_text(
                "package org.example;\n"
                "public class Foo {\n"
                "    public void bar() {\n"
                "        System.out.println(\"x\");\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )

            result = apply_evolution(
                scenario=scenario,
                approach=SyncApproach.REGENERATIVE,
                runtime_workspace=tmp,
            )
            updated = focal.read_text(encoding="utf-8")

        self.assertEqual("applied", result["status"])
        self.assertTrue(result["materialized"])
        self.assertIn("ATSYNC_EVOLUTION_APPLIED", updated)
        self.assertIn("_atsyncErrorMetadata", updated)
        self.assertIn('_atsyncErrorMetadata.put("operator", "ERROR_METADATA_ENRICHMENT");', updated)
        self.assertEqual([], result["parameter_names"])

    def test_apply_evolution_is_idempotent_for_same_scenario_and_approach(self) -> None:
        scenario = _scenario()
        with tempfile.TemporaryDirectory() as tmp:
            focal = resolve_focal_source_path(scenario, tmp)
            focal.parent.mkdir(parents=True, exist_ok=True)
            focal.write_text(
                "package org.example;\n"
                "public class Foo {\n"
                "    public void bar() {\n"
                "        System.out.println(\"x\");\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )

            first = apply_evolution(
                scenario=scenario,
                approach=SyncApproach.REGENERATIVE,
                runtime_workspace=tmp,
            )
            second = apply_evolution(
                scenario=scenario,
                approach=SyncApproach.REGENERATIVE,
                runtime_workspace=tmp,
            )

        self.assertEqual("applied", first["status"])
        self.assertEqual("already_applied", second["status"])
        self.assertTrue(second["materialized"])

    def test_apply_evolution_type_widen_wrap_uses_parameter_names(self) -> None:
        scenario = _scenario(
            operator_id="TYPE_WIDEN_WRAP",
            focal_signature="org.example.Foo.bar(String input, Integer count)",
        )
        with tempfile.TemporaryDirectory() as tmp:
            focal = resolve_focal_source_path(scenario, tmp)
            focal.parent.mkdir(parents=True, exist_ok=True)
            focal.write_text(
                "package org.example;\n"
                "public class Foo {\n"
                "    public void bar(String input, Integer count) {\n"
                "        System.out.println(input + count);\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )

            result = apply_evolution(
                scenario=scenario,
                approach=SyncApproach.REGENERATIVE,
                runtime_workspace=tmp,
            )
            updated = focal.read_text(encoding="utf-8")

        self.assertEqual("applied", result["status"])
        self.assertEqual(["input", "count"], result["parameter_names"])
        self.assertIn('_atsyncWrappedArgs.put("arg0", input);', updated)
        self.assertIn('_atsyncWrappedArgs.put("arg1", count);', updated)

    def test_apply_evolution_returns_method_not_found(self) -> None:
        scenario = _scenario()
        with tempfile.TemporaryDirectory() as tmp:
            focal = resolve_focal_source_path(scenario, tmp)
            focal.parent.mkdir(parents=True, exist_ok=True)
            focal.write_text(
                "package org.example;\n"
                "public class Foo {\n"
                "    public void other() {}\n"
                "}\n",
                encoding="utf-8",
            )

            result = apply_evolution(
                scenario=scenario,
                approach=SyncApproach.HEALING,
                runtime_workspace=tmp,
            )

        self.assertEqual("method_not_found", result["status"])
        self.assertFalse(result["materialized"])


if __name__ == "__main__":
    unittest.main()
