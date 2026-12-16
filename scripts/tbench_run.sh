#!/usr/bin/env bash
# Run GOA on the Terminal-Bench 2.0 subset with Harbor and write <out>/summary.json.
# See benchmarks/terminal_bench/README.md. All messages are English; key values are never printed.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/tbench_run.sh --out <dir> [--dry-run]

Runs Git Ontology Agent on the tasks in benchmarks/terminal_bench/subset.txt
(Terminal-Bench 2.0 through Harbor) and writes <dir>/summary.json with
date, goa_commit, model, tasks, resolved, accuracy and failed_tasks.

  --out <dir>   folder for Harbor's job files and summary.json (required)
  --dry-run     print the plan and write a summary without docker, harbor or a model
  -h, --help    show this help

Environment (optional):
  GOA_LLM, GOA_MODEL, GOA_<PROVIDER>_MODEL and the provider keys GOA reads
      (OPENROUTER_API_KEY, OPENAI_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY, ...);
      without GOA_LLM the default saved by `goa auth --use` is used.
  TBENCH_DATASET      Harbor dataset (default terminal-bench@2.0)
  TBENCH_CONCURRENCY  concurrent trials (default 2)
  HARBOR_BIN          harbor executable (default harbor)
EOF
}

out="" dry_run=0
while [ $# -gt 0 ]; do
  case "$1" in
    --out) [ $# -ge 2 ] || { echo "tbench_run: --out needs a folder" >&2; exit 2; }; out="$2"; shift 2 ;;
    --out=*) out="${1#--out=}"; shift ;;
    --dry-run) dry_run=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "tbench_run: unknown argument: $1 (see --help)" >&2; exit 2 ;;
  esac
done
[ -n "$out" ] || { echo "tbench_run: --out <dir> is required (see --help)" >&2; exit 2; }

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
bench="$root/benchmarks/terminal_bench"
subset="$bench/subset.txt"
dataset="${TBENCH_DATASET:-terminal-bench@2.0}"
concurrency="${TBENCH_CONCURRENCY:-2}"
harbor="${HARBOR_BIN:-harbor}"
python="$(command -v python3 || command -v python || true)"
[ -n "$python" ] || { echo "tbench_run: python3 is not installed" >&2; exit 1; }
[ -f "$subset" ] || { echo "tbench_run: missing $subset" >&2; exit 1; }

tasks=()
while IFS= read -r line; do
  line="${line%%#*}"; line="$(printf '%s' "$line" | tr -d '[:space:]')"
  [ -n "$line" ] && tasks+=("$line")
done < "$subset"
[ "${#tasks[@]}" -gt 0 ] || { echo "tbench_run: $subset lists no tasks" >&2; exit 1; }

commit="$(git -C "$root" rev-parse HEAD 2>/dev/null || echo unknown)"
today="$(date +%Y-%m-%d)"
job="goa-tbench-$today-${commit:0:7}-$(date +%H%M%S)"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
jobs="$out/jobs"

cmd=("$harbor" run -d "$dataset" -a goa_agent:GoaAgent -o "$jobs" --job-name "$job" -n "$concurrency" -y -q)
# Registry tasks are named `regex-log`, Hub packages `org/regex-log`: match either, nothing else.
for t in "${tasks[@]}"; do cmd+=(-i "$t" -i "*/$t"); done

if [ "$dry_run" -eq 1 ]; then
  model="$("$python" "$bench/goa_agent.py" --model-label 2>/dev/null || true)"
  [ -n "$model" ] && [ "$model" != auto ] || model="dry-run"
  echo "tbench_run: dry run, nothing is started"
  echo "  dataset:  $dataset (${#tasks[@]} tasks from benchmarks/terminal_bench/subset.txt)"
  echo "  goa:      $commit"
  echo "  model:    $model"
  echo "  forwards: $("$python" "$bench/goa_agent.py" --env-names 2>/dev/null | tr '\n' ' ')"
  printf '  command:  PYTHONPATH=%q' "$bench"; printf ' %q' "${cmd[@]}"; echo
  "$python" "$bench/summarize.py" --dry-run --subset "$subset" --out "$out/summary.json" \
    --model "$model" --commit "$commit" --date "$today" --dataset "$dataset"
  echo "tbench_run: wrote $out/summary.json"
  exit 0
fi

command -v docker >/dev/null 2>&1 || { echo "tbench_run: docker is not installed (install Docker Desktop or OrbStack)" >&2; exit 1; }
docker info >/dev/null 2>&1 || { echo "tbench_run: the docker daemon is not running (start Docker Desktop or OrbStack)" >&2; exit 1; }
command -v "$harbor" >/dev/null 2>&1 || { echo "tbench_run: harbor is not installed (uv tool install harbor)" >&2; exit 1; }

model="$("$python" "$bench/goa_agent.py" --model-label)"
echo "tbench_run: $dataset, ${#tasks[@]} tasks, goa ${commit:0:12}, model $model, job $job" >&2
rc=0
PYTHONPATH="$bench${PYTHONPATH:+:$PYTHONPATH}" "${cmd[@]}" || rc=$?
[ "$rc" -eq 0 ] || echo "tbench_run: harbor exited with $rc; summarizing the trials it finished" >&2

"$python" "$bench/summarize.py" --jobs "$jobs/$job" --subset "$subset" --out "$out/summary.json" \
  --model "$model" --commit "$commit" --date "$today" --dataset "$dataset"
if [ "$rc" -ne 0 ] && ! grep -rlq --include=result.json '"task_name"' "$jobs/$job" 2>/dev/null; then
  echo "tbench_run: harbor produced no trial results" >&2
  exit "$rc"
fi
echo "tbench_run: wrote $out/summary.json"
