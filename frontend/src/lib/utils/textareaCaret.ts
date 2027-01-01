// Caret → pixel coordinates for a <textarea> (#2557), used to anchor the
// `[[`/`/` suggestion popup under the insertion point.
//
// Standard mirror-div technique: a hidden element clones every style that
// affects text layout, receives the text up to the caret plus a marker span,
// and the marker's offset gives the caret position. Returning VIEWPORT-fixed
// coordinates (getBoundingClientRect-relative, scroll-adjusted) lets the
// popup use `position: fixed` and escape the container's `overflow: hidden`.

// Every computed style that changes where a glyph lands: box model, font,
// and — critically — the wrapping rules, since `.editor-container.no-wrap`
// switches the textarea to `white-space: pre`.
const MIRROR_PROPS = [
  'boxSizing',
  'width',
  'height',
  'paddingTop',
  'paddingRight',
  'paddingBottom',
  'paddingLeft',
  'borderTopWidth',
  'borderRightWidth',
  'borderBottomWidth',
  'borderLeftWidth',
  'fontFamily',
  'fontSize',
  'fontWeight',
  'fontStyle',
  'fontVariant',
  'letterSpacing',
  'lineHeight',
  'textTransform',
  'textIndent',
  'textAlign',
  'tabSize',
  'whiteSpace',
  'wordWrap',
  'overflowWrap',
  'wordBreak',
] as const;

export interface CaretCoords {
  /** Viewport x of the caret. */
  left: number;
  /** Viewport y of the caret's line TOP. */
  top: number;
  /** Rendered line height (for placing the popup below the line). */
  lineHeight: number;
}

export function textareaCaretCoords(el: HTMLTextAreaElement, index: number): CaretCoords {
  const rect = el.getBoundingClientRect();
  const cs = getComputedStyle(el);

  const mirror = document.createElement('div');
  const s = mirror.style;
  s.position = 'absolute';
  s.top = '0';
  s.left = '0';
  s.visibility = 'hidden';
  s.overflow = 'hidden';
  for (const p of MIRROR_PROPS) {
    s.setProperty(
      p.replace(/[A-Z]/g, (c) => '-' + c.toLowerCase()),
      cs.getPropertyValue(p.replace(/[A-Z]/g, (c) => '-' + c.toLowerCase()))
    );
  }

  const before = el.value.substring(0, index);
  const after = el.value.substring(index);
  mirror.append(
    document.createTextNode(before),
    // Zero-width space: the marker consumes no width but still reports the
    // caret's x/y, including at a soft-wrap boundary.
    Object.assign(document.createElement('span'), { textContent: '\u200b' }),
    // The trailing text keeps soft-wrap positions honest — without it a
    // caret mid-word could measure a different break than the real textarea.
    document.createTextNode(after)
  );

  document.body.appendChild(mirror);
  const marker = mirror.childNodes[1] as HTMLElement;
  const left = rect.left + marker.offsetLeft - el.scrollLeft;
  const top = rect.top + marker.offsetTop - el.scrollTop;
  document.body.removeChild(mirror);

  const parsed = parseFloat(cs.lineHeight);
  const fontSize = parseFloat(cs.fontSize);
  const lineHeight = Number.isFinite(parsed)
    ? parsed
    : Number.isFinite(fontSize)
      ? fontSize * 1.4
      : 20;

  return { left, top, lineHeight };
}
