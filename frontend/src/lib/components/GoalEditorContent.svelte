<script lang="ts">
  // Raw markdown editing pane for the Goal Editor (#935). Owns the textarea,
  // line-number gutter and the rAF-based syntax highlight backdrop; content
  // itself lives in the shared `goalEditor` store.
  import { onDestroy } from 'svelte';
  import { t } from 'svelte-i18n';
  import { goalEditor } from '$lib/stores/goalEditor.svelte';
  // Shared highlighter (markdownHighlight.ts) — the local copy this pane used
  // to carry had two problems: a lookbehind regex that is a parse-time
  // SyntaxError on Safari <16.4 (killed the whole highlighter there, #1311),
  // and missing rules (code fences, blockquotes, links, wikilinks).
  import { highlightMarkdown } from '$lib/utils/markdownHighlight';

  interface Props {
    /** Called after each content edit so the container can trigger autosave. */
    onInput?: () => void;
  }

  const { onInput }: Props = $props();

  // One pre-formatted text node replaces the old {#each} of one div per line —
  // a long goal used to reconcile hundreds of keyed nodes per keystroke
  // (#1311 pattern, applied here from NoteEditorContent). countLines avoids
  // the full split() array allocation on every keystroke.
  function countLines(s: string): number {
    let n = 1;
    for (let i = 0; i < s.length; i++) if (s.charCodeAt(i) === 10) n++;
    return n;
  }
  const lineCount = $derived(countLines(goalEditor.content));
  const lineNumbersText = $derived(
    Array.from({ length: lineCount }, (_, i) => i + 1).join('\n')
  );

  let backdropEl = $state<HTMLElement | undefined>();
  let textareaEl = $state<HTMLTextAreaElement | undefined>();

  function syncScroll() {
    if (backdropEl && textareaEl) {
      backdropEl.scrollTop = textareaEl.scrollTop;
      backdropEl.scrollLeft = textareaEl.scrollLeft;
    }
  }

  function updateContent(e: Event) {
    goalEditor.content = (e.currentTarget as HTMLTextAreaElement).value;
    onInput?.();
  }

  // Editor syntax highlight: update on the next animation frame instead of the
  // preview debounce. rAF coalesces multiple keystrokes into a single ~16ms
  // render, so typed characters are styled immediately without re-running the
  // regex highlighter more than once per frame (#703, #936).
  let editorHighlightedHtml = $state('');
  let highlightRaf: ReturnType<typeof requestAnimationFrame> | null = null;

  $effect(() => {
    const current = goalEditor.content;
    if (typeof requestAnimationFrame === 'function') {
      if (highlightRaf !== null) cancelAnimationFrame(highlightRaf);
      highlightRaf = requestAnimationFrame(() => {
        editorHighlightedHtml = highlightMarkdown(current);
        highlightRaf = null;
      });
    } else {
      editorHighlightedHtml = highlightMarkdown(current);
    }
  });

  onDestroy(() => {
    if (highlightRaf !== null) cancelAnimationFrame(highlightRaf);
  });
</script>

<div class="editor-container">
  <div class="line-gutter" aria-hidden="true">
    <pre class="line-numbers">{lineNumbersText}</pre>
  </div>
  <div class="backdrop" bind:this={backdropEl} aria-hidden="true">
    <!-- eslint-disable-next-line svelte/no-at-html-tags -- sanitized upstream (DOMPurify/escapeHtml) -->
    <div class="highlights">{@html editorHighlightedHtml}</div>
  </div>
  <textarea
    class="content-textarea"
    bind:this={textareaEl}
    value={goalEditor.content}
    oninput={updateContent}
    onscroll={syncScroll}
    placeholder={$t('goalEditor.contentPlaceholder')}
    aria-label={$t('goalEditor.contentPlaceholder')}
    spellcheck="false"></textarea>
</div>

<style>
  .editor-container {
    position: relative;
    flex: 1;
    width: 100%;
    height: 100%;
    min-height: 0;
    overflow: hidden;
  }

  .line-gutter {
    position: absolute;
    top: 0;
    left: 0;
    width: 44px;
    height: 100%;
    padding: 24px 0;
    background: var(--surface);
    border-right: 1px solid var(--border-light, var(--border));
    font-family: var(--font-mono);
    font-size: 12px;
    color: var(--text-muted);
    text-align: right;
    overflow: hidden;
    pointer-events: none;
  }

  .line-numbers {
    margin: 0;
    font: inherit;
    line-height: 1.7;
    padding-right: 10px;
    text-align: right;
    user-select: none;
  }

  .backdrop {
    position: absolute;
    top: 0;
    left: 0;
    width: 100%;
    height: 100%;
    overflow: hidden;
    pointer-events: none;
    background: transparent;
  }

  .highlights {
    padding: 24px 24px 24px 60px;
    font-family: var(--font-mono);
    font-size: 14px;
    line-height: 1.7;
    white-space: pre-wrap;
    word-wrap: break-word;
    color: var(--text-primary);
    tab-size: 2;
  }

  .content-textarea:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: -2px;
  }
  .content-textarea {
    position: absolute;
    top: 0;
    left: 0;
    width: 100%;
    height: 100%;
    background: transparent;
    border: none;
    outline: none;
    resize: none;
    padding: 24px 24px 24px 60px;
    font-size: 14px;
    font-family: var(--font-mono);
    line-height: 1.7;
    color: transparent;
    caret-color: var(--text-primary);
    white-space: pre-wrap;
    word-wrap: break-word;
    tab-size: 2;
    overflow-y: auto;
  }
  .content-textarea::placeholder {
    color: var(--text-muted);
  }

  .content-textarea::selection {
    background: color-mix(in srgb, var(--xp) 30%, transparent);
    color: transparent;
  }
</style>
