package com.joidy.app.feature.settings

import android.os.Build
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.joidy.app.data.ClockStyle
import com.joidy.app.data.ThemeMode
import com.joidy.app.data.ThemeSettings
import com.joidy.app.data.ThemeStore
import com.joidy.app.ui.components.JoidyChip
import com.joidy.app.ui.components.JoidyTextField
import com.joidy.app.ui.theme.DEFAULT_TIME_SLOTS
import com.joidy.app.ui.theme.JoidyRadius
import com.joidy.app.ui.theme.JoidyTextStyles
import com.joidy.app.ui.theme.MAX_ACCENT_COLORS
import com.joidy.app.ui.theme.PALETTE_PRESETS
import com.joidy.app.ui.theme.PaletteContext
import com.joidy.app.ui.theme.PaletteResolution
import com.joidy.app.ui.theme.PaletteSlot
import com.joidy.app.ui.theme.PaletteSwitchMode
import com.joidy.app.ui.theme.PaletteSurfaces
import com.joidy.app.ui.theme.PaletteTheme
import com.joidy.app.ui.theme.PaletteVariant
import com.joidy.app.ui.theme.TIME_SLOT_IDS
import com.joidy.app.ui.theme.TimeSlot
import com.joidy.app.ui.theme.TimeSlotId
import com.joidy.app.ui.theme.getAccentWarnings
import com.joidy.app.ui.theme.getPalettePreset
import com.joidy.app.ui.theme.isValidHex
import com.joidy.app.ui.theme.joidy
import com.joidy.app.ui.theme.resolvePalette
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

private fun colorOf(hex: String): Color =
    runCatching { Color(android.graphics.Color.parseColor(hex)) }.getOrDefault(Color.Transparent)

/** Quick-pick swatches standing in for the web's native color input — one
 *  primary accent per preset plus the Joidy gold and a neutral. */
private val ACCENT_SWATCHES = listOf(
    "#c8a96e", "#e8834f", "#4aa8e0", "#6fbf73",
    "#e06a92", "#9d7bea", "#b0b3bd", "#f59e0b",
)

private val WEEKDAY_LABELS = listOf("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")

private val THEME_OPTIONS = listOf("auto" to "Auto", "light" to "Light", "dark" to "Dark")

/**
 * Appearance settings (#2775 → #2798): the web Settings → Appearance surface —
 * theme mode, dynamic color, palette presets with scheduled switching, the
 * accent-color trio, clock style and the 12/24h toggle. Opened from the
 * shell's top-bar menu.
 *
 * Every edit writes straight to [ThemeStore]; the settings flow re-emits and
 * `JoidyTheme` recomposes the whole app — so tapping a preset or accent is
 * the Android equivalent of the web's live preview (#1891).
 *
 * Icon packs are deliberately absent: Compose ports of lucide/phosphor are
 * too heavy for this surface — the decision and follow-up are documented in
 * the #2798 PR. Language is English-only (web has 12 locales — deferred).
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ThemeSettingsDialog(store: ThemeStore, onDismiss: () -> Unit) {
    val settings by store.settings.collectAsStateWithLifecycle(initialValue = ThemeSettings())
    val scope = rememberCoroutineScope()
    val dynamicSupported = Build.VERSION.SDK_INT >= Build.VERSION_CODES.S

    // Resolve exactly like JoidyTheme so previews show the active variant.
    val systemDark = isSystemInDarkTheme()
    val baseTheme = when (settings.mode) {
        ThemeMode.SYSTEM -> if (systemDark) PaletteTheme.DARK else PaletteTheme.LIGHT
        ThemeMode.LIGHT -> PaletteTheme.LIGHT
        ThemeMode.DARK -> PaletteTheme.DARK
    }
    val resolution = resolvePalette(
        settings.palette,
        PaletteContext.now(
            epochMillis = System.currentTimeMillis(),
            theme = baseTheme,
            systemTheme = if (systemDark) PaletteTheme.DARK else PaletteTheme.LIGHT,
        ),
    )
    val activeVariant = getPalettePreset(resolution.presetId).variant(resolution.theme)

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Appearance") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                // ── Theme mode ───────────────────────────────────────────
                SectionLabel("Theme")
                ThemeMode.entries.forEach { mode ->
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .selectable(
                                selected = settings.mode == mode,
                                onClick = { scope.launch { store.setMode(mode) } },
                                role = Role.RadioButton,
                            )
                            .padding(vertical = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        RadioButton(selected = settings.mode == mode, onClick = null)
                        Text(mode.label, Modifier.padding(start = 8.dp))
                    }
                }
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text("Dynamic color")
                        Text(
                            if (dynamicSupported) {
                                "Accent follows wallpaper — Joidy palette only"
                            } else {
                                "Requires Android 12+"
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Switch(
                        checked = settings.dynamicColor,
                        onCheckedChange = { scope.launch { store.setDynamicColor(it) } },
                        enabled = dynamicSupported,
                    )
                }

                PaletteSection(store, scope, settings, resolution)
                AccentSection(store, scope, settings, resolution.theme, activeVariant)
                ClockSection(store, scope, settings)

                // ── Icon pack (deferred — see #2798 PR notes) ────────────
                SectionLabel("Icon pack")
                Text(
                    "Material icons — the web's lucide/phosphor packs have no " +
                        "mature Compose equivalent; pack parity is deferred.",
                    style = MaterialTheme.typography.bodySmall,
                    color = joidy().textMuted,
                )
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) { Text("Done") }
        },
    )
}

@Composable
private fun SectionLabel(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.titleSmall,
        modifier = Modifier.padding(top = 16.dp, bottom = 6.dp),
    )
}

// ── Palette presets + scheduled switching ────────────────────────────────────

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun PaletteSection(
    store: ThemeStore,
    scope: CoroutineScope,
    settings: ThemeSettings,
    resolution: PaletteResolution,
) {
    val tokens = joidy()
    val prefs = settings.palette

    SectionLabel("Palette")

    // Preset gallery — the web's preset cards: mini preview (surfaces +
    // accent dots of the *resolved* theme variant) + name. Tap = select,
    // persisted instantly → whole-app re-theme. The active marker follows
    // the resolved palette (web marks paletteResolution.presetId).
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        PALETTE_PRESETS.forEach { preset ->
            PresetCard(
                name = preset.id.replaceFirstChar { it.uppercase() },
                variant = preset.variant(resolution.theme),
                selected = resolution.presetId == preset.id,
                onClick = { scope.launch { store.setPalettePreset(preset.id) } },
            )
        }
    }

    SectionLabel("Switching")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        PaletteSwitchMode.entries.forEach { mode ->
            JoidyChip(
                label = mode.id.replaceFirstChar { it.uppercase() },
                selected = prefs.switchMode == mode,
                onClick = { scope.launch { store.setPaletteSwitchMode(mode) } },
            )
        }
    }

    when (prefs.switchMode) {
        PaletteSwitchMode.TIME -> Column(Modifier.padding(top = 8.dp)) {
            TIME_SLOT_IDS.forEach { id ->
                TimeSlotRow(
                    id = id,
                    slot = prefs.timeSlots[id],
                    onHour = { h -> scope.launch { store.setTimeSlot(id, hour = h) } },
                    onPreset = { p -> scope.launch { store.setTimeSlot(id, presetId = p) } },
                    onTheme = { t ->
                        scope.launch {
                            if (t == null) store.setTimeSlot(id, clearTheme = true)
                            else store.setTimeSlot(id, theme = t)
                        }
                    },
                )
            }
        }
        PaletteSwitchMode.WEEKDAY -> Column(Modifier.padding(top = 8.dp)) {
            (0..6).forEach { day ->
                WeekdayRow(
                    day = day,
                    slot = prefs.weekdayMap[day],
                    onPreset = { p ->
                        scope.launch {
                            val cur = prefs.weekdayMap[day]
                            store.setWeekdaySlot(
                                day,
                                if (p == null) null else PaletteSlot(p, cur?.theme),
                            )
                        }
                    },
                    onTheme = { t ->
                        scope.launch {
                            val cur = prefs.weekdayMap[day] ?: return@launch
                            store.setWeekdaySlot(day, cur.copy(theme = t))
                        }
                    },
                )
            }
        }
        PaletteSwitchMode.ROTATE -> {
            val pool = prefs.rotatePool.ifEmpty { PALETTE_PRESETS.map { it.id } }
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier.padding(top = 8.dp),
            ) {
                PALETTE_PRESETS.forEach { preset ->
                    JoidyChip(
                        label = preset.id.replaceFirstChar { it.uppercase() },
                        selected = preset.id in pool,
                        onClick = { scope.launch { store.toggleRotatePoolPreset(preset.id) } },
                    )
                }
            }
            Text(
                "Rotates once per local day through the selected presets.",
                style = MaterialTheme.typography.bodySmall,
                color = tokens.textMuted,
                modifier = Modifier.padding(top = 6.dp),
            )
        }
        else -> Unit
    }
}

@Composable
private fun PresetCard(
    name: String,
    variant: PaletteVariant,
    selected: Boolean,
    onClick: () -> Unit,
) {
    val tokens = joidy()
    Surface(
        onClick = onClick,
        shape = RoundedCornerShape(JoidyRadius.Lg),
        color = if (selected) tokens.accentTint else Color.Transparent,
        border = BorderStroke(1.dp, if (selected) tokens.accent else tokens.border),
    ) {
        Column(
            modifier = Modifier.padding(8.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            // Web .preset-preview: bg tile with two text lines + accent dots.
            Box(
                Modifier
                    .width(72.dp)
                    .height(40.dp)
                    .clip(RoundedCornerShape(JoidyRadius.R))
                    .background(colorOf(variant.bg))
                    .border(1.dp, colorOf(variant.border), RoundedCornerShape(JoidyRadius.R))
                    .padding(6.dp),
            ) {
                Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Box(
                        Modifier
                            .width(30.dp)
                            .height(3.dp)
                            .background(colorOf(variant.textPrimary)),
                    )
                    Box(
                        Modifier
                            .width(20.dp)
                            .height(3.dp)
                            .background(colorOf(variant.textMuted)),
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(3.dp)) {
                        variant.accents.forEach { a ->
                            Box(
                                Modifier
                                    .size(5.dp)
                                    .clip(CircleShape)
                                    .background(colorOf(a)),
                            )
                        }
                    }
                }
            }
            Text(
                name,
                style = JoidyTextStyles.Mono,
                color = if (selected) tokens.accentText else tokens.textSecondary,
                modifier = Modifier.padding(top = 4.dp),
            )
        }
    }
}

@Composable
private fun TimeSlotRow(
    id: TimeSlotId,
    slot: TimeSlot?,
    onHour: (Int) -> Unit,
    onPreset: (String) -> Unit,
    onTheme: (PaletteTheme?) -> Unit,
) {
    val effective = slot ?: DEFAULT_TIME_SLOTS.getValue(id)
    var hourText by remember(effective.hour) {
        mutableStateOf(effective.hour.toString().padStart(2, '0'))
    }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            id.id.replaceFirstChar { it.uppercase() },
            style = JoidyTextStyles.Mono,
            modifier = Modifier.width(44.dp),
        )
        JoidyTextField(
            value = hourText,
            onValueChange = { raw ->
                val digits = raw.filter { it.isDigit() }.take(2)
                hourText = digits
                digits.toIntOrNull()?.let { if (it in 0..23) onHour(it) }
            },
            modifier = Modifier.width(64.dp),
            singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
        )
        MenuPicker(
            options = PALETTE_PRESETS.map { it.id to it.id.replaceFirstChar { c -> c.uppercase() } },
            selected = effective.presetId,
            onSelect = onPreset,
            modifier = Modifier.weight(1f),
        )
        MenuPicker(
            options = THEME_OPTIONS,
            selected = effective.theme?.name?.lowercase() ?: "auto",
            onSelect = { v -> onTheme(if (v == "auto") null else PaletteTheme.valueOf(v.uppercase())) },
        )
    }
}

@Composable
private fun WeekdayRow(
    day: Int,
    slot: PaletteSlot?,
    onPreset: (String?) -> Unit,
    onTheme: (PaletteTheme?) -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            WEEKDAY_LABELS[day],
            style = JoidyTextStyles.Mono,
            modifier = Modifier.width(44.dp),
        )
        MenuPicker(
            options = listOf("" to "Default") +
                PALETTE_PRESETS.map { it.id to it.id.replaceFirstChar { c -> c.uppercase() } },
            selected = slot?.presetId ?: "",
            onSelect = { v -> onPreset(v.ifBlank { null }) },
            modifier = Modifier.weight(1f),
        )
        if (slot != null) {
            MenuPicker(
                options = THEME_OPTIONS,
                selected = slot.theme?.name?.lowercase() ?: "auto",
                onSelect = { v -> onTheme(if (v == "auto") null else PaletteTheme.valueOf(v.uppercase())) },
            )
        }
    }
}

// ── Accent colors ────────────────────────────────────────────────────────────

@Composable
private fun AccentSection(
    store: ThemeStore,
    scope: CoroutineScope,
    settings: ThemeSettings,
    resolvedTheme: PaletteTheme,
    variant: PaletteVariant,
) {
    val tokens = joidy()
    // Working trio — user's picks when customized, else the active variant's
    // default accents (web applyResolution semantics).
    val working = if (settings.palette.customAccents && settings.accentColors.isNotEmpty()) {
        settings.accentColors
    } else {
        variant.accents
    }
    var editingIndex by remember { mutableIntStateOf(0) }
    // Coerced read — removing the last slot can leave the index stale.
    val editIdx = editingIndex.coerceIn(0, (working.size - 1).coerceAtLeast(0))
    val warnings = getAccentWarnings(
        working,
        resolvedTheme,
        PaletteSurfaces(bg = variant.bg, surface = variant.surface, text = variant.textPrimary),
    ).map { it.index }.toSet()

    SectionLabel("Accent colors")

    // Gradient preview bar (web .gradient-preview).
    Box(
        Modifier
            .fillMaxWidth()
            .height(22.dp)
            .clip(RoundedCornerShape(JoidyRadius.R))
            .background(
                Brush.horizontalGradient(
                    working.map { colorOf(it) }.ifEmpty { listOf(tokens.accent) },
                ),
            ),
    )
    Text(
        "Up to $MAX_ACCENT_COLORS colors — accents blend into a gradient.",
        style = MaterialTheme.typography.bodySmall,
        color = tokens.textMuted,
        modifier = Modifier.padding(top = 4.dp, bottom = 8.dp),
    )

    working.forEachIndexed { i, color ->
        AccentRow(
            index = i,
            color = color,
            editing = editIdx == i,
            warned = i in warnings,
            removable = working.size > 1,
            onFocus = { editingIndex = i },
            onHex = { hex -> scope.launch { store.setAccentColors(working.set(i, hex)) } },
            onRemove = {
                scope.launch { store.setAccentColors(working.filterIndexed { j, _ -> j != i }) }
            },
        )
    }

    if (warnings.isNotEmpty()) {
        Row(
            modifier = Modifier.padding(top = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Icon(
                Icons.Filled.Warning,
                contentDescription = null,
                tint = tokens.warning,
                modifier = Modifier.size(12.dp),
            )
            Text(
                "Low contrast against the ${resolvedTheme.name.lowercase()} background",
                style = MaterialTheme.typography.bodySmall,
                color = tokens.warning,
            )
        }
    }

    // Quick-pick swatches → apply to the selected slot.
    Row(
        modifier = Modifier.padding(top = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        ACCENT_SWATCHES.forEach { swatch ->
            Box(
                Modifier
                    .size(24.dp)
                    .clip(CircleShape)
                    .background(colorOf(swatch))
                    .border(1.dp, tokens.border, CircleShape)
                    .selectable(
                        selected = false,
                        onClick = {
                            scope.launch {
                                store.setAccentColors(working.set(editIdx, swatch))
                            }
                        },
                        role = Role.Button,
                    ),
            )
        }
    }

    Row(
        modifier = Modifier.padding(top = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (working.size < MAX_ACCENT_COLORS) {
            JoidyChip(
                label = "Add color",
                onClick = {
                    scope.launch { store.setAccentColors(working + working.last()) }
                },
                trailing = { Icon(Icons.Filled.Add, contentDescription = null, Modifier.size(12.dp)) },
            )
        }
        if (settings.palette.customAccents) {
            JoidyChip(
                label = "Reset to preset",
                onClick = { scope.launch { store.resetAccentsToPreset() } },
            )
        }
    }
}

@Composable
private fun AccentRow(
    index: Int,
    color: String,
    editing: Boolean,
    warned: Boolean,
    removable: Boolean,
    onFocus: () -> Unit,
    onHex: (String) -> Unit,
    onRemove: () -> Unit,
) {
    val tokens = joidy()
    var hexText by remember(color) { mutableStateOf(color) }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 3.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            "${index + 1}",
            style = JoidyTextStyles.Mono,
            color = tokens.textMuted,
            modifier = Modifier.width(12.dp),
        )
        Box(
            Modifier
                .size(26.dp)
                .clip(RoundedCornerShape(JoidyRadius.R))
                .background(colorOf(color))
                .border(
                    width = if (editing) 2.dp else 1.dp,
                    color = if (editing) tokens.accent else tokens.border,
                    shape = RoundedCornerShape(JoidyRadius.R),
                )
                .selectable(selected = editing, onClick = onFocus, role = Role.Button),
        )
        JoidyTextField(
            value = hexText,
            onValueChange = { raw ->
                hexText = raw
                val full = if (raw.startsWith("#")) raw.trim() else "#${raw.trim()}"
                if (isValidHex(full)) onHex(full.lowercase())
            },
            modifier = Modifier.weight(1f),
            singleLine = true,
            isError = !isValidHex(
                if (hexText.startsWith("#")) hexText.trim() else "#${hexText.trim()}",
            ),
        )
        if (warned) {
            Icon(
                Icons.Filled.Warning,
                contentDescription = "Low contrast",
                tint = tokens.warning,
                modifier = Modifier.size(14.dp),
            )
        }
        if (removable) {
            IconButton(onClick = onRemove, modifier = Modifier.size(28.dp)) {
                Icon(
                    Icons.Filled.Close,
                    contentDescription = "Remove color",
                    tint = tokens.textMuted,
                    modifier = Modifier.size(14.dp),
                )
            }
        }
    }
}

private fun List<String>.set(index: Int, value: String): List<String> =
    mapIndexed { i, c -> if (i == index) value else c }

// ── Clock ────────────────────────────────────────────────────────────────────

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ClockSection(
    store: ThemeStore,
    scope: CoroutineScope,
    settings: ThemeSettings,
) {
    val tokens = joidy()

    SectionLabel("Clock style")
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        ClockStyle.entries.forEach { style ->
            JoidyChip(
                label = style.label,
                selected = settings.clockStyle == style,
                onClick = { scope.launch { store.setClockStyle(style) } },
            )
        }
    }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(top = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text("Time format", modifier = Modifier.weight(1f))
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            JoidyChip(
                label = "24h",
                selected = settings.use24Hour,
                onClick = { scope.launch { store.setUse24Hour(true) } },
            )
            JoidyChip(
                label = "12h",
                selected = !settings.use24Hour,
                onClick = { scope.launch { store.setUse24Hour(false) } },
            )
        }
    }
    Text(
        "Stored for clock faces and widgets — no in-app clock uses it yet.",
        style = MaterialTheme.typography.bodySmall,
        color = tokens.textMuted,
        modifier = Modifier.padding(top = 6.dp),
    )
}

// ── Shared dropdown picker ───────────────────────────────────────────────────

@Composable
private fun MenuPicker(
    options: List<Pair<String, String>>,
    selected: String,
    onSelect: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    val tokens = joidy()
    var open by remember { mutableStateOf(false) }
    Box(modifier) {
        Surface(
            onClick = { open = true },
            shape = RoundedCornerShape(JoidyRadius.Full),
            color = Color.Transparent,
            border = BorderStroke(1.dp, tokens.border),
        ) {
            Text(
                options.firstOrNull { it.first == selected }?.second ?: selected,
                style = JoidyTextStyles.Mono,
                color = tokens.textSecondary,
                modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
            )
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            options.forEach { (value, label) ->
                DropdownMenuItem(
                    text = { Text(label, style = JoidyTextStyles.Mono) },
                    onClick = {
                        open = false
                        onSelect(value)
                    },
                )
            }
        }
    }
}
