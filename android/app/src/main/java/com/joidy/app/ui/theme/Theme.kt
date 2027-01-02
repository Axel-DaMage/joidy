package com.joidy.app.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

// Joidy accent — the XP gold from the web app (--xp / --accent-gradient: #c8a96e).
private val JoidyGold = Color(0xFFC8A96E)
private val JoidyGoldDark = Color(0xFF9F8660)

private val DarkColors = darkColorScheme(
    primary = JoidyGold,
    onPrimary = Color(0xFF211A0E),
    secondary = JoidyGoldDark,
    background = Color(0xFF141419),
    onBackground = Color(0xFFE6E4EA),
    surface = Color(0xFF1B1B22),
    onSurface = Color(0xFFE6E4EA),
    surfaceVariant = Color(0xFF26262E),
    onSurfaceVariant = Color(0xFFB9B7C2),
    outline = Color(0xFF3A3A44),
)

private val LightColors = lightColorScheme(
    primary = Color(0xFF7A5E33),
    onPrimary = Color(0xFFFFFFFF),
    secondary = JoidyGoldDark,
    background = Color(0xFFFAF8F4),
    onBackground = Color(0xFF1D1B16),
    surface = Color(0xFFFFFFFF),
    onSurface = Color(0xFF1D1B16),
    surfaceVariant = Color(0xFFEEEAE0),
    onSurfaceVariant = Color(0xFF4D4639),
    outline = Color(0xFFD6D0C2),
)

@Composable
fun JoidyTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = if (isSystemInDarkTheme()) DarkColors else LightColors,
        content = content,
    )
}
