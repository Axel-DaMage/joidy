import { cleanup, fireEvent, render } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { use24HourClock } from '$lib/stores/settings';
import type { Alarm } from '$lib/stores/timers';
import AlarmEditorModal from './AlarmEditorModal.svelte';

const alarm: Alarm = {
  id: 'a1',
  hour: 22,
  minute: 30,
  label: 'Dormir',
  days: [1, 2],
  enabled: true,
  snoozeMinutes: 10,
  sound: 'beep',
};

afterEach(() => {
  cleanup();
  use24HourClock.set(true);
});

describe('AlarmEditorModal', () => {
  it('prefills a new alarm from a suggestion', async () => {
    const onSave = vi.fn();
    const { getByRole } = render(AlarmEditorModal, {
      draft: { hour: 13, minute: 0, label: 'Almuerzo', days: [6, 0] },
      onSave,
      onClose: () => {},
    });
    await fireEvent.click(getByRole('button', { name: 'Guardar' }));
    expect(onSave).toHaveBeenCalledWith(
      expect.objectContaining({ id: undefined, hour: 13, minute: 0, label: 'Almuerzo', enabled: true })
    );
  });

  it('keeps an evening alarm in the evening on a 12-hour clock', async () => {
    use24HourClock.set(false);
    const onSave = vi.fn();
    const { getByRole, getByLabelText } = render(AlarmEditorModal, { alarm, onSave, onClose: () => {} });
    expect((getByLabelText('Hora') as HTMLInputElement).value).toBe('10');
    await fireEvent.click(getByRole('button', { name: 'Guardar' }));
    expect(onSave).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'a1', hour: 22, minute: 30 }));

    await fireEvent.click(getByRole('button', { name: 'AM' }));
    await fireEvent.click(getByRole('button', { name: 'Guardar' }));
    expect(onSave).toHaveBeenLastCalledWith(expect.objectContaining({ hour: 10 }));
  });
});
