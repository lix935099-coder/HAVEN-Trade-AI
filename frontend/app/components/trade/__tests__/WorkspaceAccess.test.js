import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import WorkspaceAccess from '../WorkspaceAccess';
import { workspaceRequest } from '../../../../services/tradeApi';

vi.mock('../../../../services/tradeApi', () => ({ workspaceRequest: vi.fn() }));
afterEach(cleanup);
let user;
beforeEach(() => {
  user = null;
  workspaceRequest.mockReset();
  workspaceRequest.mockImplementation(async (path) => {
    if (path === '/auth/status') return { enabled: true, user };
    if (path === '/auth/users') return { users: [{ id: 'r', username: 'reviewer', role: 'reviewer', active: true }] };
    if (path.startsWith('/auth/security-events')) return { events: [] };
    return { ok: true };
  });
});

it('does not mount private workspace before sign in', async () => {
  render(<WorkspaceAccess><p>private saved products</p></WorkspaceAccess>);
  await screen.findByText('登录商品工作区');
  expect(screen.queryByText('private saved products')).toBeNull();
  fireEvent.change(screen.getByLabelText('工作区账号'), { target: { value: 'operator' } });
  fireEvent.change(screen.getByLabelText('工作区密码'), { target: { value: 'password-for-test' } });
  user = { id: 'a', username: 'operator', role: 'admin' };
  fireEvent.click(screen.getByText('登录商品工作区'));
  await screen.findByText('private saved products');
  expect(workspaceRequest).toHaveBeenCalledWith('/auth/login', expect.objectContaining({ body: { username: 'operator', password: 'password-for-test' } }));
});

it('viewer can change own password but cannot manage other accounts', async () => {
  user = { id: 'v', username: 'viewer', role: 'viewer' };
  render(<WorkspaceAccess><p>private saved products</p></WorkspaceAccess>);
  await screen.findByText('private saved products');
  expect(screen.queryByText('账号管理')).toBeNull();
  fireEvent.change(screen.getByLabelText('当前密码'), { target: { value: 'old-password-123' } });
  fireEvent.change(screen.getByLabelText('新密码'), { target: { value: 'new-password-123' } });
  fireEvent.click(screen.getByText('修改密码并重新登录'));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/auth/password', expect.objectContaining({ body: { current_password: 'old-password-123', new_password: 'new-password-123' } })));
});

it('administrator can disable an account using its id', async () => {
  user = { id: 'a', username: 'admin', role: 'admin' };
  render(<WorkspaceAccess><p>private saved products</p></WorkspaceAccess>);
  await screen.findByText('账号管理');
  fireEvent.click(await screen.findByText('停用 reviewer'));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/auth/users/r', expect.objectContaining({ method: 'PATCH', body: { active: false } })));
});

it('session invalidation removes private views', async () => {
  user = { id: 'v', username: 'viewer', role: 'viewer' };
  render(<WorkspaceAccess><p>private saved products</p></WorkspaceAccess>);
  await screen.findByText('private saved products');
  user = null;
  window.dispatchEvent(new Event('haven-session-changed'));
  await screen.findByText('登录商品工作区');
  expect(screen.queryByText('private saved products')).toBeNull();
});
