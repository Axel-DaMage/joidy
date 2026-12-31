// Command/keybinding registry (#2558).
//
// Single source of truth for every bindable command: its id, the scope it
// activates in, its i18n title key, its palette icon and its default chords.
// The module is pure — storage lives in the synced user-settings blob
// (`keybindings.*`, utils/userSettings.ts) via stores/keybindings.ts, and the
// runtime dispatch happens in utils/editorKeys.ts (editor surface) and
// services/globalShortcuts.ts (app-wide).
//
// Scopes and co-activation:
//   - 'global'      — always active (window-level, e.g. the palette toggle).
//   - 'editor'      — active while a note editor is mounted.
//   - 'vim-normal' / 'vim-insert' — extra per-mode bindings that activate only
//     while the vim engine reports that mode. The engine itself only has
//     NORMAL and INSERT (VISUAL is a documented vimEngine limitation), so
//     those are the only vim scopes the registry defines; the type is open to
//     'vim-visual' should the engine grow it.
//
// Two bindings on the same chord conflict when their scopes can be active at
// the same time (see `scopesCoactive`). Collisions are warnings, not blocks —
// the settings UI surfaces them inline and the first match in COMMANDS order
// wins at dispatch.
//
// Vim caveat: the vim engine consumes bare printable keys at the textarea
// level before they reach window listeners, so vim-scoped bindings are only
// meaningful for modifier chords (Mod/Alt/Shift combos) — bare keys stay the
// engine's built-in motions, which are intentionally NOT part of this
// registry (they are a modal state machine, not chords; #2557 owns them).

export type KeyScope = 'global' | 'editor' | 'vim-normal' | 'vim-insert';
export type VimScope = Extract<KeyScope, `vim-${string}`>;

export const VIM_SCOPES: readonly VimScope[] = ['vim-normal', 'vim-insert'];

export interface CommandDef {
  /** Stable command id — also the tail of its i18n key (`commands.<id>`). */
  id: string;
  /** Scope the command's primary binding activates in. */
  scope: KeyScope;
  /** DynamicIcon-compatible lucide name for the palette/settings row. */
  icon: string;
  /** Default chords in canonical form (see `eventToChord`). [] = unbound. */
  defaults: string[];
}

/**
 * Every bindable command. Order matters twice: palette listing follows it,
 * and it is the tiebreaker when a chord collides within an active scope.
 *
 * Chord conventions: `Mod` = Ctrl or Cmd (platform-agnostic, matching the
 * historical ctrlKey||metaKey checks). Defaults are byte-for-byte identical
 * to the previously hardcoded shortcuts — rebinding is opt-in.
 */
export const COMMANDS: CommandDef[] = [
  // ── Global ──
  { id: 'app.commandPalette', scope: 'global', icon: 'Command', defaults: ['Mod+K'] },
  { id: 'app.openSettings', scope: 'global', icon: 'Settings', defaults: [] },

  // ── Editor: historically bound ──
  { id: 'editor.save', scope: 'editor', icon: 'Save', defaults: ['Mod+S'] },
  { id: 'editor.undo', scope: 'editor', icon: 'Undo2', defaults: ['Mod+Z'] },
  {
    id: 'editor.redo',
    scope: 'editor',
    icon: 'Redo2',
    defaults: ['Mod+Shift+Z', 'Mod+Y'],
  },
  { id: 'editor.togglePreview', scope: 'editor', icon: 'Eye', defaults: ['Mod+P'] },
  {
    id: 'editor.toggleWysiwyg',
    scope: 'editor',
    icon: 'Type',
    defaults: ['Mod+Shift+V'],
  },
  { id: 'editor.exitZen', scope: 'editor', icon: 'Minimize2', defaults: ['Escape'] },
  {
    id: 'editor.prevNote',
    scope: 'editor',
    icon: 'ChevronLeft',
    defaults: ['Alt+ArrowLeft'],
  },
  {
    id: 'editor.nextNote',
    scope: 'editor',
    icon: 'ChevronRight',
    defaults: ['Alt+ArrowRight'],
  },

  // ── Editor: palette-only by default (bindable, no default chord) ──
  { id: 'editor.toggleZen', scope: 'editor', icon: 'Maximize', defaults: [] },
  { id: 'editor.insertTemplate', scope: 'editor', icon: 'NotebookPen', defaults: [] },
  { id: 'editor.format.bold', scope: 'editor', icon: 'Bold', defaults: [] },
  { id: 'editor.format.italic', scope: 'editor', icon: 'Italic', defaults: [] },
  {
    id: 'editor.format.strikethrough',
    scope: 'editor',
    icon: 'Strikethrough',
    defaults: [],
  },
  { id: 'editor.format.h1', scope: 'editor', icon: 'Heading1', defaults: [] },
  { id: 'editor.format.h2', scope: 'editor', icon: 'Heading2', defaults: [] },
  { id: 'editor.format.h3', scope: 'editor', icon: 'Heading3', defaults: [] },
  { id: 'editor.format.ul', scope: 'editor', icon: 'List', defaults: [] },
  { id: 'editor.format.ol', scope: 'editor', icon: 'ListOrdered', defaults: [] },
  { id: 'editor.format.link', scope: 'editor', icon: 'Link', defaults: [] },
  { id: 'editor.format.quote', scope: 'editor', icon: 'Quote', defaults: [] },
  { id: 'editor.format.code', scope: 'editor', icon: 'Code', defaults: [] },
  { id: 'editor.insertImage', scope: 'editor', icon: 'Image', defaults: [] },
  { id: 'editor.insertFile', scope: 'editor', icon: 'Paperclip', defaults: [] },
  { id: 'editor.exportMarkdown', scope: 'editor', icon: 'FileCode', defaults: [] },
  { id: 'editor.exportHtml', scope: 'editor', icon: 'FileDown', defaults: [] },
  { id: 'editor.copyMarkdown', scope: 'editor', icon: 'Copy', defaults: [] },
  { id: 'editor.delete', scope: 'editor', icon: 'Trash2', defaults: [] },
];

export const COMMAND_BY_ID: ReadonlyMap<string, CommandDef> = new Map(
  COMMANDS.map((c) => [c.id, c])
);

// ── Chords ────────────────────────────────────────────────────────────────
// Canonical form: `Mod+Shift+Alt+<Key>` with the modifiers always in that
// order and letter keys uppercased (' ' → 'Space'). `Mod` collapses
// Ctrl/Cmd — the app never distinguished them before and the registry keeps
// that contract so a binding works on every OS.

const MODIFIER_KEYS = new Set(['Control', 'Shift', 'Alt', 'Meta']);
const MOD_ORDER = ['Mod', 'Shift', 'Alt'] as const;
// Aliases accepted when parsing hand-edited blobs or pasted chords.
const MOD_ALIASES: Record<string, (typeof MOD_ORDER)[number]> = {
  mod: 'Mod',
  ctrl: 'Mod',
  control: 'Mod',
  cmd: 'Mod',
  meta: 'Mod',
  'cmdorctrl': 'Mod',
  shift: 'Shift',
  alt: 'Alt',
  option: 'Alt',
};

function normalizeKeyName(key: string): string {
  if (key === ' ') return 'Space';
  return key.length === 1 ? key.toUpperCase() : key;
}

/** Normalize a KeyboardEvent to a canonical chord, or null for
 *  modifier-only presses and unusable keys. */
export function eventToChord(e: {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  shiftKey?: boolean;
  altKey?: boolean;
}): string | null {
  if (!e.key || MODIFIER_KEYS.has(e.key)) return null;
  const mods: string[] = [];
  if (e.ctrlKey || e.metaKey) mods.push('Mod');
  if (e.shiftKey) mods.push('Shift');
  if (e.altKey) mods.push('Alt');
  return [...mods, normalizeKeyName(e.key)].join('+');
}

/** Parse a chord string into canonical form — accepts Ctrl/Cmd/Option
 *  aliases so hand-edited settings still resolve. Returns null on garbage. */
export function normalizeChord(raw: string): string | null {
  if (typeof raw !== 'string') return null;
  const parts = raw
    .split('+')
    .map((p) => p.trim())
    .filter((p) => p.length > 0);
  if (parts.length === 0) return null;
  const mods = new Set<string>();
  let key: string | null = null;
  for (const part of parts) {
    const alias = MOD_ALIASES[part.toLowerCase()];
    if (alias) {
      mods.add(alias);
      continue;
    }
    // Last non-modifier segment wins — a second bare key means malformed.
    if (key !== null) return null;
    key = normalizeKeyName(part === ' ' ? ' ' : part);
    if (!key) return null;
  }
  if (!key) return null;
  const ordered = MOD_ORDER.filter((m) => mods.has(m));
  return [...ordered, key].join('+');
}

export function isBareChord(raw: string): boolean {
  const normalized = normalizeChord(raw);
  return normalized !== null && !normalized.includes('+');
}

// ── Resolution ────────────────────────────────────────────────────────────

/** commandId → chord list. Absent key = factory defaults; [] = unbound. */
export type BindingOverrides = Record<string, string[]>;

/** Extra per-vim-mode bindings: scope → commandId → single chord. These are
 *  ADDITIVE — they never replace a command's primary-scope chords. */
export type VimOverrides = Partial<Record<VimScope, Record<string, string>>>;

export interface ResolvedBindings {
  /** commandId → effective chords in its declared scope. */
  byCommand: Record<string, string[]>;
  /** vim scope → commandId → effective chord. */
  vim: Record<VimScope, Record<string, string>>;
}

function sanitizeChordList(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null;
  const out: string[] = [];
  for (const raw of value) {
    if (typeof raw !== 'string') continue;
    const chord = normalizeChord(raw);
    if (chord && !out.includes(chord)) out.push(chord);
  }
  return out;
}

/** Merge stored overrides over the registry defaults, dropping unknown
 *  commands and malformed chords so a hand-edited blob can't break input. */
export function resolveBindings(
  overrides: BindingOverrides | undefined,
  vimOverrides: VimOverrides | undefined
): ResolvedBindings {
  const byCommand: Record<string, string[]> = {};
  for (const cmd of COMMANDS) {
    const stored = overrides ? sanitizeChordList(overrides[cmd.id]) : null;
    byCommand[cmd.id] = stored !== null ? stored : [...cmd.defaults];
  }
  const vim: Record<VimScope, Record<string, string>> = {
    'vim-normal': {},
    'vim-insert': {},
  };
  if (vimOverrides) {
    for (const scope of VIM_SCOPES) {
      const entries = vimOverrides[scope];
      if (!entries || typeof entries !== 'object') continue;
      for (const [commandId, raw] of Object.entries(entries)) {
        if (!COMMAND_BY_ID.has(commandId)) continue;
        const chord = normalizeChord(raw);
        if (chord) vim[scope][commandId] = chord;
      }
    }
  }
  return { byCommand, vim };
}

/** Defaults with zero overrides — the pre-#2558 behavior. */
export const DEFAULT_BINDINGS: ResolvedBindings = resolveBindings(undefined, undefined);

/** First command bound to `chord` inside `scopes`, tried in the given order
 *  (callers pass most-specific first: ['vim-normal', 'editor']). Returns the
 *  command id or null. */
export function commandForChord(
  resolved: ResolvedBindings,
  scopes: readonly KeyScope[],
  chord: string
): string | null {
  for (const scope of scopes) {
    if (scope.startsWith('vim-')) {
      const map = resolved.vim[scope as VimScope];
      for (const [commandId, c] of Object.entries(map)) {
        if (c === chord) return commandId;
      }
    } else {
      for (const cmd of COMMANDS) {
        if (cmd.scope !== scope) continue;
        if (resolved.byCommand[cmd.id]?.includes(chord)) return cmd.id;
      }
    }
  }
  return null;
}

// ── Collisions ────────────────────────────────────────────────────────────

/**
 * Whether two scopes can be active at the same time. `global` is always on;
 * `editor` overlaps every vim mode (the window-level editor handler still
 * runs while vim is active); the two vim modes are mutually exclusive.
 */
export function scopesCoactive(a: KeyScope, b: KeyScope): boolean {
  if (a === b) return true;
  if (a === 'global' || b === 'global') return true;
  if (a === 'editor' || b === 'editor') return true;
  return false;
}

export interface BindingCollision {
  chord: string;
  entries: { commandId: string; scope: KeyScope }[];
}

/** Every bound chord grouped by co-activating scope — entries sharing a
 *  chord with co-active scopes form a collision. Pure data; the UI turns it
 *  into inline warnings. */
export function detectCollisions(resolved: ResolvedBindings): BindingCollision[] {
  const byChord = new Map<string, { commandId: string; scope: KeyScope }[]>();
  const push = (commandId: string, scope: KeyScope, chord: string) => {
    const list = byChord.get(chord) ?? [];
    list.push({ commandId, scope });
    byChord.set(chord, list);
  };
  for (const cmd of COMMANDS) {
    for (const chord of resolved.byCommand[cmd.id] ?? []) push(cmd.id, cmd.scope, chord);
  }
  for (const scope of VIM_SCOPES) {
    for (const [commandId, chord] of Object.entries(resolved.vim[scope])) {
      push(commandId, scope, chord);
    }
  }
  const collisions: BindingCollision[] = [];
  for (const [chord, entries] of byChord) {
    if (entries.length < 2) continue;
    // A chord collides when at least two of its entries co-activate. Entries
    // in mutually exclusive scopes (vim-normal vs vim-insert) never fire
    // together, so a chord split across them is not a collision unless a
    // third scope bridges them.
    const coactive = entries.filter((a, i) =>
      entries.some((b, j) => i !== j && scopesCoactive(a.scope, b.scope))
    );
    if (coactive.length >= 2) collisions.push({ chord, entries: coactive });
  }
  return collisions;
}

/** commandId → conflicting command ids — the shape the settings UI renders
 *  inline under each row. */
export function collisionsByCommand(
  resolved: ResolvedBindings
): Map<string, { chord: string; commandIds: string[] }[]> {
  const out = new Map<string, { chord: string; commandIds: string[] }[]>();
  for (const { chord, entries } of detectCollisions(resolved)) {
    for (const entry of entries) {
      const others = entries
        .filter((e) => e.commandId !== entry.commandId)
        .map((e) => e.commandId);
      if (others.length === 0) continue;
      const list = out.get(entry.commandId) ?? [];
      list.push({ chord, commandIds: others });
      out.set(entry.commandId, list);
    }
  }
  return out;
}

// ── Display ───────────────────────────────────────────────────────────────

export function isMacLike(): boolean {
  if (typeof navigator === 'undefined') return false;
  return /mac/i.test(navigator.platform ?? '') || /mac os/i.test(navigator.userAgent ?? '');
}

/** Human label for a canonical chord ('Mod+Shift+V' → '⌘⇧V' / 'Ctrl+Shift+V'). */
export function formatChord(chord: string, mac = isMacLike()): string {
  const parts = chord.split('+');
  const key = parts[parts.length - 1];
  const mods = new Set(parts.slice(0, -1));
  const labels: string[] = [];
  if (mods.has('Mod')) labels.push(mac ? '⌘' : 'Ctrl');
  if (mods.has('Shift')) labels.push(mac ? '⇧' : 'Shift');
  if (mods.has('Alt')) labels.push(mac ? '⌥' : 'Alt');
  return [...labels, key].join(mac ? '' : '+');
}
