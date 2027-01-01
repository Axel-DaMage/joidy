// Slash-command registry for the `/` editor menu (#2557).
//
// One registry serves BOTH surfaces: on the raw textarea each command inserts
// its `markdown` snippet at the trigger position; on the TipTap WYSIWYG
// surface the optional `wysiwyg` action runs native commands (so `/heading`
// toggles the block instead of injecting literal `#`), falling back to the
// same markdown snippet converted through the editor's markdown→HTML path.
//
// The registry is configurable: `registerSlashCommand` lets other modules
// (keybinding plugins, vault extensions) append or override commands without
// editing this file — sibling features like the command palette can reuse
// `getSlashCommands()` instead of duplicating the list.

import type { Component } from 'svelte';
import type { Editor } from '@tiptap/core';
import {
  Heading1,
  Heading2,
  Heading3,
  List,
  ListOrdered,
  ListTodo,
  Quote,
  Lightbulb,
  Code,
  LayoutGrid,
  Minus,
  CalendarDays,
} from '$lib/icons';
import { api } from '$lib/api';
import {
  getTodayKey,
  isDailyNoteDateFormat,
  DEFAULT_DAILY_NOTE_DATE_FORMAT,
} from '$lib/utils/clock';
import { logger } from '$lib/utils/logger';

export interface SlashCommand {
  /** Stable id — also used for `/<id>` matching and dedupe on register. */
  id: string;
  /** i18n key resolved by the host (`noteEditor.slash.*`). */
  labelKey: string;
  /** Extra search terms (untranslated, lowercase). */
  keywords: string[];
  icon?: Component;
  /**
   * Markdown inserted on the raw surface — and, when `wysiwyg` is absent,
   * converted to HTML on the visual surface. A function may be async
   * (the daily-note link resolves the configured date format first).
   */
  markdown?: string | (() => string | Promise<string>);
  /**
   * Preferred visual-surface action. The host has already deleted the
   * `/query` trigger text when this runs; use the editor chain normally.
   */
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  wysiwyg?: (editor: Editor) => void;
}

const TABLE_MD = '| Column 1 | Column 2 | Column 3 |\n| --- | --- | --- |\n|  |  |  |\n|  |  |  |';

const DEFAULT_COMMANDS: SlashCommand[] = [
  {
    id: 'heading1',
    labelKey: 'noteEditor.slash.heading1',
    keywords: ['h1', 'title', 'heading'],
    icon: Heading1,
    markdown: '# ',
    wysiwyg: (e) => e.chain().focus().toggleHeading({ level: 1 }).run(),
  },
  {
    id: 'heading2',
    labelKey: 'noteEditor.slash.heading2',
    keywords: ['h2', 'heading'],
    icon: Heading2,
    markdown: '## ',
    wysiwyg: (e) => e.chain().focus().toggleHeading({ level: 2 }).run(),
  },
  {
    id: 'heading3',
    labelKey: 'noteEditor.slash.heading3',
    keywords: ['h3', 'heading'],
    icon: Heading3,
    markdown: '### ',
    wysiwyg: (e) => e.chain().focus().toggleHeading({ level: 3 }).run(),
  },
  {
    id: 'bulletList',
    labelKey: 'noteEditor.slash.bulletList',
    keywords: ['ul', 'unordered', 'bullets', 'list'],
    icon: List,
    markdown: '- ',
    wysiwyg: (e) => e.chain().focus().toggleBulletList().run(),
  },
  {
    id: 'orderedList',
    labelKey: 'noteEditor.slash.orderedList',
    keywords: ['ol', 'numbered', 'list'],
    icon: ListOrdered,
    markdown: '1. ',
    wysiwyg: (e) => e.chain().focus().toggleOrderedList().run(),
  },
  {
    id: 'taskList',
    labelKey: 'noteEditor.slash.taskList',
    keywords: ['todo', 'checkbox', 'tasks', 'checklist'],
    icon: ListTodo,
    markdown: '- [ ] ',
    // TaskList/TaskItem are registered in WysiwygEditor (#2557); the runtime
    // guard keeps the command harmless on editors without them.
    wysiwyg: (e) => {
      if (typeof e.commands.toggleTaskList === 'function') {
        e.chain().focus().toggleTaskList().run();
      } else {
        e.chain().focus().toggleBulletList().run();
      }
    },
  },
  {
    id: 'quote',
    labelKey: 'noteEditor.slash.quote',
    keywords: ['blockquote', 'citation'],
    icon: Quote,
    markdown: '> ',
    wysiwyg: (e) => e.chain().focus().toggleBlockquote().run(),
  },
  {
    id: 'callout',
    labelKey: 'noteEditor.slash.callout',
    keywords: ['note', 'info', 'warning', 'admonition'],
    icon: Lightbulb,
    // Obsidian `> [!note]` callout syntax — the same marker the preview and
    // the WYSIWYG blockquote attributes round-trip (#2528).
    markdown: '> [!note] ',
  },
  {
    id: 'codeBlock',
    labelKey: 'noteEditor.slash.codeBlock',
    keywords: ['code', 'pre', 'fenced'],
    icon: Code,
    markdown: '```\n\n```',
    wysiwyg: (e) => e.chain().focus().toggleCodeBlock().run(),
  },
  {
    id: 'table',
    labelKey: 'noteEditor.slash.table',
    keywords: ['grid', 'columns', 'rows'],
    icon: LayoutGrid,
    markdown: TABLE_MD,
    wysiwyg: (e) =>
      e.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run(),
  },
  {
    id: 'divider',
    labelKey: 'noteEditor.slash.divider',
    keywords: ['hr', 'horizontal', 'rule', 'separator', '---'],
    icon: Minus,
    markdown: '\n---\n',
    wysiwyg: (e) => e.chain().focus().setHorizontalRule().run(),
  },
  {
    id: 'dailyNote',
    labelKey: 'noteEditor.slash.dailyNote',
    keywords: ['daily', 'journal', 'diario', 'today', 'date', 'link'],
    icon: CalendarDays,
    markdown: dailyNoteLink,
  },
];

/**
 * `[[<today>]]` where `<today>` follows the configured daily-note date format
 * (#2482) so the inserted link resolves against real daily-note titles.
 * Config fetch failure falls back to the ISO default.
 */
async function dailyNoteLink(): Promise<string> {
  let format = DEFAULT_DAILY_NOTE_DATE_FORMAT;
  try {
    const config = await api.config.get();
    if (isDailyNoteDateFormat(config.daily_notes_date_format)) {
      format = config.daily_notes_date_format;
    }
  } catch (e) {
    logger.warn('[slashCommands] config fetch for daily link failed:', e);
  }
  return `[[${getTodayKey(undefined, undefined, format)}]]`;
}

// Mutable registry — defaults in declaration order; `registerSlashCommand`
// replaces a same-id command (override) or appends (extension).
const registry: SlashCommand[] = [...DEFAULT_COMMANDS];

/** Live view of the registry in display order. */
export function getSlashCommands(): SlashCommand[] {
  return registry.slice();
}

/** Add a command; a same-id command is replaced (last write wins). */
export function registerSlashCommand(cmd: SlashCommand): void {
  const i = registry.findIndex((c) => c.id === cmd.id);
  if (i >= 0) registry[i] = cmd;
  else registry.push(cmd);
}

/** Remove a command by id. Returns true when something was removed. */
export function unregisterSlashCommand(id: string): boolean {
  const i = registry.findIndex((c) => c.id === id);
  if (i < 0) return false;
  registry.splice(i, 1);
  return true;
}

/**
 * Filter commands by the typed `/query`. Matches the command id, its
 * keywords, and — when provided — the localized label so `/lista` finds
 * "Lista de tareas" on a Spanish UI. Exact-prefix matches rank first.
 */
export function filterSlashCommands(
  commands: SlashCommand[],
  query: string,
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  labelOf: (cmd: SlashCommand) => string = (c) => c.labelKey
): SlashCommand[] {
  const q = query.trim().toLowerCase();
  if (!q) return commands.slice();
  const scored = commands
    .map((c) => {
      const haystacks = [c.id, c.labelKey, ...c.keywords, labelOf(c)].map((h) =>
        h.toLowerCase()
      );
      let score = -1;
      for (const h of haystacks) {
        if (h === q) score = Math.max(score, 100);
        else if (h.startsWith(q)) score = Math.max(score, 60);
        else if (h.includes(q)) score = Math.max(score, 30);
      }
      return { c, score };
    })
    .filter((r) => r.score >= 0)
    .sort((a, b) => b.score - a.score);
  return scored.map((r) => r.c);
}

/**
 * Resolve a command's markdown snippet (sync or async). Returns '' when the
 * command defines no markdown path.
 */
export async function resolveSlashMarkdown(cmd: SlashCommand): Promise<string> {
  if (!cmd.markdown) return '';
  return typeof cmd.markdown === 'function' ? await cmd.markdown() : cmd.markdown;
}
