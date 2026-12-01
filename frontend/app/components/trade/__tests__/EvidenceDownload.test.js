import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import EvidenceDownload from '../EvidenceDownload';

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

function setup() {
  const create = vi.fn(() => 'blob:evidence');
  vi.stubGlobal('URL', class extends URL { static createObjectURL = create; static revokeObjectURL = vi.fn(); });
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  const fetchMock = vi.fn(); vi.stubGlobal('fetch', fetchMock);
  const rendered = render(<EvidenceDownload pack={{ snapshot_id: 'original', status: 'MANUAL_REVIEW' }} />);
  return { fetchMock, create, click, ...rendered };
}

it('downloads server HTML from the original snapshot using GET without recalculating', async () => {
  const { fetchMock, click } = setup();
  fetchMock.mockResolvedValue({ ok: true, blob: async () => new Blob(['html']) });
  fireEvent.click(screen.getByText('下载证据包（HTML）'));
  await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  const [url, request] = fetchMock.mock.calls[0];
  expect(url).toMatch(/\/trade\/calculations\/original\/evidence\?format=html$/);
  expect(request.method).toBeUndefined();
  expect(click.mock.contexts[0].download).toBe('haven-original.html');
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it('shows missing snapshot details and leaves local JSON available', async () => {
  const { fetchMock, create } = setup();
  fetchMock.mockResolvedValue({ ok: false, status: 404, json: async () => ({ detail: '演示服务已重启' }) });
  fireEvent.click(screen.getByText('下载证据包（ZIP）'));
  expect((await screen.findByRole('alert')).textContent).toContain('演示服务已重启');
  fireEvent.click(screen.getByText('下载证据包（JSON）'));
  expect(create).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it('cancels a download and never creates a file from its late response', async () => {
  const { fetchMock, create } = setup();
  let finish; fetchMock.mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
  fireEvent.click(screen.getByText('下载证据包（ZIP）'));
  fireEvent.click(screen.getByText('取消证据下载'));
  await screen.findByRole('alert');
  await act(async () => finish({ ok: true, blob: async () => new Blob(['late']) }));
  expect(create).not.toHaveBeenCalled();
});

it('aborts pending downloads when the displayed snapshot changes', async () => {
  const { fetchMock, rerender, create } = setup();
  let finish; fetchMock.mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
  fireEvent.click(screen.getByText('下载证据包（HTML）'));
  const signal = fetchMock.mock.calls[0][1].signal;
  rerender(<EvidenceDownload pack={{ snapshot_id: 'next' }} />);
  expect(signal.aborted).toBe(true);
  await act(async () => finish({ ok: true, blob: async () => new Blob(['old']) }));
  expect(create).not.toHaveBeenCalled();
});
