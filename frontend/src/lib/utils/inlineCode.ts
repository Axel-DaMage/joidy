export interface InlineCodePart {
  text: string;
  code: boolean;
}

/** Splits a translated message on `backticks` so callers can render code spans. */
export function splitInlineCode(message: string): InlineCodePart[] {
  return message
    .split('`')
    .map((text, i) => ({ text, code: i % 2 === 1 }))
    .filter((part) => part.text !== '');
}
