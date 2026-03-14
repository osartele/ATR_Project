from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .constants import DEFAULT_SEED
from .doctor import run_system_checks
from .mapping import generate_mapping_records, mapping_records_to_dict
from .models import SyncApproach
from .orchestration import Budget, SyncCoordinator
from .reporting import build_evaluation_report, write_evaluation_report
from .runtime import RuntimeConfig, prewarm_runtime_bootstrap
from .run_pipeline import load_scenario_by_id, run_single_scenario, write_run_result
from .sampling import load_selection_state, save_selection_state, select_next_sample_scenario
from .scenarios import generate_scenarios, load_scenarios, write_scenarios


def _read_json(path: str | None) -> dict[str, Any] | None:
    if not path:
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _build_runtime_config(args: argparse.Namespace) -> RuntimeConfig:
    return RuntimeConfig(
        image=args.runtime_image,
        pit_image=args.runtime_pit_image,
        docker_executable_hint=args.runtime_docker_hint,
        docker_config_dir=args.runtime_docker_config,
        maven_cache_dir=args.runtime_maven_cache,
        bootstrap_marker_dir=args.runtime_bootstrap_marker_dir,
        bootstrap_timeout_seconds=args.runtime_bootstrap_timeout,
    )


def cmd_map(args: argparse.Namespace) -> int:
    records, metrics = generate_mapping_records(args.labels, repo_base=args.repo_base)
    payload = {
        "metrics": metrics,
        "records": mapping_records_to_dict(records),
    }
    Path(args.out).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return 0


def cmd_scenario_generate(args: argparse.Namespace) -> int:
    scenarios = generate_scenarios(args.labels, seed=args.seed)
    write_scenarios(args.out, scenarios, seed=args.seed)
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    scenario = load_scenario_by_id(args.scenarios, args.scenario_id)
    approach = SyncApproach(args.approach)

    gate_context = _read_json(args.gate_context)
    metrics = _read_json(args.metrics)
    runtime_config = _build_runtime_config(args) if args.real_runtime else None

    run_result = run_single_scenario(
        scenario=scenario,
        approach=approach,
        max_attempts=args.max_attempts,
        max_seconds=args.max_seconds,
        gate_context_overrides=gate_context,
        metrics_overrides=metrics,
        agent_mode=bool(args.agent_mode),
        agent_model=args.agent_model,
        dotenv_path=args.dotenv,
        real_runtime=bool(args.real_runtime),
        runtime_config=runtime_config,
        runtime_workspace=args.runtime_workspace,
    )
    write_run_result(args.out, run_result)
    return 0


def cmd_runtime_prewarm(args: argparse.Namespace) -> int:
    scenario = load_scenario_by_id(args.scenarios, args.scenario_id)
    runtime_config = _build_runtime_config(args)
    payload = prewarm_runtime_bootstrap(
        scenario=scenario,
        runtime_config=runtime_config,
        host_workspace=args.runtime_workspace,
        timeout_seconds=args.runtime_bootstrap_timeout,
    )
    body = json.dumps(payload, indent=2)
    if args.out:
        Path(args.out).write_text(body, encoding="utf-8")
    else:
        print(body)
    return 0 if int(payload.get("bootstrap_exit_code", 1)) == 0 else 1


def cmd_run_both(args: argparse.Namespace) -> int:
    scenario = load_scenario_by_id(args.scenarios, args.scenario_id)
    budget = Budget(max_attempts=args.max_attempts, max_seconds=args.max_seconds)
    runtime_config = _build_runtime_config(args) if args.real_runtime else None
    prewarm_payload: dict[str, Any] | None = None
    if args.real_runtime and args.runtime_prewarm and runtime_config is not None:
        prewarm_payload = prewarm_runtime_bootstrap(
            scenario=scenario,
            runtime_config=runtime_config,
            host_workspace=args.runtime_workspace,
            timeout_seconds=args.runtime_bootstrap_timeout,
        )

    coordinator = SyncCoordinator()
    results = coordinator.run_both(
        scenario=scenario,
        budget=budget,
        gate_context_by_approach={
            SyncApproach.REGENERATIVE: _read_json(args.gate_context_regenerative),
            SyncApproach.HEALING: _read_json(args.gate_context_healing),
        },
        metrics_by_approach={
            SyncApproach.REGENERATIVE: _read_json(args.metrics_regenerative),
            SyncApproach.HEALING: _read_json(args.metrics_healing),
        },
        agent_mode=bool(args.agent_mode),
        agent_model=args.agent_model,
        dotenv_path=args.dotenv,
        real_runtime=bool(args.real_runtime),
        runtime_config=runtime_config,
        runtime_workspace=args.runtime_workspace,
    )

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if prewarm_payload is not None:
        (out_dir / "runtime_prewarm.json").write_text(json.dumps(prewarm_payload, indent=2), encoding="utf-8")
    for approach, run_result in results.items():
        out_path = out_dir / f"{scenario.scenario_id}.{approach.value}.json"
        write_run_result(out_path, run_result)

    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    report = build_evaluation_report(args.run_dir)
    write_evaluation_report(args.out, report)
    return 0


def cmd_sample_run(args: argparse.Namespace) -> int:
    scenarios = load_scenarios(args.scenarios)
    state = load_selection_state(args.selection_state)
    selection = select_next_sample_scenario(scenarios, state)
    save_selection_state(args.selection_state, state)

    scenario = load_scenario_by_id(args.scenarios, selection["scenario_id"])
    budget = Budget(max_attempts=args.max_attempts, max_seconds=args.max_seconds)
    runtime_config = _build_runtime_config(args) if args.real_runtime else None
    prewarm_payload: dict[str, Any] | None = None

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if not args.keep_existing:
        for json_file in out_dir.glob("*.json"):
            json_file.unlink()
    if args.real_runtime and args.runtime_prewarm and runtime_config is not None:
        prewarm_payload = prewarm_runtime_bootstrap(
            scenario=scenario,
            runtime_config=runtime_config,
            host_workspace=args.runtime_workspace,
            timeout_seconds=args.runtime_bootstrap_timeout,
        )
        (out_dir / "runtime_prewarm.json").write_text(json.dumps(prewarm_payload, indent=2), encoding="utf-8")

    coordinator = SyncCoordinator()
    results = coordinator.run_both(
        scenario=scenario,
        budget=budget,
        gate_context_by_approach={
            SyncApproach.REGENERATIVE: _read_json(args.gate_context_regenerative),
            SyncApproach.HEALING: _read_json(args.gate_context_healing),
        },
        metrics_by_approach={
            SyncApproach.REGENERATIVE: _read_json(args.metrics_regenerative),
            SyncApproach.HEALING: _read_json(args.metrics_healing),
        },
        agent_mode=bool(args.agent_mode),
        agent_model=args.agent_model,
        dotenv_path=args.dotenv,
        real_runtime=bool(args.real_runtime),
        runtime_config=runtime_config,
        runtime_workspace=args.runtime_workspace,
    )

    for approach, run_result in results.items():
        out_path = out_dir / f"{scenario.scenario_id}.{approach.value}.json"
        write_run_result(out_path, run_result)

    metadata = {
        "selected_scenario_id": selection["scenario_id"],
        "selected_evolution_family": selection["evolution_family"],
        "selection_counts": selection["counts"],
        "selection_state_path": str(Path(args.selection_state).resolve()),
        "runtime_prewarm_enabled": bool(args.runtime_prewarm),
        "runtime_prewarm_file": str((out_dir / "runtime_prewarm.json").resolve()) if prewarm_payload else None,
    }
    (out_dir / "sample_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    evaluation_out = Path(args.evaluation_out) if args.evaluation_out else (out_dir / "sample_evaluation.json")
    report = build_evaluation_report(out_dir)
    write_evaluation_report(evaluation_out, report)

    print(json.dumps(metadata, indent=2))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    checks = run_system_checks(dotenv_path=args.dotenv)
    payload = json.dumps(checks, indent=2)
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8")
    else:
        print(payload)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="atsync", description="Hybrid autonomous test synchronization framework")
    subparsers = parser.add_subparsers(dest="command", required=True)

    map_parser = subparsers.add_parser("map", help="Predict focal method mappings")
    map_parser.add_argument("--labels", required=True, help="Path to Classes2Test labels directory")
    map_parser.add_argument(
        "--repo-base",
        help="Optional repo base directory. Can be either the direct repo root or a parent containing <repo_id>/ subfolders.",
    )
    map_parser.add_argument("--out", required=True, help="Output JSON path")
    map_parser.set_defaults(func=cmd_map)

    scenario_parser = subparsers.add_parser("scenario", help="Scenario operations")
    scenario_subparsers = scenario_parser.add_subparsers(dest="scenario_command", required=True)

    generate_parser = scenario_subparsers.add_parser("generate", help="Generate deterministic scenarios")
    generate_parser.add_argument("--labels", required=True, help="Path to Classes2Test labels directory")
    generate_parser.add_argument("--out", required=True, help="Output JSON path")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Deterministic seed metadata")
    generate_parser.set_defaults(func=cmd_scenario_generate)

    run_parser = subparsers.add_parser("run", help="Run synchronization on one scenario")
    run_parser.add_argument("--scenarios", required=True, help="Path to generated scenarios JSON")
    run_parser.add_argument("--scenario-id", required=True, help="Scenario ID (e.g., SCN-42949039_429)")
    run_parser.add_argument("--approach", required=True, choices=[a.value for a in SyncApproach])
    run_parser.add_argument("--out", required=True, help="Output run result JSON path")
    run_parser.add_argument("--max-attempts", type=int, default=2)
    run_parser.add_argument("--max-seconds", type=float, default=300.0)
    run_parser.add_argument("--gate-context", help="Optional JSON with gate inputs")
    run_parser.add_argument("--metrics", help="Optional JSON with pass_rate/jacoco_delta/pit_delta")
    run_parser.add_argument("--agent-mode", action="store_true", help="Enable OpenAI specialist call")
    run_parser.add_argument("--agent-model", default="default", help="Codex model override; use 'default' to let Codex CLI decide")
    run_parser.add_argument("--dotenv", default=".env", help="Path to .env file")
    run_parser.add_argument("--real-runtime", action="store_true", help="Run real Maven + JaCoCo + PIT runtime measurement")
    run_parser.add_argument("--runtime-workspace", default=".", help="Host workspace mounted into Docker at /workspace")
    run_parser.add_argument("--runtime-image", default="maven:3.9.9-eclipse-temurin-8", help="Docker image used for runtime execution")
    run_parser.add_argument(
        "--runtime-pit-image",
        default="maven:3.9.9-eclipse-temurin-8",
        help="Docker image used for PIT execution",
    )
    run_parser.add_argument(
        "--runtime-docker-hint",
        default=r"C:\Program Files\Docker\Docker\resources\bin\docker.exe",
        help="Fallback Docker executable path when docker is not on PATH",
    )
    run_parser.add_argument(
        "--runtime-docker-config",
        help="Optional DOCKER_CONFIG directory (useful when Docker credential helper is unavailable)",
    )
    run_parser.add_argument(
        "--runtime-maven-cache",
        help="Optional host directory mounted as Maven cache (/root/.m2) for persistent dependency reuse",
    )
    run_parser.add_argument(
        "--runtime-bootstrap-marker-dir",
        help="Optional host directory for one-time bootstrap completion markers",
    )
    run_parser.add_argument(
        "--runtime-bootstrap-timeout",
        type=int,
        default=1800,
        help="Timeout (seconds) for one-time module bootstrap install",
    )
    run_parser.set_defaults(func=cmd_run)

    prewarm_parser = subparsers.add_parser(
        "runtime-prewarm",
        help="Prewarm one scenario module runtime bootstrap marker",
    )
    prewarm_parser.add_argument("--scenarios", required=True, help="Path to generated scenarios JSON")
    prewarm_parser.add_argument("--scenario-id", required=True, help="Scenario ID (e.g., SCN-42949039_429)")
    prewarm_parser.add_argument("--runtime-workspace", default=".", help="Host workspace mounted into Docker at /workspace")
    prewarm_parser.add_argument("--runtime-image", default="maven:3.9.9-eclipse-temurin-8", help="Docker image used for runtime execution")
    prewarm_parser.add_argument(
        "--runtime-pit-image",
        default="maven:3.9.9-eclipse-temurin-8",
        help="Docker image used for PIT execution",
    )
    prewarm_parser.add_argument(
        "--runtime-docker-hint",
        default=r"C:\Program Files\Docker\Docker\resources\bin\docker.exe",
        help="Fallback Docker executable path when docker is not on PATH",
    )
    prewarm_parser.add_argument(
        "--runtime-docker-config",
        help="Optional DOCKER_CONFIG directory (useful when Docker credential helper is unavailable)",
    )
    prewarm_parser.add_argument(
        "--runtime-maven-cache",
        help="Optional host directory mounted as Maven cache (/root/.m2) for persistent dependency reuse",
    )
    prewarm_parser.add_argument(
        "--runtime-bootstrap-marker-dir",
        help="Optional host directory for one-time bootstrap completion markers",
    )
    prewarm_parser.add_argument(
        "--runtime-bootstrap-timeout",
        type=int,
        default=1800,
        help="Timeout (seconds) for one-time module bootstrap install",
    )
    prewarm_parser.add_argument("--out", help="Optional output path for runtime prewarm result JSON")
    prewarm_parser.set_defaults(func=cmd_runtime_prewarm)

    run_both_parser = subparsers.add_parser("run-both", help="Run both regenerative and healing for fairness")
    run_both_parser.add_argument("--scenarios", required=True, help="Path to generated scenarios JSON")
    run_both_parser.add_argument("--scenario-id", required=True, help="Scenario ID (e.g., SCN-42949039_429)")
    run_both_parser.add_argument("--out-dir", required=True, help="Output directory for two run result JSON files")
    run_both_parser.add_argument("--max-attempts", type=int, default=2)
    run_both_parser.add_argument("--max-seconds", type=float, default=300.0)
    run_both_parser.add_argument("--gate-context-regenerative", help="Optional JSON for regenerative gate inputs")
    run_both_parser.add_argument("--gate-context-healing", help="Optional JSON for healing gate inputs")
    run_both_parser.add_argument("--metrics-regenerative", help="Optional JSON for regenerative metrics")
    run_both_parser.add_argument("--metrics-healing", help="Optional JSON for healing metrics")
    run_both_parser.add_argument("--agent-mode", action="store_true", help="Enable OpenAI specialist calls")
    run_both_parser.add_argument("--agent-model", default="default", help="Codex model override; use 'default' to let Codex CLI decide")
    run_both_parser.add_argument("--dotenv", default=".env", help="Path to .env file")
    run_both_parser.add_argument("--real-runtime", action="store_true", help="Run real Maven + JaCoCo + PIT runtime measurement")
    run_both_parser.add_argument("--runtime-workspace", default=".", help="Host workspace mounted into Docker at /workspace")
    run_both_parser.add_argument("--runtime-image", default="maven:3.9.9-eclipse-temurin-8", help="Docker image used for runtime execution")
    run_both_parser.add_argument(
        "--runtime-pit-image",
        default="maven:3.9.9-eclipse-temurin-8",
        help="Docker image used for PIT execution",
    )
    run_both_parser.add_argument(
        "--runtime-docker-hint",
        default=r"C:\Program Files\Docker\Docker\resources\bin\docker.exe",
        help="Fallback Docker executable path when docker is not on PATH",
    )
    run_both_parser.add_argument(
        "--runtime-docker-config",
        help="Optional DOCKER_CONFIG directory (useful when Docker credential helper is unavailable)",
    )
    run_both_parser.add_argument(
        "--runtime-maven-cache",
        help="Optional host directory mounted as Maven cache (/root/.m2) for persistent dependency reuse",
    )
    run_both_parser.add_argument(
        "--runtime-bootstrap-marker-dir",
        help="Optional host directory for one-time bootstrap completion markers",
    )
    run_both_parser.add_argument(
        "--runtime-bootstrap-timeout",
        type=int,
        default=1800,
        help="Timeout (seconds) for one-time module bootstrap install",
    )
    run_both_parser.add_argument(
        "--runtime-prewarm",
        action="store_true",
        help="Prewarm selected scenario bootstrap marker before running both approaches",
    )
    run_both_parser.set_defaults(func=cmd_run_both)

    evaluate_parser = subparsers.add_parser("evaluate", help="Aggregate run results")
    evaluate_parser.add_argument("--run-dir", required=True, help="Directory with run result JSON files")
    evaluate_parser.add_argument("--out", required=True, help="Output evaluation JSON path")
    evaluate_parser.set_defaults(func=cmd_evaluate)

    sample_run_parser = subparsers.add_parser("sample-run", help="Run exactly one balanced scenario sample with both approaches")
    sample_run_parser.add_argument("--scenarios", required=True, help="Path to generated scenarios JSON")
    sample_run_parser.add_argument("--out-dir", required=True, help="Output directory for this single sample run")
    sample_run_parser.add_argument(
        "--selection-state",
        default="artifacts/sample_selection_state.json",
        help="Path to persistent selection state used for equal family distribution",
    )
    sample_run_parser.add_argument("--max-attempts", type=int, default=2)
    sample_run_parser.add_argument("--max-seconds", type=float, default=300.0)
    sample_run_parser.add_argument("--gate-context-regenerative", help="Optional JSON for regenerative gate inputs")
    sample_run_parser.add_argument("--gate-context-healing", help="Optional JSON for healing gate inputs")
    sample_run_parser.add_argument("--metrics-regenerative", help="Optional JSON for regenerative metrics")
    sample_run_parser.add_argument("--metrics-healing", help="Optional JSON for healing metrics")
    sample_run_parser.add_argument("--agent-mode", action="store_true", help="Enable specialist agent calls")
    sample_run_parser.add_argument("--agent-model", default="default", help="Codex model override; use 'default' to let Codex CLI decide")
    sample_run_parser.add_argument("--dotenv", default=".env", help="Path to .env file")
    sample_run_parser.add_argument("--real-runtime", action="store_true", help="Run real Maven + JaCoCo + PIT runtime measurement")
    sample_run_parser.add_argument("--runtime-workspace", default=".", help="Host workspace mounted into Docker at /workspace")
    sample_run_parser.add_argument("--runtime-image", default="maven:3.9.9-eclipse-temurin-8", help="Docker image used for runtime execution")
    sample_run_parser.add_argument(
        "--runtime-pit-image",
        default="maven:3.9.9-eclipse-temurin-8",
        help="Docker image used for PIT execution",
    )
    sample_run_parser.add_argument(
        "--runtime-docker-hint",
        default=r"C:\Program Files\Docker\Docker\resources\bin\docker.exe",
        help="Fallback Docker executable path when docker is not on PATH",
    )
    sample_run_parser.add_argument(
        "--runtime-docker-config",
        help="Optional DOCKER_CONFIG directory (useful when Docker credential helper is unavailable)",
    )
    sample_run_parser.add_argument(
        "--runtime-maven-cache",
        help="Optional host directory mounted as Maven cache (/root/.m2) for persistent dependency reuse",
    )
    sample_run_parser.add_argument(
        "--runtime-bootstrap-marker-dir",
        help="Optional host directory for one-time bootstrap completion markers",
    )
    sample_run_parser.add_argument(
        "--runtime-bootstrap-timeout",
        type=int,
        default=1800,
        help="Timeout (seconds) for one-time module bootstrap install",
    )
    sample_run_parser.add_argument(
        "--runtime-prewarm",
        action="store_true",
        help="Prewarm selected scenario bootstrap marker before running both approaches",
    )
    sample_run_parser.add_argument("--evaluation-out", help="Optional output path for sample evaluation JSON")
    sample_run_parser.add_argument("--keep-existing", action="store_true", help="Keep existing JSON files in out-dir instead of cleaning first")
    sample_run_parser.set_defaults(func=cmd_sample_run)

    doctor_parser = subparsers.add_parser("doctor", help="Check Docker and Codex CLI readiness")
    doctor_parser.add_argument("--dotenv", default=".env", help="Path to .env file")
    doctor_parser.add_argument("--out", help="Optional output path for JSON report")
    doctor_parser.set_defaults(func=cmd_doctor)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
