package com.joidy.app.ui.components

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import com.joidy.app.ui.theme.JoidyTextStyles
import com.joidy.app.ui.theme.joidy

/**
 * Section header (#2797) — the web `.section-header`: a muted 12px title row
 * (space-between, optional trailing slot) that acts as a traversal landmark
 * (#2779 keeps the `heading()` semantics).
 *
 * [eyebrow] renders the `.label` style (10px mono uppercase) — the heavier
 * eyebrow treatment used over cards; the default is the quieter 12px
 * secondary-text title matching `.section-header h4`.
 */
@Composable
fun JoidySectionHeader(
    title: String,
    modifier: Modifier = Modifier,
    eyebrow: Boolean = false,
    trailing: @Composable (() -> Unit)? = null,
) {
    val tokens = joidy()
    Row(
        modifier = modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            if (eyebrow) title.uppercase() else title,
            style = if (eyebrow) JoidyTextStyles.Label else JoidyTextStyles.Caption,
            color = if (eyebrow) tokens.textMuted else tokens.textSecondary,
            modifier = Modifier.semantics { heading() },
        )
        trailing?.invoke()
    }
}
