package com.joidy.app.ui.theme

import androidx.compose.material3.ColorScheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance

/**
 * Joidy design tokens (#2797) — the Compose twin of `frontend/src/app.css`
 * `:root` / `[data-theme='light']` custom properties.
 *
 * Aesthetic: "terminal-botanical monochrome" — flat single-surface
 * (bg = surface = elevated; elevation lives in hover/border states). Every
 * value below mirrors a CSS custom property one-to-one; the accent layer is
 * produced by [derivePalette] — the same engine the web uses, so a trio
 * picked there resolves to identical tokens here (#2798 will wire the user
 * picks through `JoidyTheme(accentColors = …)`).
 */

private val joidyDarkTokens = mapOf(
    "bg" to "#000000",
    "surface" to "#000000",
    "elevated" to "#000000",
    "hover" to "#0c0c0c",
    "border" to "#1a1a1a",
    "borderLight" to "#111111",
    "textPrimary" to "#ffffff",
    "textSecondary" to "#d0d0d0",
    "textMuted" to "#888888",
    "textDisabled" to "#444444",
)

private val joidyLightTokens = mapOf(
    "bg" to "#ffffff",
    "surface" to "#ffffff",
    "elevated" to "#ffffff",
    "hover" to "#f0f0f0",
    "border" to "#b8b8b8",
    "borderLight" to "#dcdcdc",
    "textPrimary" to "#000000",
    "textSecondary" to "#222222",
    "textMuted" to "#666666",
    "textDisabled" to "#999999",
)

private fun hex(hex: String): Color = Color(android.graphics.Color.parseColor(hex))

/** Compose twin of the web `color-mix(in srgb, a p%, b)` helper. */
internal fun mix(a: Color, b: Color, t: Float): Color = Color(
    red = a.red + (b.red - a.red) * t,
    green = a.green + (b.green - a.green) * t,
    blue = a.blue + (b.blue - a.blue) * t,
    alpha = 1f,
)

/** Web `getContrastColor`: black or white text over `c` by WCAG luminance. */
internal fun contrastTextFor(c: Color): Color =
    if (c.luminance() > 0.179f) Color.Black else Color.White

/**
 * The complete token set a screen can read. Surfaces/text are the theme's
 * own; every `accent*`/`semantic`/`chart*` value comes out of
 * [derivePalette] — the same derivation the web runs, including its WCAG
 * floors (≥4.5:1 text variants vs bg, ≥3:1 UI variants vs surface).
 */
@Immutable
data class JoidyColors(
    // ── Surfaces (flat: bg = surface = elevated) ─────────────────────────
    val bg: Color,
    val surface: Color,
    val elevated: Color,
    val hover: Color,
    val border: Color,
    val borderLight: Color,
    // ── Text ramp ────────────────────────────────────────────────────────
    val textPrimary: Color,
    val textSecondary: Color,
    val textMuted: Color,
    val textDisabled: Color,
    // ── Accent layer (derivePalette output; --xp family) ─────────────────
    /** --xp / --accent — the primary accent (gold by default). */
    val accent: Color,
    val accent2: Color,
    val accent3: Color,
    /** --xp-dark — deep shade for gradient ends. */
    val accentDark: Color,
    /** --accent-contrast — complementary hue for contrast accents. */
    val accentContrast: Color,
    /** --xp-contrast-text — black/white that reads on [accent]. */
    val accentContrastText: Color,
    /** --xp-text — accent variant floored at ≥4.5:1 vs bg, safe for text. */
    val accentText: Color,
    val accent2Text: Color,
    val accent3Text: Color,
    /** --xp-tint — accent 12% over surface (selected rows, nav pill). */
    val accentTint: Color,
    val accentTintStrong: Color,
    val accent2Tint: Color,
    val accent3Tint: Color,
    /** --accent-border — accent 45% over border. */
    val accentBorder: Color,
    val accent2Border: Color,
    /** --focus-ring — accent at 60% alpha. */
    val focusRing: Color,
    /** --surface-accent — accent 4% over surface. */
    val surfaceAccent: Color,
    /** --accent-gradient stops (always ≥2 after trio derivation). */
    val accentGradient: List<Color>,
    // ── Harmonized semantics (--success/--warning/… after trio lerp) ─────
    val success: Color,
    val warning: Color,
    val error: Color,
    val info: Color,
    val link: Color,
    val today: Color,
    val target: Color,
    // ── --chart-1..6 ─────────────────────────────────────────────────────
    val chart: List<Color>,
) {
    fun toColorScheme(dark: Boolean): ColorScheme =
        (if (dark) darkColorScheme() else lightColorScheme()).copy(
            // Accent roles — the trio carries the identity (solid fill +
            // tint container + contrast-floored text, like .btn-primary).
            primary = accent,
            onPrimary = accentContrastText,
            primaryContainer = accentTintStrong,
            onPrimaryContainer = accentText,
            secondary = accent2,
            onSecondary = contrastTextFor(accent2),
            secondaryContainer = accent2Tint,
            onSecondaryContainer = accent2Text,
            tertiary = accent3,
            onTertiary = contrastTextFor(accent3),
            tertiaryContainer = accent3Tint,
            onTertiaryContainer = accent3Text,
            // Flat monochrome surfaces (#1482): every surface container is
            // the base surface; "elevation" shows as --hover or a border.
            background = bg,
            onBackground = textPrimary,
            surface = surface,
            onSurface = textPrimary,
            surfaceVariant = hover,
            onSurfaceVariant = textMuted,
            surfaceTint = accent,
            surfaceDim = bg,
            surfaceBright = hover,
            surfaceContainerLowest = bg,
            surfaceContainerLow = surface,
            surfaceContainer = surface,
            surfaceContainerHigh = hover,
            surfaceContainerHighest = hover,
            inverseSurface = textPrimary,
            inverseOnSurface = bg,
            inversePrimary = accent,
            // Hairlines — the panel border standard lives on `outline`.
            outline = border,
            outlineVariant = borderLight,
            // Semantics from the harmonized set.
            error = error,
            onError = contrastTextFor(error),
            errorContainer = mix(error, surface, 0.16f),
            onErrorContainer = error,
            scrim = Color.Black,
        )
}

/**
 * Build the full token set for a theme. `accents` are 1–3 `#rrggbb` user
 * picks; `null` falls back to the resolved variant's default trio (or the
 * Joidy defaults when no variant is given — dark: #c8a96e gold; light: the
 * darker preset trio #9a7a45…). Fewer than 3 voices derive as text-tinted
 * shades of the primary — identical to the web.
 *
 * `variant` (#2798) swaps the surface/text token base for a palette preset
 * variant; `null` keeps the stock Joidy monochrome. Contrast floors then
 * hold against the variant's tinted surfaces, as on web.
 */
fun joidyColors(
    dark: Boolean,
    accents: List<String>? = null,
    variant: PaletteVariant? = null,
): JoidyColors {
    val base = variant?.toTokenMap()
        ?: if (dark) joidyDarkTokens else joidyLightTokens
    val theme = if (dark) PaletteTheme.DARK else PaletteTheme.LIGHT
    val trio = accents?.takeIf { it.isNotEmpty() }?.filter(::isValidHex)
        ?.takeIf { it.isNotEmpty() }
        ?: variant?.accents
        ?: if (dark) DEFAULT_ACCENT_COLORS else DEFAULT_ACCENT_COLORS_LIGHT
    val p = derivePalette(
        colors = trio,
        theme = theme,
        surfaces = PaletteSurfaces(
            bg = base.getValue("bg"),
            surface = base.getValue("surface"),
            text = base.getValue("textPrimary"),
        ),
    )

    fun token(name: String): Color = hex(p.getValue(name))
    val surface = hex(base.getValue("surface"))
    val border = hex(base.getValue("border"))

    return JoidyColors(
        bg = hex(base.getValue("bg")),
        surface = surface,
        elevated = hex(base.getValue("elevated")),
        hover = hex(base.getValue("hover")),
        border = border,
        borderLight = hex(base.getValue("borderLight")),
        textPrimary = hex(base.getValue("textPrimary")),
        textSecondary = hex(base.getValue("textSecondary")),
        textMuted = hex(base.getValue("textMuted")),
        textDisabled = hex(base.getValue("textDisabled")),
        accent = token("--xp"),
        accent2 = token("--xp-2"),
        accent3 = token("--xp-3"),
        accentDark = token("--xp-dark"),
        accentContrast = token("--accent-contrast"),
        accentContrastText = token("--xp-contrast-text"),
        accentText = token("--xp-text"),
        accent2Text = token("--xp-2-text"),
        accent3Text = token("--xp-3-text"),
        accentTint = mix(token("--xp"), surface, 0.12f),
        accentTintStrong = mix(token("--xp"), surface, 0.22f),
        accent2Tint = mix(token("--xp-2"), surface, 0.12f),
        accent3Tint = mix(token("--xp-3"), surface, 0.12f),
        accentBorder = mix(token("--xp"), border, 0.45f),
        accent2Border = mix(token("--xp-2"), border, 0.45f),
        focusRing = token("--xp").copy(alpha = 0.6f),
        surfaceAccent = mix(token("--xp"), surface, 0.04f),
        accentGradient = listOf(token("--xp"), token("--xp-2"), token("--xp-3")),
        success = token("--success"),
        warning = token("--warning"),
        error = token("--error"),
        info = token("--info"),
        link = token("--link"),
        today = token("--today"),
        target = token("--target"),
        chart = (1..6).map { token("--chart-$it") },
    )
}

/**
 * The active token set. Screens should prefer `MaterialTheme.colorScheme`
 * for M3-role-compatible reads (mapped in [JoidyColors.toColorScheme]) and
 * reach for `LocalJoidyColors.current` only for tokens with no M3 slot
 * (borders, hover, textMuted, tints, semantics beyond error).
 */
// Not static: an accent change must recompose readers (#2798 flips this at
// runtime without an activity restart).
val LocalJoidyColors = compositionLocalOf { joidyColors(dark = true) }
