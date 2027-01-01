package com.joidy.app.feature.chat

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp

/**
 * Markdown-lite renderer (#2736): fenced ``` code blocks, `- `/`* `/numbered
 * lists, `**bold**` and `` `inline code` ``. Deliberately hand-rolled — the
 * assistant's replies only use this subset, and a full markdown dependency
 * is not warranted for it.
 */
private sealed interface MdBlock {
    data class Code(val code: String) : MdBlock
    data class Lines(val lines: List<MdLine>) : MdBlock
}

private sealed interface MdLine {
    data class Paragraph(val text: String) : MdLine
    data class Bullet(val text: String) : MdLine
    data class Numbered(val n: String, val text: String) : MdLine
}

private val NUMBERED = Regex("^(\\d+)[.)]\\s+(.*)$")
private val INLINE = Regex("\\*\\*([^*]+)\\*\\*|`([^`]+)`")

private fun parseBlocks(text: String): List<MdBlock> {
    // Split on ``` fences: even segments are prose, odd are code.
    return text.split("```")
        .mapIndexed { index, part ->
            if (index % 2 == 1) {
                var code = part.trim('\n')
                // Drop a language tag on the fence's first line (```kotlin → kotlin).
                val firstNl = code.indexOf('\n')
                if (firstNl > 0 && code.substring(0, firstNl).matches(Regex("^[\\w+#-]{1,20}$"))) {
                    code = code.substring(firstNl + 1)
                }
                MdBlock.Code(code)
            } else {
                val lines = part.lines().mapNotNull { raw ->
                    val line = raw.trimEnd()
                    when {
                        line.isBlank() -> null
                        line.trimStart().startsWith("- ") || line.trimStart().startsWith("* ") ->
                            MdLine.Bullet(line.trimStart().drop(2))
                        else -> NUMBERED.matchEntire(line.trimStart())?.let {
                            MdLine.Numbered(it.groupValues[1], it.groupValues[2])
                        } ?: MdLine.Paragraph(line)
                    }
                }
                MdBlock.Lines(lines)
            }
        }
        .filter { block ->
            when (block) {
                is MdBlock.Code -> block.code.isNotBlank()
                is MdBlock.Lines -> block.lines.isNotEmpty()
            }
        }
}

private fun inlineMarkdown(text: String): AnnotatedString = buildAnnotatedString {
    var cursor = 0
    for (match in INLINE.findAll(text)) {
        if (match.range.first > cursor) append(text.substring(cursor, match.range.first))
        val bold = match.groupValues[1]
        val code = match.groupValues[2]
        when {
            bold.isNotEmpty() -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(bold) }
            code.isNotEmpty() -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) { append(code) }
        }
        cursor = match.range.last + 1
    }
    if (cursor < text.length) append(text.substring(cursor))
}

@Composable
fun MarkdownLiteText(text: String, modifier: Modifier = Modifier) {
    val blocks = remember(text) { parseBlocks(text) }
    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(6.dp)) {
        blocks.forEach { block ->
            when (block) {
                is MdBlock.Code -> Surface(
                    color = MaterialTheme.colorScheme.surface,
                    shape = RoundedCornerShape(6.dp),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text(
                        text = block.code,
                        style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                        modifier = Modifier.padding(8.dp),
                    )
                }
                is MdBlock.Lines -> Column {
                    block.lines.forEach { line ->
                        when (line) {
                            is MdLine.Paragraph -> Text(inlineMarkdown(line.text))
                            is MdLine.Bullet -> Row {
                                Text("• ")
                                Text(inlineMarkdown(line.text))
                            }
                            is MdLine.Numbered -> Row {
                                Text("${line.n}. ")
                                Text(inlineMarkdown(line.text))
                            }
                        }
                    }
                }
            }
        }
    }
}
