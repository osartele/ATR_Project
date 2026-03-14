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
    prewarm_runtime_bootstrap,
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
        self.assertIn("atsync.runtime=1", cmd)
        self.assertIn("mvn -q test -DskipITs", cmd[-1])

    def test_run_command_passes_docker_config_env_when_set(self) -> None:
        config = RuntimeConfig(docker_config_dir="C:/tmp/docker-config")
        with mock.patch("subprocess.run") as mocked_run:
            mocked_run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            config.run_command(["docker", "version"], timeout_seconds=10)
        called_env = mocked_run.call_args.kwargs["env"]
        self.assertEqual("C:/tmp/docker-config", called_env["DOCKER_CONFIG"])

    def test_build_maven_test_command_includes_maven_cache_mount_when_provided(self) -> None:
        config = RuntimeConfig()
        with mock.patch.object(RuntimeConfig, "resolve_docker_executable", return_value="docker"):
            cmd = config.build_maven_test_command(
                "test -DskipITs",
                "C:/repo",
                host_maven_cache_dir="C:/m2cache",
            )
        self.assertIn("C:/m2cache:/root/.m2", cmd)

    def test_build_maven_test_command_includes_container_env_when_provided(self) -> None:
        config = RuntimeConfig()
        with mock.patch.object(RuntimeConfig, "resolve_docker_executable", return_value="docker"):
            cmd = config.build_maven_test_command(
                "test -DskipITs",
                "C:/repo",
                container_env={"AWS_REGION": "us-east-1"},
            )
        self.assertIn("AWS_REGION=us-east-1", cmd)

    def test_container_environment_defaults_region(self) -> None:
        config = RuntimeConfig(default_aws_region="us-west-2")
        with mock.patch.dict("os.environ", {}, clear=True):
            env_vars = config.container_environment()
        self.assertEqual("us-west-2", env_vars["AWS_REGION"])
        self.assertEqual("us-west-2", env_vars["AWS_DEFAULT_REGION"])
        self.assertEqual("true", env_vars["AWS_EC2_METADATA_DISABLED"])

    def test_cleanup_runtime_containers_removes_labeled_ids(self) -> None:
        config = RuntimeConfig()
        side_effect = [
            subprocess.CompletedProcess(args=["docker"], returncode=0, stdout="abc123\nxyz456\n", stderr=""),
            subprocess.CompletedProcess(args=["docker"], returncode=0, stdout="abc123\n", stderr=""),
            subprocess.CompletedProcess(args=["docker"], returncode=0, stdout="xyz456\n", stderr=""),
        ]
        with (
            mock.patch.object(RuntimeConfig, "resolve_docker_executable", return_value="docker"),
            mock.patch.object(RuntimeConfig, "run_command", side_effect=side_effect),
        ):
            summary = config.cleanup_runtime_containers()
        self.assertEqual("ok", summary["status"])
        self.assertEqual(2, summary["found_count"])
        self.assertEqual(["abc123", "xyz456"], summary["removed_ids"])
        self.assertEqual([], summary["failed_ids"])

    def test_cleanup_runtime_containers_returns_error_on_listing_failure(self) -> None:
        config = RuntimeConfig()
        with (
            mock.patch.object(RuntimeConfig, "resolve_docker_executable", return_value="docker"),
            mock.patch.object(
                RuntimeConfig,
                "run_command",
                return_value=subprocess.CompletedProcess(args=["docker"], returncode=1, stdout="", stderr="boom"),
            ),
        ):
            summary = config.cleanup_runtime_containers()
        self.assertEqual("error", summary["status"])
        self.assertEqual(0, summary["found_count"])

    def test_resolve_maven_cache_dir_defaults_under_workspace(self) -> None:
        config = RuntimeConfig()
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = config.resolve_maven_cache_dir(tmp)
        self.assertIn("artifacts", str(cache_dir))
        self.assertIn("maven-cache", str(cache_dir))

    def test_resolve_bootstrap_marker_dir_defaults_under_workspace(self) -> None:
        config = RuntimeConfig()
        with tempfile.TemporaryDirectory() as tmp:
            marker_dir = config.resolve_bootstrap_marker_dir(tmp)
        self.assertIn("artifacts", str(marker_dir))
        self.assertIn("bootstrap-markers", str(marker_dir))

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
            with (
                mock.patch.object(RuntimeConfig, "resolve_docker_executable", return_value="docker"),
                mock.patch.object(
                    RuntimeConfig,
                    "cleanup_runtime_containers",
                    return_value={"status": "ok", "found_count": 0, "removed_ids": [], "failed_ids": []},
                ),
                mock.patch.object(
                    RuntimeConfig,
                    "run_command",
                    return_value=subprocess.CompletedProcess(args=["docker"], returncode=1, stdout="", stderr="fail"),
                ) as mocked_run,
            ):
                result = run_real_measurements(
                    scenario=scenario,
                    runtime_config=config,
                    host_workspace=tmp,
                    timeout_seconds=10,
                )
        self.assertEqual(2, mocked_run.call_count)
        command = " ".join(result.details["test_and_jacoco_command"])
        self.assertIn("-am", command)
        self.assertIn("-Dmaven.test.failure.ignore=true", command)
        self.assertEqual(125, result.details["pit_exit_code"])

    def test_run_real_measurements_clears_stale_surefire_reports(self) -> None:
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
            module_root = Path(tmp) / "repos" / "42949039" / "herd-code" / "herd-service"
            stale_reports = module_root / "target" / "surefire-reports"
            stale_reports.mkdir(parents=True, exist_ok=True)
            (stale_reports / "TEST-org.example.OtherTest.xml").write_text(
                "<testsuite tests='1' failures='1' errors='0' skipped='0'>"
                "<testcase classname='org.example.OtherTest' name='testOther'><failure/></testcase>"
                "</testsuite>",
                encoding="utf-8",
            )

            config = RuntimeConfig()
            calls = [
                subprocess.CompletedProcess(args=["docker"], returncode=1, stdout="", stderr="bootstrap fail"),
                subprocess.CompletedProcess(args=["docker"], returncode=124, stdout="", stderr="timeout"),
            ]
            with (
                mock.patch.object(RuntimeConfig, "resolve_docker_executable", return_value="docker"),
                mock.patch.object(
                    RuntimeConfig,
                    "cleanup_runtime_containers",
                    return_value={"status": "ok", "found_count": 0, "removed_ids": [], "failed_ids": []},
                ),
                mock.patch.object(RuntimeConfig, "run_command", side_effect=calls),
            ):
                result = run_real_measurements(
                    scenario=scenario,
                    runtime_config=config,
                    host_workspace=tmp,
                    timeout_seconds=10,
                )

        self.assertEqual([], result.unimpacted_failures)
        self.assertEqual(0, result.details["surefire_summary"]["tests"])

    def test_run_real_measurements_marks_tools_jar_pit_error_as_skipped(self) -> None:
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
            module_root = Path(tmp) / "repos" / "42949039" / "herd-code" / "herd-service"
            config = RuntimeConfig()

            def _side_effect(command: list[str], timeout_seconds: int) -> subprocess.CompletedProcess[str]:
                command_text = " ".join(command)
                if "install" in command_text:
                    return subprocess.CompletedProcess(args=command, returncode=0, stdout="", stderr="")
                if "jacoco-maven-plugin:report" in command_text:
                    report_dir = module_root / "target" / "surefire-reports"
                    report_dir.mkdir(parents=True, exist_ok=True)
                    (report_dir / "TEST-org.example.FooTest.xml").write_text(
                        "<testsuite tests='1' failures='0' errors='0' skipped='0'>"
                        "<testcase classname='org.example.FooTest' name='testBar'/>"
                        "</testsuite>",
                        encoding="utf-8",
                    )
                    return subprocess.CompletedProcess(args=command, returncode=0, stdout="", stderr="")
                return subprocess.CompletedProcess(
                    args=command,
                    returncode=1,
                    stdout="",
                    stderr="Could not find artifact jdk.tools:jdk.tools:jar:1.6",
                )

            with (
                mock.patch.object(RuntimeConfig, "resolve_docker_executable", return_value="docker"),
                mock.patch.object(
                    RuntimeConfig,
                    "cleanup_runtime_containers",
                    return_value={"status": "ok", "found_count": 0, "removed_ids": [], "failed_ids": []},
                ),
                mock.patch.object(RuntimeConfig, "run_command", side_effect=_side_effect),
            ):
                result = run_real_measurements(
                    scenario=scenario,
                    runtime_config=config,
                    host_workspace=tmp,
                    timeout_seconds=10,
                )

        self.assertEqual(125, result.details["pit_exit_code"])
        self.assertIn("tools.jar", result.details["pit_stderr_tail"])

    def test_prewarm_runtime_bootstrap_creates_marker_on_success(self) -> None:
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
            config = RuntimeConfig()
            with (
                mock.patch.object(RuntimeConfig, "resolve_docker_executable", return_value="docker"),
                mock.patch.object(
                    RuntimeConfig,
                    "cleanup_runtime_containers",
                    return_value={"status": "ok", "found_count": 0, "removed_ids": [], "failed_ids": []},
                ),
                mock.patch.object(
                    RuntimeConfig,
                    "run_command",
                    return_value=subprocess.CompletedProcess(args=["docker"], returncode=0, stdout="", stderr=""),
                ),
            ):
                payload = prewarm_runtime_bootstrap(
                    scenario=scenario,
                    runtime_config=config,
                    host_workspace=tmp,
                    timeout_seconds=20,
                )

            marker_path = Path(payload["bootstrap_marker_file"])
            self.assertTrue(marker_path.exists())
            self.assertEqual(0, payload["bootstrap_exit_code"])
            self.assertFalse(payload["bootstrap_cache_hit"])

    def test_prewarm_runtime_bootstrap_uses_existing_marker(self) -> None:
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
            config = RuntimeConfig()
            marker_dir = config.resolve_bootstrap_marker_dir(tmp)
            marker = marker_dir / "42949039__herd-code_herd-service__maven_3.9.9-eclipse-temurin-8.ok"
            marker.write_text("ok\n", encoding="utf-8")
            with (
                mock.patch.object(
                    RuntimeConfig,
                    "cleanup_runtime_containers",
                    return_value={"status": "ok", "found_count": 0, "removed_ids": [], "failed_ids": []},
                ),
                mock.patch.object(RuntimeConfig, "run_command") as mocked_run,
            ):
                payload = prewarm_runtime_bootstrap(
                    scenario=scenario,
                    runtime_config=config,
                    host_workspace=tmp,
                    timeout_seconds=20,
                )
            mocked_run.assert_not_called()
            self.assertEqual(0, payload["bootstrap_exit_code"])
            self.assertTrue(payload["bootstrap_cache_hit"])


if __name__ == "__main__":
    unittest.main()
