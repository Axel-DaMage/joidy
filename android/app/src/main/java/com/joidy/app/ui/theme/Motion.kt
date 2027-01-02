package com.joidy.app.ui.theme

import android.provider.Settings
import androidx.compose.animation.EnterTransition
import androidx.compose.animation.core.CubicBezierEasing
import androidx.compose.animation.core.FiniteAnimationSpec
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.scaleIn
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Motion tokens (#2797) — the web's `--t-*` / `--ease-out` /
 * `MOTION_DURATION` twins (`frontend/src/lib/utils/motion.ts`, app.css
 * `#1657`).
 *
 * Entrances are the three web beats: rise (translateY 8px + fade, 450ms),
 * pop (scale 0.5→1 + fade, 450ms) and fade (translateY 4px + fade, 400ms),
 * all on the shared ease-out curve with a per-item stagger of
 * `min(index * 60ms, 360ms)` (the `--m-i` pattern).
 *
 * Reduced motion: the web collapses every animation under
 * `prefers-reduced-motion`; the Android twin is
 * `Settings.Global.ANIMATOR_DURATION_SCALE == 0f` (developer option +
 * accessibility "remove animations"). When set, every helper returns
 * `EnterTransition.None`.
 */
object JoidyMotion {
    // Micro-interactions (--t-fast / --t-normal / --t-slow).
    const val Fast = 50
    const val Normal = 80
    const val Slow = 120

    // Entrance beats (--t-enter / --t-grow / --t-fade).
    const val Enter = 450
    const val Grow = 700
    const val Fade = 400

    // Per-item stagger: --m-i * 60ms, hard ceiling 360ms.
    const val StaggerStepMs = 60
    const val StaggerMaxMs = 360

    /** --ease-out: cubic-bezier(0.2, 0.7, 0.2, 1). */
    val EaseOut = CubicBezierEasing(0.2f, 0.7f, 0.2f, 1f)

    /** Stagger delay for item `index` (the `--m-i` pattern). */
    fun staggerDelay(index: Int): Int = min(index * StaggerStepMs, StaggerMaxMs)

    fun <T> tween(duration: Int, delay: Int = 0): FiniteAnimationSpec<T> =
        tween(durationMillis = duration, delayMillis = delay, easing = EaseOut)
}

/**
 * True when the system animator scale is 0 — the reduced-motion twin of the
 * web's `prefersReducedMotion()`. Read once per composition; the setting
 * changes rarely and screens re-enter on resume anyway.
 */
@Composable
fun rememberReducedMotion(): Boolean {
    val context = LocalContext.current
    return remember {
        runCatching {
            Settings.Global.getFloat(
                context.contentResolver,
                Settings.Global.ANIMATOR_DURATION_SCALE,
                1f,
            ) == 0f
        }.getOrDefault(false)
    }
}

/** `.m-rise` — fade + 8px lift, the standard card/row entrance. */
@Composable
fun joidyRise(index: Int = 0): EnterTransition {
    if (rememberReducedMotion()) return EnterTransition.None
    val offset = with(LocalDensity.current) { 8.dp.roundToPx() }
    val delay = JoidyMotion.staggerDelay(index)
    return fadeIn(JoidyMotion.tween(JoidyMotion.Enter, delay)) +
        slideInVertically(JoidyMotion.tween(JoidyMotion.Enter, delay)) { offset }
}

/** `.m-pop` — fade + scale 0.5→1, the dense-cell entrance. */
@Composable
fun joidyPop(index: Int = 0): EnterTransition {
    if (rememberReducedMotion()) return EnterTransition.None
    val delay = JoidyMotion.staggerDelay(index)
    return fadeIn(JoidyMotion.tween(JoidyMotion.Enter, delay)) +
        scaleIn(JoidyMotion.tween(JoidyMotion.Enter, delay), initialScale = 0.5f)
}

/**
 * Wrapper that plays an entrance on first composition — `AnimatedVisibility`
 * only animates on a false→true flip, so this flips a remembered flag after
 * the first frame. Honors reduced motion (renders instantly).
 */
@Composable
fun JoidyAppear(
    index: Int = 0,
    enter: EnterTransition? = null,
    content: @Composable () -> Unit,
) {
    if (rememberReducedMotion()) {
        content()
        return
    }
    var visible by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { visible = true }
    AnimatedVisibility(visible = visible, enter = enter ?: joidyRise(index)) {
        content()
    }
}

/** `.m-fade` — quiet fade + 4px lift, the KPI beat. */
@Composable
fun joidyFade(index: Int = 0): EnterTransition {
    if (rememberReducedMotion()) return EnterTransition.None
    val offset = with(LocalDensity.current) { 4.dp.roundToPx() }
    val delay = JoidyMotion.staggerDelay(index)
    return fadeIn(JoidyMotion.tween(JoidyMotion.Fade, delay)) +
        slideInVertically(JoidyMotion.tween(JoidyMotion.Fade, delay)) { offset }
}
