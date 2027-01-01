// Pure helpers for Focus Mode v2 (#1912): web-filter ruleset normalization,
// presets, deterministic export/import, the in-app route allowlist, and
// defensive normalization of the /focus/* payloads. These mirror the backend
// contract in api/services/focus_service.py — the ruleset is *data* for the
// future desktop-shell enforcement layer, the API never filters traffic.
// No $t() here — locale-dependent labels stay in the .svelte files.

import type {
  FocusRuleDto,
  FocusRulePresetDto,
  FocusRuleType,
  FocusSessionDto,
  FocusStatsDto,
} from '$lib/api';

// ── Web-filter ruleset ───────────────────────────────────────────────────

export type FocusFilterMode = 'allowlist' | 'blocklist';

export type FocusRule = FocusRuleDto;

export interface FocusRuleSet {
  mode: FocusFilterMode;
  enabled: boolean;
  name: string;
  rules: FocusRule[];
  /** Preset the ruleset derived from ("deep-work"|"study"|"open-work"), or
   * null once customised — mirrors the backend column. */
  preset: string | null;
}

export const DEFAULT_FOCUS_RULESET: FocusRuleSet = {
  mode: 'blocklist',
  enabled: true,
  name: 'Default',
  rules: [],
  preset: 'open-work',
};

const RULE_TYPES: readonly string[] = ['domain', 'url_prefix', 'regex'];
const MAX_RULES = 100;
const MAX_RULE_PATTERN_LEN = 200;
const MAX_RULESET_NAME_LEN = 64;

// Same nested-quantifier heuristic as the backend's _UNSAFE_REGEX_SHAPE.
const UNSAFE_REGEX_SHAPE =
  /\([^()]*[+*][^()]*\)\s*[+*{]|\([^()]*\{[^()]*\}[^()]*\)\s*[+*{]/;

// Same domain fullmatch as the backend's _validate_pattern.
const DOMAIN_RE = /^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$/;

/** Lowercase, strip scheme/path/wildcards for domain-pattern entry. */
export function normalizeDomain(input: unknown): string | null {
  if (typeof input !== 'string') return null;
  let s = input.trim().toLowerCase();
  if (!s) return null;
  s = s.replace(/^[a-z][a-z0-9+.-]*:\/\//, ''); // scheme
  s = s.split(/[/?#]/)[0]; // path/query/fragment
  s = s.replace(/^\*\./, ''); // wildcard prefix
  s = s.replace(/^\.+|\.+$/g, ''); // stray dots
  return s || null;
}

/** Validate a rule pattern the same way the backend does. Returns an error
 * key ('empty'|'tooLong'|'invalidDomain'|'invalidUrlPrefix'|'invalidRegex'|
 * 'unsafeRegex') or null when valid. Deterministic — same input, same verdict. */
export function validateRulePattern(pattern: unknown, type: unknown): string | null {
  if (typeof pattern !== 'string' || !pattern.trim()) return 'empty';
  const p = pattern.trim();
  if (p.length > MAX_RULE_PATTERN_LEN) return 'tooLong';
  switch (type) {
    case 'domain':
      return DOMAIN_RE.test(p) ? null : 'invalidDomain';
    case 'url_prefix':
      return p.startsWith('http://') || p.startsWith('https://') ? null : 'invalidUrlPrefix';
    case 'regex':
      if (UNSAFE_REGEX_SHAPE.test(p)) return 'unsafeRegex';
      try {
        new RegExp(p);
        return null;
      } catch {
        return 'invalidRegex';
      }
    default:
      return 'invalidType';
  }
}

/** Coerce one rule entry ({pattern,type} or a bare string → domain). */
export function normalizeRule(raw: unknown): FocusRule | null {
  if (typeof raw === 'string') {
    const pattern = raw.trim();
    if (!pattern || validateRulePattern(pattern, 'domain')) return null;
    return { pattern, type: 'domain' };
  }
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Record<string, unknown>;
  const pattern = typeof r.pattern === 'string' ? r.pattern.trim() : '';
  const type = typeof r.type === 'string' && RULE_TYPES.includes(r.type)
    ? (r.type as FocusRuleType)
    : 'domain';
  if (validateRulePattern(pattern, type)) return null;
  return { pattern, type };
}

/** Deduped, bounded rule list — (type, pattern.toLowerCase()) is the identity
 * key, matching the backend's canonical duplicate check. */
export function normalizeRuleList(list: unknown): FocusRule[] {
  if (!Array.isArray(list)) return [];
  const seen = new Set<string>();
  const out: FocusRule[] = [];
  for (const item of list) {
    const rule = normalizeRule(item);
    if (!rule) continue;
    const key = `${rule.type}:${rule.pattern.toLowerCase()}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(rule);
    if (out.length >= MAX_RULES) break;
  }
  return out;
}

/**
 * Coerce whatever GET /focus/rules (or the export/import document) returns
 * into the canonical client ruleset. The backend emits {mode, enabled, name,
 * rules[], preset}; unknown/missing fields fall back to safe defaults.
 */
export function normalizeFocusRules(raw: unknown): FocusRuleSet {
  if (!raw || typeof raw !== 'object') return { ...DEFAULT_FOCUS_RULESET };
  const obj = raw as Record<string, unknown>;
  const mode: FocusFilterMode = obj.mode === 'allowlist' ? 'allowlist' : 'blocklist';
  return {
    mode,
    enabled: typeof obj.enabled === 'boolean' ? obj.enabled : true,
    name:
      typeof obj.name === 'string' && obj.name.trim()
        ? obj.name.trim().slice(0, MAX_RULESET_NAME_LEN)
        : 'Default',
    rules: normalizeRuleList(obj.rules),
    preset: typeof obj.preset === 'string' && obj.preset ? obj.preset : null,
  };
}

/** Body for PUT /focus/rules. */
export function rulesetToWire(rs: FocusRuleSet): {
  mode: string;
  rules: FocusRule[];
  enabled: boolean;
  name: string;
  preset: string | null;
} {
  return {
    mode: rs.mode,
    rules: rs.rules.map((r) => ({ pattern: r.pattern, type: r.type })),
    enabled: rs.enabled,
    name: rs.name,
    preset: rs.preset,
  };
}

// ── Presets ──────────────────────────────────────────────────────────────

export interface FocusRulePreset {
  id: string;
  /** Server-provided display name (or the preset id when absent). */
  name: string;
  /** i18n key under `focusPage.presets.*` when a translation exists. */
  labelKey: string;
  ruleset: FocusRuleSet;
}

const STUDY_DOMAINS = [
  'x.com',
  'twitter.com',
  'facebook.com',
  'instagram.com',
  'tiktok.com',
  'reddit.com',
  'youtube.com',
  'twitch.tv',
  'discord.com',
  'netflix.com',
  'steampowered.com',
  'store.steampowered.com',
  'epicgames.com',
];

/**
 * Deterministic built-in presets — identical to the backend's _RULE_PRESETS
 * and the fallback when GET /focus/rules/presets is unreachable.
 */
export const FOCUS_RULE_PRESETS: FocusRulePreset[] = [
  {
    id: 'deep-work',
    name: 'Deep Work',
    labelKey: 'focusPage.presets.deep_work',
    // Strict allowlist: nothing but the linked note is allowed.
    ruleset: { mode: 'allowlist', enabled: true, name: 'Deep Work', rules: [], preset: 'deep-work' },
  },
  {
    id: 'study',
    name: 'Study',
    labelKey: 'focusPage.presets.study',
    ruleset: {
      mode: 'blocklist',
      enabled: true,
      name: 'Study',
      rules: STUDY_DOMAINS.map((pattern) => ({ pattern, type: 'domain' as const })),
      preset: 'study',
    },
  },
  {
    id: 'open-work',
    name: 'Open Work',
    labelKey: 'focusPage.presets.open_work',
    ruleset: { mode: 'blocklist', enabled: true, name: 'Open Work', rules: [], preset: 'open-work' },
  },
];

/** i18n key for a preset id — hyphens can't appear in json key lookups here,
 * so `deep-work` → `focusPage.presets.deep_work`. */
function presetLabelKey(id: string): string {
  return `focusPage.presets.${id.replace(/-/g, '_')}`;
}

/**
 * Normalize the GET /focus/rules/presets payload. The endpoint emits
 * [{preset, name, mode, rules[]}] — fall back to the built-ins when the
 * payload is missing or yields nothing usable.
 */
export function normalizeRulePresets(
  raw: FocusRulePresetDto[] | unknown
): FocusRulePreset[] {
  if (!Array.isArray(raw)) return FOCUS_RULE_PRESETS;
  const out: FocusRulePreset[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const p = item as Record<string, unknown>;
    const id = typeof p.preset === 'string' ? p.preset : typeof p.id === 'string' ? p.id : null;
    if (!id) continue;
    const rs = normalizeFocusRules(p);
    out.push({
      id,
      name: typeof p.name === 'string' && p.name ? p.name : id,
      labelKey: presetLabelKey(id),
      ruleset: { ...rs, name: typeof p.name === 'string' && p.name ? p.name : rs.name, preset: id },
    });
  }
  return out.length > 0 ? out : FOCUS_RULE_PRESETS;
}

// ── Export / import ──────────────────────────────────────────────────────

export const FOCUS_RULES_EXPORT_VERSION = 1;

/**
 * Deterministic export document — mirrors the backend's export_ruleset():
 * {version, name, mode, enabled, rules[]} with rules sorted by (type,pattern)
 * so identical rulesets produce byte-identical files.
 */
export function buildRulesExport(rs: FocusRuleSet): string {
  const payload = {
    version: FOCUS_RULES_EXPORT_VERSION,
    name: rs.name,
    mode: rs.mode,
    enabled: rs.enabled,
    rules: [...rs.rules]
      .sort((a, b) => a.type.localeCompare(b.type) || a.pattern.localeCompare(b.pattern))
      .map((r) => ({ pattern: r.pattern, type: r.type })),
  };
  return JSON.stringify(payload, null, 2);
}

/**
 * Parse an import payload (raw JSON text or an already-parsed object).
 * Mirrors the backend's import_ruleset() requirements: a JSON object with a
 * `mode` string and a `rules` list, version ≤ current. Returns null on
 * malformed input — never throws.
 */
export function parseRulesImport(input: string | unknown): FocusRuleSet | null {
  let raw: unknown = input;
  if (typeof input === 'string') {
    try {
      raw = JSON.parse(input);
    } catch {
      return null;
    }
  }
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const obj = raw as Record<string, unknown>;
  const version = obj.version ?? 1;
  if (version !== FOCUS_RULES_EXPORT_VERSION) return null;
  if (typeof obj.mode !== 'string') return null;
  if (!Array.isArray(obj.rules)) return null;
  return normalizeFocusRules(obj);
}

// ── Route allowlist (in-app distraction blocking) ────────────────────────

/**
 * Routes reachable during an active session without triggering the abandon
 * flow. The path where the session started is always implicitly allowed.
 */
// '/paths' covers the Learning Paths index — the study page itself is always
// allowed implicitly (sessionStartPath), the index is the only other
// study-adjacent route (#2719).
export const DEFAULT_FOCUS_ALLOWED_ROUTES = ['/', '/notes', '/timers', '/focus', '/paths'];

export function isFocusRouteAllowed(
  pathname: string,
  allowedRoutes: readonly string[],
  sessionStartPath?: string | null
): boolean {
  if (!pathname) return true;
  const path = pathname.split(/[?#]/)[0].replace(/\/+$/, '') || '/';
  const allowed = new Set(allowedRoutes);
  if (sessionStartPath) allowed.add(sessionStartPath);
  for (const route of allowed) {
    const r = route.split(/[?#]/)[0].replace(/\/+$/, '') || '/';
    if (r === path) return true;
  }
  return false;
}

// ── Stats / history normalization ────────────────────────────────────────

export interface FocusStats {
  totalSessions: number;
  activeSessions: number;
  completedSessions: number;
  abandonedSessions: number;
  cleanSessions: number;
  totalMinutes: number;
  totalDistractions: number;
  completionRate: number;
  currentStreak: number;
  longestStreak: number;
}

function num(v: unknown): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : 0;
}

export function normalizeFocusStats(raw: FocusStatsDto | null | undefined): FocusStats {
  const r = raw ?? {};
  return {
    totalSessions: num(r.total_sessions),
    activeSessions: num(r.active_sessions),
    completedSessions: num(r.completed_sessions),
    abandonedSessions: num(r.abandoned_sessions),
    cleanSessions: num(r.clean_sessions),
    totalMinutes: num(r.total_minutes),
    totalDistractions: num(r.total_distractions),
    completionRate: num(r.completion_rate),
    currentStreak: num(r.current_streak),
    longestStreak: num(r.longest_streak),
  };
}

export interface FocusHistoryEntry {
  id: string;
  status: string;
  plannedMinutes: number;
  elapsedSeconds: number;
  distractionCount: number;
  pomodorosDone: number;
  xpAwarded: number;
  startedAt: string | null;
  endedAt: string | null;
  noteId: string | null;
}

export function normalizeFocusHistory(raw: unknown): FocusHistoryEntry[] {
  const list = Array.isArray(raw)
    ? raw
    : raw && typeof raw === 'object' && Array.isArray((raw as { sessions?: unknown }).sessions)
      ? (raw as { sessions: unknown[] }).sessions
      : [];
  const out: FocusHistoryEntry[] = [];
  for (const item of list) {
    if (!item || typeof item !== 'object') continue;
    const s = item as FocusSessionDto;
    out.push({
      id: String(s.id ?? s.client_session_id ?? ''),
      status: String(s.status ?? 'completed'),
      plannedMinutes: num(s.planned_minutes),
      elapsedSeconds: num(s.elapsed_seconds),
      distractionCount: num(s.distraction_count),
      pomodorosDone: num(s.pomodoros_done),
      xpAwarded: num(s.xp_awarded),
      startedAt: s.started_at ?? s.created_at ?? null,
      endedAt: s.ended_at ?? null,
      noteId: s.note_id != null ? String(s.note_id) : null,
    });
  }
  return out;
}
