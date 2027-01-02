package com.joidy.app.feature.notes

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.joidy.app.net.NoteDto
import com.joidy.app.ui.components.JoidyButton
import com.joidy.app.ui.components.JoidyButtonVariant
import com.joidy.app.ui.components.JoidyCard
import com.joidy.app.ui.components.JoidyChip
import com.joidy.app.ui.components.JoidyStatus
import com.joidy.app.ui.components.JoidyStatusPill
import com.joidy.app.ui.components.JoidyTag
import com.joidy.app.ui.components.JoidyTextField
import com.joidy.app.ui.theme.JoidyTextStyles
import com.joidy.app.ui.theme.joidy
import java.time.Duration
import java.time.Instant
import java.time.OffsetDateTime

/**
 * Notes tab (#2795): paginated, pull-to-refresh, tag-filtered list over
 * `GET /notes/`. Items are metadata-only (server defers `content`) — the
 * detail screen fetches the body.
 *
 * Search is client-side over the loaded window (the API has no text param;
 * semantic search is an ai-service endpoint, out of MVP scope) — a hint line
 * says so when more pages exist.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun NotesScreen(
    repo: NotesRepository,
    onOpenNote: (Int) -> Unit,
) {
    val vm: NotesViewModel = viewModel(
        factory = viewModelFactory {
            initializer { NotesViewModel(repo) }
        },
    )
    val state by vm.ui.collectAsStateWithLifecycle()

    val query = state.query
    val visible = remember(state.notes, query) {
        if (query.isBlank()) {
            state.notes
        } else {
            state.notes.filter { it.matches(query) }
        }
    }
    val tags = remember(state.notes, state.tag) {
        buildList {
            state.tag?.let(::add)
            state.notes.flatMap { it.tags }.distinct().sorted().forEach {
                if (it != state.tag) add(it)
            }
        }
    }

    Column(Modifier.fillMaxSize()) {
        // Toolbar — outside the refresh box so it stays put while the list
        // pulls down.
        Column(
            modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    "Notes",
                    style = MaterialTheme.typography.headlineSmall,
                    modifier = Modifier.weight(1f),
                )
                if (state.total > 0) {
                    Text(
                        "${state.total}",
                        style = JoidyTextStyles.Mono,
                        color = joidy().textMuted,
                    )
                }
            }
            JoidyTextField(
                value = query,
                onValueChange = vm::setQuery,
                singleLine = true,
                placeholder = { Text("Search loaded notes…") },
                leadingIcon = {
                    Icon(
                        Icons.Filled.Search,
                        contentDescription = null,
                        modifier = Modifier.size(18.dp),
                    )
                },
                trailingIcon = {
                    if (query.isNotEmpty()) {
                        IconButton(onClick = { vm.setQuery("") }) {
                            Icon(
                                Icons.Filled.Close,
                                contentDescription = "Clear search",
                                modifier = Modifier.size(18.dp),
                            )
                        }
                    }
                },
                modifier = Modifier.fillMaxWidth(),
            )
            if (tags.isNotEmpty()) {
                LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    items(tags, key = { it }) { tag ->
                        JoidyChip(
                            label = "#$tag",
                            selected = state.tag == tag,
                            onClick = { vm.setTag(if (state.tag == tag) null else tag) },
                        )
                    }
                }
            }
        }

        PullToRefreshBox(
            isRefreshing = state.refreshing,
            onRefresh = vm::refresh,
            modifier = Modifier.fillMaxSize(),
        ) {
            when {
                state.loading -> CenteredScrollable { CircularProgressIndicator() }
                state.error != null -> CenteredScrollable {
                    ErrorState(state.error, onRetry = vm::refresh)
                }
                visible.isEmpty() -> CenteredScrollable {
                    EmptyState(filtered = query.isNotBlank() || state.tag != null)
                }
                else -> NoteList(
                    state = state,
                    visible = visible,
                    onOpenNote = onOpenNote,
                    onLoadMore = vm::loadMore,
                    onRefresh = vm::refresh,
                )
            }
        }
    }
}

@Composable
private fun NoteList(
    state: NotesViewModel.UiState,
    visible: List<NoteDto>,
    onOpenNote: (Int) -> Unit,
    onLoadMore: () -> Unit,
    onRefresh: () -> Unit,
) {
    val listState = rememberLazyListState()
    // Load the next page when the sentinel approaches the end.
    val nearEnd by remember {
        derivedStateOf {
            val info = listState.layoutInfo
            val last = info.visibleItemsInfo.lastOrNull()?.index ?: -1
            last >= info.totalItemsCount - 3
        }
    }
    LaunchedEffect(nearEnd, state.hasMore) {
        if (nearEnd) onLoadMore()
    }

    LazyColumn(
        state = listState,
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (state.refreshFailed) {
            item(key = "refresh-failed") {
                RefreshFailedBanner(onRetry = onRefresh)
            }
        }
        items(visible, key = { it.id }) { note ->
            NoteRow(note = note, onClick = { onOpenNote(note.id) })
        }
        item(key = "footer") {
            ListFooter(
                state = state,
                filtering = visible.size != state.notes.size,
                onLoadMore = onLoadMore,
            )
        }
    }
}

@Composable
private fun NoteRow(note: NoteDto, onClick: () -> Unit) {
    JoidyCard(onClick = onClick, compact = true, modifier = Modifier.fillMaxWidth()) {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(
                note.title.ifBlank { "(untitled)" },
                style = MaterialTheme.typography.titleSmall,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (note.source.isNotBlank() && note.source != "joidy") {
                    JoidyStatusPill(status = JoidyStatus.Off, label = note.source)
                }
                Text(
                    relativeTime(note.updatedAt ?: note.createdAt),
                    style = JoidyTextStyles.Caption,
                    color = joidy().textMuted,
                )
            }
            if (note.tags.isNotEmpty()) {
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    note.tags.take(3).forEach { JoidyTag("#$it") }
                    if (note.tags.size > 3) {
                        JoidyTag("+${note.tags.size - 3}")
                    }
                }
            }
        }
    }
}

@Composable
private fun ListFooter(
    state: NotesViewModel.UiState,
    filtering: Boolean,
    onLoadMore: () -> Unit,
) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 8.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        when {
            state.loadingMore -> CircularProgressIndicator(
                modifier = Modifier.size(24.dp),
                strokeWidth = 2.dp,
            )
            state.loadMoreFailed -> JoidyButton(
                onClick = onLoadMore,
                variant = JoidyButtonVariant.Outline,
                compact = true,
            ) { Text("Retry loading more") }
            !state.hasMore && state.notes.isNotEmpty() -> Text(
                "All ${state.total} notes loaded",
                style = JoidyTextStyles.Caption,
                color = joidy().textMuted,
            )
        }
        if (filtering && state.hasMore) {
            Text(
                "Search covers loaded notes — scroll to load more.",
                style = JoidyTextStyles.Caption,
                color = joidy().textMuted,
                textAlign = TextAlign.Center,
            )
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
private fun EmptyState(filtered: Boolean) {
    Text(
        when {
            filtered -> "No notes match this filter."
            else -> "No notes yet — capture one and it lands here."
        },
        style = MaterialTheme.typography.bodyMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        textAlign = TextAlign.Center,
    )
}

@Composable
private fun RefreshFailedBanner(onRetry: () -> Unit) {
    val tokens = joidy()
    androidx.compose.material3.Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = MaterialTheme.shapes.small,
        color = MaterialTheme.colorScheme.errorContainer.copy(alpha = 0.35f),
        border = androidx.compose.foundation.BorderStroke(1.dp, tokens.error.copy(alpha = 0.4f)),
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
            JoidyButton(onClick = onRetry, variant = JoidyButtonVariant.Ghost, compact = true) {
                Text("Retry")
            }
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
    JoidyButton(onClick = onRetry, modifier = Modifier.padding(top = 16.dp)) {
        Text("Retry")
    }
}

// ── Helpers ──────────────────────────────────────────────────────────────────

private fun NoteDto.matches(query: String): Boolean {
    val q = query.trim()
    return title.contains(q, ignoreCase = true) ||
        tags.any { it.contains(q, ignoreCase = true) } ||
        sourcePath?.contains(q, ignoreCase = true) == true
}

/** "5m ago" / "3d ago" / "2025-11-30" — server stamps are `isoformat()+"Z"`. */
internal fun relativeTime(iso: String?): String {
    if (iso == null) return ""
    val instant = runCatching { Instant.parse(iso) }.getOrNull()
        ?: runCatching { OffsetDateTime.parse(iso).toInstant() }.getOrNull()
        ?: return ""
    val d = Duration.between(instant, Instant.now())
    return when {
        d.isNegative || d.seconds < 60 -> "just now"
        d.toMinutes() < 60 -> "${d.toMinutes()}m ago"
        d.toHours() < 24 -> "${d.toHours()}h ago"
        d.toDays() < 7 -> "${d.toDays()}d ago"
        else -> iso.take(10)
    }
}
