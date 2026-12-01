'use client';

import { useEffect, useRef, useState } from 'react';
import { workspaceRequest } from '../../../services/tradeApi';

const LABELS = { OPEN: '待分派', ASSIGNED: '已分派', IN_REVIEW: '审核中', NEEDS_MORE_INFO: '待补材料', RESOLVED: '已记录结论', REOPENED: '已重新打开', SUPERSEDED: '已失效' };
const ROLES = { admin: '管理员', reviewer: '审核员', viewer: '查看者' };
const NEXT = { ASSIGNED: ['IN_REVIEW'], IN_REVIEW: ['NEEDS_MORE_INFO', 'RESOLVED'], NEEDS_MORE_INFO: ['IN_REVIEW'], REOPENED: ['IN_REVIEW'] };

export default function ReviewWorkflow({ snapshot, onModeChange }) {
  const [status, setStatus] = useState(null);
  const [tasks, setTasks] = useState([]);
  const [users, setUsers] = useState([]);
  const [task, setTask] = useState(null);
  const [note, setNote] = useState('');
  const [materials, setMaterials] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [page, setPage] = useState(0);
  const active = useRef(null);
  const mounted = useRef(true);
  const identityId = status?.user?.id;

  async function reload(signal) {
    const next = await workspaceRequest('/auth/status', { signal });
    if (signal?.aborted || !mounted.current) return;
    setStatus(next);
    onModeChange(next.enabled);
    if (next.user) {
      const queue = await workspaceRequest(`/review-tasks?limit=100&offset=${page * 100}`, { signal });
      if (!signal?.aborted && mounted.current) setTasks(queue.tasks);
      if (next.user.role === 'admin') {
        const accounts = await workspaceRequest('/auth/users', { signal });
        if (!signal?.aborted && mounted.current) setUsers(accounts.users);
      }
    } else { setTasks([]); setUsers([]); setTask(null); }
  }

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    reload(controller.signal).catch((error) => { if (!controller.signal.aborted) setMessage(error.message); });
    return () => { mounted.current = false; controller.abort(); active.current?.abort(); };
    // Identity is refreshed explicitly after login/logout and every action.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!identityId) return;
    const controller = new AbortController();
    workspaceRequest(`/review-tasks?limit=100&offset=${page * 100}`, { signal: controller.signal })
      .then((queue) => { if (!controller.signal.aborted) setTasks(queue.tasks); })
      .catch((error) => { if (!controller.signal.aborted) setMessage(error.message); });
    return () => controller.abort();
  }, [page, identityId]);

  async function run(action) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true); setMessage('');
    try { await action(controller.signal); if (!controller.signal.aborted) await reload(controller.signal); }
    catch (error) {
      if (mounted.current) {
        setMessage(error.message);
        if (error.status === 401) { setStatus((value) => ({ ...value, user: null })); setTasks([]); setTask(null); }
      }
    }
    finally { active.current = null; if (mounted.current) setBusy(false); }
  }

  if (status?.enabled === false) return null;
  const user = status?.user;
  const admin = user?.role === 'admin';
  const mayAct = admin || (user?.role === 'reviewer' && task?.assignee_id === user.id);
  let transitions = mayAct ? (NEXT[task?.status] || []) : [];
  if (admin && task?.status === 'RESOLVED') transitions = ['REOPENED'];
  if (admin && task && !['RESOLVED', 'SUPERSEDED'].includes(task.status)) transitions = [...transitions, 'SUPERSEDED'];

  async function addEvent(next, signal) {
    const refs = materials.split('\n').map((value) => value.trim()).filter(Boolean)
      .map((url) => ({ kind: 'url', url }));
    const updated = await workspaceRequest(`/review-tasks/${task.id}/events`, { method: 'POST', signal,
      body: { expected_revision: task.revision, status: next, note, materials: refs } });
    setTask(updated); setNote(''); setMaterials('');
  }

  return <section className="trade-stack" aria-label="认证人工复核">
    <h3 className="font-semibold">人工复核任务</h3>
    <p className="trade-caption">结论限定于任务中的商品版本和政策证据。账号角色表示系统内操作权限；实际关务或税务资质需另行核实。</p>
    {message && <p className="trade-notice" role="status">{message}</p>}
    {status?.bootstrap_required && <p className="trade-notice">需要先初始化管理员。请运行项目的管理员初始化命令，首次登录信息仅保存在本机 .local-data/review-admin.json。</p>}
    {!user ? <form onSubmit={(event) => {
      event.preventDefault(); const form = event.currentTarget; const data = new FormData(form);
      run(async (signal) => { await workspaceRequest('/auth/login', { method: 'POST', signal, body: { username: data.get('username'), password: data.get('password') } }); form.reset(); });
    }} className="trade-stack">
      <label className="trade-field">账号<input name="username" autoComplete="username" required disabled={busy} /></label>
      <label className="trade-field">密码<input name="password" type="password" autoComplete="current-password" required disabled={busy} /></label>
      <button className="trade-primary" disabled={busy || !status || status.bootstrap_required}>登录复核工作台</button>
    </form> : <>
      <p>当前账号 {user.display_name || user.username} · {ROLES[user.role]}</p>
      <div className="flex gap-2">
        <button className="trade-secondary" type="button" disabled={busy} onClick={() => run((signal) => workspaceRequest('/auth/logout', { method: 'POST', signal }))}>退出账号</button>
        <button className="trade-secondary" type="button" disabled={busy} onClick={() => run(() => Promise.resolve())}>刷新任务队列</button>
      </div>
      {admin && <form className="trade-stack" onSubmit={(event) => {
        event.preventDefault(); const form = event.currentTarget; const data = new FormData(form);
        run(async (signal) => { await workspaceRequest('/auth/users', { method: 'POST', signal, body: Object.fromEntries(data) }); form.reset(); setMessage('账号已创建。'); });
      }}>
        <h4 className="font-semibold">创建账号</h4>
        <label className="trade-field">新账号<input name="username" required disabled={busy} /></label>
        <label className="trade-field">显示姓名<input name="display_name" required disabled={busy} /></label>
        <label className="trade-field">初始密码<input name="password" type="password" minLength={12} autoComplete="new-password" required disabled={busy} /></label>
        <label className="trade-field">角色<select name="role" disabled={busy}><option value="reviewer">审核员</option><option value="viewer">查看者</option></select></label>
        <button className="trade-secondary" disabled={busy}>创建账号</button>
      </form>}
      {admin && <button type="button" className="trade-primary" disabled={busy} onClick={() => run(async (signal) => {
        const created = await workspaceRequest('/review-tasks', { method: 'POST', signal,
          body: { snapshot_id: snapshot.snapshot_id, question: `核查本快照的问题与适用条件。${(snapshot.result.review_reasons || []).join('、')}` } });
        setTask(created);
      })}>为当前快照建立复核任务</button>}
      <ul>{tasks.map((entry) => <li key={entry.id} className="my-2"><button className="trade-secondary" type="button" disabled={busy} onClick={() => run(async (signal) => {
        setTask(await workspaceRequest(`/review-tasks/${entry.id}`, { signal })); setNote(''); setMaterials('');
      })}>{entry.question} · {LABELS[entry.status] || entry.status}</button></li>)}</ul>
      {!tasks.length && <p>当前没有可访问的任务。</p>}
      <div className="flex gap-2"><button type="button" className="trade-secondary" disabled={busy || page === 0} onClick={() => setPage((value) => value - 1)}>上一页任务</button>
        <span>第 {page + 1} 页</span><button type="button" className="trade-secondary" disabled={busy || tasks.length < 100} onClick={() => setPage((value) => value + 1)}>下一页任务</button></div>
      {task && <div className="trade-stack">
        <h4 className="font-semibold">{task.question}</h4>
        <p>任务 {task.id} · {LABELS[task.status]} · 修订 {task.revision}</p>
        <p className="trade-caption">商品版本 {task.product_version_id} · 原快照 {task.snapshot_id}</p>
        {task.version_is_current === false && <p className="trade-notice">商品已有新版本，本任务结论仅适用原版本；新版本需重新核查。</p>}
        <p>待核查问题 {(task.problem_codes || []).join('、') || '人工补充核查'}</p>
        {admin && !['RESOLVED', 'SUPERSEDED'].includes(task.status) && <form onSubmit={(event) => {
          event.preventDefault(); const data = new FormData(event.currentTarget);
          run(async (signal) => setTask(await workspaceRequest(`/review-tasks/${task.id}/assign`, { method: 'POST', signal,
            body: { assignee_id: data.get('assignee_id'), expected_revision: task.revision, note: '管理员分派复核任务。' } })));
        }} className="trade-stack">
          <label className="trade-field">分派审核员<select name="assignee_id" required disabled={busy}><option value="">请选择</option>{users.filter((entry) => entry.active && entry.role === 'reviewer').map((entry) => <option key={entry.id} value={entry.id}>{entry.display_name || entry.username}</option>)}</select></label>
          <button className="trade-secondary" disabled={busy}>确认分派</button>
        </form>}
        {transitions.length > 0 && <>
          <label className="trade-field">处理说明或结论<textarea value={note} maxLength={4000} disabled={busy} onChange={(event) => setNote(event.target.value)} /></label>
          <label className="trade-field">来源引用，每行一个网址<textarea value={materials} maxLength={10000} disabled={busy} onChange={(event) => setMaterials(event.target.value)} /></label>
          <p className="trade-caption">引用保留为材料元数据，系统不会自动访问或认定其已核验。</p>
          <div className="flex gap-2">{transitions.map((next) => <button key={next} type="button" className="trade-secondary" disabled={busy || !note.trim()} onClick={() => run((signal) => addEvent(next, signal))}>{LABELS[next]}</button>)}</div>
        </>}
        <h4 className="font-semibold">操作与材料记录</h4>
        <ol>{(task.events || []).map((entry) => <li key={entry.id} className="my-2">{entry.created_at} · {entry.actor_name || entry.actor_id} · {LABELS[entry.status] || entry.event_type}<br />{entry.note}
          {(entry.materials || []).map((item, index) => <p key={index} className="trade-caption">{item.url || item.name || item.note}</p>)}
        </li>)}</ol>
        {mayAct && <button type="button" className="trade-secondary" disabled={busy} onClick={() => run(async (signal) => {
          const original = task.snapshot || snapshot;
          const product = original.inputs.product;
          const destination = product.market === 'EU' ? `EU:${product.eu_member_state}` : 'US';
          const current = await workspaceRequest(`/products/${task.product_id}/variants/${destination}`, { signal });
          const date = original.inputs.as_of || original.inputs.scenario_as_of;
          const result = await workspaceRequest(`/products/${task.product_id}/calculations`, { method: 'POST', signal,
            body: { product_version_id: current.product_version_id, as_of: date, source_snapshot_id: task.snapshot_id } });
          setTask(await workspaceRequest(`/review-tasks/${task.id}`, { signal }));
          setMessage(`已保存新快照 ${result.snapshot_id}。本次结果状态 ${result.status}。`);
        })}>用已保存的当前版本重新测算</button>}
        <ul>{(task.recalculations || []).map((entry) => <li key={entry.snapshot_id}>关联新快照 {entry.snapshot_id} · {entry.result?.status || entry.status} · {entry.review_actor?.display_name || '历史操作未记录账号'}</li>)}</ul>
      </div>}
    </>}
  </section>;
}
