'use client';

import { useEffect, useRef, useState } from 'react';
import { workspaceRequest } from '../../../services/tradeApi';

const AI_BASE = { deployment: '', ark: 'https://ark.cn-beijing.volces.com/api/v3', deepseek: 'https://api.deepseek.com' };
function draft(value) {
  return {
    ai: { provider: 'deployment', base_url: '', model: '', ...value?.ai, api_key: '' },
    search: { provider: 'deployment', base_url: 'https://api.firecrawl.dev/v2', ...value?.search, api_key: '' },
  };
}

export default function ProviderSettings() {
  const [form, setForm] = useState(() => draft());
  const [saved, setSaved] = useState(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [loadError, setLoadError] = useState('');
  const generation = useRef(0);
  const mounted = useRef(false);
  const loadedUser = useRef(null);

  useEffect(() => {
    mounted.current = true;
    let controller;
    async function load() {
      controller?.abort(); controller = new AbortController();
      const current = ++generation.current;
      setSaved(null); setForm(draft()); setBusy(false); setMessage(''); setLoadError('');
      try {
        const value = await workspaceRequest('/provider-config', { signal: controller.signal });
        if (!mounted.current || current !== generation.current) return;
        loadedUser.current = current;
        setSaved(value); setForm(draft(value));
      } catch (error) {
        if (!mounted.current || current !== generation.current) return;
        setLoadError([401, 403, 503].includes(error.status)
          ? '请先在商品工作台登录已启用账号的持久工作区，再配置个人 AI 与搜索服务。'
          : '个人配置加载失败，请检查工作区连接后重试。');
      }
    }
    load();
    window.addEventListener('haven-session-changed', load);
    return () => { mounted.current = false; controller?.abort(); window.removeEventListener('haven-session-changed', load); };
  }, []);

  function edit(channel, field, value) {
    setForm(previous => ({ ...previous, [channel]: { ...previous[channel], [field]: value,
      ...(field === 'provider' ? { api_key: '', ...(channel === 'ai' ? { base_url: AI_BASE[value], model: value === 'deepseek' ? 'deepseek-chat' : '' } : {}) } : {}) } }));
    setMessage('');
  }

  function payload() {
    return Object.fromEntries(['ai', 'search'].map(channel => [channel, {
      provider: form[channel].provider, base_url: form[channel].base_url,
      ...(channel === 'ai' ? { model: form.ai.model } : {}), api_key: form[channel].api_key || null,
    }]));
  }

  async function action(kind) {
    const current = generation.current;
    if (loadedUser.current !== current) return;
    setBusy(true); setMessage('');
    try {
      const value = kind === 'reset'
        ? await workspaceRequest('/provider-config', { method: 'DELETE' })
        : kind === 'save'
          ? await workspaceRequest('/provider-config', { method: 'PUT', body: payload() })
          : await workspaceRequest('/provider-config/test', { method: 'POST', body: { ...payload(), channel: kind } });
      if (!mounted.current || generation.current !== current) return;
      if (['save', 'reset'].includes(kind)) { setSaved(value); setForm(draft(value)); }
      setMessage(kind === 'save' ? '个人配置已保存。' : kind === 'reset' ? '已恢复部署默认配置。' : '连接测试通过。');
    } catch (error) {
      if (mounted.current && generation.current === current) setMessage(error.message || '操作未完成，请检查配置。');
    } finally {
      if (mounted.current && generation.current === current) setBusy(false);
    }
  }

  return <div className="mt-8 border-t border-border pt-6" aria-label="AI 与搜索配置">
    <h3 className="text-lg font-semibold">AI 与搜索配置</h3>
    <p className="mt-2 text-sm text-muted-foreground">用于当前账号的商品与政策分析、政策资料搜索。市场洞察仍使用部署配置。</p>
    {loadError ? <p role="status" className="mt-3 text-sm">{loadError}</p> : !saved ? <p role="status">正在读取个人配置…</p> : <>
      <p className="my-3 text-sm text-muted-foreground">{saved.personal ? '当前使用个人配置。' : '当前使用部署默认配置。'}已保存的密钥不会回显；留空可保留同一服务商和接口的密钥。</p>
      <fieldset disabled={busy || !saved.editable} className="grid gap-5 md:grid-cols-2">
        <div className="space-y-3">
          <label className="trade-field"><span>AI 服务商</span><select value={form.ai.provider} onChange={e => edit('ai', 'provider', e.target.value)}>
            <option value="deployment">使用部署默认</option><option value="ark">火山方舟</option><option value="deepseek">DeepSeek</option>
          </select></label>
          {form.ai.provider !== 'deployment' && <>
            <label className="trade-field"><span>AI 接口地址</span><input value={form.ai.base_url} maxLength={300} onChange={e => edit('ai', 'base_url', e.target.value)} /></label>
            <label className="trade-field"><span>模型名称或接入点</span><input value={form.ai.model} maxLength={120} onChange={e => edit('ai', 'model', e.target.value)} /></label>
            <label className="trade-field"><span>AI API Key</span><input type="password" autoComplete="new-password" value={form.ai.api_key} maxLength={1024} placeholder={saved.ai.key_configured ? '已保存，留空保留' : '填写个人密钥'} onChange={e => edit('ai', 'api_key', e.target.value)} /></label>
          </>}
          <button type="button" className="trade-secondary" onClick={() => action('ai')}>测试 AI 连接</button>
        </div>
        <div className="space-y-3">
          <label className="trade-field"><span>搜索服务商</span><select value={form.search.provider} onChange={e => edit('search', 'provider', e.target.value)}>
            <option value="deployment">使用部署默认</option><option value="disabled">关闭个人搜索</option><option value="ark">方舟联网搜索</option><option value="firecrawl">Firecrawl</option>
          </select></label>
          {form.search.provider === 'firecrawl' && <>
            <label className="trade-field"><span>搜索接口地址</span><input value={form.search.base_url} readOnly /></label>
            <label className="trade-field"><span>搜索 API Key</span><input type="password" autoComplete="new-password" value={form.search.api_key} maxLength={1024} placeholder={saved.search.key_configured ? '已保存，留空保留' : '填写个人搜索密钥'} onChange={e => edit('search', 'api_key', e.target.value)} /></label>
          </>}
          {form.search.provider === 'ark' && <p className="text-sm text-muted-foreground">使用左侧方舟模型与密钥，请确认模型开通联网搜索。</p>}
          <button type="button" className="trade-secondary" disabled={form.search.provider === 'disabled'} onClick={() => action('search')}>测试搜索连接</button>
        </div>
      </fieldset>
      <p className="mt-4 text-sm text-muted-foreground">测试会实际调用所选服务，可能消耗额度。保存配置本身不发起模型或搜索调用。</p>
      <div className="mt-4 flex flex-wrap gap-2">
        <button type="button" className="trade-primary" disabled={busy || !saved.editable} onClick={() => action('save')}>保存个人配置</button>
        <button type="button" className="trade-secondary" disabled={busy || !saved.editable} onClick={() => action('reset')}>恢复部署默认配置</button>
      </div>
      {message && <p role="status" className="mt-3 text-sm">{message}</p>}
    </>}
  </div>;
}
