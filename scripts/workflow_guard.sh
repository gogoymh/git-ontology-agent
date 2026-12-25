#!/bin/sh
# Keeps the Preconquer workflows this repository defines registered on this Mac (GOA-89). No routine runs it since
# 'Main into preconquer' and 'Workflow guard' were removed on purpose (GOA-108); run it by hand when one goes missing.
#
# Meant to run as a step of a Preconquer workflow in the project folder, whatever branch that folder has checked out:
#
#   branch="${PRECONQUER_WORK_BRANCH:-$(git config --get preconquer.workBranch)}"
#   git show "$branch:scripts/workflow_guard.sh" | WORK_BRANCH="$branch" sh -s scripts/<name>.workflow.json...
#
# For each definition (read from the work branch, else from this folder; neither: skipped):
#   1. asks Preconquer whether a workflow of its name is registered for this project (`workflow refresh` with the file
#      as its own earlier version, so steps, schedule, suggestions and folder edited in the app are never moved).
#   2. registered: nothing more. Not registered: registers it from the file (`workflow put`, with its routine), keeps
#      the workflow lines of the Preconquer log as they were at that moment ($GIT_COMMON_DIR/goa-workflow-guard/), and
#      leaves a ticket in the board's to do with them, so the cause of the loss can be looked for.
# Every line said also goes to the Preconquer log ($PRECONQUER_HOME, else ~/.preconquer, logs/preconquer.log).
# Status 1 when a definition cannot be read, Preconquer cannot be asked, the registration fails or no ticket is left.
# Usage: [WORK_BRANCH=<branch>] [PRECONQUER_CUA=Preconquer-cua] sh workflow_guard.sh <definition>...
set -u
# The work branch is the app's to name: Preconquer passes it to a routine and keeps it in the git config.
WORK="${WORK_BRANCH:-${PRECONQUER_WORK_BRANCH:-$(git config --get preconquer.workBranch)}}"
CUA="${PRECONQUER_CUA:-Preconquer-cua}"
LOGS="${PRECONQUER_HOME:-$HOME/.preconquer}/logs"
say() {
    echo "[workflow-guard] $*"
    mkdir -p "$LOGS" 2>/dev/null && echo "$(date '+%Y-%m-%d %H:%M:%S') $$ workflow-guard: $*" >>"$LOGS/preconquer.log" 2>/dev/null
    return 0
}
failed=0
fail() { say "FAILED: $*"; failed=1; }

[ $# -gt 0 ] || { say "FAILED: no workflow definition given"; exit 1; }
git rev-parse --git-dir >/dev/null 2>&1 || { say "nothing to do: $(pwd) is not a git folder"; exit 0; }
if [ -n "${PRECONQUER_WORKFLOW_TRIAL:-}" ]; then
    say "nothing to do: a trial run registers nothing"
    exit 0
fi
# The project the workflows belong to: the routine's, else the repository's main folder (not a mission's worktree).
project="${PRECONQUER_PROJECT:-$(git worktree list --porcelain | sed -n '1s/^worktree //p')}"
keep="$(cd "$(git rev-parse --git-common-dir)" && pwd)/goa-workflow-guard"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/goa-guard.XXXXXX") || { say "FAILED: no temporary folder"; exit 1; }
trap 'rm -rf "$tmp"' EXIT

for path in "$@"; do
    file="$tmp/$(basename "$path")"
    if [ -n "$WORK" ] && git cat-file -e "$WORK:$path" 2>/dev/null; then
        git show "$WORK:$path" >"$file" || { fail "could not read $path from $WORK"; continue; }
    elif [ -f "$path" ]; then
        cp "$path" "$file" || { fail "could not read $path"; continue; }
    else
        say "nothing to do: neither ${WORK:-a work branch} nor $(pwd) has $path"
        continue
    fi
    asked=$("$CUA" workflow refresh "$project" "$file" "$file" </dev/null 2>&1) ||
        { fail "could not ask Preconquer about $path: $(echo "$asked" | tail -n 1)"; continue; }
    name=$(echo "$asked" | sed -n 's/^not registered: \(.*\) (add it with .*/\1/p' | head -n 1)
    if [ -z "$name" ]; then
        say "registered: $(echo "$asked" | tail -n 1)"
        continue
    fi
    at=$(date '+%Y-%m-%d %H:%M:%S')
    say "'$name' is not registered for $project; registering it from $path"
    put=$("$CUA" workflow put "$project" "$file" </dev/null 2>&1) ||
        { fail "could not register '$name' from $path: $(echo "$put" | tail -n 1)"; continue; }
    id=$(echo "$put" | sed -n 's/^workflow \([0-9][0-9]*\) created: .*/\1/p' | head -n 1)
    say "registered '$name' again as workflow ${id:-?}: $(echo "$put" | head -n 1)"

    # The workflow lines of the log as they were when the loss was found: the project's store label, from the put.
    label=$(grep -h "workflow: put ${id:-x} in .* from a file: created" "$LOGS/preconquer.log" 2>/dev/null |
        tail -n 1 | sed -n 's/.* in \([^ ]*\) from a file: created$/\1/p')
    since=$(cat "$LOGS/preconquer.1.log" "$LOGS/preconquer.log" 2>/dev/null | head -n 1 | cut -c1-19)
    mkdir -p "$keep" || { fail "could not make $keep"; continue; }
    kept="$keep/$(date '+%Y%m%d-%H%M%S')-${id:-x}.log"
    {
        echo "# '$name' was not registered for $project at $at; registered again from $path as workflow ${id:-?}"
        echo "# Preconquer log kept since: ${since:-unknown}; workflow and routine lines of ${label:-this project} follow"
        cat "$LOGS/preconquer.1.log" "$LOGS/preconquer.log" 2>/dev/null |
            grep -e " workflow: " -e " routine: " -e " workflow-guard: " | grep -F -e "${label:-$(basename "$project")-}" -e "$name"
    } >"$kept"
    lines=$(grep -vc '^#' "$kept")
    say "kept $lines log line(s) in $kept"
    # The ticket is read in the app's language (Korean); the log lines stay as written.
    body="$at, 이 Mac에서 '$name' 워크플로우가 등록돼 있지 않아 $path 기준으로 다시 등록했습니다(워크플로우 ${id:-?}).
지워진 원인을 찾을 수 있게 그때의 워크플로우 로그를 붙입니다. 로그는 ${since:-알 수 없는 시각}부터 남아 있고, 전체 사본은 $kept 에 있습니다.

$(sed -n '3,$p' "$kept" | tail -n 40 | sed 's/^/    /')"
    made=$("$CUA" issue add "'$name' 워크플로우가 사라져 다시 등록했습니다" --body "$body" --project "$project" </dev/null 2>&1) ||
        { fail "no ticket left for '$name': $(echo "$made" | tail -n 1)"; continue; }
    say "ticket: $(echo "$made" | tail -n 1)"
done
exit "$failed"
