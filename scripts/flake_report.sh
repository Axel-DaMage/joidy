#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Weekly flake-rate metric (#2116).
#
# Tally, over the last DAYS days (default 7), how often each job name
# failed across recent CI workflow runs — written to stdout as Markdown
# (the workflow pipes it into $GITHUB_STEP_SUMMARY). Matrix legs keep their
# index in the job name, so e2e shard flakiness is visible per leg.
#
# Runs with the read-only GITHUB_TOKEN (actions: read) — no secrets.
# Bounded: inspects at most MAX_RUNS failed/cancelled runs (default 60).
set -euo pipefail

REPO="${GH_REPO:-${GITHUB_REPOSITORY:?GH_REPO or GITHUB_REPOSITORY required}}"
# Workflow to scan (filename or id under .github/workflows/). Defaults to
# the main CI workflow — that is where the e2e shard legs live.
WORKFLOW="${WORKFLOW:-ci.yml}"
DAYS="${DAYS:-7}"
MAX_RUNS="${MAX_RUNS:-60}"

# Portable "N days ago" (GNU -d vs BSD -v).
SINCE="$(date -u -d "-${DAYS} days" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -v-"${DAYS}"d +%Y-%m-%dT%H:%M:%SZ)"

echo "## Flake metric — \`${WORKFLOW}\` failures since ${SINCE}"
echo ""

# Recent run ids for this workflow. NOTE: the `created` filter must ride in
# the URL — `gh api -f "created=>=…"` gets mangled into a 404. Fail loudly
# on API errors instead of masquerading as a clean week.
RUN_IDS="$(gh api "repos/${REPO}/actions/workflows/${WORKFLOW}/runs?created=>=${SINCE}&per_page=100" \
    --jq '[.workflow_runs[] | select(.conclusion == "failure" or .conclusion == "cancelled")][0:'"$MAX_RUNS"'][] | .id')"

if [ -z "$RUN_IDS" ]; then
    echo "No failed/cancelled workflow runs in the window — clean week."
    exit 0
fi

declare -A JOB_FAILURES=()
declare -A JOB_CONCLUSIONS=()
RUN_COUNT=0
for run_id in $RUN_IDS; do
    RUN_COUNT=$((RUN_COUNT + 1))
    # Job name includes the matrix index, e.g. "Frontend E2E (Playwright) (3)".
    while IFS=$'\t' read -r job_name conclusion; do
        if [ "$conclusion" = "success" ] || [ "$conclusion" = "skipped" ]; then
            continue
        fi
        JOB_FAILURES["$job_name"]=$((${JOB_FAILURES["$job_name"]:-0} + 1))
        JOB_CONCLUSIONS["$job_name"]="${JOB_CONCLUSIONS["$job_name"]:-} $conclusion"
    done < <(gh api "repos/${REPO}/actions/runs/${run_id}/jobs?per_page=100" \
        --jq '.jobs[] | [.name, .conclusion] | @tsv' 2>/dev/null || true)
done

echo "Inspected ${RUN_COUNT} failed/cancelled run(s)."
echo ""
echo "| Job | Non-green legs | Conclusions |"
echo "|-----|----------------|-------------|"
for job in "${!JOB_FAILURES[@]}"; do
    printf '%s\t%s\t%s\n' "${JOB_FAILURES[$job]}" "$job" "$(echo "${JOB_CONCLUSIONS[$job]}" | xargs)"
done | sort -rn | while IFS=$'\t' read -r count job conclusions; do
    printf '| %s | %s | %s |\n' "$job" "$count" "$conclusions"
done

echo ""
echo "A job that repeatedly appears here while its PR-leg retries turn green is a flake candidate — see the 'Flaky e2e shard' annotations (#2116)."
