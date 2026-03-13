from __future__ import annotations

import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from .gates import parse_surefire_failures
from .models import ScenarioSpec


@dataclass(frozen=True)
class RuntimeConfig:
    image: str = "maven:3.9.9-eclipse-temurin-8"
    pit_image: str = "maven:3.9.9-eclipse-temurin-17"
    default_workdir: str = "/workspace/repos/42949039"
    docker_executable_hint: str = r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"
    docker_config_dir: str | None = None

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
    ) -> list[str]:
        """
        Returns a docker command that runs Maven with Java 8 in a pinned image.
        """
        return [
            self.resolve_docker_executable(),
            "run",
            "--rm",
            "-v",
            f"{host_workspace}:/workspace",
            "-w",
            container_workdir or self.default_workdir,
            image_override or self.image,
            "bash",
            "-lc",
            f"mvn -q {maven_args}",
        ]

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
    repo_id = infer_repo_id_from_pair_id(scenario.pair_id)
    module_path = infer_module_from_java_file(scenario.focal_file)
    test_class, test_method = test_selector_from_signature(scenario.test_signature)
    short_test_class = test_class.split(".")[-1]

    container_workdir = f"/workspace/repos/{repo_id}"
    test_selector = f"{short_test_class}#{test_method}"

    test_and_jacoco_args = (
        f'-pl "{module_path}" -am -DfailIfNoTests=false -Dtest={test_selector} '
        "test org.jacoco:jacoco-maven-plugin:report"
    )
    test_and_jacoco_cmd = runtime_config.build_maven_test_command(
        maven_args=test_and_jacoco_args,
        host_workspace=str(workspace),
        container_workdir=container_workdir,
    )
    test_cp = runtime_config.run_command(test_and_jacoco_cmd, timeout_seconds=timeout_seconds)

    module_host_root = workspace / "repos" / repo_id / module_path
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

    pit_args = (
        f'-pl "{module_path}" -am -DfailIfNoTests=false -DtargetTests={short_test_class} '
        "org.pitest:pitest-maven:mutationCoverage"
    )
    pit_cmd = runtime_config.build_maven_test_command(
        maven_args=pit_args,
        host_workspace=str(workspace),
        container_workdir=container_workdir,
        image_override=runtime_config.pit_image,
    )
    if test_cp.returncode == 0:
        pit_cp = runtime_config.run_command(pit_cmd, timeout_seconds=timeout_seconds)
        pit_ratio = parse_pit_kill_ratio(pit_reports_dir)
    else:
        pit_cp = subprocess.CompletedProcess(
            args=pit_cmd,
            returncode=125,
            stdout="",
            stderr="Skipped PIT because test/jacoco phase failed.",
        )
        pit_ratio = 0.0

    details = {
        "repo_id": repo_id,
        "module_path": module_path,
        "test_selector": test_selector,
        "test_and_jacoco_command": test_and_jacoco_cmd,
        "test_and_jacoco_exit_code": test_cp.returncode,
        "test_and_jacoco_stdout_tail": _tail(test_cp.stdout or ""),
        "test_and_jacoco_stderr_tail": _tail(test_cp.stderr or ""),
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
