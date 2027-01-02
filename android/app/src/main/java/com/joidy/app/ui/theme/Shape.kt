package com.joidy.app.ui.theme

import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Shapes
import androidx.compose.ui.unit.dp

/**
 * Radius scale (#2797) — the web's `--r-*` tokens (`--r-xs 3 --r-sm 2 --r 4
 * --r-md 5 --r-lg-md 6 --r-lg 8 --r-xl 12 --r-full 999`). Joidy's chrome is
 * nearly square — the small radii are the signature, so components default to
 * [JoidyRadius.R] (the panel/button radius), not a M3 pill.
 */
object JoidyRadius {
    val Xs = 3.dp
    val Sm = 2.dp
    /** `--r` — the default: panels, cards, buttons, inputs. */
    val R = 4.dp
    val Md = 5.dp
    val LgMd = 6.dp
    val Lg = 8.dp
    val Xl = 12.dp
    /** `--r-full` — status pills, selected nav item, dots. */
    val Full = 999.dp
}

/**
 * M3 slots mapped onto the web scale so stock M3 widgets (chips, dialogs,
 * sheets) land on Joidy radii too. Kit components set their shape explicitly.
 */
val JoidyShapes = Shapes(
    extraSmall = RoundedCornerShape(JoidyRadius.Sm),
    small = RoundedCornerShape(JoidyRadius.R),
    medium = RoundedCornerShape(JoidyRadius.Md),
    large = RoundedCornerShape(JoidyRadius.Lg),
    extraLarge = RoundedCornerShape(JoidyRadius.Xl),
)
