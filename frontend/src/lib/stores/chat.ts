import { writable, get } from 'svelte/store';
import { t } from 'svelte-i18n';
import { browser } from '$app/env';
import { api } from '$lib/api';
import type { AgentActionView, AgentToolCallAudit } from '$lib/api';
import { showNotification } from './notifications';
import { SESSION_RESET_EVENT } from './session';
import { logger } from '$lib/utils/logger';

export interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
  timestamp: number;
  /** Titles of the notes the answer was grounded in (RAG, #1131). */
  sources?: string[];
  /** Agent runs (#2552): per-call audit trail + writes awaiting approval. */
  toolCalls?: AgentToolCallAudit[];
  pendingActions?: AgentActionView[];
}

const STORAGE_KEY = 'joidy_chat_messages';
/** Cap the history sent to the backend so prompts stay bounded. */
const HISTORY_LIMIT = 20;

function loadMessages(): ChatMessage[] {
  if (!browser) return [];
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (m) => m && m.role && typeof m.content === 'string' && typeof m.timestamp === 'number',
    );
  } catch {
    return [];
  }
}

function persistMessages(msgs: ChatMessage[]) {
  if (!browser) return;
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(msgs));
  } catch {
    /* quota / private mode — ignore */
  }
}

export const messages = writable<ChatMessage[]>(loadMessages());
export const isLoading = writable(false);
/** True while assistant tokens are actively streaming into the last bubble. */
export const isStreaming = writable(false);
export const suggestions = writable<string[]>([]);
/** Text of the last user message that failed to send — drives the retry button (#1131). */
export const chatError = writable<string | null>(null);
export const sessionId = writable<number | null>(null);

const AGENT_MODE_KEY = 'joidy_chat_agent_mode';

function loadAgentMode(): boolean {
  if (!browser) return true;
  try {
    // Agent mode is the default (#2552); the toggle only records an opt-out.
    return sessionStorage.getItem(AGENT_MODE_KEY) !== 'off';
  } catch {
    return true;
  }
}

/**
 * Agent mode (#2552): sends through POST /agent-tools/chat (bounded tool
 * loop, confirmation-gated writes) instead of the plain streaming chat.
 * Falls back to the stream path when the agent endpoint is unreachable.
 */
export const agentMode = writable<boolean>(loadAgentMode());
agentMode.subscribe((v) => {
  if (!browser) return;
  try {
    sessionStorage.setItem(AGENT_MODE_KEY, v ? 'on' : 'off');
  } catch {
    /* ignore */
  }
});

// Module-level AbortController for the in-flight chat stream (#2149): a new
// send, clearChat(), session reset or component unmount must be able to kill
// the fetch so tokens stop streaming and sessionStorage writes stop.
let streamAbort: AbortController | null = null;

/** Abort the in-flight chat stream, if any. Idempotent. */
export function abortChatStream(): void {
  streamAbort?.abort();
  streamAbort = null;
}

// Drop chat history on session reset (logout / 401) so the next user on the
// same browser profile never sees the previous conversation (#1305). The
// backend session id and any streaming/error state also point at the old
// user — reset them too (#1325).
if (browser) {
  window.addEventListener(SESSION_RESET_EVENT, () => {
    abortChatStream();
    messages.set([]);
    isLoading.set(false);
    suggestions.set([]);
    isStreaming.set(false);
    chatError.set(null);
    sessionId.set(null);
    historyLoaded = false;
  });
}

// Streaming updates `messages` once per token — serializing the whole history
// on every append is write amplification (#1311). Trail to a single write
// 300 ms after the last update; flush on pagehide so the tail is not lost.
let persistTimer: ReturnType<typeof setTimeout> | null = null;
messages.subscribe((msgs) => {
  if (!browser) return;
  if (persistTimer) clearTimeout(persistTimer);
  persistTimer = setTimeout(() => {
    persistTimer = null;
    persistMessages(msgs);
  }, 300);
});

if (browser) {
  window.addEventListener('pagehide', () => {
    if (persistTimer) {
      clearTimeout(persistTimer);
      persistTimer = null;
      persistMessages(get(messages));
    }
  });
}

let historyLoaded = false;

/** Restore the persisted conversation from the backend once per page load (#1131 AC2). */
export async function loadHistory(): Promise<void> {
  if (!browser || historyLoaded) return;
  historyLoaded = true;
  try {
    const h = await api.ai.chatHistory();
    if (h.session_id != null) sessionId.set(h.session_id);
    if (h.messages && h.messages.length) {
      messages.set(
        h.messages.map((m) => ({
          role: m.role,
          content: m.content,
          timestamp: m.ts ?? Date.now(),
        })),
      );
    }
  } catch (err) {
    logger.warn('Could not load chat history:', err);
  }
}

function wireMessages(): { role: 'user' | 'assistant'; content: string }[] {
  return get(messages)
    .slice(-HISTORY_LIMIT)
    .map((m) => ({ role: m.role, content: m.content }));
}

// eslint-disable-next-line no-unused-vars -- type-position param name is documentation
function setLastAssistant(updater: (m: ChatMessage) => ChatMessage) {
  messages.update((msgs) => {
    if (!msgs.length) return msgs;
    const copy = [...msgs];
    copy[copy.length - 1] = updater(copy[copy.length - 1]);
    return copy;
  });
}

function dropTrailingAssistant() {
  messages.update((msgs) =>
    msgs.length && msgs[msgs.length - 1].role === 'assistant' ? msgs.slice(0, -1) : msgs,
  );
}

/**
 * Send a user message and stream the AI response (#1131).
 *
 * ``reuseLast`` resends the message already sitting at the tail of the
 * conversation (retry path) instead of appending a new bubble.
 */
export async function sendMessage(text: string, opts?: { reuseLast?: boolean }): Promise<void> {
  const content = text.trim();
  if (!content) return;
  // In-flight guard (#2149): a second send during an active stream would
  // start a parallel chatStream while the first stream's appendToken keeps
  // mutating the trailing bubble — cross-contaminating both answers. The UI
  // disables its inputs while $isLoading; this covers programmatic callers.
  if (get(isLoading)) return;

  if (!opts?.reuseLast) {
    const userMsg: ChatMessage = { role: 'user', content, timestamp: Date.now() };
    messages.update((m) => [...m, userMsg]);
  } else {
    // Retry: normalize the tail to the failed user message — drop a degraded
    // assistant bubble left behind by the failed attempt.
    dropTrailingAssistant();
  }
  isLoading.set(true);
  isStreaming.set(false);
  chatError.set(null);
  suggestions.set([]);

  const history = wireMessages();

  // Fresh controller per send — a stale one left over from an aborted
  // attempt is killed first (normally the isLoading guard already returned,
  // so this only fires after an orphan). clearChat()/SESSION_RESET/unmount
  // abort it via abortChatStream() (#2149).
  abortChatStream();
  const controller = new AbortController();
  streamAbort = controller;

  let streamedText = '';
  let assistantStarted = false;
  let assistantSources: string[] | undefined;

  const appendToken = (t: string) => {
    streamedText += t;
    if (!assistantStarted) {
      assistantStarted = true;
      isStreaming.set(true);
      messages.update((m) => [
        ...m,
        { role: 'assistant', content: streamedText, timestamp: Date.now() },
      ]);
    } else {
      setLastAssistant((m) => ({ ...m, content: streamedText }));
    }
  };

  try {
    // Agent mode (#2552): the tool-calling endpoint is non-streaming — one
    // JSON result carries the reply, the tool-call audit and any write
    // actions awaiting confirmation. An unreachable agent endpoint falls
    // back to the regular stream so the chat never dead-ends.
    if (get(agentMode)) {
      try {
        const result = await api.ai.agentChat(history, get(sessionId));
        if (result.session_id != null) sessionId.set(result.session_id);
        const answer = result.response ?? get(t)('chat.contactError');
        messages.update((m) => [
          ...m,
          {
            role: 'assistant',
            content: answer,
            timestamp: Date.now(),
            toolCalls: result.tool_calls?.length ? result.tool_calls : undefined,
            pendingActions: result.pending_actions?.length ? result.pending_actions : undefined,
          },
        ]);
        if (result.suggestions?.length) suggestions.set(result.suggestions);
        if (result.status !== 'success') chatError.set(content);
        return;
      } catch (err) {
        if (controller.signal.aborted) return;
        logger.warn('Agent chat failed, falling back to stream:', err);
      }
    }

    const result = await api.ai.chatStream(history, get(sessionId), {
      onSession: (id) => sessionId.set(id),
      onMeta: (meta) => {
        assistantSources = meta?.sources;
      },
      onToken: appendToken,
      onDone: (d) => {
        if (d?.suggestions?.length) suggestions.set(d.suggestions);
      },
    }, controller.signal);

    if (result.status === 'streamed') {
      if (assistantStarted) {
        setLastAssistant((m) => ({ ...m, sources: assistantSources }));
      } else {
        // Stream ended without tokens — treat as a failed attempt.
        chatError.set(content);
      }
    } else {
      // JSON fallback (AI disabled / unavailable / degraded).
      if (result.session_id != null) sessionId.set(result.session_id);
      const answer =
        result.response ?? get(t)('chat.contactError');
      messages.update((m) => [
        ...m,
        {
          role: 'assistant',
          content: answer,
          timestamp: Date.now(),
          sources: result.sources ?? assistantSources,
        },
      ]);
      if (result.suggestions?.length) suggestions.set(result.suggestions);
      if (result.status !== 'success' && result.status !== 'streamed') {
        chatError.set(content);
      }
    }
  } catch (err) {
    // Deliberate cancellation (clearChat / session reset / unmount) is not an
    // error — no toast, no retry state (#2149). The partial assistant bubble
    // stays so a navigation away and back keeps what already streamed.
    if (controller.signal.aborted) return;
    logger.error('Chat request failed:', err);
    // Remove the half-streamed assistant bubble so the retry starts clean.
    if (assistantStarted) dropTrailingAssistant();
    chatError.set(content);
    showNotification(get(t)('chat.responseError'), 'error');
  } finally {
    if (streamAbort === controller) streamAbort = null;
    isLoading.set(false);
    isStreaming.set(false);
  }
}

/** Resend the last failed user message (retry button, #1131). */
export async function retryLast(): Promise<void> {
  const failed = get(chatError);
  if (!failed) return;
  chatError.set(null);
  await sendMessage(failed, { reuseLast: true });
}

/** Clear all messages, suggestions, server-side history and the session id. */
export function clearChat(): void {
  abortChatStream();
  messages.set([]);
  suggestions.set([]);
  chatError.set(null);
  sessionId.set(null);
  if (browser) {
    try {
      sessionStorage.removeItem(STORAGE_KEY);
    } catch {
      /* ignore */
    }
    api.ai.clearChatHistory().catch((err) => logger.warn('Could not clear chat history:', err));
  }
}
