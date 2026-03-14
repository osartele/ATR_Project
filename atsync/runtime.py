from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from .gates import parse_surefire_failures
from .models import ScenarioSpec


@dataclass(frozen=True)
class RuntimeConfig:
    image: str = "maven:3.9.9-eclipse-temurin-8"
    pit_image: str = "maven:3.9.9-eclipse-temurin-8"
    default_workdir: str = "/workspace/repos/42949039"
    docker_executable_hint: str = r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"
    docker_config_dir: str | None = None
    maven_cache_dir: str | None = None
    bootstrap_marker_dir: str | None = None
    bootstrap_timeout_seconds: int = 1800
    default_aws_region: str = "us-east-1"

    def resolve_docker_executable(self) -> str:
        path_docker = shutil.which("docker")
        if path_docker:
            return path_docker

        hinted = Path(self.docker_executable_hint)
        if hinted.exists():
            return str(hinted)

        raise FileNotFoundError(
            "docker executable not found in PATH and default Docker Desktop path is missing."
        )

    def build_maven_test_command(
        self,
        maven_args: str,
        host_workspace: str,
        container_workdir: str | None = None,
        image_override: str | None = None,
        host_maven_cache_dir: str | None = None,
        container_env: dict[str, str] | None = None,
    ) -> list[str]:
        """
        Returns a docker command that runs Maven with Java 8 in a pinned image.
        """
        workspace_hash = hashlib.sha256(Path(host_workspace).resolve().as_posix().encode("utf-8")).hexdigest()[:16]
        command = [
            self.resolve_docker_executable(),
            "run",
            "--rm",
            "--label",
            "atsync.runtime=1",
            "--label",
            f"atsync.workspace={workspace_hash}",
            "-v",
            f"{host_workspace}:/workspace",
        ]
        if host_maven_cache_dir:
            command.extend(["-v", f"{host_maven_cache_dir}:/root/.m2"])
        if container_env:
            for key, value in sorted(container_env.items()):
                command.extend(["-e", f"{key}={value}"])
        command.extend(
            [
                "-w",
                container_workdir or self.default_workdir,
                image_override or self.image,
                "bash",
                "-lc",
                f"mvn -q {maven_args}",
            ]
        )
        return command

    def resolve_maven_cache_dir(self, host_workspace: str | Path) -> Path:
        if self.maven_cache_dir:
            cache_dir = Path(self.maven_cache_dir)
        else:
            cache_dir = Path(host_workspace) / "artifacts" / "maven-cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        return cache_dir.resolve()

    def resolve_bootstrap_marker_dir(self, host_workspace: str | Path) -> Path:
        if self.bootstrap_marker_dir:
            marker_dir = Path(self.bootstrap_marker_dir)
        else:
            marker_dir = Path(host_workspace) / "artifacts" / "bootstrap-markers"
        marker_dir.mkdir(parents=True, exist_ok=True)
        return marker_dir.resolve()

    def container_environment(self) -> dict[str, str]:
        region = (
            os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
            or self.default_aws_region
        )
        return {
            "AWS_REGION": region,
            "AWS_DEFAULT_REGION": region,
            "AWS_EC2_METADATA_DISABLED": "true",
        }

    def cleanup_runtime_containers(self) -> dict[str, Any]:
        docker_executable = self.resolve_docker_executable()
        list_cmd = [
            docker_executable,
            "ps",
            "-aq",
            "--filter",
            "label=atsync.runtime=1",
        ]
        listed = self.run_command(list_cmd, timeout_seconds=30)
        if listed.returncode != 0:
            return {
                "status": "error",
                "found_count": 0,
                "removed_ids": [],
                "failed_ids": [],
                "list_exit_code": int(listed.returncode),
                "list_stderr_tail": _tail(listed.stderr or "", 2000),
            }

        ids = [line.strip() for line in (listed.stdout or "").splitlines() if line.strip()]
        removed_ids: list[str] = []
        failed_ids: list[str] = []
        for container_id in ids:
            rm_cmd = [docker_executable, "rm", "-f", container_id]
            removed = self.run_command(rm_cmd, timeout_seconds=60)
            if removed.returncode == 0:
                removed_ids.append(container_id)
            else:
                failed_ids.append(container_id)

        status = "ok" if not failed_ids else "partial"
        return {
            "status": status,
            "found_count": len(ids),
            "removed_ids": removed_ids,
            "failed_ids": failed_ids,
            "list_exit_code": int(listed.returncode),
            "list_stderr_tail": _tail(listed.stderr or "", 2000),
        }

    def run_command(self, command: Sequence[str], timeout_seconds: int = 1800) -> subprocess.CompletedProcess[str]:
        env = None
        if self.docker_config_dir:
            env = dict(os.environ)
            env["DOCKER_CONFIG"] = self.docker_config_dir
        cmd = list(command)
        try:
            return subprocess.run(
                cmd,
                text=True,
                capture_output=True,
                timeout=timeout_seconds,
                check=False,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=124,
                stdout=(exc.stdout or ""),
                stderr=(exc.stderr or "") + f"\nTIMEOUT: command exceeded {timeout_seconds} seconds.",
            )


@dataclass(frozen=True)
class RealRuntimeResult:
    compile_exit_code: int
    impacted_failures: list[str]
    unimpacted_failures: list[str]
    pass_rate: float
    jacoco_delta: float
    pit_delta: float
    details: dict[str, Any]


@dataclass(frozen=True)
class BootstrapExecution:
    repo_id: str
    module_path: str
    container_workdir: str
    maven_cache_dir: Path
    marker_file: Path
    cache_hit: bool
    command: list[str]
    process: subprocess.CompletedProcess[str]
    container_env: dict[str, str]
    container_cleanup: dict[str, Any]


def infer_repo_id_from_pair_id(pair_id: str) -> str:
    if "_" in pair_id:
        return pair_id.split("_", 1)[0]
    return pair_id


def infer_module_from_java_file(java_file: str) -> str:
    normalized = java_file.replace("\\", "/").strip("/")
    parts = normalized.split("/")
    if "src" in parts:
        src_index = parts.index("src")
        if src_index == 0:
            return "."
        return "/".join(parts[:src_index])
    if len(parts) > 1:
        return "/".join(parts[:-1])
    return "."


def test_selector_from_signature(test_signature: str) -> tuple[str, str]:
    lparen = test_signature.find("(")
    prefix = test_signature[:lparen] if lparen >= 0 else test_signature
    dot = prefix.rfind(".")
    if dot < 0:
        raise ValueError(f"Invalid test signature: {test_signature}")
    class_name = prefix[:dot]
    method_name = prefix[dot + 1 :]
    return class_name, method_name


def parse_surefire_summary(report_dir: str | Path) -> dict[str, int]:
    directory = Path(report_dir)
    if not directory.exists():
        return {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}

    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for xml_file in sorted(directory.glob("TEST-*.xml")):
        try:
            tree = ET.parse(xml_file)
        except ET.ParseError:
            continue
        root = tree.getroot()
        for key in totals:
            value = root.attrib.get(key, "0")
            if value.isdigit():
                totals[key] += int(value)
    return totals


def parse_jacoco_line_coverage(jacoco_xml_path: str | Path) -> float:
    path = Path(jacoco_xml_path)
    if not path.exists():
        return 0.0
    try:
        tree = ET.parse(path)
    except ET.ParseError:
        return 0.0

    root = tree.getroot()
    for counter in root.findall("counter"):
        if counter.attrib.get("type") == "LINE":
            covered = int(counter.attrib.get("covered", "0"))
            missed = int(counter.attrib.get("missed", "0"))
            total = covered + missed
            if total <= 0:
                return 0.0
            return round(covered / float(total), 6)
    return 0.0


def parse_pit_kill_ratio(pit_reports_dir: str | Path) -> float:
    report_root = Path(pit_reports_dir)
    if not report_root.exists():
        return 0.0

    mutation_files = sorted(report_root.glob("**/mutations.xml"), key=lambda path: path.stat().st_mtime, reverse=True)
    if not mutation_files:
        return 0.0

    try:
        tree = ET.parse(mutation_files[0])
    except ET.ParseError:
        return 0.0

    root = tree.getroot()
    total = 0
    killed = 0
    for mutation in root.findall("mutation"):
        status = (mutation.attrib.get("status") or "").upper()
        detected = mutation.attrib.get("detected")
        if status in {"NO_COVERAGE", "TIMED_OUT", "NON_VIABLE", "MEMORY_ERROR", "RUN_ERROR"}:
            continue
        total += 1
        if status in {"KILLED"} or detected == "true":
            killed += 1

    if total <= 0:
        return 0.0
    return round(killed / float(total), 6)


def _normalize_test_id(test_id: str) -> str:
    trimmed = test_id.strip()
    lparen = trimmed.find("(")
    if lparen >= 0:
        trimmed = trimmed[:lparen]
    return trimmed


def _split_failure_id(failure: str) -> tuple[str, str]:
    dot = failure.rfind(".")
    if dot < 0:
        return failure, ""
    return failure[:dot], failure[dot + 1 :]


def _tail(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return text[-limit:]


def _slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("_")


def _remove_if_exists(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    elif path.exists():
        path.unlink()


def _reset_measurement_artifacts(module_host_root: Path) -> None:
    _remove_if_exists(module_host_root / "target" / "surefire-reports")
    _remove_if_exists(module_host_root / "target" / "site" / "jacoco")
    _remove_if_exists(module_host_root / "target" / "pit-reports")


def _run_bootstrap_install(
    scenario: ScenarioSpec,
    runtime_config: RuntimeConfig,
    workspace: Path,
    timeout_seconds: int,
) -> BootstrapExecution:
    cleanup_summary = runtime_config.cleanup_runtime_containers()
    repo_id = infer_repo_id_from_pair_id(scenario.pair_id)
    module_path = infer_module_from_java_file(scenario.focal_file)
    container_workdir = f"/workspace/repos/{repo_id}"

    maven_cache_dir = runtime_config.resolve_maven_cache_dir(workspace)
    marker_dir = runtime_config.resolve_bootstrap_marker_dir(workspace)
    marker_file = marker_dir / f"{_slug(repo_id)}__{_slug(module_path)}__{_slug(runtime_config.image)}.ok"
    container_env = runtime_config.container_environment()

    bootstrap_args = (
        f'-T 1C -pl "{module_path}" -am '
        "-DskipTests -DskipITs -DfailIfNoTests=false -Dmaven.javadoc.skip=true install"
    )
    bootstrap_cmd = runtime_config.build_maven_test_command(
        maven_args=bootstrap_args,
        host_workspace=str(workspace),
        container_workdir=container_workdir,
        host_maven_cache_dir=str(maven_cache_dir),
        container_env=container_env,
    )

    cache_hit = marker_file.exists()
    if cache_hit:
        bootstrap_cp = subprocess.CompletedProcess(
            args=bootstrap_cmd,
            returncode=0,
            stdout="bootstrap skipped (marker exists)",
            stderr="",
        )
    else:
        bootstrap_cp = runtime_config.run_command(bootstrap_cmd, timeout_seconds=max(1, int(timeout_seconds)))
        if bootstrap_cp.returncode == 0:
            marker_file.write_text("ok\n", encoding="utf-8")

    return BootstrapExecution(
        repo_id=repo_id,
        module_path=module_path,
        container_workdir=container_workdir,
        maven_cache_dir=maven_cache_dir,
        marker_file=marker_file,
        cache_hit=cache_hit,
        command=bootstrap_cmd,
        process=bootstrap_cp,
        container_env=container_env,
        container_cleanup=cleanup_summary,
    )


def prewarm_runtime_bootstrap(
    scenario: ScenarioSpec,
    runtime_config: RuntimeConfig,
    host_workspace: str | Path,
    timeout_seconds: int | None = None,
) -> dict[str, Any]:
    workspace = Path(host_workspace).resolve()
    effective_timeout = int(timeout_seconds if timeout_seconds is not None else runtime_config.bootstrap_timeout_seconds)
    start = time.monotonic()
    bootstrap = _run_bootstrap_install(
        scenario=scenario,
        runtime_config=runtime_config,
        workspace=workspace,
        timeout_seconds=max(1, effective_timeout),
    )
    elapsed = round(time.monotonic() - start, 6)

    return {
        "scenario_id": scenario.scenario_id,
        "repo_id": bootstrap.repo_id,
        "module_path": bootstrap.module_path,
        "container_cleanup": bootstrap.container_cleanup,
        "maven_cache_dir": str(bootstrap.maven_cache_dir),
        "bootstrap_marker_file": str(bootstrap.marker_file),
        "bootstrap_cache_hit": bootstrap.cache_hit,
        "bootstrap_timeout_seconds": max(1, effective_timeout),
        "bootstrap_command": bootstrap.command,
        "bootstrap_exit_code": int(bootstrap.process.returncode),
        "bootstrap_stdout_tail": _tail(bootstrap.process.stdout or ""),
        "bootstrap_stderr_tail": _tail(bootstrap.process.stderr or ""),
        "container_environment": bootstrap.container_env,
        "elapsed_seconds": elapsed,
    }


def classify_failures(
    failures: list[str],
    impacted_tests: list[str],
) -> tuple[list[str], list[str]]:
    impacted_normalized = {_normalize_test_id(test_id) for test_id in impacted_tests}
    impacted_suffixes = {value.split(".")[-2] + "." + value.split(".")[-1] for value in impacted_normalized if "." in value}

    impacted: list[str] = []
    unimpacted: list[str] = []
    for failure in failures:
        class_name, method_name = _split_failure_id(failure)
        short_id = f"{class_name.split('.')[-1]}.{method_name}" if method_name else class_name.split(".")[-1]
        normalized = _normalize_test_id(failure)
        if normalized in impacted_normalized or short_id in impacted_suffixes:
            impacted.append(failure)
        else:
            unimpacted.append(failure)
    return impacted, unimpacted


def run_real_measurements(
    scenario: ScenarioSpec,
    runtime_config: RuntimeConfig,
    host_workspace: str | Path,
    timeout_seconds: int,
) -> RealRuntimeResult:
    workspace = Path(host_workspace).resolve()
    bootstrap_timeout = max(timeout_seconds, int(runtime_config.bootstrap_timeout_seconds))
    bootstrap = _run_bootstrap_install(
        scenario=scenario,
        runtime_config=runtime_config,
        workspace=workspace,
        timeout_seconds=bootstrap_timeout,
    )
    repo_id = bootstrap.repo_id
    module_path = bootstrap.module_path
    container_workdir = bootstrap.container_workdir
    host_maven_cache_dir = bootstrap.maven_cache_dir
    marker_file = bootstrap.marker_file
    bootstrap_cache_hit = bootstrap.cache_hit
    bootstrap_cmd = bootstrap.command
    bootstrap_cp = bootstrap.process
    container_env = bootstrap.container_env

    test_class, test_method = test_selector_from_signature(scenario.test_signature)
    short_test_class = test_class.split(".")[-1]

    test_selector = f"{short_test_class}#{test_method}"

    test_prefix = f'-pl "{module_path}"'
    if bootstrap_cp.returncode != 0:
        test_prefix += " -am"
    test_and_jacoco_args = (
        f"{test_prefix} -DfailIfNoTests=false -Dmaven.test.failure.ignore=true -Dtest={test_selector} "
        "test org.jacoco:jacoco-maven-plugin:report"
    )
    test_and_jacoco_cmd = runtime_config.build_maven_test_command(
        maven_args=test_and_jacoco_args,
        host_workspace=str(workspace),
        container_workdir=container_workdir,
        host_maven_cache_dir=str(host_maven_cache_dir),
        container_env=container_env,
    )
    module_host_root = workspace / "repos" / repo_id / module_path
    _reset_measurement_artifacts(module_host_root)
    test_cp = runtime_config.run_command(test_and_jacoco_cmd, timeout_seconds=timeout_seconds)

    surefire_dir = module_host_root / "target" / "surefire-reports"
    jacoco_xml = module_host_root / "target" / "site" / "jacoco" / "jacoco.xml"
    pit_reports_dir = module_host_root / "target" / "pit-reports"

    failures = parse_surefire_failures(surefire_dir)
    impacted_failures, unimpacted_failures = classify_failures(failures, scenario.impacted_tests)
    summary = parse_surefire_summary(surefire_dir)

    total_tests = summary["tests"]
    total_failed = summary["failures"] + summary["errors"]
    if total_tests > 0:
        pass_rate = round(max(0.0, (total_tests - total_failed) / float(total_tests)), 6)
    else:
        pass_rate = 1.0 if test_cp.returncode == 0 else 0.0

    jacoco_ratio = parse_jacoco_line_coverage(jacoco_xml)
    test_phase_passed = test_cp.returncode == 0 and total_failed == 0

    pit_args = (
        f'-pl "{module_path}" -DfailIfNoTests=false -DtargetTests={short_test_class} '
        "org.pitest:pitest-maven:mutationCoverage"
    )
    pit_cmd = runtime_config.build_maven_test_command(
        maven_args=pit_args,
        host_workspace=str(workspace),
        container_workdir=container_workdir,
        image_override=runtime_config.pit_image,
        host_maven_cache_dir=str(host_maven_cache_dir),
        container_env=container_env,
    )
    if bootstrap_cp.returncode == 0 and test_phase_passed:
        _remove_if_exists(pit_reports_dir)
        pit_cp = runtime_config.run_command(pit_cmd, timeout_seconds=timeout_seconds)
        if pit_cp.returncode != 0 and "jdk.tools:jdk.tools:jar:1.6" in (pit_cp.stderr or ""):
            pit_cp = subprocess.CompletedProcess(
                args=pit_cp.args,
                returncode=125,
                stdout=pit_cp.stdout,
                stderr=(pit_cp.stderr or "")
                + "\nSkipped PIT due missing jdk.tools/tools.jar in selected runtime image.",
            )
        pit_ratio = parse_pit_kill_ratio(pit_reports_dir)
    else:
        pit_cp = subprocess.CompletedProcess(
            args=pit_cmd,
            returncode=125,
            stdout="",
            stderr="Skipped PIT because bootstrap failed or test phase had failures/errors.",
        )
        pit_ratio = 0.0

    details = {
        "repo_id": repo_id,
        "module_path": module_path,
        "container_cleanup": bootstrap.container_cleanup,
        "container_environment": container_env,
        "maven_cache_dir": str(host_maven_cache_dir),
        "bootstrap_marker_file": str(marker_file),
        "bootstrap_cache_hit": bootstrap_cache_hit,
        "bootstrap_command": bootstrap_cmd,
        "bootstrap_exit_code": bootstrap_cp.returncode,
        "bootstrap_stdout_tail": _tail(bootstrap_cp.stdout or ""),
        "bootstrap_stderr_tail": _tail(bootstrap_cp.stderr or ""),
        "test_selector": test_selector,
        "test_and_jacoco_command": test_and_jacoco_cmd,
        "test_and_jacoco_exit_code": test_cp.returncode,
        "test_and_jacoco_stdout_tail": _tail(test_cp.stdout or ""),
        "test_and_jacoco_stderr_tail": _tail(test_cp.stderr or ""),
        "test_phase_passed_for_pit": test_phase_passed,
        "pit_command": pit_cmd,
        "pit_exit_code": pit_cp.returncode,
        "pit_stdout_tail": _tail(pit_cp.stdout or ""),
        "pit_stderr_tail": _tail(pit_cp.stderr or ""),
        "surefire_dir": str(surefire_dir),
        "jacoco_xml": str(jacoco_xml),
        "pit_reports_dir": str(pit_reports_dir),
        "surefire_summary": summary,
    }

    return RealRuntimeResult(
        compile_exit_code=int(test_cp.returncode),
        impacted_failures=impacted_failures,
        unimpacted_failures=unimpacted_failures,
        pass_rate=pass_rate,
        jacoco_delta=jacoco_ratio,
        pit_delta=pit_ratio,
        details=details,
    )
