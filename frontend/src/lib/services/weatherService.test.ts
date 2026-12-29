import { describe, it, expect, beforeEach, vi } from 'vitest';

// jsdom supplies localStorage/navigator; $app/env is mocked so `browser` is true.
vi.mock('$app/env', () => ({ browser: true, dev: false }));
vi.mock('svelte-i18n', () => ({
  t: {
    subscribe(run: (_v: unknown) => void) {
      run((key: string) => key);
      return () => {};
    },
  },
}));
vi.mock('$lib/utils/logger', () => ({
  logger: { warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn(), error: vi.fn() },
}));

import { fetchWeather } from './weatherService';

const fetchMock = vi.fn();

describe('fetchWeather (#2296)', () => {
  beforeEach(() => {
    localStorage.clear();
    fetchMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
    Object.defineProperty(globalThis.navigator, 'geolocation', {
      value: {
        getCurrentPosition: (resolve: (_pos: unknown) => void) =>
          resolve({ coords: { latitude: 40.4, longitude: -3.7 } }),
      },
      configurable: true,
    });
  });

  it('requests weather_code so WeatherData.code is populated', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      json: async () => ({
        timezone: 'Europe/Madrid',
        current: { temperature_2m: 21.4, is_day: 1, weather_code: 3 },
      }),
    });

    const weather = await fetchWeather();

    const url = String(fetchMock.mock.calls[0][0]);
    expect(url).toContain('weather_code');
    expect(weather?.code).toBe(3);
    expect(weather?.temp).toBe(21);
    expect(weather?.isDay).toBe(true);
  });
});
