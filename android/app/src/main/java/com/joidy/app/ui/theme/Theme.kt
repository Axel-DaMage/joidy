package com.joidy.app.ui.theme

import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import com.joidy.app.data.ThemeMode
import kotlinx.coroutines.delay

/** How often scheduled palette modes re-resolve — the web engine's TICK_MS
 *  (lib/stores/palettes.ts): once a minute covers slot/day boundaries. */
private const val PALETTE_TICK_MS = 60_000L

/**
 * App theme (#2775 → #2797 → #2798): the Joidy token system is the single
 * source of truth — `MaterialTheme.colorScheme` is *derived from* Joidy
 * tokens ([JoidyColors.toColorScheme]), so every existing `colorScheme.*`
 * usage inherits the web look (flat surfaces, hairline borders, Geist type).
 *
 * Personalization resolution order (#2798), mirroring the web's
 * stores/palettes.ts `applyResolution` plus the Android-only Material You
 * reconciliation (#2775):
 *
 *  1. `palette` prefs run through [resolvePalette] (fixed / system /
 *     time-of-day / weekday / daily rotate) — the resolved preset supplies
 *     the surface tokens and, for scheduled modes, can also own the
 *     dark/light theme like the web engine owns `data-theme`.
 *  2. Accent trio: `customAccents` + stored [accentColors] wins over
 *     everything; an explicitly picked preset supplies its curated trio;
 *     on the default `joidy` preset [dynamicColor] (API 31+) still seeds
 *     the trio from the wallpaper; last fallback is the preset trio itself
 *     (for `joidy` = the classic gold — identical to the old default).
 */
@Composable
fun JoidyTheme(
    themeMode: ThemeMode = ThemeMode.SYSTEM,
    dynamicColor: Boolean = true,
    accentColors: List<String> = emptyList(),
    palette: PalettePrefs = PalettePrefs(),
    content: @Composable () -> Unit,
) {
    val systemDark = isSystemInDarkTheme()
    val baseTheme = when (themeMode) {
        ThemeMode.SYSTEM -> if (systemDark) PaletteTheme.DARK else PaletteTheme.LIGHT
        ThemeMode.LIGHT -> PaletteTheme.LIGHT
        ThemeMode.DARK -> PaletteTheme.DARK
    }

    // Scheduled modes (time/weekday/rotate) re-resolve on a minute tick so
    // slot/day boundaries flip the palette while the app is open — the web
    // engine's TICK_MS behavior. Fixed/system need no tick (systemDark is
    // already a Compose state read).
    var nowEpoch by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(palette.switchMode) {
        if (palette.switchMode == PaletteSwitchMode.TIME ||
            palette.switchMode == PaletteSwitchMode.WEEKDAY ||
            palette.switchMode == PaletteSwitchMode.ROTATE
        ) {
            while (true) {
                delay(PALETTE_TICK_MS)
                nowEpoch = System.currentTimeMillis()
            }
        }
    }

    val ctx = remember(nowEpoch, baseTheme, systemDark) {
        PaletteContext.now(
            epochMillis = nowEpoch,
            theme = baseTheme,
            systemTheme = if (systemDark) PaletteTheme.DARK else PaletteTheme.LIGHT,
        )
    }
    val resolution = resolvePalette(palette, ctx)
    val darkTheme = resolution.theme == PaletteTheme.DARK
    val variant = getPalettePreset(resolution.presetId).variant(resolution.theme)

    val context = LocalContext.current
    val joidyColors = joidyColors(
        dark = darkTheme,
        variant = variant,
        accents = when {
            // Hand-picked trio always wins (web customAccents semantics).
            palette.customAccents && accentColors.isNotEmpty() -> accentColors
            // An explicit preset choice carries its own curated accents.
            resolution.presetId != DEFAULT_PRESET_ID -> variant.accents
            // Default palette: wallpaper personalization keeps flowing
            // through the same derivePalette engine (#2775).
            dynamicColor && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S -> {
                val dynamic =
                    if (darkTheme) dynamicDarkColorScheme(context)
                    else dynamicLightColorScheme(context)
                listOf(dynamic.primary, dynamic.secondary, dynamic.tertiary)
                    .map { "#%06X".format(it.toArgb() and 0xFFFFFF) }
            }
            else -> variant.accents
        },
    )
    CompositionLocalProvider(LocalJoidyColors provides joidyColors) {
        MaterialTheme(
            colorScheme = joidyColors.toColorScheme(darkTheme),
            typography = JoidyTypography,
            shapes = JoidyShapes,
            content = content,
        )
    }
}

/** Convenience accessor for the active token set — `joidy().border` reads
 *  nicer at call sites than `LocalJoidyColors.current.border`. Prefer
 *  `MaterialTheme.colorScheme` for M3-role-compatible reads; use this for
 *  tokens with no M3 slot (border, hover, textMuted, tints, semantics). */
@Composable
fun joidy(): JoidyColors = LocalJoidyColors.current
