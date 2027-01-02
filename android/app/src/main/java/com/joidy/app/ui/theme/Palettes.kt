package com.joidy.app.ui.theme

import java.util.Calendar

/**
 * Palette preset engine (#2798) — Kotlin port of the web's
 * `frontend/src/lib/utils/palettes.ts` (#1820).
 *
 * The 7 presets are curated full visual styles (surfaces, text ramp and a
 * default accent trio), each with a dark and a light variant. Values are
 * ported verbatim so the same preset id renders the same tokens on web and
 * Android. [resolvePalette] is a pure function — the same inputs resolve to
 * the same `{presetId, theme}` the web produces, schedules included.
 *
 * As on web, a preset supplies surfaces + a *default* accent trio; the
 * user's hand-picked accents layer on top via `customAccents` (accent
 * resolution lives in [JoidyTheme], mirroring the web's applyResolution).
 */
enum class PaletteSwitchMode(val id: String) {
    FIXED("fixed"),
    SYSTEM("system"),
    TIME("time"),
    WEEKDAY("weekday"),
    ROTATE("rotate");

    companion object {
        fun fromId(id: String?): PaletteSwitchMode? = entries.firstOrNull { it.id == id }
    }
}

enum class TimeSlotId(val id: String) {
    DAWN("dawn"),
    DAY("day"),
    DUSK("dusk"),
    NIGHT("night");

    companion object {
        fun fromId(id: String?): TimeSlotId? = entries.firstOrNull { it.id == id }
    }
}

val TIME_SLOT_IDS: List<TimeSlotId> = TimeSlotId.entries

/** A schedule cell: which preset wins, and optionally which theme variant.
 *  `theme == null` = follow the base theme choice (themeMode). */
data class PaletteSlot(val presetId: String, val theme: PaletteTheme? = null)

data class TimeSlot(val hour: Int, val presetId: String, val theme: PaletteTheme? = null)

/**
 * One theme variant of a preset — kept flat (bg = surface = elevated) per
 * the #1482 single-surface design language. `accents` is the variant's
 * default trio, floored by [derivePalette] like any user pick.
 */
data class PaletteVariant(
    val bg: String,
    val surface: String,
    val elevated: String,
    val hover: String,
    val border: String,
    val borderLight: String,
    val textPrimary: String,
    val textSecondary: String,
    val textMuted: String,
    val textDisabled: String,
    val accents: List<String>,
) {
    /** Token map in the camelCase key space [joidyColors] consumes. */
    fun toTokenMap(): Map<String, String> = mapOf(
        "bg" to bg,
        "surface" to surface,
        "elevated" to elevated,
        "hover" to hover,
        "border" to border,
        "borderLight" to borderLight,
        "textPrimary" to textPrimary,
        "textSecondary" to textSecondary,
        "textMuted" to textMuted,
        "textDisabled" to textDisabled,
    )
}

data class PalettePreset(
    val id: String,
    val dark: PaletteVariant,
    val light: PaletteVariant,
) {
    fun variant(theme: PaletteTheme): PaletteVariant =
        if (theme == PaletteTheme.DARK) dark else light
}

const val DEFAULT_PRESET_ID = "joidy"

/**
 * The shipped preset gallery — values ported byte-for-byte from
 * `PALETTE_PRESETS` in `utils/palettes.ts`. `joidy` is the classic
 * terminal-botanical monochrome + gold, identical to the static tokens in
 * `Color.kt`, so default installs render unchanged.
 */
val PALETTE_PRESETS: List<PalettePreset> = listOf(
    PalettePreset(
        id = "joidy",
        dark = PaletteVariant(
            bg = "#000000", surface = "#000000", elevated = "#000000",
            hover = "#0c0c0c", border = "#1a1a1a", borderLight = "#111111",
            textPrimary = "#ffffff", textSecondary = "#d0d0d0",
            textMuted = "#888888", textDisabled = "#444444",
            accents = listOf("#c8a96e", "#9f8660", "#7e6a4d"),
        ),
        light = PaletteVariant(
            bg = "#ffffff", surface = "#ffffff", elevated = "#ffffff",
            hover = "#f0f0f0", border = "#b8b8b8", borderLight = "#dcdcdc",
            textPrimary = "#000000", textSecondary = "#222222",
            textMuted = "#666666", textDisabled = "#999999",
            accents = listOf("#9a7a45", "#a07a44", "#7a5f34"),
        ),
    ),
    PalettePreset(
        id = "ember",
        dark = PaletteVariant(
            bg = "#14100d", surface = "#14100d", elevated = "#14100d",
            hover = "#1d1815", border = "#2a231e", borderLight = "#1f1a16",
            textPrimary = "#f5efe9", textSecondary = "#d8cec4",
            textMuted = "#94877d", textDisabled = "#564d44",
            accents = listOf("#e8834f", "#d9a05b", "#c9723f"),
        ),
        light = PaletteVariant(
            bg = "#faf6f1", surface = "#faf6f1", elevated = "#faf6f1",
            hover = "#f1eae2", border = "#d8ccc0", borderLight = "#e7ddd2",
            textPrimary = "#241d17", textSecondary = "#3d332b",
            textMuted = "#776a5e", textDisabled = "#a89a8c",
            accents = listOf("#b5501f", "#c46a2a", "#8f3f1a"),
        ),
    ),
    PalettePreset(
        id = "ocean",
        dark = PaletteVariant(
            bg = "#0a1017", surface = "#0a1017", elevated = "#0a1017",
            hover = "#111a24", border = "#1d2a39", borderLight = "#152030",
            textPrimary = "#eaf1f8", textSecondary = "#c4d2e0",
            textMuted = "#7f91a3", textDisabled = "#414f60",
            accents = listOf("#4aa8e0", "#5cc8be", "#3d7fc4"),
        ),
        light = PaletteVariant(
            bg = "#f4f8fb", surface = "#f4f8fb", elevated = "#f4f8fb",
            hover = "#e8eff5", border = "#c3d0dc", borderLight = "#d9e2ea",
            textPrimary = "#0d1a26", textSecondary = "#24374a",
            textMuted = "#5d7185", textDisabled = "#93a4b5",
            accents = listOf("#1473b0", "#0f8a84", "#2c5f9e"),
        ),
    ),
    PalettePreset(
        id = "forest",
        dark = PaletteVariant(
            bg = "#0b120d", surface = "#0b120d", elevated = "#0b120d",
            hover = "#121a14", border = "#1e2b21", borderLight = "#16201a",
            textPrimary = "#edf4ee", textSecondary = "#c9d6cb",
            textMuted = "#84978c", textDisabled = "#43544c",
            accents = listOf("#6fbf73", "#a3c76a", "#4f9d7a"),
        ),
        light = PaletteVariant(
            bg = "#f5faf5", surface = "#f5faf5", elevated = "#f5faf5",
            hover = "#e9f2ea", border = "#c2d4c5", borderLight = "#dae6db",
            textPrimary = "#122014", textSecondary = "#27382a",
            textMuted = "#5e7264", textDisabled = "#93a598",
            accents = listOf("#2e7d4f", "#5c8a2e", "#20705c"),
        ),
    ),
    PalettePreset(
        id = "rose",
        dark = PaletteVariant(
            bg = "#160d11", surface = "#160d11", elevated = "#160d11",
            hover = "#1f141a", border = "#2e2028", borderLight = "#241a20",
            textPrimary = "#f8eef2", textSecondary = "#dcc9d2",
            textMuted = "#9c8492", textDisabled = "#51414b",
            accents = listOf("#e06a92", "#d98bb0", "#b8577d"),
        ),
        light = PaletteVariant(
            bg = "#fbf5f7", surface = "#fbf5f7", elevated = "#fbf5f7",
            hover = "#f3e9ec", border = "#dbc5cd", borderLight = "#e9dade",
            textPrimary = "#221016", textSecondary = "#3d2730",
            textMuted = "#7a5f6c", textDisabled = "#ab95a0",
            accents = listOf("#b03060", "#a34a76", "#8f2b52"),
        ),
    ),
    PalettePreset(
        id = "nebula",
        dark = PaletteVariant(
            bg = "#0f0d17", surface = "#0f0d17", elevated = "#0f0d17",
            hover = "#161326", border = "#25203a", borderLight = "#1c1830",
            textPrimary = "#f0edf8", textSecondary = "#cdc6e0",
            textMuted = "#8c82a7", textDisabled = "#4a4361",
            accents = listOf("#9d7bea", "#c084f5", "#7f6bd8"),
        ),
        light = PaletteVariant(
            bg = "#f7f5fc", surface = "#f7f5fc", elevated = "#f7f5fc",
            hover = "#ede9f6", border = "#cec6e2", borderLight = "#ded8ec",
            textPrimary = "#19132b", textSecondary = "#2f2545",
            textMuted = "#675d85", textDisabled = "#a094b8",
            accents = listOf("#6d3fd1", "#9333a8", "#5346c0"),
        ),
    ),
    PalettePreset(
        id = "graphite",
        dark = PaletteVariant(
            bg = "#101012", surface = "#101012", elevated = "#101012",
            hover = "#17171a", border = "#26262b", borderLight = "#1d1d21",
            textPrimary = "#f2f2f4", textSecondary = "#cdced2",
            textMuted = "#8b8c93", textDisabled = "#46474d",
            accents = listOf("#b0b3bd", "#8f9ab0", "#7d8391"),
        ),
        light = PaletteVariant(
            bg = "#fafafb", surface = "#fafafb", elevated = "#fafafb",
            hover = "#f0f0f3", border = "#c8c9cf", borderLight = "#dcdde2",
            textPrimary = "#121215", textSecondary = "#26282e",
            textMuted = "#62646d", textDisabled = "#9c9ea8",
            accents = listOf("#4a4d57", "#54606f", "#3d4149"),
        ),
    ),
)

private val PRESET_IDS = PALETTE_PRESETS.map { it.id }.toSet()

fun isPalettePresetId(id: String?): Boolean = id != null && id in PRESET_IDS

/** Preset by id — unknown/missing ids resolve to the Joidy default. */
fun getPalettePreset(id: String?): PalettePreset =
    PALETTE_PRESETS.firstOrNull { it.id == id } ?: PALETTE_PRESETS.first()

val DEFAULT_TIME_SLOTS: Map<TimeSlotId, TimeSlot> = mapOf(
    TimeSlotId.DAWN to TimeSlot(hour = 6, presetId = "rose", theme = PaletteTheme.LIGHT),
    TimeSlotId.DAY to TimeSlot(hour = 9, presetId = "ocean", theme = PaletteTheme.LIGHT),
    TimeSlotId.DUSK to TimeSlot(hour = 18, presetId = "ember", theme = PaletteTheme.DARK),
    TimeSlotId.NIGHT to TimeSlot(hour = 21, presetId = "nebula", theme = PaletteTheme.DARK),
)

/** Local start hour 0–23 (web `clampHour` — round, wrap into 0..23). */
fun clampHour(h: Int?, fallback: Int): Int {
    val n = h ?: fallback
    return Math.floorMod(n, 24)
}

/**
 * Persisted palette preferences — the Android twin of the web's
 * `appearance.palette` blob (`NormalizedPalettePrefs`): every field is
 * already valid by construction, since [ThemeStore] normalizes on read.
 *
 * `customAccents` is tri-state on the web (undefined = infer once at first
 * boot); Android has no pre-palette legacy accents to infer from, so it is
 * a plain Boolean here — `false` also covers "never customized".
 */
data class PalettePrefs(
    /** Fixed selection — also the fallback for unmapped weekdays. */
    val presetId: String = DEFAULT_PRESET_ID,
    val switchMode: PaletteSwitchMode = PaletteSwitchMode.FIXED,
    /** True once the user hand-picks accent colors; preset trios then stop
     *  overwriting them (`resetAccentsToPreset` clears it). */
    val customAccents: Boolean = false,
    val timeSlots: Map<TimeSlotId, TimeSlot> = DEFAULT_TIME_SLOTS,
    /** Day index (0=Sun, JS `getDay()`) → slot. Missing days fall back to
     *  [presetId]. */
    val weekdayMap: Map<Int, PaletteSlot> = emptyMap(),
    /** Preset ids in the daily rotation. Empty = all presets. */
    val rotatePool: List<String> = emptyList(),
)

data class PaletteResolution(val presetId: String, val theme: PaletteTheme)

/**
 * The local-time facts [resolvePalette] needs — decoupled from
 * [java.util.Calendar] so the resolver is trivially testable. `dayOfWeek`
 * uses the JS `getDay()` index (0 = Sunday); `localDaySerial` is the web's
 * `floor((getTime() - getTimezoneOffset()*60000) / 86400000)` — the local
 * day number the daily rotation walks.
 */
data class PaletteContext(
    val hour: Int,
    val minute: Int,
    val dayOfWeek: Int,
    val localDaySerial: Long,
    /** Base theme — the persisted theme-mode user choice, resolved. */
    val theme: PaletteTheme,
    /** `isSystemInDarkTheme` result — only used by the `system` mode. */
    val systemTheme: PaletteTheme? = null,
) {
    companion object {
        fun now(
            epochMillis: Long,
            theme: PaletteTheme,
            systemTheme: PaletteTheme?,
        ): PaletteContext {
            val cal = Calendar.getInstance()
            cal.timeInMillis = epochMillis
            // Calendar: SUNDAY=1 … SATURDAY=7 → JS getDay(): Sun=0 … Sat=6.
            val dayOfWeek = cal.get(Calendar.DAY_OF_WEEK) - 1
            // TimeZone.getOffset is the inverse sign of JS getTimezoneOffset,
            // so the local epoch adds it (JS subtracts the offset).
            val offsetMs = cal.timeZone.getOffset(epochMillis).toLong()
            val localDaySerial = Math.floorDiv(epochMillis + offsetMs, 86_400_000L)
            return PaletteContext(
                hour = cal.get(Calendar.HOUR_OF_DAY),
                minute = cal.get(Calendar.MINUTE),
                dayOfWeek = dayOfWeek,
                localDaySerial = localDaySerial,
                theme = theme,
                systemTheme = systemTheme,
            )
        }
    }
}

/**
 * Pure resolution of the active preset + theme variant — deterministic port
 * of the web `resolvePalette`: fixed keeps the picked preset, system follows
 * the OS scheme, time picks the current time-of-day slot (wrap-around past
 * midnight to the previous day's latest slot), weekday uses the per-day map
 * (falling back to the fixed preset), and rotate walks the pool one preset
 * per local day.
 */
fun resolvePalette(prefs: PalettePrefs, ctx: PaletteContext): PaletteResolution =
    when (prefs.switchMode) {
        PaletteSwitchMode.SYSTEM ->
            PaletteResolution(prefs.presetId, ctx.systemTheme ?: ctx.theme)

        PaletteSwitchMode.TIME -> {
            val minutes = ctx.hour * 60 + ctx.minute
            val ordered = TIME_SLOT_IDS
                .map { it to (prefs.timeSlots[it] ?: DEFAULT_TIME_SLOTS.getValue(it)).hour }
                .sortedWith(compareBy({ it.second }, { TIME_SLOT_IDS.indexOf(it.first) }))
            // Last slot whose start already passed; before the earliest slot
            // the active one is the latest slot from the previous day.
            var active = ordered.last().first
            for ((id, hour) in ordered) {
                if (hour * 60 <= minutes) active = id
            }
            val slot = prefs.timeSlots[active] ?: DEFAULT_TIME_SLOTS.getValue(active)
            PaletteResolution(slot.presetId, slot.theme ?: ctx.theme)
        }

        PaletteSwitchMode.WEEKDAY -> {
            val slot = prefs.weekdayMap[ctx.dayOfWeek]
            PaletteResolution(
                presetId = slot?.presetId ?: prefs.presetId,
                theme = slot?.theme ?: ctx.theme,
            )
        }

        PaletteSwitchMode.ROTATE -> {
            val pool = prefs.rotatePool.ifEmpty { PALETTE_PRESETS.map { it.id } }
            PaletteResolution(
                presetId = pool[Math.floorMod(ctx.localDaySerial, pool.size.toLong()).toInt()],
                theme = ctx.theme,
            )
        }

        PaletteSwitchMode.FIXED ->
            PaletteResolution(prefs.presetId, ctx.theme)
    }

// Note: the web's `clampHour` also rounds non-integer hours through
// `Math.round` — Kotlin stores the hour as Int already, so there is no
// double-to-int coercion quirk to port here.
