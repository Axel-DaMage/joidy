package com.joidy.app.feature.notes

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.joidy.app.ui.components.JoidyButton
import com.joidy.app.ui.components.JoidyButtonVariant
import com.joidy.app.ui.components.JoidyCard
import com.joidy.app.ui.components.JoidyChip
import com.joidy.app.ui.components.JoidyIconButton
import com.joidy.app.ui.components.JoidySectionHeader
import com.joidy.app.ui.components.JoidyStatus
import com.joidy.app.ui.components.JoidyStatusPill
import com.joidy.app.ui.components.JoidyTag
import com.joidy.app.ui.components.JoidyTextField
import com.joidy.app.ui.theme.JoidyTextStyles
import com.joidy.app.ui.theme.joidy
import kotlinx.coroutines.launch

/**
 * Note reader + editor (#2795). Read mode renders markdown via
 * [NoteMarkdown] (wikilinks resolve by title — best effort, see
 * [NotesRepository.findNoteIdByTitle]); Edit mode is a plain markdown
 * editor (title / comma-separated tags / mono content) with a 2s debounced
 * autosave + explicit Save. Back with unsaved changes asks first.
 */
@Composable
fun NoteDetailScreen(
    repo: NotesRepository,
    noteId: Int,
    onBack: () -> Unit,
    onOpenNote: (Int) -> Unit,
) {
    val vm: NoteDetailViewModel = viewModel(
        key = "note-$noteId",
        factory = viewModelFactory {
            initializer { NoteDetailViewModel(repo, noteId) }
        },
    )
    val state by vm.ui.collectAsStateWithLifecycle()
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }

    var editing by remember { mutableStateOf(false) }
    var confirmDiscard by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf(false) }
    var exitAfterSave by remember { mutableStateOf(false) }

    // Dirty guard: back (gesture or arrow) asks before dropping edits.
    BackHandler(enabled = state.dirty && !state.deleted) { confirmDiscard = true }

    // "Save & close" — leave once the write confirmed clean.
    LaunchedEffect(exitAfterSave, state.dirty, state.saving) {
        if (exitAfterSave && !state.dirty && !state.saving) onBack()
    }
    LaunchedEffect(state.deleted) { if (state.deleted) onBack() }
    LaunchedEffect(state.deleteFailed) {
        if (state.deleteFailed) snackbar.showSnackbar("Couldn't delete the note — try again.")
    }

    fun tryExit() {
        if (state.dirty) confirmDiscard = true else onBack()
    }

    Box(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize()) {
            // Header — back, save state, mode toggle, delete.
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 8.dp, vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                JoidyIconButton(onClick = ::tryExit) {
                    Icon(
                        Icons.AutoMirrored.Filled.ArrowBack,
                        contentDescription = "Back",
                    )
                }
                SavePill(state)
                Row(
                    modifier = Modifier.weight(1f),
                    horizontalArrangement = Arrangement.End,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    if (state.note != null) {
                        JoidyChip(
                            label = "Read",
                            selected = !editing,
                            onClick = { editing = false },
                        )
                        JoidyChip(
                            label = "Edit",
                            selected = editing,
                            onClick = { editing = true },
                        )
                        if (editing) {
                            JoidyButton(
                                onClick = vm::save,
                                enabled = state.dirty && !state.saving,
                                compact = true,
                            ) { Text("Save") }
                        }
                        JoidyIconButton(
                            onClick = { confirmDelete = true },
                            enabled = !state.deleting,
                        ) {
                            Icon(
                                Icons.Filled.Delete,
                                contentDescription = "Delete note",
                                tint = joidy().textSecondary,
                            )
                        }
                    }
                }
            }

            when {
                state.loading -> CenteredState { CircularProgressIndicator() }
                state.error != null -> CenteredState {
                    Icon(
                        Icons.Filled.Warning,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.error,
                        modifier = Modifier.size(40.dp),
                    )
                    Text(
                        state.error.orEmpty(),
                        style = MaterialTheme.typography.bodyMedium,
                        textAlign = TextAlign.Center,
                        modifier = Modifier.padding(top = 12.dp),
                    )
                    if (state.notFound) {
                        JoidyButton(onClick = onBack, modifier = Modifier.padding(top = 16.dp)) {
                            Text("Go back")
                        }
                    } else {
                        JoidyButton(onClick = vm::load, modifier = Modifier.padding(top = 16.dp)) {
                            Text("Retry")
                        }
                    }
                }
                editing -> EditorBody(state, vm)
                else -> ReaderBody(
                    state = state,
                    onOpenNote = onOpenNote,
                    onWikilink = { title ->
                        scope.launch {
                            val id = repo.findNoteIdByTitle(title)
                            if (id != null) onOpenNote(id) else {
                                snackbar.showSnackbar("No note titled \"$title\"")
                            }
                        }
                    },
                )
            }
        }
        SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter))
    }

    if (confirmDiscard) {
        AlertDialog(
            onDismissRequest = { confirmDiscard = false },
            title = { Text("Unsaved changes") },
            text = { Text("Save before leaving, or discard them?") },
            confirmButton = {
                JoidyButton(
                    compact = true,
                    onClick = {
                        confirmDiscard = false
                        exitAfterSave = true
                        vm.save()
                    },
                ) { Text("Save & close") }
            },
            dismissButton = {
                Row {
                    TextButton(onClick = { confirmDiscard = false }) { Text("Keep editing") }
                    TextButton(
                        onClick = {
                            confirmDiscard = false
                            onBack()
                        },
                    ) { Text("Discard", color = MaterialTheme.colorScheme.error) }
                }
            },
        )
    }

    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text("Delete note?") },
            text = {
                Text(
                    "\"${state.note?.title ?: ""}\" will be permanently deleted.",
                )
            },
            confirmButton = {
                JoidyButton(
                    compact = true,
                    enabled = !state.deleting,
                    onClick = {
                        confirmDelete = false
                        vm.delete()
                    },
                ) { Text("Delete") }
            },
            dismissButton = {
                TextButton(onClick = { confirmDelete = false }) { Text("Cancel") }
            },
        )
    }
}

@Composable
private fun SavePill(state: NoteDetailViewModel.UiState) {
    when {
        state.saving -> JoidyStatusPill(JoidyStatus.Warn, "saving")
        state.saveFailed -> JoidyStatusPill(JoidyStatus.Error, "save failed")
        state.dirty -> JoidyStatusPill(JoidyStatus.Warn, "unsaved")
        state.note != null -> JoidyStatusPill(JoidyStatus.On, "saved")
    }
}

@Composable
private fun ReaderBody(
    state: NoteDetailViewModel.UiState,
    onOpenNote: (Int) -> Unit,
    onWikilink: (String) -> Unit,
) {
    val note = state.note ?: return
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(note.title.ifBlank { "(untitled)" }, style = MaterialTheme.typography.headlineSmall)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (note.source.isNotBlank() && note.source != "joidy") {
                JoidyStatusPill(JoidyStatus.Off, note.source)
            }
            note.sourcePath?.let { path ->
                Text(
                    path,
                    style = JoidyTextStyles.Mono,
                    color = joidy().textMuted,
                    maxLines = 1,
                )
            }
        }
        Text(
            "Updated ${relativeTime(note.updatedAt)} · created ${relativeTime(note.createdAt)}",
            style = JoidyTextStyles.Caption,
            color = joidy().textMuted,
        )
        if (note.tags.isNotEmpty()) {
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                note.tags.forEach { JoidyTag("#$it") }
            }
        }
        if (note.content.isBlank()) {
            Text(
                "This note is empty.",
                style = MaterialTheme.typography.bodyMedium,
                color = joidy().textMuted,
            )
        } else {
            NoteMarkdown(content = note.content, onWikilink = onWikilink)
        }
        if (state.backlinks.isNotEmpty()) {
            JoidySectionHeader(title = "Linked from", modifier = Modifier.padding(top = 8.dp))
            state.backlinks.forEach { backlink ->
                JoidyCard(
                    compact = true,
                    onClick = { onOpenNote(backlink.id) },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text(
                        backlink.title.ifBlank { "(untitled)" },
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }
        }
    }
}

@Composable
private fun EditorBody(
    state: NoteDetailViewModel.UiState,
    vm: NoteDetailViewModel,
) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        JoidyTextField(
            value = state.title,
            onValueChange = vm::onTitleChange,
            label = { Text("Title") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        JoidyTextField(
            value = state.tagsText,
            onValueChange = vm::onTagsChange,
            label = { Text("Tags") },
            placeholder = { Text("comma, separated, tags") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        JoidyTextField(
            value = state.content,
            onValueChange = vm::onContentChange,
            label = { Text("Content (markdown)") },
            minLines = 14,
            textStyle = JoidyTextStyles.Mono,
            modifier = Modifier.fillMaxWidth(),
        )
        Text(
            "Autosaves 2s after you stop typing.",
            style = JoidyTextStyles.Caption,
            color = joidy().textMuted,
        )
    }
}

@Composable
private fun CenteredState(content: @Composable () -> Unit) {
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
