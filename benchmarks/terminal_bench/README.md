# Terminal-Bench 2.0

Scores GOA on a fixed 10-task slice of [Terminal-Bench 2.0](https://github.com/laude-institute/terminal-bench-2),
run through [Harbor](https://github.com/laude-institute/harbor) (`terminal-bench@2.0`).

| File | What it does |
| --- | --- |
| `goa_agent.py` | Harbor installed agent: copies `goa/` into the task container, runs `python3 -m goa install`, then one `goa ask --json` per task |
| `subset.txt` | the 10 tasks (seed and source in its header) |
| `summarize.py` | Harbor job folder → `summary.json` (stdlib only) |
| `../../scripts/tbench_run.sh` | runs the subset and writes the summary |

## Requirements

- Docker Desktop or OrbStack, running
- Harbor CLI: `uv tool install harbor` (Python 3.12+; never a GOA dependency)
- GOA's model settings in the environment: `GOA_LLM` (or the default saved by `goa auth --use`),
  optional `GOA_MODEL` / `GOA_<PROVIDER>_MODEL`, and the provider key
  (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, ...).
  Sign-in providers need a token inside the container: `CLAUDE_CODE_OAUTH_TOKEN` (`claude setup-token`)
  for `claude-code`, `CODEX_API_KEY` for `codex`.

Only those settings reach the container, as exec environment: never on a command line, in a log or in the summary.

## Run

```sh
scripts/tbench_run.sh --dry-run --out /tmp/tbench   # plan + summary.json, no docker, harbor or model
scripts/tbench_run.sh --out /tmp/tbench             # the real run
```

`summary.json`: `date`, `goa_commit`, `model`, `tasks`, `resolved`, `accuracy` (0–1) and `failed_tasks`
(`{name, reason}`, reason one of `timeout`, `agent_error`, `environment_error`, `verifier_error`, `test_failed`, `not_run`).
Harbor's own job files stay in `<out>/jobs/`. Tune with `TBENCH_CONCURRENCY` (default 2), `TBENCH_DATASET`, `HARBOR_BIN`.
