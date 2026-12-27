<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { Editor } from '@tiptap/core';
  import StarterKit from '@tiptap/starter-kit';
  import { TableKit } from '@tiptap/extension-table';
  import Link from '@tiptap/extension-link';
  import Placeholder from '@tiptap/extension-placeholder';
  import { marked } from 'marked';
  import TurndownService from 'turndown';
  import { gfm as turndownGfm } from 'turndown-plugin-gfm';
  import DOMPurify from 'dompurify';
  import { authorizeUploadUrls, stripUploadAuth } from '$lib/utils/markdown';
  import { isAllowedLinkUrl } from '$lib/utils/markdownFormat';

  interface Props {
    content: string;
    placeholder?: string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onContentChange?: (markdown: string) => void;
    onSave?: () => void;
  }

  const { content = '', placeholder = 'Escribe algo...', onContentChange, onSave }: Props = $props();

  let editor: Editor | null = null;
  let editorElement: HTMLElement | null = null;

  // ── Debounced markdown mirror ──────────────────────────────────────────────
  // Turndown walks the whole document HTML→markdown; running it on every
  // keystroke made typing stutter on long notes (the editor DOM itself updates
  // natively and instantly via TipTap). The markdown mirror (`content` prop →
  // autosave, tags, drafts) now trails typing by at most one debounce window.
  // No edit is ever lost: flushMirror() forces the pending conversion before a
  // save (Ctrl+S) and before teardown, and an external content change cancels
  // it so a stale mirror can't clobber incoming content.
  const MIRROR_DEBOUNCE_MS = 150;
  let mirrorTimer: ReturnType<typeof setTimeout> | null = null;
  let mirrorPending = false;
  let lastMirroredMd: string | null = null;

  function flushMirror() {
    if (mirrorTimer !== null) {
      clearTimeout(mirrorTimer);
      mirrorTimer = null;
    }
    if (!mirrorPending || !editor) return;
    mirrorPending = false;
    const md = htmlToMarkdown(editor.getHTML());
    lastMirroredMd = md;
    // Mirror unchanged (e.g. typed-and-undone within the window): nothing is
    // dispatched, so the self-flag below must not be set — otherwise a later
    // external change would be skipped as "self-inflicted" and never applied.
    if (md === content) return;
    // Mark the next `content` prop change as self-inflicted so the sync
    // effect skips the redundant HTML→markdown compare (#1311).
    syncFromEditor = true;
    onContentChange?.(md);
  }

  function scheduleMirror() {
    mirrorPending = true;
    if (mirrorTimer !== null) clearTimeout(mirrorTimer);
    mirrorTimer = setTimeout(() => {
      mirrorTimer = null;
      flushMirror();
    }, MIRROR_DEBOUNCE_MS);
  }

  const turndown = new TurndownService({
    headingStyle: 'atx',
    codeBlockStyle: 'fenced',
    bulletListMarker: '-',
  });
  // GFM rules keep the markdown mirror faithful: without them turndown
  // flattens tables to plain text and drops task-list checkbox states, so
  // editing a note with tables in Visual mode would destroy them on save.
  turndown.use(turndownGfm);

  // Convert markdown → HTML for TipTap. Upload URLs get the session JWT as
  // ?token= so auth-gated /uploads files render inside <img> (#1279); the
  // token lives only in the editor document, never in saved markdown.
  function markdownToHtml(md: string): string {
    if (!md.trim()) return '';
    const html = marked.parse(md, { gfm: true, breaks: true });
    return authorizeUploadUrls(DOMPurify.sanitize(String(html)));
  }

  // Convert TipTap HTML → markdown. stripUploadAuth removes the ?token=
  // injected above so the JWT can't round-trip into note content (#1279).
  function htmlToMarkdown(html: string): string {
    return turndown.turndown(stripUploadAuth(html));
  }

  onMount(() => {
    if (!editorElement) return;

    editor = new Editor({
      element: editorElement,
      extensions: [
        // StarterKit keeps its default CodeBlock: fenced code blocks must
        // render in Visual mode and survive the mirror round-trip (the
        // turndown `codeBlockStyle: 'fenced'` above serializes them back).
        StarterKit,
        // GFM tables (Table/Row/Cell/Header) — marked renders `| … |` to
        // <table>, TableKit parses it, and the gfm turndown rules write it
        // back, so tables round-trip instead of being flattened on edit.
        TableKit,
        Link.configure({
          openOnClick: false,
          HTMLAttributes: { class: 'tiptap-link' },
          // Scheme allowlist (#1331): enforced on setLink/toggleLink, paste,
          // autolink, and parseHTML — so javascript:/data: hrefs never enter
          // the editor DOM, while http(s)/mailto/relative links still work.
          isAllowedUri: (url, ctx) => ctx.defaultValidate(url) && isAllowedLinkUrl(url),
        }),
        Placeholder.configure({ placeholder }),
      ],
      content: markdownToHtml(content),
      onUpdate: () => {
        // The markdown mirror trails typing by ≤150ms instead of converting
        // the whole document on every keystroke (see flushMirror above).
        scheduleMirror();
      },
      editorProps: {
        attributes: {
          class: 'tiptap-prose',
          spellcheck: 'false',
        },
        handleKeyDown: (_view, event) => {
          if ((event.ctrlKey || event.metaKey) && event.key === 's') {
            event.preventDefault();
            // Flush any pending mirror conversion so the save payload carries
            // the text typed in the last debounce window.
            flushMirror();
            onSave?.();
            return true;
          }
          return false;
        },
      },
    });
    lastMirroredMd = content;
  });

  // Sync external content changes (e.g. note switch). Compare against the
  // cached last mirrored markdown first so external switches don't pay a full
  // Turndown HTML→markdown conversion just to check equality (#1311, #2024).
  let syncFromEditor = false;
  $effect(() => {
    if (editor && content !== undefined) {
      if (syncFromEditor) {
        syncFromEditor = false;
        return;
      }
      // External change (note switch, draft recovery): drop any pending
      // mirror conversion so a stale markdown snapshot can't clobber the
      // incoming content when its debounce window fires.
      const hadPendingMirror = mirrorPending;
      mirrorPending = false;
      if (mirrorTimer !== null) {
        clearTimeout(mirrorTimer);
        mirrorTimer = null;
      }
      if (!hadPendingMirror && lastMirroredMd !== null) {
        if (content === lastMirroredMd) return;
        editor.commands.setContent(markdownToHtml(content), { emitUpdate: false });
        lastMirroredMd = content;
        return;
      }
      const currentMd = htmlToMarkdown(editor.getHTML());
      if (currentMd !== content) {
        editor.commands.setContent(markdownToHtml(content), { emitUpdate: false });
      }
      lastMirroredMd = content;
    }
  });

  onDestroy(() => {
    // Best-effort: mirror any edits made in the last debounce window so the
    // parent's draft/autosave (which reads `content`) sees them.
    flushMirror();
    editor?.destroy();
    editor = null;
    lastMirroredMd = null;
  });

  // Toolbar actions
  export function toggleBold() {
    editor?.chain().focus().toggleBold().run();
  }
  export function toggleItalic() {
    editor?.chain().focus().toggleItalic().run();
  }
  export function toggleStrike() {
    editor?.chain().focus().toggleStrike().run();
  }
  export function toggleH1() {
    editor?.chain().focus().toggleHeading({ level: 1 }).run();
  }
  export function toggleH2() {
    editor?.chain().focus().toggleHeading({ level: 2 }).run();
  }
  export function toggleH3() {
    editor?.chain().focus().toggleHeading({ level: 3 }).run();
  }
  export function toggleBulletList() {
    editor?.chain().focus().toggleBulletList().run();
  }
  export function toggleOrderedList() {
    editor?.chain().focus().toggleOrderedList().run();
  }
  export function toggleBlockquote() {
    editor?.chain().focus().toggleBlockquote().run();
  }
  export function toggleCodeBlock() {
    editor?.chain().focus().toggleCodeBlock().run();
  }
  export function setLink(url: string) {
    if (url === '') {
      editor?.chain().focus().unsetLink().run();
    } else if (isAllowedLinkUrl(url)) {
      // Rejected URLs (javascript:, data:, etc.) are dropped silently (#1331).
      editor?.chain().focus().setLink({ href: url.trim() }).run();
    }
  }
  export function insertContent(text: string) {
    const html = markdownToHtml(text);
    editor?.chain().focus().insertContent(html).run();
  }
</script>

<div bind:this={editorElement} class="wysiwyg-editor"></div>

<style>
  :global(.wysiwyg-editor .tiptap-prose:focus-visible) {
    outline: 2px solid var(--xp);
    outline-offset: -2px;
  }
  :global(.wysiwyg-editor .tiptap-prose) {
    outline: none;
    min-height: 300px;
    padding: 16px 20px;
    font-size: 14px;
    line-height: 1.7;
    color: var(--text-primary);
  }

  :global(.wysiwyg-editor .tiptap-prose:empty::before) {
    content: attr(data-placeholder);
    color: var(--text-muted);
    pointer-events: none;
    float: left;
    height: 0;
  }

  :global(.wysiwyg-editor .tiptap-prose h1) {
    font-size: 1.5em;
    font-weight: 700;
    margin: 0.8em 0 0.4em;
    color: var(--md-h1, var(--xp));
  }

  :global(.wysiwyg-editor .tiptap-prose h2) {
    font-size: 1.3em;
    font-weight: 600;
    margin: 0.7em 0 0.3em;
    color: var(--md-h2, var(--xp));
  }

  :global(.wysiwyg-editor .tiptap-prose h3) {
    font-size: 1.15em;
    font-weight: 600;
    margin: 0.6em 0 0.3em;
    color: var(--md-h3, var(--xp));
  }

  :global(.wysiwyg-editor .tiptap-prose p) {
    margin: 0.4em 0;
  }

  :global(.wysiwyg-editor .tiptap-prose ul),
  :global(.wysiwyg-editor .tiptap-prose ol) {
    padding-left: 1.5em;
    margin: 0.4em 0;
  }

  :global(.wysiwyg-editor .tiptap-prose ul) {
    list-style: disc;
  }

  :global(.wysiwyg-editor .tiptap-prose ol) {
    list-style: decimal;
  }

  :global(.wysiwyg-editor .tiptap-prose ul[data-type='taskList']) {
    list-style: none;
    padding-left: 0;
  }

  :global(.wysiwyg-editor .tiptap-prose ul[data-type='taskList'] li) {
    display: flex;
    align-items: flex-start;
    gap: 8px;
  }

  :global(.wysiwyg-editor .tiptap-prose ul[data-type='taskList'] li > label) {
    flex-shrink: 0;
    user-select: none;
  }

  :global(.wysiwyg-editor .tiptap-prose blockquote) {
    border-left: 3px solid var(--border);
    padding-left: 12px;
    margin: 0.6em 0;
    color: var(--text-secondary);
    font-style: italic;
  }

  :global(.wysiwyg-editor .tiptap-prose pre) {
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 12px 16px;
    overflow-x: auto;
    font-family: var(--font-mono);
    font-size: 13px;
    margin: 0.6em 0;
  }

  :global(.wysiwyg-editor .tiptap-prose code) {
    background: var(--elevated);
    border-radius: 3px;
    padding: 0 4px;
    font-family: var(--font-mono);
    font-size: 0.9em;
    color: var(--md-h1, var(--xp));
  }

  :global(.wysiwyg-editor .tiptap-prose pre code) {
    background: none;
    padding: 0;
  }

  :global(.wysiwyg-editor .tiptap-prose table) {
    border-collapse: collapse;
    width: 100%;
    margin: 0.6em 0;
    font-size: 0.95em;
  }
  :global(.wysiwyg-editor .tiptap-prose th),
  :global(.wysiwyg-editor .tiptap-prose td) {
    border: 1px solid var(--border);
    padding: 6px 10px;
    text-align: left;
    vertical-align: top;
  }
  :global(.wysiwyg-editor .tiptap-prose th) {
    background: var(--elevated);
    font-weight: 600;
  }

  :global(.wysiwyg-editor .tiptap-prose a.tiptap-link) {
    color: var(--md-h2, var(--xp));
    text-decoration: underline;
    cursor: pointer;
  }

  :global(.wysiwyg-editor .tiptap-prose img.tiptap-image) {
    max-width: 100%;
    border-radius: var(--r);
    margin: 0.6em 0;
  }

  :global(.wysiwyg-editor .tiptap-prose hr) {
    border: none;
    border-top: 1px solid var(--border);
    margin: 1em 0;
  }

  :global(.wysiwyg-editor .tiptap-prose strong) {
    font-weight: 700;
    color: var(--text-primary);
  }

  :global(.wysiwyg-editor .tiptap-prose em) {
    font-style: italic;
    color: var(--text-secondary);
  }
</style>
