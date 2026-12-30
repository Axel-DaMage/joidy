import { describe, it, expect } from 'vitest';
import { highlightMarkdown } from './markdownHighlight';

describe('highlightMarkdown', () => {
	it('returns empty string for empty input', () => {
		expect(highlightMarkdown('')).toBe('');
	});

	it('escapes HTML before styling', () => {
		const out = highlightMarkdown('<b>&amp;</b>');
		expect(out).not.toContain('<b>');
		expect(out).toContain('&lt;b&gt;');
	});

	it('styles headers per level', () => {
		expect(highlightMarkdown('# Title')).toContain('--md-h1');
		expect(highlightMarkdown('### Title')).toContain('--md-h3');
	});

	it('styles fenced code markers as muted', () => {
		expect(highlightMarkdown('```ts')).toContain('--text-muted');
	});

	it('styles blockquotes and Obsidian callouts', () => {
		const quote = highlightMarkdown('> hello');
		expect(quote).toContain('border-left: 2px solid var(--border)');
		const callout = highlightMarkdown('> [!note] text');
		expect(callout).toContain('--info');
	});

	it('styles list bullets', () => {
		expect(highlightMarkdown('- item')).toContain('font-weight: bold');
		expect(highlightMarkdown('2. item')).toContain('font-weight: bold');
	});

	it('styles bold, italic, strikethrough, inline code', () => {
		expect(highlightMarkdown('**b**')).toContain('font-weight: bold; color: var(--text-primary)');
		expect(highlightMarkdown('x *i* y')).toContain('font-style: italic');
		expect(highlightMarkdown('~~gone~~')).toContain('line-through');
		expect(highlightMarkdown('`code`')).toContain('background: var(--elevated)');
	});

	it('styles markdown links', () => {
		const out = highlightMarkdown('[label](https://x)');
		expect(out).toContain('text-decoration: underline');
		expect(out).toContain('label');
	});

	it('styles wikilinks and dims "#Tags:" lines', () => {
		const plain = highlightMarkdown('[[Note]]');
		expect(plain).toContain('--md-h2, var(--xp)');
		// A "#Tags:" header line is dimmed entirely (space after # would make it
		// a markdown header instead).
		const tagged = highlightMarkdown('#Tags: [[Note]]');
		expect(tagged).toContain('opacity: 0.3');
	});

	it('appends <br/> for a trailing newline', () => {
		expect(highlightMarkdown('line\n').endsWith('<br/>')).toBe(true);
		expect(highlightMarkdown('line').endsWith('<br/>')).toBe(false);
	});
});
