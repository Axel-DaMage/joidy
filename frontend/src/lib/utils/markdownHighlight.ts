// Editor syntax highlighter extracted from NoteEditor.svelte (#210).
// Produces a lightweight HTML overlay for the raw-markdown textarea backdrop.

export function highlightMarkdown(text: string): string {
  if (!text) return '';
  let html = text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

  // Multiline code blocks
  html = html.replace(/^(`{3,})(.*)$/gm, '<span style="color: var(--text-muted);">$1$2</span>');

  // Headers
  html = html.replace(/^(#{1,6})(\s+.+)$/gm, (match, hashes, rest) => {
    const level = hashes.length;
    return `<span style="color: var(--md-h${level}); font-weight: 500;">${hashes}${rest}</span>`;
  });

  // Blockquotes — a leading `[!type]` marker (Obsidian callout, #2528) gets
  // an accent span; the rest of the quote keeps the plain quote styling.
  html = html.replace(/^(&gt;\s*)(.*)$/gm, (_match, quote: string, rest: string) => {
    const styled = rest.replace(
      /^\[!([A-Za-z0-9-]+)\][+-]?/,
      '<span style="color: var(--info); font-weight: 600;">$&</span>'
    );
    return `<span style="color: var(--text-secondary); border-left: 2px solid var(--border); padding-left: 6px; font-style: italic;">${quote}${styled}</span>`;
  });

  // Lists (unordered and ordered)
  html = html.replace(
    /^(\s*)([-*+]|\d+\.)(\s+)/gm,
    '$1<span style="color: var(--md-h1, var(--xp)); font-weight: bold;">$2</span>$3'
  );

  // Bold + Italic
  html = html.replace(
    /(\*\*\*|___)([^\s](?:.*?[^\s])?)\1/g,
    '<span style="font-weight: bold; font-style: italic; color: var(--md-h2, var(--xp));">$1$2$1</span>'
  );

  // Bold
  html = html.replace(
    /(\*\*|__)([^\s](?:.*?[^\s])?)\1/g,
    '<span style="font-weight: bold; color: var(--text-primary);">$1$2$1</span>'
  );

  // Italic. Lookbehind regexes are a parse-time SyntaxError on Safari <16.4,
  // which killed the whole highlighter there (#1311) — capture the boundary
  // character instead and emit it back as $1.
  html = html.replace(
    /(^|[^*])\*([^\s*](?:.*?[^\s*])?)\*(?!\*)/g,
    '$1<span style="font-style: italic; color: var(--text-secondary);">*$2*</span>'
  );
  html = html.replace(
    /(^|[^_])_([^\s_](?:.*?[^\s_])?)_(?!_)/g,
    '$1<span style="font-style: italic; color: var(--text-secondary);">_$2_</span>'
  );

  // Strikethrough
  html = html.replace(
    /(~~)([^\s](?:.*?[^\s])?)\1/g,
    '<span style="text-decoration: line-through; opacity: 0.6;">$1$2$1</span>'
  );

  // Inline code
  html = html.replace(
    /(`)(.*?)\1/g,
    '<span style="background: var(--elevated); color: var(--md-h1, var(--xp)); border-radius: 3px; padding: 0 2px;">$1$2$1</span>'
  );

  // Links (standard markdown)
  html = html.replace(
    /(\[)([^\]]+)(\])(\()([^)]+)(\))/g,
    '<span style="color: var(--text-muted)">$1</span><span style="color: var(--md-h2, var(--xp))">$2</span><span style="color: var(--text-muted)">$3$4</span><span style="color: var(--text-muted); text-decoration: underline;">$5</span><span style="color: var(--text-muted)">$6</span>'
  );

  // Tags line
  html = html.replace(
    /^(#\s*Tags?:\s*)(.*)$/gim,
    '<span style="opacity: 0.3; font-size: 0.9em;">$1$2</span>'
  );

  // Obsidian Wikilinks & Tags
  html = html.replace(
    /(#Tag:\s*)?(\[\[)([^\]]+)(\]\])/g,
    (match, tagPrefix, openBracket, content, closeBracket) => {
      if (tagPrefix) {
        return `<span style="opacity: 0.3; font-size: 0.9em;">${tagPrefix}${openBracket}${content}${closeBracket}</span>`;
      }
      return `<span style="color: var(--text-muted)">${openBracket}</span><span style="color: var(--md-h2, var(--xp))">${content}</span><span style="color: var(--text-muted)">${closeBracket}</span>`;
    }
  );

  // Ensure trailing newlines render correctly
  if (html.endsWith('\n')) {
    html += '<br/>';
  }

  return html;
}
