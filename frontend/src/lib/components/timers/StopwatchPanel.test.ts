import { cleanup, fireEvent, render } from '@testing-library/svelte';
import { afterEach, describe, expect, it } from 'vitest';
import { resetStopwatch } from '$lib/stores/timers';
import StopwatchPanel from './StopwatchPanel.svelte';

afterEach(() => {
  cleanup();
  resetStopwatch();
});

describe('StopwatchPanel', () => {
  it('keeps the same buttons in every state and lists laps only when running', async () => {
    const { container, getByRole } = render(StopwatchPanel);
    const shape = () => [
      container.querySelectorAll('.controls button').length,
      container.querySelectorAll('.laps').length,
    ];
    const lap = getByRole('button', { name: 'Vuelta' }) as HTMLButtonElement;
    // Idle: no laps area at all (the hint text was removed).
    expect(shape()).toEqual([3, 0]);
    expect(lap.disabled).toBe(true);

    await fireEvent.click(getByRole('button', { name: 'Iniciar' }));
    expect(shape()).toEqual([3, 1]);
    await fireEvent.click(lap);
    await fireEvent.click(lap);
    expect(container.querySelectorAll('tbody tr')).toHaveLength(3);

    // Pausing keeps the lap in progress listed instead of pulling the rows up.
    await fireEvent.click(getByRole('button', { name: 'Pausar' }));
    expect(shape()).toEqual([3, 1]);
    expect(container.querySelectorAll('tbody tr')).toHaveLength(3);
  });
});
