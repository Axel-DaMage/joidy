// Echo suppression for note broadcasts triggered by our own saves (#1947).
// Every autosave round-trip broadcasts `note_updated` back to the editing
// client, so continuous typing turned into a wall of sync toasts. The editor
// already confirms saves with its "Guardado" chip — the WS echo of a note we
// just saved locally is not news and must stay silent. Other clients (other
// tabs/devices) keep receiving their toasts: the registry is per-page.

const LOCAL_ECHO_WINDOW_MS = 10_000;
const MAX_TRACKED_NOTES = 100;

const recentLocalSaves = new Map<number, number>();

export function markNoteLocallySaved(noteId: number): void {
  if (!Number.isFinite(noteId)) return;
  const now = Date.now();
  recentLocalSaves.set(noteId, now);
  if (recentLocalSaves.size <= MAX_TRACKED_NOTES) return;
  for (const [id, ts] of recentLocalSaves) {
    if (now - ts > LOCAL_ECHO_WINDOW_MS) recentLocalSaves.delete(id);
  }
  while (recentLocalSaves.size > MAX_TRACKED_NOTES) {
    const oldest = recentLocalSaves.keys().next().value;
    if (oldest === undefined) break;
    recentLocalSaves.delete(oldest);
  }
}

export function isLocalNoteEcho(noteId: number | null | undefined): boolean {
  if (noteId == null || !Number.isFinite(noteId)) return false;
  const ts = recentLocalSaves.get(noteId);
  if (ts === undefined) return false;
  if (Date.now() - ts > LOCAL_ECHO_WINDOW_MS) {
    recentLocalSaves.delete(noteId);
    return false;
  }
  return true;
}