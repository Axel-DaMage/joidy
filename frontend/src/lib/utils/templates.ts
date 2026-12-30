/**
 * Note templates (#2530): fetch helper + `{{date}}`/`{{time}}`/`{{title}}`
 * variable substitution, kept framework-free so the semantics are directly
 * unit-testable.
 */
import {
  api,
  type RequestOptions,
  type VaultTemplate,
  type VaultTemplatesResponse,
} from '$lib/api';
import { localDayKey } from './date';

/** Window event the command palette dispatches to ask a mounted note editor
 * to open the template picker — decouples the palette from the editor. */
export const INSERT_TEMPLATE_EVENT = 'joidy:insert-template';

export interface TemplateVars {
  /** Note title substituted for `{{title}}` (defaults to empty). */
  title?: string;
  /** Reference instant for `{{date}}`/`{{title}}` — injectable for tests. */
  now?: Date;
}

function localTimeKey(d: Date): string {
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

/**
 * Substitute template variables in `content`. `{{date}}` → local `YYYY-MM-DD`
 * (never UTC — see localDayKey, #1306), `{{time}}` → local `HH:mm`, and
 * `{{title}}` → the note title. Unknown `{{...}}` tokens are left untouched.
 */
export function applyTemplateVars(content: string, vars: TemplateVars = {}): string {
  const now = vars.now ?? new Date();
  return content
    .replace(/\{\{\s*date\s*\}\}/gi, localDayKey(now))
    .replace(/\{\{\s*time\s*\}\}/gi, localTimeKey(now))
    .replace(/\{\{\s*title\s*\}\}/gi, vars.title ?? '');
}

export type { VaultTemplate, VaultTemplatesResponse };

/** Fetch the vault template list — throws on API errors (caller reports). */
export function listTemplates(opts?: RequestOptions): Promise<VaultTemplatesResponse> {
  return api.vault.templates(opts);
}
