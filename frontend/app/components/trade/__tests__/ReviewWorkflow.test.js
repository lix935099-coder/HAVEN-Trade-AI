import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import ReviewWorkflow from '../ReviewWorkflow';
import { workspaceRequest } from '../../../../services/tradeApi';

vi.mock('../../../../services/tradeApi', () => ({ workspaceRequest: vi.fn() }));
afterEach(cleanup);
const snapshot = { snapshot_id: 's', result: { review_reasons: ['MISSING_HS_CODE'] }, inputs: { product: {} } };
const task = { id: 't', snapshot_id: 's', product_id: 'p', product_version_id: 12,
  assignee_id: 'r', question: '核查HS', status: 'ASSIGNED', revision: 2, events: [] };
let user;
beforeEach(() => {
  user = { id: 'r', username: 'reviewer', display_name: '审核员甲', role: 'reviewer' };
  workspaceRequest.mockReset();
  workspaceRequest.mockImplementation(async (path) => {
    if (path === '/auth/status') return { enabled: true, bootstrap_required: false, user };
    if (path.startsWith('/review-tasks?')) return { tasks: [task] };
    if (path === '/auth/users') return { users: [] };
    return task;
  });
});

it('viewer sees task details but no writing or assignment controls', async () => {
  user = { ...user, role: 'viewer' };
  render(<ReviewWorkflow snapshot={snapshot} onModeChange={() => {}} />);
  fireEvent.click(await screen.findByText('核查HS · 已分派'));
  await screen.findByText('任务 t · 已分派 · 修订 2');
  expect(screen.queryByText('确认分派')).toBeNull();
  expect(screen.queryByText('处理说明或结论')).toBeNull();
  expect(screen.queryByText('为当前快照建立复核任务')).toBeNull();
});

it('assigned reviewer sends exact revision when starting review', async () => {
  render(<ReviewWorkflow snapshot={snapshot} onModeChange={() => {}} />);
  fireEvent.click(await screen.findByText('核查HS · 已分派'));
  fireEvent.change(await screen.findByLabelText('处理说明或结论'), { target: { value: '开始核查来源' } });
  fireEvent.click(screen.getByText('审核中'));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/review-tasks/t/events', expect.objectContaining({
    method: 'POST', body: { expected_revision: 2, status: 'IN_REVIEW', note: '开始核查来源', materials: [] },
  })));
});

it('administrator can create accounts and open a task for the frozen snapshot', async () => {
  user = { ...user, id: 'a', role: 'admin' };
  render(<ReviewWorkflow snapshot={snapshot} onModeChange={() => {}} />);
  await screen.findByText('创建账号', { selector: 'h4' });
  fireEvent.click(screen.getByText('为当前快照建立复核任务'));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/review-tasks', expect.objectContaining({
    method: 'POST', body: { snapshot_id: 's', question: '核查本快照的问题与适用条件。MISSING_HS_CODE' },
  })));
});

it('sign in submits credentials and relies on the server session', async () => {
  user = null;
  render(<ReviewWorkflow snapshot={snapshot} onModeChange={() => {}} />);
  await waitFor(() => expect(screen.getByText('登录复核工作台').disabled).toBe(false));
  fireEvent.change(screen.getByLabelText('账号'), { target: { value: 'operator' } });
  fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'a-long-password' } });
  fireEvent.click(screen.getByText('登录复核工作台'));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/auth/login', expect.objectContaining({
    method: 'POST', body: { username: 'operator', password: 'a-long-password' },
  })));
});
