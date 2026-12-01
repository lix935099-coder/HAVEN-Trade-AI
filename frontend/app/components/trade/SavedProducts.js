'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { workspaceRequest, downloadSnapshot } from '../../../services/tradeApi';
import { CALCULATION_STATUS, formatMoney } from '../../../types/trade';
import ProfitImpactDashboard from './ProfitImpactDashboard';
import PolicyMatchPanel from './PolicyMatchPanel';
import ScenarioLab from './ScenarioLab';
import ReviewWorkflow from './ReviewWorkflow';

export default function SavedProducts({ getRequest, onEdit, readOnly = false }) {
  const [products, setProducts] = useState([]);
  const [history, setHistory] = useState([]);
  const [selected, setSelected] = useState(null);
  const [snapshot, setSnapshot] = useState(null);
  const [review, setReview] = useState(null);
  const [authenticatedReviews, setAuthenticatedReviews] = useState(null);
  const [note, setNote] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [date, setDate] = useState('2026-11-16');
  const [page, setPage] = useState(0);
  const active = useRef(null);
  const refreshGeneration = useRef(0);

  const refresh = useCallback(async (signal) => {
    const generation = ++refreshGeneration.current;
    const [saved, past] = await Promise.all([
      workspaceRequest(`/products?limit=100&offset=${page * 100}`, { signal }),
      workspaceRequest(`/calculations?limit=100&offset=${page * 100}`, { signal }),
    ]);
    if (generation !== refreshGeneration.current || signal?.aborted) return;
    setProducts(saved.products);
    setHistory(past.snapshots);
  }, [page]);

  useEffect(() => {
    const controller = new AbortController();
    refresh(controller.signal).catch((error) => {
      if (!controller.signal.aborted) setMessage(error.message);
    });
    return () => { controller.abort(); active.current?.abort(); };
  }, [refresh]);

  async function run(action) {
    if (active.current) return;
    refreshGeneration.current += 1;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setMessage('');
    try {
      await action(controller.signal);
      if (!controller.signal.aborted) await refresh(controller.signal);
    } catch (error) {
      setMessage(error.message);
    } finally {
      if (active.current === controller) active.current = null;
      setBusy(false);
    }
  }

  async function save(signal) {
    const request = getRequest();
    if (!request) { setMessage('请先补全上方商品表单。'); return; }
    const expected = selected?.product_version_id ?? null;
    const record = selected
      ? await workspaceRequest(`/products/${selected.product_id}/variants/${selected.destination_key}`, {
        method: 'PATCH', signal, body: { profile: request.product, expected_product_version_id: expected },
      })
      : await workspaceRequest('/products', { method: 'POST', signal, body: { profile: request.product } });
    setSelected(record);
    setMessage(record.disposition === 'UNCHANGED' ? '商品内容未变，已复用原版本。' : `已保存版本 ${record.business_version_no}。`);
  }

  function edit(record) {
    if (busy) return;
    setSelected(record);
    setSnapshot(null);
    setReview(null);
    setMessage(`正在编辑 ${record.profile.sku}，${record.destination_key}，版本 ${record.business_version_no}。保存将创建新版本。`);
    onEdit(record.profile);
  }

  async function calculate(record, signal) {
    const result = await workspaceRequest(`/products/${record.product_id}/calculations`, {
      method: 'POST', signal,
      body: { product_version_id: record.product_version_id, as_of: date },
    });
    const past = await workspaceRequest(`/calculations/${result.snapshot_id}`, { signal });
    setSnapshot(past);
    setReview(null);
    setMessage('已保存本次结果与政策证据，可在历史记录回看。');
  }

  const result = snapshot?.result;
  return (
    <section className="surface-card trade-card trade-stack" aria-label="持久商品与历史">
      <h2 className="section-title">已保存商品与历史记录</h2>
      <p className="trade-caption">本机单工作区、默认店铺。商品版本与历史证据保存在 PostgreSQL，刷新或重启后可回看。模拟政策标记继续有效。</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="trade-primary" disabled={busy || readOnly} onClick={() => run(save)}>
          {selected ? '确认保存当前编辑为新版本' : '保存上方商品到本机数据库'}
        </button>
        <button type="button" className="trade-secondary" disabled={busy} onClick={() => { setSelected(null); setMessage('已切换为新建商品。'); }}>新建商品</button>
        <button type="button" className="trade-secondary" disabled={busy} onClick={() => run(() => Promise.resolve())}>刷新保存列表</button>
        {busy && <button type="button" className="trade-secondary" onClick={() => active.current?.abort()}>取消当前请求</button>}
      </div>
      <label className="trade-field">已保存商品的测算日期<input type="date" value={date} onChange={(event) => setDate(event.target.value)} disabled={busy} /></label>
      {message && <p role="status" className="trade-notice">{message}</p>}
      <label className="trade-field">导入 CSV 并保存批次
        <input type="file" accept=".csv" disabled={busy || readOnly} onChange={(event) => {
          const file = event.target.files?.[0];
          if (!file) return;
          const form = new FormData(); form.append('file', file);
          run(async (signal) => {
            const batch = await workspaceRequest('/import-batches', { method: 'POST', body: form, signal });
            const counts = batch.rows.reduce((all, row) => ({ ...all, [row.disposition]: (all[row.disposition] || 0) + 1 }), {});
            setMessage(`${batch.replayed ? '复用已有批次' : '导入完成'}。新建 ${counts.CREATED || 0}，未变 ${counts.UNCHANGED || 0}，冲突 ${counts.CONFLICT || 0}，无效 ${batch.errors?.length || 0}。冲突内容须先回填编辑再确认保存。`);
          });
          event.target.value = '';
        }} />
      </label>
      <div className="overflow-x-auto">
        <table className="trade-sku-table"><thead><tr><th>SKU</th><th>市场</th><th>版本</th><th>采购成本</th><th>操作</th></tr></thead>
          <tbody>{products.map((record) => <tr key={record.product_version_id}>
            <td>{record.profile.sku}</td><td>{record.destination_key}</td><td>{record.business_version_no}</td>
            <td>{record.profile.currency} {record.profile.purchase_cost}</td>
            <td><button type="button" className="trade-secondary" disabled={busy} onClick={() => edit(record)}>回填并编辑</button>{' '}
              <button type="button" className="trade-secondary" disabled={busy || readOnly || !date} onClick={() => run((signal) => calculate(record, signal))}>测算已存版本</button></td>
          </tr>)}</tbody>
        </table>
      </div>
      {!products.length && <p>尚无已保存商品。</p>}
      <div className="flex gap-2">
        <button type="button" className="trade-secondary" disabled={busy || page === 0} onClick={() => setPage((value) => value - 1)}>上一页商品与历史</button>
        <span>第 {page + 1} 页，每类最多 100 条</span>
        <button type="button" className="trade-secondary" disabled={busy || (products.length < 100 && history.length < 100)} onClick={() => setPage((value) => value + 1)}>下一页商品与历史</button>
      </div>
      <h3 className="font-semibold">冻结测算历史</h3>
      <p className="trade-caption">历史读取直接返回保存结果。修改成本或政策后重新测算会生成新的快照。</p>
      <ul>{history.map((entry) => <li key={entry.snapshot_id} className="my-2">
        <button type="button" className="trade-secondary" disabled={busy} onClick={() => run(async (signal) => { setReview(null); setSnapshot(await workspaceRequest(`/calculations/${entry.snapshot_id}`, { signal })); })}>
          {entry.result?.evidence_pack?.input_snapshot?.product?.sku || entry.inputs?.product?.sku || entry.snapshot_id} · {entry.created_at} · {CALCULATION_STATUS[entry.result?.status] || entry.result?.status || '查看结果'}
        </button>
      </li>)}</ul>
      {result && <div className="trade-stack">
        <p>快照 {snapshot.snapshot_id} · 商品版本 {snapshot.product_version_id}</p>
        {result.tax && <><ProfitImpactDashboard result={result} sku={snapshot.inputs.product.sku} />
          <PolicyMatchPanel result={result} hsCode={snapshot.inputs.product.hs_code_candidate} product={snapshot.inputs.product} /></>}
        {!readOnly && result.tax && result.status === 'COMPUTED' && <ScenarioLab
          key={snapshot.snapshot_id} product={snapshot.inputs.product} baselineAsOf={snapshot.inputs.as_of}
          productReference={result.product_reference} onSaved={() => refresh().catch((error) => setMessage(error.message))}
        />}
        {result.comparison && <p>情景已保存，基准贡献利润 {formatMoney(result.comparison.baseline.profit?.contribution_profit)}</p>}
        <div className="flex gap-2">{['json', 'html', 'zip'].map((format) => <button type="button" className="trade-secondary" disabled={busy} key={format} onClick={() => run((signal) => downloadSnapshot(snapshot.snapshot_id, format, signal))}>下载本快照 {format.toUpperCase()}</button>)}</div>
        <ReviewWorkflow key={snapshot.snapshot_id} snapshot={snapshot} onModeChange={setAuthenticatedReviews} />
        {authenticatedReviews === false && <button type="button" className="trade-secondary" disabled={busy} onClick={() => run(async (signal) => {
          setReview(await workspaceRequest(`/calculations/${snapshot.snapshot_id}/review`, { method: 'POST', signal }));
          setNote('');
        })}>打开本次人工复核记录</button>}
        {authenticatedReviews === false && review && <div className="trade-stack">
          <h3 className="font-semibold">本机人工复核记录</h3>
          <p className="trade-caption">操作者为本机使用者，身份未经专业审核认证。此处只记录问题、材料说明和处理进展；状态变更不会更改税费或解除拒算条件。</p>
          <p>任务 {review.id} · 状态 {review.status} · 商品版本 {snapshot.product_version_id}</p>
          <label className="trade-field">补充材料与核查说明<textarea value={note} maxLength={4000} onChange={(event) => setNote(event.target.value)} disabled={busy} /></label>
          <div className="flex gap-2">{[['NEEDS_MORE_INFO', '记录待补材料'], ['RECORDED', '保存核查说明'], ['REOPENED', '重新打开问题']].map(([status, label]) =>
            <button key={status} type="button" className="trade-secondary" disabled={busy || !note.trim()} onClick={() => run(async (signal) => {
              setReview(await workspaceRequest(`/reviews/${review.id}/events`, { method: 'POST', signal, body: { status, note, source_refs: [] } }));
              setNote('');
            })}>{label}</button>)}</div>
          <ol>{review.events?.map((event) => <li key={event.id}>{event.created_at} · {event.status} · {event.note}</li>)}</ol>
          <button type="button" className="trade-secondary" disabled={busy || !date} onClick={() => run(async (signal) => {
            const destination = snapshot.inputs.product.market === 'EU' ? `EU:${snapshot.inputs.product.eu_member_state}` : 'US';
            const current = await workspaceRequest(`/products/${snapshot.product_id}/variants/${destination}`, { signal });
            const next = await workspaceRequest(`/products/${current.product_id}/calculations`, { method: 'POST', signal,
              body: { product_version_id: current.product_version_id, as_of: date, source_snapshot_id: snapshot.snapshot_id } });
            setSnapshot(await workspaceRequest(`/calculations/${next.snapshot_id}`, { signal }));
            setReview(null);
            setMessage('已生成关联原快照的新测算记录。仍需复核的条件会继续显示。');
          })}>用当前已保存版本重新测算并关联原快照</button>
        </div>}
      </div>}
    </section>
  );
}
