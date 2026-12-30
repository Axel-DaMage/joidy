// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup, waitFor, fireEvent } from '@testing-library/svelte';
import type { SystemConfig } from '$lib/utils/settingsTypes';

const { apiMock, getGithubStatusMock, showNotificationMock, openExternalMock } = vi.hoisted(() => ({
  apiMock: {
    config: {
      update: vi.fn(),
    },
    github: {
      startDeviceAuth: vi.fn(),
      pollDeviceCode: vi.fn(),
      revoke: vi.fn(),
    },
  },
  getGithubStatusMock: vi.fn(),
  showNotificationMock: vi.fn(),
  openExternalMock: vi.fn(),
}));

vi.mock('$lib/api', () => ({ api: apiMock }));
vi.mock('$lib/stores/github', () => ({ getGithubStatus: getGithubStatusMock }));
vi.mock('$lib/stores/notifications', () => ({ showNotification: showNotificationMock }));
vi.mock('$lib/utils/openExternal', () => ({ openExternal: openExternalMock }));
vi.mock('svelte-i18n', () => ({
  t: {
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    subscribe: (fn: (v: unknown) => void) => {
      fn((k: string) => k);
      return { unsubscribe() {} };
    },
  },
}));

import SettingsGithub from './SettingsGithub.svelte';

function makeConfig(): SystemConfig {
  return {
    gemini_api_key: '',
    obsidian_vault_path: '',
    daily_notes_folder: '',
    daily_notes_date_format: 'YYYY-MM-DD',
    vault_inbox_folder: '',
    public_url: '',
    vault_objectives_folder: '',
    vault_skills_folder: '',
    github_token: '',
    github_username: '',
    github_client_id: '',
    github_client_secret: '',
    google_client_id: '',
    google_client_secret: '',
    google_redirect_uri: '',
    openai_api_key: '',
    openai_base_url: '',
    llm_model: '',
    embedding_model: '',
    telegram_bot_token: '',
    telegram_allowed_user_id: '',
    git_sync_enabled: 'false',
    git_sync_commit_interval: '900',
    git_sync_push_interval: '3600',
    git_sync_merge_strategy: 'merge',
  };
}

describe('SettingsGithub (#2189)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cleanup();
    getGithubStatusMock.mockResolvedValue({ connected: false, username: null });
    openExternalMock.mockResolvedValue(undefined);
    apiMock.config.update.mockResolvedValue(undefined);
    apiMock.github.revoke.mockResolvedValue({ status: 'revoked' });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('completes OAuth device flow using server-persisted token without posting to /config', async () => {
    getGithubStatusMock
      .mockResolvedValueOnce({ connected: false, username: null })
      .mockResolvedValueOnce({ connected: true, username: 'octocat' });

    apiMock.github.startDeviceAuth.mockResolvedValue({
      poll_token: 'poll-123',
      user_code: 'ABCD-1234',
      verification_uri: 'https://github.com/login/device',
      expires_in: 900,
      interval: 5,
    });
    apiMock.github.pollDeviceCode.mockResolvedValue({
      status: 'authorized',
      token_type: 'bearer',
      scope: 'public_repo',
    });

    const connectedEvents: Event[] = [];
    const onConnected = (e: Event) => connectedEvents.push(e);
    window.addEventListener('joidy:github-connected', onConnected);

    try {
      const { getByText } = render(SettingsGithub, {
        props: { systemConfig: makeConfig(), isConfigured: () => false },
      });

      await waitFor(() => expect(getGithubStatusMock).toHaveBeenCalledWith(true));
      await fireEvent.click(getByText('settings.github.connectOauth'));

      await waitFor(() => expect(getByText('@octocat')).toBeTruthy());

      expect(openExternalMock).toHaveBeenCalledWith('https://github.com/login/device');
      expect(apiMock.github.pollDeviceCode).toHaveBeenCalledWith('poll-123');
      expect(apiMock.config.update).not.toHaveBeenCalled();
      expect(getGithubStatusMock).toHaveBeenCalledTimes(2);
      expect(showNotificationMock).toHaveBeenCalledWith('settings.github.connected', 'success');
      expect(connectedEvents).toHaveLength(1);
    } finally {
      window.removeEventListener('joidy:github-connected', onConnected);
    }
  });

  it('surfaces error when OAuth device flow is denied', async () => {
    apiMock.github.startDeviceAuth.mockResolvedValue({
      poll_token: 'poll-456',
      user_code: 'WXYZ-9876',
      verification_uri: 'https://github.com/login/device',
      expires_in: 900,
      interval: 5,
    });
    apiMock.github.pollDeviceCode.mockResolvedValue({
      status: 'denied',
      message: 'Access denied',
    });

    const { getByText } = render(SettingsGithub, {
      props: { systemConfig: makeConfig(), isConfigured: () => false },
    });

    await waitFor(() => expect(getGithubStatusMock).toHaveBeenCalledWith(true));
    await fireEvent.click(getByText('settings.github.connectOauth'));

    await waitFor(() => expect(getByText('settings.github.accessDenied')).toBeTruthy());
    expect(apiMock.config.update).not.toHaveBeenCalled();
  });

  it('disconnects by revoking OAuth and clearing config', async () => {
    getGithubStatusMock
      .mockResolvedValueOnce({ connected: true, username: 'octocat' })
      .mockResolvedValueOnce({ connected: false, username: null });

    const { getByText } = render(SettingsGithub, {
      props: { systemConfig: makeConfig(), isConfigured: () => false },
    });

    await waitFor(() => expect(getByText('@octocat')).toBeTruthy());
    await fireEvent.click(getByText('settings.status.disconnect'));

    await waitFor(() => expect(getByText('settings.github.connectOauth')).toBeTruthy());
    expect(apiMock.github.revoke).toHaveBeenCalledOnce();
    expect(apiMock.config.update).toHaveBeenCalledWith({ github_token: '', github_username: '' });
  });
});
