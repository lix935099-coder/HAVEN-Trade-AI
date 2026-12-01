'use client';

import { useEffect, useRef, useState } from 'react';
import { workspaceRequest, downloadOfficialDocument } from '../../../services/tradeApi';
import PolicyReleasePanel from './PolicyReleasePanel';

const FETCH_STATUS = { CAPTURED: '已采集', UNAVAILABLE: '最近采集失败', PARSE_FAILED: '已留档，解析待处理' };
const REVIEW_STATUS = { DRAFT: '待核查', SOURCE_CHECKED: '来源已核查', REJECTED: '已驳回' };

export default function OfficialPolicyData({ getRequest, requestKey }) {
  const [data, setData] = useState(null);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState(null);
  const [note, setNote] = useState('');
  const [check, setCheck] = useState(null);
  const active = useRef(null);
  const mounted = useRef(true);
  const currentRequestKey = useRef(requestKey);
  currentRequestKey.current = requestKey;

  useEffect(() => { setCheck(null); }, [requestKey]);

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    workspaceRequest('/policy-data', { signal: controller.signal })
      .then((value) => { if (!controller.signal.aborted) setData(value); })
      .catch((error) => { if (!controller.signal.aborted) setMessage(error.message); });
    return () => { mounted.current = false; controller.abort(); active.current?.abort(); };
  }, []);

  async function run(action) {
    if (active.current) return;
    const controller = new AbortController(); active.current = controller;
    setBusy(true); setMessage('');
    try {
      await action(controller.signal);
      if (!controller.signal.aborted) {
        const value = await workspaceRequest('/policy-data', { signal: controller.signal });
        if (mounted.current && !controller.signal.aborted) setData(value);
      }
    } catch (error) {
      if (mounted.current) {
        setMessage(error.message);
        if (error.status === 401) setData((old) => ({ ...old, user: null }));
      }
    } finally { if (active.current === controller) active.current = null; if (mounted.current) setBusy(false); }
  }

  const user = data?.user;
  const mayReview = ['admin', 'reviewer'].includes(user?.role);

  async function review(status, signal) {
    await workspaceRequest(`/policy-data/candidates/${selected.candidate.id}/review`, { method: 'POST', signal,
      body: { expected_revision: selected.candidate.revision, document_sha256: selected.document.sha256, status, note } });
    if (signal.aborted || !mounted.current) return;
    setSelected(null); setNote(''); setCheck(null);
    setMessage('资料核查已记录。尚未发布税费规则，演示测算数据保持原样。');
  }

  return <section className="surface-card trade-card trade-stack" aria-label="官方政策资料">
    <h2 className="section-title">官方政策资料 · 首批 USB 线材</h2>
    <p className="trade-caption">中国原产、美国及德国市场。此处展示官方原文与待核查候选；来源核查不等于确认税率适用，也不会替换演示政策。</p>
    <div className="flex flex-wrap gap-2">
      <button type="button" className="trade-secondary" disabled={busy} onClick={() => run(() => Promise.resolve())}>刷新政策资料列表</button>
      <button type="button" className="trade-primary" disabled={busy || !data} onClick={() => {
        const request = getRequest();
        if (!request) { setMessage('请先补全上方商品表单，再检查官方政策覆盖。'); return; }
        const submittedKey = requestKey;
        setCheck(null);
        run(async (signal) => {
          const result = await workspaceRequest('/policy-data/check', { method: 'POST', signal, body: request });
          if (!signal.aborted && mounted.current && currentRequestKey.current === submittedKey) {
            setCheck({ ...result, submittedSku: request.product.sku, as_of: result.as_of || request.as_of });
          }
        });
      }}>检查上方商品的官方政策覆盖</button>
      {busy && <button type="button" className="trade-secondary" onClick={() => active.current?.abort()}>取消政策资料请求</button>}
    </div>
    {message && <p className="trade-notice" role="status">{message}</p>}
    {!user && <details className="trade-details"><summary>登录后记录来源核查</summary>
      <form className="trade-stack" onSubmit={(event) => {
        event.preventDefault(); const form = event.currentTarget; const values = new FormData(form);
        run(async (signal) => {
          await workspaceRequest('/auth/login', { method: 'POST', signal, body: Object.fromEntries(values) });
          if (!signal.aborted && mounted.current) form.reset();
        });
      }}>
        <label className="trade-field">政策资料账号<input name="username" autoComplete="username" required disabled={busy} /></label>
        <label className="trade-field">政策资料密码<input name="password" type="password" autoComplete="current-password" required disabled={busy} /></label>
        <button className="trade-secondary" disabled={busy}>登录政策资料区</button>
      </form>
    </details>}
    {user && <div className="flex flex-wrap gap-2"><span>当前账号 {user.display_name || user.username}</span>
      <button type="button" className="trade-secondary" disabled={busy} onClick={() => run(async (signal) => {
        await workspaceRequest('/auth/logout', { method: 'POST', signal });
        if (!signal.aborted) { setSelected(null); setNote(''); }
      })}>退出政策资料账号</button></div>}
    {check && <div className="trade-stack" aria-label="官方政策覆盖检查结果">
      <h3 className="font-semibold">{check.eligible_releases?.length ? '存在可供显式选择的发布包' : '尚不能进行完整真实政策测算'}</h3>
      {check.eligible_releases?.length > 0 && <p>请到下方规则包区选择具体发布版本测算；本次检查不生成利润。其他资料缺口仍保留供核查。</p>}
      <p className="trade-caption">SKU {check.submittedSku} · 基准日期 {check.as_of}</p>
      <ul>{(check.blockers || []).map((item, index) => <li key={`${item.code}-${index}`}>{item.message}</li>)}</ul>
      <p className="trade-caption">检查基于本次提交的商品与政策日期；修改商品后需重新检查。</p>
    </div>}
    {(data?.sources || []).map((source) => <article key={source.source_id} className="trade-stack rounded-xl border border-border p-3">
      <h3 className="font-semibold">{source.title}</h3>
      <p>{FETCH_STATUS[source.latest_attempt?.status] || '尚未采集'} · <a href={source.document?.final_url || source.url} target="_blank" rel="noreferrer" className="underline">查看官方出处</a></p>
      {source.document && <>
        <p className="trade-caption break-all">首次取得该原文 {source.document.retrieved_at} · SHA-256 {source.document.sha256}</p>
        {source.latest_attempt?.retrieved_at && <p className="trade-caption">最近采集尝试 {source.latest_attempt.retrieved_at}</p>}
        <button type="button" className="trade-secondary justify-self-start" disabled={busy} onClick={() => run((signal) => downloadOfficialDocument(source.document.id, signal))}>下载冻结原文</button>
      </>}
      {(source.candidates || []).map((candidate) => <div key={candidate.id} className="trade-stack border-t border-border pt-3">
        <h4 className="font-medium">{candidate.payload.display_code || candidate.payload.hs_code || ''} {candidate.payload.description}</h4>
        {candidate.payload.classification_context && <p className="trade-caption">{candidate.payload.classification_context.join(' / ')}</p>}
        <p>状态：{REVIEW_STATUS[candidate.review_status]} · 修订 {candidate.revision}</p>
        {candidate.payload.raw_rate && <p>原文税率字段：<span>{candidate.payload.raw_rate}</span></p>}
        <ul>{(candidate.payload.limitations || []).map((text) => <li key={text} className="trade-caption">{text}</li>)}</ul>
        {mayReview && <button type="button" className="trade-secondary justify-self-start" disabled={busy} onClick={() => { setSelected({ candidate, document: source.document }); setNote(''); }}>核查此候选</button>}
        {(candidate.events || []).map((event, index) => <p key={index} className="trade-caption">{event.created_at} · {event.actor_name} · {REVIEW_STATUS[event.status]} · {event.note}</p>)}
      </div>)}
      {source.versions?.length > 1 && <details><summary>历史原文版本（最多显示 100 条）</summary><ul>{source.versions.map((version) =>
        <li key={version.id}><button type="button" className="trade-secondary break-all" disabled={busy} onClick={() => run((signal) => downloadOfficialDocument(version.id, signal))}>{version.retrieved_at} · {version.sha256}</button></li>)}</ul></details>}
    </article>)}
    {mayReview && selected && <div className="trade-stack">
      <h3 className="font-semibold">核查：{selected.candidate.payload.description}</h3>
      <p className="trade-caption">应先读取冻结原文。这里记录资料核查，具体归类、有效日期和税费适用性仍需专业确认。</p>
      <label className="trade-field">资料核查说明<textarea value={note} maxLength={4000} disabled={busy} onChange={(event) => setNote(event.target.value)} /></label>
      <div className="flex gap-2"><button type="button" className="trade-secondary" disabled={busy || !note.trim()} onClick={() => run((signal) => review('SOURCE_CHECKED', signal))}>记录来源已核查</button>
        <button type="button" className="trade-secondary" disabled={busy || !note.trim()} onClick={() => run((signal) => review('REJECTED', signal))}>驳回候选资料</button></div>
    </div>}
    <PolicyReleasePanel user={user} sources={data?.sources || []} getRequest={getRequest} />
  </section>;
}
