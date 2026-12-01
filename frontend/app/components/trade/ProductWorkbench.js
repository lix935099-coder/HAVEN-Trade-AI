'use client';

import { useEffect, useId, useRef, useState } from 'react';
import { calculateTrade, importTradeProducts } from '../../../services/tradeApi';
import EvidenceDownload from './EvidenceDownload';
import PolicyMatchPanel from './PolicyMatchPanel';
import ProfitImpactDashboard from './ProfitImpactDashboard';
import ScenarioLab from './ScenarioLab';
import { CALCULATION_STATUS, formatMoney, formatRate, fractionFromPercent, moneyInputIssue } from '../../../types/trade';
import { featureUnavailable, useCapabilities } from '../../../contexts/CapabilitiesContext';
import { validationReason } from '../../../lib/tradeReview';
import ReviewReason from './ReviewReason';
import SavedProducts from './SavedProducts';
import OfficialPolicyData from './OfficialPolicyData';
import { Calculator, FolderSearch, Table2, SlidersHorizontal } from 'lucide-react';
import { MagneticSubmit, WorkbenchIssue, WorkbenchPending } from './WorkbenchFeedback';
import PolicySearchPanel from './PolicySearchPanel';
import TradeAiPanel from './TradeAiPanel';
import WorkspaceAccess from './WorkspaceAccess';

const EU_STATES = 'AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE'.split(' ');
const regionNames = new Intl.DisplayNames('zh-CN', { type: 'region' });
const markets = [['US', '美国'], ['EU', '欧盟']];
const euMembers = EU_STATES.map((code) => [code, `${regionNames.of(code)} (${code})`]);
const vatOptions = [['true', '可抵扣'], ['false', '不可抵扣']];
const fulfillmentOptions = [['direct', '直邮']];
const extraCosts = [
  ['packaging', '单件包装成本'],
  ['first_mile', '单件头程物流'],
  ['last_mile', '单件尾程配送'],
];
const percentFields = [
  ['platform_fee_rate', '平台佣金率 (%)'],
  ['ad_fee_rate', '广告费率 (%)'],
  ['return_loss_rate', '退货损失率 (%)'],
  ['target_contribution_margin', '目标贡献利润率 (%)'],
];

const EMPTY_DRAFT = {
  sku: '',
  description: '',
  hs_code_candidate: '',
  origin: 'CN',
  market: '',
  eu_member_state: '',
  import_vat_recoverable: '',
  currency: '',
  sale_price: '',
  taxable_value_amount: '',
  taxable_value_currency: '',
  purchase_cost: '',
  packaging: '',
  first_mile: '',
  last_mile: '',
  platform_fee_rate: '',
  ad_fee_rate: '',
  return_loss_rate: '',
  fulfillment_mode: 'direct',
  target_contribution_margin: '',
  as_of: '',
};

// Fixed synthetic inputs matching the README golden cases, never today's date.
function demoDraft(market) {
  const currency = market === 'US' ? 'USD' : 'EUR';
  return {
    ...EMPTY_DRAFT,
    sku: market === 'US' ? 'DEMO-US' : 'DEMO-EU-DE',
    description: 'Synthetic USB charging cable',
    hs_code_candidate: '854442',
    market,
    currency,
    eu_member_state: market === 'EU' ? 'DE' : '',
    import_vat_recoverable: market === 'EU' ? 'true' : '',
    sale_price: '100.00',
    taxable_value_amount: '50.00',
    taxable_value_currency: currency,
    purchase_cost: '20.00',
    packaging: '2.00',
    first_mile: '3.00',
    last_mile: '4.00',
    platform_fee_rate: '10',
    ad_fee_rate: '5',
    return_loss_rate: '2',
    target_contribution_margin: '20',
    as_of: '2026-11-16',
  };
}

const MONEY_FIELDS = [
  ['sale_price', '单件售价'],
  ['purchase_cost', '单件采购成本'],
  ...extraCosts,
];

const decimal = /^(?:\d+(?:\.\d*)?|\.\d+)$/;
const alphaCurrency = /^[a-z]{3}$/i;
const IMPORT_DATE = '2026-11-16';
const BATCH_CONCURRENCY = 3;

function percentFromFraction(value) {
  const source = String(value ?? '');
  const match = source.match(/^(\d+)(?:\.(\d+))?(?:e([+-]?\d+))?$/i);
  if (!match) return source;
  const digits = `${match[1]}${match[2] ?? ''}`.replace(/^0+(?=\d)/, '');
  const power = Number(match[3] ?? 0) - (match[2]?.length ?? 0) + 2;
  if (!Number.isSafeInteger(power) || Math.abs(power) > 1000) return source;
  if (power >= 0) return `${BigInt(digits) * 10n ** BigInt(power)}`;
  const padded = digits.padStart(-power + 1, '0');
  return `${padded.slice(0, power)}.${padded.slice(power)}`.replace(/0+$/, '').replace(/\.$/, '');
}

function importedDraft(product, asOf) {
  const draft = { ...EMPTY_DRAFT, as_of: asOf };
  for (const key of Object.keys(draft)) {
    if (product[key] != null) draft[key] = String(product[key]);
  }
  draft.taxable_value_amount = product.taxable_value?.amount ?? '';
  draft.taxable_value_currency = product.taxable_value?.currency ?? '';
  for (const [key] of percentFields) draft[key] = percentFromFraction(product[key]);
  return draft;
}

function failureMessage(error) {
  const issues = (error.issues ?? []).map((item) => `${item.loc?.join('.') ?? ''} ${item.msg ?? ''}`.trim());
  return issues.join(' · ') || error.message || '请求失败';
}

function nonNegative(value) {
  return decimal.test(value);
}

function validate(draft) {
  const errors = {};
  const sku = draft.sku.trim();
  if (!sku) errors.sku = '请输入 SKU';
  else if (/[\u0000-\u001f\u007f-\u009f]/u.test(sku)) errors.sku = 'SKU 不能包含控制字符';
  if (!markets.some(([market]) => market === draft.market)) errors.market = '请选择目标市场';
  if (!draft.currency.trim()) errors.currency = '请输入结算币种';
  else if (!alphaCurrency.test(draft.currency.trim())) errors.currency = '请输入三位币种代码';
  else if (draft.currency.trim().toUpperCase() === 'RMB') errors.currency = '人民币币种代码请填写 CNY；系统不会自动换算汇率';
  if (!draft.origin.trim()) errors.origin = { code: 'MISSING_ORIGIN' };
  else if (!/^[a-z]{2}$/i.test(draft.origin.trim())) errors.origin = { code: 'INVALID_ORIGIN' };
  if (!draft.as_of) errors.as_of = '请选择政策基准日期';
  if (!draft.fulfillment_mode) errors.fulfillment_mode = '请选择履约方式';
  if (draft.market === 'EU' && !EU_STATES.includes(draft.eu_member_state)) errors.eu_member_state = '请选择欧盟成员国';

  for (const [field, label] of MONEY_FIELDS) {
    const value = draft[field].trim();
    if (!value) errors[field] = `请输入${label}`;
    else if (!nonNegative(value)) errors[field] = '请输入大于或等于 0 的金额';
    else if (moneyInputIssue(value, field === 'sale_price')) errors[field] = moneyInputIssue(value, field === 'sale_price');
  }
  if (!errors.sale_price && !/[1-9]/.test(draft.sale_price)) {
    errors.sale_price = { code: 'sale_price' };
  }
  if (draft.taxable_value_amount.trim() || draft.taxable_value_currency.trim()) {
    if (!draft.taxable_value_amount.trim()) errors.taxable_value_amount = { code: 'MISSING_TAXABLE_VALUE' };
    else if (!nonNegative(draft.taxable_value_amount.trim())) errors.taxable_value_amount = '请输入大于或等于 0 的计税价格';
    else if (moneyInputIssue(draft.taxable_value_amount.trim())) errors.taxable_value_amount = moneyInputIssue(draft.taxable_value_amount.trim());
    if (!draft.taxable_value_currency.trim()) errors.taxable_value_currency = { code: 'MISSING_TAXABLE_CURRENCY' };
    else if (!alphaCurrency.test(draft.taxable_value_currency.trim())) errors.taxable_value_currency = '请输入三位计税币种代码';
    else if (draft.currency.trim().toUpperCase() !== draft.taxable_value_currency.trim().toUpperCase()) errors.taxable_value_currency = { code: 'CURRENCY_MISMATCH' };
  }

  for (const [field] of percentFields) {
    const value = draft[field].trim();
    if (!nonNegative(value) || !/^(?:0(?:\.\d+)?|1)$/.test(fractionFromPercent(value))) {
      errors[field] = '请输入 0 至 100 之间的百分比';
    }
  }
  return errors;
}

function buildRequest(draft) {
  const { as_of, taxable_value_amount, taxable_value_currency, ...product } = draft;
  for (const [field, value] of Object.entries(product)) product[field] = value.trim();
  for (const [field] of percentFields) product[field] = fractionFromPercent(product[field]);
  product.origin = product.origin.toUpperCase();
  product.currency = product.currency.toUpperCase();

  if (!product.hs_code_candidate) delete product.hs_code_candidate;
  if (taxable_value_amount.trim()) {
    product.taxable_value = {
      amount: taxable_value_amount.trim(),
      currency: taxable_value_currency.trim().toUpperCase(),
    };
  }

  if (product.market === 'EU' && product.import_vat_recoverable) {
    product.import_vat_recoverable = product.import_vat_recoverable === 'true';
  } else {
    delete product.import_vat_recoverable;
  }
  if (product.market !== 'EU') delete product.eu_member_state;

  return { product, as_of, include_announced: false };
}

function Field({ name, label, value, onChange, error, options, required, help, ...inputProps }) {
  const id = useId();
  const props = {
    id,
    name,
    value,
    required,
    onChange: (event) => onChange(name, event.target.value),
    'aria-invalid': error ? true : undefined,
    'aria-describedby': [help && `${id}-help`, error && `${id}-error`].filter(Boolean).join(' ') || undefined,
  };
  return (
    <div className="trade-field">
      <label htmlFor={id}>{label}</label>
      {options ? (
        <select {...props}>
          <option value="">{required ? '请选择' : '待确认'}</option>
          {options.map(([code, title]) => <option key={code} value={code}>{title}</option>)}
        </select>
      ) : <input {...props} {...inputProps} />}
      {help && <p id={`${id}-help`} className="trade-caption">{help}</p>}
      {error && <p id={`${id}-error`} className="trade-error">
        {error.code ? <ReviewReason code={error.code} /> : error}
        {error.detail && <small className="block">{error.detail}</small>}
      </p>}
    </div>
  );
}

function CsvImport({ unavailable, onImported }) {
  const [file, setFile] = useState(null);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const active = useRef(null);
  useEffect(() => () => { const old = active.current; active.current = null; old?.abort(); }, []);

  async function submit(event) {
    event.preventDefault();
    if (!file || active.current || unavailable) return;
    setError('');
    setResult(null);
    setPending(true);
    const controller = new AbortController();
    active.current = controller;
    try {
      const imported = await importTradeProducts(file, { signal: controller.signal });
      if (active.current !== controller || controller.signal.aborted) return;
      const duplicates = onImported(imported);
      setResult({ ...imported, added: (imported.products ?? []).length - duplicates.length, errors: [...imported.errors, ...duplicates] });
    } catch (failure) {
      if (active.current === controller) setError(failure.message);
    } finally {
      if (active.current === controller) { active.current = null; setPending(false); }
    }
  }

  return (
    <section className="surface-card trade-card">
      <h2 className="section-title">批量录入商品</h2>
      <a className="trade-secondary" href="/templates/haven-demo-products.csv" download>下载 CSV 模板（两条虚构样例）</a>
      <details className="workbench-details"><summary>CSV 填写说明</summary><p>按单件、单币种填写。费率用 0–1 小数，售价扣除代收销售税。成本分项填报，已确认无费用填 0。导入列表仅在本页保留。</p></details>
      <form onSubmit={submit} className="trade-csv-form">
        <label className="trade-field">
          <span>选择 CSV 文件</span>
          <input
            type="file"
            accept=".csv,text/csv"
            disabled={pending}
            onChange={(event) => {
              setFile(event.target.files?.[0] ?? null);
              setResult(null);
              setError('');
            }}
          />
        </label>
        <button type="submit" className="trade-secondary" disabled={!file || pending || unavailable}>
          {pending ? '正在导入…' : '导入 CSV'}
        </button>
      </form>
      {pending && <button type="button" className="trade-secondary" onClick={() => active.current?.abort()}>取消导入请求</button>}
      <details className="trade-details">
        <summary>查看 UTF-8 CSV 表头</summary>
        <p className="trade-caption">费率和目标贡献利润率填写 0 到 1 之间的小数。欧盟行须提供 eu_member_state。</p>
        <code className="trade-csv-header">
          sku,description,market,eu_member_state,import_vat_recoverable,hs_code_candidate,origin,currency,sale_price,taxable_value_amount,taxable_value_currency,purchase_cost,packaging,first_mile,last_mile,platform_fee_rate,ad_fee_rate,return_loss_rate,fulfillment_mode,target_contribution_margin
        </code>
      </details>
      {error && <p className="trade-error" role="alert">{error}</p>}
      {result && (
        <div className="space-y-2" aria-live="polite">
          <p>成功导入 {result.imported} 条商品</p>
          <p>当前列表新增 {result.added} 条。{!result.products && '当前接口未返回商品明细，无法加入列表。'}</p>
          {result.errors.length > 0 && (
            <ul className="trade-policy-list" aria-label="导入错误">
              {result.errors.map(({ row, sku, errors }) => (
                <li key={row}>
                  <strong>第 {row} 行{sku ? ` · ${sku}` : ''}</strong>
                  <ul className="trade-assumptions">
                    {errors.map(({ field, message }, index) => {
                      const code = validationReason(field, null, message);
                      return <li key={`${field}:${index}`}>
                        {code && <ReviewReason code={code} />}
                        {field ? `${field} · ${message}` : message}
                      </li>;
                    })}
                  </ul>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

export default function ProductWorkbench() {
  const capabilities = useCapabilities();
  const calculationUnavailable = featureUnavailable(capabilities, 'trade_calculation');
  const importUnavailable = featureUnavailable(capabilities, 'product_import');
  const [draft, setDraft] = useState(EMPTY_DRAFT);
  const [errors, setErrors] = useState({});
  const [requestError, setRequestError] = useState('');
  const [completed, setCompleted] = useState(null);
  const [pending, setPending] = useState(false);
  const [products, setProducts] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [batchDate, setBatchDate] = useState(IMPORT_DATE);
  const [batchPending, setBatchPending] = useState(false);
  const [batchProgress, setBatchProgress] = useState({ completed: 0, total: 0 });
  const nextId = useRef(0);
  const selectedIdRef = useRef(null);
  const revisionRef = useRef(new Map());
  const formRevision = useRef(0);
  const calculationController = useRef(null);
  const batchController = useRef(null);

  useEffect(() => () => {
    formRevision.current += 1;
    calculationController.current?.abort();
    batchController.current?.abort();
  }, []);

  function receiveImport(response) {
    const existing = new Set(products.map((item) => item.draft.sku));
    const duplicates = [];
    const added = [];
    for (const item of response.products ?? []) {
      const sku = item.product.sku;
      if (existing.has(sku)) {
        duplicates.push({ row: item.row, sku, errors: [{ field: 'sku', message: '当前页面已有同名 SKU；本页未重复加入，请使用唯一 SKU。' }] });
        continue;
      }
      existing.add(sku);
      const id = ++nextId.current;
      revisionRef.current.set(id, 0);
      added.push({ id, sourceRow: item.row, draft: importedDraft(item.product, batchDate), checked: false,
        importStatus: item.status, issues: item.issues, result: null, request: null, error: '', pending: false });
    }
    setProducts((previous) => [...previous, ...added]);
    return duplicates;
  }

  function selectProduct(item) {
    formRevision.current += 1;
    selectedIdRef.current = item.id;
    setSelectedId(item.id);
    setDraft(item.draft);
    setErrors(validate(item.draft));
    setRequestError('');
    setCompleted(item.result ? { result: item.result, request: item.request, hsInput: item.draft.hs_code_candidate } : null);
  }

  function toggleProduct(id) {
    setProducts((previous) => previous.map((item) => item.id === id ? { ...item, checked: !item.checked } : item));
  }

  function validateProduct(draft, id) {
    const invalid = validate(draft);
    if (products.some((item) => item.id !== id && item.draft.sku === draft.sku.trim())) {
      invalid.sku = '当前商品列表中 SKU 重复，请改为唯一 SKU';
    }
    return invalid;
  }

  function changeBatchDate(value) {
    setBatchDate(value);
    for (const item of products) revisionRef.current.set(item.id, (revisionRef.current.get(item.id) ?? 0) + 1);
    setProducts((previous) => previous.map((item) => {
      return { ...item, draft: { ...item.draft, as_of: value }, result: null, request: null, error: '', pending: false };
    }));
    if (selectedIdRef.current != null) {
      setDraft((previous) => ({ ...previous, as_of: value }));
      setCompleted(null);
    }
  }

  function loadDemo(market) {
    formRevision.current += 1;
    selectedIdRef.current = null;
    setSelectedId(null);
    setDraft(demoDraft(market));
    setErrors({});
    setRequestError('');
    setCompleted(null);
  }

  function change(name, value) {
    formRevision.current += 1;
    const next = { ...draft, [name]: value };
    setDraft(next);
    if (selectedId != null) {
      revisionRef.current.set(selectedId, (revisionRef.current.get(selectedId) ?? 0) + 1);
      const invalid = validateProduct(next, selectedId);
      setErrors(invalid);
      setProducts((previous) => previous.map((item) => item.id === selectedId ? {
        ...item, draft: next, importStatus: Object.keys(invalid).length ? 'NEEDS_INPUT' : 'READY',
        issues: [], result: null, request: null, error: '', pending: false,
      } : item));
    } else setErrors((previous) => ({ ...previous, [name]: undefined }));
    setRequestError('');
    setCompleted(null);
  }

  async function submit(event) {
    event.preventDefault();
    if (pending || calculationUnavailable) return;
    const invalid = validateProduct(draft, selectedId);
    setErrors(invalid);
    setRequestError('');
    setCompleted(null);
    if (Object.keys(invalid).length > 0) return;

    const request = buildRequest(draft);
    const submittedFormRevision = formRevision.current;
    const controller = new AbortController();
    calculationController.current = controller;
    const submittedId = selectedId;
    const revision = submittedId == null ? null : revisionRef.current.get(submittedId);
    if (submittedId != null) setProducts((previous) => previous.map((item) => item.id === submittedId ? {
      ...item, pending: true, result: null, request: null, error: '',
    } : item));
    setPending(true);
    try {
      const result = await calculateTrade(request, { signal: controller.signal });
      if (controller.signal.aborted) return;
      if (submittedId != null && revisionRef.current.get(submittedId) === revision) {
        setProducts((previous) => previous.map((item) => item.id === submittedId ? {
          ...item, result, request, error: '', pending: false,
        } : item));
      }
      if (formRevision.current === submittedFormRevision && selectedIdRef.current === submittedId &&
          (submittedId == null || revisionRef.current.get(submittedId) === revision)) {
        setCompleted({ result, request, hsInput: draft.hs_code_candidate });
      }
    } catch (error) {
      const fieldErrors = {};
      const messages = [];
      for (const issue of error.issues ?? []) {
        const path = issue.loc ?? [];
        const field = path.includes('taxable_value') ? `taxable_value_${path.at(-1)}` : path.at(-1);
        const code = validationReason(path.join('.'), issue.type, issue.msg);
        if (field && Object.hasOwn(EMPTY_DRAFT, field)) {
          fieldErrors[field] = code ? { code, detail: [issue.type, issue.msg].filter(Boolean).join(' · ') } : issue.msg;
        } else messages.push(issue.msg);
      }
      if (formRevision.current === submittedFormRevision && selectedIdRef.current === submittedId &&
          (submittedId == null || revisionRef.current.get(submittedId) === revision)) {
        setErrors(fieldErrors);
        if (messages.length > 0 || Object.keys(fieldErrors).length === 0) {
          setRequestError(messages.join(' · ') || error.message);
        }
      }
      if (submittedId != null && revisionRef.current.get(submittedId) === revision) {
        setProducts((previous) => previous.map((item) => item.id === submittedId ? {
          ...item, error: failureMessage(error), pending: false,
        } : item));
      }
    } finally {
      calculationController.current = null;
      setPending(false);
    }
  }

  async function calculateBatch() {
    if (batchPending || calculationUnavailable) return;
    const selected = products.filter((item) => item.checked);
    if (!selected.length) return;
    setBatchProgress({ completed: 0, total: selected.length });
    setBatchPending(true);
    const controller = new AbortController();
    batchController.current = controller;
    setProducts((previous) => previous.map((item) => item.checked ? { ...item, pending: true, error: '', result: null, request: null } : item));
    if (selected.some((item) => item.id === selectedIdRef.current)) setCompleted(null);
    let cursor = 0;
    async function worker() {
      while (cursor < selected.length && !controller.signal.aborted) {
        const item = selected[cursor++];
        const revision = revisionRef.current.get(item.id);
        const invalid = validateProduct(item.draft, item.id);
        let result = null;
        let request = null;
        let error = '';
        if (Object.keys(invalid).length) error = Object.entries(invalid).map(([field, issue]) =>
          `${field}: ${typeof issue === 'string' ? issue : issue.code}`).join(' · ');
        else {
          request = buildRequest(item.draft);
          try { result = await calculateTrade(request, { signal: controller.signal }); }
          catch (failure) { error = failureMessage(failure); }
        }
        if (controller.signal.aborted) continue;
        setBatchProgress((progress) => ({ ...progress, completed: progress.completed + 1 }));
        if (revisionRef.current.get(item.id) !== revision) continue;
        setProducts((previous) => previous.map((current) => current.id === item.id ? {
          ...current, result, request, error, pending: false,
        } : current));
        if (selectedIdRef.current === item.id) {
          setCompleted(result ? { result, request, hsInput: item.draft.hs_code_candidate } : null);
          setRequestError(error);
        }
      }
    }
    try { await Promise.all(Array.from({ length: Math.min(BATCH_CONCURRENCY, selected.length) }, worker)); }
    finally {
      batchController.current = null;
      setBatchPending(false);
      if (controller.signal.aborted) setProducts((previous) => previous.map((item) =>
        item.pending ? { ...item, pending: false, error: '批量请求已取消，可重新选择测算。' } : item));
    }
  }

  function field(name, label, props) {
    return <Field key={name} name={name} label={label} value={draft[name]} onChange={change} error={errors[name]} {...props} />;
  }

  const issueCount = Object.values(errors).filter(Boolean).length;

  return (
    <div className="trade-workbench">
      <header className="trade-heading trade-workspace-banner">
        <div className="workbench-intro">
          <div><p>HAVEN Trade AI</p><h1>商品工作台</h1><p>测算单件利润，核对政策依据。</p></div>
          <div className="workbench-readout">
            <small>{pending || completed?.result.status === 'COMPUTED' ? '测算状态' : '本页商品'}</small>
            <strong>{pending ? '测算中' : completed?.result.status === 'COMPUTED' ? '已完成' : products.length}</strong>
          </div>
        </div>
        {capabilities?.data?.policy_dataset === 'simulated' && (
          <p className="trade-notice">模拟演示。政策、日期与税率均为虚构。政策库版本 {capabilities.data.policy_dataset_version ?? '未记录'}。</p>
        )}
        {capabilities?.data && capabilities.data.policy_dataset !== 'simulated' && (
          <p className="trade-caption">政策库来源{capabilities.data.policy_dataset === 'curated' ? '已标记为策展数据' : '未注明'}。</p>
        )}
        {calculationUnavailable && (
          <p className="trade-notice">{capabilities.connection === 'offline' ? '后端连接中断，可继续编辑商品，恢复后再提交。' : '当前政策规则或快照存储不可用，暂时无法提交测算。'}</p>
        )}
      </header>

      {(issueCount > 0 || requestError) && <WorkbenchIssue count={issueCount} message={requestError} />}
      <nav className="workbench-modules" aria-label="商品工作台模块">
        <a href="#trade-calculation"><Calculator size={21} aria-hidden="true" /><span>商品测算</span></a>
        <a href="#trade-inventory"><Table2 size={21} aria-hidden="true" /><span>批量商品</span></a>
        <a href="#scenario-lab"><SlidersHorizontal size={21} aria-hidden="true" /><span>情景实验室</span></a>
        {capabilities?.data?.supported_features?.includes('product_workspace') && <a href="#trade-research"><FolderSearch size={21} aria-hidden="true" /><span>资料与分析</span></a>}
      </nav>

      <div id="trade-calculation" className="trade-columns">
        <div className="trade-stack">
          <section className="surface-card trade-card">
            <h2 className="section-title">单 SKU 测算{selectedId != null ? ` · ${draft.sku}` : ''}</h2>
            <form onSubmit={submit} noValidate aria-busy={pending}>
              <fieldset disabled={pending} className="trade-form">
                <legend className="sr-only">商品与测算条件</legend>
                <div className="flex flex-wrap gap-2">
                  <button type="button" className="trade-secondary" onClick={() => loadDemo('US')}>填入美国虚构样例</button>
                  <button type="button" className="trade-secondary" onClick={() => loadDemo('EU')}>填入德国虚构样例</button>
                </div>
                <p className="trade-caption">填入样例会替换当前表单。</p>
                <details className="workbench-details" aria-label="财务输入口径">
                  <summary>财务口径与测算边界</summary>
                  <p>本次按单件、单币种估算。请确认售价已扣除代收销售税；系统不自动拆税或换算汇率。</p>
                  <p>采购、包装、头程、尾程和税费分别计入。采购报价如已含物流或税款，请先拆分，避免重复扣减。</p>
                  <p>全部成本使用结算币种，不能将人民币采购额与美元售价直接混填。人民币代码为 CNY，美元为 USD，欧元为 EUR；修改币种代码不会换算金额。</p>
                  <p>已确认无费用时填 0。表单费率填 10 表示 10%，退货损失率按预期收入损失计算。</p>
                  <p>税费由规则计算。基准按所选日期生效规则，固定包裹费整笔计入一个单件。可抵扣进口 VAT 仍需考虑实际支付。</p>
                  <p>企业固定费用、所得税、融资汇兑、VAT 回收期和部分抵扣、包裹分摊及销量变化需另行评估。</p>
                </details>
                <div className="trade-fields">
                  {field('sku', 'SKU', { required: true })}
                  {field('description', '商品描述')}
                  {field('market', '目标市场', { options: markets, required: true })}
                  {field('origin', '原产地代码', { maxLength: 2, required: true })}
                  {draft.market === 'EU' && <>
                    {field('eu_member_state', '欧盟成员国', { options: euMembers, required: true })}
                    {field('import_vat_recoverable', '进口 VAT 抵扣', { options: vatOptions })}
                  </>}
                  {field('hs_code_candidate', 'HS 编码候选')}
                  {field('fulfillment_mode', '履约方式', { options: fulfillmentOptions, required: true })}
                  {field('sale_price', '单件售价', { inputMode: 'decimal', required: true, help: '单件销售收入，扣除代收销售税；平台佣金、广告和退货损失将在下方另扣。' })}
                  {field('currency', '结算币种', { placeholder: 'USD / EUR', maxLength: 3, required: true })}
                  {field('purchase_cost', '单件采购成本', { inputMode: 'decimal', required: true })}
                  {extraCosts.map(([name, label]) => field(name, label, { inputMode: 'decimal', required: true }))}
                  {field('taxable_value_amount', '计税价格', { inputMode: 'decimal', help: '独立的海关计税基础，不作为成本再次扣除；不能直接用售价或采购价替代。' })}
                  {field('taxable_value_currency', '计税币种', { maxLength: 3 })}
                  {percentFields.map(([name, label]) => field(name, label, { inputMode: 'decimal', required: true }))}
                  {field('as_of', '政策基准日期', { type: 'date', required: true })}
                </div>
                {!draft.hs_code_candidate.trim() && (
                  <p className="trade-notice">缺少 HS 编码时，政策匹配需人工复核。</p>
                )}
                <MagneticSubmit disabled={calculationUnavailable}>
                  {pending ? '正在测算…' : '测算贡献利润'}
                </MagneticSubmit>
              </fieldset>
              {pending && <button type="button" className="trade-secondary" onClick={() => calculationController.current?.abort()}>取消本次测算请求</button>}
              {requestError && <p className="trade-error mt-3" role="alert">本次测算未完成。请核对输入与后端连接后重新提交。{requestError}</p>}
            </form>
          </section>
          <div id="trade-inventory"><CsvImport unavailable={importUnavailable} onImported={receiveImport} /></div>
          <section className="surface-card trade-card" aria-label="SKU 商品列表">
            <h2 className="section-title">SKU 商品列表</h2>
            <p className="trade-caption">逐项独立测算。刷新页面会清空本次导入列表。</p>
            <label className="trade-field">
              <span>批量政策基准日期</span>
              <input type="date" value={batchDate} onChange={(event) => changeBatchDate(event.target.value)} />
            </label>
            {products.length === 0 ? <p className="trade-caption">导入 CSV 后，成功的商品会出现在这里。</p> : <>
              <div className="trade-sku-scroll">
                <table className="trade-sku-table">
                  <thead><tr><th>选择</th><th>SKU / 名称</th><th>原产地 → 市场</th><th>HS 编码</th><th>售价</th><th>导入状态</th><th>测算状态</th><th>单件贡献利润</th><th>贡献利润率</th><th>操作</th></tr></thead>
                  <tbody>{products.map((item) => {
                    const result = item.result;
                    const status = item.pending ? '测算中' : item.error ? '测算失败' : result ? CALCULATION_STATUS[result.status] ?? result.status : '未测算';
                    return <tr key={item.id}>
                      <td><input type="checkbox" aria-label={`选择 ${item.draft.sku}`} checked={item.checked} onChange={() => toggleProduct(item.id)} /></td>
                      <td><strong>{item.draft.sku}</strong><br />{item.draft.description || '未填写名称'}<br /><small>CSV 第 {item.sourceRow} 行</small></td>
                      <td>{item.draft.origin} → {item.draft.market === 'EU' ? `欧盟 ${item.draft.eu_member_state}` : item.draft.market}</td>
                      <td>{item.draft.hs_code_candidate || '未填写'}</td>
                      <td>{item.draft.currency} {item.draft.sale_price || '未填写'}</td>
                      <td>{item.importStatus === 'READY' ? '已导入' : '待补充输入'}{item.issues?.length ? `：${item.issues.map((issue) => issue.field).join('、')}` : ''}</td>
                      <td>{status}{item.error ? `：${item.error}` : result?.review_reasons?.length ? `：${result.review_reasons.join('、')}` : ''}</td>
                      <td>{result?.status === 'COMPUTED' ? formatMoney(result.profit?.contribution_profit) : '—'}</td>
                      <td>{result?.status === 'COMPUTED' ? formatRate(result.profit?.contribution_margin) : '—'}</td>
                      <td><button type="button" className="trade-secondary" onClick={() => selectProduct(item)}>查看 / 编辑</button></td>
                    </tr>;
                  })}</tbody>
                </table>
              </div>
              <button type="button" className="trade-primary" disabled={batchPending || calculationUnavailable || !products.some((item) => item.checked)} onClick={calculateBatch}>
                {batchPending ? '逐项测算中…' : `批量独立测算（已选 ${products.filter((item) => item.checked).length}）`}
              </button>
              {batchPending && <button type="button" className="trade-secondary" onClick={() => batchController.current?.abort()}>取消批量请求</button>}
              {batchPending && <WorkbenchPending label="已处理商品" {...batchProgress} />}
            </>}
          </section>
        </div>

        <div className="trade-stack" aria-live="polite">
          {completed ? (
            <>
              <ProfitImpactDashboard result={completed.result} sku={completed.request.product.sku} />
              {completed.result.evidence_pack?.policy_dataset?.source_kind === 'simulated' && capabilities?.data?.policy_dataset !== 'simulated' && (
                <p className="trade-notice">以下快照使用虚构的模拟政策。</p>
              )}
              <PolicyMatchPanel result={completed.result} hsCode={completed.hsInput} product={completed.request.product} />
              <EvidenceDownload pack={completed.result.evidence_pack} />
            </>
          ) : (
            <section className="surface-card trade-card">
              <h2 className="section-title">基准测算结果</h2>
              {pending ? <WorkbenchPending label="正在测算贡献利润" /> : <p className="trade-caption">提交测算后显示利润与税费明细。</p>}
            </section>
          )}
        </div>
      </div>
      <div id="scenario-lab" className="lab-zone">
      {completed?.result.status === 'COMPUTED' ? (
        <ScenarioLab
          product={completed.request.product}
          baselineAsOf={completed.request.as_of}
        />
      ) : <section className="lab-empty">
        <div><h2>情景实验室</h2><p>先完成一个 SKU 的基准测算，再调整税率、物流成本和涨价幅度，比较各方案的贡献利润。</p></div>
        <a href="#trade-calculation" className="trade-secondary">前往基准测算 ↑</a>
      </section>}
      </div>
      {capabilities?.data?.supported_features?.includes('product_workspace') && <div id="trade-research" className="trade-stack">
      <WorkspaceAccess>{(workspaceUser) => <>
      <SavedProducts readOnly={workspaceUser?.role === 'viewer'}
        getRequest={() => {
          const invalid = validate(draft);
          setErrors(invalid);
          return Object.keys(invalid).length ? null : buildRequest(draft);
        }}
        onEdit={(product) => {
          formRevision.current += 1;
          calculationController.current?.abort();
          selectedIdRef.current = null;
          setSelectedId(null);
          setDraft(importedDraft(product, draft.as_of || IMPORT_DATE));
          setCompleted(null);
          setErrors({});
        }}
      />
      <PolicySearchPanel user={workspaceUser} />
      <TradeAiPanel
        requestKey={JSON.stringify(draft)} getRequest={() => {
          const invalid = validate(draft); setErrors(invalid);
          return Object.keys(invalid).length ? null : buildRequest(draft);
        }}
      />
      <OfficialPolicyData
        requestKey={JSON.stringify(draft)}
        getRequest={() => {
          const invalid = validate(draft);
          setErrors(invalid);
          return Object.keys(invalid).length ? null : buildRequest(draft);
        }}
      />
      </>}</WorkspaceAccess>
      </div>}
    </div>
  );
}
