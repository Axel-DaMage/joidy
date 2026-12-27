import { describe, expect, it } from 'vitest';
import { splitInlineCode } from './inlineCode';

describe('splitInlineCode', () => {
  it('marks backticked segments as code', () => {
    expect(splitInlineCode('Run `joidy up` to restart')).toEqual([
      { text: 'Run ', code: false },
      { text: 'joidy up', code: true },
      { text: ' to restart', code: false },
    ]);
  });

  it('drops empty segments and keeps plain text intact', () => {
    expect(splitInlineCode('`a`')).toEqual([{ text: 'a', code: true }]);
    expect(splitInlineCode('plain')).toEqual([{ text: 'plain', code: false }]);
  });
});
