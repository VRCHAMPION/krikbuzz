import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiGet, apiRequest, setUnauthorizedHandler } from './client';
import { getReady } from './health';

function respond(status: number, body: unknown) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify(body), { status })),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('apiGet', () => {
  it('returns parsed JSON for 2xx responses', async () => {
    respond(200, { status: 'ok' });
    await expect(apiGet('/api/health')).resolves.toEqual({ status: 'ok' });
  });

  it('maps the error envelope to ApiError', async () => {
    respond(409, { detail: 'Nope', code: 'NOPE' });
    await expect(apiGet('/x')).rejects.toMatchObject({
      status: 409,
      code: 'NOPE',
      message: 'Nope',
    });
  });

  it('flags network failures', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    const error = await apiGet('/x').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).isNetworkError).toBe(true);
  });
});

describe('getReady', () => {
  it('treats 503 as not ready rather than an error', async () => {
    respond(503, { ready: false });
    await expect(getReady()).resolves.toEqual({ ready: false });
  });
});

describe('apiRequest bearer handling', () => {
  afterEach(() => setUnauthorizedHandler(null));

  it('attaches the bearer token to API requests', async () => {
    respond(200, {});
    await apiRequest('/api/auth/me', { token: 'abc' });
    const init = vi.mocked(fetch).mock.calls[0]?.[1];
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer abc');
    expect(init?.credentials).toBe('omit');
  });

  it('sends no Authorization header without a token', async () => {
    respond(200, {});
    await apiRequest('/api/health');
    const init = vi.mocked(fetch).mock.calls[0]?.[1];
    expect((init?.headers as Record<string, string>).Authorization).toBeUndefined();
  });

  it.each(['https://evil.example/steal', '//evil.example/x', 'api/me', '/\\evil.example'])(
    'refuses to send a token to %s',
    async (path) => {
      respond(200, {});
      await expect(apiRequest(path, { token: 'secret' })).rejects.toThrow();
      expect(fetch).not.toHaveBeenCalled();
    },
  );

  it.each(['TOKEN_INVALID', 'TOKEN_EXPIRED', 'ACCOUNT_DISABLED'])(
    'calls the unauthorized handler when %s is returned for a sent token',
    async (code) => {
      const handler = vi.fn();
      setUnauthorizedHandler(handler);
      respond(401, { detail: 'x', code });
      await expect(apiRequest('/api/auth/me', { token: 't' })).rejects.toBeInstanceOf(ApiError);
      expect(handler).toHaveBeenCalledOnce();
    },
  );

  it('does not treat failed credentials or token-less 401s as a dead session', async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    respond(401, { detail: 'x', code: 'INVALID_CREDENTIALS' });
    await expect(apiRequest('/api/auth/login', { method: 'POST', body: {} })).rejects.toThrow();
    respond(401, { detail: 'x', code: 'TOKEN_INVALID' });
    await expect(apiRequest('/api/x')).rejects.toThrow();
    expect(handler).not.toHaveBeenCalled();
  });
});
