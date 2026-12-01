import { CircleAlert, X } from 'lucide-react';
import { useState } from 'react';
import { SkeletonText } from '../Skeleton';

export function WorkbenchPending({ label, completed, total }) {
  return <div className="workbench-pending" role="status" aria-label={label}>
    <p>{label}{total ? ` · ${completed}/${total}` : ''}</p>
    <progress value={total ? completed : undefined} max={total || 1} aria-label={label} />
    {!total && <SkeletonText lines={2} className="workbench-skeleton" aria-hidden="true" />}
  </div>;
}

export function MagneticSubmit({ children, disabled }) {
  function follow(event) {
    if (event.pointerType !== 'mouse') return;
    const button = event.currentTarget;
    const bounds = button.getBoundingClientRect();
    button.style.setProperty('--magnet-x', `${Math.round((event.clientX - bounds.left - bounds.width / 2) * 0.10)}px`);
    button.style.setProperty('--magnet-y', `${Math.round((event.clientY - bounds.top - bounds.height / 2) * 0.15)}px`);
  }

  return <button type="submit" className="trade-primary workbench-magnet" disabled={disabled}
    onPointerMove={follow} onPointerLeave={(event) => {
      event.currentTarget.style.removeProperty('--magnet-x');
      event.currentTarget.style.removeProperty('--magnet-y');
    }}><span>{children}</span></button>;
}

export function WorkbenchIssue({ count, message }) {
  const [dismissed, setDismissed] = useState(null);
  if (!count && !message) return null;
  const issue = `${count}:${message}`;
  const expanded = dismissed !== issue;
  const label = count ? `请核对 ${count} 项输入` : '测算需要处理';
  return <aside className="workbench-issue" aria-label="工作台问题">
    {expanded && <div className="workbench-issue-popup" id="workbench-issue-detail">
      <button type="button" className="workbench-issue-close" aria-label="收起问题提示"
        onClick={() => setDismissed(issue)}><X size={17} /></button>
      <p role="status"><strong>{label}</strong></p>
      {message && <p>{message}</p>}
      <a href="#trade-calculation" onClick={() => setDismissed(issue)}>返回测算表单</a>
    </div>}
    <button type="button" className="workbench-issue-orb" aria-label={expanded ? '收起工作台问题' : '查看工作台问题'}
      aria-expanded={expanded} aria-controls={expanded ? 'workbench-issue-detail' : undefined}
      onClick={() => setDismissed(expanded ? issue : null)}><CircleAlert size={23} /></button>
  </aside>;
}
