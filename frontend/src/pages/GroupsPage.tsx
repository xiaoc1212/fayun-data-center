import React, { useEffect, useMemo, useRef, useState } from 'react';
import { App as AntdApp, Button, Checkbox, Input, Select, Spin } from 'antd';
import { CopyOutlined, DeleteOutlined, PlusOutlined, SaveOutlined, SendOutlined, UndoOutlined } from '@ant-design/icons';
import { fmtNum, mdhm } from '../core/format';
import { rawWords, simulateRoutes, siteOwners, sitePool, toggleRouteSite } from '../core/viewModel';
import { useAppStore } from '../store/AppContext';
import type { RouteRule } from '../types/api';
import { PageHead, SectionHead } from '../components/MaintUI';

const PLAT_OPTS = [
  { value: 'annto', label: '安得' },
  { value: 'hengan', label: '恒安' },
  { value: 'konka', label: '敏思达' },
  { value: '*', label: '全部' },
];
const PLAT_LBL: Record<string, string> = { annto: '安得', hengan: '恒安', konka: '敏思达', '*': '全部', '': '全部' };

function cloneRoutes(raw?: RouteRule[]): RouteRule[] {
  return (raw || []).map((r) => {
    const sites = Array.isArray(r.sites) ? r.sites.filter(Boolean) : rawWords(r.words);
    return {
      groupName: r.groupName || '',
      platform: r.platform || 'annto',
      sites,
      words: sites.join('、'),
      chatId: r.chatId || '',
      isDefault: !!r.isDefault,
      boundAt: r.boundAt || '',
    };
  });
}

export const GroupsPage: React.FC = () => {
  const { message } = AntdApp.useApp();
  const { overview, config, meta, policy, drafts, saveConfig, copyText, go } = useAppStore();

  const [routes, setRoutes] = useState<RouteRule[]>([]);
  const [dirty, setDirty] = useState(false);
  const [simScope, setSimScope] = useState<'all' | 'ready' | 'held' | 'sent'>('all');
  const [simGroup, setSimGroup] = useState<string>('all');
  const [saving, setSaving] = useState(false);

  const simGridRef = useRef<HTMLDivElement>(null);
  const simBoxRef = useRef<HTMLElement>(null);

  useEffect(() => {
    if (!dirty && config?.wecom?.routes) {
      setRoutes(cloneRoutes(config.wecom.routes));
    }
  }, [config?.wecom?.routes, dirty]);

  const anntoUnits = useMemo(() => overview?.units?.annto || [], [overview]);
  const henganUnits = useMemo(() => overview?.units?.hengan || [], [overview]);
  const konkaRecUnits = useMemo(
    () => (overview?.units?.konka || []).filter((u) => u.page === 'records'),
    [overview],
  );
  const allSimUnits = useMemo(
    () => [...anntoUnits, ...henganUnits, ...konkaRecUnits],
    [anntoUnits, henganUnits, konkaRecUnits],
  );

  const metaSites = useMemo(
    () => (meta?.sites || []).map((x) => (typeof x === 'string' ? x : x?.name || '')).filter(Boolean),
    [meta?.sites],
  );
  const excelOnly = useMemo(
    () => policy?.excelOnlySites || config?.excelOnlySites || ['佛山基干中心'],
    [config?.excelOnlySites, policy?.excelOnlySites],
  );

  const anntoPool = useMemo(() => sitePool('annto', allSimUnits, metaSites, excelOnly), [allSimUnits, excelOnly, metaSites]);
  const anntoOwn = useMemo(() => siteOwners(routes, 'annto', anntoPool), [anntoPool, routes]);
  const freeAnnto = useMemo(() => anntoPool.filter((s) => anntoOwn.owners[s.key] < 0), [anntoOwn.owners, anntoPool]);
  const defAnnto = useMemo(
    () => routes.find((r) => (!r.platform || r.platform === '*' || r.platform === 'annto') && r.isDefault),
    [routes],
  );

  const sim = useMemo(() => simulateRoutes(routes, allSimUnits, drafts), [allSimUnits, drafts, routes]);

  const effectiveSimGroup = simGroup === 'unmatched' && !sim.unmatched.length ? 'all' : simGroup;
  const totAll = allSimUnits.length;
  const totReady =
    sim.groups.reduce((a, g) => a + g.readyCount, 0) + sim.unmatched.filter((x) => x.bucket === 'ready').length;
  const totHeld =
    sim.groups.reduce((a, g) => a + g.heldCount, 0) + sim.unmatched.filter((x) => x.bucket === 'held').length;
  const totSent =
    sim.groups.reduce((a, g) => a + g.sentCount, 0) + sim.unmatched.filter((x) => x.bucket === 'sent').length;

  const keepItem = (x: { bucket: string }) => simScope === 'all' || x.bucket === simScope;
  const sortItems = <T extends { bucket: string; unit: { time?: string } }>(arr: T[]) => {
    const ord: Record<string, number> = { ready: 0, held: 1, sent: 2 };
    return arr
      .slice()
      .sort((a, b) => (ord[a.bucket] - ord[b.bucket]) || String(b.unit.time || '').localeCompare(String(a.unit.time || '')));
  };

  if (!config) {
    return (
      <>
        <PageHead title="分群与模拟" sub="每个中心只能分给一个群。灰色项已分配，修改后可立即预览，保存后生效。" />
        <div style={{ padding: '48px 0', textAlign: 'center' }}>
          <Spin />
        </div>
      </>
    );
  }

  const updateRoute = (idx: number, patch: Partial<RouteRule>) => {
    setRoutes((prev) => prev.map((r, i) => (i === idx ? { ...r, ...patch } : r)));
    setDirty(true);
  };

  const handleAdd = () => {
    setRoutes((prev) => [
      ...prev,
      { groupName: '', platform: 'annto', sites: [], words: '', chatId: '', isDefault: false },
    ]);
    setDirty(true);
  };

  const handleUndo = () => {
    setRoutes(cloneRoutes(config.wecom?.routes));
    setDirty(false);
    setSimGroup('all');
  };

  const handleSave = async () => {
    const seen = new Set<string>();
    const out: RouteRule[] = [];
    for (const r of routes) {
      const n = String(r.groupName || '').trim();
      const kws = rawWords(r.words);
      if (!n) {
        message.error('有一个群没填名字。');
        return;
      }
      if (seen.has(n)) {
        message.error(`「${n}」写了两次，群名不能重复。`);
        return;
      }
      if (!kws.length && !r.isDefault) {
        message.error(`「${n}」还没有勾选任何中心（如果只当默认群，请勾选「没单独选到的，默认发这里」）。`);
        return;
      }
      seen.add(n);
      out.push({
        groupName: n,
        platform: r.platform,
        sites: kws,
        words: kws.join('、'),
        chatId: String(r.chatId || '').trim(),
        isDefault: !!r.isDefault,
        boundAt: r.boundAt || '',
      });
    }
    setSaving(true);
    const ok = await saveConfig({ wecom: { routes: out } });
    setSaving(false);
    if (ok) setDirty(false);
  };

  const resetSimScroll = () => {
    if (simGridRef.current) simGridRef.current.scrollTop = 0;
  };

  const showGroups = sim.groups.filter((g) => effectiveSimGroup === 'all' || String(effectiveSimGroup) === String(g.index));

  return (
    <>
      <PageHead
        title="分群与模拟"
        sub="每个中心只能分给一个群。灰色项已分配，修改后可立即预览，保存后生效。"
        actions={
          <>
            {dirty ? (
              <>
                <span className="warn-t b7">未保存</span>
                <Button type="link" size="small" icon={<UndoOutlined />} data-a="rtUndo" onClick={handleUndo}>
                  放弃修改
                </Button>
              </>
            ) : null}
            <Button icon={<PlusOutlined />} data-a="rtAdd" onClick={handleAdd}>
              新建群
            </Button>
            <Button
              type="primary"
              icon={<SaveOutlined />}
              data-a="rtSave"
              disabled={!dirty}
              loading={saving}
              onClick={handleSave}
            >
              保存分群规则
            </Button>
          </>
        }
      />

      <div className="route-layout">
        <div className="route-editor">
          <div className="row between">
            <h2 style={{ fontSize: 16, fontWeight: 700 }}>群与负责范围</h2>
            <Button
              type="link"
              size="small"
              className="show-sim-btn"
              onClick={() => simBoxRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' })}
            >
              查看模拟消息 ↓
            </Button>
          </div>

          {!routes.length ? (
            <p className="scard blank">暂无群，请先新建群并选择负责范围。</p>
          ) : (
            <section className="grp-grid">
              {routes.map((r, i) => {
                const plat = r.platform || 'annto';
                const pool = sitePool(plat, allSimUnits, metaSites, excelOnly);
                const own = siteOwners(routes, plat, pool);
                const extras = own.extras[i] || [];
                const bound = !!String(r.chatId || '').trim();
                const gname = String(r.groupName || '').trim();
                const pickedCnt = pool.filter((s) => own.owners[s.key] === i).length + extras.length;
                const siteWord = ({ annto: '中心', hengan: '基地', konka: '业务' } as Record<string, string>)[plat] || '站点';

                return (
                  <article key={i} className="scard grp-card">
                    <div className="grp-hd">
                      <Input
                        className="grp-name"
                        aria-label="群名"
                        placeholder="输入群名，如 华东群"
                        value={r.groupName}
                        onChange={(e) => updateRoute(i, { groupName: e.target.value })}
                      />
                      <Select
                        className="grp-plat"
                        aria-label="平台"
                        value={plat}
                        options={PLAT_OPTS}
                        onChange={(val) => updateRoute(i, { platform: val, sites: [], words: '' })}
                      />
                      <span className={`status st ${bound ? 'sent' : 'check'}`}>{bound ? '已绑定' : '未绑定'}</span>
                      <Button
                        type="link"
                        danger
                        size="small"
                        icon={<DeleteOutlined />}
                        onClick={() => {
                          setRoutes((prev) => prev.filter((_, idx) => idx !== i));
                          setSimGroup('all');
                          setDirty(true);
                        }}
                      >
                        删除
                      </Button>
                    </div>

                    <div className="grp-sec">
                      <span className="s">
                        负责的{siteWord}（已选 {pickedCnt} 个{r.isDefault ? ' · 其余中心默认发这里' : ''}）
                      </span>
                      <div className="site-pool">
                        {pool.map((s) => {
                          const owner = own.owners[s.key];
                          const mine = owner === i;
                          const taken = owner >= 0 && !mine;
                          return (
                            <button
                              key={s.key}
                              type="button"
                              className={`site-chip${mine ? ' on' : taken ? ' taken' : ''}`}
                              aria-pressed={mine}
                              disabled={taken}
                              onClick={() => {
                                setRoutes((prev) => toggleRouteSite(prev, i, s, pool));
                                setDirty(true);
                              }}
                            >
                              {mine ? '✓ ' : ''}
                              {s.label}
                            </button>
                          );
                        })}
                      </div>
                      {extras.length ? <div className="s">补充关键词：{extras.join('、')}</div> : null}
                    </div>

                    <div className="grp-ft">
                      <Checkbox checked={r.isDefault} onChange={(e) => updateRoute(i, { isDefault: e.target.checked })}>
                        没单独选到的，默认发这里
                      </Checkbox>
                      <details className="grp-bind" id={`binding-${i}`} open>
                        <summary>群绑定与自定义词</summary>
                        <div className="grp-bind-in">
                          <div className="row">
                            <Input
                              size="small"
                              style={{ flex: '1 1 180px' }}
                              aria-label="群 ChatID"
                              placeholder="群 ChatID（可群内 @机器人 自动填）"
                              value={r.chatId}
                              onChange={(e) => updateRoute(i, { chatId: e.target.value })}
                            />
                            <Button
                              size="small"
                              icon={<CopyOutlined />}
                              disabled={!gname}
                              onClick={() => copyText(`绑定 ${gname}`)}
                            >
                              复制「绑定 {gname || '群名'}」口令
                            </Button>
                          </div>
                          <Input
                            size="small"
                            aria-label="完整关键词"
                            placeholder="手工补充关键词（用顿号隔开）"
                            value={r.words}
                            onChange={(e) => updateRoute(i, { words: e.target.value, sites: rawWords(e.target.value) })}
                          />
                        </div>
                      </details>
                    </div>
                  </article>
                );
              })}
            </section>
          )}

          {freeAnnto.length ? (
            <div className="s" style={{ padding: '0 2px' }}>
              {defAnnto ? (
                <>
                  未单独勾选的安得中心（{freeAnnto.map((s) => s.label).join('、')}）默认发到「
                  <b>{defAnnto.groupName || '未命名'}</b>」。
                </>
              ) : (
                <span className="warn-t">
                  ⚠ {freeAnnto.map((s) => s.label).join('、')} 还没归入任何群，也没有默认群，这些中心的车不会发群。
                </span>
              )}
              （{excelOnly.join('、')} 仅导出 Excel，不参与分群发群。）
            </div>
          ) : null}
        </div>

        {/* 右侧实时模拟沙盘 */}
        <section ref={simBoxRef} className="scard sim-box" id="simulation">
          <SectionHead
            icon={<SendOutlined />}
            title="模拟消息"
            sub={`仅预览，不发送。安得 ${anntoUnits.length} 车，恒安 ${henganUnits.length} 趟，敏思达 ${konkaRecUnits.length} 车`}
            actions={
              <div className="vseg" role="group" aria-label="模拟范围">
                {(
                  [
                    ['all', `全部 ${totAll}`],
                    ['ready', `可发 ${totReady}`],
                    ['held', `暂不可发 ${totHeld}`],
                    ['sent', `已发送 ${totSent}`],
                  ] as const
                ).map(([v, lbl]) => (
                  <button
                    key={v}
                    type="button"
                    aria-pressed={simScope === v}
                    onClick={() => {
                      setSimScope(v);
                      resetSimScroll();
                    }}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
            }
          />
          <div className="sec-body">
            {!totAll ? (
              <div className="blank">
                当前还没有拉取到安得、恒安或敏思达数据，先获取一次数据就能在这里实时看各群的模拟发群效果。
                <div className="row" style={{ justifyContent: 'center', marginTop: 12 }}>
                  <Button type="primary" onClick={() => go('annto')}>
                    去安得页获取数据
                  </Button>
                  <Button onClick={() => go('hengan')}>去恒安页获取数据</Button>
                  <Button onClick={() => go('konka')}>去敏思达页获取数据</Button>
                </div>
              </div>
            ) : (
              <>
                <div className="sg">
                  <span className="sg-lbl">查看分群</span>
                  <button
                    type="button"
                    aria-pressed={effectiveSimGroup === 'all'}
                    onClick={() => {
                      setSimGroup('all');
                      resetSimScroll();
                    }}
                  >
                    全部群（{sim.groups.length}）
                  </button>
                  {sim.groups.map((g) => (
                    <button
                      key={g.index}
                      type="button"
                      aria-pressed={effectiveSimGroup === String(g.index)}
                      onClick={() => {
                        setSimGroup(String(g.index));
                        resetSimScroll();
                      }}
                    >
                      {g.groupName} ({g.items.filter(keepItem).length})
                    </button>
                  ))}
                  {sim.unmatched.length ? (
                    <button
                      type="button"
                      aria-pressed={effectiveSimGroup === 'unmatched'}
                      onClick={() => {
                        setSimGroup('unmatched');
                        resetSimScroll();
                      }}
                    >
                      未匹配群 ({sim.unmatched.filter(keepItem).length})
                    </button>
                  ) : null}
                </div>

                <div ref={simGridRef} className="sim-grid" data-scr="simEntries">
                  {showGroups.map((g) => {
                    const shown = sortItems(g.items.filter(keepItem));
                    return (
                      <section key={g.index} className="sim-card">
                        <div className="sim-hd">
                          <div>
                            <b>{g.groupName}</b> <span className="s">{PLAT_LBL[g.platform] || '全部'}</span>
                            {!g.bound ? <span className="warn-t s"> 未绑定</span> : null}
                          </div>
                          <div className="s">
                            可发 <b>{g.readyCount}</b> · 暂不可发 {g.heldCount} · 已发送 {g.sentCount}
                          </div>
                        </div>
                        {!shown.length ? (
                          <p className="s" style={{ padding: '10px 0' }}>
                            当前筛选下这个群没有消息。
                          </p>
                        ) : (
                          <div className="sim-list">
                            {shown.map((x, idx) => {
                              const stCls = x.bucket === 'ready' ? 'ready' : x.bucket === 'sent' ? 'sent' : 'held';
                              return (
                                <div key={`${x.unit.id}-${idx}`} className="sim-item">
                                  <div className="row between">
                                    <div className="row" style={{ gap: 6 }}>
                                      <span className="sim-seq">#{idx + 1}</span>
                                      <b className="pl">{x.unit.plate || x.unit.driver || '-'}</b>
                                      <span className={`vd ${stCls}`}>{x.unit.label}</span>
                                      {x.via === 'default' ? <span className="s">按默认群</span> : null}
                                    </div>
                                    <span className="s">
                                      {x.unit.site}
                                      {x.unit.time ? ` · ${mdhm(x.unit.time)}` : ''}
                                    </span>
                                  </div>
                                  <div className="sim-meta-row">
                                    {x.unit.driver ? <span>司机：{x.unit.driver}</span> : null}
                                    {x.unit.destination ? <span>收货地：{x.unit.destination}</span> : null}
                                    {x.unit.volume ? <span>{fmtNum(x.unit.volume, 2)} 方</span> : null}
                                  </div>
                                  {x.text ? (
                                    <pre className="sim-msg">{x.text}</pre>
                                  ) : (
                                    <div className="s">未发车，发车后生成群消息。</div>
                                  )}
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </section>
                    );
                  })}

                  {sim.unmatched.length && (effectiveSimGroup === 'all' || effectiveSimGroup === 'unmatched') ? (
                    <section className="sim-card warn">
                      <div className="sim-hd">
                        <div>
                          <b className="bad-t">未匹配到任何群（不会发送）</b>
                        </div>
                        <div className="s">共 {sim.unmatched.length} 辆</div>
                      </div>
                      <div className="sim-list">
                        {sortItems(sim.unmatched.filter(keepItem)).map((x, idx) => (
                          <div key={`${x.unit.id}-${idx}`} className="sim-item">
                            <div className="row between">
                              <div className="row">
                                <b className="pl">{x.unit.plate || x.unit.driver || '-'}</b>
                                <span className={`vd ${x.bucket === 'ready' ? 'ready' : x.bucket === 'sent' ? 'sent' : 'held'}`}>
                                  {x.unit.label}
                                </span>
                              </div>
                              <span className="s">
                                {x.unit.site}
                                {x.unit.time ? ` · ${mdhm(x.unit.time)}` : ''}
                              </span>
                            </div>
                            {x.text ? <pre className="sim-msg">{x.text}</pre> : <div className="s">未发车，发车后生成群消息。</div>}
                          </div>
                        ))}
                      </div>
                    </section>
                  ) : null}
                </div>
              </>
            )}
          </div>
        </section>
      </div>
    </>
  );
};
