'use client';

import { useEffect, useId, useRef, useState } from 'react';
import { simulateTradeScenarios, workspaceRequest } from '../../../services/tradeApi';
import { CALCULATION_STATUS, formatMoney, formatRate, fractionFromPercent, reviewLabel } from '../../../types/trade';
import { featureUnavailable, useCapabilities } from '../../../contexts/CapabilitiesContext';
import TwoPeriodLab from './TwoPeriodLab';
import ReviewReason from './ReviewReason';
import DecisionActions from './DecisionActions';
import EvidenceDownload from './EvidenceDownload';
import PolicyCoverage from './PolicyCoverage';
import { MagneticSubmit } from './WorkbenchFeedback';

const MODES = {
  FULL: '新增税费全额加价',
  PARTIAL: '新增税费部分加价（50%）',
  ABSORB: '卖家自行承担新增税费',
};

function salesDecline(outcome, baseline) {
  if (baseline || outcome.status !== 'COMPUTED') return '—';
  if (outcome.max_sales_volume_decline != null) return formatRate(outcome.max_sales_volume_decline);
  if (outcome.sales_volume_decline_reason === 'MINIMUM_VOLUME_DECLINE_REQUIRED') return '需先降低销量以缩小亏损';
  return '销量持平时已低于基准';
}

function ScenarioComparison({ response, persisted }) {
  const { comparison } = response;
  const headingId = useId();
  const columns = [
    { id: 'baseline', name: '基准', outcome: comparison.baseline },
    ...comparison.scenarios.map((outcome) => ({ id: outcome.mode, name: MODES[outcome.mode], outcome })),
    ...(comparison.preserve_contribution ? [{ id: 'preserve', name: '维持原贡献利润', outcome: comparison.preserve_contribution }] : []),
    { id: 'target', name: '目标利润率售价', outcome: comparison.target_margin },
  ];

  const rows = [
    ['结果状态', (outcome) => CALCULATION_STATUS[outcome.status] ?? outcome.status],
    ['求价或复核说明', (outcome) => outcome.reason ? `${reviewLabel(outcome.reason)}（${outcome.reason}）` : '—'],
    ['原始售价', () => formatMoney(comparison.baseline.profit?.revenue)],
    ['新增计入成本税费（负数为减少）', (outcome, column) => column.id === 'baseline' ? '—' : formatMoney(comparison.additional_tax_per_unit)],
    ['售价调整额', (outcome) => formatMoney(outcome.changes?.price_adjustment)],
    ['调整后售价', (outcome) => formatMoney(outcome.profit?.revenue)],
    ['原单件贡献利润', () => formatMoney(comparison.baseline.profit?.contribution_profit)],
    ['调整后单件贡献利润', (outcome) => formatMoney(outcome.profit?.contribution_profit)],
    ['单件贡献利润变化额', (outcome) => formatMoney(outcome.changes?.contribution_change)],
    ['单件贡献利润变化百分比', (outcome) => outcome.changes?.contribution_change_reason === 'NONPOSITIVE_BASELINE_CONTRIBUTION' ? '原贡献为零或负数，仅比较变化额' : formatRate(outcome.changes?.contribution_change_rate)],
    ['贡献利润率', (outcome) => formatRate(outcome.profit?.contribution_margin)],
    ['参考销量下月贡献利润', (outcome) => formatMoney(outcome.monthly_contribution_at_reference_volume)],
    ['维持基准贡献的销量下降阈值', (outcome, column) => salesDecline(outcome, column.id === 'baseline')],
    ['相对基准的单件贡献利润损失', (outcome) => formatMoney(outcome.unrecovered_unit_contribution)],
  ];

  return (
    <div className="trade-stack">
      <div>
        <h3 id={headingId} className="text-lg font-semibold">情景测算对比</h3>
        <p className="trade-caption">参考销量只用于计算月贡献，销量下降阈值用于敏感性分析。</p>
        <p className="trade-caption">变化额 = 调整后 − 原值；原贡献大于零时，变化百分比 = 变化额 ÷ 原贡献。利润率显示两位百分数，严格约束使用后端原始金额与费率。</p>
        <p className="trade-caption">该价格仅表示在当前模型假设下维持原单件贡献利润所需的售价。按分币网格求使贡献至少达到原水平的最低价，舍入可能留下少量盈余；不是市场最优价或推荐成交价，不预测销量。</p>
        {comparison.additional_tax_per_unit != null && (
          <p className="trade-caption">单件计入贡献利润的税费变化 {formatMoney(comparison.additional_tax_per_unit)}</p>
        )}
      </div>
      <div className="overflow-x-auto rounded-xl border border-border focus-visible:outline focus-visible:outline-2" role="region" aria-label="可横向滚动的情景对比" tabIndex={0}>
        <table aria-labelledby={headingId} className="w-full min-w-[36rem] text-left text-sm">
          <thead className="bg-accent">
            <tr>
              <th scope="col" className="p-3">指标</th>
              {columns.map(({ id, name }) => <th key={id} scope="col" className="p-3">{name}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, value]) => (
              <tr key={label} className="border-t border-border align-top">
                <th scope="row" className="p-3 font-medium">{label}</th>
                {columns.map((column) => (
                  <td key={column.id} className="numeric p-3">{value(column.outcome, column)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {response.review_reasons.length > 0 && (
        <ul className="trade-notice" aria-label="情景复核原因">
          {response.review_reasons.map((reason) => <li key={reason}><ReviewReason code={reason} /></li>)}
        </ul>
      )}
      <DecisionActions actions={response.actions} />
      <PolicyCoverage coverage={comparison.baseline.tax?.coverage} label="基准日期政策覆盖" />
      <PolicyCoverage coverage={comparison.scenarios[0]?.tax?.coverage ?? comparison.target_margin.tax?.coverage} label="情景日期政策覆盖" />
      <EvidenceDownload pack={response.evidence_pack} workspace={persisted} />
    </div>
  );
}

export default function ScenarioLab({ product, baselineAsOf, productReference, onSaved }) {
  const unavailable = featureUnavailable(useCapabilities(), 'scenario_comparison');
  const headingId = useId();
  const [modes, setModes] = useState(Object.keys(MODES));
  const [response, setResponse] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const active = useRef(null);
  const contextKey = JSON.stringify([product, baselineAsOf, productReference]);

  useEffect(() => {
    setResponse(null); setError(''); setPending(false);
    return () => { const old = active.current; active.current = null; old?.abort(); };
  }, [contextKey]);

  function clearResults() {
    if (active.current) { const old = active.current; active.current = null; old.abort(); setPending(false); }
    setResponse(null);
    setError('');
  }

  function toggleMode(mode) {
    setModes((previous) => previous.includes(mode)
      ? previous.filter((item) => item !== mode)
      : Object.keys(MODES).filter((item) => item === mode || previous.includes(item)));
  }

  async function submit(event) {
    event.preventDefault();
    if (active.current || unavailable) return;
    clearResults();
    if (modes.length === 0) {
      setError('请至少选择一种税费转嫁方式。');
      return;
    }
    const form = new FormData(event.currentTarget);
    const dutyRate = form.get('duty_rate');
    const firstMile = form.get('first_mile');
    const lastMile = form.get('last_mile');
    const minMargin = form.get('min_contribution_margin');
    const maxIncrease = form.get('max_price_increase');
    const decimal = /^(?:\d+(?:\.\d*)?|\.\d+)$/;
    if ([dutyRate, minMargin, maxIncrease].some((value) => value && !decimal.test(value))) {
      setError('百分比请填写普通小数。');
      return;
    }
    const controller = new AbortController();
    active.current = controller;
    setPending(true);
    try {
      const request = {
        product,
        baseline_as_of: baselineAsOf,
        scenario_as_of: form.get('scenario_as_of'),
        include_announced: form.has('include_announced'),
        baseline_monthly_volume: form.get('baseline_monthly_volume') || null,
        modes,
        constraints: {
          max_price_increase: fractionFromPercent(maxIncrease),
          min_contribution_margin: minMargin ? fractionFromPercent(minMargin) : null,
        },
        adjustments: {
          duty_rate: dutyRate ? fractionFromPercent(dutyRate) : null,
          first_mile: firstMile || null,
          last_mile: lastMile || null,
        },
      };
      let result;
      if (productReference) {
        const parameters = { ...request };
        delete parameters.product;
        result = await workspaceRequest(`/products/${productReference.product_id}/scenarios`, {
          method: 'POST', body: { product_version_id: productReference.product_version_id, parameters },
          signal: controller.signal,
        });
      } else result = await simulateTradeScenarios(request, { signal: controller.signal });
      if (active.current !== controller || controller.signal.aborted) return;
      setResponse(result);
      onSaved?.();
    } catch (failure) {
      if (active.current === controller) setError(failure.issues?.map(({ msg }) => msg).join(' · ') || failure.message);
    } finally {
      if (active.current === controller) { active.current = null; setPending(false); }
    }
  }

  return (
    <section aria-labelledby={headingId} className="surface-card trade-card scenario-studio">
      <header>
        <h2 id={headingId} className="section-title">情景实验室</h2>
        <p className="trade-caption">SKU {product.sku} · 基准日期 <time dateTime={baselineAsOf}>{baselineAsOf}</time>（已生效政策）</p>
        <p className="trade-caption">新增税费全额加价按新增计入成本税费的 100% 加价，部分加价按 50%，卖家自行承担则维持原价。涨价也会增加平台、广告与退货费用，因此全额加价不保证单件贡献利润不下降。税费减少或仅物流变化不会使这三种预设自动调价。</p>
        <p className="trade-caption">完成下方情景测算后，可编辑两期 A/B 价格与配货方案。另计算「维持原贡献利润」及「目标利润率售价」。沿用情景成本、税费和费率，计税价格保持固定；调价后的实际计税价格是否仍适用需复核。</p>
      </header>
      {response && <TwoPeriodLab comparison={response.comparison} product={product} />}
      <form onSubmit={submit} onChange={clearResults} aria-busy={pending}>
        <fieldset disabled={pending} className="grid gap-4">
          <legend className="sr-only">情景输入</legend>
          <fieldset className="rounded-xl border border-border px-3 pb-3">
            <legend className="px-1 text-sm font-medium">税费转嫁方式</legend>
            <div className="flex flex-wrap gap-x-5 gap-y-2 pt-1">
              {Object.entries(MODES).map(([mode, label]) => (
                <label key={mode} className="trade-checkbox">
                  <input type="checkbox" checked={modes.includes(mode)} onChange={() => toggleMode(mode)} />
                  {label}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="trade-fields">
            <label className="trade-field">
              情景政策日期
              <input type="date" name="scenario_as_of" defaultValue={baselineAsOf} required />
            </label>
            <label className="trade-field">
              参考月销量（件）
              <input type="number" name="baseline_monthly_volume" min="1" step="1" />
            </label>
            <label className="trade-field">
              最高允许涨价 (%)
              <input type="number" name="max_price_increase" min="0" step="any" required />
            </label>
            <label className="trade-field">
              最低贡献利润率 (%)
              <input type="number" name="min_contribution_margin" min="0" max="100" step="any" />
            </label>
          </div>
          <label className="trade-checkbox">
            <input type="checkbox" name="include_announced" />
            情景纳入已公布待生效的政策
          </label>
          <fieldset className="rounded-xl border border-border px-3 pb-3">
            <legend className="px-1 text-sm font-medium">自定义情景假设</legend>
            <p className="trade-caption mb-3">留空沿用情景政策税率和商品物流成本。自定义税率须有匹配的从价关税规则。</p>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <label className="trade-field">
                假设从价关税税率 (%)
                <input type="number" name="duty_rate" min="0" max="99999999.9999" step="0.0001" />
              </label>
              <label className="trade-field">
                情景单件头程物流 ({product.currency})
                <input type="number" name="first_mile" min="0" max="9999999999.99" step="0.01" placeholder={product.first_mile} />
              </label>
              <label className="trade-field">
                情景单件尾程配送 ({product.currency})
                <input type="number" name="last_mile" min="0" max="9999999999.99" step="0.01" placeholder={product.last_mile} />
              </label>
            </div>
          </fieldset>
          <MagneticSubmit disabled={unavailable}>重新测算</MagneticSubmit>
        </fieldset>
      </form>
      {pending && <button type="button" className="trade-secondary" onClick={() => active.current?.abort()}>取消情景请求</button>}
      {pending && <p role="status" className="trade-caption">正在重新测算…</p>}
      {error && <p role="alert" className="trade-error">{error}</p>}
      {response && <div className="lab-result"><ScenarioComparison response={response} persisted={Boolean(productReference)} /></div>}
    </section>
  );
}
