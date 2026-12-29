# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for scripts/issue_hygiene.py (#2134)."""

from __future__ import annotations

import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import issue_hygiene as ih  # noqa: E402


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _issue(
    number: int,
    *,
    days_ago: int,
    now: datetime,
    labels: list[str] | None = None,
    title: str = "Sample issue",
    body: str = "",
    author: str = "Axel-DaMage",
    association: str = "OWNER",
) -> dict:
    return {
        "number": number,
        "title": title,
        "body": body,
        "user": {"login": author},
        "author_association": association,
        "html_url": f"https://github.com/Axel-DaMage/joidy/issues/{number}",
        "updated_at": _iso(now - timedelta(days=days_ago)),
        "labels": [{"name": name} for name in (labels or ["priority:P2"])],
    }


def _bot_comment(now: datetime, *, posted_days_ago: int, last_activity_days_ago: int | None = None) -> dict:
    if last_activity_days_ago is not None:
        body = ih.format_stale_comment(now - timedelta(days=last_activity_days_ago))
    else:
        body = ih.STALE_COMMENT_BODY
    return {
        "user": {"login": ih.BOT_LOGIN},
        "body": body,
        "created_at": _iso(now - timedelta(days=posted_days_ago)),
    }


def _human_comment(now: datetime, *, posted_days_ago: int, body: str = "Still working on this!", login: str = "alice") -> dict:
    return {
        "user": {"login": login},
        "body": body,
        "created_at": _iso(now - timedelta(days=posted_days_ago)),
    }


class TestStaleClassification(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)

    def test_fresh_issue_no_action(self) -> None:
        decision = ih.classify_issue(_issue(1, days_ago=45, now=self.now), [], self.now)
        self.assertEqual(decision.action, "none")
        self.assertFalse(decision.close_candidate)

    def test_boundary_90_days_not_yet_stale(self) -> None:
        decision = ih.classify_issue(_issue(2, days_ago=90, now=self.now), [], self.now)
        self.assertEqual(decision.action, "none")
        self.assertFalse(decision.close_candidate)

    def test_over_90_days_marked_stale(self) -> None:
        decision = ih.classify_issue(_issue(3, days_ago=95, now=self.now), [], self.now)
        self.assertEqual(decision.action, "mark_stale")
        self.assertFalse(decision.close_candidate)

    def test_over_120_days_unlabeled_marked_stale_and_candidate(self) -> None:
        decision = ih.classify_issue(_issue(4, days_ago=135, now=self.now), [], self.now)
        self.assertEqual(decision.action, "mark_stale")
        self.assertTrue(decision.close_candidate)

    def test_already_stale_under_30_days_no_duplicate_comment(self) -> None:
        issue = _issue(5, days_ago=10, now=self.now, labels=["stale", "priority:P3"])
        comments = [_bot_comment(self.now, posted_days_ago=10, last_activity_days_ago=102)]
        decision = ih.classify_issue(issue, comments, self.now)
        self.assertEqual(decision.action, "none")
        self.assertFalse(decision.close_candidate)

    def test_already_stale_30_days_after_bot_comment_becomes_close_candidate(self) -> None:
        issue = _issue(6, days_ago=31, now=self.now, labels=["stale", "priority:P3"])
        comments = [_bot_comment(self.now, posted_days_ago=31, last_activity_days_ago=125)]
        decision = ih.classify_issue(issue, comments, self.now)
        self.assertEqual(decision.action, "none")
        self.assertTrue(decision.close_candidate)
        self.assertGreaterEqual(decision.days_inactive, 120)

    def test_already_stale_revived_by_human_comment(self) -> None:
        issue = _issue(7, days_ago=2, now=self.now, labels=["stale", "priority:P2"])
        comments = [
            _bot_comment(self.now, posted_days_ago=20, last_activity_days_ago=115),
            _human_comment(self.now, posted_days_ago=2),
        ]
        decision = ih.classify_issue(issue, comments, self.now)
        self.assertEqual(decision.action, "revive")
        self.assertFalse(decision.close_candidate)

    def test_already_stale_revived_by_issue_edit_without_comment(self) -> None:
        issue = _issue(11, days_ago=3, now=self.now, labels=["stale", "priority:P2"])
        comments = [_bot_comment(self.now, posted_days_ago=20, last_activity_days_ago=115)]
        decision = ih.classify_issue(issue, comments, self.now)
        self.assertEqual(decision.action, "revive")
        self.assertFalse(decision.close_candidate)

    def test_over_120_days_candidate_persists_after_labeling(self) -> None:
        # Labeled 7 days ago when already 135 days inactive -> still 142d inactive now.
        issue = _issue(12, days_ago=7, now=self.now, labels=["stale", "priority:P3"])
        comments = [_bot_comment(self.now, posted_days_ago=7, last_activity_days_ago=142)]
        decision = ih.classify_issue(issue, comments, self.now)
        self.assertEqual(decision.action, "none")
        self.assertTrue(decision.close_candidate)
        self.assertGreaterEqual(decision.days_inactive, 140)

    def test_contributor_spoofed_marker_does_not_reset_bot_clock(self) -> None:
        # Contributor quotes the stale marker; treated as human activity (revives),
        # not as a fresh bot warning that resets aging.
        issue = _issue(13, days_ago=1, now=self.now, labels=["stale", "priority:P3"])
        comments = [
            _bot_comment(self.now, posted_days_ago=40, last_activity_days_ago=135),
            _human_comment(self.now, posted_days_ago=1, body=ih.format_stale_comment(self.now), login="external-user"),
        ]
        decision = ih.classify_issue(issue, comments, self.now)
        self.assertEqual(decision.action, "revive")
        self.assertFalse(decision.close_candidate)

    def test_repeat_stale_cycle_uses_new_activity_not_old_warning(self) -> None:
        # Cycle 1 warned 300d ago; revived 100d ago; newly warned 5d ago with last_activity=100d.
        issue = _issue(14, days_ago=5, now=self.now, labels=["stale", "priority:P3"])
        comments = [
            _bot_comment(self.now, posted_days_ago=300, last_activity_days_ago=395),
            _human_comment(self.now, posted_days_ago=100, body="Reviving"),
            _bot_comment(self.now, posted_days_ago=5, last_activity_days_ago=100),
        ]
        decision = ih.classify_issue(issue, comments, self.now)
        self.assertEqual(decision.action, "none")
        self.assertFalse(decision.close_candidate)
        self.assertEqual(decision.days_inactive, 100)

    def test_manually_labeled_stale_over_120_days_is_candidate(self) -> None:
        issue = _issue(8, days_ago=125, now=self.now, labels=["stale", "priority:P3"])
        decision = ih.classify_issue(issue, [], self.now)
        self.assertEqual(decision.action, "none")
        self.assertTrue(decision.close_candidate)

    def test_tracker_issue_detection_requires_trusted_author(self) -> None:
        bot_tracker = _issue(
            99,
            days_ago=200,
            now=self.now,
            title=ih.TRACKER_TITLE,
            body=ih.TRACKER_ISSUE_BODY,
            author=ih.BOT_LOGIN,
            association="NONE",
        )
        self.assertTrue(ih.is_tracker_issue(bot_tracker, repo_owner="Axel-DaMage"))

        untrusted_spoof = _issue(
            101,
            days_ago=1,
            now=self.now,
            title=ih.TRACKER_TITLE,
            body=ih.TRACKER_ISSUE_BODY,
            author="random-user",
            association="NONE",
        )
        self.assertFalse(ih.is_tracker_issue(untrusted_spoof, repo_owner="Axel-DaMage"))

        normal = _issue(100, days_ago=200, now=self.now, title="Other issue")
        self.assertFalse(ih.is_tracker_issue(normal, repo_owner="Axel-DaMage"))

    def test_format_tracker_comment_table(self) -> None:
        decision = ih.classify_issue(
            _issue(42, days_ago=140, now=self.now, labels=["priority:P3"], title="Old | pipe title"),
            [],
            self.now,
        )
        body = ih.format_tracker_comment([decision], self.now)
        self.assertIn("2026-12-28", body)
        self.assertIn("#42", body)
        self.assertIn("Old \\| pipe title", body)
        self.assertIn("`priority:P3`", body)
        self.assertIn("no auto-close", body)


class TestBoardReconciliation(unittest.TestCase):
    def setUp(self) -> None:
        self.options = {"Todo": "opt-todo", "In progress": "opt-wip", "Done": "opt-done"}
        self.repo = "Axel-DaMage/joidy"

    def _board_item(
        self,
        item_id: str,
        *,
        number: int,
        state: str,
        status: str | None,
        open_prs: list[int] | None = None,
        typename: str = "Issue",
        repo: str = "Axel-DaMage/joidy",
    ) -> dict:
        if typename != "Issue":
            return {"id": item_id, "fieldValueByName": {"name": status}, "content": {"__typename": typename}}
        return {
            "id": item_id,
            "fieldValueByName": {"name": status} if status is not None else None,
            "content": {
                "__typename": "Issue",
                "number": number,
                "state": state,
                "repository": {"nameWithOwner": repo},
                "closedByPullRequestsReferences": {
                    "nodes": [{"number": pr, "state": "OPEN"} for pr in (open_prs or [])]
                },
            },
        }

    def test_closed_issue_moves_to_done(self) -> None:
        items = [self._board_item("I1", number=10, state="CLOSED", status="In progress")]
        updates = ih.compute_board_updates(items, self.options, self.repo)
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0].target_status, "Done")
        self.assertEqual(updates[0].target_option_id, "opt-done")

    def test_open_issue_in_todo_with_open_pr_moves_to_in_progress(self) -> None:
        items = [self._board_item("I2", number=11, state="OPEN", status="Todo", open_prs=[2165])]
        updates = ih.compute_board_updates(items, self.options, self.repo)
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0].target_status, "In progress")
        self.assertEqual(updates[0].target_option_id, "opt-wip")
        self.assertIn("#2165", updates[0].reason)

    def test_open_issue_already_in_progress_or_no_pr_is_noop(self) -> None:
        items = [
            self._board_item("I3", number=12, state="OPEN", status="In progress", open_prs=[2166]),
            self._board_item("I4", number=13, state="OPEN", status="Todo", open_prs=[]),
            self._board_item("I5", number=14, state="CLOSED", status="Done"),
            self._board_item("I6", number=15, state="OPEN", status="Todo", typename="PullRequest"),
            self._board_item("I7", number=16, state="CLOSED", status="Todo", repo="other/repo"),
        ]
        updates = ih.compute_board_updates(items, self.options, self.repo)
        self.assertEqual(updates, [])

    def test_reconcile_skips_cleanly_without_token(self) -> None:
        rc = ih.run_board_reconcile(self.repo, token=None, project_number=5, dry_run=True)
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
