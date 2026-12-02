'use client';

import { useEffect, useRef, useState } from 'react';
import { WorkbenchPending } from './WorkbenchFeedback';
import TradeRunFlow from './TradeRunFlow';
import { workspaceRequest, saveEvidenceFile } from '../../../services/tradeApi';

const ATTRS = { connector: '连接器', voltage: '额定电压', function: '功能', material: '材质', intended_use: '用途', certification: '认证声明' };
const ERRORS = { PROVIDER_NOT_CONFIGURED: '尚未配置模型密钥。', PROVIDER_TIMEOUT: '模型等待超时，请从历史确认结果。',
  PROVIDER_REQUEST_FAILED: '模型请求失败，请检查本机配置与服务状态。', INVALID_MODEL_OUTPUT: '模型输出格式未通过校验。',
  UNGROUNDED_ATTRIBUTE: '模型属性未找到对应输入片段。', UNGROUNDED_HS_CANDIDATE: '模型返回了资料库外的候选。',
  UNGROUNDED_POLICY_QUOTE: '模型政策引用与冻结原文不符。', RUN_INTERRUPTED: '分析未正常结束，请建立新请求。',
  ANALYSIS_PROCESSING_FAILED: '分析处理失败，未生成可用建议。',
  SOURCE_CONTEXT_FAILED: '无法读取所选资料。请检查资料后新建分析。',
  CONFIG_CHANGED: '个人配置已修改或恢复默认，请新建分析。',
  PROVIDER_CONFIG_UNAVAILABLE: '个人配置暂时无法读取，请检查后台配置。',
  QUEUE_TIMEOUT: '后台领取任务超时。请确认工作进程运行后新建分析。' };
const STATUS = { QUEUED: '排队中', RUNNING: '运行中', COMPLETED: '已完成，待人工确认', FAILED: '分析失败' };
const isPending = (item) => item?.status === 'QUEUED' || item?.status === 'RUNNING';

function storedRun(userId, value) {
  try {
    const key = 'haven.trade-ai.selection.' + userId;
    if (value === undefined) return sessionStorage.getItem(key);
    if (value) sessionStorage.setItem(key, value);
    else sessionStorage.removeItem(key);
  } catch {
    return null;
  }
}

async function requestFingerprint(signature) {
  if (!globalThis.crypto?.subtle) return null;
  const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(signature));
  return Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

export default function TradeAiPanel({ getRequest, requestKey }) {
  const [status, setStatus] = useState(null);
  const [sources, setSources] = useState([]);
  const [documents, setDocuments] = useState([]);
  const [facts, setFacts] = useState('');
  const [runs, setRuns] = useState([]);
  const [run, setRun] = useState(null);
  const [page, setPage] = useState(0);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const active = useRef(null);
  const mounted = useRef(true);
  const pendingRequest = useRef(null);
  const user = status?.user;
  const modelLabel = status?.provider === 'deepseek' ? 'DeepSeek' : '豆包';
  const userId = user?.id;
  const trackedId = isPending(run) ? run.id : null;
  const mayRun = ['admin', 'reviewer'].includes(user?.role);

  async function refresh(signal) {
    const next = await workspaceRequest('/trade-ai/status', { signal });
    if (signal?.aborted || !mounted.current) return;
    setStatus(next);
    if (next.user) {
      const history = await workspaceRequest(`/trade-ai/runs?limit=50&offset=${page * 50}`, { signal });
      if (signal?.aborted || !mounted.current) return;
      setRuns(history.runs || []);
      const saved = storedRun(next.user.id);
      const target = saved || history.runs?.find(isPending)?.id;
      if (target) {
        try {
          const detail = await workspaceRequest('/trade-ai/runs/' + target, { signal });
          if (!signal?.aborted && mounted.current) setRun((current) => current || detail);
        } catch (error) {
          if (error.status === 404) storedRun(next.user.id, null);
          else throw error;
        }
      }
    } else { setRuns([]); setRun(null); }
  }

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    refresh(controller.signal).catch((error) => { if (!controller.signal.aborted) setMessage(error.message); });
    workspaceRequest('/policy-data', { signal: controller.signal }).then((value) => {
      if (!controller.signal.aborted) setSources((value.sources || []).filter((item) => item.document));
    }).catch((error) => { if (!controller.signal.aborted) setMessage(error.message); });
    return () => { mounted.current = false; controller.abort(); active.current?.abort(); };
    // Page changes reload history; identity is refreshed before every action.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page]);

  useEffect(() => { active.current?.abort(); setRun(null); }, [requestKey]);

  useEffect(() => {
    if (!userId || !trackedId) return;
    const controller = new AbortController();
    let timer;
    async function poll() {
      try {
        const detail = await workspaceRequest('/trade-ai/runs/' + trackedId, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setRun((current) => current?.id === trackedId ? detail : current);
        setRuns((items) => items.map((item) => item.id === trackedId ? { ...item, ...detail } : item));
        if (!isPending(detail)) return;
      } catch (error) {
        if (controller.signal.aborted) return;
        if ([401, 403, 404].includes(error.status)) {
          storedRun(userId, null);
          setRun(null);
          setMessage('无法继续查看此任务，请检查登录状态。');
          return;
        }
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 1500);
    }
    timer = setTimeout(poll, 500);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [trackedId, userId]);

  async function action(fn) {
    if (active.current) return;
    const controller = new AbortController(); active.current = controller;
    setBusy(true); setMessage('');
    try { await fn(controller.signal); if (!controller.signal.aborted) await refresh(controller.signal); }
    catch (error) { if (mounted.current) setMessage(error.issues?.map((item) => item.msg).join(' · ') || error.message); }
    finally { if (active.current === controller) active.current = null; if (mounted.current) setBusy(false); }
  }

  function submit(mode, forceNew = false) {
    if (active.current) return;
    const calculation = getRequest();
    if (!calculation) { setMessage('请先补全上方商品表单，再运行分析。'); return; }
    const payload = { calculation, additional_facts: facts, document_ids: documents, mode };
    const signature = JSON.stringify([userId, payload]);
    action(async (signal) => {
      const digest = await requestFingerprint(signature);
      const retryKey = digest && 'haven.trade-ai.request.' + userId + '.' + digest;
      let saved;
      if (retryKey) {
        try { saved = sessionStorage.getItem(retryKey); } catch { /* Storage may be disabled. */ }
      }
      const previous = pendingRequest.current?.signature === signature ? pendingRequest.current.id : saved;
      const requestId = !forceNew && previous ? previous : crypto.randomUUID();
      pendingRequest.current = { signature, id: requestId };
      if (retryKey) {
        try { sessionStorage.setItem(retryKey, requestId); } catch { /* In-memory retry remains available. */ }
      }
      if (signal.aborted) return;
      const current = await workspaceRequest('/trade-ai/status', { signal });
      if (current.user?.id !== user?.id) { setStatus(current); throw new Error('登录账号已变化，请确认当前身份后重新操作。'); }
      let value = await workspaceRequest('/trade-ai/runs', { method: 'POST', signal, body: { ...payload, request_id: requestId } });
      if (!signal.aborted && mounted.current) {
        if (['COMPLETED', 'FAILED'].includes(value.status) && !value.result) {
          value = await workspaceRequest('/trade-ai/runs/' + value.id, { signal });
        }
        if (signal.aborted || !mounted.current) return;
        storedRun(userId, value.id);
        setRun(value);
      }
    });
  }

  const result = run?.result;
  return <section className="surface-card trade-card trade-stack" aria-label="贸易 AI 分析">
    <h2 className="section-title">商品与政策分析辅助</h2>
    <details className="workbench-details"><summary>分析范围与数据说明</summary>
      <p>提取商品属性、核对已存 HS 候选与政策引用。结果待人工复核。</p>
      <p>{modelLabel}接收商品描述、补充规格、市场日期与所选资料片段。售价和成本留在本机。</p>
    </details>
    {status && <p>{status.configured ? `${modelLabel}已配置 · ${status.model} · ${status.live_verified ? '最近模型调用成功' : '尚未完成实模验证'}` : '尚未配置模型密钥，可先运行本机规则辅助。'}</p>}
    {user ? <div className="flex gap-2"><span>当前账号 {user.display_name || user.username}</span><button className="trade-secondary" type="button" disabled={busy} onClick={() => action(async (signal) => {
      await workspaceRequest('/auth/logout', { method: 'POST', signal });
      if (!signal.aborted) { setRun(null); setStatus((item) => ({ ...item, user: null })); }
    })}>退出 AI 分析账号</button></div> : <form className="trade-stack" onSubmit={(event) => {
      event.preventDefault(); const form = event.currentTarget; const data = new FormData(form);
      action(async (signal) => { await workspaceRequest('/auth/login', { method: 'POST', signal, body: Object.fromEntries(data) }); if (!signal.aborted) form.reset(); });
    }}>
      <label className="trade-field">AI 分析账号<input name="username" required autoComplete="username" disabled={busy} /></label>
      <label className="trade-field">AI 分析密码<input name="password" required type="password" autoComplete="current-password" disabled={busy} /></label>
      <button className="trade-secondary" disabled={busy || !status}>登录分析区</button>
    </form>}
    <label className="trade-field">补充商品规格<textarea maxLength={6000} value={facts} disabled={busy} placeholder="例如连接器、用途、额定电压、数据或充电功能；未确认的信息请留空。" onChange={(event) => { setFacts(event.target.value); setRun(null); }} /></label>
    <fieldset disabled={busy} className="trade-stack"><legend>用于解读的冻结资料（最多 4 份）</legend>
      {sources.map((source) => <label key={source.document.id} className="trade-checkbox"><input type="checkbox" checked={documents.includes(source.document.id)}
        disabled={!documents.includes(source.document.id) && documents.length >= 4} onChange={(event) => {
          setDocuments((old) => event.target.checked ? [...old, source.document.id] : old.filter((id) => id !== source.document.id)); setRun(null);
        }} />{source.title}</label>)}
      {!sources.length && <p className="trade-caption">暂无已留档资料，仍可分析商品说明；政策解读会标为未运行。</p>}
    </fieldset>
    <div className="flex flex-wrap gap-2">
      <button type="button" className="trade-primary" disabled={busy || !mayRun} onClick={() => submit('offline')}>运行本机规则辅助</button>
      <button type="button" className="trade-secondary" disabled={busy || !mayRun || !status?.configured} onClick={() => submit('model')}>调用{modelLabel}分析</button>
      <button type="button" className="trade-secondary" disabled={busy} onClick={() => action(() => Promise.resolve())}>刷新分析历史</button>
      {busy && <button type="button" className="trade-secondary" onClick={() => active.current?.abort()}>停止等待响应</button>}
    </div>
    {busy && <WorkbenchPending label="正在请求 · 可从历史查看已提交任务" />}
    {message && <p role="alert" className="trade-notice">{message}</p>}
    {run && <div className="trade-stack" aria-label="分析结果">
      <TradeRunFlow key={run.id} run={run} statusLabel={STATUS[run.status]} />
      <p className="trade-caption break-all">任务 ID {run.id}</p>
      {result && <p className="font-semibold">{run.mode === 'offline' ? '本机规则结果（未调用模型）' : 'AI 模型建议（待人工核查）'}</p>}
      {run.error_code && <p role="alert" className="trade-error">{ERRORS[run.error_code] || '分析失败，请核对输入后重新运行。'}</p>}
      {run.status === 'FAILED' && mayRun && <button type="button" className="trade-secondary justify-self-start"
        disabled={busy || (run.mode === 'model' && !status?.configured)} onClick={() => submit(run.mode, true)}>用当前表单新建分析</button>}
      <ol>{(result?.steps || []).map((step) => <li key={step.key}>{step.title} · {step.status === 'FAILED' ? '失败' : step.status === 'SKIPPED' ? '未运行' : '完成'} · {step.duration_ms} ms {step.note || ''}</li>)}</ol>
      {!!result?.attributes?.length && <><h3 className="font-semibold">商品属性建议</h3><ul>{result.attributes.map((fact, index) => <li key={index}>{ATTRS[fact.name]}：<strong>{fact.value}</strong><br /><span className="trade-caption">依据片段：{fact.quote}</span></li>)}</ul></>}
      {!!result?.missing_attributes?.length && <p>待补属性：{result.missing_attributes.map((name) => ATTRS[name] || name).join('、')}</p>}
      {!!result?.missing_information?.length && <ul>{result.missing_information.map((item, index) => <li key={index}>{item}</li>)}</ul>}
      {!!result?.hs_suggestions?.length && <><h3 className="font-semibold">HS 条件候选</h3><ul>{result.hs_suggestions.map((item) => <li key={item.candidate_id}>{item.hs_code} · {item.description}<br /><a className="underline" href={item.source_url} target="_blank" rel="noreferrer">来源出处</a></li>)}</ul></>}
      {(result?.policy_findings || []).map((item, index) => <article key={index} className="trade-stack border-t border-border pt-3"><h3 className="font-semibold">政策资料解读</h3><p>{item.summary}</p><blockquote>{item.quote}</blockquote><p className="trade-caption break-all">原文 {item.document_id} · SHA-256 {item.sha256}</p><ul>{(item.missing_facts || []).map((text, i) => <li key={i}>{text}</li>)}</ul></article>)}
      <ul>{(result?.warnings || []).map((text, index) => <li key={index} className="trade-caption">{text}</li>)}</ul>
      {!!result?.official_readiness?.blockers?.length && <><h3 className="font-semibold">政策适用缺口</h3><ul>{result.official_readiness.blockers.map((item, index) => <li key={index}>{item.message}</li>)}</ul></>}
      {!isPending(run) && <button type="button" className="trade-secondary justify-self-start" onClick={() => saveEvidenceFile(new Blob([JSON.stringify(run, null, 2)], { type: 'application/json' }), `haven-analysis-${run.id}.json`)}>导出分析记录（JSON）</button>}
    </div>}
    <h3 className="font-semibold">分析历史</h3>
    <ul>{runs.map((item) => <li key={item.id}><button className="trade-secondary my-1" type="button" disabled={busy} onClick={() => action(async (signal) => {
      const value = await workspaceRequest(`/trade-ai/runs/${item.id}`, { signal });
      if (!signal.aborted) { storedRun(userId, item.id); setRun(value); }
    })}>{item.started_at} · {item.mode === 'offline' ? '本机规则' : 'AI 模型'} · {STATUS[item.status]}</button></li>)}</ul>
    {user && !runs.length && <p className="trade-caption">暂无可访问的分析记录。</p>}
    <div className="flex gap-2"><button className="trade-secondary" disabled={busy || page === 0} onClick={() => setPage((value) => value - 1)}>上一页分析</button><span>第 {page + 1} 页</span><button className="trade-secondary" disabled={busy || runs.length < 50} onClick={() => setPage((value) => value + 1)}>下一页分析</button></div>
  </section>;
}
