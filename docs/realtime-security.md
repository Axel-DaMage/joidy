# Real-Time & Security Features - Joidy Documentation

This document describes the technical architecture and usage of the end-to-end real-time reactivity, global error handling, visual connectivity tracking, and advanced rate limiting subsystems implemented in Joidy.

---

## ⚡ 1. End-to-End Real-Time Reactivity (WebSockets)

To achieve instantaneous updates across the personal knowledge workspace, Joidy establishes a persistent WebSocket connection between SvelteKit and FastAPI.

### 1.1 Backend Architecture

- **Path:** [api/routers/websocket.py](../api/routers/websocket.py)
- **Connection Manager:** A module-level single instance `manager` of `ConnectionManager` accepts client WebSocket sockets, tracks active connections, handles heartbeat `ping/pong` calls, and broadcasts JSON messages to all listening clients with automatic connection cleaning.
- **Service Integration:** Broadcasters are decoupled from HTTP-specific modules and invoked directly inside the core database mutation services. To invoke async FastAPI broadcasting from synchronous SQLAlchemy service code, Joidy exposes non-blocking synchronous `broadcast_*` wrappers that delegate to `_schedule_broadcast()`:
  ```python
  def _schedule_broadcast(coro: Any) -> None:
      """Schedule a broadcast coroutine from sync or async contexts.

      Async endpoints get a normal create_task. Sync `def` endpoints run in the
      anyio threadpool with no running loop, so the coroutine is submitted to the
      main loop captured at startup via run_coroutine_threadsafe. Previously
      these calls silently no-op'd on RuntimeError.
      """
      try:
          asyncio.get_running_loop().create_task(coro)
          return
      except RuntimeError:
          pass
      if _main_loop is not None and _main_loop.is_running():
          asyncio.run_coroutine_threadsafe(coro, _main_loop)
      else:
          coro.close()
          logger.warning("Broadcast dropped: no running event loop available")
  ```
- **Sync-Endpoint Fallback (#992):** Async endpoints get a normal `create_task`. Synchronous `def` endpoints run in the anyio threadpool with no running event loop, so their coroutines are submitted to the main loop via `asyncio.run_coroutine_threadsafe` — the loop is captured at startup by `websocket.set_main_loop()` in [api/main.py](../api/main.py). If no loop is available, the coroutine is closed and a warning is logged instead of silently dropping the event.
- **Broadcasting Triggers:**
  - `process_event` ([gamification_engine.py](../api/services/gamification_engine.py)): Centralizes the broadcast of XP gains (`xp_gained`) and streak changes (`streak_updated`) automatically after transaction commits.
  - `create_note` & `update_note` ([note_service.py](../api/services/note_service.py)): Transmits note events (`note_created` & `note_updated`) right after save — vault-originated notes emit `vault_synced` instead — enabling other devices or background processes (like the Obsidian vault watcher) to trigger HMR updates in the UI.
  - Vault git-sync status endpoint ([vault.py](../api/routers/vault.py)): Emits `vault.git.status` on worker-reported sync transitions (commit, push, pull) and `notify_git_conflict` when a merge/pull conflict is detected, so the frontend refreshes git badges live (#768, #772).

### 1.2 Frontend Integration

- **Path:** [+layout.svelte](../frontend/src/routes/+layout.svelte)
- **Lifecycle Management:** In `onMount`, Svelte initiates a connection `connectWS()` using the configured `VITE_API_URL` environment variable. It features a robust reconnection mechanism with exponential backoff on dropouts, and automatically closes the WebSocket handle on component destroy/unload.
- **Client Handlers:**
  - `note_created` / `note_updated`: Shows a success/info notification and calls `loadNotes()` to refresh Svelte stores.
  - `xp_gained`: Triggers the floating XP float animation and calls `loadStats()` to refresh global metrics.
  - `streak_updated`: Triggers a glowing daily streak fire badge.

---

## 🛡️ 2. Advanced Rate Limiting Middleware

To secure the REST API against brute-force, scraping, or loops, Joidy enforces sliding window rate limiting.

- **Path:** [api/middleware/rate_limit.py](../api/middleware/rate_limit.py)
- **Flexible Request Identification:** Instead of simple global or pure IP boundaries, the limiter derives the identity from validated credentials:
  1. `Authorization: Bearer <token>`: Valid JWTs are keyed on their `sub` claim (`user:<sub>`); the internal service token gets its own `token:internal` bucket. Forged or expired tokens fall back to the per-IP bucket so they cannot mint fresh quotas.
  2. `Client IP` (Fallback): Resolves via `X-Forwarded-For` only when the direct peer is a configured trusted proxy (`TRUSTED_PROXIES`), otherwise the direct socket address, as `ip:<host>`.
  - `X-API-Key` is intentionally **not** honored: it is not an auth credential anywhere in the API.
- **Bounded State:** Rate-limit windows live in an LRU map hard-capped at ~10k entries with a periodic sweep of dead windows; per-key timing samples use fixed-size ring buffers, and metric labels collapse unknown paths/methods into a single `other` series — a request spray cannot exhaust memory or Prometheus cardinality.
- **Dynamic Tier Limits:**
  - **Anonymous / IP traffic:** Enforces a safe limit of `60 requests per minute`.
  - **Authenticated Keys / Bearer tokens:** Awards a higher limit of `5000 requests per minute`.
- **Client Feedback Headers:** Successful responses append `X-RateLimit-Limit` and `X-RateLimit-Remaining` to keep clients informed about current quotas, returning a detailed JSON error body with a `429 Too Many Requests` code on limit exhaustion.

---

## 🔍 3. Global Error Interception

A unified interceptor simplifies Svelte page logic by handling connection drops and server issues globally.

- **Path:** [api.ts](../frontend/src/lib/api.ts) & [notifications.ts](../frontend/src/lib/stores/notifications.ts)
- **Decoupled Toasts:** The notifications store (`notifications.ts`) is completely isolated to resolve circular imports between the HTTP request wrapper and statistics stores. It implements the `'error'` toast type mapping to an `AlertTriangle` warning icon in [Toast.svelte](../frontend/src/lib/components/Toast.svelte).
- **Generic `req()` Interceptor Wrapper:**
  - **Network Failures:** Captures `TypeError` or socket failures, throwing a unified `Error de red. No se pudo conectar con el servidor.` notification.
  - **Session Expired (401):** Triggers `session.logout()` to safely clean cache state and raises a session expired warning toast.
  - **Server-Side Errors (400-500+):** Automatically parses the response payload, extract messages, and raises a detailed visual error popup.

---

## 📡 4. Glassmorphic Connectivity Indicator

A premium connectivity badge displays visual indicators corresponding to browser network changes.

- **Path:** [+layout.svelte](../frontend/src/routes/+layout.svelte)
- **Reactivity:** Subscribes to the global `isOnline` and `wasOffline` connection stores.
- **Premium Styling:** Uses a glassmorphism theme (`backdrop-filter`) with Harmonious colors:
  - **Offline State:** A pulsing, glowing red dot (`red-pulse` keyframes) with an overlay saying `Sin conexión`.
  - **Restored State:** A temporary pulsing green pill saying `Conectado` that disappears fluidly using Svelte's `fade` transitions after 4 seconds of successful reconnect.
