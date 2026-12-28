import React, { useEffect, useState } from 'react';
import { App as AntdApp, Button, Input, Spin } from 'antd';
import { EyeOutlined, FileTextOutlined, PlusOutlined, ReloadOutlined, SaveOutlined, TagOutlined } from '@ant-design/icons';
import { useAppStore } from '../store/AppContext';
import type { CustomRuleItem, RulePreviewResponse } from '../types/api';
import { PageHead, SectionHead } from '../components/MaintUI';

const SCOPE_LABELS: Record<string, string> = { all: '全部平台', wuhu: '仅芜湖' };
const RULE_CONDS: Array<[keyof CustomRuleItem, string, string]> = [
  ['city', '收货城市（选填）', '例如：襄阳；不填代表不限城市'],
  ['any_kw', '地址包含任意词（用逗号隔开）', '例如：高新区,物流园'],
  ['all_kw', '地址必须同时包含（选填）', '用逗号隔开，全部出现才算'],
  ['recv_kw', '收货客户必须包含（选填）', '例如：苏宁、京东；不填代表不限'],
];

function emptyRule(city = ''): CustomRuleItem {
  return { name: '', city, scope: 'all', any_kw: '', all_kw: '', recv_kw: '', enabled: true, note: '' };
}

export const AliasPage: React.FC = () => {
  const { modal } = AntdApp.useApp();
  const {
    rulesData,
    busy,
    pendingAliasCity,
    clearPendingAliasCity,
    loadRules,
    previewRule,
    saveRule,
    deleteRule,
    reloadRules,
  } = useAppStore();

  const [editing, setEditing] = useState<CustomRuleItem | null>(() => emptyRule(''));
  const [preview, setPreview] = useState<RulePreviewResponse | null>(null);

  useEffect(() => {
    if (!rulesData) loadRules();
  }, [loadRules, rulesData]);

  useEffect(() => {
    if (pendingAliasCity !== null) {
      setEditing(emptyRule(pendingAliasCity));
      setPreview(null);
      clearPendingAliasCity();
    }
  }, [clearPendingAliasCity, pendingAliasCity]);

  const actions = rulesData ? (
    <>
      <Button icon={<ReloadOutlined />} onClick={reloadRules}>
        重新读取
      </Button>
      <Button
        type="primary"
        icon={<PlusOutlined />}
        data-a="ruleNew"
        onClick={() => {
          setEditing(emptyRule(''));
          setPreview(null);
        }}
      >
        新增规则
      </Button>
    </>
  ) : null;

  if (!rulesData) {
    return (
      <>
        <PageHead title="仓库简称" sub="自定义规则优先生效，保存前请预览受影响的车辆。恒安使用平台仓库名。" actions={actions} />
        <div style={{ padding: '48px 0', textAlign: 'center' }}>
          <Spin />
        </div>
      </>
    );
  }

  const custom = rulesData.custom || [];
  const counts = rulesData.builtinCounts || {};
  const biTotal = Number(counts.wuhu || 0) + Number(counts.hub || 0) + Number(counts.ac || 0) + Number(counts.bingxi || 0);
  const sample = rulesData.builtinSample || [];

  const cleanEditing = (r: CustomRuleItem): CustomRuleItem => ({
    ...(r.id ? { id: r.id } : {}),
    scope: r.scope || 'all',
    enabled: r.enabled === undefined ? true : !!r.enabled,
    note: r.note || '',
    name: String(r.name || '').trim(),
    city: String(r.city || '').trim(),
    any_kw: String(r.any_kw || '').trim(),
    all_kw: String(r.all_kw || '').trim(),
    recv_kw: String(r.recv_kw || '').trim(),
  });

  const handleToggleRule = async (x: CustomRuleItem) => {
    await saveRule({ ...x, enabled: !x.enabled });
  };

  const handleDeleteRule = (x: CustomRuleItem) => {
    modal.confirm({
      title: `删除「${x.name}」这条规则？`,
      content: '删除后，这些地址会按自带规则来写。',
      okText: '删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: () => (x.id != null ? deleteRule(x.id) : undefined),
    });
  };

  const scopeOpts: Array<[string, string]> = [
    ['all', '全部平台'],
    ['wuhu', '仅芜湖'],
  ];
  if (editing?.scope && !SCOPE_LABELS[editing.scope]) {
    scopeOpts.push([editing.scope, editing.scope]);
  }

  return (
    <>
      <PageHead title="仓库简称" sub="自定义规则优先生效，保存前请预览受影响的车辆。恒安使用平台仓库名。" actions={actions} />

      <section className="scard">
        <SectionHead
          icon={<TagOutlined />}
          title="自定义规则"
          sub={custom.length ? `共 ${custom.length} 条，${custom.filter((x) => x.enabled).length} 条在用` : undefined}
        />
        {custom.length ? (
          <div className="tw" data-scr="rule">
            <table className="t" style={{ minWidth: 860 }}>
              <thead>
                <tr>
                  <th scope="col" style={{ width: '10%' }}>如果：适用平台</th>
                  <th scope="col" style={{ width: '9%' }}>收货城市</th>
                  <th scope="col" style={{ width: '25%' }}>地址关键词</th>
                  <th scope="col" style={{ width: '14%' }}>收货客户</th>
                  <th scope="col" style={{ width: '17%' }}>→ 就写成（仓库简称）</th>
                  <th scope="col" style={{ width: '8%' }}>状态</th>
                  <th scope="col" style={{ width: '17%' }}>操作</th>
                </tr>
              </thead>
              <tbody>
                {custom.map((x) => (
                  <tr key={String(x.id)}>
                    <td>{SCOPE_LABELS[x.scope] || x.scope}</td>
                    <td>{x.city || '不限'}</td>
                    <td>
                      {[x.any_kw ? `含其一：${x.any_kw}` : '', x.all_kw ? `同时含：${x.all_kw}` : ''].filter(Boolean).join('；') || '-'}
                    </td>
                    <td>{x.recv_kw || '-'}</td>
                    <td>
                      <span className="rule-arrow">→</span>
                      <b>{x.name}</b>
                    </td>
                    <td>
                      <span className={`st ${x.enabled ? 'sent' : ''}`}>{x.enabled ? '在用' : '停用'}</span>
                    </td>
                    <td>
                      <div className="row" style={{ gap: '4px 8px' }}>
                        <Button
                          type="link"
                          size="small"
                          style={{ padding: 0 }}
                          onClick={() => {
                            setEditing({ ...x });
                            setPreview(null);
                          }}
                        >
                          修改
                        </Button>
                        <span className="act-sep" aria-hidden="true">|</span>
                        <Button type="link" size="small" style={{ padding: 0 }} onClick={() => handleToggleRule(x)}>
                          {x.enabled ? '停用' : '启用'}
                        </Button>
                        <span className="act-sep" aria-hidden="true">|</span>
                        <Button type="link" danger size="small" style={{ padding: 0 }} onClick={() => handleDeleteRule(x)}>
                          删除
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="empty-row">暂无自定义规则，当前使用内置简称。</p>
        )}
      </section>

      {editing ? (
        <section className="scard">
          <SectionHead
            icon={<TagOutlined />}
            title={editing.id ? '修改仓库简称规则' : '新增仓库简称规则'}
            sub="已发送的车不会因改名而重发"
          />
          <div className="sec-body">
            <div className="rule-flow">
              <div className="rule-if">
                <div className="rule-step">
                  <em>如果</em>订单满足以下条件
                </div>
                <div className="grid">
                  {RULE_CONDS.map(([k, lbl, ph]) => (
                    <div key={String(k)} className="fd">
                      <label htmlFor={`rl-${String(k)}`}>{lbl}</label>
                      <Input
                        id={`rl-${String(k)}`}
                        placeholder={ph}
                        value={String(editing[k] || '')}
                        onChange={(e) => {
                          setEditing((prev) => (prev ? { ...prev, [k]: e.target.value } : prev));
                          if (preview) setPreview(null);
                        }}
                      />
                    </div>
                  ))}
                </div>
                <div className="fd" role="group" aria-label="适用平台">
                  <span>适用平台</span>
                  <div className="sg">
                    {scopeOpts.map(([val, lbl]) => (
                      <button
                        key={val}
                        type="button"
                        aria-pressed={(editing.scope || 'all') === val}
                        onClick={() => {
                          setEditing((prev) => (prev ? { ...prev, scope: val } : prev));
                          setPreview(null);
                        }}
                      >
                        {lbl}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              <div className="rule-flow-arrow" aria-hidden="true">→</div>

              <div className="rule-then">
                <div className="rule-step">
                  <em>就写成</em>消息里的仓库称呼
                </div>
                <div className="fd">
                  <label htmlFor="rl-name">仓库称呼（必填）</label>
                  <Input
                    id="rl-name"
                    size="large"
                    placeholder="例如：襄阳中心仓"
                    value={editing.name}
                    onChange={(e) => {
                      setEditing((prev) => (prev ? { ...prev, name: e.target.value } : prev));
                      if (preview) setPreview(null);
                    }}
                  />
                </div>
                <div className="s">满足左侧条件后，发群消息里的收货地将统一写成这个称呼。</div>
              </div>
            </div>

            <div className="row">
              <Button
                icon={<EyeOutlined />}
                loading={!!busy.rule}
                disabled={!!busy.rule}
                onClick={async () => {
                  const pv = await previewRule(cleanEditing(editing));
                  if (pv) setPreview(pv);
                }}
              >
                预览影响范围
              </Button>
              <Button
                type="primary"
                icon={<SaveOutlined />}
                disabled={!preview || !!busy.rule}
                loading={!!busy.rule}
                onClick={async () => {
                  const ok = await saveRule(cleanEditing(editing));
                  if (ok) {
                    setEditing(null);
                    setPreview(null);
                  }
                }}
              >
                保存规则
              </Button>
              <Button
                data-a="ruleCancel"
                onClick={() => {
                  setEditing(null);
                  setPreview(null);
                }}
              >
                取消
              </Button>
            </div>

            {preview ? (
              <>
                <div>
                  <b>
                    {preview.affectedCount
                      ? `当前安得的车里有 ${preview.affectedCount} 条消息会变`
                      : '当前安得的车里没有消息会变'}
                  </b>
                </div>
                {preview.affected.length ? (
                  <div className="inner scroll">
                    <div className="tw">
                      <table className="t" style={{ minWidth: 600 }}>
                        <thead>
                          <tr>
                            <th scope="col" style={{ width: '18%' }}>车牌</th>
                            <th scope="col" style={{ width: '20%' }}>现在</th>
                            <th scope="col" style={{ width: '20%' }}>→ 改成</th>
                            <th scope="col" style={{ width: '42%' }}>地址</th>
                          </tr>
                        </thead>
                        <tbody>
                          {preview.affected.map((a, idx) => (
                            <tr key={`${a.plate}-${idx}`}>
                              <td className="pl">{a.plate}</td>
                              <td>{a.before}</td>
                              <td>
                                <span className="rule-arrow">→</span>
                                <b>{a.after}</b>
                              </td>
                              <td>{a.addr}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                ) : null}
              </>
            ) : null}
          </div>
        </section>
      ) : null}

      <details className="scard builtin" id="builtin" open>
        <summary className="sec-hd">
          <div className="sec-title">
            <span className="ui-icon">
              <FileTextOutlined />
            </span>
            <h2>内置规则</h2>
            <span className="sec-sub">
              共 {biTotal} 条，展示前 {sample.length} 条
            </span>
          </div>
          <span className="s" style={{ marginLeft: 'auto' }}>
            芜湖 {counts.wuhu || 0} · 客户仓 {counts.hub || 0} · 空调 {counts.ac || 0} · 冰洗 {counts.bingxi || 0}
          </span>
        </summary>
        <div className="tw" data-scr="bi">
          <table className="t" style={{ minWidth: 600 }}>
            <thead>
              <tr>
                <th scope="col" style={{ width: '14%' }}>如果：收货城市</th>
                <th scope="col" style={{ width: '58%' }}>地址关键词</th>
                <th scope="col" style={{ width: '28%' }}>→ 就写成（仓库简称）</th>
              </tr>
            </thead>
            <tbody>
              {sample.map((x, idx) => (
                <tr key={idx}>
                  <td>{x.city || '不限'}</td>
                  <td>{(x.any || []).join('、')}</td>
                  <td>
                    <span className="rule-arrow">→</span>
                    <b>{x.name}</b>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </>
  );
};
