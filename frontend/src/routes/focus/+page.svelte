<script lang="ts">
  import {
    Focus,
    History,
    Shield,
    Download,
    Upload,
    Plus,
    X,
    RefreshCw,
    Flame,
    Target,
    Timer,
    EyeOff,
    Sparkles,
    ListFilter,
    Save,
  } from '$lib/icons';
  import { api } from '$lib/api';
  import { locale } from '$lib/stores/locale';
  import { devMode } from '$lib/stores/settings';
  import { showNotification } from '$lib/stores/notifications';
  import { logger } from '$lib/utils/logger';
  import { rise, staggerStyle } from '$lib/utils/motion';
  import {
    normalizeFocusRules,
    normalizeFocusStats,
    normalizeFocusHistory,
    normalizeRulePresets,
    normalizeDomain,
    buildRulesExport,
    parseRulesImport,
    rulesetToWire,
    validateRulePattern,
    FOCUS_RULE_PRESETS,
    DEFAULT_FOCUS_RULESET,
    type FocusFilterMode,
    type FocusRuleSet,
    type FocusRulePreset,
    type FocusHistoryEntry,
    type FocusStats,
  } from '$lib/utils/focus';
  import type { FocusRuleType } from '$lib/api';
  import { t } from 'svelte-i18n';

  // ── Stats + history (#1912) ──────────────────────────────────────────────
  let stats = $state<FocusStats | null>(null);
  let history = $state<FocusHistoryEntry[]>([]);
  let loading = $state(true);
  let backendDown = $state(false);

  async function loadStats() {
    loading = true;
    backendDown = false;
    try {
      const [rawStats, rawHistory] = await Promise.all([
        api.focus.stats(),
        api.focus.sessions(50, 0),
      ]);
      stats = normalizeFocusStats(rawStats);
      history = normalizeFocusHistory(rawHistory);
    } catch (e) {
      logger.warn('[focus] stats load failed (backend not ready yet?):', e);
      backendDown = true;
      stats = null;
      history = [];
    } finally {
      loading = false;
    }
  }

  // ── Web-filter rules editor (#1912) ───────────────────────────────────────
  // Deterministic model: { mode: allowlist|blocklist, enabled, name,
  // rules: [{pattern, type}] } — mirrors api/routers/focus.py's RuleSetUpdate.
  // The ruleset is *data* for the future desktop shell; the API never filters.
  let ruleset = $state<FocusRuleSet>({ ...DEFAULT_FOCUS_RULESET });
  let rulesLoading = $state(true);
  let rulesSaving = $state(false);
  let presets = $state<FocusRulePreset[]>(FOCUS_RULE_PRESETS);
  let ruleInput = $state('');
  let ruleType = $state<FocusRuleType>('domain');
  let ruleError = $state<string | null>(null);
  let importText = $state('');
  let importOpen = $state(false);

  const RULE_TYPE_OPTIONS: readonly FocusRuleType[] = ['domain', 'url_prefix', 'regex'];

  async function loadRules() {
    rulesLoading = true;
    try {
      ruleset = normalizeFocusRules(await api.focus.getRules());
    } catch (e) {
      logger.warn('[focus] rules load failed:', e);
      ruleset = { ...DEFAULT_FOCUS_RULESET };
    } finally {
      rulesLoading = false;
    }
    try {
      presets = normalizeRulePresets(await api.focus.rulePresets());
    } catch {
      presets = FOCUS_RULE_PRESETS;
    }
  }

  function applyPreset(preset: FocusRulePreset) {
    ruleset = {
      ...preset.ruleset,
      rules: preset.ruleset.rules.map((r) => ({ ...r })),
    };
    ruleError = null;
  }

  function setMode(mode: FocusFilterMode) {
    ruleset = { ...ruleset, mode, preset: null };
  }

  function setEnabled(enabled: boolean) {
    ruleset = { ...ruleset, enabled };
  }

  function addRule() {
    const raw = ruleInput.trim();
    if (!raw) return;
    // Domain entry is forgiving — strip scheme/wildcard before validating.
    const pattern = ruleType === 'domain' ? (normalizeDomain(raw) ?? raw) : raw;
    const err = validateRulePattern(pattern, ruleType);
    if (err) {
      ruleError = $t(`focusPage.ruleErrors.${err}`);
      return;
    }
    const dup = ruleset.rules.some(
      (r) => r.type === ruleType && r.pattern.toLowerCase() === pattern.toLowerCase()
    );
    if (!dup) {
      ruleset = {
        ...ruleset,
        rules: [...ruleset.rules, { pattern, type: ruleType }],
        preset: null,
      };
    }
    ruleInput = '';
    ruleError = null;
  }

  function removeRule(index: number) {
    ruleset = { ...ruleset, rules: ruleset.rules.filter((_, i) => i !== index), preset: null };
  }

  async function saveRules() {
    if (rulesSaving) return;
    rulesSaving = true;
    try {
      ruleset = normalizeFocusRules(await api.focus.putRules(rulesetToWire(ruleset)));
      showNotification($t('focusPage.rulesSaved'), 'success');
    } catch (e) {
      logger.warn('[focus] rules save failed:', e);
      // req() already surfaced the error toast.
    } finally {
      rulesSaving = false;
    }
  }

  async function exportRules() {
    let json: string;
    try {
      const raw = await api.focus.exportRules();
      json = JSON.stringify(raw ?? JSON.parse(buildRulesExport(ruleset)), null, 2);
    } catch {
      json = buildRulesExport(ruleset);
    }
    downloadJson(json, 'joidy-focus-rules.json');
  }

  function downloadJson(json: string, filename: string) {
    try {
      const blob = new Blob([json], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      logger.warn('[focus] export download failed:', e);
    }
  }

  async function applyImport() {
    const parsed = parseRulesImport(importText);
    if (!parsed) {
      showNotification($t('focusPage.importError'), 'error');
      return;
    }
    // POST the raw payload verbatim to the dedicated import endpoint; the
    // editor adopts the canonical ruleset the backend stores.
    try {
      ruleset = normalizeFocusRules(await api.focus.importRules(JSON.parse(importText)));
    } catch (e) {
      logger.warn('[focus] rules import failed:', e);
      return; // req() already surfaced the error toast
    }
    importText = '';
    importOpen = false;
    showNotification($t('focusPage.importDone'), 'success');
  }

  function formatMinutes(mins: number): string {
    if (mins < 60) return `${mins}m`;
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    return m > 0 ? `${h}h ${m}m` : `${h}h`;
  }

  function formatElapsed(seconds: number): string {
    const mins = Math.round(seconds / 60);
    return formatMinutes(mins);
  }

  function formatWhen(iso: string | null): string {
    if (!iso) return '—';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '—';
    return d.toLocaleString($locale, {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  }

  const kpiDefs = $derived.by(() => {
    if (!stats) return [];
    return [
      { icon: Target, label: $t('focusPage.kpi.sessions'), value: String(stats.totalSessions) },
      { icon: Timer, label: $t('focusPage.kpi.focusTime'), value: formatMinutes(Math.round(stats.totalMinutes)) },
      { icon: Sparkles, label: $t('focusPage.kpi.clean'), value: String(stats.cleanSessions) },
      { icon: EyeOff, label: $t('focusPage.kpi.distractions'), value: String(stats.totalDistractions) },
      { icon: Flame, label: $t('focusPage.kpi.streak'), value: String(stats.currentStreak) },
    ];
  });

  $effect(() => {
    if (!$devMode) return;
    void loadStats();
    void loadRules();
  });
</script>

<svelte:head>
  <title>{$t('focusPage.pageTitle')}</title>
</svelte:head>

<div class="focus-page">
  {#if !$devMode}
    <div class="focus-empty card">
      <Focus size={28} color="var(--border)" />
      <p>{$t('focusPage.construction')}</p>
      <p class="caption">{$t('focusPage.constructionHint')}</p>
    </div>
  {:else}
  {#if loading}
    <div class="focus-loading caption">{$t('focusPage.loading')}</div>
  {:else if backendDown}
    <div class="focus-empty card">
      <Focus size={28} color="var(--border)" />
      <p>{$t('focusPage.backendDown')}</p>
      <button class="btn" onclick={loadStats}>
        <RefreshCw size={13} />
        {$t('common.retry')}
      </button>
    </div>
  {:else}
    <div class="kpi-grid">
      {#each kpiDefs as kpi, i (kpi.label)}
        {const Icon = $derived(kpi.icon)}
        <div class="kpi-card" style={staggerStyle(i)}>
          <div class="kpi-icon"><Icon size={14} /></div>
          <span class="kpi-value mono">{kpi.value}</span>
          <span class="kpi-label">{kpi.label}</span>
        </div>
      {/each}
    </div>
  {/if}

  <div class="page-grid">
    <!-- Session history -->
    <section class="panel f-panel" aria-label={$t('focusPage.historyTitle')}>
      <header class="panel-head">
        <History size={15} strokeWidth={1.8} />
        <h2>{$t('focusPage.historyTitle')}</h2>
        <button type="button" class="btn btn-ghost head-action" onclick={loadStats} aria-label={$t('common.retry')}>
          <RefreshCw size={13} />
        </button>
      </header>
      {#if history.length === 0}
        <div class="panel-empty caption">{$t('focusPage.historyEmpty')}</div>
      {:else}
        <div class="history-list" in:rise={{ duration: 240 }}>
          {#each history as s, i (s.id || i)}
            <div class="history-row" style={staggerStyle(i)}>
              <span class={['h-status', { abandoned: s.status === 'abandoned' }]}>
                {s.status === 'abandoned' ? $t('focusPage.statusAbandoned') : $t('focusPage.statusCompleted')}
              </span>
              <div class="h-main">
                <span class="h-when">{formatWhen(s.startedAt)}</span>
                <span class="h-detail mono">
                  {formatElapsed(s.elapsedSeconds)} / {s.plannedMinutes}m · {s.pomodorosDone} 🍅
                </span>
              </div>
              <div class="h-side mono">
                {#if s.distractionCount > 0}
                  <span class="h-distractions" title={$t('focusPage.kpi.distractions')}>
                    <EyeOff size={11} />{s.distractionCount}
                  </span>
                {/if}
                {#if s.xpAwarded > 0}
                  <span class="h-xp">+{s.xpAwarded} XP</span>
                {/if}
              </div>
            </div>
          {/each}
        </div>
      {/if}
    </section>

    <!-- Web-filter rules editor -->
    <section class="panel f-panel" aria-label={$t('focusPage.rulesTitle')}>
      <header class="panel-head">
        <Shield size={15} strokeWidth={1.8} />
        <h2>{$t('focusPage.rulesTitle')}</h2>
        <button
          type="button"
          class="btn btn-ghost head-action"
          onclick={() => (importOpen = !importOpen)}
          title={$t('focusPage.import')}
          aria-label={$t('focusPage.import')}
        >
          <Upload size={13} />
        </button>
        <button
          type="button"
          class="btn btn-ghost head-action-sm"
          onclick={exportRules}
          title={$t('focusPage.export')}
          aria-label={$t('focusPage.export')}
        >
          <Download size={13} />
        </button>
      </header>

      {#if rulesLoading}
        <div class="panel-empty caption">{$t('focusPage.loading')}</div>
      {:else}
        <!-- Presets -->
        <div class="preset-row" role="group" aria-label={$t('focusPage.presetsTitle')}>
          {#each presets as preset (preset.id)}
            {const plabel = $derived($t(preset.labelKey))}
            <button type="button" class="preset-btn" onclick={() => applyPreset(preset)}>
              {plabel === preset.labelKey ? preset.id : plabel}
            </button>
          {/each}
        </div>

        <!-- Mode selection + enabled toggle -->
        <div class="mode-row" role="radiogroup" aria-label={$t('focusPage.modeLabel')}>
          <ListFilter size={13} color="var(--text-muted)" />
          {#each ['blocklist', 'allowlist'] as mode (mode)}
            <button
              type="button"
              class={['mode-btn', { active: ruleset.mode === mode }]}
              role="radio"
              aria-checked={ruleset.mode === mode}
              onclick={() => setMode(mode as FocusFilterMode)}
            >
              {$t(`focusPage.modes.${mode}`)}
            </button>
          {/each}
          <label class="enabled-toggle">
            <input
              type="checkbox"
              checked={ruleset.enabled}
              onchange={(e) => setEnabled(e.currentTarget.checked)}
            />
            <span>{$t('focusPage.enabledLabel')}</span>
          </label>
        </div>
        <p class="mode-hint caption">
          {$t(`focusPage.modeHints.${ruleset.mode}`)}
        </p>

        <!-- Unified rule list — {pattern, type} pairs, direction comes from mode -->
        <div class={['rule-list', { dimmed: !ruleset.enabled }]}>
          <div class="rule-list-head">
            <span class="rule-list-title">{$t('focusPage.rulesListTitle')}</span>
            <span class="rule-count mono">{ruleset.rules.length}</span>
          </div>
          <div class="rule-items">
            {#each ruleset.rules as rule, i (`${rule.type}:${rule.pattern}`)}
              <span class="rule-chip">
                <span class="rule-type mono">{rule.type}</span>
                <span class="mono">{rule.pattern}</span>
                <button
                  type="button"
                  class="chip-x"
                  aria-label={$t('focusPage.removeRule', { values: { pattern: rule.pattern } })}
                  onclick={() => removeRule(i)}
                >
                  <X size={11} />
                </button>
              </span>
            {/each}
            {#if ruleset.rules.length === 0}
              <span class="caption rule-empty">{$t('focusPage.listEmpty')}</span>
            {/if}
          </div>
          <div class="rule-add">
            <select class="rule-type-select" bind:value={ruleType} aria-label={$t('focusPage.ruleTypeLabel')}>
              {#each RULE_TYPE_OPTIONS as rt (rt)}
                <option value={rt}>{$t(`focusPage.ruleTypes.${rt}`)}</option>
              {/each}
            </select>
            <input
              class="rule-input"
              bind:value={ruleInput}
              placeholder={$t(`focusPage.placeholders.${ruleType}`)}
              onkeydown={(e) => e.key === 'Enter' && addRule()}
            />
            <button type="button" class="btn btn-ghost" onclick={addRule} aria-label={$t('focusPage.add')}>
              <Plus size={13} />
            </button>
          </div>
          {#if ruleError}
            <p class="rule-error caption" role="alert">{ruleError}</p>
          {/if}
        </div>

        {#if importOpen}
          <div class="import-box" in:rise={{ duration: 160, y: 4 }}>
            <textarea
              class="import-textarea"
              bind:value={importText}
              placeholder={$t('focusPage.importPlaceholder')}
              rows="5"
              spellcheck="false"
            ></textarea>
            <button type="button" class="btn btn-primary" onclick={applyImport}>
              {$t('focusPage.importApply')}
            </button>
          </div>
        {/if}

        <div class="rules-actions">
          <button type="button" class="btn btn-primary" disabled={rulesSaving} onclick={saveRules}>
            <Save size={13} />
            {rulesSaving ? $t('focusPage.saving') : $t('focusPage.save')}
          </button>
        </div>
      {/if}
    </section>
  </div>
  {/if}
</div>

<style>
  /* Outer view spacing standard: the body uses padding: var(--s3) and nothing
     else; inner containers add no horizontal padding. */
  .focus-page {
    padding: var(--s3);
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    min-height: 100%;
  }
  .focus-loading,
  .panel-empty {
    padding: var(--s5);
    text-align: center;
    color: var(--text-muted);
  }
  .focus-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s3);
    padding: var(--s6);
    color: var(--text-muted);
    text-align: center;
  }
  .focus-empty p {
    margin: 0;
    font-size: 13px;
  }

  /* ── KPI cards — panel standard: 1px border + var(--r) on --surface ── */
  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
    gap: var(--s3);
  }
  .kpi-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: var(--s3);
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 2px;
    animation: m-rise-in var(--t-slow) var(--ease-out) both;
    animation-delay: calc(var(--m-i, 0) * 60ms);
  }
  .kpi-icon {
    color: var(--text-muted);
    margin-bottom: 2px;
  }
  .kpi-value {
    font-size: 20px;
    font-weight: 600;
    color: var(--text-primary);
    line-height: 1.1;
  }
  .kpi-label {
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--text-muted);
  }
  @keyframes m-rise-in {
    from {
      opacity: 0;
      transform: translateY(8px);
    }
    to {
      opacity: 1;
      transform: none;
    }
  }

  .page-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr);
    gap: var(--s3);
    align-items: start;
  }

  /* ── Panels — the standard bordered box exactly ── */
  .f-panel {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: var(--s3);
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    min-width: 0;
  }
  .panel-head {
    display: flex;
    align-items: center;
    gap: var(--s2);
    color: var(--text-secondary);
  }
  .panel-head h2 {
    margin: 0;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.01em;
    color: var(--text-primary);
  }
  .head-action {
    margin-left: auto;
    padding: var(--s1) var(--s2);
    font-size: 12px;
  }
  .head-action-sm {
    margin-left: 0;
    padding: var(--s1) var(--s2);
    font-size: 12px;
  }

  /* ── History rows ── */
  .history-list {
    display: flex;
    flex-direction: column;
    gap: 6px;
    max-height: 480px;
    overflow-y: auto;
  }
  .history-row {
    display: flex;
    align-items: center;
    gap: var(--s3);
    padding: 8px 10px;
    background: var(--bg);
    border: 1px solid var(--border-light);
    border-radius: var(--r);
    animation: m-rise-in var(--t-slow) var(--ease-out) both;
    animation-delay: calc(var(--m-i, 0) * 60ms);
  }
  .h-status {
    font-size: 10px;
    font-family: var(--font-mono);
    text-transform: uppercase;
    letter-spacing: 0.06em;
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid color-mix(in srgb, var(--success) 40%, transparent);
    color: var(--success);
    white-space: nowrap;
  }
  .h-status.abandoned {
    border-color: color-mix(in srgb, var(--error) 40%, transparent);
    color: var(--error);
  }
  .h-main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }
  .h-when {
    font-size: 12px;
    color: var(--text-primary);
  }
  .h-detail {
    font-size: 10px;
    color: var(--text-muted);
  }
  .h-side {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 11px;
    flex-shrink: 0;
  }
  .h-distractions {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    color: var(--warning, var(--xp));
  }
  .h-xp {
    color: var(--xp);
    font-weight: 600;
  }

  /* ── Rules editor ── */
  .preset-row {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .preset-btn {
    padding: 6px 12px;
    font-size: 11px;
    font-family: var(--font-sans);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--bg);
    color: var(--text-secondary);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .preset-btn:hover {
    border-color: var(--xp);
    color: var(--text-primary);
    background: color-mix(in srgb, var(--xp) 8%, transparent);
  }
  .mode-row {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .mode-btn {
    padding: 5px 12px;
    font-size: 11px;
    font-family: var(--font-sans);
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .mode-btn:hover {
    color: var(--text-primary);
    border-color: var(--text-muted);
  }
  .mode-btn.active {
    background: var(--xp);
    border-color: var(--xp);
    color: var(--xp-contrast-text, var(--bg));
  }
  .enabled-toggle {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    margin-left: auto;
    font-size: 11px;
    color: var(--text-secondary);
    cursor: pointer;
    user-select: none;
  }
  .enabled-toggle input {
    accent-color: var(--xp);
    margin: 0;
  }
  .mode-hint {
    margin: -2px 0 0;
    font-size: 11px;
    color: var(--text-muted);
  }
  .rule-list {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    padding: var(--s3);
    background: var(--bg);
    border: 1px solid var(--border-light);
    border-radius: var(--r);
    transition: opacity var(--t-fast);
  }
  .rule-list.dimmed {
    opacity: 0.45;
  }
  .rule-list-head {
    display: flex;
    align-items: center;
    gap: var(--s2);
  }
  .rule-list-title {
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--text-secondary);
  }
  .rule-count {
    font-size: 10px;
    color: var(--text-muted);
  }
  .rule-items {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    min-height: 20px;
  }
  .rule-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 4px 3px 9px;
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    background: var(--surface);
    font-size: 11px;
    color: var(--text-primary);
    max-width: 100%;
  }
  .rule-type {
    font-size: 9px;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    padding: 1px 6px;
    border-radius: 999px;
    border: 1px solid var(--border-light);
    color: var(--text-muted);
    flex-shrink: 0;
  }
  .chip-x {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 16px;
    height: 16px;
    border: none;
    border-radius: 50%;
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    padding: 0;
  }
  .chip-x:hover {
    color: var(--error);
    background: color-mix(in srgb, var(--error) 12%, transparent);
  }
  .rule-empty {
    font-size: 11px;
  }
  .rule-add {
    display: flex;
    gap: 6px;
  }
  .rule-type-select {
    flex-shrink: 0;
    padding: 6px 8px;
    font-size: 11px;
    font-family: var(--font-sans);
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-primary);
    outline: none;
  }
  .rule-type-select:focus-visible {
    border-color: var(--xp);
  }
  .rule-error {
    margin: 0;
    font-size: 11px;
    color: var(--error);
  }
  .rule-input {
    flex: 1;
    min-width: 0;
    padding: 6px 10px;
    font-size: 12px;
    font-family: var(--font-mono);
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-primary);
    outline: none;
  }
  .rule-input:focus-visible {
    border-color: var(--xp);
  }
  .import-box {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    padding: var(--s3);
    background: var(--bg);
    border: 1px solid var(--border-light);
    border-radius: var(--r);
  }
  .import-textarea {
    width: 100%;
    box-sizing: border-box;
    resize: vertical;
    padding: 8px 10px;
    font-size: 11px;
    font-family: var(--font-mono);
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-primary);
    outline: none;
  }
  .import-textarea:focus-visible {
    border-color: var(--xp);
  }
  .rules-actions {
    display: flex;
    justify-content: flex-end;
  }

  @media (max-width: 900px) {
    .page-grid {
      grid-template-columns: minmax(0, 1fr);
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .kpi-card,
    .history-row {
      animation: none;
    }
  }
</style>
