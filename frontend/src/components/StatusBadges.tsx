import React from 'react';

export const VerdictBadge: React.FC<{ code: string; label: string }> = ({ code, label }) => (
  <span className={`vd ${code}`}>{label}</span>
);

export const DocStatusBadge: React.FC<{ text?: string }> = ({ text }) => {
  const t = String(text || '').trim();
  if (!t) return <span className="s">-</span>;
  const cls = /待到车|待装车|待提货|未发/.test(t)
    ? 'pending'
    : /已签收|已离场|已卸货|抵达|待签收|完成/.test(t)
      ? 'done'
      : /运输中|卸货中|在途/.test(t)
        ? 'transit'
        : '';
  return <span className={`doc-st ${cls}`}>{t}</span>;
};

export const MiniBadge: React.FC<{ text?: string; variant?: '' | 'ok' | 'warn' | 'red' | 'acc' }> = ({
  text,
  variant = '',
}) => {
  if (!text) return null;
  return <span className={`mini${variant ? ` ${variant}` : ''}`}>{text}</span>;
};
