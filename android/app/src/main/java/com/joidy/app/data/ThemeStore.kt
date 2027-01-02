package com.joidy.app.data

import android.content.Context
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.joidy.app.ui.theme.DEFAULT_PRESET_ID
import com.joidy.app.ui.theme.DEFAULT_TIME_SLOTS
import com.joidy.app.ui.theme.MAX_ACCENT_COLORS
import com.joidy.app.ui.theme.PALETTE_PRESETS
import com.joidy.app.ui.theme.PalettePrefs
import com.joidy.app.ui.theme.PaletteSlot
import com.joidy.app.ui.theme.PaletteSwitchMode
import com.joidy.app.ui.theme.PaletteTheme
import com.joidy.app.ui.theme.PaletteVariant
import com.joidy.app.ui.theme.TIME_SLOT_IDS
import com.joidy.app.ui.theme.TimeSlot
import com.joidy.app.ui.theme.TimeSlotId
import com.joidy.app.ui.theme.clampHour
import com.joidy.app.ui.theme.isPalettePresetId
import com.joidy.app.ui.theme.isValidHex
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

enum class ThemeMode(val label: String) {
    SYSTEM("System"),
    LIGHT("Light"),
    DARK("Dark"),
}

/** Web `CLOCK_STYLES` (#707) — ids match `utils/clock.ts` verbatim. The
 *  Android app has no clock face yet (widgets are #2796's scope); the
 *  preference is persisted + exposed now so those consumers read the same
 *  value the web stores in `appearance.clockStyle`. */
enum class ClockStyle(val id: String, val label: String) {
    DIGITAL("digital", "Digital"),
    CIRCULAR("circular", "Circular"),
    MATERIAL("material", "Material"),
    MINIMALIST("minimalist", "Minimalist"),
    FLIP("flip", "Flip"),
    BINARY("binary", "Binary");

    companion object {
        fun fromId(id: String?): ClockStyle =
            entries.firstOrNull { it.id == id } ?: DIGITAL
    }
}

data class ThemeSettings(
    val mode: ThemeMode = ThemeMode.SYSTEM,
    // Defaults ON; only takes effect on API 31+ (gated at use site in
    // JoidyTheme — the preference itself is harmless on older devices).
    val dynamicColor: Boolean = true,
    // ── Personalization (#2798) ──────────────────────────────────────────
    // The user's hand-picked accent trio (web `joidy-accent-colors`). Empty
    // = never customized — `palette.customAccents` stays the authority on
    // whether these win over a preset's default trio.
    val accentColors: List<String> = emptyList(),
    val palette: PalettePrefs = PalettePrefs(),
    val clockStyle: ClockStyle = ClockStyle.DIGITAL,
    val use24Hour: Boolean = true,
)

// App-wide UI preferences (#2775, extended #2798). Same Preferences
// DataStore mechanism as ProfileStore; theme + personalization + clock all
// live in the single "settings" file — the palette/clock fields are still
// appearance prefs, and DataStore allows only one store per file. Writes are
// user-initiated and rare, so sharing the file never contends.
private val Context.settingsDataStore by preferencesDataStore(name = "settings")

class ThemeStore(private val context: Context) {

    val settings: Flow<ThemeSettings> =
        context.settingsDataStore.data.map { prefs ->
            ThemeSettings(
                mode = prefs[KEY_MODE]
                    ?.let { runCatching { ThemeMode.valueOf(it) }.getOrNull() }
                    ?: ThemeMode.SYSTEM,
                dynamicColor = prefs[KEY_DYNAMIC_COLOR] ?: true,
                accentColors = decodeAccentColors(prefs[KEY_ACCENT_COLORS]),
                palette = PalettePrefs(
                    presetId = prefs[KEY_PALETTE_PRESET]
                        ?.takeIf(::isPalettePresetId)
                        ?: DEFAULT_PRESET_ID,
                    switchMode = PaletteSwitchMode.fromId(prefs[KEY_PALETTE_MODE])
                        ?: PaletteSwitchMode.FIXED,
                    customAccents = prefs[KEY_CUSTOM_ACCENTS] ?: false,
                    timeSlots = decodeTimeSlots(prefs[KEY_TIME_SLOTS]),
                    weekdayMap = decodeWeekdayMap(prefs[KEY_WEEKDAY_MAP]),
                    rotatePool = decodeRotatePool(prefs[KEY_ROTATE_POOL]),
                ),
                clockStyle = ClockStyle.fromId(prefs[KEY_CLOCK_STYLE]),
                use24Hour = prefs[KEY_USE_24H] ?: true,
            )
        }

    suspend fun setMode(mode: ThemeMode) {
        context.settingsDataStore.edit { it[KEY_MODE] = mode.name }
    }

    suspend fun setDynamicColor(enabled: Boolean) {
        context.settingsDataStore.edit { it[KEY_DYNAMIC_COLOR] = enabled }
    }

    // ── Accent colors (#2798) ────────────────────────────────────────────
    // Mutations take the whole working trio (the dialog computes it from
    // the resolved variant's accents + the stored overrides, mirroring the
    // web accentColors store's setColor/addColor/removeColor guards: valid
    // hex only, 1–3 slots, add duplicates the last slot, min one color).

    /** Any manual accent edit flips `customAccents` on — the user's trio
     *  then overrides every preset's accents until [resetAccentsToPreset]
     *  (web stores/palettes.ts semantics). */
    suspend fun setAccentColors(colors: List<String>) {
        val normalized = colors.map { it.trim().lowercase() }
            .filter(::isValidHex)
            .take(MAX_ACCENT_COLORS)
        context.settingsDataStore.edit { prefs ->
            if (normalized.isEmpty()) {
                prefs.remove(KEY_ACCENT_COLORS)
                prefs[KEY_CUSTOM_ACCENTS] = false
            } else {
                prefs[KEY_ACCENT_COLORS] = normalized.joinToString(",")
                prefs[KEY_CUSTOM_ACCENTS] = true
            }
        }
    }

    /** Drop the custom-accent override — the active preset's trio applies
     *  again (web `resetAccentsToPreset`). The stored picks are cleared too;
     *  keeping them would silently resurface on the next preset edit. */
    suspend fun resetAccentsToPreset() {
        context.settingsDataStore.edit { prefs ->
            prefs.remove(KEY_ACCENT_COLORS)
            prefs[KEY_CUSTOM_ACCENTS] = false
        }
    }

    // ── Palette presets + switching (#2798) ─────────────────────────────

    suspend fun setPalettePreset(id: String) {
        if (!isPalettePresetId(id)) return
        context.settingsDataStore.edit { it[KEY_PALETTE_PRESET] = id }
    }

    suspend fun setPaletteSwitchMode(mode: PaletteSwitchMode) {
        context.settingsDataStore.edit { it[KEY_PALETTE_MODE] = mode.id }
    }

    suspend fun setTimeSlot(
        id: TimeSlotId,
        hour: Int? = null,
        presetId: String? = null,
        theme: PaletteTheme? = null,
        clearTheme: Boolean = false,
    ) {
        context.settingsDataStore.edit { prefs ->
            val slots = decodeTimeSlots(prefs[KEY_TIME_SLOTS]).toMutableMap()
            val cur = slots.getValue(id)
            slots[id] = TimeSlot(
                hour = hour?.let { clampHour(it, cur.hour) } ?: cur.hour,
                presetId = presetId?.takeIf(::isPalettePresetId) ?: cur.presetId,
                theme = if (clearTheme) null else theme ?: cur.theme,
            )
            prefs[KEY_TIME_SLOTS] = encodeTimeSlots(slots)
        }
    }

    /** `slot == null` removes the override (day falls back to the fixed
     *  preset) — web `setWeekdaySlot` semantics. */
    suspend fun setWeekdaySlot(day: Int, slot: PaletteSlot?) {
        if (day !in 0..6) return
        context.settingsDataStore.edit { prefs ->
            val map = decodeWeekdayMap(prefs[KEY_WEEKDAY_MAP]).toMutableMap()
            if (slot == null || !isPalettePresetId(slot.presetId)) {
                map.remove(day)
            } else {
                map[day] = slot
            }
            prefs[KEY_WEEKDAY_MAP] = encodeWeekdayMap(map)
        }
    }

    suspend fun toggleRotatePoolPreset(id: String) {
        if (!isPalettePresetId(id)) return
        context.settingsDataStore.edit { prefs ->
            val stored = decodeRotatePool(prefs[KEY_ROTATE_POOL])
            // Empty pool means "all presets" — toggle starts from the full
            // set, exactly like the web's toggleRotatePoolPreset.
            val pool = (stored.ifEmpty { PALETTE_PRESETS.map { it.id } })
                .toMutableList()
            if (!pool.remove(id)) pool.add(id)
            prefs[KEY_ROTATE_POOL] = pool.joinToString(",")
        }
    }

    // ── Clock (#2798) ────────────────────────────────────────────────────

    suspend fun setClockStyle(style: ClockStyle) {
        context.settingsDataStore.edit { it[KEY_CLOCK_STYLE] = style.id }
    }

    suspend fun setUse24Hour(enabled: Boolean) {
        context.settingsDataStore.edit { it[KEY_USE_24H] = enabled }
    }

    // ── Codecs ───────────────────────────────────────────────────────────
    // Complex prefs serialize as compact "k=v;…" strings. Read paths are
    // fully defensive — every field falls back to the engine default on any
    // malformed entry, matching the web's normalizePalettePrefs behavior.

    private fun decodeAccentColors(raw: String?): List<String> =
        raw.orEmpty().split(',')
            .map { it.trim().lowercase() }
            .filter(::isValidHex)
            .take(MAX_ACCENT_COLORS)

    private fun parseTheme(v: String?): PaletteTheme? =
        when (v) {
            "light" -> PaletteTheme.LIGHT
            "dark" -> PaletteTheme.DARK
            else -> null
        }

    private fun decodeTimeSlots(raw: String?): Map<TimeSlotId, TimeSlot> {
        val slots = DEFAULT_TIME_SLOTS.toMutableMap()
        if (raw.isNullOrBlank()) return slots
        for (entry in raw.split(';')) {
            val parts = entry.split('=', limit = 2)
            val id = TimeSlotId.fromId(parts.getOrNull(0)) ?: continue
            val fields = parts.getOrNull(1)?.split(':') ?: continue
            val def = DEFAULT_TIME_SLOTS.getValue(id)
            slots[id] = TimeSlot(
                hour = clampHour(fields.getOrNull(0)?.toIntOrNull(), def.hour),
                presetId = fields.getOrNull(1)?.takeIf(::isPalettePresetId) ?: def.presetId,
                theme = parseTheme(fields.getOrNull(2)) ?: def.theme,
            )
        }
        return slots
    }

    private fun encodeTimeSlots(slots: Map<TimeSlotId, TimeSlot>): String =
        TIME_SLOT_IDS.joinToString(";") { id ->
            val s = slots[id] ?: DEFAULT_TIME_SLOTS.getValue(id)
            val theme = when (s.theme) {
                PaletteTheme.LIGHT -> "light"
                PaletteTheme.DARK -> "dark"
                null -> ""
            }
            "${id.id}=${s.hour}:${s.presetId}:$theme"
        }

    private fun decodeWeekdayMap(raw: String?): Map<Int, PaletteSlot> {
        if (raw.isNullOrBlank()) return emptyMap()
        val map = mutableMapOf<Int, PaletteSlot>()
        for (entry in raw.split(';')) {
            val parts = entry.split('=', limit = 2)
            val day = parts.getOrNull(0)?.toIntOrNull()?.takeIf { it in 0..6 } ?: continue
            val fields = parts.getOrNull(1)?.split(':') ?: continue
            val presetId = fields.getOrNull(0)?.takeIf(::isPalettePresetId) ?: continue
            map[day] = PaletteSlot(presetId, parseTheme(fields.getOrNull(1)))
        }
        return map
    }

    private fun encodeWeekdayMap(map: Map<Int, PaletteSlot>): String =
        map.entries.sortedBy { it.key }.joinToString(";") { (day, slot) ->
            val theme = when (slot.theme) {
                PaletteTheme.LIGHT -> "light"
                PaletteTheme.DARK -> "dark"
                null -> ""
            }
            "$day=${slot.presetId}:$theme"
        }

    private fun decodeRotatePool(raw: String?): List<String> =
        raw.orEmpty().split(',').filter(::isPalettePresetId)

    /** The accents a screen should show as "current" when the user has not
     *  customized them — the resolved preset variant's default trio (web
     *  applyResolution: `customAccents ? accentColors : variant.accents`). */
    fun effectiveAccents(settings: ThemeSettings, variant: PaletteVariant): List<String> =
        if (settings.palette.customAccents && settings.accentColors.isNotEmpty()) {
            settings.accentColors
        } else {
            variant.accents
        }

    private companion object {
        val KEY_MODE = stringPreferencesKey("theme_mode")
        val KEY_DYNAMIC_COLOR = booleanPreferencesKey("theme_dynamic_color")
        // Personalization keys (#2798) — same names as the web's blob fields
        // where a direct analog exists.
        val KEY_ACCENT_COLORS = stringPreferencesKey("accent_colors")
        val KEY_CUSTOM_ACCENTS = booleanPreferencesKey("palette_custom_accents")
        val KEY_PALETTE_PRESET = stringPreferencesKey("palette_preset_id")
        val KEY_PALETTE_MODE = stringPreferencesKey("palette_switch_mode")
        val KEY_TIME_SLOTS = stringPreferencesKey("palette_time_slots")
        val KEY_WEEKDAY_MAP = stringPreferencesKey("palette_weekday_map")
        val KEY_ROTATE_POOL = stringPreferencesKey("palette_rotate_pool")
        val KEY_CLOCK_STYLE = stringPreferencesKey("clock_style")
        val KEY_USE_24H = booleanPreferencesKey("use_24h_clock")
    }
}
