from __future__ import annotations

import unittest

from atsync.banlist import contains_direct_predicate_flip, ensure_not_banned_operator
from atsync.constants import ALLOWED_OPERATORS_BY_FAMILY
from atsync.models import LabelPair
from atsync.operators import get_operator_catalog


class OperatorCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = get_operator_catalog()
        self.sample_pair = LabelPair(
            pair_id="sample_1",
            repository_id=1,
            repository_url="https://example.com/repo",
            focal_class="SampleHelper",
            focal_file="src/main/SampleHelper.java",
            focal_method="doWork",
            focal_signature="SampleHelper.doWork(String input)",
            test_class="SampleHelperTest",
            test_file="src/test/SampleHelperTest.java",
            test_case="testDoWork",
            test_signature="SampleHelperTest.testDoWork()",
            test_invocations=["setUp", "doWork", "assertEquals"],
            focal_methods=["doWork", "other"],
            focal_modifiers="public",
            focal_method_body="public String doWork(String input) { if (input == null) { throw new IllegalArgumentException(); } return input; }",
        )

    def test_catalog_contains_all_allowed_operators(self) -> None:
        expected = {operator_id for ids in ALLOWED_OPERATORS_BY_FAMILY.values() for operator_id in ids}
        self.assertEqual(expected, set(self.catalog.keys()))

    def test_catalog_rejects_banned_operator(self) -> None:
        with self.assertRaises(ValueError):
            ensure_not_banned_operator("BEHAVIOR_BOUNDARY_SHIFT")

    def test_all_applicability_functions_return_bool(self) -> None:
        for definition in self.catalog.values():
            result = definition.is_applicable(self.sample_pair)
            self.assertIsInstance(result, bool, msg=f"applicability returned non-bool for {definition.operator_id}")

    def test_predicate_flip_detector_flags_disallowed_diff(self) -> None:
        diff = """
- if (x >= 10) {
+ if (x > 10) {
"""
        self.assertTrue(contains_direct_predicate_flip(diff))

    def test_predicate_flip_detector_ignores_non_flip_diff(self) -> None:
        diff = """
- callOldApi(a, b);
+ callNewApi(a, b, c);
"""
        self.assertFalse(contains_direct_predicate_flip(diff))


if __name__ == "__main__":
    unittest.main()
