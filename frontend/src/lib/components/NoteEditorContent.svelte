<script lang="ts">
  import { onDestroy, tick } from 'svelte';
  import WysiwygEditor from './WysiwygEditor.svelte';
  import NoteEditorPreview from './NoteEditorPreview.svelte';
  import { showFrontmatter, hideTagsLine } from '$lib/stores/settings';
  import { vimModeEnabled, vimEditorMode, isTouchDevice } from '$lib/stores/vim';
  import { editorPrefs, type EditorFontFamily } from '$lib/stores/editorPrefs';
  import { VimEngine } from '$lib/utils/vimEngine';
  import { extractTagsFromContent, recomposeHiddenSlices } from '$lib/utils/noteContent';
  import { highlightMarkdown } from '$lib/utils/markdownHighlight';
  import { insertTextAt } from '$lib/utils/markdownFormat';
  import { attachmentMarkdown, uploadAttachment } from '$lib/utils/attachments';
  import { showNotification } from '$lib/stores/gamification';
  import { t } from 'svelte-i18n';
  import type { Note } from '$lib/api';
  import type { CollabStatus, CollabUser } from '$lib/utils/collab';
  import EditorSuggestMenu, { nextSuggestMenuId } from './EditorSuggestMenu.svelte';
  import {
    detectEditorTrigger,
    filterNoteSuggestions,
    buildWikilink,
    type SuggestTrigger,
    type SuggestMenuItem,
  } from '$lib/utils/editorSuggest';
  import {
    getSlashCommands,
    filterSlashCommands,
    resolveSlashMarkdown,
    type SlashCommand,
  } from '$lib/utils/slashCommands';
  import { textareaCaretCoords } from '$lib/utils/textareaCaret';
  import { notes as notesStore, loadNotes, createNote } from '$lib/stores/notes';
  import { FileText } from '$lib/icons';

  interface Props {
    noteId?: number | null;
    collabEnabled?: boolean;
    shareToken?: string | null;
    readOnly?: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCollaboratorsChange?: (users: CollabUser[]) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCollabStatusChange?: (status: CollabStatus) => void;
    content: string;
    tags: string[];
    previousContentTags: string[];
    previewMode: boolean;
    wysiwygMode: boolean;
    wysiwygRef: WysiwygEditor | undefined;
    textareaEl: HTMLTextAreaElement | undefined;
    visibleEditorContent: string;
    currentTagsLine: string;
    rawFrontmatter: string;
    backlinks: Note[];
    similarNotes: { note: Note; score: number }[];
    scheduleSnapshot: () => void;
    onContentChange: () => void;
    handleSave: () => void;
    onUndo: () => void;
    onRedo: () => void;
  }

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    noteId = null,
    collabEnabled = false,
    shareToken = null,
    readOnly = false,
    onCollaboratorsChange = undefined,
    onCollabStatusChange = undefined,
    content = $bindable(),
    tags = $bindable(),
    previousContentTags = $bindable(),
    previewMode = $bindable(),
    wysiwygMode = $bindable(),
    wysiwygRef = $bindable(),
    textareaEl = $bindable(),
    visibleEditorContent,
    currentTagsLine,
    rawFrontmatter,
    backlinks,
    similarNotes,
    scheduleSnapshot,
    onContentChange,
    handleSave,
    onUndo,
    onRedo,
  }: Props = $props();
  /* eslint-enable prefer-const */

  let backdropEl = $state<HTMLElement | undefined>();
  let lineGutterEl = $state<HTMLElement | undefined>();
  let vimCaretEl = $state<HTMLElement | undefined>();
  let isCollabLive = $state(false);
  let hasCollabSynced = $state(false);

  $effect(() => {
    void noteId;
    isCollabLive = false;
    hasCollabSynced = false;
  });

  function handleCollabStatusChange(status: CollabStatus) {
    isCollabLive = status === 'live';
    if (status === 'live') {
      hasCollabSynced = true;
    } else if (status === 'disabled') {
      hasCollabSynced = false;
    }
    onCollabStatusChange?.(status);
  }

  function syncScroll() {
    if (backdropEl && textareaEl) {
      backdropEl.scrollTop = textareaEl.scrollTop;
      backdropEl.scrollLeft = textareaEl.scrollLeft;
    }
    if (lineGutterEl && textareaEl) {
      lineGutterEl.scrollTop = textareaEl.scrollTop;
    }
    if (vimCaretEl && textareaEl) {
      vimCaretEl.scrollTop = textareaEl.scrollTop;
      vimCaretEl.scrollLeft = textareaEl.scrollLeft;
    }
  }

  // Cheap computations stay on visibleEditorContent (instant feedback).
  // countLines avoids the full split() array allocation on every keystroke —
  // on a 2,000-line note that is a 2,000-element array per character (#1311).
  function countLines(s: string): number {
    let n = 1;
    for (let i = 0; i < s.length; i++) if (s.charCodeAt(i) === 10) n++;
    return n;
  }
  const lineCount = $derived(countLines(visibleEditorContent));
  // One pre-formatted text node replaces the old {#each} of one div per line
  // (2,000+ DOM nodes recreated on every newline on large notes, #1311).
  const lineNumbersText = $derived(
    Array.from({ length: lineCount }, (_, i) => i + 1).join('\n')
  );

  // ── Editor preferences (#2555) ──────────────────────────────────────────
  // Font/typography travel as CSS custom properties on `.content-area` so the
  // raw stack (textarea + syntax backdrop + vim-caret mirror + gutter) and the
  // WYSIWYG pane all pick changes up without a reload.
  const FONT_STACKS: Record<EditorFontFamily, string> = {
    mono: 'var(--font-mono)',
    sans: 'var(--font-sans)',
    serif: "Georgia, 'Times New Roman', serif",
  };

  // Tag extraction runs two regex sweeps over the entire document — debounce
  // it instead of scanning 100KB+ per keystroke (#1311). A trailing call
  // keeps tags in sync; flushTagSync() forces it before save/destroy.
  let tagSyncTimer: ReturnType<typeof setTimeout> | null = null;

  function syncTagsFromContent() {
    const currentContentTags = extractTagsFromContent(content);
    const added = currentContentTags.filter((t) => !previousContentTags.includes(t));
    const removed = previousContentTags.filter((t) => !currentContentTags.includes(t));

    let tagsChanged = false;
    let newTags = [...tags];

    for (const a of added) {
      if (!newTags.includes(a)) {
        newTags.push(a);
        tagsChanged = true;
      }
    }

    for (const r of removed) {
      if (newTags.includes(r)) {
        newTags = newTags.filter((x) => x !== r);
        tagsChanged = true;
      }
    }

    if (tagsChanged) tags = newTags;
    previousContentTags = currentContentTags;
  }

  function scheduleTagSync() {
    if (tagSyncTimer) clearTimeout(tagSyncTimer);
    tagSyncTimer = setTimeout(() => {
      tagSyncTimer = null;
      syncTagsFromContent();
    }, 300);
  }

  // Flushes any pending tag sync — called by NoteEditor before saving so a
  // `# Tags:` line typed <300ms before Ctrl+S is not lost (#1311).
  export function flushTagSync() {
    if (tagSyncTimer) {
      clearTimeout(tagSyncTimer);
      tagSyncTimer = null;
      syncTagsFromContent();
    }
  }

  function applyVisibleValue(val: string) {
    scheduleSnapshot();
    content = recomposeHiddenSlices(val, {
      tagsLine: $hideTagsLine && tags.length > 0 ? currentTagsLine : '',
      frontmatter: !$showFrontmatter ? rawFrontmatter : '',
    });

    scheduleTagSync();
    onContentChange();
  }

  function updateVisibleContent(e: Event) {
    const el = e.currentTarget as HTMLTextAreaElement;
    applyVisibleValue(el.value);
    vimCaret = el.selectionStart;
    // New input always re-arms the [[ / / trigger detection (#2557).
    refreshSuggest(true);
  }

  // ── Vim mode (#1666) ──────────────────────────────────────────────────────
  // The engine is a pure state machine (lib/utils/vimEngine): it never touches
  // the DOM, works on the *visible* buffer, and hands back caret moves, edits
  // (recomposed with the hidden frontmatter/tags slices via applyVisibleValue)
  // or undo/redo actions mapped to the editor's existing UndoHistory.
  const vim = new VimEngine();
  let vimCaret = $state(0);
  // Touch-only devices never get modal editing — it would trap the virtual
  // keyboard in NORMAL mode. Touch laptops (fine+coarse pointer) keep it.
  const vimActive = $derived($vimModeEnabled && !isTouchDevice());

  // Fresh engine every time vim mode kicks in so a stale pending operator or
  // insert session never leaks across toggles/notes.
  $effect(() => {
    if (vimActive) {
      vim.reset();
      vimEditorMode.set('normal');
    }
  });

  function syncVimCaret() {
    if (textareaEl) vimCaret = textareaEl.selectionStart;
  }

  // ── Paste / drag-drop attachments (#2495) ────────────────────────────────
  // Files pasted or dropped onto the raw editor upload into the vault
  // attachments dir (legacy /uploads fallback) and the portable markdown
  // reference is inserted at the caret.
  let uploadingAttachment = $state(false);

  async function insertAttachmentFiles(files: File[]) {
    if (uploadingAttachment) return;
    uploadingAttachment = true;
    try {
      for (const file of files) {
        const result = await uploadAttachment(file);
        const snippet = attachmentMarkdown(result);
        const start = textareaEl?.selectionStart ?? visibleEditorContent.length;
        const end = textareaEl?.selectionEnd ?? start;
        // Keep the snippet on its own segment so it can't glue onto prose.
        const needsNl = start > 0 && visibleEditorContent[start - 1] !== '\n';
        const text = `${needsNl ? '\n' : ''}${snippet}`;
        const res = insertTextAt(visibleEditorContent, start, end, text);
        applyVisibleValue(res.content);
        await tick();
        textareaEl?.setSelectionRange(res.caret, res.caret);
      }
      const allImages = files.every((f) => f.type.startsWith('image/'));
      showNotification($t(allImages ? 'noteEditor.imageUploaded' : 'noteEditor.fileUploaded'), 'success');
    } catch (e) {
      showNotification(e instanceof Error ? e.message : $t('noteEditor.uploadError'), 'error');
    } finally {
      uploadingAttachment = false;
    }
  }

  function handlePaste(e: ClipboardEvent) {
    const files = Array.from(e.clipboardData?.files ?? []);
    if (!files.length) return;
    e.preventDefault();
    void insertAttachmentFiles(files);
  }

  // dragover must be prevented for drop to fire on the textarea at all.
  function handleDragOver(e: DragEvent) {
    if (e.dataTransfer?.types?.includes('Files')) e.preventDefault();
  }

  function handleDrop(e: DragEvent) {
    const files = Array.from(e.dataTransfer?.files ?? []);
    if (!files.length) return;
    e.preventDefault();
    void insertAttachmentFiles(files);
  }

  function handleVimKeydown(e: KeyboardEvent) {
    if (!vimActive || !textareaEl) return;
    // 229 = IME processing keyCode on some browsers; e.isComposing covers the
    // rest. Composition (accents, CJK) must flow through untouched.
    if (e.isComposing || e.keyCode === 229) return;
    const res = vim.handleKey(e, {
      text: textareaEl.value,
      start: textareaEl.selectionStart,
      end: textareaEl.selectionEnd,
    });
    if (!res.handled) return;
    // Consumed keys must not reach the window-level shortcuts (a vim 'p' would
    // otherwise also trigger Ctrl+P preview if a modifier leaked through).
    e.preventDefault();
    e.stopPropagation();
    if (res.mode) {
      // The engine reports transitions — the host applies them to both the
      // engine itself (handleKey branches on it) and the badge store.
      vim.mode = res.mode;
      vimEditorMode.set(res.mode);
    }
    if (res.action === 'undo') {
      onUndo();
      return;
    }
    if (res.action === 'redo') {
      onRedo();
      return;
    }
    if (res.edit) {
      const caret = res.edit.caret;
      applyVisibleValue(res.edit.text);
      tick().then(() => {
        textareaEl?.setSelectionRange(caret, caret);
        vimCaret = caret;
      });
    } else if (res.caret !== undefined) {
      textareaEl.setSelectionRange(res.caret, res.caret);
      vimCaret = res.caret;
    } else {
      syncVimCaret();
    }
  }

  function escapeHtml(s: string): string {
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  // Block-caret overlay for NORMAL mode: a transparent mirror of the text with
  // a highlighted span at the caret offset. It renders in a layer stacked
  // between the syntax backdrop and the (transparent-text) textarea, sharing
  // their exact box model so the block lands on the character under the caret.
  const vimCaretHtml = $derived(
    (() => {
      const text = visibleEditorContent;
      const pos = Math.min(Math.max(0, vimCaret), text.length);
      const at = text[pos];
      // Normal char → the span *is* that char (layout identical). Newline or
      // EOF → a space-shaped block that doesn't consume the line break.
      const consume = at !== undefined && at !== '\n';
      const marked = `<span class="vim-block">${consume ? escapeHtml(at as string) : ' '}</span>`;
      let html = escapeHtml(text.slice(0, pos)) + marked + escapeHtml(text.slice(consume ? pos + 1 : pos));
      if (html.endsWith('\n')) html += '<br/>';
      return html;
    })()
  );

  // ── `[[` wikilink + `/` slash-command suggestions (#2557) ──────────────────
  // `refreshSuggest` re-detects the trigger under the caret on every input /
  // caret move; the popup follows the caret via a textarea-coords mirror.
  // `suggestSuppressed` keeps Escape-closed menus from reopening on the next
  // keyup — any new input clears it.
  interface RawSuggest extends SuggestTrigger {
    x: number;
    y: number;
    flip: boolean;
  }
  let suggest = $state<RawSuggest | null>(null);
  let suggestIndex = $state(0);
  // Reserved id prefix passed to the menu — lets the textarea point
  // aria-controls / aria-activedescendant at the rendered ids.
  const suggestUid = nextSuggestMenuId();
  let suggestSuppressed = false;
  let notesRequested = false;
  // Bounded scan window for refreshSuggest — comfortably larger than the
  // longest possible trigger (`[[` + MAX_WIKILINK_QUERY = 122 chars).
  const TRIGGER_SCAN_WINDOW = 256;

  const suggestItems = $derived<SuggestMenuItem[]>(buildSuggestItems(suggest));

  $effect(() => {
    // Keep the highlight inside the (recomputed) list bounds.
    if (suggestIndex > suggestItems.length - 1) {
      suggestIndex = Math.max(0, suggestItems.length - 1);
    }
  });

  function buildSuggestItems(s: RawSuggest | null): SuggestMenuItem[] {
    if (!s) return [];
    if (s.kind === 'wikilink') {
      const target = s.target ?? '';
      const rows: SuggestMenuItem[] = filterNoteSuggestions($notesStore, target, 8).map(
        (n) => ({
          id: `note-${n.noteId}`,
          label: n.title,
          hint: n.hint,
          icon: FileText,
          payload: { type: 'note' as const, title: n.title },
        })
      );
      const clean = target.trim();
      if (clean) {
        rows.push({
          id: 'create-note',
          label: $t('noteEditor.suggestCreate', { values: { title: clean } }),
          action: true,
          payload: { type: 'create' as const, title: clean },
        });
      }
      return rows;
    }
    return filterSlashCommands(getSlashCommands(), s.query, (c) => $t(c.labelKey)).map(
      (c) => ({
        id: `cmd-${c.id}`,
        label: $t(c.labelKey),
        icon: c.icon,
        payload: { type: 'command' as const, cmd: c },
      })
    );
  }

  function refreshSuggest(resetSuppression = false) {
    if (resetSuppression) suggestSuppressed = false;
    if (!textareaEl || document.activeElement !== textareaEl || suggestSuppressed) {
      suggest = null;
      return;
    }
    const pos = textareaEl.selectionStart;
    if (textareaEl.selectionEnd !== pos) {
      suggest = null;
      return;
    }
    // Trigger detection only needs the text just before the caret: the
    // wikilink/slash regexes are end-anchored and bounded by
    // MAX_WIKILINK_QUERY / MAX_SLASH_QUERY (editorSuggest.ts), so the last
    // ~256 chars always contain a live trigger. Copying the whole buffer
    // prefix was O(note size) on every input/keyup/click (#2685). `from`
    // comes back window-relative and is rebased onto the buffer below.
    const start = Math.max(0, pos - TRIGGER_SCAN_WINDOW);
    const before = textareaEl.value.slice(start, pos);
    const t = detectEditorTrigger(before);
    if (!t) {
      suggest = null;
      return;
    }
    // A '/' at the window's left edge is a real line start only when the
    // char just outside the window is a newline — otherwise the truncated
    // prefix would fake a mid-line slash trigger.
    if (
      start > 0 &&
      t.kind === 'slash' &&
      t.from === 0 &&
      textareaEl.value[start - 1] !== '\n'
    ) {
      suggest = null;
      return;
    }
    const from = start + t.from;
    if (t.kind === 'wikilink' && !notesRequested) {
      notesRequested = true;
      if ($notesStore.length === 0) void loadNotes();
    }
    const c = textareaCaretCoords(textareaEl, from);
    const y = c.top + c.lineHeight + 4;
    suggest = {
      ...t,
      from,
      // Same 8px left floor as the WYSIWYG twin — without it the fixed menu
      // slides off-screen left on viewports narrower than ~330px (#2685).
      x: Math.max(8, Math.min(c.left, window.innerWidth - 330)),
      y,
      flip: y + 260 > window.innerHeight,
    };
  }

  /**
   * Popup keyboard nav — runs before the vim engine so arrows/Enter steer the
   * menu, and before window-level handlers (stopPropagation keeps Escape from
   * toggling zen mode while the menu is open).
   */
  function handleSuggestNav(e: KeyboardEvent): boolean {
    if (!suggest) return false;
    const n = suggestItems.length;
    switch (e.key) {
      case 'ArrowDown':
        if (n) suggestIndex = (suggestIndex + 1) % n;
        break;
      case 'ArrowUp':
        if (n) suggestIndex = (suggestIndex - 1 + n) % n;
        break;
      case 'Enter':
      case 'Tab':
        // No rows (all-filtered-out menu): let Enter/Tab behave normally
        // instead of swallowing a key the user didn't mean for the popup.
        if (!n) return false;
        void acceptSuggest(suggestItems[suggestIndex]);
        break;
      case 'Escape':
        suggest = null;
        suggestSuppressed = true;
        break;
      default:
        return false;
    }
    e.preventDefault();
    e.stopPropagation();
    return true;
  }

  function handleRawKeydown(e: KeyboardEvent) {
    if (handleSuggestNav(e)) return;
    handleVimKeydown(e);
  }

  async function acceptSuggest(item: SuggestMenuItem) {
    if (!textareaEl || !suggest) return;
    const s = suggest;
    const caret = textareaEl.selectionStart;
    suggest = null;
    suggestIndex = 0;

    if (s.kind === 'wikilink') {
      const payload = item.payload as { type: 'note' | 'create'; title: string };
      const link = buildWikilink(payload.title, s.alias);
      const res = insertTextAt(visibleEditorContent, s.from, caret, link);
      applyVisibleValue(res.content);
      await tick();
      textareaEl?.focus();
      textareaEl?.setSelectionRange(res.caret, res.caret);
      if (payload.type === 'create') {
        // Create-on-missing-target (Obsidian parity): the link is already in
        // the buffer; the note lands in the store — and autosave of THIS
        // note is already scheduled by applyVisibleValue.
        const created = await createNote(payload.title, '', []);
        if (!created) {
          showNotification($t('noteEditor.suggestCreateFailed'), 'error');
        }
      }
      return;
    }

    const { cmd } = item.payload as { type: 'command'; cmd: SlashCommand };
    const md = await resolveSlashMarkdown(cmd);
    const res = insertTextAt(visibleEditorContent, s.from, caret, md);
    applyVisibleValue(res.content);
    await tick();
    textareaEl?.focus();
    textareaEl?.setSelectionRange(res.caret, res.caret);
  }

  // The WYSIWYG editor never receives the frontmatter block: marked parses
  // `---` as setext/`<hr>` and turndown can't emit YAML back, so a round-trip
  // would corrupt it. It's re-attached on every change instead — regardless
  // of the showFrontmatter preference (#1304).
  const wysiwygContent = $derived(
    visibleEditorContent.replace(/^---\r?\n[\s\S]*?\r?\n---[\r\n]*/, '')
  );

  function handleWysiwygChange(md: string) {
    scheduleSnapshot();
    content = recomposeHiddenSlices(md, {
      tagsLine: $hideTagsLine && tags.length > 0 ? currentTagsLine : '',
      frontmatter: rawFrontmatter,
    });
    // Once Yjs collaboration has synced for this note, the Y.Doc owns content
    // persistence (and buffers offline edits for CRDT merge on reconnect);
    // firing REST content autosave would clear note.crdt_state and duplicate
    // or clobber concurrent edits (#771).
    if (!isCollabLive && !hasCollabSynced) {
      onContentChange();
    }
  }

  // Preview task-checkbox toggles (#2619): the preview hands back the full
  // updated visible buffer, so this reuses the exact write-back path of
  // typing — same hidden-slice recompose as applyVisibleValue — with the
  // collab guard from handleWysiwygChange (a live Y.Doc owns content).
  function handleTaskToggle(newVisible: string) {
    scheduleSnapshot();
    content = recomposeHiddenSlices(newVisible, {
      tagsLine: $hideTagsLine && tags.length > 0 ? currentTagsLine : '',
      frontmatter: !$showFrontmatter ? rawFrontmatter : '',
    });
    scheduleTagSync();
    if (!isCollabLive && !hasCollabSynced) {
      onContentChange();
    }
  }

  // Editor syntax highlight: update on the next animation frame instead of the
  // 300ms debounce. rAF coalesces multiple keystrokes into a single ~16ms
  // render, so typed characters are styled immediately without re-running the
  // regex highlighter more than once per frame (#703). On very large notes the
  // regex pass is too heavy for a per-frame budget, so it trails at 250ms
  // instead — typing stays responsive and highlighting catches up on a pause
  // (#1311).
  const HIGHLIGHT_DEBOUNCE_THRESHOLD = 50_000; // chars
  let editorHighlightedHtml = $state('');
  let highlightRaf: ReturnType<typeof requestAnimationFrame> | null = null;
  let highlightTimer: ReturnType<typeof setTimeout> | null = null;

  $effect(() => {
    const current = visibleEditorContent;
    if (highlightTimer !== null) {
      clearTimeout(highlightTimer);
      highlightTimer = null;
    }
    if (current.length > HIGHLIGHT_DEBOUNCE_THRESHOLD) {
      highlightTimer = setTimeout(() => {
        editorHighlightedHtml = highlightMarkdown(current);
        highlightTimer = null;
      }, 250);
    } else if (typeof requestAnimationFrame === 'function') {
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
    if (highlightTimer !== null) clearTimeout(highlightTimer);
    if (tagSyncTimer) clearTimeout(tagSyncTimer);
    syncTagsFromContent();
  });
</script>

<!-- Content area — typography prefs travel as CSS vars so the raw stack
     (textarea, syntax backdrop, vim-caret mirror, gutter) and the WYSIWYG
     pane all pick changes up without a reload (#2555). -->
<div
  class={['content-area', { typewriter: $editorPrefs.typewriterMode }]}
  style="--editor-font-family: {FONT_STACKS[$editorPrefs.fontFamily]}; --editor-font-size: {$editorPrefs.fontSize}px; --editor-tab-size: {$editorPrefs.tabSize};"
>
  {#if previewMode}
    <NoteEditorPreview
      {visibleEditorContent}
      {tags}
      {backlinks}
      {similarNotes}
      bind:previewMode
      onTaskToggle={readOnly ? undefined : handleTaskToggle}
    />
  {/if}
  {#if wysiwygMode}
    <div class={['wysiwyg-host', { hidden: previewMode, typewriter: $editorPrefs.typewriterMode }]}>
      <WysiwygEditor
        bind:this={wysiwygRef}
        {noteId}
        {collabEnabled}
        {shareToken}
        {readOnly}
        {onCollaboratorsChange}
        onCollabStatusChange={handleCollabStatusChange}
        content={wysiwygContent}
        placeholder={$t('noteEditor.visualPlaceholder')}
        onContentChange={handleWysiwygChange}
        onSave={handleSave}
      />
    </div>
  {:else if !previewMode}
    <div
      class={[
        'editor-container',
        { 'no-gutter': !$editorPrefs.lineNumbers, 'no-wrap': !$editorPrefs.wordWrap },
      ]}
    >
      {#if $editorPrefs.typewriterMode}
        <!-- Readable column backdrop — margins stay on the dimmed container
             background; edges get the standard panel hairline (#2555). -->
        <div class="type-column" aria-hidden="true"></div>
      {/if}
      {#if $editorPrefs.lineNumbers}
        <div class="line-gutter" bind:this={lineGutterEl} aria-hidden="true">
          <pre class="line-numbers">{lineNumbersText}</pre>
        </div>
      {/if}
      <div class="backdrop" bind:this={backdropEl} aria-hidden="true">
        <!-- eslint-disable-next-line svelte/no-at-html-tags -- sanitized upstream (DOMPurify/escapeHtml) -->
        <div class="highlights">{@html editorHighlightedHtml}</div>
      </div>
      {#if vimActive && $vimEditorMode === 'normal'}
        <div class="vim-caret-layer" bind:this={vimCaretEl} aria-hidden="true">
          <!-- eslint-disable-next-line svelte/no-at-html-tags -- sanitized upstream (DOMPurify/escapeHtml) -->
          <div class="vim-caret-text">{@html vimCaretHtml}</div>
        </div>
      {/if}
      <textarea
        class={['content-textarea', { 'vim-normal': vimActive && $vimEditorMode === 'normal' }]}
        bind:this={textareaEl}
        value={visibleEditorContent}
        oninput={updateVisibleContent}
        onpaste={handlePaste}
        ondragover={handleDragOver}
        ondrop={handleDrop}
        onkeydown={handleRawKeydown}
        onclick={() => {
          syncVimCaret();
          refreshSuggest(true);
        }}
        onkeyup={() => {
          syncVimCaret();
          refreshSuggest();
        }}
        onscroll={() => {
          syncScroll();
          // Recomputing the caret mirror per scroll tick is wasteful — close.
          suggest = null;
        }}
        onblur={() => (suggest = null)}
        placeholder={$t('noteEditor.markdownPlaceholder')}
        aria-label={$t('noteEditor.contentLabel')}
        role="combobox"
        aria-autocomplete="list"
        aria-haspopup="listbox"
        aria-expanded={suggest ? 'true' : 'false'}
        aria-controls={suggest ? `${suggestUid}-list` : undefined}
        aria-activedescendant={suggest && suggestItems.length > 0 ? `${suggestUid}-opt-${suggestIndex}` : undefined}
        spellcheck={$editorPrefs.spellcheck}></textarea>
      {#if suggest}
        <EditorSuggestMenu
          uid={suggestUid}
          items={suggestItems}
          activeIndex={suggestIndex}
          x={suggest.x}
          y={suggest.y}
          flip={suggest.flip}
          ariaLabel={suggest.kind === 'wikilink'
            ? $t('noteEditor.suggestNotesLabel')
            : $t('noteEditor.suggestCommandsLabel')}
          emptyLabel={suggest.kind === 'wikilink'
            ? $t('noteEditor.suggestNoNotes')
            : $t('noteEditor.suggestNoCommands')}
          onSelect={(item) => void acceptSuggest(item)}
          onHoverIndex={(i) => (suggestIndex = i)}
        />
      {/if}
    </div>
  {/if}
</div>

<style>
  /* ── Content ── */
  .content-area {
    flex: 1;
    overflow: hidden;
    display: flex;
  }

  .wysiwyg-host {
    flex: 1;
    display: flex;
    min-width: 0;
    min-height: 0;
  }

  .wysiwyg-host.hidden {
    display: none;
  }

  /* Typography + layout prefs (#2555) travel as custom properties —
     `--epad-l/--epad-r` hold the text padding (gutter-aware, typewriter-
     aware), `--egutter-l` the gutter's left edge. The class modifiers
     `.no-gutter` / `.no-wrap` / `.typewriter` (the last lives on
     `.content-area` so the WYSIWYG pane gets the column too) recompute them;
     font/tab vars are set inline on `.content-area`. */
  .editor-container {
    --epad-l: 60px;
    --epad-r: 24px;
    --egutter-l: 0px;
    --ecol-w: 68ch;
    position: relative;
    flex: 1;
    width: 100%;
    height: 100%;
    overflow: hidden;
  }

  .editor-container.no-gutter {
    --epad-l: 24px;
  }

  /* Word wrap off — hard lines with horizontal scrolling instead of soft
     wrapping. The syntax backdrop and vim-caret mirror must keep the exact
     same layout so the highlight stays aligned under the transparent text. */
  .editor-container.no-wrap .highlights,
  .editor-container.no-wrap .vim-caret-text,
  .editor-container.no-wrap .content-textarea {
    white-space: pre;
    word-wrap: normal;
    overflow-x: auto;
  }

  .line-gutter {
    position: absolute;
    top: 0;
    left: var(--egutter-l);
    width: 44px;
    height: 100%;
    padding: 24px 0;
    background: var(--surface);
    border-right: 1px solid var(--border-light, var(--border));
    font-family: var(--editor-font-family, var(--font-mono));
    /* Same font-size as the text so number rows can never drift out of
       alignment with content lines on long notes. */
    font-size: var(--editor-font-size, 14px);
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
    padding: 24px var(--epad-r) 24px var(--epad-l);
    font-family: var(--editor-font-family, var(--font-mono));
    font-size: var(--editor-font-size, 14px);
    line-height: 1.7;
    white-space: pre-wrap;
    word-wrap: break-word;
    color: var(--text-primary);
    tab-size: var(--editor-tab-size, 2);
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
    padding: 24px var(--epad-r) 24px var(--epad-l);
    font-size: var(--editor-font-size, 14px);
    font-family: var(--editor-font-family, var(--font-mono));
    line-height: 1.7;
    color: transparent;
    caret-color: var(--text-primary);
    white-space: pre-wrap;
    word-wrap: break-word;
    tab-size: var(--editor-tab-size, 2);
    overflow-y: auto;
  }
  .content-textarea::placeholder {
    color: var(--text-muted);
  }

  /* Vim NORMAL mode: the native line caret is hidden and replaced by the
     .vim-block span painted in .vim-caret-layer below. */
  .content-textarea.vim-normal {
    caret-color: transparent;
  }

  /* Same box model as .backdrop/.highlights so the block lands exactly on the
     character under the caret. Text is transparent — only .vim-block shows. */
  .vim-caret-layer {
    position: absolute;
    top: 0;
    left: 0;
    width: 100%;
    height: 100%;
    overflow: hidden;
    pointer-events: none;
  }

  .vim-caret-text {
    padding: 24px var(--epad-r) 24px var(--epad-l);
    font-family: var(--editor-font-family, var(--font-mono));
    font-size: var(--editor-font-size, 14px);
    line-height: 1.7;
    white-space: pre-wrap;
    word-wrap: break-word;
    color: transparent;
    tab-size: var(--editor-tab-size, 2);
  }

  .vim-caret-layer :global(.vim-block) {
    background: var(--xp, var(--accent));
    color: var(--xp-contrast-text, var(--bg));
    border-radius: 1px;
  }

  @media (prefers-reduced-motion: no-preference) {
    .vim-caret-layer :global(.vim-block) {
      animation: vim-caret-blink 1.1s steps(1) infinite;
    }
  }

  @keyframes vim-caret-blink {
    0%,
    55% {
      opacity: 1;
    }
    56%,
    100% {
      opacity: 0;
    }
  }

  /* Style selection to be visible over transparent text */
  .content-textarea::selection {
    background: color-mix(in srgb, var(--xp) 30%, transparent);
    color: transparent;
  }

  /* ── Typewriter / readable line length (#2555) ──────────────────────────
     `.typewriter` lives on `.content-area` so both surfaces get it. The text
     column centers inside a `--ecol-w`-wide readable band: once the natural
     half-margin beats the classic padding, `--epad-*` follow it; the gutter
     slides along at the column's left edge. Margins keep the dimmed
     container background — `.type-column` paints the column's surface. The
     max() clamps collapse the whole layout back to the classic metrics on
     narrow panes. */
  .content-area.typewriter .editor-container {
    --epad-l: max(60px, calc(50% - var(--ecol-w) / 2));
    --epad-r: max(24px, calc(50% - var(--ecol-w) / 2));
    --egutter-l: calc(var(--epad-l) - 60px);
    background: color-mix(in srgb, var(--bg) 60%, var(--surface));
  }
  .content-area.typewriter .editor-container.no-gutter {
    --epad-l: max(24px, calc(50% - var(--ecol-w) / 2));
  }
  .editor-container .type-column {
    position: absolute;
    top: 0;
    bottom: 0;
    /* Column covers the gutter band too (60px = gutter + text gap). */
    left: calc(var(--epad-l) - 60px);
    right: var(--epad-r);
    background: var(--surface);
    border-left: 1px solid var(--border);
    border-right: 1px solid var(--border);
    pointer-events: none;
  }
  .content-area.typewriter .editor-container.no-gutter .type-column {
    left: var(--epad-l);
  }
  .content-area.typewriter .line-gutter {
    border-right: none;
  }

  /* WYSIWYG side — same centered column + dimmed margins on the prose host.
     The constraint wraps the whole `.wysiwyg-editor` root so the column's
     surface box spans the full height, not just the prose's min-height. */
  .wysiwyg-host.typewriter {
    background: color-mix(in srgb, var(--bg) 60%, var(--surface));
  }
  .wysiwyg-host.typewriter :global(.wysiwyg-editor) {
    width: 100%;
    max-width: var(--ecol-w, 68ch);
    margin: 0 auto;
    background: var(--surface);
    border-left: 1px solid var(--border);
    border-right: 1px solid var(--border);
  }

  /* Padding swap on the typewriter toggle animates only when the user has
     not asked for reduced motion (matches the vim-caret blink gating). */
  @media (prefers-reduced-motion: no-preference) {
    .content-textarea,
    .highlights,
    .vim-caret-text,
    .line-gutter {
      transition: padding var(--t-normal);
    }
  }

  /* The editor is borderless by design — keep a subtle keyboard-focus cue. */
  .content-textarea:focus-visible {
    outline: 2px solid color-mix(in srgb, var(--xp) 60%, transparent);
    outline-offset: -2px;
  }
</style>
