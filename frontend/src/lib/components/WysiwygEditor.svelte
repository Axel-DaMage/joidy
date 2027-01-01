<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { Editor, type AnyExtension } from '@tiptap/core';
  import StarterKit from '@tiptap/starter-kit';
  import { Blockquote } from '@tiptap/extension-blockquote';
  import { TableKit } from '@tiptap/extension-table';
  import { TaskList } from '@tiptap/extension-task-list';
  import { TaskItem } from '@tiptap/extension-task-item';
  import Image from '@tiptap/extension-image';
  import Link from '@tiptap/extension-link';
  import Placeholder from '@tiptap/extension-placeholder';
  import Collaboration from '@tiptap/extension-collaboration';
  import CollaborationCaret from '@tiptap/extension-collaboration-caret';
  import { TextSelection } from '@tiptap/pm/state';
  import * as Y from 'yjs';
  import { WebsocketProvider } from 'y-websocket';
  import { marked } from 'marked';
  import TurndownService from 'turndown';
  import { gfm as turndownGfm } from 'turndown-plugin-gfm';
  import DOMPurify from 'dompurify';
  import { PUBLIC_YJS_PORT, PUBLIC_YJS_URL } from '$app/env/public';
  import { getToken } from '$lib/stores/session';
  import {
    buildLocalCollabUser,
    resolveYjsWsUrl,
    type CollabStatus,
    type CollabUser,
  } from '$lib/utils/collab';
  import {
    authorizeUploadUrls,
    resolveVaultFileUrls,
    restoreCalloutMarkers,
    restoreWikilinks,
    stripUploadAuth,
    stripVaultFileUrls,
    tagCalloutBlockquotes,
  } from '$lib/utils/markdown';
  import { attachmentHtml, uploadAttachment } from '$lib/utils/attachments';
  import { isAllowedLinkUrl } from '$lib/utils/markdownFormat';
  import { editorPrefs } from '$lib/stores/editorPrefs';
  import { showNotification } from '$lib/stores/gamification';
  import { t } from 'svelte-i18n';
  import { get } from 'svelte/store';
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
  import { notes as notesStore, loadNotes, createNote } from '$lib/stores/notes';
  import { VimKeymapExtension } from '$lib/utils/tiptapVim';
  import { FileText } from '$lib/icons';

  interface Props {
    content: string;
    placeholder?: string;
    noteId?: number | null;
    collabEnabled?: boolean;
    shareToken?: string | null;
    /** Server-provided Yjs WS base URL for share-link guests (#771): takes
     *  precedence over PUBLIC_YJS_URL/PUBLIC_YJS_PORT. Owner sessions leave
     *  it unset and keep the env/port resolution. */
    collabWsUrl?: string | null;
    readOnly?: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onContentChange?: (markdown: string) => void;
    onSave?: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCollaboratorsChange?: (users: CollabUser[]) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCollabStatusChange?: (status: CollabStatus) => void;
  }

  const {
    content = '',
    placeholder = '',
    noteId = null,
    collabEnabled = false,
    shareToken = null,
    collabWsUrl = null,
    readOnly = false,
    onContentChange,
    onSave,
    onCollaboratorsChange,
    onCollabStatusChange,
  }: Props = $props();

  let editor: Editor | null = null;
  let editorElement: HTMLElement | null = null;
  let ydoc: Y.Doc | null = null;
  let provider: WebsocketProvider | null = null;
  let activeCollabNoteId: number | null = null;
  let mounted = false;
  // Collab retry timers live at component scope so teardownEditor can cancel
  // them when the editor is re-initialized (note switch) or unmounted (#771).
  let collabGraceTimer: ReturnType<typeof setTimeout> | null = null;
  let collabAuthRetryTimer: ReturnType<typeof setTimeout> | null = null;

  // y-websocket retries dropped sockets with exponential backoff
  // (2^n * 100ms). Cap it at ~10s so a dead server is polled cheaply while
  // still recovering fast after a boot-time blip.
  const COLLAB_MAX_BACKOFF_MS = 10_000;
  // How long to keep retrying before the FIRST sync completes before falling
  // back to local-only editing. Seeding markdown while a reconnect is still
  // possible would merge the seeded paragraphs with the server's copy of the
  // same text as disjoint CRDT items — duplicating the whole document — so
  // the local seed only happens once reconnecting has stopped for good.
  const COLLAB_PRE_SYNC_GRACE_MS = 10_000;
  // After a terminal close (auth-class rejection) retry with freshly read
  // credentials a few times before giving up for the session.
  const COLLAB_AUTH_RETRY_MS = 10_000;
  const COLLAB_MAX_AUTH_RETRIES = 3;
  // Joidy's yjs server closes with 4003 when a share is revoked or expires —
  // terminal like the 4400-4499 range y-websocket reserves for HTTP 4xx.
  const YJS_CLOSE_SHARE_REVOKED = 4003;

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
  let collabReady = true;

  function flushMirror() {
    if (mirrorTimer !== null) {
      clearTimeout(mirrorTimer);
      mirrorTimer = null;
    }
    if (!mirrorPending || !editor || !collabReady) return;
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

  // TipTap task items render as <li data-type="taskItem" data-checked="…">
  // nested inside a checkbox <label> — a shape turndown-plugin-gfm does NOT
  // recognize (it expects the raw <input> as the li's first child), so
  // task lists created via /task would silently degrade to bullets on save
  // without this rule (#2557).
  turndown.addRule('tiptapTaskItem', {
    filter: (node) =>
      (node as HTMLElement).nodeName === 'LI' &&
      (node as HTMLElement).getAttribute('data-type') === 'taskItem',
    replacement: (content, node) => {
      const el = node as HTMLElement;
      const checked = el.getAttribute('data-checked') === 'true';
      const body = content.replace(/\s+$/, '');
      return `- ${checked ? '[x]' : '[ ]'} ${body}\n`;
    },
  });

  // Blockquote carrying the callout marker attributes emitted by
  // tagCalloutBlockquotes: `data-callout` holds the (lowercased) Obsidian
  // type, `data-callout-fold` the collapsed/expanded state (#2528). The
  // document model is unchanged — still a plain blockquote whose `[!type]`
  // marker text turndown serializes back — so this affects only editor
  // styling, never the saved markdown.
  const CalloutBlockquote = Blockquote.extend({
    addAttributes() {
      return {
        ...this.parent?.(),
        'data-callout': {
          default: null,
          parseHTML: (element: HTMLElement) => element.getAttribute('data-callout'),
          renderHTML: (attributes: Record<string, unknown>) =>
            attributes['data-callout'] ? { 'data-callout': attributes['data-callout'] } : {},
        },
        'data-callout-fold': {
          default: null,
          parseHTML: (element: HTMLElement) => element.getAttribute('data-callout-fold'),
          renderHTML: (attributes: Record<string, unknown>) =>
            attributes['data-callout-fold']
              ? { 'data-callout-fold': attributes['data-callout-fold'] }
              : {},
        },
      };
    },
  });

  // Task items parse marked's GFM checkbox markup (`<li><input type=checkbox>`)
  // back into real taskItems so `- [ ]` / `- [x]` round-trips through Visual
  // mode instead of degrading to plain bullets (#2557). Priority 60 sits above
  // TaskItem's own `li[data-type]` rule (51) and ListItem's bare `li`; the
  // getAttrs guard returns false for checkbox-less <li>s, deferring to them.
  const GfmTaskItem = TaskItem.extend({
    parseHTML() {
      return [
        ...(this.parent?.() ?? []),
        {
          tag: 'li',
          priority: 60,
          getAttrs: (element: HTMLElement | string) => {
            const el = element as HTMLElement;
            const first = el.firstElementChild;
            if (!first || first.tagName !== 'INPUT' || first.getAttribute('type') !== 'checkbox') {
              return false;
            }
            return { checked: first.hasAttribute('checked') };
          },
        },
      ];
    },
  });

  // Convert markdown → HTML for TipTap. Upload URLs get the session JWT as
  // ?token= so auth-gated /uploads files render inside <img> (#1279); the
  // token lives only in the editor document, never in saved markdown.
  // tagCalloutBlockquotes marks `> [!type]` quotes for styling — the marker
  // text itself stays in the document so the turndown mirror round-trips
  // the Obsidian syntax verbatim (#2528). Vault-relative references
  // (`![](attachments/x.png)`) resolve to the authenticated /vault/files/
  // route the same way (#2495).
  function markdownToHtml(md: string): string {
    if (!md.trim()) return '';
    const html = marked.parse(md, { gfm: true, breaks: true });
    return authorizeUploadUrls(
      resolveVaultFileUrls(tagCalloutBlockquotes(DOMPurify.sanitize(String(html))))
    );
  }

  // Convert TipTap HTML → markdown. stripUploadAuth removes the ?token=
  // injected above so the JWT can't round-trip into note content (#1279);
  // restoreCalloutMarkers undoes turndown's \[ \] escaping on `> [!type]`
  // markers, which would otherwise corrupt callouts on save (#2528);
  // restoreWikilinks does the same for literal `[[target]]`/`![[file]]` text,
  // which turndown escapes into dead `\[\[…\]\]` text (#2687);
  // stripVaultFileUrls restores the vault-relative path so the serialized
  // markdown stays portable (#2495).
  function htmlToMarkdown(html: string): string {
    return restoreWikilinks(
      restoreCalloutMarkers(
        turndown.turndown(stripVaultFileUrls(stripUploadAuth(html)))
      )
    );
  }

  // Paste / drag-drop attachments (#2495): files dropped on the visual editor
  // upload into the vault attachments dir and land as <img>/<a> nodes; the
  // markdown mirror keeps the portable vault-relative reference.
  let uploadingAttachment = false;

  async function insertDroppedFiles(files: File[]) {
    if (uploadingAttachment) return;
    uploadingAttachment = true;
    try {
      for (const file of files) {
        const result = await uploadAttachment(file);
        editor?.chain().focus().insertContent(attachmentHtml(result)).run();
      }
      const allImages = files.every((f) => f.type.startsWith('image/'));
      showNotification(
        get(t)(allImages ? 'noteEditor.imageUploaded' : 'noteEditor.fileUploaded'),
        'success'
      );
    } catch (e) {
      showNotification(
        e instanceof Error ? e.message : get(t)('noteEditor.uploadError'),
        'error'
      );
    } finally {
      uploadingAttachment = false;
    }
  }

  // ── `[[` wikilink + `/` slash-command suggestions (#2557) ──────────────────
  // The trigger detector is shared with the raw textarea (editorSuggest.ts);
  // here "text before caret" is the textblock prefix and `from` becomes a
  // ProseMirror position via $from.start(). The menu is positioned with
  // view.coordsAtPos — the same geometry the vim motions use.
  interface RichSuggest extends SuggestTrigger {
    x: number;
    y: number;
    flip: boolean;
  }
  let suggest = $state<RichSuggest | null>(null);
  let suggestIndex = $state(0);
  // Reserved id prefix passed to the menu — lets the contenteditable point
  // aria-controls / aria-activedescendant at the rendered ids.
  const suggestUid = nextSuggestMenuId();
  // Escape closes the menu and keeps it closed while the same trigger text
  // sits under the caret; any document change re-arms detection.
  let suggestSuppressed = false;
  let notesRequested = false;

  const suggestItems = $derived<SuggestMenuItem[]>(buildSuggestItems(suggest));

  $effect(() => {
    if (suggestIndex > suggestItems.length - 1) {
      suggestIndex = Math.max(0, suggestItems.length - 1);
    }
  });

  function buildSuggestItems(s: RichSuggest | null): SuggestMenuItem[] {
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

  function refreshSuggest() {
    if (!editor || !editor.isEditable || suggestSuppressed) {
      suggest = null;
      return;
    }
    const sel = editor.state.selection;
    if (!(sel instanceof TextSelection) || !sel.empty) {
      suggest = null;
      return;
    }
    // `head` — sel.$from can't be destructured in .svelte files ($ prefix).
    const head = sel.$from;
    if (head.parent.type.name === 'codeBlock') {
      suggest = null;
      return;
    }
    // Leaf nodes stand in as one U+FFFC char each so string offsets map 1:1
    // onto ProseMirror offsets within the textblock.
    const before = head.parent.textBetween(0, head.parentOffset, '', '￼');
    const t = detectEditorTrigger(before);
    if (!t) {
      suggest = null;
      return;
    }
    const pmFrom = head.start() + t.from;
    if (t.kind === 'wikilink' && !notesRequested) {
      notesRequested = true;
      if ($notesStore.length === 0) void loadNotes();
    }
    try {
      const rect = editor.view.coordsAtPos(pmFrom);
      const y = rect.bottom + 4;
      suggest = {
        ...t,
        from: pmFrom,
        x: Math.max(8, Math.min(rect.left, window.innerWidth - 330)),
        y,
        flip: y + 260 > window.innerHeight,
      };
    } catch {
      suggest = null;
    }
  }

  // DOM-level interception for handled suggest keys (#2557): the
  // editorProps.handleKeyDown path only runs inside ProseMirror's own
  // keydown listener on view.dom, so whether a consumed key keeps
  // propagating depends on that listener having fired first. A dedicated
  // CAPTURE listener on the wrapper is deterministic instead: the menu
  // consumes its keys before the event reaches ProseMirror, and
  // stopPropagation guarantees window-level <svelte:window> handlers (e.g.
  // NoteEditor's Escape → exit zen mode) never observe a handled key.
  function handleEditorKeydownCapture(event: KeyboardEvent) {
    // Mirror editHandlers.keydown ordering: sync pending DOM mutations into
    // the PM doc before the suggest logic reads selection positions.
    // domObserver is a prosemirror-view internal — present at runtime but
    // absent from the public .d.ts — so narrow to the structural shape used.
    const view = editor?.view as unknown as
      | { domObserver?: { forceFlush(): void } }
      | undefined;
    view?.domObserver?.forceFlush();
    handleSuggestKey(event);
  }

  function handleSuggestKey(event: KeyboardEvent): boolean {
    if (!suggest) return false;
    const n = suggestItems.length;
    switch (event.key) {
      case 'ArrowDown':
        if (n) suggestIndex = (suggestIndex + 1) % n;
        break;
      case 'ArrowUp':
        if (n) suggestIndex = (suggestIndex - 1 + n) % n;
        break;
      case 'Enter':
      case 'Tab':
        // No rows (all-filtered-out menu): let Enter/Tab behave normally.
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
    event.preventDefault();
    event.stopPropagation();
    return true;
  }

  async function acceptSuggest(item: SuggestMenuItem) {
    if (!editor || !suggest) return;
    const s = suggest;
    suggest = null;
    suggestIndex = 0;
    const to = editor.state.selection.from;

    if (s.kind === 'wikilink') {
      const payload = item.payload as { type: 'note' | 'create'; title: string };
      const link = buildWikilink(payload.title, s.alias);
      editor.chain().focus().insertContentAt({ from: s.from, to }, link).run();
      if (payload.type === 'create') {
        // Obsidian parity: the link is already in the document — create the
        // missing note so the wikilink resolves instead of dangling.
        const created = await createNote(payload.title, '', []);
        if (!created) {
          showNotification(get(t)('noteEditor.suggestCreateFailed'), 'error');
        }
      }
      return;
    }

    const { cmd } = item.payload as { type: 'command'; cmd: SlashCommand };
    if (cmd.wysiwyg) {
      // Native action: drop the `/query` text, then run the TipTap command
      // (toggleHeading, insertTable, ...) on the remaining block.
      editor.chain().focus().deleteRange({ from: s.from, to }).run();
      cmd.wysiwyg(editor);
      return;
    }
    const md = await resolveSlashMarkdown(cmd);
    if (!editor || !md) return;
    editor.chain().focus().insertContentAt({ from: s.from, to }, markdownToHtml(md)).run();
  }

  function teardownEditor() {
    flushMirror();
    suggest = null;
    if (collabGraceTimer !== null) {
      clearTimeout(collabGraceTimer);
      collabGraceTimer = null;
    }
    if (collabAuthRetryTimer !== null) {
      clearTimeout(collabAuthRetryTimer);
      collabAuthRetryTimer = null;
    }
    if (provider) {
      provider.destroy();
      provider = null;
    }
    if (ydoc) {
      ydoc.destroy();
      ydoc = null;
    }
    if (editor) {
      editor.destroy();
      editor = null;
    }
    activeCollabNoteId = null;
    lastMirroredMd = null;
    onCollaboratorsChange?.([]);
  }

  function initEditor() {
    if (!editorElement) return;
    teardownEditor();

    const useCollab = Boolean(collabEnabled && noteId !== null && typeof WebSocket !== 'undefined');
    const extensions: AnyExtension[] = [
      // StarterKit keeps its default CodeBlock; disable built-in undoRedo when
      // Yjs Collaboration provides CRDT-aware history. `link: false` in both
      // branches: TipTap v3 StarterKit already registers Link, and the custom
      // Link.configure() below would otherwise collide on the 'link' name.
      useCollab
        ? StarterKit.configure({ undoRedo: false, link: false, blockquote: false })
        : StarterKit.configure({ link: false, blockquote: false }),
      // StarterKit's blockquote is swapped for the attribute-preserving
      // variant above so callout blockquotes keep their type/fold markers
      // through TipTap's parse → render → turndown cycle (#2528).
      CalloutBlockquote,
      TableKit,
      // GFM task lists: `- [ ]`/`- [x]` parse into real taskItems via the
      // GfmTaskItem rule above and serialize back through the custom
      // turndown rule — also what the /task slash command inserts (#2557).
      TaskList,
      GfmTaskItem.configure({ nested: true }),
      // Renders markdown `![](…)` images as document nodes instead of
      // dropping them on HTML parse (#2495); the .tiptap-image class is
      // already styled below.
      Image.configure({ HTMLAttributes: { class: 'tiptap-image' } }),
      Link.configure({
        openOnClick: false,
        HTMLAttributes: { class: 'tiptap-link' },
        isAllowedUri: (url, ctx) => ctx.defaultValidate(url) && isAllowedLinkUrl(url),
      }),
      Placeholder.configure({ placeholder }),
      // Vim NORMAL/INSERT on the visual surface — self-gating on the
      // vimModeEnabled setting and touch devices; passes every key through
      // untouched when off (#2557).
      VimKeymapExtension,
    ];

    if (useCollab && noteId !== null) {
      activeCollabNoteId = noteId;
      ydoc = new Y.Doc();
      const localUser = buildLocalCollabUser(getToken(), shareToken);
      const wsBase = resolveYjsWsUrl(
        PUBLIC_YJS_URL,
        PUBLIC_YJS_PORT,
        typeof window !== 'undefined' ? window.location : { protocol: 'http:', hostname: 'localhost' },
        collabWsUrl
      );

      // Auth material is rebuilt on every retry: y-websocket re-reads both
      // `provider.params` (URL query) and `provider.protocols`
      // (Sec-WebSocket-Protocol offers) each time it opens a socket, so a
      // rotated access token is picked up without rebuilding the provider
      // (rebuilding would also detach the awareness instance
      // CollaborationCaret is bound to).
      //
      // The JWT travels as a `bearer` WebSocket subprotocol — putting it in
      // the URL query leaked it into proxy/server access logs (#2488). Only
      // non-credential metadata stays in the query string.
      const buildCollabParams = (): Record<string, string> => {
        const params: Record<string, string> = {};
        if (shareToken) params.share_token = shareToken;
        params.name = localUser.name;
        return params;
      };
      const buildCollabProtocols = (): string[] => {
        const jwt = getToken();
        return jwt ? ['bearer', jwt] : [];
      };

      // Terminal closes: the server deliberately rejected the connection in
      // a way reconnecting with the same credentials cannot fix — Joidy's
      // yjs closes 4003 when a share is revoked/expired, and 4400-4499 is the
      // y-websocket convention for the HTTP 4xx class. Everything else (a
      // failed 401 upgrade surfaces as 1006 in the browser, refused or
      // dropped sockets) is transient and retried by the provider itself.
      const collabShouldReconnect = (event: CloseEvent) =>
        event.code !== YJS_CLOSE_SHARE_REVOKED && !(event.code >= 4400 && event.code < 4500);

      onCollabStatusChange?.('connecting');
      provider = new WebsocketProvider(wsBase, String(noteId), ydoc, {
        params: buildCollabParams(),
        protocols: buildCollabProtocols(),
        connect: true,
        resyncInterval: 5000,
        maxBackoffTime: COLLAB_MAX_BACKOFF_MS,
        shouldReconnect: collabShouldReconnect,
      });

      const currentProvider = provider;
      const currentYdoc = ydoc;
      let hasSynced = false;
      // Set once local markdown is seeded while offline. Reconnecting
      // afterwards would merge the seeded paragraphs with the server's copy
      // of the same text as disjoint CRDT items — the duplicate-node hazard
      // the old provider.destroy() prevented. Offline seeding therefore
      // permanently stops the provider for this editor session instead.
      let seededOffline = false;
      let authRetries = 0;
      collabReady = false;

      const seedLocalFallback = () => {
        if (collabReady || !editor) return;
        collabReady = true;
        const fragment = currentYdoc.getXmlFragment('default');
        if (fragment.length === 0 && content.trim()) {
          editor.commands.setContent(markdownToHtml(content), { emitUpdate: false });
        } else if (fragment.length > 0) {
          scheduleMirror();
        }
      };

      // Give up live collaboration for this editor session: stop the
      // provider (so no reconnect can collide with a local seed), seed from
      // markdown if the first sync never arrived, and stay visibly offline.
      const goOffline = () => {
        if (collabAuthRetryTimer !== null) {
          clearTimeout(collabAuthRetryTimer);
          collabAuthRetryTimer = null;
        }
        currentProvider.disconnect();
        if (!hasSynced) {
          seededOffline = true;
          seedLocalFallback();
        }
        onCollabStatusChange?.('offline');
      };

      // Transient failures (yjs container still booting, network blip, API
      // restart) must NOT destroy the provider: y-websocket already retries
      // with exponential backoff. The old code destroyed it on the first
      // failure, permanently disabling live sync and collaborator presence
      // until the note was re-opened (#771). Here we only refresh the auth
      // material so the next attempt carries a fresh JWT.
      const onTransientFailure = () => {
        currentProvider.params = buildCollabParams();
        currentProvider.protocols = buildCollabProtocols();
        onCollabStatusChange?.('offline');
      };
      currentProvider.on('connection-error', onTransientFailure);
      currentProvider.on('connection-close', onTransientFailure);

      // Terminal close (see collabShouldReconnect): retrying with the same
      // credentials is pointless, but the session store may have rotated the
      // JWT — schedule a bounded set of reconnect attempts that each re-read
      // the auth material. Pinning `shouldReconnect` to `false` makes every later
      // close emit `closed` too, so each retry is counted exactly once; a
      // successful sync restores the predicate.
      currentProvider.on('closed', () => {
        currentProvider.shouldReconnect = () => false;
        onCollabStatusChange?.('offline');
        if (authRetries >= COLLAB_MAX_AUTH_RETRIES || seededOffline) {
          goOffline();
          return;
        }
        authRetries += 1;
        collabAuthRetryTimer = setTimeout(() => {
          collabAuthRetryTimer = null;
          if (seededOffline) return;
          currentProvider.params = buildCollabParams();
          currentProvider.protocols = buildCollabProtocols();
          currentProvider.connect();
        }, COLLAB_AUTH_RETRY_MS);
      });

      // If the first sync has not arrived after the grace window, drop to
      // local-only editing for this session (see COLLAB_PRE_SYNC_GRACE_MS).
      collabGraceTimer = setTimeout(() => {
        collabGraceTimer = null;
        if (hasSynced || seededOffline) return;
        goOffline();
      }, COLLAB_PRE_SYNC_GRACE_MS);

      currentProvider.on('status', (ev: { status: string }) => {
        if (ev.status === 'connected') {
          onCollabStatusChange?.('live');
        } else if (ev.status === 'connecting') {
          onCollabStatusChange?.(seededOffline ? 'offline' : 'connecting');
        } else {
          onCollabStatusChange?.('offline');
        }
      });

      const emitAwareness = () => {
        const states = currentProvider.awareness.getStates();
        const remoteUsers: CollabUser[] = [];
        states.forEach((state, clientId) => {
          if (clientId === currentProvider.awareness.clientID) return;
          const u = state?.user as Partial<CollabUser> | undefined;
          if (u?.name) {
            remoteUsers.push({
              id: u.id || String(clientId),
              name: u.name,
              color: u.color || '#2f81f7',
              role: u.role,
              clientId,
            });
          }
        });
        onCollaboratorsChange?.(remoteUsers);
      };
      currentProvider.awareness.on('change', emitAwareness);

      // Seed empty Y.Doc from existing markdown ONLY after initial server sync
      // completes so offline/slow connections never create duplicate CRDT nodes
      // that collide with the persisted document on reconnect (#771). This also
      // fires on every resync after an offline period: the merge is safe then
      // because both sides share CRDT history — no reseeding happens.
      currentProvider.on('sync', (isSynced: boolean) => {
        if (!isSynced) return;
        hasSynced = true;
        authRetries = 0;
        // A healthy sync proves the credentials work — restore the
        // terminal-close classification so transient drops auto-reconnect
        // again, and cancel the now-unneeded retry/grace timers.
        currentProvider.shouldReconnect = collabShouldReconnect;
        if (collabAuthRetryTimer !== null) {
          clearTimeout(collabAuthRetryTimer);
          collabAuthRetryTimer = null;
        }
        if (collabGraceTimer !== null) {
          clearTimeout(collabGraceTimer);
          collabGraceTimer = null;
        }
        seedLocalFallback();
      });

      extensions.push(
        Collaboration.configure({ document: currentYdoc }),
        CollaborationCaret.configure({
          provider: currentProvider,
          user: {
            id: localUser.id,
            name: localUser.name,
            color: localUser.color,
          },
        })
      );
    } else {
      collabReady = true;
      onCollabStatusChange?.('disabled');
    }

    editor = new Editor({
      element: editorElement,
      editable: !readOnly,
      extensions,
      content: useCollab ? undefined : markdownToHtml(content),
      onUpdate: () => {
        // The markdown mirror trails typing by ≤150ms instead of converting
        // the whole document on every keystroke (see flushMirror above).
        scheduleMirror();
        // Typing re-arms the [[ / / trigger detection (#2557).
        suggestSuppressed = false;
        refreshSuggest();
      },
      onSelectionUpdate: () => {
        // Caret moves (clicks, arrows) re-evaluate the trigger so the popup
        // follows the caret and closes when it leaves a [[/… token.
        refreshSuggest();
      },
      onBlur: () => {
        suggest = null;
      },
      editorProps: {
        attributes: {
          class: 'tiptap-prose',
          spellcheck: String(get(editorPrefs).spellcheck),
          // Static half of the combobox wiring; the $effect above flips
          // aria-expanded and points controls/activedescendant at the menu.
          'aria-autocomplete': 'list',
          'aria-haspopup': 'listbox',
          'aria-expanded': 'false',
        },
        handleKeyDown: (_view, event) => {
          // Popup nav wins over everything else (direct editor props run
          // before plugin props, so this also precedes the vim keymap).
          // Real DOM keydowns already hit the capture listener on
          // editorElement first — this prop path covers programmatic
          // dispatches that bypass normal DOM propagation.
          if (handleSuggestKey(event)) return true;
          if ((event.ctrlKey || event.metaKey) && event.key === 's') {
            event.preventDefault();
            event.stopPropagation();
            // Flush any pending mirror conversion so the save payload carries
            // the text typed in the last debounce window.
            flushMirror();
            onSave?.();
            return true;
          }
          return false;
        },
        handlePaste: (_view, event) => {
          const files = Array.from(event.clipboardData?.files ?? []);
          if (!files.length) return false;
          event.preventDefault();
          void insertDroppedFiles(files);
          return true;
        },
        handleDrop: (_view, event) => {
          const files = Array.from(event.dataTransfer?.files ?? []);
          if (!files.length) return false;
          event.preventDefault();
          void insertDroppedFiles(files);
          return true;
        },
      },
    });
    lastMirroredMd = content;
  }

  onMount(() => {
    mounted = true;
    initEditor();
    // Capture-phase suggest-key interception — see handleEditorKeydownCapture.
    editorElement?.addEventListener('keydown', handleEditorKeydownCapture, true);
  });

  // Re-initialize collaboration provider when switching notes or toggling collab.
  $effect(() => {
    const targetNoteId = collabEnabled ? noteId : null;
    if (mounted && targetNoteId !== activeCollabNoteId) {
      initEditor();
    }
  });

  // Keep readOnly editable state in sync without firing an artificial update.
  $effect(() => {
    if (editor && editor.isEditable !== !readOnly) {
      editor.setEditable(!readOnly, false);
    }
  });

  // Spellcheck is a synced pref (#2555) — flip the contenteditable attribute
  // live so a Settings toggle applies without recreating the editor.
  $effect(() => {
    editor?.view.dom.setAttribute('spellcheck', String($editorPrefs.spellcheck));
  });

  // Combobox wiring for the suggest popup (#2557): the contenteditable owns
  // the listbox — aria-expanded mirrors `suggest`, aria-controls and
  // aria-activedescendant point at the menu's rendered ids while it is open.
  $effect(() => {
    const dom = editor?.view.dom;
    if (!dom) return;
    if (suggest) {
      dom.setAttribute('aria-expanded', 'true');
      dom.setAttribute('aria-controls', `${suggestUid}-list`);
      // With zero matching items the menu renders only its empty-state row,
      // which carries no option id — pointing activedescendant at the
      // nonexistent `-opt-0` would be a dangling reference (#2685).
      if (suggestItems.length > 0) {
        dom.setAttribute('aria-activedescendant', `${suggestUid}-opt-${suggestIndex}`);
      } else {
        dom.removeAttribute('aria-activedescendant');
      }
    } else {
      dom.setAttribute('aria-expanded', 'false');
      dom.removeAttribute('aria-controls');
      dom.removeAttribute('aria-activedescendant');
    }
  });

  // The popup is viewport-fixed at caret coords — a scroll in any ancestor
  // (or the page itself) leaves it floating over stale geometry, so close it
  // like the raw textarea surface does. Scroll events don't bubble; a
  // capture listener on window is the only way to see every one (#2557).
  $effect(() => {
    if (!suggest) return;
    const onScroll = (e: Event) => {
      // The menu's own option list is scrollable — don't kill it mid-scroll.
      if (e.target instanceof Element && e.target.closest('.esm-menu')) return;
      suggest = null;
    };
    window.addEventListener('scroll', onScroll, { capture: true, passive: true });
    return () => window.removeEventListener('scroll', onScroll, true);
  });

  // Sync external content changes (e.g. note switch in non-collab mode).
  // Compare against the cached last mirrored markdown first and only run the
  // full Turndown HTML→markdown conversion when they differ or a local mirror
  // is pending (#1311, #2024). In active collaboration mode, Yjs is the source
  // of truth so external prop updates do not clobber CRDT state.
  let syncFromEditor = false;
  $effect(() => {
    if (editor && content !== undefined) {
      if (syncFromEditor) {
        syncFromEditor = false;
        return;
      }
      if (activeCollabNoteId !== null) {
        return;
      }
      const hadPendingMirror = mirrorPending;
      mirrorPending = false;
      if (mirrorTimer !== null) {
        clearTimeout(mirrorTimer);
        mirrorTimer = null;
      }
      if (!hadPendingMirror && lastMirroredMd !== null && content === lastMirroredMd) {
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
    mounted = false;
    editorElement?.removeEventListener('keydown', handleEditorKeydownCapture, true);
    teardownEditor();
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

<style>
  :global(.wysiwyg-editor .tiptap-prose:focus-visible) {
    outline: 2px solid var(--xp);
    outline-offset: -2px;
  }
  :global(.wysiwyg-editor .tiptap-prose) {
    outline: none;
    min-height: 300px;
    padding: 16px 20px;
    /* `--editor-font-size` is set on `.content-area` by the note editor's
       pref plumbing (#2555); the fallback keeps other hosts unchanged. */
    font-size: var(--editor-font-size, 14px);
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

  /* Collaborative cursor carets & user labels (#771) */
  :global(.wysiwyg-editor .collaboration-carets__caret),
  :global(.wysiwyg-editor .collaboration-cursor__caret) {
    border-left: 2px solid currentColor;
    border-right: none;
    margin-left: -1px;
    margin-right: -1px;
    pointer-events: none;
    position: relative;
    word-break: normal;
  }

  :global(.wysiwyg-editor .collaboration-carets__label),
  :global(.wysiwyg-editor .collaboration-cursor__label) {
    border-radius: var(--r-xs) var(--r-xs) var(--r-xs) 0;
    color: var(--xp-contrast-text, var(--bg));
    font-size: 11px;
    font-style: normal;
    font-weight: 600;
    left: -1px;
    line-height: 1.2;
    padding: 1px 5px;
    position: absolute;
    top: -1.4em;
    user-select: none;
    white-space: nowrap;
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

  /* Callouts (> [!type] blocks, #2528): the marker text stays visible in the
     document so the mirror round-trips; the blockquote gets a panel box with
     a per-type accent via --callout-accent (same map as NoteEditorPreview). */
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout]) {
    --callout-accent: var(--xp);
    border: 1px solid var(--border);
    border-left: 3px solid var(--callout-accent);
    border-radius: var(--r);
    background: var(--surface);
    padding: 8px 12px;
    font-style: normal;
    color: var(--text-primary);
  }
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout] > p:first-child) {
    font-weight: 600;
    color: var(--callout-accent);
  }
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='note']),
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='info']),
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='todo']) {
    --callout-accent: var(--info);
  }
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='abstract']) {
    --callout-accent: var(--xp-2);
  }
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='tip']),
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='success']) {
    --callout-accent: var(--success);
  }
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='question']),
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='warning']) {
    --callout-accent: var(--warning);
  }
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='failure']),
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='danger']),
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='bug']) {
    --callout-accent: var(--error);
  }
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='example']) {
    --callout-accent: var(--xp-3);
  }
  :global(.wysiwyg-editor .tiptap-prose blockquote[data-callout='quote']) {
    --callout-accent: var(--text-muted);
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
