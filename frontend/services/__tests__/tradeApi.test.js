import { afterEach, expect, it, vi } from 'vitest';
import { calculateTrade, workspaceRequest, simulateTradeScenarios, importTradeProducts, downloadSnapshot } from '../tradeApi';

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

it('does not re-emit a session change for an unauthenticated configuration load', async () => {
  const event = vi.spyOn(window, 'dispatchEvent');
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 401, json: async () => ({ detail: 'Sign in' }) }));
  await expect(workspaceRequest('/provider-config')).rejects.toMatchObject({ status: 401 });
  expect(event).not.toHaveBeenCalled();
  event.mockRestore();
});

it('does not send an already cancelled request', async () => {
  const fetchMock = vi.fn(); vi.stubGlobal('fetch', fetchMock);
  const controller = new AbortController(); controller.abort();
  await expect(calculateTrade({}, { signal: controller.signal })).rejects.toMatchObject({ code: 'CANCELLED' });
  expect(fetchMock).not.toHaveBeenCalled();
});

it('stops waiting even if the transport ignores cancellation', async () => {
  vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})));
  const controller = new AbortController();
  const pending = simulateTradeScenarios({}, { signal: controller.signal });
  controller.abort();
  await expect(pending).rejects.toMatchObject({ code: 'CANCELLED' });
});

it('limits response body reading to 30 seconds without retrying writes', async () => {
  vi.useFakeTimers();
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: () => new Promise(() => {}) });
  vi.stubGlobal('fetch', fetchMock);
  const pending = workspaceRequest('/products', { method: 'POST', body: {} });
  const check = expect(pending).rejects.toMatchObject({ code: 'TIMEOUT' });
  await vi.advanceTimersByTimeAsync(30000);
  await check;
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it('passes cancellation to CSV imports', async () => {
  vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})));
  const controller = new AbortController();
  const pending = importTradeProducts(new File(['a'], 'a.csv'), { signal: controller.signal });
  controller.abort();
  await expect(pending).rejects.toMatchObject({ code: 'CANCELLED' });
});

it('preserves validation details and HTTP status', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 422, json: async () => ({ detail: [{ msg: 'invalid' }] }) }));
  await expect(calculateTrade({})).rejects.toMatchObject({ status: 422, issues: [{ msg: 'invalid' }] });
});

it('handles snapshot downloads without AbortSignal.any and rejects cancelled bodies', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, blob: () => new Promise(() => {}) }));
  const controller = new AbortController();
  const pending = downloadSnapshot('frozen', 'zip', controller.signal);
  controller.abort();
  await expect(pending).rejects.toMatchObject({ code: 'CANCELLED' });
});

it.each([
  ['/trade-ai/runs', { mode: 'model' }],
  ['/provider-config/test', { channel: 'ai' }],
])('waits up to 50 seconds for provider operation %s', async (path, body) => {
  vi.useFakeTimers();
  const fetchMock = vi.fn(() => new Promise(() => {}));
  vi.stubGlobal('fetch', fetchMock);
  const pending = workspaceRequest(path, { method: 'POST', body });
  const settled = vi.fn();
  const check = expect(pending).rejects.toMatchObject({ code: 'TIMEOUT', message: expect.stringContaining('50 秒') }).then(settled);
  await vi.advanceTimersByTimeAsync(49999);
  expect(settled).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(1);
  await check;
  expect(fetchMock).toHaveBeenCalledTimes(1);
});
