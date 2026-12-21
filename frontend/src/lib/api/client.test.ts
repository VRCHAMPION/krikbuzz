import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiGet } from './client';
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
