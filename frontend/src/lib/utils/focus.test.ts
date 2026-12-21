import { describe, it, expect } from 'vitest';
import {
  normalizeDomain,
  normalizeRule,
  normalizeRuleList,
  normalizeFocusRules,
  normalizeRulePresets,
  normalizeFocusStats,
  normalizeFocusHistory,
  validateRulePattern,
  buildRulesExport,
  parseRulesImport,
  rulesetToWire,
  isFocusRouteAllowed,
  FOCUS_RULE_PRESETS,
  DEFAULT_FOCUS_RULESET,
  DEFAULT_FOCUS_ALLOWED_ROUTES,
  type FocusRuleSet,
} from './focus';

const makeRuleset = (overrides: Partial<FocusRuleSet> = {}): FocusRuleSet => ({
  mode: 'blocklist',
  enabled: true,
  name: 'Default',
  rules: [],
  preset: null,
  ...overrides,
});

describe('normalizeDomain', () => {
  it('lowercases and strips scheme, path, query and wildcards', () => {
    expect(normalizeDomain('HTTPS://YouTube.com/watch?v=x')).toBe('youtube.com');
    expect(normalizeDomain('*.reddit.com/r/all')).toBe('reddit.com');
    expect(normalizeDomain('  Example.COM  ')).toBe('example.com');
  });

  it('keeps subdomains and ports', () => {
    expect(normalizeDomain('docs.example.com')).toBe('docs.example.com');
    expect(normalizeDomain('localhost:3000')).toBe('localhost:3000');
  });

  it('rejects empty and malformed inputs', () => {
    expect(normalizeDomain('')).toBeNull();
    expect(normalizeDomain('   ')).toBeNull();
    expect(normalizeDomain(42)).toBeNull();
    expect(normalizeDomain(null)).toBeNull();
  });
});

describe('validateRulePattern', () => {
  it('mirrors the backend domain fullmatch (dot + TLD required)', () => {
    expect(validateRulePattern('example.com', 'domain')).toBeNull();
    const multiLevelDomain = ['docs', 'example', 'co', 'uk'].join('.');
    expect(validateRulePattern(multiLevelDomain, 'domain')).toBeNull();
    expect(validateRulePattern('localhost', 'domain')).toBe('invalidDomain');
    expect(validateRulePattern('localhost:3000', 'domain')).toBe('invalidDomain');
    expect(validateRulePattern('bad_domain!.com', 'domain')).toBe('invalidDomain');
  });

  it('requires http(s):// for url_prefix rules', () => {
    expect(validateRulePattern('https://example.com/app', 'url_prefix')).toBeNull();
    expect(validateRulePattern('example.com/app', 'url_prefix')).toBe('invalidUrlPrefix');
  });

  it('rejects unparseable and unsafe regexes', () => {
    expect(validateRulePattern('.*\\.example\\.com', 'regex')).toBeNull();
    expect(validateRulePattern('([', 'regex')).toBe('invalidRegex');
    expect(validateRulePattern('(x+)+', 'regex')).toBe('unsafeRegex');
    expect(validateRulePattern('(.*)*', 'regex')).toBe('unsafeRegex');
  });

  it('rejects empty/overlong/unknown-type input', () => {
    expect(validateRulePattern('  ', 'domain')).toBe('empty');
    expect(validateRulePattern('a'.repeat(201) + '.com', 'domain')).toBe('tooLong');
    expect(validateRulePattern('a.com', 'nope')).toBe('invalidType');
  });
});

describe('normalizeRule / normalizeRuleList', () => {
  it('accepts {pattern,type} objects and bare strings', () => {
    expect(normalizeRule({ pattern: 'a.com', type: 'domain' })).toEqual({
      pattern: 'a.com',
      type: 'domain',
    });
    expect(normalizeRule('b.com')).toEqual({ pattern: 'b.com', type: 'domain' });
    expect(normalizeRule({ pattern: 'https://x.com/a', type: 'url_prefix' })).toEqual({
      pattern: 'https://x.com/a',
      type: 'url_prefix',
    });
  });

  it('drops rules the backend would reject', () => {
    expect(normalizeRule({ pattern: 'not a domain!', type: 'domain' })).toBeNull();
    expect(normalizeRule({ pattern: '(x+)+', type: 'regex' })).toBeNull();
    expect(normalizeRule({ pattern: '', type: 'domain' })).toBeNull();
    expect(normalizeRule(42)).toBeNull();
  });

  it('dedupes case-insensitively on (type, pattern)', () => {
    const rules = normalizeRuleList([
      { pattern: 'a.com', type: 'domain' },
      { pattern: 'A.COM', type: 'domain' },
      { pattern: 'a.com', type: 'url_prefix' }, // different type → kept
      'a.com',
    ]);
    // url_prefix 'a.com' fails validation (no scheme) → dropped too
    expect(rules).toEqual([{ pattern: 'a.com', type: 'domain' }]);
  });
});

describe('normalizeFocusRules', () => {
  it('passes through the real backend ruleset payload', () => {
    const rs = normalizeFocusRules({
      mode: 'allowlist',
      enabled: false,
      name: 'Work',
      preset: 'deep-work',
      rules: [
        { pattern: 'github.com', type: 'domain' },
        { pattern: 'https://docs.example.com/', type: 'url_prefix' },
      ],
    });
    expect(rs).toEqual({
      mode: 'allowlist',
      enabled: false,
      name: 'Work',
      preset: 'deep-work',
      rules: [
        { pattern: 'github.com', type: 'domain' },
        { pattern: 'https://docs.example.com/', type: 'url_prefix' },
      ],
    });
  });

  it('falls back to the open-work default on malformed payloads', () => {
    expect(normalizeFocusRules(null)).toEqual(DEFAULT_FOCUS_RULESET);
    expect(normalizeFocusRules('junk')).toEqual(DEFAULT_FOCUS_RULESET);
    expect(normalizeFocusRules({ mode: 'weird' }).mode).toBe('blocklist');
  });
});

describe('rulesetToWire', () => {
  it('emits the PUT /focus/rules body shape', () => {
    const rs = makeRuleset({
      mode: 'allowlist',
      enabled: false,
      name: 'W',
      preset: 'deep-work',
      rules: [{ pattern: 'a.com', type: 'domain' }],
    });
    expect(rulesetToWire(rs)).toEqual({
      mode: 'allowlist',
      enabled: false,
      name: 'W',
      preset: 'deep-work',
      rules: [{ pattern: 'a.com', type: 'domain' }],
    });
  });
});

describe('normalizeRulePresets', () => {
  it('returns the built-ins on malformed payloads', () => {
    expect(normalizeRulePresets(null)).toEqual(FOCUS_RULE_PRESETS);
    expect(normalizeRulePresets({ presets: 'nope' })).toEqual(FOCUS_RULE_PRESETS);
    expect(normalizeRulePresets([])).toEqual(FOCUS_RULE_PRESETS);
  });

  it('normalizes the real server preset payload', () => {
    const out = normalizeRulePresets([
      {
        preset: 'deep-work',
        name: 'Deep Work',
        mode: 'allowlist',
        rules: [],
      },
      { preset: 'study', name: 'Study', mode: 'blocklist', rules: [{ pattern: 'x.com', type: 'domain' }] },
    ]);
    expect(out).toHaveLength(2);
    expect(out[0].id).toBe('deep-work');
    expect(out[0].labelKey).toBe('focusPage.presets.deep_work');
    expect(out[0].ruleset.mode).toBe('allowlist');
    expect(out[0].ruleset.preset).toBe('deep-work');
    expect(out[1].ruleset.rules).toEqual([{ pattern: 'x.com', type: 'domain' }]);
  });

  it('mirrors the backend preset contents in the built-in fallbacks', () => {
    const deep = FOCUS_RULE_PRESETS.find((p) => p.id === 'deep-work')!;
    expect(deep.ruleset.mode).toBe('allowlist');
    expect(deep.ruleset.rules).toEqual([]);
    const study = FOCUS_RULE_PRESETS.find((p) => p.id === 'study')!;
    expect(study.ruleset.mode).toBe('blocklist');
    expect(study.ruleset.rules).toHaveLength(13);
    const open = FOCUS_RULE_PRESETS.find((p) => p.id === 'open-work')!;
    expect(open.ruleset).toMatchObject({ mode: 'blocklist', rules: [] });
  });
});

describe('buildRulesExport / parseRulesImport', () => {
  const rs = makeRuleset({
    name: 'Export me',
    rules: [
      { pattern: 'z.com', type: 'domain' },
      { pattern: 'a.com', type: 'domain' },
      { pattern: 'https://x.com/', type: 'url_prefix' },
    ],
  });

  it('exports the backend envelope deterministically (sorted rules)', () => {
    const json = buildRulesExport(rs);
    expect(json).toBe(buildRulesExport(rs));
    const parsed = JSON.parse(json);
    expect(parsed.version).toBe(1);
    expect(parsed.name).toBe('Export me');
    expect(parsed.mode).toBe('blocklist');
    expect(parsed.enabled).toBe(true);
    // sorted by (type, pattern): domain a.com, domain z.com, url_prefix https://x.com/
    expect(parsed.rules).toEqual([
      { pattern: 'a.com', type: 'domain' },
      { pattern: 'z.com', type: 'domain' },
      { pattern: 'https://x.com/', type: 'url_prefix' },
    ]);
  });

  it('round-trips through import', () => {
    const imported = parseRulesImport(buildRulesExport(rs));
    expect(imported).not.toBeNull();
    expect(imported!.mode).toBe('blocklist');
    expect(imported!.rules).toHaveLength(3);
    expect(imported!.enabled).toBe(true);
  });

  it('rejects malformed input without throwing', () => {
    expect(parseRulesImport('not json')).toBeNull();
    expect(parseRulesImport('{"foo": 1}')).toBeNull();
    expect(parseRulesImport('[]')).toBeNull();
    expect(parseRulesImport('{"version":2,"mode":"blocklist","rules":[]}')).toBeNull();
    expect(parseRulesImport('{"mode":"blocklist"}')).toBeNull(); // rules required
  });
});

describe('isFocusRouteAllowed', () => {
  it('allows allowlisted routes and the session start path', () => {
    expect(isFocusRouteAllowed('/notes', DEFAULT_FOCUS_ALLOWED_ROUTES, '/goals')).toBe(true);
    expect(isFocusRouteAllowed('/goals', DEFAULT_FOCUS_ALLOWED_ROUTES, '/goals')).toBe(true);
    expect(isFocusRouteAllowed('/graph', DEFAULT_FOCUS_ALLOWED_ROUTES, '/goals')).toBe(false);
  });

  it('ignores query strings and trailing slashes', () => {
    expect(isFocusRouteAllowed('/notes?id=3', DEFAULT_FOCUS_ALLOWED_ROUTES, null)).toBe(true);
    expect(isFocusRouteAllowed('/notes/', DEFAULT_FOCUS_ALLOWED_ROUTES, null)).toBe(true);
  });

  it('allows everything when pathname is empty', () => {
    expect(isFocusRouteAllowed('', DEFAULT_FOCUS_ALLOWED_ROUTES, null)).toBe(true);
  });
});

describe('normalizeFocusStats / normalizeFocusHistory', () => {
  it('maps the real backend stats keys', () => {
    const s = normalizeFocusStats({
      total_sessions: 5,
      completed_sessions: 3,
      abandoned_sessions: 1,
      clean_sessions: 2,
      total_minutes: 120.5,
      total_distractions: 7,
      completion_rate: 0.75,
      current_streak: 4,
      longest_streak: 9,
      by_day: [{ day: '2026-01-01', sessions: 1, minutes: 25, distractions: 0 }],
      by_hour: [{ hour: 10, sessions: 1, minutes: 25 }],
    });
    expect(s.totalSessions).toBe(5);
    expect(s.totalMinutes).toBe(120.5);
    expect(s.cleanSessions).toBe(2);
    expect(s.completionRate).toBe(0.75);
    expect(s.currentStreak).toBe(4);
    expect(s.longestStreak).toBe(9);
  });

  it('coerces missing stat fields to zero', () => {
    const s = normalizeFocusStats({ total_sessions: 3 });
    expect(s.totalSessions).toBe(3);
    expect(s.cleanSessions).toBe(0);
    expect(normalizeFocusStats(null).totalSessions).toBe(0);
  });

  it('normalizes sessions with ended_at', () => {
    const row = {
      id: 7,
      status: 'completed',
      planned_minutes: 25,
      elapsed_seconds: 1500,
      distraction_count: 2,
      pomodoros_done: 1,
      started_at: '2026-01-01T10:00:00Z',
      ended_at: '2026-01-01T10:25:00Z',
    };
    const bare = normalizeFocusHistory([row]);
    expect(bare).toHaveLength(1);
    expect(bare[0].id).toBe('7');
    expect(bare[0].distractionCount).toBe(2);
    expect(bare[0].endedAt).toBe('2026-01-01T10:25:00Z');
    const wrapped = normalizeFocusHistory({ sessions: [row] });
    expect(wrapped[0].pomodorosDone).toBe(1);
    expect(normalizeFocusHistory({ nope: 1 })).toEqual([]);
  });
});
