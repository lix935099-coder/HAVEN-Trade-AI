import { afterEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import ProviderSettings from '../ProviderSettings';
import { workspaceRequest } from '../../../../services/tradeApi';

vi.mock('../../../../services/tradeApi', () => ({ workspaceRequest: vi.fn() }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });
const saved = { editable: true, personal: true, ai: { provider: 'deepseek', base_url: 'https://api.deepseek.com', model: 'deepseek-chat', key_configured: true }, search: { provider: 'firecrawl', base_url: 'https://api.firecrawl.dev/v2', key_configured: true } };

it('saves personal credentials then clears secret fields without browser storage', async () => {
  workspaceRequest.mockResolvedValue(saved);
  const storage = vi.spyOn(Storage.prototype, 'setItem');
  render(<ProviderSettings />);
  await screen.findByDisplayValue('deepseek-chat');
  expect(screen.getByLabelText('AI API Key').value).toBe('');
  fireEvent.change(screen.getByLabelText('AI API Key'), { target: { value: 'test-user-key' } });
  fireEvent.click(screen.getByRole('button', { name: '保存个人配置' }));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/provider-config', expect.objectContaining({ method: 'PUT', body: expect.objectContaining({ ai: expect.objectContaining({ api_key: 'test-user-key' }) }) })));
  await waitFor(() => expect(screen.getByLabelText('AI API Key').value).toBe(''));
  expect(storage).not.toHaveBeenCalled();
  storage.mockRestore();
});

it('tests draft without saving and restores deployment defaults', async () => {
  workspaceRequest.mockImplementation((path, options) => Promise.resolve(options?.method === 'DELETE' ? { ...saved, personal: false, ai: { provider: 'deployment' }, search: { provider: 'deployment' } } : path.endsWith('/test') ? { ok: true } : saved));
  render(<ProviderSettings />);
  await screen.findByDisplayValue('deepseek-chat');
  fireEvent.click(screen.getByRole('button', { name: '测试 AI 连接' }));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/provider-config/test', expect.objectContaining({ body: expect.objectContaining({ channel: 'ai' }) })));
  expect(workspaceRequest.mock.calls.some(([, options]) => options?.method === 'PUT')).toBe(false);
  await screen.findByText('连接测试通过。');
  fireEvent.click(screen.getByRole('button', { name: '恢复部署默认配置' }));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/provider-config', { method: 'DELETE' }));
});

it('explains sign-in requirement when configuration cannot be loaded', async () => {
  workspaceRequest.mockImplementation(async () => {
    window.dispatchEvent(new Event('haven-session-changed'));
    throw Object.assign(new Error('Sign in'), { status: 401 });
  });
  render(<ProviderSettings />);
  await screen.findByText(/请先在商品工作台登录/);
  expect(screen.queryByRole('button', { name: '保存个人配置' })).toBeNull();
  expect(workspaceRequest).toHaveBeenCalledTimes(1);
});

it('clears pending credentials and ignores the previous account save after session changes', async () => {
  let finishSave;
  let reads = 0;
  workspaceRequest.mockImplementation((path, options) => {
    if (options?.method === 'PUT') return new Promise(resolve => { finishSave = resolve; });
    reads++;
    return Promise.resolve(reads === 1 ? saved : { ...saved, ai: { ...saved.ai, model: 'second-user-model' } });
  });
  render(<ProviderSettings />);
  await screen.findByDisplayValue('deepseek-chat');
  fireEvent.change(screen.getByLabelText('AI API Key'), { target: { value: 'first-user-secret' } });
  fireEvent.click(screen.getByRole('button', { name: '保存个人配置' }));
  act(() => window.dispatchEvent(new Event('haven-session-changed')));
  await screen.findByDisplayValue('second-user-model');
  expect(screen.getByLabelText('AI API Key').value).toBe('');
  expect(screen.getByRole('button', { name: '保存个人配置' }).disabled).toBe(false);
  await act(async () => finishSave(saved));
  expect(screen.getByDisplayValue('second-user-model')).toBeTruthy();
});
