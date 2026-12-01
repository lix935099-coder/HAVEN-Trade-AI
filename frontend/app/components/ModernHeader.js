'use client';

import { Activity, Wifi } from 'lucide-react';
import ThemeToggle from './ThemeToggle';
import { useCapabilities } from '../../contexts/CapabilitiesContext';

const BACKEND_LABELS = {
  online: '后端在线',
  offline: '后端离线或连接失败',
  unknown_features: '后端已响应，功能状态未知',
};

const DB_LABELS = {
  connected: '数据库已连接',
  unavailable: '数据库连接不可用',
  not_configured: '数据库未配置',
};

const FEATURE_LABELS = {
  product_import: 'CSV 导入', trade_calculation: '商品测算', scenario_comparison: '情景比较',
  evidence_export: '证据导出', market_insight: 'AI 市场洞察', session_history: '历史会话',
};

function featureNames(items) {
  return items.map((name) => FEATURE_LABELS[name] ?? name).join('、') || '无';
}

export function aiLabel(data) {
  if (!data) return 'AI 状态未知';
  if (!data.ai_configured) return 'AI 未配置，市场洞察不可用';
  if (data.ai_available === null) return 'AI 已配置，连接待验证';
  return data.ai_available ? 'AI 最近一次请求成功' : 'AI 最近一次请求失败';
}

export default function ModernHeader({ isGenerating, recoveryMode = 'idle' }) {
  const capabilities = useCapabilities();
  const data = capabilities?.data;
  const isRecovering = recoveryMode === 'recovering';
  const isTimeout = recoveryMode === 'timeout';

  return (
    <header className="sticky top-0 z-20 border-b border-border bg-background/85 px-4 py-3 backdrop-blur-sm md:px-6">
      <div className="mx-auto flex w-full max-w-6xl items-center justify-between">
        <div className="relative flex min-w-0 flex-wrap items-center gap-2">
          <span className={`status-pill ${data ? 'text-emerald-700 dark:text-emerald-400' : 'text-amber-700 dark:text-amber-400'}`} role="status">
            <Wifi size={12} aria-hidden="true" />
            {BACKEND_LABELS[capabilities?.connection] ?? '正在检查后端'}
          </span>
          <span className="text-xs text-muted-foreground">{aiLabel(data)}</span>
          <details className="text-xs">
            <summary className="cursor-pointer">功能状态</summary>
            <div className="absolute left-0 z-30 mt-2 grid w-56 max-w-[75vw] gap-2 rounded-xl border border-border bg-card p-3 shadow-lg">
              {data ? <>
                <p>{data.application_mode === 'demo' ? '模拟演示' : '标准模式'} · {data.storage_type === 'memory' ? '内存存储' : 'PostgreSQL 存储'}</p>
                <p>{DB_LABELS[data.database_status] ?? '数据库状态未知'}</p>
                <p>可用功能　{featureNames(data.supported_features)}</p>
                <p>不可用功能　{featureNames(data.unavailable_features)}</p>
                {data.unverified_features?.length > 0 && <p>待验证　{featureNames(data.unverified_features)}</p>}
              </> : <p>暂时无法读取功能状态。请检查后端连接后重试。</p>}
              <button type="button" className="trade-secondary" onClick={capabilities?.refresh}>重新检查</button>
            </div>
          </details>
          {(isTimeout || isRecovering) && <span className="status-pill">{isTimeout ? '分析流连接波动' : '分析流恢复中'}</span>}
          {isGenerating && (
            <span className="status-pill" aria-live="polite">
              <Activity size={12} aria-hidden="true" className="animate-pulse" />
              正在分析…
            </span>
          )}
        </div>
        <ThemeToggle />
      </div>
    </header>
  );
}
