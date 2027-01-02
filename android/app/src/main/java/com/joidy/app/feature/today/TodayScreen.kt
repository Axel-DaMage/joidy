package com.joidy.app.feature.today

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.joidy.app.AppContainer
import com.joidy.app.net.GamificationStats
import com.joidy.app.net.GoalDto
import java.time.LocalDate
import java.time.format.DateTimeFormatter

/**
 * Today tab (#2737): the read-only at-a-glance dashboard. VM wiring stays here
 * so the shell only swaps one destination.
 */
@Composable
fun TodayScreen(container: AppContainer) {
    val vm: TodayViewModel = viewModel(
        factory = viewModelFactory {
            initializer { TodayViewModel(container.apiFactory, container.wsClient) }
        },
    )
    val state by vm.ui.collectAsStateWithLifecycle()
    TodayContent(state = state, onRefresh = { vm.refresh(manual = true) })
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TodayContent(
    state: TodayViewModel.UiState,
    onRefresh: () -> Unit,
) {
    PullToRefreshBox(
        isRefreshing = state.refreshing,
        onRefresh = onRefresh,
        modifier = Modifier.fillMaxSize(),
    ) {
        when {
            state.loading && !state.hasData -> CenteredScrollable {
                CircularProgressIndicator()
            }
            state.error != null && !state.hasData -> CenteredScrollable {
                ErrorState(state.error, onRefresh)
            }
            else -> Dashboard(state, onRefresh)
        }
    }
}

/** Pull-to-refresh needs a scrollable child even for centered states. */
@Composable
private fun CenteredScrollable(content: @Composable () -> Unit) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(24.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        content()
    }
}

@Composable
private fun Dashboard(
    state: TodayViewModel.UiState,
    onRefresh: () -> Unit,
) {
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (state.refreshFailed) {
            item(key = "refresh-failed") { RefreshFailedBanner(onRefresh) }
        }
        item(key = "today-card") { TodayCard(state) }
        item(key = "focus-card") { FocusCard(state) }
        if (isFreshAccount(state)) {
            item(key = "welcome") { WelcomeCard() }
        }
    }
}

private fun isFreshAccount(state: TodayViewModel.UiState): Boolean =
    state.goals.isEmpty() && state.allGoals.isEmpty() && state.totalStreaks == 0 &&
        (state.gamification?.totalXp ?: 0) == 0

// ── Today card ───────────────────────────────────────────────────────────────

@Composable
private fun TodayCard(state: TodayViewModel.UiState) {
    Panel {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text("Today", style = MaterialTheme.typography.titleMedium)
            Text(
                LocalDate.now().format(DateTimeFormatter.ofPattern("EEE, MMM d")),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }

        state.gamification?.let { gami ->
            GamificationRow(gami)
        }

        HorizontalDivider(color = MaterialTheme.colorScheme.outline)

        GoalsSection(state)

        HorizontalDivider(color = MaterialTheme.colorScheme.outline)

        StreaksSection(state)
    }
}

@Composable
private fun GamificationRow(gami: GamificationStats) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                "Lv ${gami.level}",
                style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.primary,
                fontWeight = FontWeight.Bold,
            )
            LinearProgressIndicator(
                progress = { gami.levelProgress.toFloat().coerceIn(0f, 1f) },
                modifier = Modifier
                    .weight(1f)
                    .clip(CircleShape),
            )
            Text(
                "%,d XP".format(gami.totalXp),
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            if (gami.currentStreak > 0) {
                Text(
                    "🔥 ${gami.currentStreak}-day streak",
                    style = MaterialTheme.typography.bodySmall,
                )
            } else {
                Text(
                    "No activity streak yet",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Text(
                "${plantEmoji(gami.plantStage)} ${gami.plantStageName.replaceFirstChar { it.uppercase() }}",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

private val PLANT_EMOJI = listOf("🌰", "🌱", "🌿", "🪴", "🌳", "🌸", "🌲")

/** Stage index → emoji; names come from the server (Spanish stage names),
 *  the glyph tracks the index so renamed stages still render. */
private fun plantEmoji(stage: Int): String =
    PLANT_EMOJI.getOrElse(stage.coerceIn(0, PLANT_EMOJI.size)) { PLANT_EMOJI.last() }

@Composable
private fun GoalsSection(state: TodayViewModel.UiState) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        val done = state.goals.count { it.id in state.checkedGoalIds }
        SectionHeader(
            title = "Goals",
            trailing = if (state.goals.isNotEmpty()) "$done/${state.goals.size}" else null,
        )
        if (state.goals.isEmpty()) {
            MutedText(
                when {
                    state.allGoals.isEmpty() -> "No goals yet — create one on the web and it lands here."
                    state.goalSource == TodayViewModel.GoalSource.Active ->
                        "No active goals right now."
                    else -> "Nothing planned for today."
                },
            )
        } else {
            state.goals.forEach { goal ->
                GoalRow(
                    goal = goal,
                    checked = goal.id in state.checkedGoalIds,
                    isPrimary = goal.id == state.primaryGoalId,
                )
            }
        }
    }
}

@Composable
private fun GoalRow(goal: GoalDto, checked: Boolean, isPrimary: Boolean) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (checked) {
            Icon(
                Icons.Filled.CheckCircle,
                contentDescription = "Done",
                tint = MaterialTheme.colorScheme.primary,
                modifier = Modifier.size(20.dp),
            )
        } else {
            // Unchecked ring — read-only state, not a tap target.
            Box(
                Modifier
                    .size(20.dp)
                    .border(2.dp, MaterialTheme.colorScheme.outline, CircleShape),
            )
        }
        Text(
            goal.title,
            style = MaterialTheme.typography.bodyMedium,
            color = if (checked) {
                MaterialTheme.colorScheme.onSurfaceVariant
            } else {
                MaterialTheme.colorScheme.onSurface
            },
            textDecoration = if (checked) TextDecoration.LineThrough else null,
            modifier = Modifier.weight(1f),
        )
        if (isPrimary) {
            Text(
                "Primary",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.primary,
            )
        }
        if (!checked && goal.measurementType != "BOOLEAN" && goal.progressPct > 0) {
            Text(
                "${goal.progressPct}%",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun StreaksSection(state: TodayViewModel.UiState) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        val done = state.streaks.count { it.streak.todayChecked }
        SectionHeader(
            title = "Streaks",
            trailing = if (state.streaks.isNotEmpty()) "$done/${state.streaks.size}" else null,
        )
        if (state.streaks.isEmpty()) {
            MutedText(
                if (state.totalStreaks == 0) {
                    "No streaks yet — start one on the web to see it here."
                } else {
                    "All streaks are done or finished. Nice."
                },
            )
        } else {
            state.streaks.forEach { item ->
                StreakRow(item)
            }
        }
    }
}

@Composable
private fun StreakRow(item: TodayViewModel.TodayStreak) {
    val streak = item.streak
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(streak.emoji.ifBlank { "🔥" }, style = MaterialTheme.typography.bodyMedium)
        Text(
            streak.name,
            style = MaterialTheme.typography.bodyMedium,
            modifier = Modifier.weight(1f),
            color = if (streak.todayChecked) {
                MaterialTheme.colorScheme.onSurfaceVariant
            } else {
                MaterialTheme.colorScheme.onSurface
            },
        )
        when (item.health) {
            TodayViewModel.StreakHealth.Healthy -> Icon(
                Icons.Filled.Check,
                contentDescription = "Checked today",
                tint = MaterialTheme.colorScheme.primary,
                modifier = Modifier.size(16.dp),
            )
            TodayViewModel.StreakHealth.Grace -> Text(
                "freeze",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            TodayViewModel.StreakHealth.AtRisk -> Text(
                "at risk",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.error,
            )
        }
        Text(
            "${streak.currentStreak}d",
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

// ── Focus card ───────────────────────────────────────────────────────────────

@Composable
private fun FocusCard(state: TodayViewModel.UiState) {
    Panel {
        SectionHeader(title = "Focus", trailing = null)
        val today = state.focusToday
        if (today == null) {
            MutedText("No focus sessions yet today.")
        } else {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceEvenly,
            ) {
                FocusStat(value = formatMinutes(today.minutes), label = "minutes")
                FocusStat(value = "${today.sessions}", label = "sessions")
                FocusStat(value = "${today.distractions}", label = "distractions")
            }
            if (state.focusStreak > 0) {
                Text(
                    "🔥 ${state.focusStreak}-day focus streak",
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.padding(top = 8.dp),
                )
            }
        }
    }
}

@Composable
private fun FocusStat(value: String, label: String) {
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Text(value, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
        Text(
            label,
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

private fun formatMinutes(minutes: Double): String =
    if (minutes == minutes.toLong().toDouble()) "${minutes.toLong()}" else "%.1f".format(minutes)

// ── Shared bits ──────────────────────────────────────────────────────────────

/** Web panel standard: 1px outline border on `surface` — the Compose twin of
 *  `border: 1px solid var(--border); background: var(--surface)`. */
@Composable
private fun Panel(content: @Composable ColumnScope.() -> Unit) {
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = MaterialTheme.shapes.large,
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
            content = content,
        )
    }
}

@Composable
private fun SectionHeader(title: String, trailing: String?) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            title,
            style = MaterialTheme.typography.labelLarge,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            // Section titles are TalkBack traversal landmarks (#2779).
            modifier = Modifier.semantics { heading() },
        )
        trailing?.let {
            Text(
                it,
                style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.primary,
            )
        }
    }
}

@Composable
private fun MutedText(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

@Composable
private fun RefreshFailedBanner(onRetry: () -> Unit) {
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = MaterialTheme.shapes.large,
        color = MaterialTheme.colorScheme.errorContainer.copy(alpha = 0.35f),
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.error),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Icon(
                Icons.Filled.Warning,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.error,
                modifier = Modifier.size(18.dp),
            )
            Text(
                "Couldn't refresh — showing last data.",
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.weight(1f),
            )
            TextButton(onClick = onRetry) { Text("Retry") }
        }
    }
}

@Composable
private fun ErrorState(message: String?, onRetry: () -> Unit) {
    Icon(
        Icons.Filled.Warning,
        contentDescription = null,
        tint = MaterialTheme.colorScheme.error,
        modifier = Modifier.size(40.dp),
    )
    Text(
        message ?: "Something went wrong.",
        style = MaterialTheme.typography.bodyMedium,
        textAlign = TextAlign.Center,
        modifier = Modifier.padding(top = 12.dp),
    )
    Button(onClick = onRetry, modifier = Modifier.padding(top = 16.dp)) {
        Text("Retry")
    }
}

@Composable
private fun WelcomeCard() {
    Panel {
        Text("Welcome to Joidy", style = MaterialTheme.typography.titleMedium)
        MutedText(
            "Set up your first goal or streak on the web app — this screen " +
                "becomes your at-a-glance day view.",
        )
    }
}
