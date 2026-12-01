'use client';

import { useEffect, useRef, useState } from 'react';
import { ArrowUpRight, Globe2, Search } from 'lucide-react';
import { WorkbenchPending } from './WorkbenchFeedback';
import { workspaceRequest } from '../../../services/tradeApi';

const EXAMPLE = 'site:hts.usitc.gov HTSUS 8544.42 USB cables. 请找美国国际贸易委员会的税则原文入口，并引用 USITC 页面。';

export default function PolicySearchPanel({ user }) {
  const [query, setQuery] = useState('');
  const [result, setResult] = useState(null);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const active = useRef(null);
  const canSearch = ['admin', 'reviewer'].includes(user?.role);
  useEffect(() => () => active.current?.abort(), []);

  async function submit(event) {
    event.preventDefault();
    const text = query.trim();
    if (active.current || !canSearch || text.length < 3) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setMessage('');
    setResult(null);
    try {
      const data = await workspaceRequest('/trade-ai/policy-search', {
        method: 'POST', body: { query: text }, signal: controller.signal,
      });
      if (!controller.signal.aborted) setResult(data);
    } catch (error) {
      if (!controller.signal.aborted) setMessage(error.message);
    } finally {
      if (active.current === controller) {
        active.current = null;
        if (!controller.signal.aborted) setBusy(false);
      }
    }
  }

  function cancel() {
    active.current?.abort();
    active.current = null;
    setBusy(false);
    setMessage('已停止等待。');
  }

  return <section id="trade-policy-search" className="surface-card trade-card trade-search" aria-labelledby="trade-search-title">
    <header className="trade-search-masthead">
      <span className="trade-search-icon" aria-hidden="true"><Globe2 size={22} /></span>
      <div>
        <h2 id="trade-search-title" className="section-title">联网查资料</h2>
        <p className="trade-caption">从公开网页查找政策原文，打开来源核对适用条件和生效日期。</p>
      </div>
    </header>
    <form className="trade-stack" onSubmit={submit} aria-busy={busy}>
      <label className="trade-field">搜索问题
        <textarea className="trade-search-input" rows={3} required minLength={3} maxLength={500}
          value={query} disabled={!canSearch || busy} placeholder="输入市场、商品与要核对的政策"
          onChange={(event) => { setQuery(event.target.value); setResult(null); setMessage(''); }} />
      </label>
      <p className="trade-caption">搜索问题会发送给豆包。请使用公开资料和非敏感商品描述。</p>
      <div className="trade-search-actions">
        <button className="trade-primary" disabled={!canSearch || busy || query.trim().length < 3}>
          <Search size={16} aria-hidden="true" />{busy ? '正在搜索…' : '搜索公开资料'}
        </button>
        <button type="button" className="trade-secondary" disabled={!canSearch || busy} onClick={() => {
          setQuery(EXAMPLE); setResult(null); setMessage('');
        }}>填入 USB 线材示例</button>
        {busy && <button type="button" className="trade-secondary" onClick={cancel}>取消等待</button>}
      </div>
    </form>
    {!canSearch && <p className="trade-caption">管理员和审核员可发起搜索。</p>}
    {busy && <WorkbenchPending label="正在查找公开来源" />}
    {message && <p role="alert" className="trade-notice">{message}</p>}
    {result && <div className="trade-search-results" aria-live="polite">
      <h3>{result.sources.length ? `待核验来源（${result.sources.length}）` : '暂无可核验来源'}</h3>
      {result.sources.length ? <ul>{result.sources.map((source) => <li key={source.url}>
        <a href={source.url} target="_blank" rel="noopener noreferrer">
          <span><strong>{source.title}</strong><small>{source.domain}{source.domain.endsWith('.gov') ? ' · 美国政府站点' : ''}</small></span>
          <ArrowUpRight size={17} aria-label="在新标签页打开" />
        </a>
      </li>)}</ul> : <p className="trade-caption">{result.searched ? '本次搜索未返回来源链接，可尝试补充市场或商品关键词。' : '本次请求未执行联网搜索。'}</p>}
      {result.sources.length > 0 && <p className="trade-caption">请人工核验。来源链接不会写入政策库或用于税费测算。</p>}
    </div>}
  </section>;
}
