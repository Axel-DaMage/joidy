package com.joidy.app.ui.theme

import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import com.joidy.app.data.ThemeMode

/**
 * App theme (#2775 → #2797): the Joidy token system is now the single source
 * of truth — `MaterialTheme.colorScheme` is *derived from* Joidy tokens
 * ([JoidyColors.toColorScheme]), so every existing `colorScheme.*` usage
 * inherits the web look (flat #000/#fff surfaces, hairline borders, gold
 * accent, Geist type).
 *
 * Dynamic color reconciliation (#2775): Material You no longer swaps in a
 * stock M3 scheme — that produced the generic-Material look this issue kills.
 * Instead, the dynamic scheme's [primary, secondary, tertiary] are used as
 * the *accent seed trio* fed into [derivePalette], the same engine the web
 * runs on user picks. Result: wallpaper personalization flows through the
 * Joidy token system while surfaces, borders, radii and type stay Joidy.
 *
 * [accentColors] is the seam for accent customization (#2798): 1–3 `#rrggbb`
 * picks (as stored by the web's `joidy-accent-colors`) — when present they
 * win over both the default gold trio and dynamic color.
 */
@Composable
fun JoidyTheme(
    themeMode: ThemeMode = ThemeMode.SYSTEM,
    dynamicColor: Boolean = true,
    accentColors: List<String> = emptyList(),
    content: @Composable () -> Unit,
) {
    val darkTheme = when (themeMode) {
        ThemeMode.SYSTEM -> isSystemInDarkTheme()
        ThemeMode.LIGHT -> false
        ThemeMode.DARK -> true
    }
    val context = LocalContext.current
    val joidyColors = joidyColors(
        dark = darkTheme,
        accents = when {
            accentColors.isNotEmpty() -> accentColors
            dynamicColor && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S -> {
                val dynamic =
                    if (darkTheme) dynamicDarkColorScheme(context)
                    else dynamicLightColorScheme(context)
                listOf(dynamic.primary, dynamic.secondary, dynamic.tertiary)
                    .map { "#%06X".format(it.toArgb() and 0xFFFFFF) }
            }
            else -> null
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
