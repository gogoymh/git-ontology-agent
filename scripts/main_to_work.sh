#!/bin/sh
# Carries what reached main directly (external pull requests merged on GitHub) into the work branch right away, so the
# nightly 'Preconquer to main' run finds main already inside the work branch instead of clashing on it.
#
# Ran from the Preconquer workflow 'Main into preconquer' until it was removed (GOA-108); run it by hand in the project
# folder, whatever branch that folder has checked out:
#
#   branch="${PRECONQUER_WORK_BRANCH:-$(git config --get preconquer.workBranch)}"
#   git show "$branch:scripts/main_to_work.sh" | WORK_BRANCH="$branch" sh
#
# One run:
#   1. fetches main and the work branch from the remote. No git folder, no remote, or no main there: says why and
#      ends with status 0.
#   2. picks the base: the local work branch when it holds the remote one (missions merge into the local branch),
#      else the remote one. A local branch gone apart from the remote is left alone (status 0).
#   3. main already inside the base: nothing to do (status 0).
#   4. merges main into the base without touching any checkout (git merge-tree): a fast-forward when the base has
#      nothing of its own, else a merge commit naming the pull requests. A clash pushes nothing, names the files,
#      writes them with what each side changed there to the clash report ($GIT_COMMON_DIR/goa-main-to-work/clash.md)
#      and ends with status 0: the workflow's agent step, run only while the report exists, queues a
#      'Settle nightly clash' mission unless one is open. A run that finds no clash deletes the report.
#   5. moves the local work branch first (a fast-forward in the folder that has it checked out, else a checked
#      update-ref), so a mission merged meanwhile is never lost: if the branch moved, nothing is pushed and the next
#      run tries again. Then pushes the result to the remote work branch, never forced.
# Every line said also goes to the Preconquer log ($PRECONQUER_HOME, else ~/.preconquer, logs/preconquer.log).
# Status 1 only when git or the remote fails.
# Usage: [WORK_BRANCH=<branch>] [MAIN_BRANCH=main] sh main_to_work.sh [remote]
set -u
REMOTE="${1:-origin}"
# The work branch is the app's to name: Preconquer passes it to a routine and keeps it in the git config.
WORK="${WORK_BRANCH:-${PRECONQUER_WORK_BRANCH:-$(git config --get preconquer.workBranch)}}"
MAIN="${MAIN_BRANCH:-main}"
LOGS="${PRECONQUER_HOME:-$HOME/.preconquer}/logs"
say() {
    echo "[main-to-work] $*"
    mkdir -p "$LOGS" 2>/dev/null && echo "$(date '+%Y-%m-%d %H:%M:%S') $$ main-to-work: $*" >>"$LOGS/preconquer.log" 2>/dev/null
    return 0
}
fail() { say "FAILED: $*"; exit 1; }
idle() { say "nothing to do: $*"; exit 0; }
# Every git call costs a few ms of CPU (an Xcode shim on a Mac), so shas are shortened by the shell and the common
# git folder is asked for once, by the check below that this is a git folder at all.
short() { printf '%.10s\n' "$1"; }
# The clash report the workflow's agent step reads; gone whenever a run finds main merging cleanly.
report() { echo "$COMMON/goa-main-to-work/clash.md"; }
settled() {
    r=$(report)
    [ -f "$r" ] && rm -f "$r" && say "clash report removed: $MAIN no longer clashes with $WORK"
    return 0
}
# git commands that talk to the remote give up on a dead link instead of hanging the routine.
if [ -z "${GIT_SSH_COMMAND:-}" ] && [ -z "${GIT_SSH:-}" ] && [ -z "$(git config core.sshCommand 2>/dev/null)" ]; then
    export GIT_SSH_COMMAND="ssh -o ConnectTimeout=30 -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
fi
export GIT_HTTP_LOW_SPEED_LIMIT="${GIT_HTTP_LOW_SPEED_LIMIT:-1000}" GIT_HTTP_LOW_SPEED_TIME="${GIT_HTTP_LOW_SPEED_TIME:-60}"

COMMON=$(git rev-parse --git-common-dir 2>/dev/null) || idle "$(pwd) is not a git folder"
[ -n "$WORK" ] || idle "no work branch: neither WORK_BRANCH, PRECONQUER_WORK_BRANCH nor git config preconquer.workBranch names one"
git remote get-url "$REMOTE" >/dev/null 2>&1 || idle "no remote '$REMOTE' in $(pwd)"
# Fetch straight away: only a failed fetch asks the remote (one more round trip) whether a branch is missing there,
# which ends the run quietly, or the remote cannot be reached.
if ! out=$(git fetch -q "$REMOTE" "+refs/heads/$MAIN:refs/remotes/$REMOTE/$MAIN" "+refs/heads/$WORK:refs/remotes/$REMOTE/$WORK" 2>&1); then
    heads=$(git ls-remote --heads "$REMOTE" "$MAIN" "$WORK" 2>&1) || fail "could not reach $REMOTE: $(echo "$heads" | head -n 1)"
    echo "$heads" | grep -q "refs/heads/$MAIN\$" || idle "$REMOTE has no $MAIN branch"
    echo "$heads" | grep -q "refs/heads/$WORK\$" || idle "$REMOTE has no $WORK branch"
    fail "could not fetch $MAIN and $WORK from $REMOTE: $(echo "$out" | head -n 1)"
fi
tips=$(git rev-parse "refs/remotes/$REMOTE/$MAIN" "refs/remotes/$REMOTE/$WORK") || fail "no $REMOTE/$MAIN or $REMOTE/$WORK"
main=${tips%%[!0-9a-f]*}  # the first line
remote_work=${tips##*[!0-9a-f]}  # the last line

# The base: the local work branch when it holds the remote one, so missions merged only locally stay in.
local_work=$(git rev-parse -q --verify "refs/heads/$WORK" || true)
base=$remote_work
if [ -n "$local_work" ] && [ "$local_work" != "$remote_work" ]; then
    if git merge-base --is-ancestor "$remote_work" "$local_work"; then
        base=$local_work
    elif ! git merge-base --is-ancestor "$local_work" "$remote_work"; then
        idle "local $WORK ($(short "$local_work")) and $REMOTE/$WORK ($(short "$remote_work")) have gone apart; left for the nightly run"
    fi
fi

git merge-base --is-ancestor "$main" "$base" && settled && idle "$WORK ($(short "$base")) already holds $MAIN ($(short "$main"))"

# One log gives both the commit count and the subjects (a subject is always a single line).
subjects=$(git log --format=%s "$base..$main")
count=$(echo "$subjects" | grep -c '')
prs=$(echo "$subjects" | sed -n 's/^Merge pull request \(#[0-9][0-9]*\).*/\1/p' | sort -u | tr '\n' ' ' | sed 's/ $//')
say "$MAIN has $count commit(s) $WORK lacks${prs:+ (pull requests $prs)}"
if git merge-base --is-ancestor "$base" "$main"; then
    result=$main
    say "fast-forward $WORK $(short "$base") -> $(short "$main")"
    settled
else
    # Exit status 1 is a clash (conflicted files follow the tree line), above 1 an error.
    merged=$(git merge-tree --write-tree --name-only --no-messages "$base" "$main")
    status=$?
    if [ "$status" -eq 1 ]; then
        files=$(echo "$merged" | sed -n '2,$p' | sed '/^$/d')
        say "$MAIN clashes with $WORK in:"
        echo "$files" | sed 's/^/  /'
        r=$(report)
        mkdir -p "$(dirname "$r")" && {
            echo "# $MAIN clashes with $WORK"
            echo
            echo "- $MAIN: $(short "$main") ($REMOTE/$MAIN)${prs:+, pull requests $prs}"
            echo "- $WORK: $(short "$base")"
            echo "- missions only on $MAIN: $(echo "$subjects" | sed -n 's/.*Merge mission \([0-9][0-9]*\).*/\1/p' | sort -un | tr '\n' ' ' | sed 's/ $//')"
            echo
            echo "## Clashing files"
            echo "$files" | while IFS= read -r f; do
                echo
                echo "### $f"
                echo "$MAIN changed:"
                git log --oneline "$base..$main" -- "$f" | sed 's/^/  /'
                echo "$WORK changed:"
                git log --oneline "$main..$base" -- "$f" | sed 's/^/  /'
            done
        } >"$r.tmp" && mv "$r.tmp" "$r" && say "clash report written to $r"
        idle "nothing pushed; the next step queues a 'Settle nightly clash' mission unless one is open"
    fi
    [ "$status" -eq 0 ] || fail "git merge-tree could not merge: $merged"
    settled
    tree=$(echo "$merged" | head -n 1)
    result=$(git commit-tree "$tree" -p "$base" -p "$main" \
        -m "Merge $MAIN into $WORK${prs:+: pull requests $prs}" -m "$count commit(s) that reached $MAIN directly.") ||
        fail "could not make the merge commit"
    say "merge commit $(short "$result") of $MAIN into $WORK"
fi

# Local branch first: a mission merged meanwhile makes this refuse, and nothing is pushed.
if [ -n "$local_work" ]; then
    folder=$(git worktree list --porcelain | awk -v ref="branch refs/heads/$WORK" '/^worktree /{w=substr($0,10)} $0==ref{print w; exit}')
    if [ -n "$folder" ]; then
        [ "$(git -C "$folder" rev-parse HEAD)" = "$local_work" ] || idle "local $WORK moved during the run; trying again next run"
        said=$(git -C "$folder" merge -q --ff-only "$result" 2>&1) ||
            idle "local $WORK in $folder left at $(short "$local_work"): $(echo "$said" | head -n 1); nothing pushed"
        say "fast-forwarded local $WORK in $folder to $(short "$result")"
    else
        git update-ref "refs/heads/$WORK" "$result" "$local_work" || idle "local $WORK moved during the run; nothing pushed"
        say "moved local $WORK to $(short "$result")"
    fi
fi
out=$(git push -q "$REMOTE" "$result:refs/heads/$WORK" 2>&1) ||
    fail "$REMOTE/$WORK was not pushed (it moved since the fetch?): $(echo "$out" | head -n 1)"
# git push already moves $REMOTE/$WORK when the remote's fetch refspec maps it; fetch only when it did not.
[ "$(git rev-parse -q --verify "refs/remotes/$REMOTE/$WORK")" = "$result" ] ||
    git fetch -q "$REMOTE" "+refs/heads/$WORK:refs/remotes/$REMOTE/$WORK" 2>/dev/null || true
say "pushed $REMOTE/$WORK at $(short "$result")"
