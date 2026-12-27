import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent } from '@testing-library/svelte';
import { onHeaderTabKeydown } from './headerTabs';

describe('header tabs keyboard navigation', () => {
  const onClick = vi.fn();
  let tabs: HTMLButtonElement[];

  beforeEach(() => {
    onClick.mockClear();
    const list = document.createElement('div');
    list.addEventListener('keydown', onHeaderTabKeydown);
    tabs = ['one', 'two', 'three'].map((id) => {
      const tab = document.createElement('button');
      tab.setAttribute('role', 'tab');
      tab.addEventListener('click', () => onClick(id));
      list.append(tab);
      return tab;
    });
    document.body.replaceChildren(list);
  });

  it.each([
    ['ArrowRight', 0, 1],
    ['ArrowRight', 2, 0],
    ['ArrowLeft', 0, 2],
    ['Home', 2, 0],
    ['End', 0, 2],
  ])('%s from tab %i selects and focuses tab %i', async (key, from, to) => {
    tabs[from].focus();
    await fireEvent.keyDown(tabs[from], { key });
    expect(document.activeElement).toBe(tabs[to]);
    expect(onClick).toHaveBeenCalledExactlyOnceWith(['one', 'two', 'three'][to]);
  });

  it('leaves other keys alone', async () => {
    tabs[0].focus();
    await fireEvent.keyDown(tabs[0], { key: 'a' });
    expect(onClick).not.toHaveBeenCalled();
  });
});
