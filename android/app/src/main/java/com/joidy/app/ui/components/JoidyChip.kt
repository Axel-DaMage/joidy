package com.joidy.app.ui.components

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import com.joidy.app.ui.theme.JoidyRadius
import com.joidy.app.ui.theme.JoidyTextStyles
import com.joidy.app.ui.theme.joidy

/**
 * Chips (#2797).
 *
 * [JoidyStatusPill] is the `.intg-status` twin — a pill with a 6px state dot
 * in mono 10px: `.on` = success-tinted border/text, `.warn` = accent,
 * `.off`/default = muted on `--border`.
 *
 * [JoidyChip] is the interactive counterpart (suggestion chips, filters):
 * pill shape, `--border` hairline; selected renders the `.nav-item.active`
 * treatment — `--xp-tint` fill, `--xp` border, `--xp-text` label.
 */

enum class JoidyStatus { On, Off, Warn, Error }

@Composable
fun JoidyStatusPill(
    status: JoidyStatus,
    label: String,
    modifier: Modifier = Modifier,
) {
    val tokens = joidy()
    val (text, border, dot) = when (status) {
        JoidyStatus.On -> Triple(tokens.success, tokens.success.copy(alpha = 0.4f), tokens.success)
        JoidyStatus.Warn -> Triple(tokens.accent, tokens.accent.copy(alpha = 0.4f), tokens.accent)
        JoidyStatus.Error -> Triple(tokens.error, tokens.error.copy(alpha = 0.4f), tokens.error)
        JoidyStatus.Off -> Triple(tokens.textMuted, tokens.border, tokens.textMuted)
    }
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(JoidyRadius.Full),
        color = Color.Transparent,
        border = BorderStroke(1.dp, border),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
            horizontalArrangement = Arrangement.spacedBy(5.dp, Alignment.CenterHorizontally),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            androidx.compose.foundation.layout.Box(
                Modifier
                    .size(6.dp)
                    .clip(CircleShape)
                    .background(dot),
            )
            Text(label.uppercase(), style = JoidyTextStyles.Label, color = text)
        }
    }
}

/** Interactive pill (suggestion/filter/selectable tag). */
@Composable
fun JoidyChip(
    label: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    selected: Boolean = false,
    enabled: Boolean = true,
    trailing: @Composable (() -> Unit)? = null,
) {
    val tokens = joidy()
    Surface(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.heightIn(min = 32.dp),
        shape = RoundedCornerShape(JoidyRadius.Full),
        color = if (selected) tokens.accentTint else Color.Transparent,
        contentColor = if (selected) tokens.accentText else tokens.textSecondary,
        border = BorderStroke(1.dp, if (selected) tokens.accent else tokens.border),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(4.dp, Alignment.CenterHorizontally),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(label, style = JoidyTextStyles.Mono)
            trailing?.invoke()
        }
    }
}

/** Non-interactive tag/pill with an optional trailing slot (`.chip`). */
@Composable
fun JoidyTag(
    label: String,
    modifier: Modifier = Modifier,
    trailing: @Composable (() -> Unit)? = null,
) {
    val tokens = joidy()
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(JoidyRadius.Full),
        color = tokens.hover,
        border = BorderStroke(1.dp, tokens.border),
    ) {
        Row(
            modifier = Modifier
                .defaultMinSize(minHeight = 24.dp)
                .padding(horizontal = 8.dp, vertical = 3.dp),
            horizontalArrangement = Arrangement.spacedBy(4.dp, Alignment.CenterHorizontally),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(label, style = JoidyTextStyles.Mono, color = tokens.textSecondary)
            trailing?.invoke()
        }
    }
}
