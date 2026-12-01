'use client';
import { useMemo, useState } from 'react';
import { cents, costBasis, simulate, sweep } from '../../../lib/twoPeriod';

const fields = { price: '售价', demand: '预计需求', arrivals: '到货量' };
const names = ['A', 'B'];
const money = n => (n / 100).toFixed(2);
const display = (field, n) => field === 'price' ? money(n) : n;

function PlanInput({ label, ariaLabel, field, value, onEdit }) {
  const [draft, setDraft] = useState(null);
  return <label>{label}<input aria-label={ariaLabel} type="number"
    min={field === 'price' ? 0.01 : 0} max="1000000" step={field === 'price' ? 0.01 : 1}
    value={draft ?? display(field,value)} onChange={event => {
      const input = event.target;
      setDraft(input.value);
      if (input.value && input.validity.valid) onEdit(field === 'price' ? cents(input.value) : Number(input.value));
    }} onBlur={() => setDraft(null)} /></label>;
}

export default function TwoPeriodLab({ comparison, product }) {
  const base = comparison.baseline;
  const next = comparison.scenarios.find(row => row.status === 'COMPUTED');
  if (!next || base.status !== 'COMPUTED' || !base.profit?.contribution_profit || !next.profit?.contribution_profit) return null;
  return <Editor first={base.profit} second={next.profit} product={product} />;
}

function Editor({ first, second, product }) {
  const [plans, setPlans] = useState(() => names.map(() => [first, second].map(p => ({
    price: cents(p.revenue.amount), demand: 100, arrivals: 100,
  }))));
  const [opening, setOpening] = useState(0);
  const [active, setActive] = useState(1);
  const [period, setPeriod] = useState(1);
  const [field, setField] = useState('demand');
  const [probe, setProbe] = useState(null);
  const seed = plans[active][period][field];
  const radius = field === 'price' ? 2500 : Math.min(5000, Math.max(100, seed));
  const lo = Math.max(field === 'price' ? 1 : 0, seed - radius);
  const hi = Math.min(field === 'price' ? 100000000 : 1000000, seed + radius);
  const x = probe ?? seed;
  const calculate = useMemo(() => {
    const basis = [first, second].map(p => costBasis(p, product));
    return plan => simulate(plan, opening, basis, cents(product.purchase_cost ?? 0));
  }, [first, second, product, opening]);
  const target = calculate(plans[1-active]).total;
  const curve = useMemo(() => sweep(plans[active], period, field, lo, hi, calculate, target),
    [plans, active, period, field, lo, hi, calculate, target]);
  const results = plans.map((plan, index) => calculate(index !== active ? plan :
    plan.map((row, t) => t === period ? { ...row, [field]: x } : row)));
  const low = Math.min(target, ...curve.points.map(p => p.y));
  const high = Math.max(target, ...curve.points.map(p => p.y));
  const px = v => 12 + (v-lo)/(hi-lo)*676;
  const py = v => high === low ? 82 : 150-(v-low)/(high-low)*136;
  const stride = Math.ceil(curve.points.length/350);
  const line = curve.points.filter((_,i) => i%stride===0 || i===curve.points.length-1).map(p => px(p.x)+','+py(p.y)).join(' ');
  function edit(i,t,key,value) {
    if (!Number.isFinite(value)) return;
    setProbe(null);
    setPlans(old => old.map((p,j) => j!==i ? p : p.map((r,k) => k!==t ? r : { ...r,[key]:value })));
  }
  const reason = results[active].periods[period];
  return <section className="two-period trade-stack"><header><h3>两期价格与配货推演</h3>
    <p>第一期沿用基准成本，第二期沿用情景成本。计税价格固定，逐件重算售价关联费用。每期默认需求和到货各 100 件，可自行修改。金额单位 {product.currency}。</p></header>
    <label>共同期初库存（件） <input type="number" min="0" max="1000000" value={opening} onChange={e=>{if(e.target.validity.valid){setOpening(Number(e.target.value));setProbe(null);}}}/></label>
    <div className="two-plans">{plans.map((plan,i)=><article key={i}><h4>方案 {names[i]}</h4>
      {plan.map((row,t)=><fieldset key={t}><legend>第 {t+1} 期</legend><div className="two-inputs">{Object.entries(fields).map(([key,label])=><PlanInput key={key}
        label={label} ariaLabel={names[i]+' 第'+(t+1)+'期 '+label} field={key} value={row[key]} onEdit={v=>edit(i,t,key,v)}/>)}</div>
        <p>售出 {results[i].periods[t].sold} 件 · 缺货 {results[i].periods[t].lost} 件 · 余货 {results[i].periods[t].stock} 件</p>
        <p>贡献利润 {money(results[i].periods[t].profit)} · 库存占用 {money(results[i].periods[t].capital)}</p></fieldset>)}
      <strong>两期总贡献 {money(results[i].total)}</strong></article>)}</div>
    <h4>单变量敏感性分析</h4><div className="two-inputs">{[[active,setActive,names,'调整方案'],[period,setPeriod,['第一期','第二期'],'调整时期'],[field,setField,Object.values(fields),'调整变量']].map(([v,set,opts,label])=><label key={label}>{label}<select value={v} onChange={e=>{set(label==='调整变量'?e.target.value:Number(e.target.value));setProbe(null);}}>{opts.map((opt,i)=><option key={opt} value={label==='调整变量'?Object.keys(fields)[i]:i}>{opt}</option>)}</select></label>)}</div>
    <p>方案 {names[active]} 为实线，方案 {names[1-active]} 固定为虚线。横轴为{fields[field]}，纵轴为两期总贡献（{product.currency}）。</p>
    <svg viewBox="0 0 700 165" role="img" aria-label="两套方案的总贡献曲线">
      <line x1="12" x2="688" y1={py(target)} y2={py(target)} stroke="#93679d" strokeWidth="3" strokeDasharray="7 5"/>
      <polyline points={line} fill="none" stroke="#287565" strokeWidth="3"/>
      {curve.crossings.slice(0,12).map(p=><circle key={p.x} cx={px(p.x)} cy={py(p.y)} r="5" fill="#93679d"/>)}
      <circle cx={px(x)} cy={py(results[active].total)} r="5" fill="#287565"/></svg>
    <label>{fields[field]} · {display(field,x)} <input aria-label="推演变量" type="range" min={lo} max={hi} value={x} onChange={e=>setProbe(Number(e.target.value))}/></label>
    <p>扫描区间 {display(field,lo)} 至 {display(field,hi)} · 总贡献范围 {money(low)} 至 {money(high)}</p>
    <p aria-live="polite">{low === high ? '整个扫描区间内，两套方案的总贡献相同。' : curve.crossings.length ? '追平或跨越基准的刻度：'+curve.crossings.slice(0,5).map(p=>display(field,p.x)).join('、') :
      curve.best < target ? '区间内无法追平，最高总贡献仍差 '+money(target-curve.best)+'。' : '整个区间均达到或超过对照方案。'}
      {' '}当前单件贡献 {money(reason.unit)}，实际售出 {reason.sold} 件。{reason.lost>0?'库存限制了销量。':reason.stock>0?'需求限制了销量，尚有余货。':'需求与可供库存相等。'}</p>
    {field === 'demand' && curve.best < target && hi >= reason.sold + reason.stock &&
      <p>本期最多可售 {reason.sold + reason.stock} 件。超过库存上限后，增加需求不会增加总贡献。</p>}
    {probe!==null && <button type="button" className="trade-secondary" onClick={()=>edit(active,period,field,x)}>将当前刻度写入方案 {names[active]}</button>}
  </section>;
}
