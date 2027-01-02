package com.joidy.app.ui.theme

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Fidelity tests for the palette preset engine port (#2798) — mirrors the
 * web suite `frontend/src/lib/utils/palettes.test.ts` (#1820): preset data
 * integrity + contrast floors, and `resolvePalette` behavior for every
 * switch mode (fixed / system / time-of-day / weekday / daily rotate),
 * boundary cases included.
 */
class PalettesTest {

    private fun ctx(
        hour: Int = 10,
        minute: Int = 0,
        dayOfWeek: Int = 1,
        daySerial: Long = 0,
        theme: PaletteTheme = PaletteTheme.DARK,
        systemTheme: PaletteTheme? = null,
    ) = PaletteContext(
        hour = hour,
        minute = minute,
        dayOfWeek = dayOfWeek,
        localDaySerial = daySerial,
        theme = theme,
        systemTheme = systemTheme,
    )

    // ── Preset data integrity ─────────────────────────────────────────────

    @Test
    fun `ships the seven web presets in order`() {
        assertEquals(
            listOf("joidy", "ember", "ocean", "forest", "rose", "nebula", "graphite"),
            PALETTE_PRESETS.map { it.id },
        )
        for (preset in PALETTE_PRESETS) assertTrue(isPalettePresetId(preset.id))
        assertFalse(isPalettePresetId("nope"))
        assertFalse(isPalettePresetId(null))
    }

    @Test
    fun `every variant emits a full hex token map`() {
        val keys = setOf(
            "bg", "surface", "elevated", "hover", "border", "borderLight",
            "textPrimary", "textSecondary", "textMuted", "textDisabled",
        )
        for (preset in PALETTE_PRESETS) {
            for (variant in listOf(preset.dark, preset.light)) {
                val tokens = variant.toTokenMap()
                assertEquals(keys, tokens.keys)
                for ((k, v) in tokens) assertTrue("$k=$v", isValidHex(v))
                assertEquals(3, variant.accents.size)
                for (a in variant.accents) assertTrue(a, isValidHex(a))
            }
        }
    }

    @Test
    fun `joidy preset matches the static stock tokens`() {
        // The web guarantees byte-identical colors between the joidy preset
        // and the static :root tokens — the same must hold here, since
        // Color.kt's joidyDarkTokens/joidyLightTokens stay the fallback.
        val p = getPalettePreset("joidy")
        assertEquals("#000000", p.dark.bg)
        assertEquals("#1a1a1a", p.dark.border)
        assertEquals(listOf("#c8a96e", "#9f8660", "#7e6a4d"), p.dark.accents)
        assertEquals("#ffffff", p.light.bg)
        assertEquals("#b8b8b8", p.light.border)
        assertEquals(listOf("#9a7a45", "#a07a44", "#7a5f34"), p.light.accents)
        assertEquals(getPalettePreset("nope").id, DEFAULT_PRESET_ID)
    }

    // ── Contrast floors (web suite, verbatim) ─────────────────────────────

    @Test
    fun `every variant passes text and accent contrast floors`() {
        for (preset in PALETTE_PRESETS) {
            for ((theme, v) in listOf(
                PaletteTheme.DARK to preset.dark,
                PaletteTheme.LIGHT to preset.light,
            )) {
                val tag = "${preset.id}/$theme"
                assertTrue(tag, contrastRatio(v.textPrimary, v.bg) >= MIN_CONTRAST_TEXT)
                assertTrue(tag, contrastRatio(v.textSecondary, v.bg) >= MIN_CONTRAST_TEXT)
                assertTrue(tag, contrastRatio(v.textMuted, v.bg) >= MIN_CONTRAST_UI)
                // Curated trios clear the UI floor raw — presets should not
                // rely on derivePalette's correction.
                for (accent in v.accents) {
                    assertTrue("$tag accent $accent", contrastRatio(accent, v.surface) >= MIN_CONTRAST_UI)
                }
                // The derived accent layer keeps its floors against the
                // preset's own (tinted) surfaces.
                val derived = derivePalette(
                    v.accents, theme,
                    PaletteSurfaces(bg = v.bg, surface = v.surface, text = v.textPrimary),
                )
                for (token in listOf("--xp", "--xp-2", "--xp-3", "--accent-contrast", "--chart-1", "--chart-4")) {
                    assertTrue("$tag $token", contrastRatio(derived.getValue(token), v.surface) >= MIN_CONTRAST_UI)
                }
                for (token in listOf("--xp-text", "--xp-2-text", "--xp-3-text")) {
                    assertTrue("$tag $token", contrastRatio(derived.getValue(token), v.bg) >= MIN_CONTRAST_TEXT)
                }
            }
        }
    }

    // ── resolvePalette — web suite cases, verbatim ────────────────────────

    @Test
    fun `fixed mode returns the picked preset and the base theme`() {
        val p = PalettePrefs(presetId = "ocean")
        assertEquals(
            PaletteResolution("ocean", PaletteTheme.DARK),
            resolvePalette(p, ctx()),
        )
    }

    @Test
    fun `system mode follows system theme, falling back to base theme`() {
        val p = PalettePrefs(presetId = "ember", switchMode = PaletteSwitchMode.SYSTEM)
        assertEquals(
            PaletteResolution("ember", PaletteTheme.LIGHT),
            resolvePalette(p, ctx(systemTheme = PaletteTheme.LIGHT)),
        )
        assertEquals(
            PaletteResolution("ember", PaletteTheme.DARK),
            resolvePalette(p, ctx()),
        )
    }

    @Test
    fun `time mode picks the slot whose start hour has passed`() {
        val p = PalettePrefs(switchMode = PaletteSwitchMode.TIME)
        // Defaults: dawn 06 → rose/light, day 09 → ocean/light,
        // dusk 18 → ember/dark, night 21 → nebula/dark.
        assertEquals(
            PaletteResolution("rose", PaletteTheme.LIGHT),
            resolvePalette(p, ctx(hour = 7)),
        )
        assertEquals(
            PaletteResolution("ocean", PaletteTheme.LIGHT),
            resolvePalette(p, ctx(hour = 12)),
        )
        assertEquals(
            PaletteResolution("ember", PaletteTheme.DARK),
            resolvePalette(p, ctx(hour = 19, theme = PaletteTheme.LIGHT)),
        )
        assertEquals(
            PaletteResolution("nebula", PaletteTheme.DARK),
            resolvePalette(p, ctx(hour = 23, theme = PaletteTheme.LIGHT)),
        )
    }

    @Test
    fun `time mode wraps past midnight to the night slot and honors boundary minutes`() {
        val p = PalettePrefs(switchMode = PaletteSwitchMode.TIME)
        assertEquals("nebula", resolvePalette(p, ctx(hour = 0, minute = 30)).presetId)
        assertEquals("nebula", resolvePalette(p, ctx(hour = 5, minute = 59)).presetId)
        assertEquals("rose", resolvePalette(p, ctx(hour = 6, minute = 0)).presetId)
    }

    @Test
    fun `time mode honors user-edited slot hours`() {
        val p = PalettePrefs(
            switchMode = PaletteSwitchMode.TIME,
            timeSlots = mapOf(
                TimeSlotId.DAWN to TimeSlot(4, "forest", PaletteTheme.LIGHT),
                TimeSlotId.DAY to TimeSlot(10, "graphite"),
                TimeSlotId.DUSK to TimeSlot(17, "ember", PaletteTheme.DARK),
                TimeSlotId.NIGHT to TimeSlot(22, "nebula", PaletteTheme.DARK),
            ),
        )
        assertEquals("forest", resolvePalette(p, ctx(hour = 9)).presetId)
        assertEquals("graphite", resolvePalette(p, ctx(hour = 10)).presetId)
        // slot without an explicit theme follows the base theme
        assertEquals(PaletteTheme.DARK, resolvePalette(p, ctx(hour = 10)).theme)
    }

    @Test
    fun `weekday mode uses the mapped day and falls back to the fixed preset`() {
        val p = PalettePrefs(
            presetId = "joidy",
            switchMode = PaletteSwitchMode.WEEKDAY,
            weekdayMap = mapOf(3 to PaletteSlot("ocean", PaletteTheme.LIGHT)),
        )
        assertEquals(
            PaletteResolution("ocean", PaletteTheme.LIGHT),
            resolvePalette(p, ctx(dayOfWeek = 3)),
        )
        assertEquals(
            PaletteResolution("joidy", PaletteTheme.DARK),
            resolvePalette(p, ctx(dayOfWeek = 4)),
        )
    }

    @Test
    fun `rotate mode walks the pool one preset per local day, deterministically`() {
        val p = PalettePrefs(
            switchMode = PaletteSwitchMode.ROTATE,
            rotatePool = listOf("ember", "ocean", "forest"),
        )
        val base = 20_249L // any day serial — same anchor the JS run produced
        for (i in 0 until 9) {
            val expected = listOf("ember", "ocean", "forest")[
                Math.floorMod(base + i, 3L).toInt(),
            ]
            assertEquals(expected, resolvePalette(p, ctx(daySerial = base + i)).presetId)
        }
        // Same day → same palette (serial unchanged within a local day).
        assertEquals(
            resolvePalette(p, ctx(daySerial = base)).presetId,
            resolvePalette(p, ctx(hour = 23, daySerial = base)).presetId,
        )
        // Empty pool rotates through every preset.
        val all = PalettePrefs(switchMode = PaletteSwitchMode.ROTATE)
        assertTrue(
            PALETTE_PRESETS.map { it.id }.contains(
                resolvePalette(all, ctx(daySerial = base)).presetId,
            ),
        )
    }

    @Test
    fun `rotate pool index matches the web engine on a known serial`() {
        // Web run (utils/palettes.ts under Node): local day serial 20249,
        // pool [joidy, ember, ocean] → ocean; empty pool → nebula.
        val p = PalettePrefs(
            switchMode = PaletteSwitchMode.ROTATE,
            rotatePool = listOf("joidy", "ember", "ocean"),
        )
        assertEquals(
            PaletteResolution("ocean", PaletteTheme.DARK),
            resolvePalette(p, ctx(daySerial = 20_249)),
        )
        val all = PalettePrefs(switchMode = PaletteSwitchMode.ROTATE)
        assertEquals("nebula", resolvePalette(all, ctx(daySerial = 20_249)).presetId)
    }
}
