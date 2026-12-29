import { get } from 'svelte/store';
import { afterEach, describe, expect, it } from 'vitest';
import { setLocale } from './locale';
import { editingNew, editorNote, isMomentary, momentaryDraft } from './notesUi';

function openMomentaryTitle(): string | undefined {
  isMomentary.set(true);
  editingNew.set(true);
  const title = get(editorNote)?.title;
  editingNew.set(false);
  isMomentary.set(false);
  return title;
}

describe('momentary draft title', () => {
  afterEach(() => {
    setLocale('es-CL');
    momentaryDraft.set({ title: '', content: '', tags: [] });
  });

  it('uses the current locale for the untouched default title', () => {
    expect(openMomentaryTitle()).toBe('Borrador Efímero');
    setLocale('en');
    expect(openMomentaryTitle()).toBe('Ephemeral Draft');
  });

  it('keeps a title the user saved', () => {
    momentaryDraft.set({ title: 'Mine', content: '', tags: [] });
    setLocale('en');
    expect(openMomentaryTitle()).toBe('Mine');
  });
});
