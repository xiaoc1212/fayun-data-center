import React, { useEffect, useRef, useState } from 'react';
import { Button } from 'antd';
import { useAppStore } from '../store/AppContext';

export const ProgressDock: React.FC = () => {
  const { jobs, progOpen, setProgOpen, dismissFinishedJobs, cancelJobs } = useAppStore();
  const dockRef = useRef<HTMLDivElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const [, setTick] = useState(0);

  const running = jobs.filter((j) => j.status === 'running');
  const anyFail = jobs.some((j) => j.status === 'failed');
  const anyCancel = jobs.some((j) => j.status === 'cancelled');

  useEffect(() => {
    if (!running.length) return;
    const t = window.setInterval(() => setTick((x) => x + 1), 500);
    return () => window.clearInterval(t);
  }, [running.length]);

  useEffect(() => {
    if (!jobs.length || running.length || anyFail || anyCancel || progOpen) return;
    const t = window.setTimeout(dismissFinishedJobs, 6000);
    return () => window.clearTimeout(t);
  }, [jobs.length, running.length, anyFail, anyCancel, progOpen, dismissFinishedJobs]);

  useEffect(() => {
    const h = dockRef.current ? dockRef.current.offsetHeight + 14 : 0;
    document.documentElement.style.setProperty('--dock', `${h}px`);
    return () => {
      document.documentElement.style.setProperty('--dock', '0px');
    };
  }, [jobs.length, progOpen]);

  useEffect(() => {
    if (logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [jobs, progOpen]);

  if (!jobs.length) return null;

  const statusCls = running.length ? '' : anyFail ? ' failed' : anyCancel ? ' cancelled' : ' done';
  const avgPct = Math.round(jobs.reduce((acc, j) => acc + Number(j.pct || 0), 0) / jobs.length);
  const maxElapsed = jobs.reduce((m, j) => {
    let e = j.elapsedSec ?? 0;
    if (j.status === 'running' && j._clientAt) {
      e = Math.max(e, (Date.now() - j._clientAt) / 1000);
    }
    return Math.max(m, e);
  }, 0);
  const headJob = running[running.length - 1] || jobs[jobs.length - 1];
  const titleTxt =
    jobs.length > 1
      ? running.length
        ? `并行执行中（${running.length}/${jobs.length} 项进行中）`
        : `任务已完成（共 ${jobs.length} 项）`
      : headJob.title || '正在处理';

  const allLogs = jobs.flatMap((j) => j.logs || []);
  const canCancel = running.some((j) => j.cancellable);

  return (
    <div id="progress" aria-live="polite">
      <section ref={dockRef} className={`prog-dock${statusCls}${progOpen ? ' open' : ''}`}>
        <div className="prog-track">
          <div className="prog-fill" style={{ width: `${Math.max(3, Math.min(100, avgPct))}%` }} />
        </div>
        <div className="prog-hd">
          <div className="prog-title">
            <span className="prog-dot" />
            <b>{titleTxt}</b>
            <span className="ps">{headJob.step || ''}</span>
          </div>
          <div className="row">
            <span style={{ fontSize: 12, color: '#94a3b8', fontVariantNumeric: 'tabular-nums' }}>
              {avgPct}% · {maxElapsed.toFixed(1)}s
            </span>
            <Button type="link" size="small" style={{ color: '#93c5fd', paddingInline: 4 }} onClick={() => setProgOpen((v) => !v)}>
              {progOpen ? '收起日志' : `展开日志（${allLogs.length} 条）`}
            </Button>
            {canCancel ? (
              <Button size="small" danger type="primary" onClick={() => cancelJobs('')}>
                中止
              </Button>
            ) : (
              <Button size="small" ghost onClick={dismissFinishedJobs}>
                关闭
              </Button>
            )}
          </div>
        </div>
        {progOpen && allLogs.length ? (
          <div ref={logRef} className="prog-log">
            {allLogs.slice(-120).map((l, idx) => (
              <div key={idx}>
                <span className="ts">[{l.ts}]</span>
                {l.msg}
              </div>
            ))}
          </div>
        ) : null}
      </section>
    </div>
  );
};
