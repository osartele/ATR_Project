from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from atsync.models import EvolutionFamily, ScenarioSpec, ValidityStatus
from atsync.runtime import (
    RuntimeConfig,
    classify_failures,
    infer_module_from_java_file,
    infer_repo_id_from_pair_id,
    parse_jacoco_line_coverage,
    parse_pit_kill_ratio,
    parse_surefire_summary,
    run_real_measurements,
    test_selector_from_signature,
)


class RuntimeTests(unittest.TestCase):
    def test_build_maven_test_command(self) -> None:
        config = RuntimeConfig()
        with mock.patch.object(RuntimeConfig, "resolve_docker_executable", return_value="docker"):
            cmd = config.build_maven_test_command("test -DskipITs", "C:/repo")
        self.assertEqual("docker", cmd[0])
        self.assertIn("maven:3.9.9-eclipse-temurin-8", cmd)
        self.assertIn("mvn -q test -DskipITs", cmd[-1])

    def test_run_command_passes_docker_config_env_when_set(self) -> None:
        config = RuntimeConfig(docker_config_dir="C:/tmp/docker-config")
        with mock.patch("subprocess.run") as mocked_run:
            mocked_run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            config.run_command(["docker", "version"], timeout_seconds=10)
        called_env = mocked_run.call_args.kwargs["env"]
        self.assertEqual("C:/tmp/docker-config", called_env["DOCKER_CONFIG"])

    def test_run_command_converts_timeout_into_result(self) -> None:
        config = RuntimeConfig()
        timeout_error = subprocess.TimeoutExpired(cmd=["docker", "run"], timeout=5, output="partial", stderr="err")
        with mock.patch("subprocess.run", side_effect=timeout_error):
            result = config.run_command(["docker", "run"], timeout_seconds=5)
        self.assertEqual(124, result.returncode)
        self.assertIn("TIMEOUT", result.stderr)

    def test_infer_repo_id_from_pair_id(self) -> None:
        self.assertEqual("42949039", infer_repo_id_from_pair_id("42949039_429"))
        self.assertEqual("pair-without-separator", infer_repo_id_from_pair_id("pair-without-separator"))

    def test_infer_module_from_java_file(self) -> None:
        self.assertEqual("junit", infer_module_from_java_file("junit/src/main/java/org/Foo.java"))
        self.assertEqual(".", infer_module_from_java_file("src/main/java/org/Foo.java"))
        self.assertEqual(".", infer_module_from_java_file("Foo.java"))

    def test_test_selector_from_signature(self) -> None:
        class_name, method_name = test_selector_from_signature("org.example.FooTest.testBar()")
        self.assertEqual("org.example.FooTest", class_name)
        self.assertEqual("testBar", method_name)

    def test_classify_failures_matches_full_and_short_names(self) -> None:
        failures = [
            "org.example.FooTest.testOne",
            "org.example.BarTest.testTwo",
        ]
        impacted_tests = [
            "org.example.FooTest.testOne()",
        ]
        impacted, unimpacted = classify_failures(failures, impacted_tests)
        self.assertEqual(["org.example.FooTest.testOne"], impacted)
        self.assertEqual(["org.example.BarTest.testTwo"], unimpacted)

    def test_parse_surefire_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = (
                '<testsuite tests="2" failures="1" errors="0" skipped="0">'
                "<testcase classname='x.A' name='t1'/>"
                "<testcase classname='x.A' name='t2'><failure/></testcase>"
                "</testsuite>"
            )
            with open(f"{tmp}/TEST-x.A.xml", "w", encoding="utf-8") as handle:
                handle.write(report)
            summary = parse_surefire_summary(tmp)
        self.assertEqual({"tests": 2, "failures": 1, "errors": 0, "skipped": 0}, summary)

    def test_parse_jacoco_line_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = (
                "<report>"
                "<counter type='LINE' missed='1' covered='3'/>"
                "</report>"
            )
            path = f"{tmp}/jacoco.xml"
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(report)
            ratio = parse_jacoco_line_coverage(path)
        self.assertEqual(0.75, ratio)

    def test_parse_pit_kill_ratio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report_dir = Path(tmp) / "202603131000"
            report_dir.mkdir(parents=True, exist_ok=True)
            with (report_dir / "mutations.xml").open("w", encoding="utf-8") as handle:
                handle.write(
                    "<mutations>"
                    "<mutation status='KILLED' detected='true'/>"
                    "<mutation status='SURVIVED' detected='false'/>"
                    "<mutation status='NO_COVERAGE' detected='false'/>"
                    "</mutations>"
                )
            ratio = parse_pit_kill_ratio(tmp)
        self.assertEqual(0.5, ratio)

    def test_run_real_measurements_skips_pit_when_test_phase_fails(self) -> None:
        scenario = ScenarioSpec(
            scenario_id="SCN-42949039_429",
            pair_id="42949039_429",
            focal_signature="org.example.Foo.bar()",
            test_signature="org.example.FooTest.testBar()",
            focal_file="herd-code/herd-service/src/main/java/org/example/Foo.java",
            test_file="herd-code/herd-service/src/test/java/org/example/FooTest.java",
            evolution_family=EvolutionFamily.API_TYPE,
            operator_id="TYPE_WIDEN_WRAP",
            operator_contract_id="contract.type_widen_wrap.v1",
            changed_files=[],
            impacted_tests=["org.example.FooTest.testBar()"],
            validity_status=ValidityStatus.PENDING,
            invalid_reason="",
            gate_results={},
        )
        with tempfile.TemporaryDirectory() as tmp:
            repos_root = Path(tmp) / "repos" / "42949039"
            repos_root.mkdir(parents=True, exist_ok=True)
            config = RuntimeConfig()
            with mock.patch.object(
                RuntimeConfig,
                "run_command",
                return_value=subprocess.CompletedProcess(args=["docker"], returncode=1, stdout="", stderr="fail"),
            ) as mocked_run:
                result = run_real_measurements(
                    scenario=scenario,
                    runtime_config=config,
                    host_workspace=tmp,
                    timeout_seconds=10,
                )
        self.assertEqual(1, mocked_run.call_count)
        self.assertEqual(125, result.details["pit_exit_code"])


if __name__ == "__main__":
    unittest.main()
