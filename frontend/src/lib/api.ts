// API base URL — the browser resolves it at runtime (PUBLIC_API_URL →
// PUBLIC_API_PORT → VITE_API_URL → hostname:8000, see utils/apiBase.ts,
// #1487/#1582); SSR uses INTERNAL_API_URL (Docker internal network) when set,
// otherwise it uses the runtime API URL/port for the native desktop bundle.
import { get } from 'svelte/store';
import { t } from 'svelte-i18n';
import { browser } from '$app/env';
import { PUBLIC_API_PORT, PUBLIC_API_URL } from '$app/env/public';
import { showNotification } from './stores/notifications';
import { resolveBrowserApiBase, wsUrlForApiBase } from './utils/apiBase';
import { session, getToken, getRefreshToken } from './stores/session';
import type {
  StravaActivity,
  StravaAthleteSummary,
  StravaAuthUrl,
  StravaRoute,
  StravaStats,
  StravaStatus,
  StravaStreams,
  StravaSyncResult,
} from './strava/types';

const serverApiBase =
  (import.meta.env.VITE_INTERNAL_API_URL as string | undefined) ||
  (process.env.PUBLIC_API_URL ||
    (process.env.PUBLIC_API_PORT
      ? `http://127.0.0.1:${process.env.PUBLIC_API_PORT}`
      : 'http://api:8000'));

export const BASE = browser
  ? resolveBrowserApiBase(
      PUBLIC_API_URL,
      PUBLIC_API_PORT,
      import.meta.env.VITE_API_URL as string | undefined,
      window.location
    )
  : serverApiBase;

/** WebSocket URL for live updates — derived from the same resolved BASE so a
 * port-fallback'd API_PORT applies to the socket too (#1487). https maps to
 * wss and a PUBLIC_API_URL subpath is preserved (#1582). Browser-only: call
 * it where `browser` is guaranteed (e.g. inside onMount). */
export function apiWsUrl(): string {
  return wsUrlForApiBase(BASE);
}

let isHandlingLogout = false;

// Reset the dead-session latch when a fresh session appears — otherwise a
// post-relogin 401 would produce no logout/notification because the flag
// stayed latched from the first expiry (#1305).
if (browser) {
  session.subscribe((s) => {
    if (s) isHandlingLogout = false;
  });
}

// In-flight request dedup: identical GET requests share the same promise so
// multiple components asking for the same resource at once fire one fetch (#350).
const inflight = new Map<string, Promise<unknown>>();

/**
 * Dedup key for a GET request: path + caller-supplied headers (sorted so the
 * key is order-stable). Callers with different header overrides — e.g. a
 * per-account token — must not share a promise. Returns null when the caller
 * passes an AbortSignal: an aborted consumer must not kill a request other
 * callers still await (#2151).
 */
function getDedupKey(path: string, opts?: RequestOptions): string | null {
  if (opts?.signal) return null;
  const headers = opts?.headers;
  const headerKey = headers
    ? Object.keys(headers)
        .sort()
        .map((k) => `${k}:${headers[k]}`)
        .join('|')
    : '';
  return `GET ${path} ${headerKey}`;
}

export interface ApiRequestError extends Error {
  status?: number;
  reauthRequired?: boolean;
  /** Human-readable server `detail`, already mapped for toasts (#2483). */
  userMessage?: string;
}

export interface RequestOptions {
  silent?: boolean;
  signal?: AbortSignal;
  /**
   * Integration/provider endpoints (e.g. Strava) answer 401 when the
   * *provider* token is missing/expired — that is not a dead user session.
   * With `providerAuth: true` a 401 skips the JWT refresh + global logout
   * flow and is thrown to the caller, which maps it to a "reconnect"
   * state (#44).
   */
  providerAuth?: boolean;
  /** Extra request headers merged over the defaults (e.g. X-Spotify-Token). */
  headers?: Record<string, string>;
}

// Silent access-token renewal (#1285): a 401 triggers one refresh attempt.
// Concurrent requests share the in-flight promise so a burst of 401s fires a
// single POST /auth/refresh, then each request retries once with the new
// token before falling back to the logout flow. Also used by the WebSocket
// reconnect path when the server closes the socket with code 4001.
let refreshInflight: Promise<boolean> | null = null;

export function refreshAccessToken(): Promise<boolean> {
  if (!refreshInflight) {
    refreshInflight = (async () => {
      const refreshToken = getRefreshToken();
      if (!refreshToken) return false;
      try {
        const res = await fetch(`${BASE}/auth/refresh`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refresh_token: refreshToken })
        });
        if (!res.ok) return false;
        const data = (await res.json()) as { access_token: string; refresh_token: string };
        session.setTokens(data.access_token, data.refresh_token);
        return true;
      } catch {
        return false;
      }
    })().finally(() => {
      refreshInflight = null;
    });
  }
  return refreshInflight;
}

async function req<T>(
  method: string,
  path: string,
  body?: unknown,
  opts?: RequestOptions
): Promise<T> {
  const silent = opts?.silent ?? false;
  const signal = opts?.signal;

  // Dedup identical concurrent GETs (safe — GET is idempotent). Non-GET
  // requests are never deduped to avoid swallowing mutations.
  const dedupKey = method === 'GET' ? getDedupKey(path, opts) : null;
  if (dedupKey) {
    const existing = inflight.get(dedupKey);
    if (existing) return existing as Promise<T>;
  }

  const exec = async (): Promise<T> => {
    try {
      const doFetch = () => {
        const token = getToken();
        const headers: Record<string, string> = { ...(opts?.headers ?? {}) };
        if (body) headers['Content-Type'] = 'application/json';
        if (token) headers['Authorization'] = `Bearer ${token}`;
        return fetch(`${BASE}${path}`, {
          method,
          headers,
          body: body ? JSON.stringify(body) : undefined,
          signal,
        });
      };

      let res = await doFetch();

      // Provider-scoped 401 (Strava token missing/expired): surface it to the
      // caller instead of burning a JWT refresh and logging the user out (#44).
      if (res.status === 401 && opts?.providerAuth) {
        throw new Error(`API ${method} ${path} → 401 Unauthorized`);
      }

      // Expired access token → try one silent refresh and retry the request
      // with the renewed credential before treating it as a dead session
      // (#1285). Auth endpoints are excluded: a 401 there means bad
      // credentials, not an expired token.
      if (res.status === 401 && !path.startsWith('/auth/') && (await refreshAccessToken())) {
        res = await doFetch();
      }

      if (res.status === 401) {
        if (!isHandlingLogout) {
          isHandlingLogout = true;
          session.logout();
          showNotification(get(t)('apiErrors.sessionExpired'), 'error');
        }
        throw new Error(`API ${method} ${path} → 401 Unauthorized`);
      }

      if (!res.ok) {
        const raw = await res.text().catch(() => res.statusText);
        // Parse JSON error bodies to extract a human-readable message instead
        // of showing raw JSON like {"detail":"VAPID not configured"} (#252).
        let userMsg = raw || res.statusText || get(t)('apiErrors.unknown');
        try {
          const parsed = JSON.parse(raw);
          // detail may be a structured object (e.g. the GitHub re-auth signal:
          // {reauth_required, required_scope, message}, #766) — prefer its
          // human-readable message over dumping JSON at the user.
          const detail = parsed.detail;
          userMsg =
            typeof detail === 'string'
              ? detail
              : (detail?.message ?? parsed.message ?? parsed.error ?? raw);
        } catch {
          /* not JSON, use raw text */
        }

        // Map non-actionable server errors to friendlier messages
        if (res.status === 502 || res.status === 503) {
          userMsg = get(t)('apiErrors.unavailable');
        }

        if (!silent) {
          showNotification(userMsg, 'error');
        }
        // Attach the HTTP status so callers can branch on it (e.g. Spotify
        // 403 = Premium required, 404 = no active device) without parsing
        // the message string (#45).
        const err = new Error(
          `API ${method} ${path} → ${res.status}: ${raw}`
        ) as ApiRequestError;
        err.status = res.status;
        // The mapped, user-readable server `detail` — silent callers toast
        // this themselves instead of a generic failure message (#2483).
        err.userMessage = userMsg;
        // GitHub answers 428 when the stored token predates the read:org
        // scope — callers route the user through OAuth re-auth (#766).
        if (res.status === 428) err.reauthRequired = true;
        throw err;
      }

      // Guard the success-path parse: a 2xx may legitimately have an empty
      // body (204/205) or a non-JSON body (a proxy's HTML error page) —
      // res.json() on those throws a bare SyntaxError that skips the
      // friendly error mapping (#2151). Empty resolves to undefined; a
      // 204 that still carries a body gets parsed rather than dropped.
      const text = await res.text();
      return (text ? JSON.parse(text) : undefined) as T;
    } catch (error) {
      // AbortError is expected when a component unmounts mid-request — don't
      // show a network error notification for it (#350).
      const err = error instanceof Error ? error : new Error(String(error));
      if (err.name === 'AbortError') throw error;
      if (
        !silent &&
        (err.name === 'TypeError' ||
          err.message.includes('Failed to fetch') ||
          err.message.includes('fetch failed'))
      ) {
        showNotification(get(t)('apiErrors.network'), 'error');
      }
      throw error;
    }
  };

  if (dedupKey) {
    const p = exec().finally(() => inflight.delete(dedupKey));
    inflight.set(dedupKey, p);
    return p;
  }

  return exec();
}

/** Raw-text GET for endpoints that do not answer JSON — the auth-gated
 * `/vault/files/*` mount (#2495) streams bytes, so the JSON-parsing `req`
 * can't serve it. Same auth contract as `req`: Bearer header plus one silent
 * refresh retry; the caller maps failures to its own UI state (always
 * silent — no global toast from a preview fetch). */
async function reqText(path: string, opts?: RequestOptions): Promise<string> {
  const doFetch = () => {
    const token = getToken();
    const headers: Record<string, string> = { ...(opts?.headers ?? {}) };
    if (token) headers['Authorization'] = `Bearer ${token}`;
    return fetch(`${BASE}${path}`, { method: 'GET', headers, signal: opts?.signal });
  };
  let res = await doFetch();
  if (res.status === 401 && (await refreshAccessToken())) {
    res = await doFetch();
  }
  if (!res.ok) {
    const raw = await res.text().catch(() => res.statusText);
    const err = new Error(`API GET ${path} → ${res.status}: ${raw}`) as ApiRequestError;
    err.status = res.status;
    throw err;
  }
  return res.text();
}

/** Shared request options for the Spotify namespace (#45): silent errors (the
 * UI maps status codes to dedicated states) plus the optional
 * `X-Spotify-Token` header override when a manual token is configured. */
function spotifyOpts(token?: string | null): RequestOptions {
  return {
    silent: true,
    headers: token ? { 'X-Spotify-Token': token } : undefined,
  };
}

// ── Types ─────────────────────────────────────────────────────────────────────

export interface NoteShare {
  id: number;
  note_id: number;
  share_token: string;
  role: 'viewer' | 'editor';
  label: string | null;
  created_at: string | null;
  expires_at: string | null;
  expired: boolean;
  /** Absolute share link built from the server's ``public_url`` setting;
   *  null when unconfigured — fall back to window.location.origin. */
  share_url: string | null;
}

export interface CollaboratorInfo {
  id: string;
  name: string;
  color: string;
  role: 'owner' | 'editor' | 'viewer';
}

export interface SharedNoteResponse {
  note: {
    id: number;
    title: string;
    content: string;
    tags: string[];
    created_at: string | null;
    updated_at: string | null;
  };
  role: 'viewer' | 'editor';
  share_token: string;
  label: string | null;
  /** Guest-facing Yjs WebSocket base URL derived server-side
   *  (PUBLIC_YJS_URL → public_url → null); null means "use the
   *  browser-hostname fallback" (#771 remote collaborators). */
  collab_ws_url: string | null;
}

export interface Note {
  id: number;
  title: string;
  content: string;
  source: string;
  source_path: string | null;
  tags: string[];
  created_at: string;
  updated_at: string;
}

export interface Tag {
  id: number;
  name: string;
  parent_id: number | null;
  note_count: number;
}

export interface GamificationStats {
  total_xp: number;
  current_streak: number;
  longest_streak: number;
  plant_stage: number;
  plant_stage_name: string;
  next_stage_xp: number | null;
  xp_to_next_stage: number | null;
  last_activity_date: string | null;
  // Server-driven level economy (#1828). Optional: older backends omit them
  // entirely and the store falls back to a local estimate — `level` absent is
  // NOT the same as `xp_to_next_level: null` (which means the level cap).
  level?: number;
  xp_to_next_level?: number | null;
  /** Progress within the current level, 0–100 percent. */
  level_progress?: number | null;
  /** Stocked streak-freeze count for the global activity streak. */
  streak_freezes?: number;
  /** Lifetime freeze grants/usage counters (informational). */
  streak_freezes_earned?: number;
  streak_freezes_used?: number;
}

export interface GamificationResult {
  xp_awarded: number;
  total_xp: number;
  current_streak: number;
  longest_streak?: number;
  plant_stage: number;
  plant_stage_name: string;
  plant_stage_changed: boolean;
  streak_changed: boolean;
  milestone_reached: number | null;
  message: string;
  next_stage_xp?: number | null;
  xp_to_next_stage?: number | null;
  last_activity_date?: string | null;
  // Server-driven level economy (#1828) — same defensive-optional contract as
  // GamificationStats; `level_changed` flags a level-up worth celebrating.
  level?: number;
  level_changed?: boolean;
  xp_to_next_level?: number | null;
  level_progress?: number | null;
  streak_freezes?: number;
  streak_freezes_earned?: number;
  streak_freezes_used?: number;
}

/** POST /gamification/streak/freeze response (#1828). */
export interface StreakFreezeResult {
  ok: boolean;
  streak_freezes: number;
  message?: string;
}

export interface Skill {
  id: number;
  tag_id: number;
  tag_name: string;
  level: string;
  note_count: number;
  first_unlocked_at: string | null;
}

export interface SkillNode {
  id: number;
  name: string;
  level: string;
  note_count: number;
  xp: number;
}
export interface SkillEdge {
  source: number;
  target: number;
}
export interface SkillTree {
  nodes: SkillNode[];
  edges: SkillEdge[];
}

// ─── Learning Paths (#2718, epic #2713) — mirror of routers/learn.py ────────

export type LearnNodeState = 'locked' | 'available' | 'mastered';

export interface LearnPathSummary {
  id: number;
  slug: string;
  title: string;
  domain: string | null;
  icon: string | null;
  description: string | null;
  sort_order: number;
  is_custom: boolean;
  total_concepts: number;
  mastered_count: number;
  available_count: number;
  progress_pct: number;
}

/** Compact graph-node payload (GET /learn/paths/{slug}/graph, /learn/next). */
export interface LearnNode {
  id: number;
  slug: string;
  title: string;
  summary: string | null;
  state: LearnNodeState;
  progress_pct: number;
  done_items: number[];
  total_items: number;
  is_custom: boolean;
}

/** Full concept payload (detail endpoint + open/items/master/reset mutations). */
export interface LearnConceptDetail extends LearnNode {
  path_id: number;
  sort_order: number;
  study_items: string[];
  prerequisite_ids: number[];
  note_path: string | null;
  mastered_at: string | null;
  reset_count: number;
  /** Present only on the POST …/master response (#2720): the evidence-scaled
   * mastery award — `null` when the concept was already mastered or the
   * one-shot award was already granted (e.g. reset → re-master). */
  gamification?: GamificationResult | null;
}

/** Prerequisite edge: `source` (dependent) requires `target` (prerequisite). */
export interface LearnGraphEdge {
  source: number;
  target: number;
}

export interface LearnPathGraph {
  path: LearnPathSummary;
  nodes: LearnNode[];
  edges: LearnGraphEdge[];
}

export interface LearnPathDetail extends LearnPathSummary {
  concepts: LearnConceptDetail[];
}

export interface LearnGlobalGraph {
  paths: LearnPathSummary[];
  totals: { paths: number; concepts: number; mastered: number; available: number };
}

export interface LearnFrontierItem extends LearnNode {
  path_slug: string;
  path_title: string;
}

export type GoalContext = 'ANY' | 'MORNING' | 'NIGHT';
export type GoalState = 'INBOX' | 'ACTIVE' | 'COMPLETED' | 'FAILED' | 'PAUSED' | 'CANCELLED';

export interface Goal {
  id: number;
  title: string;
  description: string;
  source_path: string | null;
  temporality: 'DAILY' | 'WEEKLY' | 'MONTHLY' | 'ANNUAL' | 'ONEOFF';
  context: GoalContext;
  measurement_type: 'COUNT' | 'BOOLEAN' | 'PERCENT';
  target_value: number;
  current_value: number;
  state: GoalState;
  fail_config: 'STATIC' | 'ROLLOVER' | 'SNOWBALL';
  fail_emoji: string;
  color: string;
  theme: string;
  note_id: number | null;
  tag_id: number | null;
  parent_id: number | null;
  max_assignment_days: number | null;
  priority: number;
  progress_pct: number;
  pending_removal: boolean;
  is_completed: boolean;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

// ── Goal day-checks (#2518) — per-goal per-day "done today" marker, the
// daily-acknowledgment twin of the streak check-in. Orthogonal to measurement:
// checking off never mutates progress_pct/state and awards no XP in v1.
export interface GoalDayCheck {
  id: number;
  goal_id: number;
  /** Local day key (YYYY-MM-DD) the check applies to (#1306). */
  check_date: string;
  checked_at: string | null;
  source: 'manual' | 'ritual' | 'system';
}

/** `GET /goals/day-checks` — all of today's checks in one call (no N+1). */
export interface GoalDayChecks {
  date: string;
  goal_ids: number[];
  total: number;
  checks: GoalDayCheck[];
}

/** `POST/DELETE /goals/{id}/checkin` — the goal plus the day's check state. */
export interface GoalDayCheckinResult {
  goal: Goal;
  day_check: GoalDayCheck | null;
  check_date: string;
  checked_today: boolean;
  already_checked?: boolean;
  removed?: boolean;
}

/** Weekly goal review status (#1817). Scheduling state lives in the
 *  ``user_settings:goal-review`` blob; the API computes due-ness and the
 *  active-vs-cap counts. */
export interface GoalReviewStatus {
  due: boolean;
  /** ISO date of the current cycle's scheduled day. */
  scheduled_for: string;
  last_weekly_review_at: string | null;
  /** ``date.weekday()`` convention: 0 = Monday … 6 = Sunday. */
  review_weekday: number;
  ritual_active_goal_cap: number;
  active_count: number;
  paused_count: number;
  over_cap: boolean;
  /** Goal ids already decided in the current cycle (resume support). */
  decided_ids: number[];
  /** Present only on the POST /review/complete response. */
  skipped?: boolean;
}

export interface GraphNode {
  id: number | string;
  type: 'tag' | 'note' | 'unresolved';
  name?: string;
  title?: string;
  note_count?: number;
  parent_id?: number | string | null;
  path?: string | null;
  updated_at?: string | null;
  tags?: string[];
  group: string;
}
export interface GraphEdge {
  source: number | string;
  target: number | string;
  type: 'hierarchy' | 'cooccurrence' | 'linked' | 'tagged';
  weight?: number;
}
export interface GraphData {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface AISuggestion {
  tag: string;
  confidence: number;
  is_new: boolean;
}

// ── AI chat (#1131) ──────────────────────────────────────────────────────────

export interface ChatWireMessage {
  role: 'user' | 'assistant';
  content: string;
}

export interface ChatHistoryMessage extends ChatWireMessage {
  ts?: number;
}

export interface ChatStreamMeta {
  status?: string;
  provider?: string;
  sources?: string[];
}

export interface ChatStreamHandlers {
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onSession?: (sessionId: number) => void;
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onMeta?: (meta: ChatStreamMeta) => void;
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onToken?: (text: string) => void;
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onDone?: (data: { suggestions?: string[] }) => void;
}

/** Result of a non-SSE response from the chat endpoint (AI disabled/unavailable). */
export interface ChatJsonResult {
  status: string;
  response?: string;
  suggestions?: string[];
  sources?: string[];
  session_id?: number | null;
}

// ── Agent memories (#2551) ───────────────────────────────────────────────────

export type AgentMemoryKind = 'fact' | 'preference' | 'commitment' | 'person';
export type AgentMemorySource = 'conversation' | 'note' | 'manual';

/** One row of the agent's typed, user-inspectable long-term memory. */
export interface AgentMemory {
  id: number;
  kind: AgentMemoryKind;
  content: string;
  source: AgentMemorySource;
  source_ref: string | null;
  source_label: string | null;
  expires_at: string | null;
  expired: boolean;
  created_at: string | null;
  updated_at: string | null;
}

/** User-facing memory controls (master switch + per-category toggles). */
export interface AgentMemorySettings {
  enabled: boolean;
  extraction_enabled: boolean;
  categories: Record<AgentMemoryKind, boolean>;
}

/** One audited tool call from an agent run (#2552). */
export interface AgentToolCallAudit {
  iteration: number;
  tool: string;
  args_digest: string;
  status: string;
  duration_ms: number;
}

/** Pending/resolved agent write action — the confirmation card payload. */
export interface AgentActionView {
  id: number;
  tool: string;
  args_digest: string;
  preview?: { summary?: string; arguments?: Record<string, unknown> } | null;
  status: 'pending' | 'executed' | 'rejected' | 'failed' | 'expired' | (string & {});
  auto_confirmed: boolean;
  result_summary?: string | null;
  /** Execution payload — populated client-side from the confirm response
   * (the audit listing only serializes `result_summary`). */
  result?: Record<string, unknown> | null;
  error?: string | null;
  actor: string;
  created_at?: string | null;
  resolved_at?: string | null;
}

/** Result of POST /agent-tools/chat (agent loop, non-streaming). */
export interface AgentChatResult extends ChatJsonResult {
  tool_calls?: AgentToolCallAudit[];
  pending_actions?: AgentActionView[];
  terminated_by?: string;
}

/** Per-tool state for the agent-tools settings surface. */
export interface AgentToolInfo {
  name: string;
  kind: 'read' | 'write' | (string & {});
  description: string;
  parameters: Record<string, unknown>;
  enabled: boolean;
  auto_confirm: boolean;
}

/** Parse one SSE event block and dispatch it to the matching handler. */
function _dispatchChatSse(event: string, data: string, handlers: ChatStreamHandlers): void {
  let parsed: Record<string, unknown> = {};
  try {
    parsed = JSON.parse(data);
  } catch {
    /* malformed frame — ignore */
  }
  switch (event) {
    case 'session':
      handlers.onSession?.(parsed.session_id as number);
      break;
    case 'meta':
      handlers.onMeta?.(parsed as ChatStreamMeta);
      break;
    case 'token':
      handlers.onToken?.((parsed.text as string) ?? '');
      break;
    case 'done':
      handlers.onDone?.(parsed as { suggestions?: string[] });
      break;
    case 'error':
      throw new Error((parsed.message as string) || 'AI stream error');
  }
}

export interface StreakDay {
  date: string;
  checked: boolean;
  failed?: boolean;
  note?: string;
  mood?: number;
}

export interface PersonalStreak {
  id: number;
  name: string;
  emoji: string;
  icon: string;
  description: string;
  color: string;
  theme: string;
  category: string;
  start_date: string | null;
  target_date: string | null;
  offset: number;
  frequency: string;
  frequency_days: number;
  snowball_mode?: boolean;
  is_system?: boolean;
  system_key?: string | null;
  is_archived: boolean;
  current_streak: number;
  longest_streak: number;
  best_streak: number;
  total_checkins: number;
  freeze_count: number;
  freeze_used: number;
  days_remaining: number | null;
  completion_pct: number | null;
  today_checked: boolean;
  history: StreakDay[];
  created_at: string;
}

export interface EmbeddingFailure {
  note_id: number;
  attempts: number;
  last_error: string;
  updated_at: string | null;
  note_title?: string | null;
}

/** Result of POST /upload/{image,file} (#13, vault target #2495). */
export interface UploadResult {
  /** Absolute render URL — `/uploads/…` or `/vault/files/…` on the API origin. */
  url: string;
  filename: string;
  mime: string;
  size: number;
  /** Vault-relative path (`attachments/x.png`) — only for `target=vault`. */
  vault_path?: string;
  /** Ready-to-insert portable markdown snippet — only for `target=vault`. */
  markdown?: string;
  target?: 'uploads' | 'vault';
}

export interface StreakStats {
  total_active: number;
  total_archived: number;
  longest_ever: number;
  longest_name: string;
  total_checkins: number;
  checkin_rate: number;
  days_tracked: number;
}

export interface MoodEntry {
  id: number;
  user_id: number;
  score: number;
  note: string | null;
  entry_date: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface MoodStats {
  average: number;
  streak: number;
  total_entries: number;
  notes_correlation: number;
}

export interface AchievementRecord {
  id: number;
  user_id: number;
  achievement_key: string;
  unlocked_at: string | null;
  metadata: Record<string, unknown> | null;
}

export interface AchievementUnlockResult extends AchievementRecord {
  already_unlocked: boolean;
}

/** Serialized email_accounts row — credentials stay server-side (#1659). */
export interface EmailAccount {
  id: number;
  provider: 'gmail' | 'outlook' | 'imap' | string;
  email_address: string;
  display_name: string | null;
  is_active: boolean;
  has_credentials: boolean;
  last_sync_at: string | null;
  created_at: string | null;
  /** Bumps on every row write — usable as a re-auth change signal. */
  updated_at: string | null;
  capabilities?: { read: boolean | null; modify: boolean | null; send: boolean | null } | null;
  watch?: { configured: boolean; state: GmailWatchState | null } | null;
}

// ── Gmail API (#42) ──────────────────────────────────────────────────────────
// Native Gmail client surface served by /integrations/gmail/* (JWT-protected):
// live Gmail API resources keyed by Gmail message ids.

export interface GmailWatchState {
  topic_name: string | null;
  history_id: string | null;
  expiration: string | null;
  registered_at: string | null;
}

export interface GmailStatus {
  connected: boolean;
  /** null = unknown (legacy token row without a stored scope string). */
  gmail_read: boolean | null;
  gmail_modify: boolean | null;
  gmail_send: boolean | null;
  watch: { configured: boolean; state: GmailWatchState | null };
  /** Connected gmail mailboxes with per-account credentials (#1659). */
  accounts: EmailAccount[];
}

export interface GmailMessageSummary {
  id: string | null;
  thread_id: string | null;
  label_ids: string[];
  snippet: string | null;
  /** ISO-8601 (backend converts Gmail epoch millis). */
  internal_date: string | null;
  size_estimate: number | null;
  history_id: string | null;
}

export interface GmailAttachmentMeta {
  attachment_id: string | null;
  filename: string | null;
  mime_type: string | null;
  size: number | null;
  part_id: string | null;
  /** Content-ID header (angle brackets stripped) — matches cid: image refs. */
  content_id: string | null;
}

export interface GmailMessage extends GmailMessageSummary {
  /** Lowercased header name → value (from/to/cc/bcc/subject/date/…). */
  headers: Record<string, string>;
  body_text: string | null;
  /** RAW inbound HTML — must be sanitized (DOMPurify) before {@html}. */
  body_html: string | null;
  body_truncated: boolean;
  attachments: GmailAttachmentMeta[];
}

export interface GmailMessageList {
  messages: GmailMessageSummary[];
  next_page_token: string | null;
  result_size_estimate: number | null;
}

export interface GmailAttachmentDownload {
  attachment_id: string;
  size: number;
  /** Standard base64 (not base64url) JSON payload. */
  data_base64: string;
}

export interface GmailAttachmentInput {
  filename: string;
  content_type?: string | null;
  data_base64: string;
}

export interface GmailSendInput {
  to?: string | null;
  cc?: string | null;
  bcc?: string | null;
  subject?: string | null;
  body?: string | null;
  body_html?: string | null;
  attachments?: GmailAttachmentInput[];
}

export interface GmailSendResult {
  id: string | null;
  thread_id: string | null;
  label_ids: string[];
}

export interface GmailMessageActionResult {
  id: string | null;
  thread_id: string | null;
  label_ids: string[];
}

/** users.labels resource (#2090) — backs the mailbox rail in /gmail. */
export interface GmailLabel {
  id: string | null;
  name: string | null;
  /** Gmail labelType: "system" or "user". */
  type: string | null;
  messages_total: number | null;
  messages_unread: number | null;
  threads_total: number | null;
  threads_unread: number | null;
}

export interface CalendarEvent {
  google_id: string;
  calendar_id: string;
  summary: string | null;
  description: string | null;
  location: string | null;
  status: string;
  all_day: boolean;
  start_at: string;
  end_at: string | null;
  html_link: string | null;
  /** Effective display color (#rrggbb): event colorId palette entry, else the
   * calendar's backgroundColor. Null when the calendar color is unknown. */
  color: string | null;
}

/** Item of `GET /integrations/google/calendars` (live Google calendarList). */
export interface GoogleCalendarListItem {
  id: string;
  summary?: string | null;
  primary?: boolean;
  selected?: boolean;
  accessRole?: string;
  backgroundColor?: string;
}

export type CalendarTaskPriority = 'LOW' | 'MEDIUM' | 'HIGH' | 'URGENT';
export type CalendarTaskRecurrence = 'NONE' | 'DAILY' | 'WEEKLY' | 'MONTHLY';

export interface CalendarTask {
  id: number;
  title: string;
  date: string | null;
  start_time: string | null;
  end_time: string | null;
  priority: CalendarTaskPriority;
  done: boolean;
  done_at: string | null;
  goal_id: number | null;
  /** Title of the linked goal when `goal_id` is set (backend-resolved). */
  goal_title: string | null;
  source: 'JOIDY' | 'GOOGLE';
  google_event_id: string | null;
  /** Not in Google yet; the API sends it once Google is reachable. */
  google_sync_pending: boolean;
  color: string | null;
  recurrence: CalendarTaskRecurrence;
  /** Minutes before start_time to remind at; null = no reminder. */
  reminder_minutes: number | null;
  /** Event-editor fields (#1658). */
  description: string | null;
  location: string | null;
  /** Comma-separated attendee e-mails (passed through to Google on publish). */
  attendees: string | null;
  /** Vault note created from this event (quick-capture backlink). */
  note_id: number | null;
  created_at: string;
  updated_at: string;
}

export interface CalendarTaskCreateInput {
  title: string;
  date?: string | null;
  start_time?: string | null;
  end_time?: string | null;
  priority?: CalendarTaskPriority;
  goal_id?: number | null;
  color?: string | null;
  recurrence?: CalendarTaskRecurrence;
  reminder_minutes?: number | null;
  description?: string | null;
  location?: string | null;
  attendees?: string | null;
}

export interface CalendarTaskUpdateInput {
  title?: string;
  date?: string | null;
  start_time?: string | null;
  end_time?: string | null;
  priority?: CalendarTaskPriority;
  done?: boolean;
  goal_id?: number | null;
  color?: string | null;
  google_event_id?: string | null;
  recurrence?: CalendarTaskRecurrence;
  reminder_minutes?: number | null;
  description?: string | null;
  location?: string | null;
  attendees?: string | null;
  note_id?: number | null;
}

/** Per-day intelligence metrics powering the calendar badges (#1658). */
export interface CalendarDayMetrics {
  date: string;
  xp: number;
  xp_events: number;
  pomodoros: number;
  focus_minutes: number;
  notes: number;
  goals_completed: number;
  mood_score: number | null;
  streak_day: boolean;
}

// AI plan suggestions (#1237): ghost slots proposed by the ai-service.
export interface PlanSuggestion {
  task_id: number;
  date: string;
  start_time: string;
  end_time: string | null;
  rationale: string;
}

export interface PlanSuggestResponse {
  suggestions: PlanSuggestion[];
  available: boolean;
  reason?: string;
  provider?: string;
  status?: string;
}

export interface UsageSummary {
  days: number;
  total_events: number;
  session_count: number;
  active_days: number;
  avg_session_duration_min: number;
  top_features: { feature: string; count: number }[];
  top_pages: { path: string; count: number }[];
}

// ── Spotify integration types (#45) ─────────────────────────────────────────
// Shapes mirror the normalized payloads produced by
// api/services/spotify_service.py — snake_case, images already flattened to
// a single `*_image_url`, playback state always present (never null).

export interface SpotifyArtist {
  id: string | null;
  uri: string | null;
  name: string | null;
  image_url: string | null;
  genres: string[];
  followers: number | null;
  popularity: number | null;
}

export interface SpotifyAlbumRef {
  id: string | null;
  name: string | null;
  uri: string | null;
}

export interface SpotifyArtistRef {
  id: string | null;
  name: string | null;
  uri: string | null;
}

export interface SpotifyTrack {
  id: string | null;
  uri: string | null;
  name: string | null;
  artists: SpotifyArtistRef[];
  artist_names: string;
  album: SpotifyAlbumRef;
  album_name: string | null;
  album_image_url: string | null;
  duration_ms: number | null;
  explicit: boolean;
  preview_url: string | null;
  is_playable: boolean | null;
}

export interface SpotifyPlaylist {
  id: string | null;
  uri: string | null;
  name: string | null;
  description: string | null;
  image_url: string | null;
  owner: { id: string | null; display_name: string | null };
  tracks_count: number | null;
  public: boolean | null;
  collaborative: boolean | null;
  external_url: string | null;
  /** Only populated by GET /playlists/{id}. */
  tracks?: SpotifyTrack[];
}

export interface SpotifyPlaybackState {
  is_playing: boolean;
  progress_ms: number;
  duration_ms: number | null;
  track: SpotifyTrack | null;
  context: { type: string | null; uri: string | null; name: string | null } | null;
  device: {
    id: string | null;
    name: string | null;
    type: string | null;
    is_active: boolean | null;
    volume_percent: number | null;
  } | null;
  shuffle_state: boolean;
  repeat_state: 'off' | 'track' | 'context' | null;
}

export interface SpotifyAccount {
  id: string | null;
  display_name: string | null;
  email: string | null;
}

export interface SpotifyStatus {
  configured: boolean;
  connected: boolean;
  account: SpotifyAccount | null;
}

export interface SpotifyPlayRequest {
  device_id?: string | null;
  context_uri?: string | null;
  uris?: string[] | null;
  offset_position?: number | null;
  offset_uri?: string | null;
  position_ms?: number | null;
}

export interface AnalyticsDashboard {
  system: {
    notes: number;
    tags: number;
    goals: number;
    skills: number;
    total_xp: number;
    current_streak: number;
    xp_events_week: number;
  };
  activity: { days: { date: string; notes_created: number; xp_events: number }[] };
  mood: {
    stats: MoodStats;
    history: { entry_date: string; score: number }[];
  };
  ai_usage: { ai_enabled: boolean; estimated_cost_usd: number; [k: string]: unknown };
  usage: UsageSummary;
}

// ── Holistic analytics overview (#1499) ─────────────────────────────────────
// Shape mirrors GET /analytics/overview?days=N (api/services/analytics_service.py).
// `seasonality.cells[].weekday` uses Mon=0..Sun=6; `hour` 0-23.
export interface AnalyticsOverview {
  days: number;
  daily_activity: {
    date: string;
    xp: number;
    events: number;
    goals_completed: number;
    pomodoros: number;
    notes: number;
  }[];
  xp_by_type: { type: string; xp: number; count: number }[];
  seasonality: {
    cells: { weekday: number; hour: number; count: number; xp: number }[];
    max: number;
  };
  mood_activity: {
    points: { date: string; mood: number; xp: number }[];
    pearson_r: number | null;
    sample_size: number;
  };
  goals: {
    by_state: Record<string, number>;
    by_temporality: {
      temporality: string;
      total: number;
      completed: number;
      failed: number;
      avg_progress: number;
    }[];
    funnel: { stage: string; count: number }[];
  };
  streaks: {
    current_streak: number;
    longest_streak: number;
    active_streaks: number;
    total_checkins: number;
    checkin_rate_30d: number;
  };
  github: {
    available: boolean;
    weekly: {
      week_start: string;
      pushes: number;
      pull_requests: number;
      issues: number;
      comments: number;
    }[];
  };
  summary: {
    total_xp: number;
    /** XP earned inside the requested window. */
    window_xp: number;
    active_days: number;
    avg_daily_xp: number;
    best_day: { date: string; xp: number } | null;
    /** Totals for the window of the same length immediately before this one. */
    prev_total_xp: number;
    prev_active_days: number;
  };
}

export interface GithubRepoStat {
  name: string;
  private: boolean;
  language: string | null;
  color: string | null;
  commits: number;
}

export interface GithubLanguageStat {
  name: string | null;
  color: string | null;
  commits: number;
  /** Percentage of commits in the window (0–100, one decimal). */
  share: number;
}

/** Rich GitHub metrics (repos, languages, PRs, calendar) — token/GraphQL only. */
export interface GithubSummary {
  repos: GithubRepoStat[];
  languages: GithubLanguageStat[];
  prs: {
    merged: number;
    median_merge_hours: number | null;
    additions: number;
    deletions: number;
    /** True when only the latest 100 merged PRs were sampled. */
    sampled: boolean;
  };
  threads: { commented: number; issues_closed: number; discussions: number };
  calendar: {
    total: number;
    active_days: number;
    best_day: { date: string; count: number } | null;
    current_streak: number;
    longest_streak: number;
  };
}

/** GET /analytics/github — API-first weekly activity (webhook events as fallback). */
export type GithubActivityPayload = AnalyticsOverview['github'] & {
  summary?: GithubSummary | null;
  source?: 'graphql' | 'events' | 'webhook' | null;
  login?: string | null;
  /** The Events API cap (300) was hit inside the window — older weeks may be undercounted. */
  truncated?: boolean;
  /** Why live data is missing although an account is configured. */
  error?: 'rate_limited' | 'bad_credentials' | 'unavailable';
  /** Served from cache because the API failed. */
  stale?: boolean;
};

// ── Notes ─────────────────────────────────────────────────────────────────────

export interface SyncConflict {
  note_id: number;
  title: string;
  source_path: string;
  local_mtime: string | null;
  remote_mtime: string | null;
  last_synced_at: string | null;
}

// ── Google Contacts (#43) ──────────────────────────────────────────────────
// Shapes mirror api/routers/integrations/contacts.py response models
// (snake_case, normalized from Google Person resources).

export interface ContactEmail {
  value: string | null;
  type: string | null;
  primary: boolean;
  display_name?: string | null;
}

export interface ContactPhone {
  value: string | null;
  type: string | null;
  primary: boolean;
}

export interface ContactOrganization {
  name: string | null;
  title: string | null;
  department: string | null;
  type: string | null;
  current: boolean | null;
  job_description: string | null;
  primary: boolean;
}

export interface ContactAddress {
  type: string | null;
  formatted_value: string | null;
  po_box: string | null;
  street_address: string | null;
  extended_address: string | null;
  city: string | null;
  region: string | null;
  postal_code: string | null;
  country: string | null;
  country_code: string | null;
  primary: boolean;
}

export interface ContactBirthday {
  year: number | null;
  month: number | null;
  day: number | null;
  text: string | null;
}

export interface ContactUrl {
  value: string | null;
  type: string | null;
  primary: boolean;
}

export interface Contact {
  resource_name: string | null;
  etag: string | null;
  display_name: string | null;
  given_name: string | null;
  family_name: string | null;
  middle_name: string | null;
  honorific_prefix: string | null;
  honorific_suffix: string | null;
  emails: ContactEmail[];
  phones: ContactPhone[];
  organizations: ContactOrganization[];
  addresses: ContactAddress[];
  birthdays: ContactBirthday[];
  urls: ContactUrl[];
  photo_url: string | null;
  note: string | null;
  memberships: string[];
}

export interface ContactList {
  contacts: Contact[];
  next_page_token: string | null;
  total_items: number | null;
}

export interface ContactGroup {
  resource_name: string | null;
  name: string | null;
  formatted_name: string | null;
  group_type: string | null;
  member_count: number | null;
}

export interface ContactGroupList {
  groups: ContactGroup[];
  next_page_token: string | null;
  total_items: number | null;
}

export interface ContactsStatus {
  connected: boolean;
  /** null = unknown (legacy token row without a stored scope string). */
  contacts_read: boolean | null;
  contacts_write: boolean | null;
}

// Write payloads (ContactWriteIn). Only keys present in the JSON body reach
// Google — `undefined` fields are dropped by JSON.stringify, matching the
// backend's `model_dump(exclude_unset=True)` semantics. Provided sections
// fully replace the stored ones (PUT semantics).
export interface ContactEmailInput {
  value: string;
  type?: string | null;
  display_name?: string | null;
  primary?: boolean | null;
}

export interface ContactPhoneInput {
  value: string;
  type?: string | null;
  primary?: boolean | null;
}

export interface ContactOrganizationInput {
  name?: string | null;
  title?: string | null;
  department?: string | null;
  type?: string | null;
  current?: boolean | null;
  job_description?: string | null;
  primary?: boolean | null;
}

export interface ContactAddressInput {
  type?: string | null;
  formatted_value?: string | null;
  po_box?: string | null;
  street_address?: string | null;
  extended_address?: string | null;
  city?: string | null;
  region?: string | null;
  postal_code?: string | null;
  country?: string | null;
  country_code?: string | null;
  primary?: boolean | null;
}

export interface ContactBirthdayInput {
  year?: number | null;
  month?: number | null;
  day?: number | null;
  text?: string | null;
}

export interface ContactUrlInput {
  value: string;
  type?: string | null;
  primary?: boolean | null;
}

export interface ContactWriteInput {
  given_name?: string | null;
  family_name?: string | null;
  middle_name?: string | null;
  honorific_prefix?: string | null;
  honorific_suffix?: string | null;
  unstructured_name?: string | null;
  emails?: ContactEmailInput[];
  phones?: ContactPhoneInput[];
  organizations?: ContactOrganizationInput[];
  addresses?: ContactAddressInput[];
  birthdays?: ContactBirthdayInput[];
  note?: string | null;
  urls?: ContactUrlInput[];
  memberships?: string[];
  etag?: string | null;
}

// ── Daily Startup ritual ("Arranque") — #1809/#1812 ──────────────────────────
// CONTRACT: the backend lands with #1808 (feat/1808-daily-ritual-session) and
// is NOT on development yet — every ritual call lives in the `api.ritual`
// namespace below so the merge-time reconciliation is a one-file diff.

export type RitualStartupStatus = 'pending' | 'in_progress' | 'completed' | 'skipped';

/** #2510: `committed` requires a primary goal; `open` is the
 * orientation-first escape valve — complete the Startup without one and
 * commit later the same ritual day via `POST /ritual/startup/plan`. */
export type RitualPlanMode = 'committed' | 'open';

/** Canonical Startup step ids (`api/services/ritual_service.py`) plus the
 * route-only ids registered in #2511 — the backend stores `startup_step`
 * verbatim and never validates against the canonical list, so route steps
 * are ids the API simply doesn't enumerate in `GET /ritual/today.steps`.
 * `goals_review` lands with #2512; `daily_note` and `emails` with #2513. */
export type RitualStepId =
  | 'close_yesterday'
  | 'checkin'
  | 'empty'
  | 'choose'
  | 'schedule'
  | 'launch'
  | 'goals_review'
  | 'daily_note'
  | 'emails';

/** The day's plan stored in `plan_json` (validated server-side on completion). */
export interface RitualPlan {
  /** #2510 — absent on rows written before plan modes existed (they behave
   * as `committed`). */
  plan_mode?: RitualPlanMode;
  /** `null` on open-mode days that have not committed a plan yet. */
  primary_goal_id?: number | null;
  secondary_goal_ids?: number[];
  light_task_ids?: number[];
  carry_over_goal_ids?: number[];
  dropped_goal_ids?: number[];
  /** Check-in step payload persisted via `POST /ritual/startup/step` `data`
   * (#1809) — the self-reported energy scale the daily note renders. */
  checkin?: { energy?: number | null };
}

/** Serialized `DailySession` row — the response shape of `POST /ritual/*`. */
export interface RitualSession {
  id: number;
  user_id: number;
  /** ISO date (YYYY-MM-DD) of the ritual day (post-cutoff). */
  day: string;
  startup_status: RitualStartupStatus;
  /** Resume pointer the takeover reopens at — a step id string, or a
   * `"<route>:<step>"` encoded pointer since #2511 (the backend stores it
   * verbatim). */
  startup_step: string | null;
  startup_started_at: string | null;
  startup_completed_at: string | null;
  skipped_at: string | null;
  closed_at: string | null;
  close_mode: 'manual' | 'auto' | null;
  /** Derived server-side from `plan` (#2510): `null` until a plan exists;
   * pre-#2510 rows report `'committed'`. */
  plan_mode: RitualPlanMode | null;
  plan: RitualPlan | null;
  retro_line: string | null;
  created_at: string | null;
  updated_at: string | null;
}

/** Optional end-of-day metadata returned by `POST /ritual/close` when the
 * backend includes it. The base contract is the serialized session; these
 * fields are additive so older backends simply leave them undefined. */
export interface RitualCloseSummaryPayload {
  completed_goals?: number;
  pending_goals?: number;
  xp_awarded?: number;
  /** Count of stale sessions bulk-closed while closing today (#1813). */
  auto_closed_sessions?: number;
}

/** `POST /ritual/close` response — the serialized session plus optional
 * close-summary metadata. */
export type RitualCloseResponse = RitualSession & {
  summary?: RitualCloseSummaryPayload;
  completed_goals?: number;
  pending_goals?: number;
  xp_awarded?: number;
  auto_closed_sessions?: number;
  gamification?: Pick<GamificationResult, 'xp_awarded'>;
};

/** `GET /ritual/today` — session for the current ritual day plus step context. */
export interface RitualToday {
  session: RitualSession;
  ritual_day: string;
  cutoff_hour: number;
  /** Whether the mandatory Startup lock is enabled server-side (#1819).
   * Optional for backwards compatibility: an older backend omits the field,
   * which consumers must treat as `true` (locked). */
  startup_lock_enabled?: boolean;
  /** Applicable Startup step ids in canonical order (`close_yesterday` is
   * omitted when no previous session is left open). */
  steps: RitualStepId[];
  /** Yesterday's session is still open → the takeover prepends a close step. */
  yesterday_open: boolean;
  previous_session: RitualSession | null;
}

/** `GET /ritual/shortlist` candidate (#1810) — shallow ranked goal reference
 * plus why it was picked. Consumers resolve `goal_id` against the goals list.
 */
export interface RitualShortlistItem {
  goal_id: number;
  title: string;
  state: GoalState;
  context: GoalContext;
  temporality: Goal['temporality'];
  priority: number;
  reasons: string[];
}

export type RitualShortlistLimitSource = 'manual' | 'base' | 'adaptive' | 'capacity';

export interface RitualShortlist {
  candidates: RitualShortlistItem[];
  /** Cap on secondary goals for the day (light tasks never count). */
  limit: number;
  limit_source: RitualShortlistLimitSource;
}

/** `GET /ritual/inbox` item (#1811) — one row of the unified triage list. */
export interface RitualInboxItem {
  id: number;
  kind: 'note' | 'goal' | 'vault_note';
  title: string;
  preview: string;
  origin: string;
}

// ── Focus Mode v2 (#1912) ────────────────────────────────────────────────────
// Backend contract: POST /focus/sessions {client_session_id,note_id?,
// planned_minutes}; POST /focus/sessions/{id}/events {type,occurred_at?,
// metadata?}; POST /focus/sessions/{id}/finish {status,elapsed_seconds,
// pomodoros_done?}; GET /focus/sessions?limit&offset; GET /focus/stats;
// GET/PUT /focus/rules; GET /focus/rules/presets; GET /focus/rules/export;
// POST /focus/rules/import. Field-level shape is still stabilizing on the
// backend, so DTO fields are optional — the store/page normalize defensively.

export type FocusEventType = 'blur' | 'nav' | 'idle' | 'return' | 'heartbeat';
export type FocusSessionStatus = 'completed' | 'abandoned';

export interface FocusSessionDto {
  id?: number;
  user_id?: number;
  client_session_id?: string;
  note_id?: number | null;
  /** Learning Paths study link (#2720) — set at session start. */
  concept_id?: number | null;
  planned_minutes?: number;
  status?: string;
  distraction_count?: number;
  distraction_events?: { type?: string; occurred_at?: string; metadata?: Record<string, unknown> }[];
  pomodoros_done?: number;
  elapsed_seconds?: number;
  started_at?: string | null;
  ended_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  // Present on the /finish response (clean-session bonus lives server-side).
  xp_awarded?: number | null;
  xp_events?: string[];
  message?: string;
}

export interface FocusEventAck {
  session_id?: number;
  distraction_count?: number;
  nag_sent?: boolean;
}

export interface FocusStatsDto {
  total_sessions?: number;
  active_sessions?: number;
  completed_sessions?: number;
  abandoned_sessions?: number;
  clean_sessions?: number;
  total_minutes?: number;
  total_distractions?: number;
  completion_rate?: number;
  current_streak?: number;
  longest_streak?: number;
  by_day?: { day: string; sessions: number; minutes: number; distractions: number }[];
  by_hour?: { hour: number; sessions: number; minutes: number }[];
  [key: string]: unknown;
}

// ── Web-filter ruleset — deterministic data for future shell enforcement.
export type FocusRuleType = 'domain' | 'url_prefix' | 'regex';
export interface FocusRuleDto {
  pattern: string;
  type: FocusRuleType;
}
export interface FocusRuleSetDto {
  id?: number;
  user_id?: number;
  mode?: string;
  rules?: FocusRuleDto[];
  enabled?: boolean;
  name?: string;
  preset?: string | null;
  updated_at?: string | null;
}
export interface FocusRulePresetDto {
  preset?: string;
  name?: string;
  mode?: string;
  rules?: FocusRuleDto[];
}
export interface FocusRulesExportDto {
  version?: number;
  name?: string;
  mode?: string;
  enabled?: boolean;
  rules?: FocusRuleDto[];
}

// ── Integration connection health (#2515) ─────────────────────────────────
export type IntegrationHealthState = 'connected' | 'needs_reauth' | 'error' | 'not_configured';

export interface IntegrationHealthEntry {
  state: IntegrationHealthState;
  /** ISO timestamp when the current episode (degraded or healthy) began. */
  since: string | null;
  /** Consecutive degraded probe results — error requires 2 before notifying. */
  strikes?: number;
  /** Dedup latch: the backend already broadcast this episode. */
  notified: boolean;
}

export interface IntegrationsHealthResponse {
  checked_at: string | null;
  integrations: Record<string, IntegrationHealthEntry>;
}

// ── Multi-user auth (#2554 phase 2 — frontend contract, issues #2587/#2588) ──
export type UserRole = 'admin' | 'editor' | 'commenter' | 'viewer';

/** Profile row as returned by `GET /users/me` and admin `GET /users` (#2587).
 *  Mirrors the API's `UserOut` — no display_name/email/avatar fields exist
 *  backend-side. */
export interface UserProfileDto {
  id: number;
  username: string;
  role: UserRole | string;
  is_active?: boolean;
  must_set_password?: boolean;
  created_at?: string | null;
  updated_at?: string | null;
}

/** One refresh-token family as returned by `GET /auth/sessions` (#2588) —
 *  mirrors the API's `SessionInfo`. */
export interface AuthSessionDto {
  family_id: string;
  first_seen_at: string;
  last_active_at: string;
  expires_at: string;
  current: boolean;
}

// Share tunnel (#2572, runtime toggle #2641): `enabled` is the DB-backed
// runtime flag; `runtime` is the supervisor-derived lifecycle hint.
export interface ShareTunnelStatus {
  enabled: boolean;
  url: string | null;
  registered_at: string | null;
  public_url: string | null;
  active: boolean;
  runtime: 'stopped' | 'starting' | 'running';
}

export const api = {
  auth: {
    login: (password: string, username = 'user') =>
      req<{
        access_token: string;
        refresh_token: string;
        token_type: string;
        /** Present once #2587 lands — until then the JWT claims carry them. */
        user_id?: number;
        username?: string;
        role?: UserRole | string;
        must_set_password?: boolean;
      }>('POST', '/auth/login', {
        password,
        username,
      }),
    refresh: (refreshToken: string) =>
      req<{ access_token: string; refresh_token: string; token_type: string }>(
        'POST',
        '/auth/refresh',
        { refresh_token: refreshToken }
      ),
    status: () => req<{ enabled: boolean }>('GET', '/auth/status'),
    /** Mint a one-time device-pairing code for the QR onboarding flow (#2741). */
    pairStart: () =>
      req<{ code: string; expires_in: number; expires_at: string }>('POST', '/auth/pair/start'),
    /** Pending pairing state for the Settings poll (#2741). */
    pairStatus: (opts?: RequestOptions) =>
      req<{ pending: boolean; code: string | null; expires_in: number; expires_at: string | null }>(
        'GET',
        '/auth/pair/status',
        undefined,
        opts
      ),
    /** Own refresh-token families — the "where am I logged in" list (#2588). */
    sessions: (opts?: RequestOptions) =>
      req<{ sessions: AuthSessionDto[] }>('GET', '/auth/sessions', undefined, opts),
    /** Revoke one of the caller's own token families (#2588). */
    revokeSession: (familyId: string) =>
      req<void>('DELETE', `/auth/sessions/${encodeURIComponent(familyId)}`),
    /** Revoke every session except the caller's current one (#2730). */
    revokeOtherSessions: () => req<{ revoked: number }>('DELETE', '/auth/sessions/others'),
  },

  // Self-service profile + admin user CRUD (#2587). Admin routes answer 403
  // for non-admin roles — the UI gates them via session.role already.
  users: {
    me: (opts?: RequestOptions) => req<UserProfileDto>('GET', '/users/me', undefined, opts),
    /** `ProfileUpdateRequest` accepts `username` only (extra fields are a 422):
     *  role/is_active are admin-owned and no display-name/email/avatar columns
     *  exist on the users table (#2587). */
    updateMe: (data: { username?: string }) => req<UserProfileDto>('PATCH', '/users/me', data),
    /** Returns the updated `UserOut` (must_set_password cleared). */
    changeMyPassword: (data: { current_password: string; new_password: string }) =>
      req<UserProfileDto>('POST', '/users/me/password', data),
    list: (opts?: RequestOptions) =>
      req<UserProfileDto[]>('GET', '/users', undefined, opts),
    create: (data: { username: string; role?: UserRole | string }) =>
      req<UserProfileDto>('POST', '/users', data),
    update: (id: number, data: { role?: UserRole | string; is_active?: boolean }) =>
      req<UserProfileDto>('PATCH', `/users/${id}`, data),
    remove: (id: number) => req<void>('DELETE', `/users/${id}`),
    /** Revoke every session of a user (admin) — kills all token families. */
    revokeSessions: (id: number) => req<void>('DELETE', `/users/${id}/sessions`),
  },

  notes: {
    list: (tag?: string, limit = 1000, skip = 0) =>
      req<Note[]>(
        'GET',
        `/notes/?limit=${limit}&skip=${skip}${tag ? `&tag=${encodeURIComponent(tag)}` : ''}`
      ),
    get: (id: number) => req<Note>('GET', `/notes/${id}`),
    create: (data: {
      title: string;
      content: string;
      tags: string[];
      source_path?: string | null;
      source?: string;
    }) => req<Note & { gamification: GamificationResult }>('POST', '/notes/', data),
    update: (
      id: number,
      data: Partial<{ title: string; content: string; tags: string[]; source_path: string | null }>
    ) => req<Note & { gamification: GamificationResult }>('PUT', `/notes/${id}`, data),
    delete: (id: number) => req<void>('DELETE', `/notes/${id}`),
    bulkDelete: (ids: number[]) =>
      req<{ deleted: number; total: number }>('POST', '/notes/bulk-delete', { ids }),
    bulkTag: (ids: number[], tags: string[]) =>
      req<{ added: number; notes: number; tags: string[] }>('POST', '/notes/bulk-tag', {
        ids,
        tags,
      }),
    bulkUntag: (ids: number[], tags: string[]) =>
      req<{ removed: number; notes: number; tags: string[] }>('POST', '/notes/bulk-untag', {
        ids,
        tags,
      }),
    acceptTag: (noteId: number, tag: string) =>
      req<{ tag: string; gamification: GamificationResult }>(
        'POST',
        `/notes/${noteId}/accept-tag?tag_name=${encodeURIComponent(tag)}`
      ),
    backlinks: (id: number) => req<Note[]>('GET', `/notes/${id}/backlinks`),
    similar: (id: number, limit = 5) =>
      req<{ note: Note; score: number }[]>('GET', `/notes/${id}/similar?limit=${limit}`),
    semanticSearch: (query: string, limit = 10, threshold = 0.3) =>
      req<{ results: { note: Note; score: number }[] }>('POST', '/notes/search/semantic', {
        query,
        limit,
        threshold,
      }),
    collaborators: (id: number) =>
      req<{
        note_id: number;
        collaborators: CollaboratorInfo[];
        count: number;
        yjs_available: boolean;
      }>('GET', `/notes/${id}/collaborators`),
    listShares: (id: number) =>
      req<{ note_id: number; shares: NoteShare[] }>('GET', `/notes/${id}/shares`),
    createShare: (
      id: number,
      data: { role: 'viewer' | 'editor'; label?: string | null; expires_at?: string | null }
    ) => req<NoteShare>('POST', `/notes/${id}/shares`, data),
    updateShare: (
      id: number,
      shareId: number,
      data: { role?: 'viewer' | 'editor'; label?: string | null }
    ) => req<NoteShare>('PATCH', `/notes/${id}/shares/${shareId}`, data),
    deleteShare: (id: number, shareId: number) =>
      req<{ status: string; note_id: number; share_id: number }>(
        'DELETE',
        `/notes/${id}/shares/${shareId}`
      ),
    getShared: (shareToken: string) =>
      req<SharedNoteResponse>('GET', `/notes/shared/${encodeURIComponent(shareToken)}`),
  },

  tags: {
    list: () => req<Tag[]>('GET', '/tags/'),
    graph: () => req<GraphData>('GET', '/tags/graph'),
    create: (name: string, parent_id?: number) => req<Tag>('POST', '/tags/', { name, parent_id }),
  },

  gamification: {
    stats: () => req<GamificationStats>('GET', '/gamification/stats'),
    ping: () => req<GamificationResult>('POST', '/gamification/ping'),
    pomodoro: (data: { duration_minutes: number; pomodoro_id?: string }) =>
      req<GamificationResult>('POST', '/gamification/pomodoro', data, { silent: true }),
    history: (days = 30) =>
      req<{ date: string; xp: number }[]>('GET', `/gamification/streak-history?days=${days}`),
    events: (limit = 20, opts?: RequestOptions) =>
      req<{ type: string; xp: number; at: string }[]>(
        'GET',
        `/gamification/recent-events?limit=${limit}`,
        undefined,
        opts
      ),
    // Global activity-streak freeze (#1828). May 404 on backends that predate
    // the freeze instrument — callers must handle the throw.
    freezeStreak: () =>
      req<StreakFreezeResult>('POST', '/gamification/streak/freeze'),
  },

  achievements: {
    list: () => req<AchievementRecord[]>('GET', '/achievements/', undefined, { silent: true }),
    unlock: (achievement_key: string, unlocked_at?: string) =>
      req<AchievementUnlockResult>(
        'POST',
        '/achievements/unlock',
        { achievement_key, unlocked_at },
        { silent: true }
      ),
  },

  skills: {
    list: () => req<Skill[]>('GET', '/skills/'),
    tree: () => req<SkillTree>('GET', '/skills/tree'),
    sync: () => req<{ synced: number }>('POST', '/skills/sync'),
  },

  // Learning Paths (#2718): catalog reads + per-user mastery mutations.
  learn: {
    paths: (opts?: RequestOptions) =>
      req<LearnPathSummary[]>('GET', '/learn/paths', undefined, opts),
    graph: (opts?: RequestOptions) =>
      req<LearnGlobalGraph>('GET', '/learn/graph', undefined, opts),
    next: (limit = 20, opts?: RequestOptions) =>
      req<LearnFrontierItem[]>('GET', `/learn/next?limit=${limit}`, undefined, opts),
    path: (slug: string, opts?: RequestOptions) =>
      req<LearnPathDetail>('GET', `/learn/paths/${encodeURIComponent(slug)}`, undefined, opts),
    pathGraph: (slug: string, opts?: RequestOptions) =>
      req<LearnPathGraph>('GET', `/learn/paths/${encodeURIComponent(slug)}/graph`, undefined, opts),
    /** Idempotent open: materializes the progress row + checklist detail. */
    openConcept: (conceptId: number) =>
      req<LearnConceptDetail>('POST', `/learn/concepts/${conceptId}/open`),
    /** Persist checked study_items indices (rejected while locked → 409). */
    setItems: (conceptId: number, done: number[]) =>
      req<LearnConceptDetail>('PUT', `/learn/concepts/${conceptId}/items`, { done }),
    masterConcept: (conceptId: number) =>
      req<LearnConceptDetail>('POST', `/learn/concepts/${conceptId}/master`),
    resetConcept: (conceptId: number) =>
      req<LearnConceptDetail>('POST', `/learn/concepts/${conceptId}/reset`),
    deleteProgress: (conceptId: number) =>
      req<void>('DELETE', `/learn/concepts/${conceptId}/progress`),
  },

  goals: {
    list: (
      skip?: number,
      limit?: number,
      filters?: { state?: GoalState; context?: GoalContext },
      opts?: RequestOptions
    ) => {
      const params = new URLSearchParams();
      if (skip !== undefined) params.set('skip', String(skip));
      if (limit !== undefined) params.set('limit', String(limit));
      if (filters?.state) params.set('state', filters.state);
      if (filters?.context) params.set('context', filters.context);
      const qs = params.toString();
      return req<Goal[]>('GET', `/goals/${qs ? `?${qs}` : ''}`, undefined, opts);
    },
    get: (id: number) => req<Goal>('GET', `/goals/${id}`),
    create: (data: {
      title: string;
      description?: string;
      temporality?: string;
      context?: GoalContext;
      measurement_type?: string;
      target_value?: number;
      state?: GoalState;
      fail_config?: string;
      fail_emoji?: string;
      color?: string;
      theme?: string;
      tag_id?: number | null;
      note_id?: number | null;
      parent_id?: number | null;
      max_assignment_days?: number | null;
      priority?: number;
    }) => req<Goal>('POST', '/goals/', data),
    update: (id: number, data: Partial<Goal>) => req<Goal>('PUT', `/goals/${id}`, data),
    sort: (items: { id: number; priority: number }[]) =>
      req<{ updated: number }>('PATCH', '/goals/sort', { items }),
    complete: (id: number) =>
      req<{ goal: Goal; gamification: GamificationResult }>('POST', `/goals/${id}/complete`),
    fail: (id: number) => req<Goal>('POST', `/goals/${id}/fail`),
    pause: (id: number) => req<Goal>('POST', `/goals/${id}/pause`),
    resume: (id: number) => req<Goal>('POST', `/goals/${id}/resume`),
    reviewStatus: (opts?: RequestOptions) =>
      req<GoalReviewStatus>('GET', '/goals/review/status', undefined, opts),
    reviewDecision: (goalId: number) =>
      req<GoalReviewStatus>('POST', '/goals/review/decision', { goal_id: goalId }),
    reviewComplete: (skipped = false) =>
      req<GoalReviewStatus>('POST', '/goals/review/complete', { skipped }),
    updateReviewSettings: (data: { review_weekday?: number; ritual_active_goal_cap?: number }) =>
      req<GoalReviewStatus>('PUT', '/goals/review/settings', data),
    delete: (id: number) => req<void>('DELETE', `/goals/${id}`),
    streak: () => req<{ current_streak: number; best_streak: number }>('GET', '/goals/streak'),
    // ── Day check-off (#2518) — lands with PR #2543; until it ships every
    // call 404s and callers fall back to display-only (`silent` on reads).
    /** All goal day-checks for one local day — one fetch for the whole panel. */
    dayChecks: (check_date?: string, opts?: RequestOptions) =>
      req<GoalDayChecks>(
        'GET',
        `/goals/day-checks${check_date ? `?check_date=${encodeURIComponent(check_date)}` : ''}`,
        undefined,
        opts
      ),
    /** Mark a goal done for the given local day (idempotent per goal+day). */
    checkinDay: (id: number, check_date?: string) =>
      req<GoalDayCheckinResult>('POST', `/goals/${id}/checkin`, {
        ...(check_date ? { check_date } : {}),
      }),
    /** Remove a day's check-off (mis-tap). Idempotent. */
    uncheckDay: (id: number, check_date?: string) =>
      req<GoalDayCheckinResult>(
        'DELETE',
        `/goals/${id}/checkin${check_date ? `?check_date=${encodeURIComponent(check_date)}` : ''}`
      ),
    resolveRemoval: (id: number, action: 'delete' | 'manual' | 'cancel') =>
      req<Goal | { status: string }>('POST', `/goals/${id}/resolve-removal`, { action }),
    getContent: (id: number) =>
      req<{
        title: string;
        content: string;
        temporality?: string;
        measurement_type?: string;
        state?: string;
        fail_config?: string;
        fail_emoji?: string;
        color?: string;
      }>('GET', `/goals/${id}/content`),
    saveContent: (
      id: number,
      data: {
        title: string;
        content: string;
        temporality?: string;
        context?: GoalContext;
        measurement_type?: string;
        target_value?: number;
        state?: string;
        fail_config?: string;
        fail_emoji?: string;
        color?: string;
        theme?: string;
        note_id?: number | null;
        tag_id?: number | null;
        parent_id?: number | null;
        max_assignment_days?: number | null;
        description?: string;
      }
    ) => req<Goal>('POST', `/goals/${id}/content`, data),
  },

  planning: {
    getAssignments: (date: string) =>
      req<{
        date: string;
        goal_ids: number[];
        goal_event_ids?: Record<string, string>;
      }>('GET', `/planning/assignments?date=${encodeURIComponent(date)}`),
    // Assignments mirror into calendar_tasks by default so the real calendar
    // reflects planned goals; pass false to opt out. goal_event_ids links
    // event-sourced assignments back to their Google event for dedup.
    setAssignments: (
      date: string,
      goal_ids: number[],
      create_calendar_task = true,
      goal_event_ids?: Record<number, string>
    ) =>
      req<{ date: string; goal_ids: number[]; goal_event_ids?: Record<string, string> }>(
        'POST',
        '/planning/assignments',
        {
          date,
          goal_ids,
          create_calendar_task,
          ...(goal_event_ids ? { goal_event_ids } : {}),
        }
      ),
  },

  personalStreaks: {
    list: (
      opts?: { include_archived?: boolean; category?: string },
      reqOpts?: RequestOptions
    ) => {
      const params = new URLSearchParams();
      if (opts?.include_archived) params.set('include_archived', 'true');
      if (opts?.category) params.set('category', opts.category);
      const qs = params.toString();
      return req<PersonalStreak[]>('GET', `/personal-streaks/${qs ? '?' + qs : ''}`, undefined, reqOpts);
    },
    create: (data: {
      name: string;
      emoji?: string;
      icon?: string;
      description?: string;
      color?: string;
      theme?: string;
      category?: string;
      start_date?: string | null;
      target_date?: string | null;
      offset?: number;
      frequency?: string;
      frequency_days?: number;
      freeze_count?: number;
    }) => req<PersonalStreak>('POST', '/personal-streaks/', data),
    update: (
      id: number,
      data: {
        name?: string;
        emoji?: string;
        icon?: string;
        description?: string;
        color?: string;
        theme?: string;
        category?: string;
        start_date?: string | null;
        target_date?: string | null;
        offset?: number;
        frequency?: string;
        frequency_days?: number;
        is_archived?: boolean;
        freeze_count?: number;
      }
    ) => req<PersonalStreak>('PUT', `/personal-streaks/${id}`, data),
    delete: (id: number) => req<void>('DELETE', `/personal-streaks/${id}`),
    checkin: (id: number, data?: { note?: string; mood?: number; check_date?: string }) =>
      req<PersonalStreak>('POST', `/personal-streaks/${id}/checkin`, data || {}),
    undo: (id: number) => req<PersonalStreak>('DELETE', `/personal-streaks/${id}/checkin`),
    freeze: (id: number) => req<PersonalStreak>('POST', `/personal-streaks/${id}/freeze`),
    failDay: (id: number, data?: { date?: string }) =>
      req<PersonalStreak>('POST', `/personal-streaks/${id}/fail-day`, data || {}),
    stats: () => req<StreakStats>('GET', '/personal-streaks/stats'),
    categories: () => req<string[]>('GET', '/personal-streaks/categories'),
    history: (id: number, days = 90) =>
      req<{ date: string; note: string; mood: number | null; created_at: string }[]>(
        'GET',
        `/personal-streaks/${id}/history?days=${days}`
      ),
  },

  mood: {
    create: (data: { score: number; note?: string | null }) =>
      req<MoodEntry>('POST', '/mood/', data),
    today: () => req<MoodEntry | null>('GET', '/mood/today'),
    history: (days = 30) => req<MoodEntry[]>('GET', `/mood/history?days=${days}`),
    stats: () => req<MoodStats>('GET', '/mood/stats'),
  },

  // ── Gmail API (#42) — native Gmail client.
  // Errors: 401/403 → Google reconnect (scope bump), 404, 429, 413 attachment.
  // `accountId` scopes any call to one connected mailbox's credentials (#1659).
  // `status` also accepts no accountId for the aggregate view used by Settings
  // (connected flag + the full accounts list); data calls are always scoped.
  gmail: {
    status: (accountId?: number) =>
      req<GmailStatus>(
        'GET',
        `/integrations/gmail/status${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
    accounts: {
      list: () => req<EmailAccount[]>('GET', '/integrations/gmail/accounts', undefined, { providerAuth: true }),
      /** OAuth URL to connect an ADDITIONAL mailbox (popup + poll list). */
      authUrl: () => req<{ url: string }>('GET', '/integrations/gmail/accounts/auth', undefined, { providerAuth: true }),
      patch: (accountId: number, data: { display_name?: string; is_active?: boolean }) =>
        req<EmailAccount>('PATCH', `/integrations/gmail/accounts/${accountId}`, data, { providerAuth: true }),
      disconnect: (accountId: number) =>
        req<void>('DELETE', `/integrations/gmail/accounts/${accountId}`, undefined, { providerAuth: true }),
    },
    list: (
      params: {
        /** Gmail search syntax (from:, subject:, is:unread, …). */
        q?: string;
        /** Epoch or ISO-8601 lower bound → backend maps to after:<epoch>. */
        since?: string;
        /** Comma-joined system label ids: INBOX, SENT, IMPORTANT, UNREAD, … */
        labelIds?: string[];
        maxResults?: number;
        pageToken?: string | null;
        accountId?: number;
      } = {}
    ) => {
      const qs = new URLSearchParams();
      if (params.q) qs.set('q', params.q);
      if (params.since) qs.set('since', params.since);
      if (params.labelIds?.length) qs.set('label_ids', params.labelIds.join(','));
      qs.set('max_results', String(params.maxResults ?? 50));
      if (params.pageToken) qs.set('page_token', params.pageToken);
      if (params.accountId) qs.set('account_id', String(params.accountId));
      return req<GmailMessageList>('GET', `/integrations/gmail/messages?${qs.toString()}`, undefined, { providerAuth: true });
    },
    /** Mailbox labels (system + user) with unread counters (#2090). Older
     * backends 404 — callers degrade gracefully (no user labels / counts). */
    labels: (accountId?: number) =>
      req<GmailLabel[]>(
        'GET',
        `/integrations/gmail/labels${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
    get: (id: string, accountId?: number) =>
      req<GmailMessage>(
        'GET',
        `/integrations/gmail/messages/${encodeURIComponent(id)}${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
    attachment: (messageId: string, attachmentId: string, accountId?: number) =>
      req<GmailAttachmentDownload>(
        'GET',
        `/integrations/gmail/messages/${encodeURIComponent(messageId)}/attachments/${encodeURIComponent(attachmentId)}${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
    send: (input: GmailSendInput, accountId?: number) =>
      req<GmailSendResult>(
        'POST',
        `/integrations/gmail/messages/send${accountId ? `?account_id=${accountId}` : ''}`,
        input, { providerAuth: true }),
    archive: (id: string, accountId?: number) =>
      req<GmailMessageActionResult>(
        'POST',
        `/integrations/gmail/messages/${encodeURIComponent(id)}/archive${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
    trash: (id: string, accountId?: number) =>
      req<GmailMessageActionResult>(
        'POST',
        `/integrations/gmail/messages/${encodeURIComponent(id)}/trash${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
    untrash: (id: string, accountId?: number) =>
      req<GmailMessageActionResult>(
        'POST',
        `/integrations/gmail/messages/${encodeURIComponent(id)}/untrash${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
    read: (id: string, accountId?: number) =>
      req<GmailMessageActionResult>(
        'POST',
        `/integrations/gmail/messages/${encodeURIComponent(id)}/read${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
    unread: (id: string, accountId?: number) =>
      req<GmailMessageActionResult>(
        'POST',
        `/integrations/gmail/messages/${encodeURIComponent(id)}/unread${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
    /** Star toggle (#2090) — absent on older backends (404 → hide the control). */
    star: (id: string, accountId?: number) =>
      req<GmailMessageActionResult>(
        'POST',
        `/integrations/gmail/messages/${encodeURIComponent(id)}/star${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
    unstar: (id: string, accountId?: number) =>
      req<GmailMessageActionResult>(
        'POST',
        `/integrations/gmail/messages/${encodeURIComponent(id)}/unstar${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
    watchStatus: (accountId?: number) =>
      req<{ configured: boolean; state: GmailWatchState | null }>(
        'GET',
        `/integrations/gmail/watch${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
    watchRegister: (labelIds?: string[], accountId?: number) => {
      const qs = new URLSearchParams();
      if (labelIds?.length) qs.set('label_ids', labelIds.join(','));
      if (accountId) qs.set('account_id', String(accountId));
      const suffix = qs.toString() ? `?${qs.toString()}` : '';
      return req<GmailWatchState>('POST', `/integrations/gmail/watch${suffix}`, undefined, { providerAuth: true });
    },
    watchStop: (accountId?: number) =>
      req<{ status: string }>(
        'DELETE',
        `/integrations/gmail/watch${accountId ? `?account_id=${accountId}` : ''}`, undefined, { providerAuth: true }),
  },

  ai: {
    classify: (noteId: number, content: string, existingTags: string[]) =>
      req<{ note_id: number; status: string; suggestions: AISuggestion[] }>(
        'POST',
        '/ai/classify',
        { note_id: noteId, content, existing_tags: existingTags },
        { silent: true }
      ),
    // `ai_status`/`ai_status_detail` are optional — older backends only
    // expose the env flag, and the pill falls back to it (#1460).
    usage: () =>
      req<{
        ai_enabled: boolean;
        estimated_cost_usd: number;
        ai_status?: 'ok' | 'degraded' | 'unavailable' | 'disabled' | (string & {});
        ai_status_detail?: string | null;
      }>('GET', '/ai/usage'),
    dailyRecap: (date?: string) =>
      req<{ status: string; recap: string; suggestions: string[]; provider?: string }>(
        'POST',
        `/ai/daily-recap${date ? `?target_date=${encodeURIComponent(date)}` : ''}`
      ),
    cluster: (eps = 0.3, minSamples = 3, maxNotes = 500) =>
      req<{
        clusters: {
          cluster_id: number;
          note_ids: number[];
          note_count: number;
          representative_title: string;
          titles: string[];
        }[];
        total_notes: number;
        noise_count: number;
        error?: string;
      }>('POST', `/ai/cluster?eps=${eps}&min_samples=${minSamples}&max_notes=${maxNotes}`),
    chat: (messages: ChatWireMessage[], sessionId?: number | null) =>
      req<ChatJsonResult>('POST', '/ai/chat', { messages, session_id: sessionId ?? null }, { silent: true }),
    /**
     * Agent chat (#2552): runs the bounded tool-calling loop in ai-service
     * via POST /agent-tools/chat. Non-streaming — the response carries the
     * tool-call audit trail plus write actions awaiting user confirmation.
     */
    agentChat: (messages: ChatWireMessage[], sessionId?: number | null) =>
      req<AgentChatResult>(
        'POST',
        '/agent-tools/chat',
        { messages, session_id: sessionId ?? null },
        { silent: true }
      ),
    chatHistory: () =>
      req<{ session_id: number | null; messages: ChatHistoryMessage[] }>(
        'GET',
        '/ai/chat/history',
        undefined,
        { silent: true }
      ),
    clearChatHistory: () => req<{ status: string }>('DELETE', '/ai/chat/history', undefined, { silent: true }),
    /**
     * Streaming chat (#1131): POSTs to /ai/chat/stream and dispatches SSE
     * frames (session/meta/token/done/error) to ``handlers``. Returns a JSON
     * result instead when the API responds with a non-SSE body (AI disabled
     * or unavailable).
     */
    chatStream: async (
      messages: ChatWireMessage[],
      sessionId: number | null,
      handlers: ChatStreamHandlers,
      signal?: AbortSignal
    ): Promise<ChatJsonResult> => {
      const doFetch = () => {
        const token = getToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (token) headers['Authorization'] = `Bearer ${token}`;
        return fetch(`${BASE}/ai/chat/stream`, {
          method: 'POST',
          headers,
          body: JSON.stringify({ messages, session_id: sessionId }),
          signal,
        });
      };

      let res = await doFetch();

      // Mirror req()'s 401 flow: an access token that expired mid-request gets
      // one silent refresh + retry before the session is declared dead —
      // previously a still-valid refresh token force-logged the user out
      // mid-conversation (#2149).
      if (res.status === 401 && (await refreshAccessToken())) {
        res = await doFetch();
      }

      if (res.status === 401) {
        if (!isHandlingLogout) {
          isHandlingLogout = true;
          session.logout();
          showNotification(get(t)('apiErrors.sessionExpired'), 'error');
        }
        throw new Error('API POST /ai/chat/stream → 401 Unauthorized');
      }
      if (!res.ok) {
        const raw = await res.text().catch(() => res.statusText);
        throw new Error(`API POST /ai/chat/stream → ${res.status}: ${raw}`);
      }

      const contentType = res.headers.get('content-type') ?? '';
      if (!contentType.includes('text/event-stream')) {
        // Non-streaming JSON fallback (AI disabled / degraded response).
        return (await res.json()) as ChatJsonResult;
      }
      if (!res.body) throw new Error('Empty stream body');

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let idx: number;
        while ((idx = buffer.indexOf('\n\n')) >= 0) {
          const rawEvent = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          let eventName = '';
          let data = '';
          for (const line of rawEvent.split('\n')) {
            if (line.startsWith('event:')) eventName = line.slice(6).trim();
            else if (line.startsWith('data:')) data += line.slice(5).trim();
          }
          if (eventName) _dispatchChatSse(eventName, data, handlers);
        }
      }
      return { status: 'streamed' };
    },
    planSuggest: (input: {
      week_start: string;
      week_end: string;
      timezone: string;
      context_hint?: string | null;
    }) => req<PlanSuggestResponse>('POST', '/ai/plan-suggest', input, { silent: true }),
    // Agent memories (#2551) — user-scoped CRUD + privacy controls.
    memories: {
      list: (kind?: AgentMemoryKind, includeExpired = false) => {
        const qs = new URLSearchParams();
        if (kind) qs.set('kind', kind);
        if (includeExpired) qs.set('include_expired', 'true');
        const suffix = qs.toString() ? `?${qs.toString()}` : '';
        return req<{ memories: AgentMemory[]; settings: AgentMemorySettings }>(
          'GET',
          `/ai/memories${suffix}`,
          undefined,
          { silent: true }
        );
      },
      create: (input: { kind: AgentMemoryKind; content: string; expires_at?: string | null }) =>
        req<AgentMemory>('POST', '/ai/memories', input),
      update: (
        id: number,
        patch: {
          kind?: AgentMemoryKind;
          content?: string;
          expires_at?: string | null;
          clear_expires_at?: boolean;
        }
      ) => req<AgentMemory>('PATCH', `/ai/memories/${id}`, patch),
      remove: (id: number) => req<{ status: string; id: number }>('DELETE', `/ai/memories/${id}`),
      clear: (kind?: AgentMemoryKind) =>
        req<{ status: string; deleted: number }>(
          'DELETE',
          `/ai/memories${kind ? `?kind=${kind}` : ''}`
        ),
      export: () =>
        req<{ memories: AgentMemory[]; settings: AgentMemorySettings; exported_at: string }>(
          'GET',
          '/ai/memories/export'
        ),
      settings: (patch: {
        enabled?: boolean;
        extraction_enabled?: boolean;
        categories?: Partial<Record<AgentMemoryKind, boolean>>;
      }) => req<{ settings: AgentMemorySettings }>('PUT', '/ai/memories/settings', patch),
      distill: (noteId: number) =>
        req<{ status: string; created: number; memories: AgentMemory[] }>(
          'POST',
          '/ai/memories/distill',
          { note_id: noteId }
        ),
    },
  },

  agentTools: {
    list: () => req<{ tools: AgentToolInfo[] }>('GET', '/agent-tools', undefined, { silent: true }),
    actions: (status?: string, limit = 50) =>
      req<{ actions: AgentActionView[] }>(
        'GET',
        `/agent-tools/actions${status ? `?status=${status}&limit=${limit}` : `?limit=${limit}`}`,
        undefined,
        { silent: true }
      ),
    /** Batch-approve pending writes — one click can resolve a whole turn. */
    confirm: (ids: number[]) =>
      req<{ results: ({ id: number; status: string; resolved_as?: string; result?: Record<string, unknown>; error?: string })[] }>(
        'POST',
        '/agent-tools/actions/confirm',
        { ids }
      ),
    reject: (id: number) =>
      req<{ action: AgentActionView }>('POST', `/agent-tools/actions/${id}/reject`),
    settings: () =>
      req<{ enabled: Record<string, boolean>; auto_confirm: string[] }>(
        'GET',
        '/agent-tools/settings',
        undefined,
        { silent: true }
      ),
  },

  github: {
    status: (opts?: RequestOptions) =>
      req<{ connected: boolean; username: string | null }>(
        'GET',
        '/integrations/github/status',
        undefined,
        opts
      ),
    issues: (
      filter: string = 'all',
      perPage: number = 30,
      state: string = 'all',
      opts?: RequestOptions
    ) =>
      req<{
        issues: {
          id: number;
          number: number;
          title: string;
          repo: string;
          url: string;
          state: string;
          updated_at: string;
          author?: string;
        }[];
        stats: { total: number; open: number; closed: number };
        filter: string;
      }>('GET', `/integrations/github/issues?filter=${filter}&per_page=${perPage}&state=${state}`,
        undefined,
        opts
      ),
    pulls: (
      filter: string = 'all',
      perPage: number = 30,
      state: string = 'all',
      opts?: RequestOptions
    ) =>
      req<{
        pulls: {
          id: number;
          number: number;
          title: string;
          repo: string;
          url: string;
          state: string;
          draft: boolean;
          merged_at?: string | null;
          updated_at: string;
          author?: string;
        }[];
        stats: { total: number; open: number; closed: number; draft: number };
        filter: string;
      }>('GET', `/integrations/github/pulls?filter=${filter}&per_page=${perPage}&state=${state}`,
        undefined,
        opts
      ),
    // State changes (closed/merged) since a timestamp — backs the status-bar
    // digest pill. `involves:` + `closed:>=` server-side so the user's own
    // merged PRs and older items are covered, unlike the assigned lists.
    activity: (
      since: string,
      opts?: RequestOptions
    ) =>
      req<{
        prs: {
          id: number;
          number: number;
          title: string;
          repo: string;
          url: string;
          state: string;
          draft: boolean;
          merged_at?: string | null;
          closed_at?: string | null;
          updated_at: string;
          author?: string;
        }[];
        issues: {
          id: number;
          number: number;
          title: string;
          repo: string;
          url: string;
          state: string;
          closed_at?: string | null;
          updated_at: string;
          author?: string;
        }[];
      }>('GET', `/integrations/github/activity?since=${encodeURIComponent(since)}`,
        undefined,
        opts
      ),
    repos: (optsOrPage?: RequestOptions | number, perPage: number = 30, opts?: RequestOptions) => {
      const isPage = typeof optsOrPage === 'number';
      const page = isPage ? optsOrPage : 1;
      const reqOpts = isPage ? opts : optsOrPage;
      const query = isPage ? `?page=${page}&per_page=${perPage}` : '';
      return req<{
        repos: {
          id: number;
          name: string;
          full_name: string;
          description?: string | null;
          private?: boolean;
          url?: string;
          default_branch?: string;
          stargazers_count?: number;
          updated_at?: string;
          color: string;
        }[];
      }>('GET', `/integrations/github/repos${query}`, undefined, reqOpts);
    },
    // GitHub Organizations (#766): org endpoints answer 428 with
    // {detail: {reauth_required: true}} when the stored token predates the
    // read:org scope — callers should route through the OAuth flow again.
    orgs: (opts?: RequestOptions) =>
      req<{
        orgs: {
          login: string;
          id: number;
          avatar_url: string | null;
          avatarUrl: string | null;
          name: string | null;
          description: string | null;
          url: string | null;
        }[];
      }>('GET', '/integrations/github/orgs', undefined, opts),
    orgDetails: (org: string, opts?: RequestOptions) =>
      req<{
        org: {
          login: string;
          id: number;
          name: string | null;
          description: string | null;
          avatar_url: string | null;
          avatarUrl: string | null;
          html_url: string | null;
          blog: string | null;
          location: string | null;
          public_repos?: number;
          created_at?: string;
          updated_at?: string;
        };
      }>('GET', `/integrations/github/orgs/${encodeURIComponent(org)}`, undefined, opts),
    orgRepos: (org: string, page: number = 1, perPage: number = 30, opts?: RequestOptions) =>
      req<{
        repos: {
          id: number;
          name: string;
          full_name: string;
          description: string | null;
          private: boolean;
          url: string;
          default_branch: string;
          stargazers_count?: number;
          updated_at: string;
          color: string;
        }[];
      }>(
        'GET',
        `/integrations/github/orgs/${encodeURIComponent(org)}/repos?page=${page}&per_page=${perPage}`,
        undefined,
        opts
      ),
    orgRepoBranches: (org: string, repo: string, opts?: RequestOptions) =>
      req<{ branches: { name: string; protected: boolean; commit_sha: string | null }[] }>(
        'GET',
        `/integrations/github/orgs/${encodeURIComponent(org)}/repos/${encodeURIComponent(repo)}/branches`,
        undefined,
        opts
      ),
    // Vault Git Sync (#768 / #769): links a GitHub repo as the vault remote
    // and exposes manual pull/push/commit triggers + status.
    vault: {
      link: (repoUrl: string, branch?: string | null, opts?: RequestOptions) =>
        req<{
          ok: boolean;
          detail: string;
          lastSync: {
            branch: string | null;
            ahead: number;
            behind: number;
            dirty: boolean;
            conflict_state: string | null;
            last_commit_at: string | null;
            last_push_at: string | null;
            last_pull_at: string | null;
          } | null;
        }>(
          'POST',
          '/vault/git/link',
          { repo_url: repoUrl, branch: branch ?? null },
          opts
        ),
      unlink: (opts?: RequestOptions) =>
        req<{ ok: boolean; detail: string; lastSync: null }>(
          'DELETE',
          '/vault/git/link',
          undefined,
          opts
        ),
      status: (opts?: RequestOptions) =>
        req<{
          ok: boolean;
          linked: boolean;
          repo_url: string | null;
          detail: string;
          lastSync: {
            branch: string | null;
            ahead: number;
            behind: number;
            dirty: boolean;
            conflict_state: string | null;
            last_commit_at: string | null;
            last_push_at: string | null;
            last_pull_at: string | null;
          };
          worker?: Record<string, unknown>;
        }>('GET', '/vault/git/status', undefined, opts),
      pull: (opts?: RequestOptions) =>
        req<{
          ok: boolean;
          detail: string;
          lastSync: {
            branch: string | null;
            ahead: number;
            behind: number;
            dirty: boolean;
            conflict_state: string | null;
            last_commit_at: string | null;
            last_push_at: string | null;
            last_pull_at: string | null;
          } | null;
        }>('POST', '/vault/git/pull', undefined, opts),
      push: (opts?: RequestOptions) =>
        req<{
          ok: boolean;
          detail: string;
          lastSync: {
            branch: string | null;
            ahead: number;
            behind: number;
            dirty: boolean;
            conflict_state: string | null;
            last_commit_at: string | null;
            last_push_at: string | null;
            last_pull_at: string | null;
          } | null;
        }>('POST', '/vault/git/push', undefined, opts),
      commit: (message?: string, opts?: RequestOptions) =>
        req<{
          ok: boolean;
          detail: string;
          lastSync: {
            branch: string | null;
            ahead: number;
            behind: number;
            dirty: boolean;
            conflict_state: string | null;
            last_commit_at: string | null;
            last_push_at: string | null;
            last_pull_at: string | null;
          } | null;
        }>('POST', '/vault/git/commit', message ? { message } : {}, opts),
    },
    startDeviceAuth: () =>
      req<{
        poll_token: string;
        user_code: string;
        verification_uri: string;
        verification_uri_secondary?: string;
        expires_in: number;
        interval: number;
      }>('GET', '/integrations/github/oauth/device/start'),
    pollDeviceCode: (pollToken: string) =>
      req<
        | { status: 'authorized'; token_type: string; scope: string }
        | { status: 'pending' | 'slowdown' | 'expired' | 'denied'; message: string }
      >('POST', '/integrations/github/oauth/device/polling', { poll_token: pollToken }),
    startWebFlow: () =>
      req<{ authorize_url: string; redirect_uri: string }>(
        'GET',
        '/integrations/github/oauth/web/start'
      ),
    oauthCallback: (code: string, state?: string) =>
      req<{ status: string; token_type: string; scope: string }>(
        'GET',
        `/integrations/github/oauth/callback?code=${encodeURIComponent(code)}${state ? `&state=${encodeURIComponent(state)}` : ''}`
      ),
    revoke: () => req<{ status: string }>('POST', '/integrations/github/oauth/revoke'),
    initVaultRepo: (payload: {
      name: string;
      description?: string;
      private?: boolean;
      org?: string;
      branch?: string;
      commit_message?: string;
      auto_push?: boolean;
    }) =>
      req<{
        ok: boolean;
        partial: boolean;
        repoUrl: string;
        cloneUrl: string;
        fullName: string;
        branch: string;
        commitSha: string | null;
        pushed: boolean;
        remote: string;
        gitignoreCreated: boolean;
        failedStep: string | null;
        detail: string;
      }>('POST', '/integrations/github/vault/init-repo', payload),
  },

  google: {
    authUrl: () => req<{ url: string }>('GET', '/integrations/google/auth'),
    status: (opts?: RequestOptions) =>
      req<{ connected: boolean; reauth_required?: boolean }>(
        'GET',
        '/integrations/google/status',
        undefined,
        opts
      ),
    disconnect: () => req<{ status: string }>('POST', '/integrations/google/disconnect'),
    gmail: (maxResults = 10) =>
      req<{ messages: unknown[] } | unknown[]>(
        'GET',
        `/integrations/google/gmail?max_results=${maxResults}`,
        undefined,
        { providerAuth: true }
      ),
    calendarStatus: () =>
      req<{
        connected: boolean;
        reauth_required?: boolean;
        calendars: number;
        cached_events: number;
        last_synced_at: string | null;
      }>('GET', '/integrations/google/calendar/status'),
    calendarSync: () =>
      req<{ synced_at: string; calendars: { calendar_id: string; error?: string }[] }>(
        'POST',
        '/integrations/google/calendar/sync',
        undefined,
        { providerAuth: true }
      ),
    calendars: () =>
      req<GoogleCalendarListItem[]>('GET', '/integrations/google/calendars', undefined, {
        providerAuth: true,
      }),
    calendarEvents: (params?: { start?: string; end?: string; calendar_id?: string }) => {
      const qs = new URLSearchParams();
      if (params?.start) qs.set('start', params.start);
      if (params?.end) qs.set('end', params.end);
      if (params?.calendar_id) qs.set('calendar_id', params.calendar_id);
      const suffix = qs.toString() ? `?${qs.toString()}` : '';
      return req<CalendarEvent[]>('GET', `/integrations/google/calendar/events${suffix}`, undefined, {
        providerAuth: true,
      });
    },
    calendarCreateEvent: (input: {
      summary: string;
      start: { dateTime?: string; date?: string; timeZone?: string };
      end: { dateTime?: string; date?: string; timeZone?: string };
      description?: string;
      location?: string;
      attendees?: string[];
      color_id?: string;
      calendar_id?: string;
    }) =>
      req<{ google_id: string; calendar_id: string; summary: string | null }>(
        'POST',
        '/integrations/google/calendar/events',
        input,
        { providerAuth: true }
      ),
    calendarUpdateEvent: (
      googleEventId: string,
      patch: {
        summary?: string;
        start?: { dateTime?: string; date?: string; timeZone?: string };
        end?: { dateTime?: string; date?: string; timeZone?: string };
        description?: string;
        location?: string;
        attendees?: string[];
        color_id?: string;
      },
      calendarId?: string
    ) => {
      const qs = calendarId ? `?calendar_id=${encodeURIComponent(calendarId)}` : '';
      return req<{ google_id: string; summary: string | null }>(
        'PATCH',
        `/integrations/google/calendar/events/${encodeURIComponent(googleEventId)}${qs}`,
        patch,
        { providerAuth: true }
      );
    },
    calendarDeleteEvent: (googleEventId: string, calendarId?: string) => {
      const qs = calendarId ? `?calendar_id=${encodeURIComponent(calendarId)}` : '';
      return req<{ status: string }>(
        'DELETE',
        `/integrations/google/calendar/events/${encodeURIComponent(googleEventId)}${qs}`,
        undefined,
        { providerAuth: true }
      );
    },
  },

  // Aggregated connection-health snapshot (#2515): the periodic backend
  // sweep's persisted per-provider states — cheap (no provider fan-out).
  integrations: {
    health: (opts?: RequestOptions) =>
      req<IntegrationsHealthResponse>('GET', '/integrations/health', undefined, opts),
    healthCheck: () => req<IntegrationsHealthResponse>('POST', '/integrations/health/check'),
  },

  // Spotify integration (#45). All endpoints accept an optional access-token
  // override sent as `X-Spotify-Token` (backend contract: header wins over the
  // stored OAuth token). Calls run silent — the /spotify UI maps 401/403/404/429
  // to dedicated states (reconnect, Premium upsell, no device, rate limit)
  // instead of generic error toasts.
  spotify: {
    authUrl: () => req<{ url: string }>('GET', '/integrations/spotify/auth'),
    status: (token?: string | null) =>
      req<SpotifyStatus>('GET', '/integrations/spotify/status', undefined, spotifyOpts(token)),
    disconnect: () =>
      req<{ status: string; manage_apps_url: string }>(
        'POST',
        '/integrations/spotify/disconnect',
        undefined,
        { silent: true }
      ),
    currentlyPlaying: (token?: string | null) =>
      req<SpotifyPlaybackState>(
        'GET',
        '/integrations/spotify/currently-playing',
        undefined,
        spotifyOpts(token)
      ),
    recentlyPlayed: (limit = 20, token?: string | null) =>
      req<{ played_at: string | null; track: SpotifyTrack | null }[]>(
        'GET',
        `/integrations/spotify/recently-played?limit=${limit}`,
        undefined,
        spotifyOpts(token)
      ),
    topArtists: (timeRange = 'medium_term', limit = 20, token?: string | null) =>
      req<SpotifyArtist[]>(
        'GET',
        `/integrations/spotify/top-artists?time_range=${encodeURIComponent(timeRange)}&limit=${limit}`,
        undefined,
        spotifyOpts(token)
      ),
    topTracks: (timeRange = 'medium_term', limit = 20, token?: string | null) =>
      req<SpotifyTrack[]>(
        'GET',
        `/integrations/spotify/top-tracks?time_range=${encodeURIComponent(timeRange)}&limit=${limit}`,
        undefined,
        spotifyOpts(token)
      ),
    playlists: (limit = 20, offset = 0, token?: string | null) =>
      req<SpotifyPlaylist[]>(
        'GET',
        `/integrations/spotify/playlists?limit=${limit}&offset=${offset}`,
        undefined,
        spotifyOpts(token)
      ),
    playlist: (playlistId: string, token?: string | null) =>
      req<SpotifyPlaylist>(
        'GET',
        `/integrations/spotify/playlists/${encodeURIComponent(playlistId)}`,
        undefined,
        spotifyOpts(token)
      ),
    play: (body: SpotifyPlayRequest, token?: string | null) =>
      req<{ status: string }>('PUT', '/integrations/spotify/play', body, spotifyOpts(token)),
    pause: (deviceId?: string | null, token?: string | null) => {
      const qs = deviceId ? `?device_id=${encodeURIComponent(deviceId)}` : '';
      return req<{ status: string }>('PUT', `/integrations/spotify/pause${qs}`, undefined, spotifyOpts(token));
    },
    next: (deviceId?: string | null, token?: string | null) => {
      const qs = deviceId ? `?device_id=${encodeURIComponent(deviceId)}` : '';
      return req<{ status: string }>('POST', `/integrations/spotify/next${qs}`, undefined, spotifyOpts(token));
    },
    previous: (deviceId?: string | null, token?: string | null) => {
      const qs = deviceId ? `?device_id=${encodeURIComponent(deviceId)}` : '';
      return req<{ status: string }>('POST', `/integrations/spotify/previous${qs}`, undefined, spotifyOpts(token));
    },
  },

  calendarTasks: {
    list: (params?: { start?: string; end?: string; date?: string; unscheduled?: boolean }) => {
      const qs = new URLSearchParams();
      if (params?.start) qs.set('start', params.start);
      if (params?.end) qs.set('end', params.end);
      if (params?.date) qs.set('date', params.date);
      if (params?.unscheduled) qs.set('unscheduled', 'true');
      const suffix = qs.toString() ? `?${qs.toString()}` : '';
      return req<CalendarTask[]>('GET', `/calendar/tasks${suffix}`);
    },
    executionQueue: (date?: string) => {
      const suffix = date ? `?date=${encodeURIComponent(date)}` : '';
      return req<CalendarTask[]>('GET', `/calendar/tasks/execution-queue${suffix}`);
    },
    create: (input: CalendarTaskCreateInput, opts?: RequestOptions) =>
      req<CalendarTask>('POST', '/calendar/tasks', input, opts),
    update: (id: number, input: CalendarTaskUpdateInput, opts?: RequestOptions) =>
      req<CalendarTask>('PATCH', `/calendar/tasks/${id}`, input, opts),
    remove: (id: number) => req<void>('DELETE', `/calendar/tasks/${id}`),
    toggleDone: (id: number) => req<CalendarTask>('POST', `/calendar/tasks/${id}/done`),
    duplicate: (id: number, overrides?: { date?: string; title?: string }) =>
      req<CalendarTask>('POST', `/calendar/tasks/${id}/duplicate`, overrides ?? {}),
    dayMetrics: (params: { start: string; end: string }) =>
      req<CalendarDayMetrics[]>(
        'GET',
        `/calendar/day-metrics?start=${params.start}&end=${params.end}`
      ),
  },

  config: {
    setupStatus: () => req<{ needs_setup: boolean }>('GET', '/config/setup-status'),
    setup: (auth_password: string, vault_path?: string) =>
      req<{
        status: string;
        message: string;
        requires_restart?: boolean;
        restart_reason?: string;
      }>('POST', '/config/setup', {
        auth_password,
        vault_path,
      }),

    get: (opts?: RequestOptions) =>
      req<{
        gemini_api_key: string | null;
        vault_path: string | null;
        daily_notes_folder: string | null;
        daily_notes_date_format: string | null;
        vault_objectives_folder: string | null;
        vault_skills_folder: string | null;
        github_username: string | null;
        github_token: string | null;
        github_client_id: string | null;
        github_client_secret: string | null;
        google_client_id: string | null;
        google_client_secret: string | null;
        google_redirect_uri: string | null;
        google_gmail_pubsub_topic: string | null;
        openai_base_url: string | null;
        llm_model: string | null;
        embedding_model: string | null;
        app_env: string | null;
        vault_inbox_folder: string | null;
        vault_templates_folder: string | null;
        public_url: string | null;
        ritual_day_cutoff_hour: string | null;
        git_sync_enabled: string | null;
        git_sync_commit_interval: string | null;
        git_sync_push_interval: string | null;
        git_sync_merge_strategy: string | null;
        configured_keys: string[];
      }>('GET', '/config', undefined, opts),
    update: (data: {
      gemini_api_key?: string;
      vault_path?: string;
      daily_notes_folder?: string;
      daily_notes_date_format?: string;
      vault_inbox_folder?: string;
      vault_templates_folder?: string;
      public_url?: string;
      vault_objectives_folder?: string;
      vault_skills_folder?: string;
      github_token?: string;
      github_username?: string;
      github_client_id?: string;
      github_client_secret?: string;
      google_client_id?: string;
      google_client_secret?: string;
      google_redirect_uri?: string;
      google_gmail_pubsub_topic?: string;
      openai_api_key?: string;
      openai_base_url?: string;
      llm_model?: string;
      embedding_model?: string;
      ritual_day_cutoff_hour?: string;
      git_sync_enabled?: string;
      git_sync_commit_interval?: string;
      git_sync_push_interval?: string;
      git_sync_merge_strategy?: string;
    }) =>
      req<{
        status: string;
        message: string;
        requires_restart?: boolean;
        restart_reason?: string;
      }>('POST', '/config', data),
    keys: () =>
      req<{
        keys: { key: string; env_key: string | null; public: boolean; description: string }[];
      }>('GET', '/config/keys'),
    gamification: () =>
      req<{
        xp_table: Record<string, number>;
        plant_stages: { stage: number; name: string; xp_required: number }[];
        streak_milestones: number[];
      }>('GET', '/config/gamification'),
  },
  stats: {
    system: () =>
      req<{
        notes: number;
        tags: number;
        goals: number;
        skills: number;
        total_xp: number;
        current_streak: number;
        xp_events_week: number;
      }>('GET', '/stats/system'),
    activity: (days = 30) =>
      req<{
        days: { date: string; notes_created: number; xp_events: number }[];
      }>('GET', `/stats/activity?days=${days}`),
  },
  analytics: {
    dashboard: (days = 30) => req<AnalyticsDashboard>('GET', `/analytics/dashboard?days=${days}`),
    overview: (days = 180) =>
      req<AnalyticsOverview>('GET', `/analytics/overview?days=${days}`),
    track: (event_type: string, event_data?: Record<string, unknown>) =>
      req<{ status: string; id: number }>(
        'POST',
        '/analytics/track',
        { event_type, event_data },
        { silent: true }
      ),
    usage: (days = 30) => req<UsageSummary>('GET', `/analytics/usage?days=${days}`),
    github: () => req<GithubActivityPayload>('GET', '/analytics/github'),
  },
  export: {
    markdownUrl: () => `${BASE}/export/notes/markdown`,
    htmlUrl: () => `${BASE}/export/notes/html`,
    zipUrl: () => `${BASE}/export/notes/zip`,
  },

  embeddings: {
    deadLetters: (limit = 50) =>
      req<EmbeddingFailure[]>('GET', `/notes/embeddings/dead-letters?limit=${limit}`),
    resetDeadLetter: (noteId: number) =>
      req<{ status: string; note_id: number }>(
        'POST',
        `/notes/embeddings/dead-letters/${noteId}/reset`
      ),
    purgeDeadLetters: () => req<{ purged: number }>('DELETE', '/notes/embeddings/dead-letters'),
  },

  folders: {
    list: () => req<{ folders: string[] }>('GET', '/folders/'),
    create: async (path: string) => {
      return req('POST', '/folders/', { path });
    },
    delete: async (path: string) => {
      return req('DELETE', `/folders/${encodeURIComponent(path)}`);
    },
    rename: async (oldPath: string, newPath: string) => {
      return req<{
        status: string;
        old_path: string;
        new_path: string;
        paths_rewritten: number;
        config_keys_updated: string[];
      }>('POST', '/folders/rename', { old_path: oldPath, new_path: newPath });
    },
  },

  upload: {
    image: async (file: File, target: 'uploads' | 'vault' = 'uploads') => {
      const form = new FormData();
      form.append('file', file);
      const token = getToken();
      const headers: Record<string, string> = {};
      if (token) headers['Authorization'] = `Bearer ${token}`;
      const res = await fetch(`${BASE}/upload/image?target=${target}`, {
        method: 'POST',
        headers,
        body: form,
      });
      if (!res.ok) {
        const err = await res.text().catch(() => res.statusText);
        throw new Error(`Upload failed: ${res.status} ${err}`);
      }
      const result = (await res.json()) as UploadResult;
      result.url = result.url.startsWith('http') ? result.url : `${BASE}${result.url}`;
      return result;
    },
    file: async (file: File, target: 'uploads' | 'vault' = 'uploads') => {
      const form = new FormData();
      form.append('file', file);
      const token = getToken();
      const headers: Record<string, string> = {};
      if (token) headers['Authorization'] = `Bearer ${token}`;
      const res = await fetch(`${BASE}/upload/file?target=${target}`, {
        method: 'POST',
        headers,
        body: form,
      });
      if (!res.ok) {
        const err = await res.text().catch(() => res.statusText);
        throw new Error(`Upload failed: ${res.status} ${err}`);
      }
      const result = (await res.json()) as UploadResult;
      result.url = result.url.startsWith('http') ? result.url : `${BASE}${result.url}`;
      return result;
    },
  },

  // Generic per-user JSON settings persisted in the DB (#969). Values are
  // namespaced server-side; `key` must match /^[a-z][a-z0-9_-]{0,62}$/.
  userSettings: {
    get: <T = unknown>(key: string, opts?: RequestOptions) =>
      req<{ key: string; value: T | null }>(
        'GET',
        `/user-settings/${encodeURIComponent(key)}`,
        undefined,
        { silent: true, ...opts }
      ),
    set: (key: string, value: unknown, opts?: RequestOptions) =>
      req<{ key: string; value: unknown }>(
        'PUT',
        `/user-settings/${encodeURIComponent(key)}`,
        { value },
        { silent: true, ...opts }
      ),
  },

  push: {
    vapidPublicKey: () => req<{ publicKey: string | null }>('GET', '/push/vapid-public-key'),
    subscribe: (endpoint: string, keys: { p256dh: string; auth: string }) =>
      req<{ status: string }>('POST', '/push/subscribe', { endpoint, keys }),
    unsubscribe: () => req<{ status: string }>('POST', '/push/unsubscribe'),
    test: (title: string, body: string) =>
      req<{ status: string }>('POST', '/push/test', { title, body }),
  },

  sync: {
    conflicts: (opts?: RequestOptions) =>
      req<{ conflicts: SyncConflict[]; count: number }>('GET', '/sync/conflicts', undefined, opts),
    resolve: (noteId: number, resolution: string, mergedContent?: string) =>
      req<{ status: string; note_id: number; resolution: string }>(
        'POST',
        `/sync/resolve/${noteId}`,
        { resolution, merged_content: mergedContent ?? null }
      ),
    status: () =>
      req<{
        last_sync_time: string | null;
        pending_conflicts: number;
        total_synced: number;
        server_time: string;
      }>('GET', '/sync/status'),
  },

  power: {
    status: () =>
      req<{
        docker_available: boolean;
        services: {
          name: string;
          status: 'running' | 'stopped' | 'unknown';
          healthy: boolean | null;
        }[];
        hibernating: boolean;
      }>('GET', '/system/power/status'),
    sleep: () =>
      req<{ status: string; message: string; affected: string[] }>('POST', '/system/power/sleep'),
    wake: () =>
      req<{ status: string; message: string; affected: string[] }>('POST', '/system/power/wake'),
    shutdown: () =>
      req<{ status: string; message: string; affected: string[] }>(
        'POST',
        '/system/power/shutdown'
      ),
  },

  // ── Developer diagnostics (#2553) ─────────────────────────────────────────
  // Backend: api/routers/diagnostics.py. Every endpoint is JWT-gated and the
  // bundle/agent-context payloads are scrubbed of secrets server-side.
  diagnostics: {
    logServices: () =>
      req<{
        services: {
          service: string;
          file: string;
          available: boolean;
          size_bytes: number | null;
          modified: string | null;
        }[];
      }>('GET', '/diagnostics/logs/services'),
    logs: (
      service: string,
      opts?: { lines?: number; level?: string; search?: string }
    ) => {
      const params = new URLSearchParams({ service });
      params.set('lines', String(opts?.lines ?? 200));
      if (opts?.level) params.set('level', opts.level);
      if (opts?.search) params.set('search', opts.search);
      return req<{
        service: string;
        file: string;
        matched: number;
        truncated: boolean;
        lines: {
          raw: string;
          level: string | null;
          ts: string | null;
          logger?: string;
          message: string;
        }[];
      }>('GET', `/diagnostics/logs?${params.toString()}`);
    },
    bundle: () => req<Record<string, unknown>>('GET', '/diagnostics/bundle'),
    agentContext: () => req<Record<string, unknown>>('GET', '/diagnostics/agent-context'),
    // Legacy /debug (main.py) — exists only when APP_ENV != production.
    debug: () => req<Record<string, unknown>>('GET', '/debug'),
    getLogLevel: () =>
      req<{ level: string; configured: string; levels: string[] }>(
        'GET',
        '/diagnostics/log-level'
      ),
    setLogLevel: (level: string) =>
      req<{ level: string; persisted: boolean }>('POST', '/diagnostics/log-level', {
        level,
      }),
  },

  // Share-only public ingress (#2572): ephemeral cloudflared quick tunnel +
  // share-proxy whitelist. `url`/`registered_at` come from the supervisor's
  // last registration; `active` means public_url currently points at the
  // tunnel. `enabled` is the runtime flag toggled by enable()/disable()
  // (#2641 — Settings → Servicios; SHARE_TUNNEL_ENABLED is deprecated).
  shareTunnel: {
    status: () => req<ShareTunnelStatus>('GET', '/share-tunnel/status'),
    // Both return the post-toggle status so callers update in one round-trip.
    enable: () => req<ShareTunnelStatus>('POST', '/share-tunnel/enable'),
    disable: () => req<ShareTunnelStatus>('POST', '/share-tunnel/disable'),
  },

  // ── Strava integration (#44) ────────────────────────────────────────────────
  // Backend: api/routers/integrations/strava.py. Tokens stay server-side —
  // the OAuth callback renders a self-closing popup page, so callers poll
  // `status()` until `connected` flips (same pattern as api.google).
  strava: {
    // `auth`/`status`/`disconnect` only need the user JWT — a 401 there IS a
    // session problem, so they keep the default logout flow.
    authUrl: () => req<StravaAuthUrl>('GET', '/integrations/strava/auth'),
    status: () =>
      req<StravaStatus>('GET', '/integrations/strava/status', undefined, { silent: true }),
    disconnect: () =>
      req<{ status: string }>('POST', '/integrations/strava/disconnect'),
    // Data endpoints can 401 on a missing/expired *Strava* token — providerAuth
    // keeps that from triggering the global logout; silent lets the page map
    // it to a reconnect state instead of a generic toast.
    activities: (params: {
      page?: number;
      per_page?: number;
      before?: number;
      after?: number;
      sport_type?: string;
    } = {}) => {
      const qs = new URLSearchParams();
      if (params.page) qs.set('page', String(params.page));
      if (params.per_page) qs.set('per_page', String(params.per_page));
      if (params.before) qs.set('before', String(params.before));
      if (params.after) qs.set('after', String(params.after));
      if (params.sport_type) qs.set('sport_type', params.sport_type);
      const suffix = qs.toString() ? `?${qs.toString()}` : '';
      return req<StravaActivity[]>('GET', `/integrations/strava/activities${suffix}`, undefined, {
        silent: true,
        providerAuth: true,
      });
    },
    activity: (id: number) =>
      req<StravaActivity>('GET', `/integrations/strava/activities/${id}`, undefined, {
        silent: true,
        providerAuth: true,
      }),
    activityStreams: (id: number, keys?: string) => {
      const qs = keys ? `?keys=${encodeURIComponent(keys)}` : '';
      return req<StravaStreams>(
        'GET',
        `/integrations/strava/activities/${id}/streams${qs}`,
        undefined,
        { silent: true, providerAuth: true }
      );
    },
    athlete: () =>
      req<StravaAthleteSummary>('GET', '/integrations/strava/athlete', undefined, {
        silent: true,
        providerAuth: true,
      }),
    stats: () =>
      req<StravaStats>('GET', '/integrations/strava/stats', undefined, {
        silent: true,
        providerAuth: true,
      }),
    routes: (params: { page?: number; per_page?: number } = {}) => {
      const qs = new URLSearchParams();
      if (params.page) qs.set('page', String(params.page));
      if (params.per_page) qs.set('per_page', String(params.per_page));
      const suffix = qs.toString() ? `?${qs.toString()}` : '';
      return req<StravaRoute[]>('GET', `/integrations/strava/routes${suffix}`, undefined, {
        silent: true,
        providerAuth: true,
      });
    },
    sync: () =>
      req<StravaSyncResult>('POST', '/integrations/strava/sync', undefined, {
        silent: true,
        providerAuth: true,
      }),
  },
  // ── Google Contacts (#43) — dedicated surface over the People API via
  // /integrations/contacts (JWT-protected, shares the Google OAuth token).
  contacts: {
    status: () => req<ContactsStatus>('GET', '/integrations/contacts/status', undefined, { providerAuth: true }),
    list: (params?: {
      q?: string;
      group?: string;
      pageSize?: number;
      pageToken?: string;
    }) => {
      const qs = new URLSearchParams();
      if (params?.q) qs.set('q', params.q);
      if (params?.group) qs.set('group', params.group);
      if (params?.pageSize) qs.set('page_size', String(params.pageSize));
      if (params?.pageToken) qs.set('page_token', params.pageToken);
      const suffix = qs.toString() ? `?${qs.toString()}` : '';
      return req<ContactList>('GET', `/integrations/contacts/${suffix}`, undefined, { providerAuth: true });
    },
    get: (resourceName: string) =>
      req<Contact>(
        'GET',
        `/integrations/contacts/${resourceName.split('/').map(encodeURIComponent).join('/')}`, undefined, { providerAuth: true }),
    create: (data: ContactWriteInput) =>
      req<Contact>('POST', '/integrations/contacts/', data, { providerAuth: true }),
    update: (resourceName: string, data: ContactWriteInput) =>
      req<Contact>(
        'PUT',
        `/integrations/contacts/${resourceName.split('/').map(encodeURIComponent).join('/')}`,
        data, { providerAuth: true }),
    remove: (resourceName: string) =>
      req<{ status: string; resource_name: string }>(
        'DELETE',
        `/integrations/contacts/${resourceName.split('/').map(encodeURIComponent).join('/')}`, undefined, { providerAuth: true }),
    groups: (params?: { pageSize?: number; pageToken?: string }) => {
      const qs = new URLSearchParams();
      if (params?.pageSize) qs.set('page_size', String(params.pageSize));
      if (params?.pageToken) qs.set('page_token', params.pageToken);
      const suffix = qs.toString() ? `?${qs.toString()}` : '';
      return req<ContactGroupList>('GET', `/integrations/contacts/groups${suffix}`, undefined, { providerAuth: true });
    },
  },

  // ── Daily Startup ritual ("Arranque") — #1809/#1812 ──────────────────────
  // Backend: api/routers/ritual.py (#1808) — NOT on development yet. Reads are
  // silent: while the backend is absent every call 404s and the takeover
  // simply never engages. Reconciliation = this block only.
  ritual: {
    /** Lazily creates/returns today's session — drives the app-wide lock. */
    today: () => req<RitualToday>('GET', '/ritual/today', undefined, { silent: true }),
    /** Persist the resume pointer so a reload or a second device resumes in
     * place — a bare step id, or the `"<route>:<step>"` encoded pointer the
     * route-driven wizard writes since #2511 (stored verbatim server-side) —
     * plus an optional `data` bag for step payloads (e.g. the check-in
     * step's `{ energy }`). Idempotent; a completed Startup is terminal. */
    startupStep: (step: RitualStepId | string, data?: Record<string, unknown>) =>
      req<RitualSession>('POST', '/ritual/startup/step', { step, ...(data ? { data } : {}) }),
    /** Server-validated, idempotent completion of the Startup. `committed`
     * mode (default) requires a primary goal; `open` mode (#2510) completes
     * without one so the plan can be committed later the same ritual day. */
    startupComplete: (plan: {
      plan_mode?: RitualPlanMode;
      primary_goal_id?: number | null;
      secondary_goal_ids?: number[];
      light_task_ids?: number[];
    }) => req<RitualSession>('POST', '/ritual/startup/complete', { plan }),
    /** Commit a plan on today's open-mode session (#2510): open → committed.
     * Idempotent — a committed day ignores further calls. */
    commitPlan: (plan: {
      primary_goal_id: number;
      secondary_goal_ids?: number[];
      light_task_ids?: number[];
    }) => req<RitualSession>('POST', '/ritual/startup/plan', { plan }),
    /** "Skip today" — unlocks the app; a "Do Startup" entry stays available
     * until completed or the ritual day rolls over. */
    startupSkip: () => req<RitualSession>('POST', '/ritual/startup/skip'),
    /** Close a ritual day. `day` defaults to the current ritual day (manual
     * close); passing a past day's date resolves that still-open session with
     * close_mode=auto — the Startup step-0 path. Carry-over is the default. */
    close: (
      input?: {
        day?: string;
        retro_line?: string;
        carry_over_goal_ids?: number[];
        dropped_goal_ids?: number[];
      },
      opts?: RequestOptions
    ) => req<RitualCloseResponse>('POST', '/ritual/close', input ?? {}, opts),
    /** Ranked candidates for the Choose step (#1810). May 404 until that
     * backend lands — callers fall back to top active goals by priority. */
    shortlist: () =>
      req<RitualShortlist>('GET', '/ritual/shortlist', undefined, { silent: true }),
    /** Unified triage list (#1811). Lives outside the ritual namespace so
     * the same inbox stays usable outside the ritual flow. */
    inbox: () =>
      req<RitualInboxItem[]>('GET', '/inbox', undefined, { silent: true }),
  },

  // ── Focus Mode v2 (#1912) — session sync + stats + web-filter rules.
  // Session lifecycle calls are silent: an offline backend must never spam
  // error toasts inside the immersive overlay — the store logs instead.
  focus: {
    startSession: (data: {
      client_session_id: string;
      note_id?: number | string | null;
      /** Learning Paths study link (#2719): server-verified at start. */
      concept_id?: number | null;
      planned_minutes: number;
    }) => req<FocusSessionDto>('POST', '/focus/sessions', data, { silent: true }),
    sendEvent: (
      sessionId: number | string,
      data: { type: FocusEventType; occurred_at?: string; metadata?: Record<string, unknown> }
    ) =>
      req<FocusEventAck>(
        'POST',
        `/focus/sessions/${encodeURIComponent(String(sessionId))}/events`,
        data,
        { silent: true }
      ),
    finishSession: (
      sessionId: number | string,
      data: { status: FocusSessionStatus; elapsed_seconds: number; pomodoros_done?: number }
    ) =>
      req<FocusSessionDto>(
        'POST',
        `/focus/sessions/${encodeURIComponent(String(sessionId))}/finish`,
        data,
        { silent: true }
      ),
    sessions: (limit = 50, offset = 0) =>
      req<FocusSessionDto[] | { sessions?: FocusSessionDto[] }>(
        'GET',
        `/focus/sessions?limit=${limit}&offset=${offset}`,
        undefined,
        { silent: true }
      ),
    stats: () => req<FocusStatsDto>('GET', '/focus/stats', undefined, { silent: true }),
    // Web-filter rules — normalized client-side by utils/focus.ts.
    getRules: () => req<FocusRuleSetDto>('GET', '/focus/rules', undefined, { silent: true }),
    putRules: (data: {
      mode: string;
      rules: FocusRuleDto[];
      enabled: boolean;
      name: string;
      preset?: string | null;
    }) => req<FocusRuleSetDto>('PUT', '/focus/rules', data),
    rulePresets: () => req<FocusRulePresetDto[]>('GET', '/focus/rules/presets', undefined, { silent: true }),
    exportRules: () => req<FocusRulesExportDto>('GET', '/focus/rules/export', undefined, { silent: true }),
    importRules: (payload: unknown) => req<FocusRuleSetDto>('POST', '/focus/rules/import', payload),
  },
  vault: {
    // Note templates (#2530): confined listing of the configured templates
    // folder's .md files.
    templates: (opts?: RequestOptions) =>
      req<VaultTemplatesResponse>('GET', '/vault/templates', undefined, opts),
    /** Raw vault-file read through the auth-gated `/vault/files` mount (#2719).
     * The study panel uses it for the managed concept note, which is
     * `joidy_generated` on disk and therefore never becomes a notes row.
     * `path` is the vault-relative path (`note_path` on the learn detail). */
    readFile: (path: string, opts?: RequestOptions) =>
      reqText(`/vault/files/${path.split('/').map(encodeURIComponent).join('/')}`, opts),
  },
  vaultGit: {
    getConditions: (vaultId = 'default') =>
      req<GitSyncConditions>(
        'GET',
        `/vault/git/conditions?vault_id=${encodeURIComponent(vaultId)}`,
        undefined,
        { silent: true }
      ),
    updateConditions: (data: GitSyncConditionsPatch, vaultId = 'default') =>
      req<GitSyncConditions>(
        'PUT',
        `/vault/git/conditions?vault_id=${encodeURIComponent(vaultId)}`,
        data
      ),
    resetConditions: (vaultId = 'default') =>
      req<GitSyncConditions>(
        'POST',
        `/vault/git/conditions/reset?vault_id=${encodeURIComponent(vaultId)}`,
        {}
      ),
    getStatus: (vaultId = 'default') =>
      req<VaultGitStatusResponse>(
        'GET',
        `/vault/git/status?vault_id=${encodeURIComponent(vaultId)}`,
        undefined,
        { silent: true }
      ),
    getGitignore: () =>
      req<VaultGitignoreResponse>('GET', '/vault/git/gitignore', undefined, { silent: true }),
    updateGitignore: (data: { content: string }) =>
      req<VaultGitignoreResponse>('PUT', '/vault/git/gitignore', data),
  },

  // Notion "Markdown & CSV" export import (#2493 core / #2527 UI): the path
  // variant imports an export already staged inside the vault mount; the
  // upload variant streams a .zip that the API unzips in a hidden staging
  // dir. Both return the same report shape.
  vaultImport: {
    notion: (
      payload: { export_path: string; target_folder?: string | null; dry_run?: boolean },
      opts?: RequestOptions
    ) => req<NotionImportReport>('POST', '/vault/import/notion', payload, opts),
    notionUpload: async (
      file: File,
      opts?: { targetFolder?: string; dryRun?: boolean }
    ): Promise<NotionImportReport> => {
      const form = new FormData();
      form.append('file', file);
      if (opts?.targetFolder) form.append('target_folder', opts.targetFolder);
      form.append('dry_run', opts?.dryRun ? 'true' : 'false');
      const token = getToken();
      const headers: Record<string, string> = {};
      if (token) headers['Authorization'] = `Bearer ${token}`;
      const res = await fetch(`${BASE}/vault/import/notion/upload`, {
        method: 'POST',
        headers,
        body: form
      });
      if (!res.ok) {
        const raw = await res.text().catch(() => res.statusText);
        let msg = raw || res.statusText;
        try {
          const parsed = JSON.parse(raw);
          msg = typeof parsed.detail === 'string' ? parsed.detail : raw;
        } catch {
          /* not JSON */
        }
        throw new Error(msg);
      }
      return (await res.json()) as NotionImportReport;
    }
  },
};

export interface NotionImportReport {
  created: string[];
  updated: string[];
  skipped: string[];
  failed: string[];
  warnings: string[];
  target_folder: string;
  dry_run: boolean;
  export_path?: string;
  filename?: string;
}

export interface AutoCommitConditions {
  enabled: boolean;
  intervalMin: number | null;
  onChanges: number | null;
  onSave: boolean;
  onIdleSec: number | null;
}

export interface AutoPushConditions {
  enabled: boolean;
  intervalMin: number | null;
  onCommit: boolean;
  onCommits: number | null;
}

export interface AutoPullConditions {
  enabled: boolean;
  intervalMin: number | null;
  onStartup: boolean;
  beforePush: boolean;
}

export interface GitSyncConditions {
  autoCommit: AutoCommitConditions;
  autoPush: AutoPushConditions;
  autoPull: AutoPullConditions;
  commitMessage: string;
  ignoreObsidianGitConfig: boolean;
}

export interface GitSyncConditionsPatch {
  autoCommit?: Partial<AutoCommitConditions>;
  autoPush?: Partial<AutoPushConditions>;
  autoPull?: Partial<AutoPullConditions>;
  commitMessage?: string;
  ignoreObsidianGitConfig?: boolean;
}

export interface VaultGitignoreResponse {
  content: string;
  exists: boolean;
}

export interface VaultTemplate {
  name: string;
  content: string;
}

export interface VaultTemplatesResponse {
  folder: string;
  templates: VaultTemplate[];
}

export interface VaultGitSchedule {
  next_commit_in_sec: number | null;
  next_push_in_sec: number | null;
  pending_changes: number;
  pending_commits: number;
}

export interface VaultGitStatusResponse {
  ok: boolean;
  linked: boolean;
  repo_url: string | null;
  detail: string;
  lastSync: {
    branch: string | null;
    ahead: number;
    behind: number;
    dirty: boolean;
    conflict_state: string | null;
    last_commit_at: string | null;
    last_push_at: string | null;
    last_pull_at: string | null;
  };
  worker?: {
    enabled?: boolean;
    obsidian_git_detected?: boolean;
    schedule?: VaultGitSchedule;
  };
}
