// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, cleanup, waitFor, fireEvent } from '@testing-library/svelte';
import { readable } from 'svelte/store';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    vaultImport: {
      notion: vi.fn(),
      notionUpload: vi.fn(),
    },
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));
vi.mock('svelte-i18n', () => ({
  t: readable((key: string) => key),
  _: readable((key: string) => key),
}));

import SettingsNotionImport from './SettingsNotionImport.svelte';

const REPORT = {
  created: ['Notion/A.md'],
  updated: [],
  skipped: ['Notion/B.md'],
  failed: [],
  warnings: ['skipped x: link target not found'],
  target_folder: 'Notion',
  dry_run: false,
};

describe('SettingsNotionImport (#2527)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    apiMock.vaultImport.notion.mockResolvedValue(REPORT);
    apiMock.vaultImport.notionUpload.mockResolvedValue(REPORT);
  });

  it('keeps target folder + staged path inside a collapsed Advanced disclosure', () => {
    const { container } = render(SettingsNotionImport, { props: { folders: [] } });
    const details = container.querySelector('details.advanced');
    expect(details).toBeTruthy();
    expect(details?.hasAttribute('open')).toBe(false);
    // The staged-path input and the folder picker live inside the disclosure.
    expect(details?.querySelector('input[aria-labelledby="ni-path-label"]')).toBeTruthy();
    expect(details?.querySelector('select[aria-labelledby="ni-target-label"]')).toBeTruthy();
  });

  it('imports a staged export path via POST /vault/import/notion', async () => {
    const { getByText, getByPlaceholderText } = render(SettingsNotionImport, {
      props: { folders: ['Notion'] },
    });

    await fireEvent.input(getByPlaceholderText('settings.vault.import.pathPlaceholder'), {
      target: { value: 'staging/notion-export' },
    });
    await fireEvent.click(getByText('settings.vault.import.run'));

    await waitFor(() =>
      expect(apiMock.vaultImport.notion).toHaveBeenCalledWith({
        export_path: 'staging/notion-export',
        target_folder: null,
        dry_run: false,
      })
    );
    await waitFor(() => expect(getByText('settings.vault.import.report')).toBeTruthy());
    // Warnings from the report are listed.
    expect(getByText('skipped x: link target not found')).toBeTruthy();
  });

  it('does not call the API with an empty path', async () => {
    const { getByText } = render(SettingsNotionImport, { props: { folders: [] } });
    const btn = getByText('settings.vault.import.run');
    expect(btn.hasAttribute('disabled')).toBe(true);
    await fireEvent.click(btn);
    expect(apiMock.vaultImport.notion).not.toHaveBeenCalled();
  });

  it('uploads a zip through the upload endpoint', async () => {
    const { getByText, container } = render(SettingsNotionImport, { props: { folders: [] } });
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    const zip = new File([new Uint8Array([0x50, 0x4b, 0x03, 0x04])], 'export.zip', {
      type: 'application/zip',
    });
    await fireEvent.change(fileInput, { target: { files: [zip] } });

    await waitFor(() => expect(apiMock.vaultImport.notionUpload).toHaveBeenCalledOnce());
    const [fileArg, opts] = apiMock.vaultImport.notionUpload.mock.calls[0];
    expect(fileArg).toBe(zip);
    expect(opts).toEqual({ targetFolder: undefined, dryRun: false });
    await waitFor(() => expect(getByText('settings.vault.import.report')).toBeTruthy());
  });

  it('surfaces API errors', async () => {
    apiMock.vaultImport.notion.mockRejectedValue(new Error('export_path must exist'));
    const { getByText, getByPlaceholderText } = render(SettingsNotionImport, {
      props: { folders: [] },
    });
    await fireEvent.input(getByPlaceholderText('settings.vault.import.pathPlaceholder'), {
      target: { value: 'missing' },
    });
    await fireEvent.click(getByText('settings.vault.import.run'));
    await waitFor(() => expect(getByText('export_path must exist')).toBeTruthy());
  });
});
