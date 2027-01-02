package com.joidy.app.feature.notes

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import com.joidy.app.ui.theme.JoidyRadius
import com.joidy.app.ui.theme.JoidyTextStyles
import com.joidy.app.ui.theme.joidy

/**
 * Note markdown renderer (#2795) — a hand-rolled line/block parser rendered
 * to native Compose, covering what Joidy notes actually contain: ATX headers,
 * fenced code, blockquotes, unordered/ordered/task lists, horizontal rules,
 * `**bold**`, `*italic*`/`_em_`, `~~strike~~`, `` `code` ``, `[text](url)`
 * and `[[wikilinks|alias]]`.
 *
 * Deliberately not a library: the evaluated option (jeziellago/compose-
 * markdown) is a JitPack-hosted AndroidView wrapper around Markwon — View
 * interop, no Compose-native styling hooks for Joidy tokens, and its last
 * release predates the current Compose BOM. The repo already hand-rolls for
 * the same reason (feature/chat/MarkdownLite); this is the fuller sibling,
 * and `[[…]]` targets get first-class clickable links via
 * [onWikilink] (title → note id resolution lives in [NotesRepository]).
 */
@Composable
fun NoteMarkdown(
    content: String,
    modifier: Modifier = Modifier,
    onWikilink: (String) -> Unit = {},
) {
    val tokens = joidy()
    val blocks = remember(content) { parseBlocks(content) }
    val linkStyle = TextLinkStyles(
        style = SpanStyle(color = tokens.link, textDecoration = TextDecoration.Underline),
    )
    val wikilinkStyle = TextLinkStyles(
        style = SpanStyle(
            color = tokens.accentText,
            background = tokens.accentTint,
        ),
    )
    val codeStyle = SpanStyle(
        fontFamily = FontFamily.Monospace,
        background = tokens.hover,
    )

    fun inline(text: String): AnnotatedString =
        inlineMarkdown(text, linkStyle, wikilinkStyle, codeStyle, onWikilink)

    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        blocks.forEach { block ->
            when (block) {
                is MdBlock.Heading -> Text(
                    text = inline(block.text),
                    style = when (block.level) {
                        1 -> MaterialTheme.typography.headlineMedium
                        2 -> MaterialTheme.typography.headlineSmall
                        3 -> MaterialTheme.typography.titleLarge
                        else -> MaterialTheme.typography.titleMedium
                    },
                )

                is MdBlock.Code -> Surface(
                    color = tokens.hover,
                    shape = RoundedCornerShape(JoidyRadius.R),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    // Horizontal scroll instead of wrap: a code block is a
                    // verbatim region, not prose.
                    Text(
                        text = block.code,
                        style = JoidyTextStyles.Mono,
                        color = tokens.textPrimary,
                        modifier = Modifier
                            .horizontalScroll(rememberScrollState())
                            .padding(10.dp),
                    )
                }

                is MdBlock.Quote -> Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(IntrinsicSize.Min),
                ) {
                    Box(
                        Modifier
                            .width(3.dp)
                            .fillMaxHeight()
                            .background(tokens.accentBorder),
                    )
                    Text(
                        text = inline(block.text),
                        style = MaterialTheme.typography.bodyMedium,
                        color = tokens.textSecondary,
                        fontStyle = FontStyle.Italic,
                        modifier = Modifier.padding(start = 10.dp),
                    )
                }

                is MdBlock.Rule -> Box(
                    Modifier
                        .fillMaxWidth()
                        .height(1.dp)
                        .background(tokens.border),
                )

                is MdBlock.Bullet -> ListRow(
                    indent = block.indent,
                    marker = when (block.checked) {
                        true -> "☑"
                        false -> "☐"
                        null -> "•"
                    },
                    text = inline(block.text),
                    struck = block.checked == true,
                )

                is MdBlock.Numbered -> ListRow(
                    indent = block.indent,
                    marker = "${block.n}.",
                    text = inline(block.text),
                    struck = false,
                )

                is MdBlock.Paragraph -> Text(
                    text = inline(block.text),
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
    }
}

@Composable
private fun ListRow(
    indent: Int,
    marker: String,
    text: AnnotatedString,
    struck: Boolean,
) {
    Row(
        modifier = Modifier.padding(start = (indent * 14).dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            marker,
            style = MaterialTheme.typography.bodyMedium,
            color = joidy().textMuted,
        )
        Text(
            text,
            style = MaterialTheme.typography.bodyMedium.copy(
                textDecoration = if (struck) TextDecoration.LineThrough else null,
            ),
            color = if (struck) joidy().textMuted else joidy().textPrimary,
            modifier = Modifier.weight(1f),
        )
    }
}

// ── Block model ──────────────────────────────────────────────────────────────

private sealed interface MdBlock {
    data class Heading(val level: Int, val text: String) : MdBlock
    data class Code(val code: String) : MdBlock
    data class Quote(val text: String) : MdBlock
    data object Rule : MdBlock
    /** [checked]: null = plain bullet, true/false = task list state. */
    data class Bullet(val indent: Int, val checked: Boolean?, val text: String) : MdBlock
    data class Numbered(val indent: Int, val n: String, val text: String) : MdBlock
    data class Paragraph(val text: String) : MdBlock
}

private val HEADING = Regex("^(#{1,6})\\s+(.*)$")
private val TASK = Regex("^(\\s*)[-*+]\\s+\\[([ xX])]\\s+(.*)$")
private val BULLET = Regex("^(\\s*)[-*+]\\s+(.*)$")
private val NUMBERED = Regex("^(\\s*)(\\d+)[.)]\\s+(.*)$")
private val QUOTE = Regex("^\\s*>\\s?(.*)$")
private val RULE = Regex("^(?:-{3,}|\\*{3,}|_{3,})$")

private fun indentOf(ws: String): Int =
    (ws.fold(0) { acc, c -> acc + if (c == '\t') 4 else 1 } / 2).coerceIn(0, 4)

private fun parseBlocks(content: String): List<MdBlock> {
    val blocks = mutableListOf<MdBlock>()
    // ``` fence state — even segments are prose, odd are code.
    content.split("```").forEachIndexed { index, part ->
        if (index % 2 == 1) {
            var code = part.trim('\n')
            // Drop a language tag on the fence's first line (```kotlin → kotlin).
            val firstNl = code.indexOf('\n')
            if (firstNl > 0 && code.substring(0, firstNl).matches(Regex("^[\\w+#-]{1,20}$"))) {
                code = code.substring(firstNl + 1)
            }
            if (code.isNotBlank()) blocks += MdBlock.Code(code)
            return@forEachIndexed
        }
        var quoteBuffer = StringBuilder()
        var paragraphBuffer = StringBuilder()

        fun flushQuote() {
            if (quoteBuffer.isNotEmpty()) {
                blocks += MdBlock.Quote(quoteBuffer.toString().trim())
                quoteBuffer = StringBuilder()
            }
        }

        fun flushParagraph() {
            if (paragraphBuffer.isNotEmpty()) {
                blocks += MdBlock.Paragraph(paragraphBuffer.toString().trim())
                paragraphBuffer = StringBuilder()
            }
        }

        fun flushAll() {
            flushQuote()
            flushParagraph()
        }

        part.lines().forEach { raw ->
            val line = raw.trimEnd()
            when {
                line.isBlank() -> flushAll()
                QUOTE.matches(line) -> {
                    flushParagraph()
                    if (quoteBuffer.isNotEmpty()) quoteBuffer.append('\n')
                    quoteBuffer.append(QUOTE.matchEntire(line)!!.groupValues[1])
                }
                HEADING.matches(line) -> {
                    flushAll()
                    val m = HEADING.matchEntire(line)!!
                    blocks += MdBlock.Heading(m.groupValues[1].length, m.groupValues[2])
                }
                RULE.matches(line.trim()) -> {
                    flushAll()
                    blocks += MdBlock.Rule
                }
                TASK.matches(line) -> {
                    flushAll()
                    val m = TASK.matchEntire(line)!!
                    blocks += MdBlock.Bullet(
                        indent = indentOf(m.groupValues[1]),
                        checked = m.groupValues[2].lowercase() == "x",
                        text = m.groupValues[3],
                    )
                }
                BULLET.matches(line) -> {
                    flushAll()
                    val m = BULLET.matchEntire(line)!!
                    blocks += MdBlock.Bullet(
                        indent = indentOf(m.groupValues[1]),
                        checked = null,
                        text = m.groupValues[2],
                    )
                }
                NUMBERED.matches(line) -> {
                    flushAll()
                    val m = NUMBERED.matchEntire(line)!!
                    blocks += MdBlock.Numbered(
                        indent = indentOf(m.groupValues[1]),
                        n = m.groupValues[2],
                        text = m.groupValues[3],
                    )
                }
                else -> {
                    flushQuote()
                    if (paragraphBuffer.isNotEmpty()) paragraphBuffer.append('\n')
                    paragraphBuffer.append(line.trim())
                }
            }
        }
        flushAll()
    }
    return blocks
}

// ── Inline spans ─────────────────────────────────────────────────────────────

/** One pass, leftmost-first: wikilinks, md links, bold, strike, code, em. */
private val INLINE = Regex(
    "\\[\\[([^\\]|]+?)(?:\\|([^\\]]+?))?]]" + // [[target]] / [[target|alias]]
        "|\\[([^\\]]+?)]\\(([^)\\s]+)[^)]*\\)" + // [text](url [title])
        "|\\*\\*([^*]+?)\\*\\*" + // **bold**
        "|__([^_]+?)__" + // __bold__
        "|~~([^~]+?)~~" + // ~~strike~~
        "|`([^`]+?)`" + // `code`
        "|\\*([^*\\n]+?)\\*" + // *em*
        "|_([^_\\n]+?)_", // _em_
)

private fun inlineMarkdown(
    text: String,
    linkStyle: TextLinkStyles,
    wikilinkStyle: TextLinkStyles,
    codeStyle: SpanStyle,
    onWikilink: (String) -> Unit,
): AnnotatedString = buildAnnotatedString {
    var cursor = 0
    for (match in INLINE.findAll(text)) {
        if (match.range.first > cursor) {
            append(text.substring(cursor, match.range.first))
        }
        val g = match.groupValues
        when {
            g[1].isNotEmpty() -> {
                // [[target|alias]] — clickable, resolves to a note by title.
                val target = g[1].trim()
                val label = g[2].ifEmpty { target }
                val link = LinkAnnotation.Clickable(
                    tag = "wikilink",
                    styles = wikilinkStyle,
                    linkInteractionListener = { onWikilink(target) },
                )
                withLink(link) {
                    withStyle(SpanStyle(fontWeight = FontWeight.Medium)) { append(label) }
                }
            }
            g[3].isNotEmpty() -> {
                // [text](url) — LocalUriHandler opens it.
                withLink(LinkAnnotation.Url(url = g[4], styles = linkStyle)) {
                    append(g[3])
                }
            }
            g[5].isNotEmpty() || g[6].isNotEmpty() ->
                withStyle(SpanStyle(fontWeight = FontWeight.Bold)) {
                    append(g[5].ifEmpty { g[6] })
                }
            g[7].isNotEmpty() ->
                withStyle(SpanStyle(textDecoration = TextDecoration.LineThrough)) {
                    append(g[7])
                }
            g[8].isNotEmpty() ->
                withStyle(codeStyle) { append(g[8]) }
            g[9].isNotEmpty() || g[10].isNotEmpty() ->
                withStyle(SpanStyle(fontStyle = FontStyle.Italic)) {
                    append(g[9].ifEmpty { g[10] })
                }
        }
        cursor = match.range.last + 1
    }
    if (cursor < text.length) append(text.substring(cursor))
}
