package com.joidy.app.ui.theme

import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin

/**
 * Accent palette engine (#2797) — Kotlin port of the web's
 * `derivePalette()` in `frontend/src/lib/stores/settings.ts` (#1655, extended
 * by the palette preset engine #1820).
 *
 * The same 1–3 user-picked hex colors produce the same `--token → value` map
 * the web writes onto `documentElement.style`, so an accent trio configured
 * on web renders identically here. This file is pure JVM (no Android types)
 * so it is unit-testable and reusable by the personalization work (#2798);
 * [Color.kt] turns the token map into Compose `Color`s.
 *
 * Fidelity notes (keep in sync with the TS twin when it changes):
 *  - HSL channels out of [rgbToHsl] are rounded ints (the web `Math.round`s
 *    h/s/l), but [hslToRgb] accepts raw doubles — the web feeds unrounded
 *    hue/sat through `lerpHue`/`harmonized` without re-rounding.
 *  - JS `Math.round` rounds half toward +∞; Kotlin `roundToInt` rounds
 *    half-even. [jsRound] reproduces the JS behavior.
 */

enum class PaletteTheme { LIGHT, DARK }

/** WCAG contrast floors: 4.5:1 for text-adjacent tokens, 3:1 for large/UI
 *  elements (fills, strokes, borders, chart series). */
const val MIN_CONTRAST_TEXT = 4.5
const val MIN_CONTRAST_UI = 3.0

val DEFAULT_ACCENT_COLORS = listOf("#c8a96e")
const val MAX_ACCENT_COLORS = 3

/** Light-variant default trio — the `joidy` preset's light accents (#1820):
 *  darker than the dark-theme golds so they pass the same contrast floors on
 *  a white surface. */
val DEFAULT_ACCENT_COLORS_LIGHT = listOf("#9a7a45", "#a07a44", "#7a5f34")

private val THEME_SURFACES = mapOf(
    PaletteTheme.DARK to PaletteSurfaces(bg = "#000000", surface = "#000000", text = "#ffffff"),
    PaletteTheme.LIGHT to PaletteSurfaces(bg = "#ffffff", surface = "#ffffff", text = "#000000"),
)

/** Contrast reference points for palette derivation — the stock theme
 *  extremes, or a palette variant's own values so accent floors hold against
 *  tinted surfaces too (#1820). */
data class PaletteSurfaces(val bg: String, val surface: String, val text: String)

data class AccentWarning(val index: Int, val ratio: Double)

/** JS `Math.round` — half toward +∞ (all inputs here are ≥ 0). */
private fun jsRound(v: Double): Int = floor(v + 0.5).toInt()

fun isValidHex(v: String): Boolean = Regex("^#[0-9a-fA-F]{6}$").matches(v)

fun hexToRgb(hex: String): IntArray {
    val result = Regex("^#?([a-f\\d]{2})([a-f\\d]{2})([a-f\\d]{2})$", RegexOption.IGNORE_CASE)
        .find(hex)
    return if (result != null) {
        intArrayOf(
            result.groupValues[1].toInt(16),
            result.groupValues[2].toInt(16),
            result.groupValues[3].toInt(16),
        )
    } else {
        intArrayOf(0, 0, 0)
    }
}

fun getLuminance(r: Int, g: Int, b: Int): Double {
    fun channel(v: Int): Double {
        val c = v / 255.0
        return if (c <= 0.03928) c / 12.92 else ((c + 0.055) / 1.055).pow(2.4)
    }
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
}

/** Black or white — whichever reads on `hex` (web's getContrastColor). */
fun getContrastColor(hex: String): String {
    val (r, g, b) = hexToRgb(hex)
    val luminance = getLuminance(r, g, b)
    return if (luminance > 0.179) "#000000" else "#ffffff"
}

/** [h 0–360, s 0–100, l 0–100], rounded exactly like the web impl. */
fun rgbToHsl(r: Int, g: Int, b: Int): IntArray {
    val rf = r / 255.0
    val gf = g / 255.0
    val bf = b / 255.0
    val maxC = max(rf, max(gf, bf))
    val minC = min(rf, min(gf, bf))
    var h = 0.0
    var s = 0.0
    val l = (maxC + minC) / 2

    if (maxC != minC) {
        val d = maxC - minC
        s = if (l > 0.5) d / (2 - maxC - minC) else d / (maxC + minC)
        h = when (maxC) {
            rf -> (gf - bf) / d + (if (gf < bf) 6 else 0)
            gf -> (bf - rf) / d + 2
            else -> (rf - gf) / d + 4
        }
        h /= 6
    }
    return intArrayOf(jsRound(h * 360), jsRound(s * 100), jsRound(l * 100))
}

/** Inverse of [rgbToHsl]; inputs are NOT rounded (web parity — harmonized()
 *  passes raw lerped doubles). */
fun hslToRgb(h: Double, s: Double, l: Double): IntArray {
    val hn = ((h % 360) + 360) % 360
    val sn = max(0.0, min(100.0, s)) / 100
    val ln = max(0.0, min(100.0, l)) / 100

    val c = (1 - kotlin.math.abs(2 * ln - 1)) * sn
    val x = c * (1 - kotlin.math.abs(((hn / 60) % 2) - 1))
    val m = ln - c / 2
    val r: Double
    val g: Double
    val b: Double

    when {
        hn < 60 -> { r = c; g = x; b = 0.0 }
        hn < 120 -> { r = x; g = c; b = 0.0 }
        hn < 180 -> { r = 0.0; g = c; b = x }
        hn < 240 -> { r = 0.0; g = x; b = c }
        hn < 300 -> { r = x; g = 0.0; b = c }
        else -> { r = c; g = 0.0; b = x }
    }
    return intArrayOf(
        jsRound((r + m) * 255),
        jsRound((g + m) * 255),
        jsRound((b + m) * 255),
    )
}

private fun rgbToHex(r: Double, g: Double, b: Double): String {
    fun toHex(n: Double): String =
        max(0.0, min(255.0, n)).let { jsRound(it) }.toString(16).padStart(2, '0')
    return "#${toHex(r)}${toHex(g)}${toHex(b)}"
}

fun getComplementaryColor(hex: String): String {
    if (!isValidHex(hex)) return "#f59e0b"
    val (r, g, b) = hexToRgb(hex)
    val (h, s, l) = rgbToHsl(r, g, b)

    // Rotate hue by 180 degrees for complementary contrast
    val compH = (h + 180) % 360
    // Ensure enough saturation and pleasant lightness for contrast against
    // dark UI backgrounds
    val compS = if (s < 30) 80.0 else min(95.0, max(65.0, s.toDouble()))
    val compL = min(72, max(52, l))

    val rgb = hslToRgb(compH.toDouble(), compS, compL.toDouble())
    return rgbToHex(rgb[0].toDouble(), rgb[1].toDouble(), rgb[2].toDouble())
}

/** WCAG 2.x contrast ratio between two hex colors (1–21). */
fun contrastRatio(hexA: String, hexB: String): Double {
    val (r1, g1, b1) = hexToRgb(hexA)
    val (r2, g2, b2) = hexToRgb(hexB)
    val l1 = getLuminance(r1, g1, b1)
    val l2 = getLuminance(r2, g2, b2)
    val hi = max(l1, l2)
    val lo = min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)
}

/**
 * Nudge a color's lightness until it reaches `minRatio` against `bgHex`.
 * Lightens on dark backgrounds, darkens on light ones; hue and saturation
 * are preserved so the derived color keeps the user's pick recognizable.
 */
fun ensureContrast(hex: String, bgHex: String, minRatio: Double): String {
    if (!isValidHex(hex) || !isValidHex(bgHex)) return hex
    if (contrastRatio(hex, bgHex) >= minRatio) return hex
    val (r, g, b) = hexToRgb(hex)
    val (h, s, startL) = rgbToHsl(r, g, b)
    val (br, bg2, bb) = hexToRgb(bgHex)
    val bgLum = getLuminance(br, bg2, bb)
    val dir = if (bgLum < 0.18) 1 else -1
    for (i in 0 until 50) {
        val l = max(0, min(100, startL + dir * i * 2))
        val rgb = hslToRgb(h.toDouble(), s.toDouble(), l.toDouble())
        val candidate = rgbToHex(rgb[0].toDouble(), rgb[1].toDouble(), rgb[2].toDouble())
        if (contrastRatio(candidate, bgHex) >= minRatio) return candidate
        if (l == 0 || l == 100) break
    }
    return if (dir > 0) "#ffffff" else "#000000"
}

/** Linear RGB interpolation between two hex colors. `t=0` → a, `t=1` → b. */
fun mixHex(a: String, b: String, t: Double): String {
    val (r1, g1, b1) = hexToRgb(a)
    val (r2, g2, b2) = hexToRgb(b)
    return rgbToHex(r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t)
}

/** Rotate a color's hue by `deg` degrees, keeping saturation/lightness. */
fun rotateHue(hex: String, deg: Int): String {
    val (r, g, b) = hexToRgb(hex)
    val (h, s, l) = rgbToHsl(r, g, b)
    val rgb = hslToRgb((h + deg).toDouble(), s.toDouble(), l.toDouble())
    return rgbToHex(rgb[0].toDouble(), rgb[1].toDouble(), rgb[2].toDouble())
}

/** Move `from` toward `to` along the shortest hue arc by `t` (0–1). */
private fun lerpHue(from: Double, to: Double, t: Double): Double {
    val d = ((to - from + 540) % 360) - 180
    return (((from + d * t) % 360) + 360) % 360
}

/** Circular mean of a set of hues (degrees) — unrounded, like the web. */
private fun meanHue(hues: List<Int>): Double {
    if (hues.isEmpty()) return 0.0
    var x = 0.0
    var y = 0.0
    for (h in hues) {
        x += cos(h * PI / 180)
        y += sin(h * PI / 180)
    }
    return ((atan2(y, x) * 180) / PI + 360) % 360
}

// Canonical semantic hues stay recognizable (green = success, red = error…)
// but are harmonized toward the accent trio's hue/saturation center, then
// contrast-floored — so semantics read as "from the same palette" (#1655).
private val SEMANTIC_BASES = linkedMapOf(
    "--success" to "#10b981",
    "--warning" to "#f59e0b",
    "--error" to "#ef4444",
    "--info" to "#06b6d4",
    "--link" to "#3b82f6",
    "--today" to "#fbbf24",
    "--target" to "#10b981",
)

/**
 * Compute every derived accent token for `theme` from the user's base colors.
 * Returns the same `--token → value` map the web produces (pure function —
 * [Color.kt] adapts it to Compose `Color`s). `surfaces` overrides the stock
 * theme extremes so contrast floors hold against tinted surfaces (#1820).
 */
fun derivePalette(
    colors: List<String>,
    theme: PaletteTheme = PaletteTheme.DARK,
    surfaces: PaletteSurfaces? = null,
): Map<String, String> {
    val s = surfaces ?: THEME_SURFACES.getValue(theme)
    val primary = colors.getOrNull(0) ?: DEFAULT_ACCENT_COLORS[0]
    // Fewer than 3 picks: derive the missing voices as tints/shades of the
    // primary mixed toward the theme text color (≈ previous color-mix fallback).
    val secondary = colors.getOrNull(1) ?: mixHex(primary, s.text, 0.3)
    val tertiary = colors.getOrNull(2) ?: mixHex(secondary, s.text, 0.3)
    val trio = listOf(primary, secondary, tertiary)

    // Base trio floored at UI-element contrast so accents never vanish.
    val xp = ensureContrast(primary, s.surface, MIN_CONTRAST_UI)
    val xp2 = ensureContrast(secondary, s.surface, MIN_CONTRAST_UI)
    val xp3 = ensureContrast(tertiary, s.surface, MIN_CONTRAST_UI)

    // Text-adjacent variants floored at WCAG AA text contrast.
    val xpText = ensureContrast(primary, s.bg, MIN_CONTRAST_TEXT)
    val xp2Text = ensureContrast(secondary, s.bg, MIN_CONTRAST_TEXT)
    val xp3Text = ensureContrast(tertiary, s.bg, MIN_CONTRAST_TEXT)

    val contrastText = getContrastColor(xp)

    // Hue/saturation center of the trio — the harmonization target for
    // semantic colors so they feel derived, not hardcoded.
    val hsls = trio.map { c -> hexToRgb(c).let { rgbToHsl(it[0], it[1], it[2]) } }
    val trioHue = meanHue(hsls.map { it[0] })
    val trioSat = hsls.sumOf { it[1] } / hsls.size.toDouble()

    fun harmonized(canonical: String): String {
        val (r, g, b) = hexToRgb(canonical)
        val (h, sat, l) = rgbToHsl(r, g, b)
        val hue = lerpHue(h.toDouble(), trioHue, 0.2)
        val newSat = sat + (trioSat - sat) * 0.3
        val rgb = hslToRgb(hue, newSat, l.toDouble())
        return ensureContrast(
            rgbToHex(rgb[0].toDouble(), rgb[1].toDouble(), rgb[2].toDouble()),
            s.surface,
            MIN_CONTRAST_TEXT,
        )
    }

    val palette = linkedMapOf(
        "--accent" to xp,
        "--primary-rgb" to hexToRgb(xp).joinToString(", "), // rgba() triplet twin
        "--accent-gradient" to computeGradient(listOf(xp, xp2, xp3)),
        "--accent-contrast" to ensureContrast(
            getComplementaryColor(primary), s.bg, MIN_CONTRAST_UI,
        ),
        "--accent-contrast-text" to contrastText,
        "--xp" to xp,
        "--xp-2" to xp2,
        "--xp-3" to xp3,
        // Dark shade of the primary — used for gradient ends / deep accents.
        "--xp-dark" to mixHex(xp, s.bg, 0.4),
        "--xp-text" to xpText,
        "--xp-2-text" to xp2Text,
        "--xp-3-text" to xp3Text,
        "--xp-contrast-text" to contrastText,
        "--plant" to xp,
        "--plant-secondary" to xp2,
        "--plant-tertiary" to xp3,
        "--plant-glow" to xp2,
        "--plant-2" to xp2,
        "--plant-3" to xp3,
    )

    for ((token, canonical) in SEMANTIC_BASES) {
        palette[token] = harmonized(canonical)
    }

    // Chart/series palette: the trio plus a hue-rotated counterpart of each —
    // six distinguishable series all sourced from the user's picks.
    for (i in 0 until 6) {
        val base = trio[i % 3]
        val src = if (i < 3) base else rotateHue(base, 140)
        palette["--chart-${i + 1}"] = ensureContrast(src, s.surface, MIN_CONTRAST_UI)
    }

    return palette
}

/**
 * Indices of picked colors whose contrast against the active theme background
 * falls below the UI-element floor. Warn — never block (web behavior).
 * `surfaces` overrides the stock extremes for preset-tinted backgrounds
 * (#2798), same as in [derivePalette].
 */
fun getAccentWarnings(
    colors: List<String>,
    theme: PaletteTheme,
    surfaces: PaletteSurfaces? = null,
): List<AccentWarning> {
    val bg = (surfaces ?: THEME_SURFACES.getValue(theme)).bg
    return colors.mapIndexedNotNull { i, c ->
        val ratio = contrastRatio(c, bg)
        if (ratio < MIN_CONTRAST_UI) AccentWarning(index = i, ratio = ratio) else null
    }
}

private fun computeGradient(colors: List<String>): String =
    if (colors.size == 1) colors[0] else "linear-gradient(to right, ${colors.joinToString(", ")})"
