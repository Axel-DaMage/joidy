#!/usr/bin/env bash
# Writes `docs_only` and `base` to $GITHUB_OUTPUT (see action.yml).
# Any API failure, truncated or empty diff yields docs_only=false, so an
# unknown change always gets full CI.
set -uo pipefail

# Paths that cannot affect the app. Anything unlisted keeps full CI.
# aur/ is deliberately NOT listed (#2327): the PKGBUILD is a distribution
# artifact gated by dist-smoke.yml, not documentation — a docs_only PR
# touching it must not skip the sbom/security legs.
DOCS_RE='^(docs/|\.reuse/|LICENSE|NOTICE|CHANGELOG|(\.github/|docs/)?CODEOWNERS$|\.gitignore$|\.gitattributes$|\.mailmap$|\.editorconfig$|\.trivyignore$|\.pre-commit-config\.yaml$|REUSE\.toml$)|\.(md|markdown)$'
# CI definitions are never docs, whatever their extension.
CI_RE='^\.github/(workflows|actions)/'

finish() {
  echo "docs_only=$1 (base: ${BASE:-unknown}) — $2"
  {
    echo "docs_only=$1"
    echo "base=${BASE:-}"
  } >> "$GITHUB_OUTPUT"
  exit 0
}

BASE=""
case "$GITHUB_EVENT_NAME" in
  pull_request)
    BASE="$PR_BASE_SHA"
    HEAD="$PR_HEAD_SHA"
    STATUSES='["ahead","diverged"]'
    ;;
  push)
    # Diff against the last commit this workflow verified, not
    # `event.before`: the concurrency group drops queued push runs, so a
    # docs push can supersede a code push that never ran, and a green
    # docs-only run must not hide a red code commit from release.yml.
    WORKFLOW="${GITHUB_WORKFLOW_REF%%@*}"
    WORKFLOW="${WORKFLOW##*/}"
    BASE="$(gh api --method GET "repos/${GITHUB_REPOSITORY}/actions/workflows/${WORKFLOW}/runs" \
      -f branch="$GITHUB_REF_NAME" -f event=push -f status=success -f per_page=1 \
      --jq '.workflow_runs[0].head_sha // ""')" || BASE=""
    HEAD="$GITHUB_SHA"
    STATUSES='["ahead"]'
    ;;
  *) finish false "full coverage on $GITHUB_EVENT_NAME events" ;;
esac
[ -n "$BASE" ] || finish false "no base commit to compare against"

# The compare API caps `files` at 300. Renames also count their old path,
# so moving code into docs/ is not a docs-only change.
if ! CHANGED="$(gh api "repos/${GITHUB_REPOSITORY}/compare/${BASE}...${HEAD}" \
  --jq "if (.status | IN(${STATUSES}[])) and ((.files | length) < 300)
        then .files[] | .filename, (.previous_filename // empty)
        else empty end")"; then
  # Unknown diff => no trustworthy base: emit base empty so consumers fall
  # back to full coverage instead of scoping against a guessed range.
  BASE=""
  finish false "compare API failed"
fi
if [ -z "$CHANGED" ]; then
  BASE=""
  finish false "diff is empty, truncated or not a fast-forward"
fi

printf 'Changed files:\n%s\n' "$CHANGED"
if grep -qE "$CI_RE" <<< "$CHANGED"; then
  finish false "CI definitions changed"
fi
if grep -qvE "$DOCS_RE" <<< "$CHANGED"; then
  finish false "non-docs files changed"
fi
finish true "every changed file is docs/metadata"
