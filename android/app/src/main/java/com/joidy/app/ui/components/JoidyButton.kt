package com.joidy.app.ui.components

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ProvideTextStyle
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.joidy.app.ui.theme.JoidyRadius
import com.joidy.app.ui.theme.JoidyTextStyles
import com.joidy.app.ui.theme.joidy

/**
 * Button kit (#2797) — the web `.btn` family:
 *
 *  - [JoidyButtonVariant.Primary] = `.btn-primary`: solid `--xp` fill +
 *    computed `--xp-contrast-text`, border keeps the xp hue (no seam).
 *  - [JoidyButtonVariant.Outline] = `.btn` base: transparent, 1px `--border`,
 *    `--text-secondary` label (the web's default button).
 *  - [JoidyButtonVariant.Ghost] = `.btn-ghost`: borderless.
 *  - [compact] = `.intg-btn`: mono 11px, tighter padding — the compact action
 *    used inline in rows.
 *
 * Disabled mirrors `.btn:disabled` (opacity .45). Min touch target stays
 * 48dp (#2779) — the web's 36px rows grow to the a11y floor here.
 */
enum class JoidyButtonVariant { Primary, Outline, Ghost }

@Composable
fun JoidyButton(
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    variant: JoidyButtonVariant = JoidyButtonVariant.Primary,
    compact: Boolean = false,
    enabled: Boolean = true,
    content: @Composable RowScope.() -> Unit,
) {
    val tokens = joidy()
    val (container, contentColor, border) = when (variant) {
        JoidyButtonVariant.Primary -> Triple(tokens.accent, tokens.accentContrastText, tokens.accent)
        JoidyButtonVariant.Outline -> Triple(Color.Transparent, tokens.textSecondary, tokens.border)
        JoidyButtonVariant.Ghost -> Triple(Color.Transparent, tokens.textSecondary, Color.Transparent)
    }
    Surface(
        onClick = onClick,
        enabled = enabled,
        shape = RoundedCornerShape(JoidyRadius.R),
        color = container,
        contentColor = contentColor,
        border = BorderStroke(1.dp, border),
        modifier = modifier
            .heightIn(min = 48.dp)
            .alpha(if (enabled) 1f else 0.45f),
    ) {
        CompositionLocalProvider(LocalContentColor provides contentColor) {
            ProvideTextStyle(
                value = if (compact) {
                    JoidyTextStyles.Mono.copy(fontSize = 11.sp)
                } else {
                    MaterialTheme.typography.labelLarge
                },
            ) {
                Row(
                    modifier = Modifier
                        .defaultMinSize(minHeight = 36.dp)
                        .padding(
                            horizontal = if (compact) 12.dp else 16.dp,
                            vertical = if (compact) 6.dp else 8.dp,
                        ),
                    horizontalArrangement = Arrangement.spacedBy(
                        if (compact) 4.dp else 8.dp,
                        Alignment.CenterHorizontally,
                    ),
                    verticalAlignment = Alignment.CenterVertically,
                    content = content,
                )
            }
        }
    }
}

/** `.btn-icon` — the 36px square icon action (48dp touch floor preserved). */
@Composable
fun JoidyIconButton(
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    content: @Composable () -> Unit,
) {
    val tokens = joidy()
    Surface(
        onClick = onClick,
        enabled = enabled,
        shape = RoundedCornerShape(JoidyRadius.R),
        color = Color.Transparent,
        contentColor = tokens.textSecondary,
        modifier = modifier
            .heightIn(min = 48.dp)
            .defaultMinSize(minWidth = 48.dp),
    ) {
        Row(
            modifier = Modifier
                .defaultMinSize(minWidth = 36.dp, minHeight = 36.dp)
                .padding(6.dp),
            horizontalArrangement = Arrangement.Center,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            content()
        }
    }
}

/** Shared label — keeps call sites terse: `JoidyButton { JoidyButtonLabel("Save") }`. */
@Composable
fun JoidyButtonLabel(text: String) {
    Text(text)
}
