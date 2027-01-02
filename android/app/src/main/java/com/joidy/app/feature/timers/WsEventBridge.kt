package com.joidy.app.feature.timers

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlin.math.absoluteValue

/**
 * WS event → native notification mapping (#2738).
 *
 * Only event types the server actually broadcasts today are mapped
 * (api/routers/websocket.py): goal_completed (#2738's addition), xp_gained,
 * streak_updated, note_created/updated, vault_sync_complete, vault.git.status,
 * notify_git_conflict and integration_health. Noisy/informational frames
 * (pong, per-note vault_synced, vault_sync_started) are deliberately dropped.
 */
object WsEventBridge {

    /** A renderable notification. `id` is stable per event type so repeats
     *  replace rather than stack; `route` is the AppShell nav destination
     *  the tap deep-links into. */
    data class EventSpec(
        val id: Int,
        val title: String,
        val text: String,
        val route: String,
    )

    fun map(event: JsonObject): EventSpec? {
        val type = event["type"]?.jsonPrimitive?.contentOrNull ?: return null
        val id = TimerNotifications.NOTIF_EVENT_BASE + (type.hashCode().absoluteValue % 500)
        return when (type) {
            "goal_completed" -> EventSpec(
                id = id,
                title = "Goal completed",
                text = event["title"]?.jsonPrimitive?.contentOrNull
                    ?.let { "Completed: $it" } ?: "A goal was completed on another device",
                route = "today",
            )

            "xp_gained" -> {
                val xp = event["xp"]?.jsonPrimitive?.intOrNull ?: return null
                val level = event["level"]?.jsonPrimitive?.intOrNull
                EventSpec(
                    id = id,
                    title = if (level != null) "Level up — level $level" else "+$xp XP",
                    text = if (level != null) "You reached level $level" else "You earned $xp XP",
                    route = "today",
                )
            }

            "streak_updated" -> EventSpec(
                id = id,
                title = "Streak updated",
                text = "Current streak: ${event["streak"]?.jsonPrimitive?.intOrNull ?: 0} days",
                route = "today",
            )

            "note_created" -> EventSpec(
                id = id,
                title = "Note created",
                text = event["title"]?.jsonPrimitive?.contentOrNull.orEmpty(),
                route = "capture",
            )

            "note_updated" -> EventSpec(
                id = id,
                title = "Note updated",
                text = event["title"]?.jsonPrimitive?.contentOrNull.orEmpty(),
                route = "capture",
            )

            "vault_sync_complete" -> EventSpec(
                id = id,
                title = "Vault synced",
                text = "${event["total_synced"]?.jsonPrimitive?.intOrNull ?: 0} notes synced",
                route = "capture",
            )

            // Git sync only notifies on actionable states — routine
            // synced/pending transitions stay silent.
            "vault.git.status" -> {
                val state = event["state"]?.jsonPrimitive?.contentOrNull ?: return null
                if (state != "conflict" && state != "error") return null
                EventSpec(
                    id = id,
                    title = "Vault sync $state",
                    text = "Check the vault git status on your Joidy server",
                    route = "today",
                )
            }

            "notify_git_conflict" -> EventSpec(
                id = id,
                title = "Vault git conflict",
                text = "A merge conflict needs attention",
                route = "today",
            )

            // Only degraded transitions notify — recovered/changed are silent.
            "integration_health" -> {
                if (event["event"]?.jsonPrimitive?.contentOrNull != "degraded") return null
                val provider = event["provider"]?.jsonPrimitive?.contentOrNull
                    ?: event["integration"]?.jsonPrimitive?.contentOrNull
                EventSpec(
                    id = id,
                    title = "Integration degraded",
                    text = if (provider != null) "$provider needs attention" else "An integration needs attention",
                    route = "today",
                )
            }

            else -> null
        }
    }
}
