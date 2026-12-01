'use client';

import { useEffect, useRef, useState } from 'react';
import { workspaceRequest } from '../../../services/tradeApi';
import { fractionFromPercent, formatMoney } from '../../../types/trade';
import EvidenceDownload from './EvidenceDownload';

const STATUS = { DRAFT: '草稿', IN_REVIEW: '待独立复核', PUBLISHED: '已发布', REJECTED: '已驳回', WITHDRAWN: '已撤回' };
const FEES = [['FIXED_PARCEL_FEE', '固定费用'], ['AD_VALOREM_DUTY', '从价关税'], ['IMPORT_VAT', '进口 VAT']];
const BASES = [['CUSTOMS_VALUE', '计税价格'], ['AD_VALOREM_DUTY', '关税'], ['FIXED_PARCEL_FEE', '固定费用']];

function percent(value) {
  const match = String(value ?? '').match(/^(\d+)(?:\.(\d+))?$/);
  if (!match) return '';
  const part = match[2] || '';
  return `${BigInt(match[1]) * 100n + BigInt((part + '00').slice(0, 2))}${part.slice(2) ? '.' + part.slice(2) : ''}`;
}

function editable(payload) {
  return { ...payload, classification_confirmed: false, additional_measures_resolved: false, valuation_confirmed: false,
    unresolved_text: (payload.unresolved_conditions || []).join('\n'),
    components: payload.components.map((component) => ({ ...component, rate_percent: percent(component.rate) })) };
}

export default function PolicyReleasePanel({ user, sources = [], getRequest }) {
  const [packages, setPackages] = useState([]);
  const [selected, setSelected] = useState(null);
  const [form, setForm] = useState(null);
  const [note, setNote] = useState('');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [page, setPage] = useState(0);
  const [products, setProducts] = useState([]);
  const [result, setResult] = useState(null);
  const active = useRef(null);
  const mounted = useRef(true);
  const mayWrite = ['admin', 'reviewer'].includes(user?.role);

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    workspaceRequest(`/policy-releases?limit=50&offset=${page * 50}`, { signal: controller.signal })
      .then((value) => { if (!controller.signal.aborted) setPackages(value.packages || []); })
      .catch((error) => { if (!controller.signal.aborted) setMessage(error.message); });
    return () => { mounted.current = false; controller.abort(); active.current?.abort(); };
  }, [page]);

  useEffect(() => { active.current?.abort(); setForm(null); setSelected(null); setNote(''); setResult(null); }, [user?.id]);

  async function run(action) {
    if (active.current) return;
    const controller = new AbortController(); active.current = controller;
    setBusy(true); setMessage('');
    try {
      await action(controller.signal);
      if (!controller.signal.aborted) {
        const value = await workspaceRequest(`/policy-releases?limit=50&offset=${page * 50}`, { signal: controller.signal });
        if (mounted.current && !controller.signal.aborted) setPackages(value.packages || []);
      }
    } catch (error) { if (mounted.current) setMessage(error.message); }
    finally { if (active.current === controller) active.current = null; if (mounted.current) setBusy(false); }
  }

  function createForm() {
    const request = getRequest();
    if (!request) { setMessage('请先补全上方商品表单。'); return; }
    const product = request.product;
    if (product.origin !== 'CN' || (product.market === 'EU' && product.eu_member_state !== 'DE')) {
      setMessage('首批规则包限定中国原产、美国或德国市场。'); return;
    }
    setForm({ title: 'USB 线材规则包草稿', market: product.market, eu_member_state: product.market === 'EU' ? 'DE' : null,
      origin: 'CN', currency: product.currency, hs_code: product.hs_code_candidate || '', product_description: product.description || '', effective_from: request.as_of,
      effective_to: '', classification_basis: '', validity_basis: '', scope_conditions: '', unresolved_conditions: [], unresolved_text: '',
      classification_confirmed: false, additional_measures_resolved: false, valuation_confirmed: false,
      components: FEES.map(([fee_type]) => ({ fee_type, disposition: 'UNKNOWN', basis: '', candidate_ids: [], rate_percent: '', fixed_amount: '', vat_base: [], requires_stacking: false })) });
  }

  function updateComponent(index, change) {
    setForm((old) => ({ ...old, components: old.components.map((component, i) => i === index ? { ...component, ...change } : component) }));
  }

  async function transition(status, signal) {
    const updated = await workspaceRequest(`/policy-releases/${selected.id}/events`, { method: 'POST', signal,
      body: { expected_revision: selected.revision, status, note } });
    if (!signal.aborted) { setSelected(updated); setNote(''); setResult(null); }
  }

  const author = user?.id === selected?.author_id;
  const ready = selected?.issues?.length === 0;
  const choices = sources.filter((source) => source.market === form?.market)
    .flatMap((source) => (source.candidates || []).filter((candidate) => candidate.review_status === 'SOURCE_CHECKED')
      .map((candidate) => ({ ...candidate, title: `${source.title} · ${candidate.payload.display_code || candidate.payload.description}` })));

  return <section className="trade-stack" aria-label="规则包复核与发布">
    <h3 className="section-title">规则包复核与发布</h3>
    <p className="trade-caption">来源核查之后，还须明确完整税号、有效日期和三类税费。由审核员起草、管理员独立复核发布；作者不能自行发布。修改内容需建立新草稿。</p>
    <div className="flex gap-2">
      {mayWrite && <button type="button" className="trade-secondary" disabled={busy} onClick={createForm}>新建规则包草稿</button>}
      <button type="button" className="trade-secondary" disabled={busy} onClick={() => run(() => Promise.resolve())}>刷新规则包</button>
      {busy && <button type="button" className="trade-secondary" onClick={() => active.current?.abort()}>取消规则包请求</button>}
    </div>
    {message && <p role="status" className="trade-notice">{message}</p>}
    {form && mayWrite && <form className="trade-stack" onSubmit={(event) => {
      event.preventDefault();
      const { unresolved_text, ...base } = form;
      const payload = { ...base, unresolved_conditions: unresolved_text.split('\n').map((value) => value.trim()).filter(Boolean), components: form.components.map(({ rate_percent, ...component }) => ({ ...component,
        rate: component.disposition === 'APPLICABLE' && component.fee_type !== 'FIXED_PARCEL_FEE' && rate_percent !== '' ? fractionFromPercent(rate_percent) : null,
        fixed_amount: component.disposition === 'APPLICABLE' && component.fee_type === 'FIXED_PARCEL_FEE' ? component.fixed_amount || null : null,
        vat_base: component.disposition === 'APPLICABLE' && component.fee_type === 'IMPORT_VAT' ? component.vat_base || [] : [],
      })) };
      run(async (signal) => {
        const created = await workspaceRequest('/policy-releases', { method: 'POST', signal, body: payload });
        if (!signal.aborted) { setSelected(created); setForm(null); setNote(''); }
      });
    }}>
      <fieldset disabled={busy} className="trade-stack">
        <legend className="font-semibold">新草稿内容</legend>
        <p>范围：中国原产 → {form.market === 'US' ? '美国' : '德国'} · {form.currency} · 直邮</p>
        <div className="trade-fields">
          <label className="trade-field">规则包名称<input required maxLength={160} value={form.title} onChange={(event) => setForm({ ...form, title: event.target.value })} /></label>
          <label className="trade-field">已确认的完整十位税号<input required pattern="854442[0-9]{4}" value={form.hs_code} onChange={(event) => setForm({ ...form, hs_code: event.target.value })} /></label>
          <label className="trade-field">有效起始日期<input required type="date" value={form.effective_from} onChange={(event) => setForm({ ...form, effective_from: event.target.value })} /></label>
          <label className="trade-field">有效结束日期<input required type="date" value={form.effective_to} onChange={(event) => setForm({ ...form, effective_to: event.target.value })} /></label>
        </div>
        <label className="trade-field">适用商品说明（须与保存版本一致）<textarea required maxLength={4000} value={form.product_description || ''} onChange={(event) => setForm({ ...form, product_description: event.target.value })} /></label>
        {[['classification_basis', '商品归类依据'], ['validity_basis', '有效日期依据'], ['scope_conditions', '商品用途、电压、连接器及其他适用条件']].map(([key, label]) =>
          <label key={key} className="trade-field">{label}<textarea maxLength={4000} value={form[key]} onChange={(event) => setForm({ ...form, [key]: event.target.value })} /></label>)}
        {form.components.map((component, index) => <fieldset key={component.fee_type} className="trade-stack rounded-xl border border-border p-3">
          <legend>{FEES.find(([key]) => key === component.fee_type)?.[1]}</legend>
          <label className="trade-field">处置<select value={component.disposition} onChange={(event) => updateComponent(index, { disposition: event.target.value })}>
            <option value="UNKNOWN">待确认</option><option value="APPLICABLE">适用数值规则</option><option value="NOT_APPLICABLE">有依据地不适用</option>
          </select></label>
          {component.disposition === 'APPLICABLE' && <>
            {component.fee_type === 'FIXED_PARCEL_FEE'
              ? <label className="trade-field">固定金额（{form.currency}）<input type="number" min="0" step="0.01" value={component.fixed_amount ?? ''} onChange={(event) => updateComponent(index, { fixed_amount: event.target.value })} /></label>
              : <label className="trade-field">税率 (%)<input type="number" min="0" step="0.0001" value={component.rate_percent ?? ''} onChange={(event) => updateComponent(index, { rate_percent: event.target.value })} /></label>}
            {component.fee_type === 'IMPORT_VAT' && <div>{BASES.map(([key, label]) => <label key={key} className="trade-checkbox"><input type="checkbox" checked={component.vat_base?.includes(key) || false} onChange={(event) => updateComponent(index, { vat_base: event.target.checked ? [...(component.vat_base || []), key] : component.vat_base.filter((value) => value !== key) })} />VAT 计税包含{label}</label>)}</div>}
          </>}
          <label className="trade-field">适用或不适用依据<textarea maxLength={4000} value={component.basis} onChange={(event) => updateComponent(index, { basis: event.target.value })} /></label>
          <label className="trade-field">引用已核查候选（可多选）<select multiple value={component.candidate_ids} onChange={(event) => updateComponent(index, { candidate_ids: [...event.target.selectedOptions].map((option) => option.value) })}>
            {choices.map((candidate) => <option key={candidate.id} value={candidate.id}>{candidate.title}</option>)}
          </select></label>
          {!choices.length && <p className="trade-caption">暂无已核查候选。可先保存不完整草稿；完成来源核查后，复制为新草稿补齐引用。</p>}
          <label className="trade-checkbox"><input type="checkbox" checked={component.requires_stacking || false} onChange={(event) => updateComponent(index, { requires_stacking: event.target.checked })} />涉及多项关税叠加（当前模型会阻止发布）</label>
        </fieldset>)}
        {[['classification_confirmed', '已核实完整税号与实际商品归类'], ['additional_measures_resolved', '已完整核查附加税、例外及其他适用措施'], ['valuation_confirmed', '已核实计税基础、费用和模型适用条件']].map(([key, label]) =>
          <label key={key} className="trade-checkbox"><input type="checkbox" checked={form[key]} onChange={(event) => setForm({ ...form, [key]: event.target.checked })} />{label}</label>)}
        <label className="trade-field">仍未解决的条件（每行一项）<textarea value={form.unresolved_text} onChange={(event) => setForm({ ...form, unresolved_text: event.target.value })} /></label>
        <button className="trade-primary">保存不可变草稿</button>
      </fieldset>
    </form>}
    <ul>{packages.map((item) => <li key={item.id}><button className="trade-secondary my-1" type="button" disabled={busy} onClick={() => run(async (signal) => {
      const value = await workspaceRequest(`/policy-releases/${item.id}`, { signal });
      if (!signal.aborted) { setSelected(value); setNote(''); setResult(null); setProducts([]); }
    })}>{item.payload.title} · {STATUS[item.status]}</button></li>)}</ul>
    {!packages.length && <p className="trade-caption">尚无规则包。资料候选不会自动变成已发布规则。</p>}
    <div className="flex gap-2"><button className="trade-secondary" disabled={busy || page === 0} onClick={() => setPage((value) => value - 1)}>上一页规则包</button>
      <span>第 {page + 1} 页</span><button className="trade-secondary" disabled={busy || packages.length < 50} onClick={() => setPage((value) => value + 1)}>下一页规则包</button></div>
    {selected && <div className="trade-stack">
      <h4 className="font-semibold">{selected.payload.title}</h4>
      <p>{selected.payload.market} · {selected.payload.hs_code} · {selected.payload.currency} · {selected.payload.effective_from} 至 {selected.payload.effective_to}</p>
      <p>{STATUS[selected.status]} · 修订 {selected.revision} · 作者 {selected.author_name}</p>
      <p className="trade-caption">{selected.payload.scope_conditions}</p>
      <details><summary>税项与依据</summary>{(selected.payload.components || []).map((item) => <p key={item.fee_type}>{FEES.find(([key]) => key === item.fee_type)?.[1]} · {item.disposition} · {item.basis}</p>)}</details>
      {(selected.issues || []).length > 0 && <ul className="trade-notice">{selected.issues.map((issue, index) => <li key={index}>{issue.message}</li>)}</ul>}
      {mayWrite && <>
        <button type="button" className="trade-secondary justify-self-start" disabled={busy} onClick={() => setForm(editable({ ...selected.payload, title: selected.payload.title.slice(0, 145) + '（新草稿）' }))}>复制为新草稿</button>
        <label className="trade-field">规则包处理说明<textarea value={note} maxLength={4000} disabled={busy} onChange={(event) => setNote(event.target.value)} /></label>
        <div className="flex flex-wrap gap-2">
          {selected.status === 'DRAFT' && author && <button className="trade-primary" disabled={busy || !ready || !note.trim()} onClick={() => run((signal) => transition('IN_REVIEW', signal))}>提交独立复核</button>}
          {selected.status === 'IN_REVIEW' && !author && user.role === 'admin' && <button className="trade-primary" disabled={busy || !ready || !note.trim()} onClick={() => run((signal) => transition('PUBLISHED', signal))}>确认复核并发布</button>}
          {selected.status === 'IN_REVIEW' && !author && <button className="trade-secondary" disabled={busy || !note.trim()} onClick={() => run((signal) => transition('REJECTED', signal))}>驳回规则包</button>}
          {selected.status === 'PUBLISHED' && user.role === 'admin' && <button className="trade-secondary" disabled={busy || !note.trim()} onClick={() => run((signal) => transition('WITHDRAWN', signal))}>撤回规则包</button>}
        </div>
      </>}
      <ol>{(selected.events || []).map((event, index) => <li key={index}>{event.created_at} · {event.actor_name} · {STATUS[event.status]} · {event.note}</li>)}</ol>
      {selected.status === 'PUBLISHED' && ready && mayWrite && <>
        <button type="button" className="trade-secondary" disabled={busy} onClick={() => run(async (signal) => {
          const value = await workspaceRequest('/products?limit=100&offset=0', { signal });
          if (!signal.aborted) setProducts(value.products || []);
        })}>载入已保存商品版本以测算</button>
        {!!products.length && <form className="trade-stack" onSubmit={(event) => {
          event.preventDefault(); const values = new FormData(event.currentTarget);
          const record = products[Number(values.get('product'))];
          run(async (signal) => {
            const value = await workspaceRequest(`/policy-releases/${selected.id}/calculations`, { method: 'POST', signal,
              body: { product_id: record.product_id, product_version_id: record.product_version_id, as_of: values.get('as_of') } });
            if (!signal.aborted) setResult(value);
          });
        }}>
          <label className="trade-field">测算已保存版本<select name="product" disabled={busy}>{products.map((record, index) => <option key={`${record.product_id}-${record.product_version_id}`} value={index}>{record.profile.sku} · {record.destination_key} · 版本 {record.business_version_no}</option>)}</select></label>
          <label className="trade-field">发布包测算日期<input type="date" name="as_of" required min={selected.payload.effective_from} max={selected.payload.effective_to} disabled={busy} /></label>
          <button className="trade-primary" disabled={busy}>使用此发布版本测算并保存新快照</button>
        </form>}
      </>}
      {result && <div><p>新快照 {result.snapshot_id} · {result.status} · 单件贡献利润 {formatMoney(result.profit?.contribution_profit)}</p><EvidenceDownload pack={result.evidence_pack} workspace /></div>}
    </div>}
  </section>;
}
