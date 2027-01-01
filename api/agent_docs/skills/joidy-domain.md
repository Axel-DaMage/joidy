---
pack: joidy-domain
version: 1
release: 2.5.1
description: Joidy domain model — goals/objectives state machine, XP economy, levels and plant, streaks/freezes, daily ritual, integrations catalog.
sources: docs/gamification.md, api/models/goal.py, api/models/personal_streaks.py, api/services/goal_service.py, api/services/gamification_engine.py, api/services/xp_curve.py, api/services/personal_streak_service.py, api/routers/ritual.py, api/routers/goals.py, api/routers/gamification.py
claims: GoalState, GoalTemporality, GoalMeasurement, GoalFailConfig, GoalContext, evaluate_active_goals, process_event, award_ritual_event, xp_table_json, ritual_day_cutoff_hour, streak_freeze_max_stock, MAX_LEVEL, GRACE_PERIOD_DAYS, PersonalStreak, plan_mode, get_ritual_day
---
<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Skill pack: joidy-domain

How Joidy models objectives/goals, gamification, streaks, the daily ritual
and integrations. Normative references: `docs/gamification.md`,
`api/models/goal.py`, `api/services/goal_service.py`,
`api/services/gamification_engine.py`.

## 1. Goals (objectives)

Model: `api/models/goal.py`. Enums:

- `GoalTemporality`: `DAILY`, `WEEKLY`, `MONTHLY`, `ANNUAL`, `ONEOFF`.
- `GoalMeasurement`: `COUNT`, `BOOLEAN`, `PERCENT` — how `current_value`
  vs `target_value` progress is interpreted.
- `GoalState`: `INBOX` → `ACTIVE` → terminal `COMPLETED` / `FAILED`;
  `PAUSED` and `CANCELLED` are operator-controlled.
- `GoalFailConfig` (what happens when a periodic goal expires short of
  target): `STATIC` (→ `FAILED`), `ROLLOVER` (resets period seamlessly,
  no FAILED history entry), `SNOWBALL` (marks period FAILED and spawns an
  ACTIVE successor with `target += shortfall`).
- `GoalContext` (execution-queue slot, #1197): `ANY`, `MORNING`, `NIGHT`.

Goal files in the vault carry the same fields as line-oriented frontmatter
(see `obsidian-vault` pack §3) and two-way sync via
`sync_goals_from_note`.

### State transitions

`evaluate_active_goals` (`api/services/goal_service.py`) runs on the
periodic background pass (`run_goal_evaluation_pass`, #1519) — never inside
a GET. Expiry is calendar-based: DAILY ends on its `created_at` day,
WEEKLY after ≥7 days, MONTHLY after ~30 days, ANNUAL at year boundary.
On expiry: `progress >= target_value` → `COMPLETED` (+`is_completed`,
`completed_at`); else `fail_config` decides. `ONEOFF` goals never expire —
they complete when progress reaches target.

User-driven transitions: `POST /goals/{id}/complete` (awards
`goal_completed` XP), `/fail`, `/pause`, `/resume`, `/checkin`
(progress increments), `resolve-removal` (`CANCELLED` vs restore).
`/goals/execution-queue` and `/goals/review/*` drive the execution and
weekly-review surfaces.

## 2. XP economy

All gamified mutations go through `process_event()` in
`api/services/gamification_engine.py`: award XP → update streak →
recompute level + plant stage → return `GamificationResult`.

Base XP (`DEFAULT_XP_TABLE`, overridable per event via `xp_<event_type>`
in `system_config`, or in bulk via env `xp_table_json`):

| Event | XP | Notes |
|-------|----|-------|
| note_created | 10 | substance floor `xp_min_note_chars` (<12 chars → 0) |
| note_edited | 5 | floor `xp_min_edit_delta_chars` (<50 → 0) |
| tag_added | 3 | shares the note's floor |
| tag_accepted_ai | 4 | |
| topic_connected | 8 | |
| pomodoro_completed | 15 | min 20 min; dedup `pomodoro:<uuid>` |
| goal_completed | 50 | |
| daily_activity | 15 | paid once/day *with* the first meaningful event — the `/gamification/ping` alone mints nothing |
| note_imported_obsidian | 2 | decay-exempt |
| calendar_task_completed(_no_time) | 5 / 3 | |
| day_fully_planned | 15 | pays for *execution*, historic name (#1235) |
| strava_activity / strava_weekly_bonus | 5 / 25 | dedup'd |
| ritual_startup_completed / _fast | 10 / 5 | once per ritual day |
| ritual_primary_completed | 40 | only when a real plan exists |
| ritual_day_closed | 10 | |
| ritual_streak_milestone_7/30/100/365 | 100 | |
| streak_milestone_7/30/100/365 | 75/300/1000/4000 | also grants +1 freeze |
| focus_clean_session | 25 | dedup per session id |
| streak_freeze_earned / _consumed | 0 | ledger rows (audit) |
| note_deleted | −XP | reverses note's lifetime XP; ledger row, bypasses `process_event` |

### Diminishing returns

Same event type repeats within a logical day pay `decay_factor ** (n-1)`
(`xp_decay_factor` = 0.65, `xp_decay_free_after` = 12 → 0 beyond). First
occurrence is always full price. Exempt (`WEIGHTING_EXEMPT_EVENTS`):
ritual events, weekly bonuses, `daily_activity`, `day_fully_planned`,
milestones, ledger rows, Obsidian imports.

### Idempotency and floors

`dedup_key` + partial unique index `(event_type, dedup_key)` on
`xp_events` — a raced insert becomes `IntegrityError` → no-op. Light
content awards 0 and leaves no ledger row.

## 3. Levels and plant

`api/services/xp_curve.py`: `MAX_LEVEL = 100`, geometric curve
`xp_for_level(n) = base * growth^(n-1)` with `DEFAULT_CURVE_BASE_XP = 2.5`,
`DEFAULT_CURVE_GROWTH = 2**0.1` (≈33 244 XP total to cap; reaching level 90
costs ~50% of the journey). Level is denormalized in `user_stats.level`.
Plant stages (semilla → árbol) are derived from the curve at levels
`1, 15, 30, 50, 70, 88, 100`; thresholds/names overridable via
`plant_stage_<i>` keys.

## 4. Global activity streak

`user_stats` fields: `current_streak`, `longest_streak`,
`last_activity_date`, `streak_freezes` (+earned/used counters).

- **Logical day** rolls at `ritual_day_cutoff_hour` (default 04:00) in
  `user_timezone` — activity between midnight and cutoff counts for the
  previous day (`services.timezone_utils.get_ritual_day`).
- Only `DEFAULT_STREAK_ADVANCING_EVENTS` (notes, tags, pomodoros, goals,
  calendar tasks, Strava, ritual) advance the streak; passive traffic
  (ping, imports, milestones, ledger) does not. Overridable via
  `streak_advancing_events`.
- **Grace period**: `GRACE_PERIOD_DAYS = 1` — one missed day per week is
  forgiven (streak preserved, doesn't grow).
- **Freezes**: beyond grace, stocked freezes cover unforgiven days
  1:1 (`streak_freeze_consumed`); insufficient stock → streak resets to 1.
  Earned +1 per streak milestone, max stock `streak_freeze_max_stock` = 3.
  `POST /gamification/streak/freeze` spends one manually for today.
- Endpoints: `GET /gamification/stats`, `/streak-history`,
  `/recent-events`; `POST /ping`, `/pomodoro`, `/streak/freeze`.

## 5. Personal streaks

`api/models/personal_streaks.py` — `PersonalStreak` rows are **independent
of the global streak**: own `freeze_count` (per-streak, not the global
stock), `frequency` (daily/weekly/monthly) + `frequency_days`, `emoji`,
categories. Endpoints: `POST /personal-streaks/{id}/checkin` (note, mood,
check_date), `DELETE .../checkin`, `/freeze`, `/fail-day`,
`GET /{id}/history`, `/categories`, `/stats`.

## 6. Daily ritual ("Arranque")

`api/routers/ritual.py` — once-per-ritual-day session state
(`models/daily_session.DailySession`). Endpoints: `GET /ritual/today`,
`POST /ritual/startup/step` (resume pointer + ≤4KiB `data` bag, e.g.
check-in `{"energy": 1-5}`), `/startup/complete`, `/startup/plan`,
`/startup/skip`, `/close`.

- `plan_mode` (#2510): `committed` requires `primary_goal_id`; `open`
  completes Startup without one and commits later the same day via
  `/startup/plan`.
- XP invariant (#1816): a day's planning XP (`day_fully_planned` +
  `ritual_startup_completed`/`_fast` + `ritual_day_closed`) never exceeds
  `ritual_primary_completed` — executing the primary goal pays at least
  as much as the whole planning loop. Ritual awards dedup on
  `ritual:<user_id>:<day>:<event_type>` via `award_ritual_event()`
  (callers that pass `user_id`; legacy key without it: `ritual:<day>:<event_type>`).

## 7. Integrations catalog

Backend lives in `api/routers/integrations/` (+ `telegram.py`,
`vault_webhook.py` webhook). Read vs write reach:

| Integration | Reads | Writes |
|-------------|-------|--------|
| GitHub | repos, issues (webhooks too) | — |
| Google Calendar | events, calendar_tasks sync | write-back to Google |
| Google Tasks | read-only | ❌ |
| Gmail | mail, Pub/Sub watch | send, modify |
| Contacts | read-only | ❌ |
| Strava | activities, webhooks | — (syncs → XP) |
| Spotify | playback state | playback control |
| Telegram | bot webhook inbound | replies via bot |

## 8. Gamification tables

`xp_events` (event_type, xp, metadata_json, dedup_key, partial unique
index), `streak_records` (activity_date unique + xp_earned), `user_stats`
(singleton row: total_xp, streaks, plant_stage, level, freeze counters).
