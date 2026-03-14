# ATSync Framework

This workspace now contains a standalone implementation of the validity-safe hybrid synchronization framework.

## CLI

Run commands from `C:\Users\osart\ATR_Project`:

```bash
python run_atsync.py map --labels Classes2Test --out artifacts/mapping.json
python run_atsync.py scenario generate --labels Classes2Test --out artifacts/scenarios.json
python run_atsync.py run --scenarios artifacts/scenarios.json --scenario-id SCN-42949039_429 --approach regenerative --out artifacts/runs/run1.json
python run_atsync.py runtime-prewarm --scenarios artifacts/scenarios.json --scenario-id SCN-42949039_429 --runtime-workspace . --runtime-maven-cache artifacts/runtime_m2 --runtime-bootstrap-marker-dir artifacts/runtime_bootstrap_markers --runtime-bootstrap-timeout 1800 --out artifacts/runs/prewarm.json
python run_atsync.py run --scenarios artifacts/scenarios.json --scenario-id SCN-42949039_429 --approach healing --out artifacts/runs/run2.json --agent-mode
python run_atsync.py run-both --scenarios artifacts/scenarios.json --scenario-id SCN-42949039_429 --out-dir artifacts/runs
python run_atsync.py sample-run --scenarios artifacts/scenarios.json --out-dir artifacts/runs/sample_live --agent-mode
python run_atsync.py evaluate --run-dir artifacts/runs --out artifacts/evaluation.json
python run_atsync.py doctor --dotenv .env
```

`--agent-mode` uses Codex CLI (`codex exec`) as the specialist backend.
`sample-run` selects exactly one scenario (one evolution family) per invocation and balances family selection over time.
`map` is AST-only and does not use naming fallbacks; unresolved cases remain `UNRESOLVED`.

## Key Guarantees

- `BEHAVIOR_BOUNDARY_SHIFT` is hard-banned.
- Predicate-flip edits are guarded by ban-list checks.
- Scenario artifacts include `validity_status`, `invalid_reason`, `gate_results`, and `operator_contract_id`.
- Operator-specific Gate C probe specs are generated from operator contracts.
- Run artifacts include `gate_context` and `validity_eligible_for_scoring`.
- Evaluation output includes:
  - `comparative_results_valid_only`
  - `excluded_invalid_scenarios`

## Runtime

- Default runtime model is Dockerized Java 8 + Maven through `atsync.runtime.RuntimeConfig`.
- The CLI itself can run in dry mode without Docker and accepts gate/metric overrides.
- `doctor` checks Docker and Codex CLI availability.
