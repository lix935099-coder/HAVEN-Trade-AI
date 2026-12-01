'use client';

import { useEffect, useRef, useState } from 'react';
import { downloadSnapshot, saveEvidenceFile } from '../../../services/tradeApi';

export default function EvidenceDownload({ pack, workspace = false }) {
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');
  const active = useRef(null);
  const snapshotId = pack?.snapshot_id;

  useEffect(() => {
    setPending(''); setError('');
    return () => { const old = active.current; active.current = null; old?.abort(); };
  }, [snapshotId]);

  function download() {
    try {
      setError('');
      saveEvidenceFile(new Blob([JSON.stringify(pack, null, 2)], { type: 'application/json' }), `haven-${snapshotId}.json`);
    } catch (failure) { setError(failure.message); }
  }

  async function exportFormat(format) {
    if (active.current) return;
    const controller = new AbortController(); active.current = controller;
    setPending(format); setError('');
    try { await downloadSnapshot(snapshotId, format, controller.signal, { workspace }); }
    catch (failure) { if (active.current === controller) setError(failure.message); }
    finally { if (active.current === controller) { active.current = null; setPending(''); } }
  }

  if (!pack) return null;
  return <div className="trade-stack" aria-label="本次快照证据导出">
    <div className="flex flex-wrap gap-2">
      <button type="button" className="chip-button justify-self-start" onClick={download}>下载证据包（JSON）</button>
      {['html', 'zip'].map((format) => <button type="button" className="chip-button" key={format} disabled={Boolean(pending)} onClick={() => exportFormat(format)}>下载证据包（{format.toUpperCase()}）</button>)}
      {pending && <button type="button" className="trade-secondary" onClick={() => active.current?.abort()}>取消证据下载</button>}
    </div>
    {pending && <p role="status">正在下载 {pending.toUpperCase()}…</p>}
    {error && <p role="alert" className="trade-error">{error}</p>}
    <p className="trade-caption">三种格式使用同一快照，不重新测算。JSON 可直接保存当前结果；演示服务重启后，未持久保存的 HTML、ZIP 可能无法读取。</p>
  </div>;
}
