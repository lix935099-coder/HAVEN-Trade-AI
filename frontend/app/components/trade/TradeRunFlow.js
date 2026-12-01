'use client';

import { useId, useState } from 'react';
import styles from './TradeRunFlow.module.css';

const stages = [
  ['任务排队', '请求已保存，等待后台工作进程领取。'],
  ['准备资料', '读取已选原文并整理可核对的片段。'],
  ['执行分析', '生成建议并检查候选与原文依据。'],
  ['查看结果', '结果已保存，可查看建议和证据。'],
];

function stageIndex(run) {
  if (run.status === 'COMPLETED') return 3;
  if (run.phase === 'ANALYZING') return 2;
  if (run.status === 'RUNNING' || run.phase === 'PREPARING') return 1;
  return 0;
}

export default function TradeRunFlow({ run, statusLabel }) {
  const descriptionId = useId();
  const [selected, setSelected] = useState(null);
  const current = stageIndex(run);
  const focused = selected ?? current;
  const failed = run.status === 'FAILED';
  const pending = run.status === 'RUNNING' || run.status === 'QUEUED';

  return <div className={styles.flow}>
    <p role="status" className={styles.status}>{statusLabel}</p>
    <ol className={styles.track} aria-label="AI 任务流程">
      {stages.map(([label], index) => <li key={label}>
        <button type="button" className={styles.node}
          data-state={index < current ? 'done' : index === current ? (failed ? 'failed' : pending ? 'active' : 'done') : 'waiting'}
          aria-current={index === current ? 'step' : undefined}
          aria-pressed={focused === index} aria-describedby={focused === index ? descriptionId : undefined}
          onClick={() => setSelected(index === selected ? null : index)}>
          <span aria-hidden="true" className={styles.dot} />{label}
        </button>
      </li>)}
    </ol>
    <p className={styles.description} id={descriptionId}>
      {focused === current && failed ? '任务在此阶段结束。失败原因见下方。'
        : focused > current ? '等待前序阶段结束。' : stages[focused][1]}
    </p>
  </div>;
}
