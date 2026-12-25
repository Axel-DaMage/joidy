<script lang="ts">
  // Rendered markdown editing pane for the Goal Editor. The raw textarea +
  // syntax-highlight backdrop + line gutter were replaced by the shared
  // WysiwygEditor (TipTap): markdown rendering is the editing surface itself
  // (Obsidian-style), matching the note editor's default mode.
  // Content lives in the shared `goalEditor` store. The WYSIWYG markdown
  // mirror trails typing by ≤150ms (flushed on Ctrl+S and teardown), so
  // autosave and the property panel always read fresh text.
  import WysiwygEditor from './WysiwygEditor.svelte';
  import { t } from 'svelte-i18n';
  import { goalEditor } from '$lib/stores/goalEditor.svelte';

  interface Props {
    /** Called after each content edit so the container can trigger autosave. */
    onInput?: () => void;
    /** Forced-save callback — WysiwygEditor flushes its pending mirror
     *  conversion before invoking it on Ctrl+S (same contract as the note
     *  editor), so the save payload carries the latest keystrokes. */
    onSave?: () => void;
  }

  const { onInput, onSave }: Props = $props();

  function handleContentChange(md: string) {
    goalEditor.content = md;
    onInput?.();
  }
</script>

<div class="editor-container">
  <WysiwygEditor
    content={goalEditor.content}
    placeholder={$t('goalEditor.contentPlaceholder')}
    onContentChange={handleContentChange}
    onSave={onSave}
  />
</div>

<style>
  .editor-container {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
  }
</style>