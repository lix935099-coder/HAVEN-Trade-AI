'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { WorkbenchPending } from './WorkbenchFeedback';
import { workspaceRequest } from '../../../services/tradeApi';

const ROLES = { admin: '管理员', reviewer: '审核员', viewer: '查看者' };
const EVENTS = { PASSWORD_CHANGED: '本人改密', PASSWORD_RESET: '管理员重置密码', ACCOUNT_DISABLED: '停用账号', ACCOUNT_ENABLED: '启用账号' };

export default function WorkspaceAccess({ children }) {
  const [status, setStatus] = useState(null);
  const [users, setUsers] = useState([]);
  const [events, setEvents] = useState([]);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const mounted = useRef(false);
  const generation = useRef(0);
  const active = useRef(null);

  const refresh = useCallback(async () => {
    const current = ++generation.current;
    const next = await workspaceRequest('/auth/status');
    if (!mounted.current || current !== generation.current) return;
    setStatus(next);
    if (next.user?.role === 'admin') {
      const [accounts, audit] = await Promise.all([workspaceRequest('/auth/users'), workspaceRequest('/auth/security-events?limit=50')]);
      if (!mounted.current || current !== generation.current) return;
      setUsers(accounts.users); setEvents(audit.events);
    } else { setUsers([]); setEvents([]); }
  }, []);

  useEffect(() => {
    mounted.current = true;
    const reload = () => refresh().catch((error) => { if (mounted.current) setMessage(error.message); });
    const sessionChanged = () => {
      // Clear stale business views immediately, including a 401 after expiry.
      generation.current += 1; setStatus(null); setUsers([]); setEvents([]);
      reload();
    };
    reload();
    window.addEventListener('haven-session-changed', sessionChanged);
    window.addEventListener('focus', reload);
    return () => {
      mounted.current = false; generation.current += 1; active.current?.abort();
      window.removeEventListener('haven-session-changed', sessionChanged);
      window.removeEventListener('focus', reload);
    };
  }, [refresh]);

  async function run(action, success) {
    if (active.current) return;
    const controller = new AbortController(); active.current = controller;
    setBusy(true); setMessage('');
    try {
      await action(controller.signal);
      if (!mounted.current || controller.signal.aborted) return;
      await refresh();
      if (mounted.current) setMessage(success || '操作已保存。');
    } catch (error) { if (mounted.current) setMessage(error.message); }
    finally { active.current = null; if (mounted.current) setBusy(false); }
  }

  const user = status?.user;
  const admin = user?.role === 'admin';
  const content = typeof children === 'function' ? children(user) : children;
  return <section className="trade-stack" aria-label="商品工作区账号">
    <h2 className="section-title">商品工作区</h2>

    {message && <p role="status" className="trade-notice">{message}</p>}
    {!status && !message && <WorkbenchPending label="正在检查登录状态" />}
    {status?.enabled && !user && <form className="trade-stack" onSubmit={(event) => {
      event.preventDefault(); const form = event.currentTarget; const data = new FormData(form);
      run(async (signal) => { await workspaceRequest('/auth/login', { method: 'POST', signal, body: { username: data.get('username'), password: data.get('password') } }); form.reset(); }, '已登录商品工作区。');
    }}>
      <label className="trade-field">工作区账号<input name="username" autoComplete="username" required disabled={busy} /></label>
      <label className="trade-field">工作区密码<input name="password" type="password" autoComplete="current-password" required disabled={busy} /></label>
      <button className="trade-primary" disabled={busy || status.bootstrap_required}>登录商品工作区</button>
      {status.bootstrap_required && <p>请先完成本机管理员初始化。</p>}
    </form>}
    {user && <>
      <p>已登录 {user.display_name || user.username} · {ROLES[user.role]}</p>
      <div className="flex gap-2">
        <button className="trade-secondary" disabled={busy} onClick={() => run((signal) => workspaceRequest('/auth/logout', { method: 'POST', signal }), '已退出账号。')}>退出工作区账号</button>
        <button className="trade-secondary" disabled={busy} onClick={() => run(() => Promise.resolve())}>刷新账号状态</button>
      </div>
      <details><summary>修改本人密码</summary><form className="trade-stack" onSubmit={(event) => {
        event.preventDefault(); const form = event.currentTarget; const data = new FormData(form);
        run(async (signal) => { await workspaceRequest('/auth/password', { method: 'POST', signal, body: Object.fromEntries(data) }); form.reset(); }, '密码已修改，所有登录已退出，请使用新密码登录。');
      }}>
        <label className="trade-field">当前密码<input name="current_password" type="password" autoComplete="current-password" required disabled={busy} /></label>
        <label className="trade-field">新密码<input name="new_password" type="password" autoComplete="new-password" minLength={12} maxLength={512} required disabled={busy} /></label>
        <button className="trade-secondary" disabled={busy}>修改密码并重新登录</button>
      </form></details>
    </>}
    {admin && <details><summary>账号管理</summary>
      <p className="trade-caption">停用与重置密码将撤销该账号的全部登录。不能停用最后一个活跃管理员。</p>
      <form className="trade-stack" onSubmit={(event) => {
        event.preventDefault(); const form = event.currentTarget; const data = new FormData(form);
        run(async (signal) => { await workspaceRequest('/auth/users', { method: 'POST', signal, body: Object.fromEntries(data) }); form.reset(); }, '账号已创建。');
      }}>
        <label className="trade-field">创建账号名<input name="username" required disabled={busy} /></label>
        <label className="trade-field">创建账号姓名<input name="display_name" required disabled={busy} /></label>
        <label className="trade-field">创建账号初始密码<input name="password" type="password" autoComplete="new-password" minLength={12} required disabled={busy} /></label>
        <label className="trade-field">创建账号角色<select name="role" disabled={busy}><option value="reviewer">审核员</option><option value="viewer">查看者</option><option value="admin">管理员</option></select></label>
        <button className="trade-secondary" disabled={busy}>创建工作区账号</button>
      </form>
      <ul>{users.map((entry) => <li key={entry.id} className="trade-stack my-3">
        <p>{entry.username} · {ROLES[entry.role]} · {entry.active ? '启用' : '停用'}</p>
        <button className="trade-secondary" disabled={busy} onClick={() => run((signal) => workspaceRequest(`/auth/users/${entry.id}`, { method: 'PATCH', signal, body: { active: !entry.active } }))}>{entry.active ? '停用' : '启用'} {entry.username}</button>
        {entry.id !== user.id && <form onSubmit={(event) => {
          event.preventDefault(); const form = event.currentTarget; const data = new FormData(form);
          run(async (signal) => { await workspaceRequest(`/auth/users/${entry.id}/reset-password`, { method: 'POST', signal, body: { new_password: data.get('new_password') } }); form.reset(); }, '密码已重置，该账号原登录均已失效。');
        }}>
          <label className="trade-field">{entry.username} 的重置密码<input name="new_password" type="password" autoComplete="new-password" minLength={12} required disabled={busy} /></label>
          <button className="trade-secondary" disabled={busy}>重置 {entry.username} 密码</button>
        </form>}
      </li>)}</ul>
      <h3 className="font-semibold">最近 50 条账号安全记录</h3>
      <ol>{events.map((entry) => <li key={entry.id}>{entry.created_at} · {EVENTS[entry.event_type]} · 目标 {entry.target_id}</li>)}</ol>
    </details>}
    {(user || status?.enabled === false) && <div className="trade-stack" key={user?.id || 'legacy'}>{content}</div>}
  </section>;
}
