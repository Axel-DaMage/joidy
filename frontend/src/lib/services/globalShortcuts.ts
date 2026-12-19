// Global window-level shortcuts and custom events (#1271 — extracted from
// +layout.svelte). Owns the Cmd/Ctrl+K command-palette toggle and the
// `joidy:open-settings` custom event. initGlobalShortcuts() returns a
// cleanup that unregisters both listeners.
import { get } from 'svelte/store';
import { goto } from '$app/navigation';
import { resolve } from '$app/paths';
import { toggle as toggleCommandPalette } from '$lib/stores/commandPalette';
import { ritualTakeoverOpen } from '$lib/stores/ritual';
import { setupWizardOpen } from '$lib/stores/setupWizard';

export function initGlobalShortcuts(): () => void {
  // Settings lives on the /settings route now (#1671) — every existing
  // joidy:open-settings dispatcher (header gear, command palette, pages)
  // keeps working via a plain navigation.
  const handleOpenSettings = () => {
    void goto(resolve('/settings'));
  };
  window.addEventListener('joidy:open-settings', handleOpenSettings);

  // Command palette toggle (Cmd/Ctrl+K). Inert while the ritual takeover
  // or the setup wizard owns the screen — palette navigation would bypass
  // the lock (#1809).
  const handleCommandPaletteKey = (e: KeyboardEvent) => {
    if (get(ritualTakeoverOpen) || get(setupWizardOpen)) return;
    if ((e.metaKey || e.ctrlKey) && (e.key === 'k' || e.key === 'K')) {
      e.preventDefault();
      toggleCommandPalette();
    }
  };
  window.addEventListener('keydown', handleCommandPaletteKey);

  return () => {
    window.removeEventListener('joidy:open-settings', handleOpenSettings);
    window.removeEventListener('keydown', handleCommandPaletteKey);
  };
}
