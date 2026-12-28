import React, { useState } from 'react';
import { Spin } from 'antd';
import { BulbOutlined, SafetyCertificateOutlined } from '@ant-design/icons';
import { useAppStore } from '../store/AppContext';
import { ChoicesTabs, PageHead, SectionHead } from '../components/MaintUI';

const PAGES: Array<[string, string]> = [
  ['normal', '安得 · 普通中心'],
  ['qingshui', '安得 · 芜湖清水'],
  ['hengan', '恒安 · 恒快发'],
  ['plan', '敏思达 · 待发计划'],
  ['records', '敏思达 · 发运记录'],
];

export const PolicyPage: React.FC = () => {
  const { policy } = useAppStore();
  const [policyPage, setPolicyPage] = useState('all');

  if (!policy) {
    return (
      <>
        <PageHead title="业务规则" sub="按平台查看当前生效的规则。点击规则行查看原因，此处仅供查阅。" />
        <div style={{ padding: '48px 0', textAlign: 'center' }}>
          <Spin />
        </div>
      </>
    );
  }

  const rules = policy.rules || [];
  const options = [
    { value: 'all', label: '全部', count: rules.length },
    ...PAGES.map(([key, label]) => ({
      value: key,
      label,
      count: rules.filter((r) => r.page === key).length,
    })),
  ];

  return (
    <>
      <PageHead title="业务规则" sub="按平台查看当前生效的规则。点击规则行查看原因，此处仅供查阅。" />

      <div className="policy-tabs">
        <ChoicesTabs
          actionName="policyPage"
          label="选择业务范围"
          current={policyPage}
          options={options}
          onChange={(v) => {
            setPolicyPage(v);
            window.scrollTo(0, 0);
          }}
        />
      </div>

      {PAGES.map(([key, label]) => {
        if (policyPage !== 'all' && policyPage !== key) return null;
        const rows = rules.filter((r) => r.page === key);
        const sameScope = rows.length > 0 && rows.every((r) => r.scope === rows[0].scope) ? rows[0].scope : '';
        return (
          <section key={key} className={`scard policy-block policy-${key}`}>
            <SectionHead
              icon={<SafetyCertificateOutlined />}
              title={label}
              sub={sameScope ? `${rows.length} 条规则 · 适用于${sameScope}` : `${rows.length} 条规则`}
            />
            <div className="policy-head-row" aria-hidden="true">
              <span>规则名称</span>
              <span>条件与处理方式</span>
              <span style={{ textAlign: 'right' }}>{sameScope ? '' : '适用范围'}</span>
              <span />
            </div>
            {rows.map((r) => (
              <details key={r.id} className="rule-row" id={`rule-${r.id}`} open>
                <summary>
                  <b>{r.title}</b>
                  <span>{r.short}</span>
                  <small>{sameScope ? '' : r.scope}</small>
                </summary>
                <p className="rule-why-bar">
                  <span className="why-tag">
                    <BulbOutlined /> 原因
                  </span>
                  <span className="act-sep" aria-hidden="true">|</span>
                  <span>{r.why}</span>
                </p>
              </details>
            ))}
          </section>
        );
      })}
    </>
  );
};
