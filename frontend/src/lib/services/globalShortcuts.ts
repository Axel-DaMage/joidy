// Global window-level shortcuts and custom events (#1271 — extracted from
// +layout.svelte). Owns the `global`-scope command bindings (the
// command-palette toggle and any future app-wide commands) and the
// `joidy:open-settings` custom event. initGlobalShortcuts() returns a
// cleanup that unregisters both listeners.
//
// Bindings are resolved through the keybinding registry (#2558): the palette
// toggle defaults to Mod+K but is fully rebindable from Settings → Keyboard
// shortcuts.
import { get } from 'svelte/store';
import { goto } from '$app/navigation';
import { resolve } from '$app/paths';
import { toggle as toggleCommandPalette } from '$lib/stores/commandPalette';
import { resolvedBindings } from '$lib/stores/keybindings';
import { eventToChord, commandForChord } from '$lib/utils/keybindings';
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

  // Global-scope command dispatch (#2558). Inert while the ritual takeover
  // or the setup wizard owns the screen — palette navigation would bypass
  // the lock (#1809). Resolved per keypress so a rebind applies immediately.
  const handleCommandKey = (e: KeyboardEvent) => {
    const chord = eventToChord(e);
    if (!chord) return;
    const commandId = commandForChord(get(resolvedBindings), ['global'], chord);
    if (!commandId) return;
    if (get(ritualTakeoverOpen) || get(setupWizardOpen)) return;
    switch (commandId) {
      case 'app.commandPalette':
        e.preventDefault();
        toggleCommandPalette();
        return;
      case 'app.openSettings':
        e.preventDefault();
        void goto(resolve('/settings'));
        return;
      default:
    }
  };
  window.addEventListener('keydown', handleCommandKey);

  return () => {
    window.removeEventListener('joidy:open-settings', handleOpenSettings);
    window.removeEventListener('keydown', handleCommandKey);
  };
}
