#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Weekly issue-hygiene automation (#2134).

Two subcommands:

* ``stale`` — labels open issues with no activity for >90 days as ``stale``
  with a single comment, revives issues that receive new activity, and lists
  issues stale for >120 days in a summary comment on a dedicated tracking
  issue. Never auto-closes issues.
* ``reconcile-board`` — best-effort GitHub Projects v2 Status reconciliation
  (closed issue -> ``Done``; open issue in ``Todo`` with an open linked PR ->
  ``In progress``). Skips cleanly when ``GH_PROJECT_TOKEN`` is unset because
  the default Actions ``GITHUB_TOKEN`` lacks ``project`` scope on user-owned
  repositories.

Stdlib-only so scheduled runs need no ``setup-python`` or pip install.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

API_BASE = "https://api.github.com"
STALE_LABEL = "stale"
STALE_LABEL_COLOR = "cfd3d7"
STALE_LABEL_DESC = "No activity for >90 days — candidate for triage"
STALE_COMMENT_MARKER = "<!-- issue-hygiene:stale -->"
STALE_COMMENT_MARKER_PREFIX = "<!-- issue-hygiene:stale"
STALE_ACTIVITY_RE = re.compile(r"<!--\s*issue-hygiene:stale\s+last_activity=([^\s>]+)\s*-->")
BOT_LOGIN = "github-actions[bot]"
TRUSTED_AUTHOR_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
EDIT_GRACE_SECONDS = 60
TRACKER_MARKER = "<!-- issue-hygiene:tracker -->"
TRACKER_TITLE = "chore(github): stale issue triage tracker"
TRACKER_LABELS = ["infrastructure", "priority:P3"]

DEFAULT_STALE_DAYS = 90
DEFAULT_CLOSE_CANDIDATE_DAYS = 120
DEFAULT_PROJECT_NUMBER = 5

STALE_COMMENT_BODY_TEMPLATE = (
    "<!-- issue-hygiene:stale last_activity={last_activity} -->\n"
    "This issue has had no activity for over 90 days and has been marked `stale`.\n\n"
    "- If it is still relevant, leave a comment to remove the `stale` label.\n"
    "- Issues that remain stale for 30 more days (>120 days total) will be listed "
    "in the weekly stale-triage tracker for manual review. Issues are never auto-closed."
)

STALE_COMMENT_BODY = (
    f"{STALE_COMMENT_MARKER}\n"
    "This issue has had no activity for over 90 days and has been marked `stale`.\n\n"
    "- If it is still relevant, leave a comment to remove the `stale` label.\n"
    "- Issues that remain stale for 30 more days (>120 days total) will be listed "
    "in the weekly stale-triage tracker for manual review. Issues are never auto-closed."
)

TRACKER_ISSUE_BODY = (
    f"{TRACKER_MARKER}\n"
    "Automated weekly tracker for open issues that have been inactive for more than "
    "120 days (`stale` for >30 days after the 90-day mark).\n\n"
    "This workflow **never auto-closes** issues — review candidates below and close, "
    "reprioritize, or comment to revive them.\n\n"
    "Managed by `.github/workflows/issue-hygiene.yml` (#2134)."
)


@dataclass(frozen=True)
class IssueDecision:
    number: int
    title: str
    url: str
    priority: str
    updated_at: datetime
    days_inactive: int
    action: str  # "none" | "mark_stale" | "revive"
    close_candidate: bool


@dataclass(frozen=True)
class BoardUpdate:
    item_id: str
    issue_number: int
    current_status: str
    target_status: str
    target_option_id: str
    reason: str


def parse_iso8601(value: str) -> datetime:
    """Parse a GitHub ISO-8601 UTC timestamp (e.g. ``2026-01-01T00:00:00Z``)."""
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def extract_priority(labels: list[dict[str, Any]]) -> str:
    for label in labels:
        name = str(label.get("name", ""))
        if name.startswith("priority:P"):
            return name
    return "unlabeled"


def has_label(issue: dict[str, Any], name: str) -> bool:
    return any(str(lbl.get("name", "")).lower() == name.lower() for lbl in issue.get("labels", []))


def format_iso8601(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def format_stale_comment(last_activity: datetime) -> str:
    return STALE_COMMENT_BODY_TEMPLATE.format(last_activity=format_iso8601(last_activity))


def _is_bot_stale_comment(comment: dict[str, Any]) -> bool:
    login = str((comment.get("user") or {}).get("login", "")).lower()
    if login != BOT_LOGIN:
        return False
    return STALE_COMMENT_MARKER_PREFIX in str(comment.get("body", ""))


def _extract_recorded_activity(body: str) -> datetime | None:
    match = STALE_ACTIVITY_RE.search(body)
    if not match:
        return None
    try:
        return parse_iso8601(match.group(1))
    except ValueError:
        return None


def is_tracker_issue(issue: dict[str, Any], repo_owner: str = "") -> bool:
    title = str(issue.get("title", "")).strip()
    body = str(issue.get("body") or "")
    if TRACKER_MARKER not in body and title.lower() != TRACKER_TITLE.lower():
        return False
    login = str((issue.get("user") or {}).get("login", "")).lower()
    association = str(issue.get("author_association", "")).upper()
    if login == BOT_LOGIN:
        return True
    if repo_owner and login == repo_owner.lower():
        return True
    return association in TRUSTED_AUTHOR_ASSOCIATIONS


def classify_issue(
    issue: dict[str, Any],
    comments: list[dict[str, Any]],
    now: datetime,
    *,
    stale_days: int = DEFAULT_STALE_DAYS,
    close_candidate_days: int = DEFAULT_CLOSE_CANDIDATE_DAYS,
) -> IssueDecision:
    """Decide whether an open issue should be marked stale, revived, or listed (>120d)."""
    updated_at = parse_iso8601(issue["updated_at"])
    elapsed_days = (now - updated_at).total_seconds() / 86400.0
    days_inactive = max(0, int(elapsed_days))
    already_stale = has_label(issue, STALE_LABEL)
    extra_days = max(1, close_candidate_days - stale_days)

    base = {
        "number": int(issue["number"]),
        "title": str(issue["title"]),
        "url": str(issue.get("html_url", "")),
        "priority": extract_priority(issue.get("labels", [])),
        "updated_at": updated_at,
        "days_inactive": days_inactive,
    }

    if not already_stale:
        if elapsed_days > stale_days:
            return IssueDecision(
                **base,
                action="mark_stale",
                close_candidate=elapsed_days > close_candidate_days,
            )
        return IssueDecision(**base, action="none", close_candidate=False)

    # Issue already carries the `stale` label. Only trust stale markers posted
    # by github-actions[bot]; contributor comments (even quoting the marker)
    # count as human activity.
    bot_stale_comments = [c for c in comments if _is_bot_stale_comment(c)]
    human_comments = [parse_iso8601(c["created_at"]) for c in comments if not _is_bot_stale_comment(c)]

    latest_bot = max(bot_stale_comments, key=lambda c: parse_iso8601(c["created_at"])) if bot_stale_comments else None
    latest_human_at = max(human_comments) if human_comments else None

    if latest_bot is not None:
        bot_at = parse_iso8601(latest_bot["created_at"])
        commented_after_bot = latest_human_at is not None and latest_human_at > bot_at
        edited_after_bot = updated_at > bot_at + timedelta(seconds=EDIT_GRACE_SECONDS)
        if commented_after_bot or edited_after_bot:
            activity_at = max(t for t in (updated_at, latest_human_at) if t is not None)
            days_since_activity = (now - activity_at).total_seconds() / 86400.0
            if days_since_activity <= stale_days:
                return IssueDecision(**base, action="revive", close_candidate=False)
            return IssueDecision(
                **{**base, "updated_at": activity_at, "days_inactive": max(0, int(days_since_activity))},
                action="none",
                close_candidate=days_since_activity > close_candidate_days,
            )

        recorded_activity = _extract_recorded_activity(str(latest_bot.get("body", "")))
        if recorded_activity is not None:
            total_elapsed = (now - recorded_activity).total_seconds() / 86400.0
            return IssueDecision(
                **{**base, "updated_at": recorded_activity, "days_inactive": max(0, int(total_elapsed))},
                action="none",
                close_candidate=total_elapsed > close_candidate_days,
            )

        days_since_stale = (now - bot_at).total_seconds() / 86400.0
        total_inactive_days = stale_days + max(0, int(days_since_stale))
        return IssueDecision(
            **{**base, "days_inactive": max(days_inactive, total_inactive_days)},
            action="none",
            close_candidate=days_since_stale >= extra_days,
        )

    # Manually labeled `stale` without a bot comment.
    if elapsed_days <= stale_days:
        return IssueDecision(**base, action="revive", close_candidate=False)
    return IssueDecision(
        **base,
        action="none",
        close_candidate=elapsed_days > close_candidate_days,
    )


def format_tracker_comment(candidates: list[IssueDecision], now: datetime) -> str:
    """Build the Markdown summary comment for >120d stale issues."""
    date_str = now.strftime("%Y-%m-%d")
    lines = [
        f"## Weekly Stale Triage Summary ({date_str})",
        "",
        f"{len(candidates)} open issue(s) have been stale for more than 120 days "
        "(no auto-close — please review, close, or comment to revive):",
        "",
        "| Issue | Title | Priority | Last Activity | Inactive |",
        "|-------|-------|----------|---------------|----------|",
    ]
    for item in sorted(candidates, key=lambda d: (-d.days_inactive, d.number)):
        safe_title = item.title.replace("|", "\\|")
        last_activity = item.updated_at.strftime("%Y-%m-%d")
        lines.append(
            f"| #{item.number} | {safe_title} | `{item.priority}` | {last_activity} | ~{item.days_inactive}d |"
        )
    return "\n".join(lines) + "\n"


def compute_board_updates(
    items: list[dict[str, Any]],
    status_options: dict[str, str],
    target_repo: str,
) -> list[BoardUpdate]:
    """Compute safe, unidirectional Project v2 Status updates from issue/PR state.

    Rules:
    * Closed issue with Status != ``Done`` -> ``Done``
    * Open issue with Status in (empty, ``Todo``) and >= 1 open linked PR -> ``In progress``
    * Everything else (PR cards, draft items, issues from other repos, open issues
      already ``In progress`` or manually marked ``Done``) is left untouched.
    """
    in_progress_id = status_options.get("In progress")
    done_id = status_options.get("Done")
    updates: list[BoardUpdate] = []

    for item in items:
        content = item.get("content") or {}
        if content.get("__typename") != "Issue":
            continue
        repo_name = (content.get("repository") or {}).get("nameWithOwner")
        if repo_name and repo_name.lower() != target_repo.lower():
            continue

        number = int(content["number"])
        state = str(content.get("state", "")).upper()
        current_status = str((item.get("fieldValueByName") or {}).get("name") or "")

        if state == "CLOSED":
            if current_status != "Done" and done_id:
                updates.append(
                    BoardUpdate(
                        item_id=str(item["id"]),
                        issue_number=number,
                        current_status=current_status or "(empty)",
                        target_status="Done",
                        target_option_id=done_id,
                        reason="issue is closed",
                    )
                )
        elif state == "OPEN":
            linked_prs = ((content.get("closedByPullRequestsReferences") or {}).get("nodes")) or []
            open_prs = [pr for pr in linked_prs if str(pr.get("state", "")).upper() == "OPEN"]
            if open_prs and current_status in ("", "Todo") and in_progress_id:
                pr_nums = ", ".join(f"#{pr['number']}" for pr in open_prs)
                updates.append(
                    BoardUpdate(
                        item_id=str(item["id"]),
                        issue_number=number,
                        current_status=current_status or "(empty)",
                        target_status="In progress",
                        target_option_id=in_progress_id,
                        reason=f"open linked PR ({pr_nums})",
                    )
                )

    return updates


class GitHubClient:
    """Minimal stdlib GitHub REST + GraphQL client."""

    def __init__(self, token: str) -> None:
        self.token = token

    def _request(self, method: str, url: str, payload: dict[str, Any] | None = None) -> tuple[Any, dict[str, str]]:
        if not url.startswith("https://api.github.com/"):
            raise ValueError(f"Refusing non-GitHub API URL: {url}")
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(  # noqa: S310
            url,
            data=data,
            method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "joidy-issue-hygiene",
                **({"Content-Type": "application/json"} if data is not None else {}),
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            raw = resp.read().decode("utf-8")
            headers = {k.lower(): v for k, v in resp.headers.items()}
            return (json.loads(raw) if raw else None), headers

    def get_paginated(self, path: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        url: str | None = f"{API_BASE}{path}"
        while url:
            page, headers = self._request("GET", url)
            if isinstance(page, list):
                results.extend(page)
            url = _next_link(headers.get("link", ""))
        return results

    def post(self, path: str, payload: dict[str, Any]) -> Any:
        body, _ = self._request("POST", f"{API_BASE}{path}", payload)
        return body

    def delete(self, path: str) -> None:
        self._request("DELETE", f"{API_BASE}{path}")

    def graphql(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        body, _ = self._request("POST", f"{API_BASE}/graphql", {"query": query, "variables": variables or {}})
        if body.get("errors"):
            raise RuntimeError(f"GraphQL errors: {body['errors']}")
        return dict(body.get("data") or {})


def _next_link(link_header: str) -> str | None:
    for part in link_header.split(","):
        if 'rel="next"' in part:
            start = part.find("<")
            end = part.find(">")
            if start != -1 and end > start:
                return part[start + 1 : end]
    return None


def _append_step_summary(markdown: str) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with Path(summary_path).open("a", encoding="utf-8") as fh:
            fh.write(markdown)
            if not markdown.endswith("\n"):
                fh.write("\n")


def _ensure_stale_label(client: GitHubClient, repo: str, dry_run: bool) -> None:
    if dry_run:
        return
    try:
        client.post(
            f"/repos/{repo}/labels",
            {"name": STALE_LABEL, "color": STALE_LABEL_COLOR, "description": STALE_LABEL_DESC},
        )
    except urllib.error.HTTPError as exc:
        if exc.code != 422:  # 422 = already exists
            raise


def run_stale_triage(
    repo: str,
    token: str,
    *,
    stale_days: int = DEFAULT_STALE_DAYS,
    close_candidate_days: int = DEFAULT_CLOSE_CANDIDATE_DAYS,
    dry_run: bool = False,
) -> int:
    client = GitHubClient(token)
    now = datetime.now(UTC)

    raw_items = client.get_paginated(f"/repos/{repo}/issues?state=open&per_page=100")
    open_issues = [item for item in raw_items if "pull_request" not in item]

    owner = repo.split("/", 1)[0]
    tracker_issue: dict[str, Any] | None = None
    decisions: list[IssueDecision] = []

    for issue in open_issues:
        if is_tracker_issue(issue, repo_owner=owner):
            if tracker_issue is None:
                tracker_issue = issue
            continue
        comments: list[dict[str, Any]] = []
        if has_label(issue, STALE_LABEL):
            comments = client.get_paginated(f"/repos/{repo}/issues/{issue['number']}/comments?per_page=100")
        decisions.append(
            classify_issue(
                issue,
                comments,
                now,
                stale_days=stale_days,
                close_candidate_days=close_candidate_days,
            )
        )

    to_mark = [d for d in decisions if d.action == "mark_stale"]
    to_revive = [d for d in decisions if d.action == "revive"]
    candidates = [d for d in decisions if d.close_candidate]

    if to_mark:
        _ensure_stale_label(client, repo, dry_run)
        for item in to_mark:
            print(f"[mark_stale] #{item.number} ({item.days_inactive}d inactive): {item.title}")
            if not dry_run:
                client.post(f"/repos/{repo}/issues/{item.number}/labels", {"labels": [STALE_LABEL]})
                existing_comments = client.get_paginated(
                    f"/repos/{repo}/issues/{item.number}/comments?per_page=100"
                )
                cycle_activity = format_iso8601(item.updated_at)
                already_commented_this_cycle = any(
                    _is_bot_stale_comment(c) and f"last_activity={cycle_activity}" in str(c.get("body", ""))
                    for c in existing_comments
                )
                if not already_commented_this_cycle:
                    client.post(
                        f"/repos/{repo}/issues/{item.number}/comments",
                        {"body": format_stale_comment(item.updated_at)},
                    )

    for item in to_revive:
        print(f"[revive] #{item.number} (active again): {item.title}")
        if not dry_run:
            try:
                client.delete(
                    f"/repos/{repo}/issues/{item.number}/labels/{urllib.parse.quote(STALE_LABEL, safe='')}"
                )
            except urllib.error.HTTPError as exc:
                if exc.code != 404:
                    raise

    if candidates:
        comment_body = format_tracker_comment(candidates, now)
        print(f"[close_candidates] {len(candidates)} issue(s) stale >{close_candidate_days}d")
        if not dry_run:
            if tracker_issue is None:
                tracker_issue = client.post(
                    f"/repos/{repo}/issues",
                    {
                        "title": TRACKER_TITLE,
                        "body": TRACKER_ISSUE_BODY,
                        "labels": TRACKER_LABELS,
                    },
                )
            client.post(f"/repos/{repo}/issues/{tracker_issue['number']}/comments", {"body": comment_body})

    mode = " (dry-run)" if dry_run else ""
    summary = (
        f"### Issue Hygiene — Stale Triage{mode}\n\n"
        f"- Open issues audited: **{len(decisions)}**\n"
        f"- Newly marked `stale` (>{stale_days}d): **{len(to_mark)}**\n"
        f"- Revived (`stale` removed): **{len(to_revive)}**\n"
        f"- Close candidates (>{close_candidate_days}d, listed on tracker): **{len(candidates)}**\n"
    )
    print(summary)
    _append_step_summary(summary)
    return 0


PROJECT_QUERY = """
query($owner: String!, $number: Int!, $cursor: String) {
  user(login: $owner) {
    projectV2(number: $number) {
      id
      title
      field(name: "Status") {
        ... on ProjectV2SingleSelectField {
          id
          options { id name }
        }
      }
      items(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          fieldValueByName(name: "Status") {
            ... on ProjectV2ItemFieldSingleSelectValue { name optionId }
          }
          content {
            __typename
            ... on Issue {
              number
              state
              repository { nameWithOwner }
              closedByPullRequestsReferences(first: 10, includeClosedPrs: false) {
                nodes { number state }
              }
            }
          }
        }
      }
    }
  }
}
"""

UPDATE_STATUS_MUTATION = """
mutation($projectId: ID!, $itemId: ID!, $fieldId: ID!, $optionId: String!) {
  updateProjectV2ItemFieldValue(
    input: {
      projectId: $projectId
      itemId: $itemId
      fieldId: $fieldId
      value: { singleSelectOptionId: $optionId }
    }
  ) {
    projectV2Item { id }
  }
}
"""


def run_board_reconcile(
    repo: str,
    token: str | None,
    *,
    project_number: int = DEFAULT_PROJECT_NUMBER,
    dry_run: bool = False,
) -> int:
    if not token:
        msg = (
            "### Issue Hygiene — Board Reconciliation (skipped)\n\n"
            "`GH_PROJECT_TOKEN` secret is not configured. The default Actions `GITHUB_TOKEN` "
            "lacks `project` scope for user-owned Projects v2, so board Status reconciliation "
            "is skipped cleanly.\n"
        )
        print(msg)
        _append_step_summary(msg)
        return 0

    owner = repo.split("/", 1)[0]
    client = GitHubClient(token)

    all_items: list[dict[str, Any]] = []
    project_id = ""
    field_id = ""
    status_options: dict[str, str] = {}
    cursor: str | None = None

    while True:
        data = client.graphql(PROJECT_QUERY, {"owner": owner, "number": project_number, "cursor": cursor})
        project = ((data.get("user") or {}).get("projectV2")) or None
        if project is None:
            print(f"Project #{project_number} for owner '{owner}' not accessible with provided token — skipping.")
            return 0
        project_id = str(project["id"])
        field = project.get("field") or {}
        field_id = str(field.get("id", ""))
        status_options = {str(opt["name"]): str(opt["id"]) for opt in field.get("options", [])}
        items_conn = project.get("items") or {}
        all_items.extend(items_conn.get("nodes") or [])
        page_info = items_conn.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")

    updates = compute_board_updates(all_items, status_options, target_repo=repo)
    for upd in updates:
        print(
            f"[board] #{upd.issue_number}: {upd.current_status} -> {upd.target_status} ({upd.reason})"
        )
        if not dry_run:
            client.graphql(
                UPDATE_STATUS_MUTATION,
                {
                    "projectId": project_id,
                    "itemId": upd.item_id,
                    "fieldId": field_id,
                    "optionId": upd.target_option_id,
                },
            )

    mode = " (dry-run)" if dry_run else ""
    summary = (
        f"### Issue Hygiene — Board Reconciliation{mode}\n\n"
        f"- Project items inspected: **{len(all_items)}**\n"
        f"- Status updates applied: **{len(updates)}**\n"
    )
    print(summary)
    _append_step_summary(summary)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Joidy weekly issue-hygiene automation (#2134).")
    sub = parser.add_subparsers(dest="command", required=True)

    stale_p = sub.add_parser("stale", help="Run 90d stale labeling and 120d tracker summary.")
    stale_p.add_argument("--repo", default=os.environ.get("GH_REPO", ""))
    stale_p.add_argument("--stale-days", type=int, default=DEFAULT_STALE_DAYS)
    stale_p.add_argument("--close-candidate-days", type=int, default=DEFAULT_CLOSE_CANDIDATE_DAYS)
    stale_p.add_argument("--dry-run", action="store_true")

    board_p = sub.add_parser("reconcile-board", help="Reconcile Project v2 Status with issue/PR state.")
    board_p.add_argument("--repo", default=os.environ.get("GH_REPO", ""))
    board_p.add_argument("--project-number", type=int, default=DEFAULT_PROJECT_NUMBER)
    board_p.add_argument("--dry-run", action="store_true")

    args = parser.parse_args(argv)
    if not args.repo or "/" not in args.repo:
        print("Error: --repo (or GH_REPO env var) must be set to 'owner/name'.", file=sys.stderr)
        return 2

    if args.command == "stale":
        token = os.environ.get("GH_TOKEN", "")
        if not token:
            print("Error: GH_TOKEN environment variable is required.", file=sys.stderr)
            return 2
        return run_stale_triage(
            args.repo,
            token,
            stale_days=args.stale_days,
            close_candidate_days=args.close_candidate_days,
            dry_run=args.dry_run,
        )

    return run_board_reconcile(
        args.repo,
        os.environ.get("GH_PROJECT_TOKEN", "").strip() or None,
        project_number=args.project_number,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    sys.exit(main())
