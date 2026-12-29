import { describe, it, expect, beforeEach } from 'vitest';
import { render, cleanup, fireEvent } from '@testing-library/svelte';
import { tick } from 'svelte';

import TimeWidget from './TimeWidget.svelte';

describe('TimeWidget — timezone error announcement (#2056)', () => {
  beforeEach(() => {
    cleanup();
  });

  it('announces invalid timezone via role="alert" and links input with aria-invalid/aria-describedby', async () => {
    const { container } = render(TimeWidget);

    const clockBtn = container.querySelector('button.clock') as HTMLButtonElement;
    expect(clockBtn).not.toBeNull();
    fireEvent.click(clockBtn);
    await tick();

    const input = container.querySelector('input.tz-input') as HTMLInputElement;
    expect(input).not.toBeNull();
    expect(input.getAttribute('aria-invalid')).toBeNull();
    expect(input.getAttribute('aria-describedby')).toBeNull();

    // Submit an invalid timezone.
    await fireEvent.input(input, { target: { value: 'Not/A_Real_Zone' } });
    await fireEvent.keyDown(input, { key: 'Enter' });
    await tick();

    const errorEl = container.querySelector('.tz-error') as HTMLElement;
    expect(errorEl).not.toBeNull();
    expect(errorEl.getAttribute('role')).toBe('alert');
    expect(errorEl.id).toBeTruthy();

    expect(input.getAttribute('aria-invalid')).toBe('true');
    expect(input.getAttribute('aria-describedby')).toBe(errorEl.id);

    // Editing the input clears the error and ARIA invalid linkage.
    await fireEvent.input(input, { target: { value: 'UTC' } });
    await tick();
    expect(container.querySelector('.tz-error')).toBeNull();
    expect(input.getAttribute('aria-invalid')).toBeNull();
    expect(input.getAttribute('aria-describedby')).toBeNull();
  });
});
