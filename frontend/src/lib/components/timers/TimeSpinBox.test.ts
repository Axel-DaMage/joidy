import { cleanup, fireEvent, render } from '@testing-library/svelte';
import { afterEach, describe, expect, it } from 'vitest';
import TimeSpinBox from './TimeSpinBox.svelte';

const props = { max: 59, ariaLabel: 'Minuto', stepUpLabel: 'Más', stepDownLabel: 'Menos' };

afterEach(cleanup);

describe('TimeSpinBox', () => {
  it('pads to two digits after loading, stepping and typing', async () => {
    const { getByLabelText } = render(TimeSpinBox, { ...props, value: 0, pad: true });
    const input = getByLabelText('Minuto') as HTMLInputElement;
    expect(input.value).toBe('00');

    await fireEvent.click(getByLabelText('Más'));
    expect(input.value).toBe('01');

    input.focus();
    await fireEvent.input(input, { target: { value: '7' } });
    expect(input.value).toBe('7');
    input.blur();
    expect(input.value).toBe('07');
  });

  it('leaves plain numbers alone by default', () => {
    const { getByLabelText } = render(TimeSpinBox, { ...props, value: 5 });
    expect((getByLabelText('Minuto') as HTMLInputElement).value).toBe('5');
  });
});
