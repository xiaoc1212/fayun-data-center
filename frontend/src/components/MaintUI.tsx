import React from 'react';
import { InfoCircleOutlined } from '@ant-design/icons';

export const PageHead: React.FC<{
  title: string;
  sub?: string;
  actions?: React.ReactNode;
}> = ({ title, sub, actions }) => (
  <header className="page-head">
    <div>
      <h1>{title}</h1>
      {sub ? <p>{sub}</p> : null}
    </div>
    {actions ? <div className="row">{actions}</div> : null}
  </header>
);

export const SectionHead: React.FC<{
  icon?: React.ReactNode;
  title: string;
  sub?: string;
  actions?: React.ReactNode;
}> = ({ icon, title, sub, actions }) => (
  <div className="sec-hd">
    <div className="sec-title">
      {icon ? <span className="ui-icon">{icon}</span> : null}
      <h2>{title}</h2>
      {sub ? <span className="sec-sub">{sub}</span> : null}
    </div>
    {actions ? <div className="row">{actions}</div> : null}
  </div>
);

export const NoteBar: React.FC<{ text: string }> = ({ text }) => (
  <div className="hint">
    <span className="ui-icon">
      <InfoCircleOutlined />
    </span>
    <span>{text}</span>
  </div>
);

export interface ChoiceOption {
  value: string;
  label: string;
  count?: number;
  attention?: boolean;
}

export const ChoicesTabs: React.FC<{
  actionName: string;
  label: string;
  current: string;
  options: ChoiceOption[];
  onChange: (value: string) => void;
}> = ({ actionName, label, current, options, onChange }) => (
  <div className="choices" role="group" aria-label={label}>
    {options.map((o) => (
      <button
        key={o.value}
        type="button"
        className={o.attention && o.count ? 'attention' : undefined}
        data-a={actionName}
        data-v={o.value}
        aria-pressed={current === o.value}
        onClick={() => onChange(o.value)}
      >
        {o.label}
        {o.count != null ? <span>{o.count}</span> : null}
      </button>
    ))}
  </div>
);
