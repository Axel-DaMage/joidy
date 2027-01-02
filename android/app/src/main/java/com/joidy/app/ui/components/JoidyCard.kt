package com.joidy.app.ui.components

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.joidy.app.ui.theme.JoidyRadius
import com.joidy.app.ui.theme.joidy

/**
 * Panel Border Standard (#2797) — the Compose twin of
 * `.card { border: 1px solid var(--border); border-radius: var(--r);
 * background: var(--surface); padding: var(--s4) }` — flat surface, hairline
 * border, `--r` (4dp) corners. No shadow: Joidy's design language is a single
 * continuous surface, so elevation deliberately stays at zero and separation
 * comes from the border.
 *
 * [compact] maps to `.card-sm` (padding `--s3` = 12dp instead of `--s4` = 16dp).
 * [onClick] turns it into an interactive panel (`.m-lift` equivalents are the
 * accent-border hover; on Android the pressed ripple is the affordance).
 */
@Composable
fun JoidyCard(
    modifier: Modifier = Modifier,
    compact: Boolean = false,
    onClick: (() -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val tokens = joidy()
    val innerPadding = if (compact) 12.dp else 16.dp
    val shape = RoundedCornerShape(JoidyRadius.R)
    val border = BorderStroke(1.dp, tokens.border)

    if (onClick != null) {
        Surface(
            onClick = onClick,
            modifier = modifier,
            shape = shape,
            color = tokens.surface,
            border = border,
            ) {
            Column(modifier = Modifier.padding(innerPadding), content = content)
        }
    } else {
        Surface(
            modifier = modifier,
            shape = shape,
            color = tokens.surface,
            border = border,
        ) {
            Column(modifier = Modifier.padding(innerPadding), content = content)
        }
    }
}
