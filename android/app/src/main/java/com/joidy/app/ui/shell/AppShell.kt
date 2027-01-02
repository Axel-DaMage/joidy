package com.joidy.app.ui.shell

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.DateRange
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import com.joidy.app.AppContainer
import com.joidy.app.data.ServerProfile
import com.joidy.app.feature.capture.CaptureScreen
import com.joidy.app.feature.chat.ChatScreen
import com.joidy.app.feature.focus.FocusScreen
import com.joidy.app.feature.lock.LockSettingsDialog
import com.joidy.app.feature.notes.NoteDetailScreen
import com.joidy.app.feature.notes.NotesRepository
import com.joidy.app.feature.notes.NotesScreen
import com.joidy.app.feature.permissions.PermissionCenterScreen
import com.joidy.app.feature.settings.ThemeSettingsDialog
import com.joidy.app.feature.sync.SyncConflictsDialog
import com.joidy.app.feature.timers.TimerOverlay
import com.joidy.app.feature.timers.TimerScreen
import com.joidy.app.feature.timers.TimerService
import com.joidy.app.feature.today.TodayScreen
import com.joidy.app.feature.update.UpdateDialog
import com.joidy.app.net.WsClient
import com.joidy.app.ui.theme.JoidyTextStyles
import com.joidy.app.ui.theme.joidy
import kotlinx.coroutines.launch

private data class Tab(
    val route: String,
    val label: String,
    val icon: @Composable () -> Unit,
    val featureIssue: String,
)

private val TABS = listOf(
    Tab("focus", "Focus", { Icon(Icons.Filled.PlayArrow, contentDescription = null) }, "#2735"),
    Tab("capture", "Capture", { Icon(Icons.Filled.Add, contentDescription = null) }, "#2736"),
    // Notes sits next to Capture — capture's "view all notes" links here
    // (#2795). Five tabs is still fine for M3 NavigationBar.
    Tab("notes", "Notes", { Icon(Icons.AutoMirrored.Filled.List, contentDescription = null) }, "#2795"),
    Tab("today", "Today", { Icon(Icons.Filled.DateRange, contentDescription = null) }, "#2737"),
    Tab("chat", "Chat", { Icon(Icons.AutoMirrored.Filled.Send, contentDescription = null) }, "#2736"),
)

/**
 * App shell: top bar (Joidy + active profile + WS status + menu) over a
 * bottom-nav scaffold. Feature screens land in #2735–#2738 — this is the
 * navigation skeleton and the realtime connection owner.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AppShell(
    profile: ServerProfile,
    container: AppContainer,
    captureLink: String? = null,
    onCaptureLinkConsumed: () -> Unit = {},
) {
    val navController = rememberNavController()
    val scope = rememberCoroutineScope()
    // Notes gateway (#2795): shared between the list tab and the detail route
    // so saves/deletes revalidate the list via NotesRepository.changes. The
    // #2794 sync engine will put its Room cache behind this same surface.
    val notesRepo = remember(container.apiFactory) { NotesRepository(container.apiFactory) }
    val wsState by container.wsClient.connection.collectAsStateWithLifecycle()
    // Offline write queue (#2794, generalized from the #2777 capture outbox):
    // badge the Capture tab with sends still waiting to go out.
    val queueEntries = container.sync.queue.collectAsStateWithLifecycle(initialValue = emptyList()).value
    val outboxPending = queueEntries.count { it.status == com.joidy.app.sync.STATUS_PENDING }
    // Conflict surface (#2794): writes the server refused with 409 wait for an
    // explicit keep-mine/keep-server choice — the menu row appears only when
    // there is something to resolve.
    val syncConflicts = container.sync.conflicts.collectAsStateWithLifecycle(initialValue = emptyList()).value
    var conflictsDialogOpen by remember { mutableStateOf(false) }
    val profiles by container.profileStore.profiles.collectAsStateWithLifecycle(initialValue = emptyList())
    var menuOpen by remember { mutableStateOf(false) }
    var themeDialogOpen by remember { mutableStateOf(false) }
    var lockDialogOpen by remember { mutableStateOf(false) }
    // Update check (#2780): fires once per session (remote call throttled to
    // 24h inside UpdateChecker); pending → the dialog below.
    val pendingUpdate by container.updates.pending.collectAsStateWithLifecycle()

    // The /ws connection lives while the shell is shown — real-time events
    // drive the surfaces added in later issues. While the timers service is
    // foreground (#2738) it holds the connection for the notification bridge,
    // so the shell only stops it when no service owns it.
    LaunchedEffect(profile.id) {
        container.wsClient.start()
        container.timers.ensureService()
        container.updates.onSessionStart()
        // Home-screen widgets (#2796): snapshot refresh on app foreground +
        // WS gamification-event invalidation; idempotent.
        container.widgets.start()
    }
    DisposableEffect(Unit) {
        onDispose { if (!TimerService.isRunning) container.wsClient.stop() }
    }

    // Notification deep-links (#2738): a tapped notification lands here as a
    // nav route ("timer", "today", "capture", …); consumed once.
    LaunchedEffect(Unit) {
        container.deepLinkRoute.collect { route ->
            if (route != null) {
                container.deepLinkRoute.value = null
                runCatching { navController.navigate(route) { launchSingleTop = true } }
            }
        }
    }

    // A launcher-shortcut deep link targets the capture tab (#2736). Await a
    // frame first so NavHost's graph is guaranteed set before navigating.
    LaunchedEffect(captureLink) {
        if (captureLink != null) {
            withFrameNanos { }
            navController.navigate("capture") { launchSingleTop = true }
        }
    }

    val tokens = joidy()

    Scaffold(
        containerColor = tokens.bg,
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text("Joidy", style = MaterialTheme.typography.titleMedium)
                        Text(
                            profile.name,
                            style = JoidyTextStyles.Caption,
                            color = tokens.textMuted,
                        )
                    }
                },
                actions = {
                    ConnectionDot(wsState)
                    IconButton(onClick = { menuOpen = true }) {
                        Icon(Icons.Filled.MoreVert, contentDescription = "Menu")
                    }
                    DropdownMenu(expanded = menuOpen, onDismissRequest = { menuOpen = false }) {
                        profiles.filter { it.id != profile.id }.forEach { p ->
                            DropdownMenuItem(
                                text = { Text("${p.name} — ${p.baseUrl}") },
                                onClick = {
                                    menuOpen = false
                                    scope.launch { container.sessionManager.switchProfile(p) }
                                },
                            )
                        }
                        DropdownMenuItem(
                            text = { Text("Appearance") },
                            onClick = {
                                menuOpen = false
                                themeDialogOpen = true
                            },
                        )
                        DropdownMenuItem(
                            text = { Text("Permissions") },
                            onClick = {
                                menuOpen = false
                                navController.navigate("permissions") { launchSingleTop = true }
                            },
                        )
                        DropdownMenuItem(
                            text = { Text("App lock") },
                            onClick = {
                                menuOpen = false
                                lockDialogOpen = true
                            },
                        )
                        if (syncConflicts.isNotEmpty()) {
                            DropdownMenuItem(
                                text = { Text("Sync conflicts (${syncConflicts.size})") },
                                onClick = {
                                    menuOpen = false
                                    conflictsDialogOpen = true
                                },
                            )
                        }
                        DropdownMenuItem(
                            text = { Text("Add server") },
                            onClick = {
                                menuOpen = false
                                scope.launch { container.sessionManager.addServer() }
                            },
                        )
                        DropdownMenuItem(
                            text = { Text("Sign out") },
                            onClick = {
                                menuOpen = false
                                scope.launch { container.sessionManager.logout(container.apiFactory) }
                            },
                        )
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = tokens.bg,
                    titleContentColor = tokens.textPrimary,
                    actionIconContentColor = tokens.textSecondary,
                ),
            )
        },
        bottomBar = {
            NavigationBar(containerColor = tokens.surface) {
                val backStackEntry by navController.currentBackStackEntryAsState()
                val currentRoute = backStackEntry?.destination?.route
                TABS.forEach { tab ->
                    NavigationBarItem(
                        selected = currentRoute == tab.route,
                        onClick = {
                            navController.navigate(tab.route) {
                                popUpTo(navController.graph.findStartDestination().id) {
                                    saveState = true
                                }
                                launchSingleTop = true
                                restoreState = true
                            }
                        },
                        icon = {
                            if (tab.route == "capture" && outboxPending > 0) {
                                BadgedBox(badge = { Badge { Text("$outboxPending") } }) {
                                    tab.icon()
                                }
                            } else {
                                tab.icon()
                            }
                        },
                        label = { Text(tab.label) },
                        colors = NavigationBarItemDefaults.colors(
                            // .nav-item.active twin — the xp-tint pill.
                            indicatorColor = tokens.accentTint,
                            selectedIconColor = tokens.accentText,
                            selectedTextColor = tokens.accentText,
                            unselectedIconColor = tokens.textMuted,
                            unselectedTextColor = tokens.textMuted,
                        ),
                    )
                }
            }
        },
    ) { padding ->
        Box(Modifier.padding(padding)) {
            NavHost(
                navController = navController,
                startDestination = TABS.first().route,
            ) {
                TABS.forEach { tab ->
                    composable(tab.route) {
                        when (tab.route) {
                            "focus" -> FocusScreen(
                                onOpenPermissions = {
                                    navController.navigate("permissions") { launchSingleTop = true }
                                },
                            )
                            "today" -> TodayScreen(container)
                            "capture" -> CaptureScreen(
                                apiFactory = container.apiFactory,
                                sync = container.sync,
                                deepLink = captureLink,
                                onDeepLinkConsumed = onCaptureLinkConsumed,
                                onViewAllNotes = {
                                    navController.navigate("notes") {
                                        popUpTo(navController.graph.findStartDestination().id) {
                                            saveState = true
                                        }
                                        launchSingleTop = true
                                        restoreState = true
                                    }
                                },
                            )
                            "notes" -> NotesScreen(
                                repo = notesRepo,
                                onOpenNote = { id ->
                                    navController.navigate("note/$id") { launchSingleTop = true }
                                },
                            )
                            "chat" -> ChatScreen(
                                profile = profile,
                                apiFactory = container.apiFactory,
                            )
                            else -> PlaceholderScreen(label = tab.label, featureIssue = tab.featureIssue)
                        }
                    }
                }
                // Hidden timers destination (#2738): notification deep-links
                // and the overlay chip, not a bottom-nav tab.
                composable("timer") { TimerScreen(container.timers) }
                // Note reader/editor (#2795): reached from the notes tab,
                // wikilink hops, and "note/<id>" deep-link routes.
                composable(
                    route = "note/{noteId}",
                    arguments = listOf(navArgument("noteId") { type = NavType.IntType }),
                ) { backStackEntry ->
                    NoteDetailScreen(
                        repo = notesRepo,
                        noteId = backStackEntry.arguments?.getInt("noteId") ?: return@composable,
                        onBack = { navController.popBackStack() },
                        onOpenNote = { id ->
                            navController.navigate("note/$id") { launchSingleTop = true }
                        },
                    )
                }
                // Guided permission center (#2784): overflow-menu destination,
                // also deep-linked from Focus Mode's grant card.
                composable("permissions") {
                    PermissionCenterScreen(onBack = { navController.popBackStack() })
                }
            }
            TimerOverlay(
                controller = container.timers,
                onOpenTimer = { navController.navigate("timer") { launchSingleTop = true } },
            )
        }
    }

    if (themeDialogOpen) {
        ThemeSettingsDialog(
            store = container.themeStore,
            onDismiss = { themeDialogOpen = false },
        )
    }
    if (lockDialogOpen) {
        LockSettingsDialog(
            store = container.lockStore,
            onDismiss = { lockDialogOpen = false },
        )
    }

    if (conflictsDialogOpen && syncConflicts.isNotEmpty()) {
        SyncConflictsDialog(
            conflicts = syncConflicts,
            onKeepMine = { id ->
                scope.launch { container.sync.resolveConflict(id, keepLocal = true) }
            },
            onKeepServer = { id ->
                scope.launch { container.sync.resolveConflict(id, keepLocal = false) }
            },
            onDismiss = { conflictsDialogOpen = false },
        )
    }

    pendingUpdate?.let { update ->
        UpdateDialog(
            update = update,
            onClose = { skipThisVersion ->
                if (skipThisVersion) {
                    scope.launch { container.updates.skipVersion(update.version) }
                } else {
                    container.updates.dismiss()
                }
            },
        )
    }
}

@Composable
private fun ConnectionDot(state: WsClient.Connection) {
    val (color, label) = when (state) {
        WsClient.Connection.Connected ->
            MaterialTheme.colorScheme.primary to "Connected"
        WsClient.Connection.Connecting ->
            MaterialTheme.colorScheme.secondary to "Connecting"
        WsClient.Connection.Disconnected ->
            MaterialTheme.colorScheme.error to "Disconnected"
    }
    // Colour alone carried this signal — announced to TalkBack (#2779).
    Box(
        Modifier
            .padding(horizontal = 8.dp)
            .size(10.dp)
            .clip(CircleShape)
            .background(color)
            .semantics { contentDescription = "Realtime connection: $label" },
    )
}

@Composable
private fun PlaceholderScreen(label: String, featureIssue: String) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(24.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(label, style = MaterialTheme.typography.headlineMedium)
        Text(
            "This surface is implemented in $featureIssue.",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center,
        )
    }
}
