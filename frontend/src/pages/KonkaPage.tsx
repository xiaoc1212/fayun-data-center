import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Button, Checkbox, DatePicker, Input, Popover, Segmented, Spin, Tooltip } from 'antd';
import {
  CloudDownloadOutlined,
  DownOutlined,
  ExportOutlined,
  FolderOpenOutlined,
  LinkOutlined,
  SearchOutlined,
  SendOutlined,
  StopOutlined,
  UpOutlined,
} from '@ant-design/icons';
import dayjs, { type Dayjs } from 'dayjs';
import { dayAgo, fmtNum, md, mdhm, validateDateRange, whenText } from '../core/format';
import {
  TAGS,
  autoOpenId,
  computeBag,
  computeFacets,
  exportKeys,
  filterUnits,
  stepId,
  sumField,
  tagsOf,
  toggleFacet,
  type FacetGroupDef,
  type FoldState,
  type PickedFacets,
} from '../core/viewModel';
import { useAppStore } from '../store/AppContext';
import type { DispatchUnit, UnitLine } from '../types/api';
import { DetailPane } from '../components/DetailPane';
import { DispatchTable, type DispatchTableColumnConfig } from '../components/DispatchTable';
import { DocStatusBadge, MiniBadge } from '../components/StatusBadges';

type KonkaTab = 'plan' | 'records';

const ACCOUNTS: Array<[string, string]> = [
  ['konka', '康佳'],
  ['xinfei', '新飞'],
];
const BOTH = '康佳+新飞';
const STATUS = ['待配载', '已配载', '待提货', '运输中', '已运抵', '已签收'];
const AMOUNTS = ['全部实装', '部分实装', '暂用开单'];
const KINDS = ['冰箱', '洗衣机', '空调', '冷柜'];

const RULE_COL: Record<string, string> = {
  'kk-plan': 'status',
  'kk-date': 'time',
  'kk-place': 'to',
  'kk-plan-cancel': 'qty',
  'kk-merge': 'plate',
  'kk-depart': 'time',
  'kk-manual': 'code',
  'kk-real': 'basis',
  'kk-cancel': 'qty',
  'kk-dedupe': 'no',
};

function differs(a?: number | null, b?: number | null): boolean {
  return a != null && b != null && Math.abs(Number(a) - Number(b)) > 0.005;
}

function readStoredRulesOpen(): boolean {
  try {
    return localStorage.getItem('console.rules.v3.konka') !== 'false';
  } catch {
    return true;
  }
}

export const KonkaPage: React.FC = () => {
  const {
    overview,
    overviewErr,
    konkaState,
    config,
    policy,
    records,
    accounts,
    loading,
    range,
    dirtyRange,
    setDateRange,
    sel,
    setSel,
    moved,
    setMoved,
    drafts,
    openId,
    setOpenId,
    autoOpened,
    setAutoOpened,
    pageSize,
    setPageSize,
    lastExport,
    busy,
    queryKonka,
    exportPlatform,
    confirmKonkaDepart,
    openConfirm,
    openLocalPath,
    cancelJobs,
    triggerLogin,
    go,
  } = useAppStore();

  const [tab, setTab] = useState<KonkaTab>('plan');
  const [srcChecked, setSrcChecked] = useState<Record<string, boolean>>({ konka: true, xinfei: true });
  const [rulesOpen, setRulesOpen] = useState<boolean>(readStoredRulesOpen);
  const [pickedByTab, setPickedByTab] = useState<Record<KonkaTab, PickedFacets>>({ plan: {}, records: {} });
  const [queryByTab, setQueryByTab] = useState<Record<KonkaTab, string>>({ plan: '', records: '' });
  const [pageByTab, setPageByTab] = useState<Record<KonkaTab, number>>({ plan: 1, records: 1 });
  const [foldByTab, setFoldByTab] = useState<Record<KonkaTab, FoldState>>({
    plan: { one: {}, all: null },
    records: { one: {}, all: null },
  });
  const [shut, setShut] = useState(false);
  const [isWide, setIsWide] = useState(() =>
    typeof window !== 'undefined' ? window.matchMedia('(min-width: 1840px)').matches : false,
  );

  const useBarRef = useRef<HTMLElement>(null);

  useEffect(() => {
    const mq = window.matchMedia('(min-width: 1840px)');
    const onChange = (e: MediaQueryListEvent) => setIsWide(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  useEffect(() => {
    const el = useBarRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const update = () => document.documentElement.style.setProperty('--use', `${el.offsetHeight}px`);
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => {
      ro.disconnect();
      document.documentElement.style.removeProperty('--use');
    };
  }, []);

  const allUnits = useMemo(() => overview?.units?.konka || [], [overview]);
  const planUnits = useMemo(() => allUnits.filter((u) => u.page === 'plan'), [allUnits]);
  const recordUnits = useMemo(() => allUnits.filter((u) => u.page === 'records'), [allUnits]);

  const selectedSources = useMemo(() => ACCOUNTS.filter((a) => srcChecked[a[0]]).map((a) => a[0]), [srcChecked]);

  const buildFilterGroups = useMemo(() => {
    const rs = config?.wecom?.routes || [];
    const gOpts: string[] = [];
    const pushG = (g?: string) => {
      const s = String(g || '').trim();
      if (s && !gOpts.includes(s)) gOpts.push(s);
    };
    rs.filter((r) => {
      const p = String(r.platform || '').trim();
      return !p || p === '*' || p === 'konka';
    }).forEach((r) => pushG(r.groupName));
    recordUnits.forEach((u) => pushG(u.group?.name));
    if (!gOpts.length) gOpts.push('敏思达测试');

    return (t: KonkaTab): FacetGroupDef[] => {
      const isPlan = t === 'plan';
      const us = isPlan ? planUnits : recordUnits;
      const sites = ['滁州市'];
      us.forEach((u) => {
        if (u.site && !sites.includes(u.site)) sites.push(u.site);
      });
      const oneGroup = gOpts.length <= 1;
      const list: FacetGroupDef[] = [
        {
          key: 'code',
          line: 1,
          label: '能不能发',
          options: isPlan ? ['未发车'] : ['可发', '等发车', '待确认发车', '不补发', '结果不明', '已发送'],
          fixed: isPlan && !us.some((u) => u.stale),
          fixedTip: '计划还没排车，只可导出',
          values: (u) => [u.label],
        },
        {
          key: 'note',
          line: 1,
          label: '需要留意',
          alert: true,
          hideZero: true,
          options: [TAGS.old, TAGS.plateDiff, TAGS.driverDiff, TAGS.suspect, TAGS.edited],
          values: (u) => tagsOf(u, !!drafts[u.id]),
        },
        {
          key: 'site',
          line: 2,
          label: '发货地',
          options: sites,
          fixed: sites.length <= 1,
          fixedTip: '目前只有这一个发货地',
          values: (u) => [u.site || '滁州市'],
        },
        {
          key: 'account',
          line: 2,
          label: '所属账号',
          options: [BOTH, '康佳', '新飞'],
          values: (u) => [u.account || ''],
        },
        {
          key: 'group',
          line: 3,
          label: '目标群',
          options: isPlan ? [] : gOpts,
          fixed: oneGroup,
          fixedTip: '在「分群与模拟」中调整',
          values: (u) => [u.group?.name || '敏思达测试'],
        },
        {
          key: 'status',
          line: 3,
          label: '平台状态',
          hideZero: true,
          options: STATUS,
          values: (u) => u.statuses,
        },
        isPlan
          ? {
              key: 'kind',
              line: 3,
              label: '品类',
              hideZero: true,
              options: KINDS,
              values: (u) => u.categories || [],
            }
          : {
              key: 'basis',
              line: 3,
              label: '数量依据',
              hideZero: true,
              options: AMOUNTS,
              values: (u) => (u.amount ? [u.amount] : []),
            },
      ];
      return isPlan ? list.filter((g) => g.key !== 'group' && g.key !== 'note') : list;
    };
  }, [config?.wecom?.routes, drafts, planUnits, recordUnits]);

  const planGroups = useMemo(() => buildFilterGroups('plan'), [buildFilterGroups]);
  const recordGroups = useMemo(() => buildFilterGroups('records'), [buildFilterGroups]);

  const visiblePlan = useMemo(
    () => filterUnits(planUnits, planGroups, pickedByTab.plan, queryByTab.plan),
    [pickedByTab.plan, planGroups, planUnits, queryByTab.plan],
  );
  const visibleRecords = useMemo(
    () => filterUnits(recordUnits, recordGroups, pickedByTab.records, queryByTab.records),
    [pickedByTab.records, queryByTab.records, recordGroups, recordUnits],
  );

  const currentTabUnits = tab === 'plan' ? planUnits : recordUnits;
  const currentGroups = tab === 'plan' ? planGroups : recordGroups;
  const visibleList = tab === 'plan' ? visiblePlan : visibleRecords;

  const facets = useMemo(
    () => computeFacets(currentTabUnits, currentGroups, pickedByTab[tab], queryByTab[tab]),
    [currentGroups, currentTabUnits, pickedByTab, queryByTab, tab],
  );

  const shownMap = useMemo(() => {
    const m: Record<string, boolean> = {};
    visiblePlan.forEach((u) => {
      m[u.id] = true;
    });
    visibleRecords.forEach((u) => {
      m[u.id] = true;
    });
    return m;
  }, [visiblePlan, visibleRecords]);

  // 敏思达两页分开勾选、分开导出（apart 模式始终仅操作当前分页）
  const bag = useMemo(() => computeBag(allUnits, sel, shownMap, moved, tab), [allUnits, moved, sel, shownMap, tab]);

  const pgInfo = useMemo(() => {
    const total = visibleList.length;
    if (!pageSize || pageSize <= 0) {
      return { rows: visibleList, total, page: 1, pages: 1, start: total ? 1 : 0, end: total };
    }
    const pages = Math.max(1, Math.ceil(total / pageSize));
    const cur = Math.max(1, Math.min(pages, pageByTab[tab] || 1));
    const s = (cur - 1) * pageSize;
    const e = Math.min(total, s + pageSize);
    return { rows: visibleList.slice(s, e), total, page: cur, pages, start: total ? s + 1 : 0, end: e };
  }, [pageByTab, pageSize, tab, visibleList]);

  useEffect(() => {
    const ids = pgInfo.rows.length ? pgInfo.rows.map((u) => u.id) : visibleList.map((u) => u.id);
    const next = autoOpenId(ids, openId, { shut, wide: isWide, auto: autoOpened });
    if (next !== openId) {
      setOpenId(next);
      setAutoOpened(!!next);
    }
  }, [autoOpened, isWide, openId, pgInfo.rows, setAutoOpened, setOpenId, shut, visibleList]);

  const openedUnit = useMemo(() => visibleList.find((u) => u.id === openId) || null, [openId, visibleList]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName || '';
      const inputType = (target as HTMLInputElement | null)?.type || '';
      if (e.key === 'Escape' && openId) {
        if ((tag === 'INPUT' || tag === 'SELECT') && inputType !== 'checkbox') return;
        e.preventDefault();
        setOpenId('');
        setShut(true);
        return;
      }
      if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && openId) {
        if (tag === 'TEXTAREA' || tag === 'SELECT' || (tag === 'INPUT' && inputType !== 'checkbox')) return;
        e.preventDefault();
        const ids = visibleList.map((u) => u.id);
        const next = stepId(ids, openId, e.key === 'ArrowDown' ? 1 : -1);
        if (!next || next === openId) return;
        setOpenId(next);
        setAutoOpened(false);
        const idx = ids.indexOf(next);
        if (idx >= 0 && pageSize > 0) {
          setPageByTab((prev) => ({ ...prev, [tab]: Math.floor(idx / pageSize) + 1 }));
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [openId, pageSize, setAutoOpened, setOpenId, tab, visibleList]);

  const tabRules = useMemo(() => (policy?.rules || []).filter((r) => r.page === tab && r.card), [policy?.rules, tab]);

  const colConfig: DispatchTableColumnConfig = useMemo(() => {
    const no: Record<string, number> = {};
    tabRules.forEach((r, i) => {
      if (RULE_COL[r.id]) no[RULE_COL[r.id]] = i + 1;
    });
    const renderAmount = (text?: string) => (
      <MiniBadge text={text} variant={text === AMOUNTS[0] ? 'ok' : text === AMOUNTS[1] ? 'warn' : ''} />
    );
    const renderAcc = (text?: string) => {
      const s = text || '';
      if (!s.includes('+')) return s || '-';
      const [a, b] = s.split('+');
      return (
        <>
          {a}
          <br />+{b}
        </>
      );
    };
    const renderKinds = (list?: string[]) => {
      const rows: string[] = [];
      (list || []).forEach((x, i) => {
        if (i % 2) rows[rows.length - 1] += ` ${x}`;
        else rows.push(x);
      });
      if (!rows.length) return '-';
      return rows.map((x, idx) => (
        <div key={idx} className="kd">
          {x}
        </div>
      ));
    };

    if (tab === 'plan') {
      return {
        rule: no,
        hide: ['plate', 'driver', 'group'],
        name: { time: '计划日期', basis: '品类', qty: '台', no: '运单号' },
        cap: { time: '平台自动填的', whole: '已发车/运单', basis: '看订单描述', from: '账号', to: '区县 · 详细地址' },
        cells: (u: DispatchUnit) => ({
          time: (
            <>
              <div>{md(u.time) || '没有'}</div>
              <div className="s">建单 {md(u.createdAt)}</div>
            </>
          ),
          basis: renderKinds(u.categories),
          account: renderAcc(u.account),
          to: (
            <>
              <div>
                <span className="el" title={u.destination || ''}>
                  {u.destination}
                </span>
              </div>
              <div className="s">
                <span className="to1">
                  <span className="only-s">
                    <MiniBadge text={(u.categories || []).join(' ')} />
                  </span>
                  <span className="el" title={u.address || ''}>
                    {u.address || ''}
                  </span>
                </span>
              </div>
            </>
          ),
          qty: fmtNum(u.qty, 0),
          volume: fmtNum(u.volume, 4),
          gross: fmtNum(u.gross, 3),
        }),
        sub: (d: UnitLine) => ({
          code: <MiniBadge text={d.account} variant="acc" />,
          time: md(d.time),
          basis: <span className="s">{d.orders} 个订单</span>,
          to: (
            <span className="el" title={[d.dest, d.address].filter(Boolean).join(' · ')}>
              {[d.dest, d.address].filter(Boolean).join(' · ')}
            </span>
          ),
          qty: fmtNum(d.qty, 0),
          volume: fmtNum(d.volume, 4),
          gross: fmtNum(d.gross, 3),
        }),
      };
    }

    return {
      rule: no,
      name: { basis: '数量依据', qty: '台', no: '配载单号' },
      cap: { time: '康佳装车完成', whole: '已发车/运单', basis: '实装/开单', to: '收货客户 · 详细地址', no: '明细是运单号' },
      cells: (u: DispatchUnit) => ({
        time: u.time ? (
          <>
            <div>{mdhm(u.time)}</div>
            {u.manualDeparted ? <div className="s">人工确认</div> : null}
          </>
        ) : (
          <>
            <div>未发车</div>
            <div className="s">建单 {md(u.createdAt)}</div>
          </>
        ),
        plate: <span className="pl key">{u.plate || '没有车牌'}</span>,
        basis: renderAmount(u.amount),
        driver: (
          <>
            <div>{u.driver || '没有司机'}</div>
            {u.phone ? <div className="s">{u.phone}</div> : null}
          </>
        ),
        from: (
          <>
            <div>
              <span className="el">
                {u.site || '未知'}
                <span className="only-m">
                  {' '}
                  <MiniBadge text={u.account} variant="acc" />
                </span>
              </span>
            </div>
            <div className="s">
              <span className="el only-m" title={u.group?.name || ''}>
                {u.group?.name || '-'}
              </span>
            </div>
          </>
        ),
        account: renderAcc(u.account),
        to: (
          <>
            <div>
              <span className="el" title={u.destination || '-'}>
                {u.destination || '-'}
              </span>
            </div>
            <div className="s">
              <span className="el" title={u.address || ''}>
                {u.address || ''}
              </span>
            </div>
          </>
        ),
        qty: (
          <>
            <div>{fmtNum(u.qty, 0)}</div>
            {differs(u.openQty, u.qty) ? <div className="s">开 {fmtNum(u.openQty, 0)}</div> : null}
          </>
        ),
        volume: (
          <>
            <div>{fmtNum(u.volume, 4)}</div>
            <div className="s">
              {differs(u.openVolume, u.volume) ? <span className="only-m">开 {fmtNum(u.openVolume, 2)}</span> : null}
              <span className="only-s">{renderAmount(u.amount)}</span>
            </div>
          </>
        ),
        gross: fmtNum(u.gross, 3),
      }),
      sub: (d: UnitLine) => ({
        code: <MiniBadge text={d.account} variant="acc" />,
        time: d.time ? mdhm(d.time) : '未发车',
        plate: <span className="nw">{d.plate}</span>,
        basis: <span className="s">{d.basis}</span>,
        driver: <span className="nw">{d.driver}</span>,
        to: (
          <span className="el" title={[d.dest, d.address].filter(Boolean).join(' · ')}>
            {[d.dest, d.address].filter(Boolean).join(' · ')}
          </span>
        ),
        qty: fmtNum(d.qty, 0),
        volume: fmtNum(d.volume, 4),
        gross: fmtNum(d.gross, 3),
      }),
    };
  }, [tab, tabRules]);

  if (loading && !konkaState) {
    return (
      <div style={{ padding: '72px 0', textAlign: 'center' }}>
        <Spin size="large" tip="正在读取敏思达发运数据…" />
      </div>
    );
  }

  const curRange = range.konka;
  const today = dayAgo(0);
  const quickPreset =
    curRange.to === today && curRange.from === today
      ? '0'
      : curRange.to === today && curRange.from === dayAgo(2)
        ? '2'
        : curRange.to === today && curRange.from === dayAgo(6)
          ? '6'
          : 'custom';

  const rangeErr = validateDateRange(curRange.from, curRange.to, 60);
  const fetchErr = rangeErr || (selectedSources.length ? '' : '请先勾选要更新的账号。');
  const pickedNames = ACCOUNTS.filter((a) => selectedSources.includes(a[0])).map((a) => a[1]);
  const fetchLabel = `获取敏思达（${
    pickedNames.length === 1 ? `仅${pickedNames[0]}` : pickedNames.join('+') || '未选账号'
  }）`;
  const fetchNote =
    selectedSources.length === 1 ? '没勾的账号保留上次结果' : '一次获取，同时更新待发计划与发运记录';

  const sourceInfo = (key: string) => {
    const hit = (konkaState?.scopeResults || []).find((x) => x.key === key);
    if (konkaState?.empty || !hit) return { text: '尚未获取' };
    if (!hit.ok) return { text: '上次获取失败', warn: true };
    return { text: mdhm(hit.updatedAt) };
  };

  const kkAccounts = accounts.filter((a) => a.platform === 'konka');
  const needLoginAccs = kkAccounts.filter((a) => a.status === 'expired' || a.status === 'nologin');
  const kkErrors = (overview?.platformMeta?.konka?.results || [])
    .filter((r) => !r.ok)
    .map((r) => `${r.name}：${r.message}`)
    .filter((e) => !needLoginAccs.some((a) => e.startsWith(a.name)));

  const switchTab = (next: KonkaTab) => {
    if (next === tab) return;
    setTab(next);
    setShut(false);
    setOpenId('');
  };

  const jumpRuleFilter = (targetTab: KonkaTab, groupKey: string, values: string[]) => {
    if (targetTab !== tab) setShut(false);
    setTab(targetTab);
    setPickedByTab((prev) => ({ ...prev, [targetTab]: { [groupKey]: values } }));
    setQueryByTab((prev) => ({ ...prev, [targetTab]: '' }));
    setPageByTab((prev) => ({ ...prev, [targetTab]: 1 }));
  };

  const renderRuleExtra = (ruleId: string) => {
    const see = (groupKey: string, values: string[], pred: (u: DispatchUnit) => boolean, suffix: string) => {
      const n = currentTabUnits.filter(pred).length;
      if (!n) return null;
      return (
        <>
          {' '}
          <button type="button" className="rule-link" onClick={() => jumpRuleFilter(tab, groupKey, values)}>
            {n}
            {suffix}
          </button>
        </>
      );
    };
    switch (ruleId) {
      case 'kk-merge':
        return (
          <>
            {see('account', [BOTH], (u) => u.account === BOTH, ' 车同车')}
            {see('note', [TAGS.suspect], (u) => !!u.suspect, ' 车疑似同车')}
          </>
        );
      case 'kk-manual':
        return see('code', ['待确认发车'], (u) => u.code === 'confirm', ' 车待确认');
      case 'kk-signed':
        return see('code', ['不补发'], (u) => u.code === 'signed', ' 车不补发');
      case 'kk-dedupe':
        return (
          <>
            {see('code', ['已发送'], (u) => u.code === 'sent', ' 车已发送')}
            {see('code', ['新旧单混装'], (u) => u.code === 'mixed', ' 车待核对')}
          </>
        );
      case 'kk-place':
        return see('account', [BOTH], (u) => u.account === BOTH, ' 处两边都有货');
      default:
        return null;
    }
  };

  const unitWord = tab === 'plan' ? '处' : '车';
  const noSendReason = tab === 'plan' ? '待发计划还没排车，只可导出排车表' : '';
  const exportName = tab === 'plan' ? '导出排车表' : '导出 Excel';
  const usableCount = bag.usable.length;
  const exportTargets = usableCount ? bag.usable : visibleList.filter((u) => u.canExport);
  const curFold = foldByTab[tab];
  const allUnfolded = curFold.all === true;
  const blockedWait = bag.blocked.filter((u) => u.canSend).length;
  const blockedNever = bag.blocked.length - blockedWait;

  const pickUnits = (mode: 'ready' | 'all' | 'none') => {
    if (mode === 'none') {
      setSel({});
      setMoved({});
      return;
    }
    setSel((prev) => {
      const next = { ...prev };
      visibleList.forEach((u) => {
        if (u.canExport && (mode === 'all' || u.defaultChecked)) next[u.id] = true;
      });
      return next;
    });
  };

  const planSelCount = planUnits.filter((u) => sel[u.id]).length;
  const recSelCount = recordUnits.filter((u) => sel[u.id]).length;
  const recReadyCount = recordUnits.filter((u) => u.code === 'ready').length;
  const recConfirmCount = recordUnits.filter((u) => u.code === 'confirm').length;

  const renderKonkaCustomAction = (u: DispatchUnit) => {
    if (u.code === 'confirm') {
      return (
        <div className="act">
          <span>{u.reason}。确认车已经开走再点，只记在这台电脑上，不会改敏思达。</span>
          <div className="row">
            <Button size="small" danger onClick={() => confirmKonkaDepart(u.keys[0], true)}>
              人工确认已发车
            </Button>
          </div>
        </div>
      );
    }
    if (u.manualDeparted && u.code === 'ready') {
      return (
        <div className="act">
          <span>{u.reason}。可勾选后发群，如果点错了可以撤销。</span>
          <div className="row">
            <Button size="small" onClick={() => confirmKonkaDepart(u.keys[0], false)}>
              撤销确认
            </Button>
          </div>
        </div>
      );
    }
    if (u.code === 'signed') {
      return (
        <div className="act">
          <span>{u.reason}。可以导出保存，不会发群。</span>
        </div>
      );
    }
    return undefined;
  };

  return (
    <div className={`bd ${tab}`}>
      <header className="head">
        <div className="ttl">
          <h1>敏思达 · 康佳 / 新飞</h1>
          <span className="s">{whenText(overview?.platformMeta?.konka)}</span>
        </div>
        <div className="row">
          <Button
            size="small"
            icon={<LinkOutlined />}
            href="https://tms.konka.com/msd/login"
            target="_blank"
            rel="noopener noreferrer"
          >
            打开平台网站
          </Button>
          <Button
            size="small"
            icon={<FolderOpenOutlined />}
            onClick={() => openLocalPath(records?.exportDirs?.konka || '', true)}
          >
            打开导出目录
          </Button>
        </div>
      </header>

      {/* 获取数据（极简单行：日期 + 账号勾选 + 获取按钮，时间明细按需展开） */}
      <section className="band fetch query-panel">
        <div className="fetch-row">
          <h2 title="联网更新，改了条件需重新获取">获取数据</h2>
          <Segmented
            size="small"
            value={quickPreset}
            disabled={!!busy.query}
            options={[
              { label: '今天', value: '0' },
              { label: '近 3 天', value: '2' },
              { label: '近 7 天', value: '6' },
            ]}
            onChange={(val) => {
              const d = Number(val);
              if (Number.isFinite(d)) setDateRange('konka', dayAgo(d), today);
            }}
          />
          <DatePicker.RangePicker
            size="small"
            style={{ width: 224 }}
            allowClear={false}
            disabled={!!busy.query}
            value={[dayjs(curRange.from), dayjs(curRange.to)]}
            onChange={(vals: [Dayjs | null, Dayjs | null] | null) => {
              if (vals && vals[0] && vals[1]) {
                setDateRange('konka', vals[0].format('YYYY-MM-DD'), vals[1].format('YYYY-MM-DD'));
              }
            }}
          />
          <span className="f-sep" aria-hidden="true" />
          <div className="src-inline" role="group" aria-label="本次联网更新账号">
            <span className="src-lbl">账号</span>
            {ACCOUNTS.map(([k, name]) => {
              const on = !!srcChecked[k];
              const info = sourceInfo(k);
              return (
                <Tooltip key={k} title={`${name} · ${info.text}`}>
                  <Checkbox
                    checked={on}
                    disabled={!!busy.query}
                    onChange={(e) => setSrcChecked((prev) => ({ ...prev, [k]: e.target.checked }))}
                  >
                    {name}
                    {info.warn ? <span className="src-warn-dot">失败</span> : null}
                  </Checkbox>
                </Tooltip>
              );
            })}
            <Popover
              placement="bottomLeft"
              title="各账号最近更新时间"
              content={
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {ACCOUNTS.map(([k, name]) => {
                    const info = sourceInfo(k);
                    return (
                      <div key={k} className="src-drawer-item">
                        <b>{name}</b>
                        <span className={`s${info.warn ? ' warn-t b7' : ''}`}>{info.text}</span>
                      </div>
                    );
                  })}
                </div>
              }
            >
              <button type="button" className="src-scope-btn">
                更新时间
              </button>
            </Popover>
          </div>
          <span className="grow" />
          <div className="go">
            <Tooltip title={fetchNote}>
              <Button
                type="primary"
                size="middle"
                icon={<CloudDownloadOutlined />}
                loading={!!busy.query}
                disabled={!!busy.query || !!fetchErr}
                onClick={() => queryKonka(selectedSources)}
              >
                {busy.query ? '获取中…' : fetchLabel}
              </Button>
            </Tooltip>
            {busy.query ? (
              <Button danger type="primary" size="middle" icon={<StopOutlined />} onClick={() => cancelJobs('konka')}>
                中止
              </Button>
            ) : null}
          </div>
        </div>

        {fetchErr ? <div className="warn-t">{fetchErr}</div> : null}
        {!fetchErr && dirtyRange.konka && !busy.query ? (
          <div className="warn-t">条件已修改，下面还是上次的结果。点「{fetchLabel}」更新。</div>
        ) : null}
      </section>

      {needLoginAccs.length ? (
        <Alert
          type="warning"
          showIcon
          message={
            <span>
              <b>{needLoginAccs.map((a) => a.name).join('、')}需要登录。</b> 登录后可联网更新数据。
            </span>
          }
          action={
            needLoginAccs.length === 1 ? (
              <Button
                size="small"
                disabled={needLoginAccs[0].loginState === 'waiting'}
                onClick={() => triggerLogin('konka', needLoginAccs[0].key)}
              >
                {needLoginAccs[0].loginState === 'waiting' ? '等你在弹出的窗口里登录' : `登录${needLoginAccs[0].name}`}
              </Button>
            ) : (
              <Button size="small" onClick={() => go('accounts')}>
                去登录
              </Button>
            )
          }
        />
      ) : null}

      {kkErrors.length ? (
        <Alert
          type="warning"
          showIcon
          message={
            <span>
              <b>上次获取有账号未成功：</b>
              {kkErrors.join('；')}。重新获取后更新。
            </span>
          }
        />
      ) : null}

      {overviewErr ? <Alert type="error" showIcon message={`群发记录读取失败，暂不能预览。${overviewErr}`} /> : null}

      {/* 双分页：待发计划 / 发运记录 */}
      <div className="btabs" role="tablist">
        <button
          type="button"
          role="tab"
          className="plan"
          aria-selected={tab === 'plan'}
          onClick={() => switchTab('plan')}
        >
          待发计划
          <small>
            {planUnits.length} 处 · {fmtNum(sumField(planUnits, 'volume'), 0)} 方
            {planSelCount ? ` · 已勾 ${planSelCount}` : ''}
          </small>
        </button>
        <button
          type="button"
          role="tab"
          className="records"
          aria-selected={tab === 'records'}
          onClick={() => switchTab('records')}
        >
          发运记录
          <small>
            {recordUnits.length} 车 · 可发 {recReadyCount}
            {recConfirmCount ? ` · 待确认 ${recConfirmCount}` : ''}
            {recSelCount ? ` · 已勾 ${recSelCount}` : ''}
          </small>
        </button>
        <span className="s">取一次数，两边各用各的规则，两页分开勾选、分开导出</span>
      </div>

      {/* 本平台规则（默认单行大字标题 + 竖线分隔，点击展开第二行详细说明） */}
      {rulesOpen ? (
        <section className="band rules">
          <div className="rh">
            <h2 className="rules-title">
              本平台规则
              <span className="rules-scope-tag">{tab === 'plan' ? '还没排车的货' : '已经排了车的货'}</span>
            </h2>
            <button
              type="button"
              className="rules-toggle"
              aria-expanded={true}
              onClick={() => {
                setRulesOpen(false);
                try {
                  localStorage.setItem('console.rules.v3.konka', 'false');
                } catch {
                  // ignore
                }
              }}
            >
              收起说明 <UpOutlined />
            </button>
          </div>
          <div className="rb-expanded">
            {tabRules.map((r, idx) => (
              <div key={r.id} className="rule-col">
                <div className="rule-col-head">
                  <em className="rule-no">{idx + 1}</em>
                  <span>{r.title}</span>
                </div>
                <div className="rule-col-desc" title={r.why}>
                  {r.short}
                  {renderRuleExtra(r.id)}
                </div>
              </div>
            ))}
          </div>
        </section>
      ) : (
        <section className="band rules slim">
          <h2 className="rules-title">
            本平台规则
            <span className="rules-scope-tag">{tab === 'plan' ? '待发计划' : '发运记录'}</span>
          </h2>
          <div className="rule-strip">
            {tabRules.map((r, idx) => (
              <span key={r.id} className="rule-item" title={r.short}>
                <em className="rule-no">{idx + 1}</em>
                <b className="rule-name">{r.title}</b>
                {renderRuleExtra(r.id)}
              </span>
            ))}
          </div>
          <button
            type="button"
            className="rules-toggle"
            aria-expanded={false}
            onClick={() => {
              setRulesOpen(true);
              try {
                localStorage.setItem('console.rules.v3.konka', 'true');
              } catch {
                // ignore
              }
            }}
          >
            展开说明 <DownOutlined />
          </button>
        </section>
      )}

      {/* 筛选查看 */}
      <section className="band look">
        <div className="row">
          <h2>
            筛选查看
            <small>仅改表格显示，不联网，不影响齐套判断、分群规则和发群</small>
          </h2>
          <span className="grow" />
          <Input
            id="bq"
            size="small"
            allowClear
            prefix={<SearchOutlined style={{ color: '#94a3b8' }} />}
            aria-label="在结果中搜索"
            placeholder="车牌、司机、电话、单号、客户、地址"
            title="可以一次粘贴多个单号"
            style={{ width: 296, maxWidth: '100%' }}
            value={queryByTab[tab]}
            onChange={(e) => {
              const v = e.target.value;
              setQueryByTab((prev) => ({ ...prev, [tab]: v }));
              setPageByTab((prev) => ({ ...prev, [tab]: 1 }));
            }}
            onPaste={(e) => {
              const pasted = e.clipboardData.getData('text/plain');
              if (!/[\r\n]/.test(pasted)) return;
              e.preventDefault();
              setQueryByTab((prev) => ({ ...prev, [tab]: pasted.replace(/[\r\n]+/g, ' ').trim() }));
              setPageByTab((prev) => ({ ...prev, [tab]: 1 }));
            }}
          />
          <Button
            size="small"
            onClick={() => {
              setPickedByTab((prev) => ({ ...prev, [tab]: {} }));
              setQueryByTab((prev) => ({ ...prev, [tab]: '' }));
              setPageByTab((prev) => ({ ...prev, [tab]: 1 }));
            }}
          >
            清除筛选
          </Button>
        </div>

        <div className="fl3">
          {([1, 2, 3] as const).map((lineNo) => (
            <div key={lineNo} className="fl">
              {facets
                .filter((g) => g.line === lineNo && g.options.length > 0)
                .map((g) => (
                  <div key={g.key} className={`g${g.alert ? ' alert-g' : ''}`} role="group" aria-label={g.label}>
                    <span className="lbl">{g.label}</span>
                    <div className="opts">
                      {g.options.map((o) =>
                        o.fixed ? (
                          <label key={o.value} className="chip on fixed" title={g.fixedTip || '本页固定选项'}>
                            <input type="checkbox" checked disabled />
                            {o.value}
                            <i>{o.count}</i>
                          </label>
                        ) : (
                          <label key={o.value} className={`chip${o.on ? ' on' : ''}${o.count || o.on ? '' : ' zero'}`}>
                            <input
                              type="checkbox"
                              data-c="facet"
                              data-g={g.key}
                              data-v={o.value}
                              checked={o.on}
                              onChange={() => {
                                setPickedByTab((prev) => ({
                                  ...prev,
                                  [tab]: toggleFacet(prev[tab], g.key, o.value),
                                }));
                                setPageByTab((prev) => ({ ...prev, [tab]: 1 }));
                              }}
                            />
                            {o.value}
                            <i>{o.count}</i>
                          </label>
                        ),
                      )}
                    </div>
                  </div>
                ))}
            </div>
          ))}
        </div>
      </section>

      {/* 使用栏 */}
      <section ref={useBarRef} className="band use" id="useBar">
        <div className="row">
          <h2>使用</h2>
          <span className="picked">
            {usableCount ? (
              <>
                已选 {tab === 'plan' ? '待发计划' : '发运记录'} <b>{usableCount}</b> {unitWord}
                {noSendReason ? null : (
                  <>
                    {' '}
                    → <b>{bag.send.length}</b> 条消息
                  </>
                )}
              </>
            ) : (
              '还没有勾选'
            )}
          </span>
          {!noSendReason ? (
            <Button size="small" data-a="pickUnits" data-v="ready" onClick={() => pickUnits('ready')}>
              选可发
            </Button>
          ) : null}
          <Button size="small" data-a="pickUnits" data-v="all" onClick={() => pickUnits('all')}>
            全选当前
          </Button>
          <Button
            size="small"
            data-a="pickUnits"
            data-v="none"
            disabled={!Object.keys(sel).length}
            onClick={() => pickUnits('none')}
          >
            全部取消
          </Button>
          <Button
            size="small"
            onClick={() =>
              setFoldByTab((prev) => ({
                ...prev,
                [tab]: { one: {}, all: !allUnfolded },
              }))
            }
          >
            {allUnfolded ? '收起全部明细' : '展开全部明细'}
          </Button>
          {shut && isWide && visibleList.length > 0 ? (
            <Button size="small" onClick={() => setShut(false)}>
              显示详情
            </Button>
          ) : null}

          <span className="grow" />

          <span className={`tot${usableCount ? ' sel' : ''}`}>
            <span>
              {visibleList.length === currentTabUnits.length ? (
                <>
                  共 <b>{currentTabUnits.length}</b> {unitWord}
                </>
              ) : (
                <>
                  筛出 <b>{visibleList.length}</b> / {currentTabUnits.length} {unitWord}
                </>
              )}
            </span>
            <span>
              <b>{fmtNum(sumField(visibleList, 'qty'), 0)}</b> 台
            </span>
            <span>
              <b>{fmtNum(sumField(visibleList, 'volume'), 4)}</b> 方
            </span>
            <span>
              <b>{fmtNum(sumField(visibleList, 'gross'), 3)}</b> 吨
            </span>
          </span>

          {lastExport.konka ? (
            <Button type="link" size="small" style={{ paddingInline: 4 }} onClick={() => openLocalPath(lastExport.konka, false)}>
              打开刚导出的
            </Button>
          ) : null}

          <Button
            className="btn-emerald-outline"
            icon={<ExportOutlined />}
            disabled={!exportTargets.length || !!busy.query || !!busy.exporting}
            loading={!!busy.exporting}
            onClick={() => exportPlatform('konka', { keys: exportKeys(exportTargets) })}
          >
            {busy.exporting ? '导出中…' : `${exportName} · ${usableCount ? `已选 ${usableCount}` : `当前 ${exportTargets.length}`}`}
          </Button>

          <Tooltip title={noSendReason || undefined}>
            <Button
              className="btn-emerald-solid"
              icon={<SendOutlined />}
              disabled={!!noSendReason || !bag.send.length || !!busy.query || !!busy.exporting || !!busy.preview}
              loading={!!busy.preview}
              onClick={() => openConfirm('konka', bag.send)}
            >
              群发预览 · {bag.send.length} 条
            </Button>
          </Tooltip>
        </div>

        {bag.hidden.length || bag.elsewhere.length || (bag.blocked.length && !noSendReason) ? (
          <div className="row notes">
            {bag.hidden.length ? (
              <span>
                另有 <b>{bag.hidden.length}</b> {unitWord}已勾但被筛掉，不会导出或发群{' '}
                <Button
                  size="small"
                  style={{ marginLeft: 6 }}
                  onClick={() => {
                    const hiddenIds = new Set(bag.hidden.map((u) => u.id));
                    setSel((prev) => {
                      const next = { ...prev };
                      hiddenIds.forEach((id) => delete next[id]);
                      return next;
                    });
                    setMoved((prev) => {
                      const next = { ...prev };
                      hiddenIds.forEach((id) => delete next[id]);
                      return next;
                    });
                  }}
                >
                  取消这 {bag.hidden.length} {unitWord}勾选
                </Button>
              </span>
            ) : null}
            {bag.elsewhere.length ? (
              <span>
                另一个分页勾了 <b>{bag.elsewhere.length}</b> {unitWord}，这次不带上
              </span>
            ) : null}
            {bag.blocked.length && !noSendReason ? (
              <span>
                {[
                  blockedWait ? `${blockedWait} ${unitWord}要先点开详情确认，才能进群发预览` : '',
                  blockedNever ? `${blockedNever} ${unitWord}现在不能发，只能导出` : '',
                ]
                  .filter(Boolean)
                  .join('；')}
              </span>
            ) : null}
          </div>
        ) : null}
      </section>

      {/* 主表 + 右侧非模态详情 */}
      <div className={`work${openedUnit ? ' has' : ''}`}>
        <section className="tbl">
          {!visibleList.length ? (
            <p className="blank">
              {konkaState?.empty
                ? `选好日期和账号，点「${fetchLabel}」开始。`
                : currentTabUnits.length
                  ? `没有符合筛选条件的${tab === 'plan' ? '计划' : '车'}。`
                  : tab === 'plan'
                    ? '没有还没排车的计划。'
                    : '这个范围没有车。'}
            </p>
          ) : (
            <DispatchTable
              rows={pgInfo.rows}
              total={pgInfo.total}
              page={pgInfo.page}
              pages={pgInfo.pages}
              start={pgInfo.start}
              end={pgInfo.end}
              pageSize={pageSize}
              onPageChange={(p) => setPageByTab((prev) => ({ ...prev, [tab]: p }))}
              onPageSizeChange={(sz) => {
                setPageSize(sz);
                setPageByTab({ plan: 1, records: 1 });
              }}
              colConfig={colConfig}
              sel={sel}
              moved={moved}
              drafts={drafts}
              openId={openId}
              fold={curFold}
              onToggleUnit={(id, checked) => {
                setSel((prev) => {
                  const next = { ...prev };
                  if (checked) next[id] = true;
                  else delete next[id];
                  return next;
                });
                if (!checked) {
                  setMoved((prev) => {
                    const next = { ...prev };
                    delete next[id];
                    return next;
                  });
                }
              }}
              onTogglePage={(ids, checked) => {
                setSel((prev) => {
                  const next = { ...prev };
                  ids.forEach((id) => {
                    if (checked) next[id] = true;
                    else delete next[id];
                  });
                  return next;
                });
                if (!checked) {
                  setMoved((prev) => {
                    const next = { ...prev };
                    ids.forEach((id) => delete next[id]);
                    return next;
                  });
                }
              }}
              onToggleFoldOne={(id) =>
                setFoldByTab((prev) => {
                  const cur = prev[tab];
                  const u = visibleList.find((x) => x.id === id);
                  const curOpen =
                    cur.one[id] != null
                      ? cur.one[id]
                      : cur.all != null
                        ? cur.all
                        : !['ready', 'sent', 'repost', 'departed', 'signed'].includes(u?.code || '');
                  return { ...prev, [tab]: { ...cur, one: { ...cur.one, [id]: !curOpen } } };
                })
              }
              onOpenRow={(id) => {
                setAutoOpened(false);
                setOpenId(id);
                setShut(false);
              }}
            />
          )}
        </section>

        {openedUnit ? (
          <DetailPane
            unit={openedUnit}
            title={openedUnit.kind === 'plan' ? openedUnit.region || openedUnit.destination || '-' : openedUnit.plate || '没有车牌'}
            subtitle={
              openedUnit.kind === 'plan'
                ? `${openedUnit.account} · ${openedUnit.lines.length} 张运单 · ${fmtNum(openedUnit.volume, 4)} 方`
                : [
                    openedUnit.driver,
                    openedUnit.site,
                    openedUnit.account,
                    openedUnit.kind === 'mixed' ? `${openedUnit.keys.length} 张配载单合成 1 车` : '',
                  ]
                    .filter(Boolean)
                    .join(' · ')
            }
            customAction={renderKonkaCustomAction(openedUnit)}
            onClose={() => {
              setOpenId('');
              setShut(true);
            }}
            onConfirmUnit={(u) => {
              if (u.ack) {
                setMoved((prev) => ({ ...prev, [u.id]: u.ack! }));
                setSel((prev) => ({ ...prev, [u.id]: true }));
              }
            }}
            onUnconfirmUnit={(id) => {
              setMoved((prev) => {
                const next = { ...prev };
                delete next[id];
                return next;
              });
              setSel((prev) => {
                const next = { ...prev };
                delete next[id];
                return next;
              });
            }}
            moreSlot={
              <>
                <div className="h3">运单 {openedUnit.lines.length} 张</div>
                <ul className="lines">
                  {openedUnit.lines.map((d, idx) => {
                    const isPlan = openedUnit.kind === 'plan';
                    const metaStr = (
                      isPlan
                        ? [
                            d.dest,
                            `${fmtNum(d.qty, 0)} 台 ${fmtNum(d.volume, 4)} 方`,
                            (d.category || []).join('、'),
                            d.createdAt ? `建单 ${mdhm(d.createdAt)}` : '',
                            d.warehouses?.length ? `发货仓库 ${d.warehouses.join('、')}` : '',
                          ]
                        : [
                            d.dest,
                            `${d.basis || ''} ${fmtNum(d.qty, 0)} 台 ${fmtNum(d.volume, 4)} 方${
                              differs(d.openQty, d.qty) ? `（开单 ${fmtNum(d.openQty, 0)} 台）` : ''
                            }`,
                            (d.category || []).join('、'),
                            [d.driver, d.phone].filter(Boolean).join(' '),
                          ]
                    )
                      .filter(Boolean)
                      .join(' · ');
                    return (
                      <li key={`${d.cp}-${idx}`}>
                        <MiniBadge text={d.account} variant="acc" />
                        <span className="nw" style={{ fontWeight: 600 }}>
                          {d.cp}
                        </span>
                        <DocStatusBadge text={d.status} />
                        <span className="s">{metaStr}</span>
                        {d.address ? <span className="s brk">{d.address}</span> : null}
                      </li>
                    );
                  })}
                </ul>
                <p className="s">
                  {(openedUnit.kind === 'plan'
                    ? [`品类 ${(openedUnit.categories || []).join('、')}`]
                    : [
                        openedUnit.driver,
                        openedUnit.phone,
                        openedUnit.warehouses?.length ? `发货仓库 ${openedUnit.warehouses.join('、')}` : '',
                      ]
                  )
                    .filter(Boolean)
                    .join(' · ')}
                </p>
              </>
            }
          />
        ) : null}
      </div>
    </div>
  );
};
