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
  matchRoute,
  stepId,
  statusText,
  sumField,
  tagsOf,
  toggleFacet,
  transitDiffers,
  type FacetGroupDef,
  type FoldState,
  type PickedFacets,
} from '../core/viewModel';
import { useAppStore } from '../store/AppContext';
import type { AnntoAccountSpec, DispatchUnit, UnitLine } from '../types/api';
import { AnntoDetailPane } from '../components/AnntoDetailPane';
import { DispatchTable, type DispatchTableColumnConfig } from '../components/DispatchTable';
import { MiniBadge } from '../components/StatusBadges';

type AnntoTab = 'normal' | 'qingshui';

const DEFAULT_SITES = [
  '合肥基干中心',
  '无锡基干中心',
  '武汉基干中心',
  '重庆基干中心',
  '芜湖基干中心',
  '滁州服务中心',
  '潍坊配送中心',
];
const DOC_STATUSES = ['待到车', '待装车', '在途', '抵达', '待签收', '完成'];
const PLATE_SOURCES = ['拍照识别', '固定车牌', '近30天常用', '最大一单'];
const MAIN_SCOPE = '合肥/武汉/重庆/滁州/潍坊/芜湖/无锡自有';

const RULE_COL: Record<string, string> = {
  'annto-ready': 'whole',
  'annto-full': 'time',
  'annto-repost': 'plate',
  'annto-dedupe': 'no',
  'qs-driver': 'driver',
  'qs-ready': 'whole',
  'qs-plate': 'basis',
  'qs-repost': 'plate',
  'qs-mixed': 'code',
};

function siteKey(site?: string): string {
  return String(site || '').replace(/(基干|服务|配送)中心$/, '') || '未知中心';
}

function readStoredRulesOpen(): boolean {
  try {
    return localStorage.getItem('console.rules.v3.annto') !== 'false';
  } catch {
    return true;
  }
}

export const AnntoPage: React.FC = () => {
  const {
    overview,
    overviewErr,
    anntoState,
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
    queryAnnto,
    exportAnnto,
    openConfirm,
    openLocalPath,
    cancelJobs,
    triggerLogin,
    go,
  } = useAppStore();

  const [tab, setTab] = useState<AnntoTab>('normal');
  const [srcChecked, setSrcChecked] = useState<Record<string, boolean>>({ main: true, zhilian: true });
  const [rulesOpen, setRulesOpen] = useState<boolean>(readStoredRulesOpen);
  const [pickedByTab, setPickedByTab] = useState<Record<AnntoTab, PickedFacets>>({ normal: {}, qingshui: {} });
  const [queryByTab, setQueryByTab] = useState<Record<AnntoTab, string>>({ normal: '', qingshui: '' });
  const [pageByTab, setPageByTab] = useState<Record<AnntoTab, number>>({ normal: 1, qingshui: 1 });
  const [foldByTab, setFoldByTab] = useState<Record<AnntoTab, FoldState>>({
    normal: { one: {}, all: null },
    qingshui: { one: {}, all: null },
  });
  const [onlyCurrentTab, setOnlyCurrentTab] = useState(false);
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

  const allUnits = useMemo(() => overview?.units?.annto || [], [overview]);
  const normalUnits = useMemo(() => allUnits.filter((u) => u.page === 'normal'), [allUnits]);
  const qingshuiUnits = useMemo(() => allUnits.filter((u) => u.page === 'qingshui'), [allUnits]);

  const anntoAccountSpecs: AnntoAccountSpec[] = useMemo(
    () =>
      policy?.anntoAccounts || [
        { key: 'main', name: '青佳', sites: [], cities: [] },
        { key: 'zhilian', name: '智链', sites: ['无锡基干中心'], cities: [] },
      ],
    [policy],
  );

  const driverSites = useMemo(() => policy?.driverSites || ['芜湖清水基干中心'], [policy]);
  const excelOnlySites = useMemo(() => policy?.excelOnlySites || ['佛山基干中心'], [policy]);

  // Ensure all configured accounts default to checked
  useEffect(() => {
    setSrcChecked((prev) => {
      const next = { ...prev };
      let changed = false;
      anntoAccountSpecs.forEach((a) => {
        if (next[a.key] === undefined) {
          next[a.key] = true;
          changed = true;
        }
      });
      return changed ? next : prev;
    });
  }, [anntoAccountSpecs]);

  const selectedSourceKeys = useMemo(
    () => anntoAccountSpecs.filter((a) => srcChecked[a.key]).map((a) => a.key),
    [anntoAccountSpecs, srcChecked],
  );

  const selectedSourceNames = useMemo(
    () => anntoAccountSpecs.filter((a) => selectedSourceKeys.includes(a.key)).map((a) => a.name),
    [anntoAccountSpecs, selectedSourceKeys],
  );

  const buildFilterGroups = useMemo(() => {
    const routes = config?.wecom?.routes || [];
    const mainName = (anntoAccountSpecs.find((a) => a.key === 'main') || { name: '青佳' }).name;
    const accNames = anntoAccountSpecs.map((a) => a.name);

    const observed: Record<string, string> = {};
    normalUnits.forEach((u) => {
      if (u.site) observed[siteKey(u.site)] = u.site;
    });
    const normalSiteOpts: string[] = [];
    const seen = new Set<string>();
    DEFAULT_SITES.forEach((s) => {
      const real = observed[siteKey(s)] || s;
      if (!seen.has(real)) {
        seen.add(real);
        normalSiteOpts.push(real);
      }
    });
    Object.values(observed).forEach((real) => {
      if (!seen.has(real)) {
        seen.add(real);
        normalSiteOpts.push(real);
      }
    });

    const groupOptsFor = (t: AnntoTab): string[] => {
      const out: string[] = [];
      const push = (g?: string) => {
        const s = String(g || '').trim();
        if (s && !out.includes(s)) out.push(s);
      };
      if (t === 'qingshui') {
        driverSites.forEach((s) => {
          const hit = matchRoute(routes, 'annto', s);
          if (hit?.route?.groupName) push(hit.route.groupName);
        });
        qingshuiUnits.forEach((u) => push(u.group?.name));
        return out.length ? out : ['默认推送群'];
      }
      routes
        .filter((r) => {
          const p = String(r.platform || '').trim();
          return !p || p === '*' || p === 'annto';
        })
        .forEach((r) => push(r.groupName));
      normalUnits.forEach((u) => push(u.group?.name));
      return out.length ? out : ['默认推送群'];
    };

    return (t: AnntoTab): FacetGroupDef[] => {
      const qs = t === 'qingshui';
      const gOpts = groupOptsFor(t);
      const sites = qs ? driverSites : normalSiteOpts;
      return [
        {
          key: 'code',
          line: 1,
          label: '能不能发',
          options: ['可发', '未齐套', '齐套未核实', '待补发', '结果不明', '已发送', '未发车'].concat(
            qs ? ['新旧单混装'] : [],
          ),
          values: (u) => [u.label],
        },
        {
          key: 'note',
          line: 1,
          label: '需要留意',
          alert: true,
          hideZero: true,
          options: ([TAGS.old, TAGS.nomatch] as string[])
            .concat(qs ? [] : [TAGS.transit])
            .concat([TAGS.edited]),
          values: (u) => tagsOf(u, !!drafts[u.id]),
        },
        {
          key: 'site',
          line: 2,
          label: '发货地',
          options: sites,
          fixed: qs && sites.length <= 1,
          fixedTip: '本页固定范围',
          values: (u) => [u.site || (qs ? sites[0] : '未知中心')],
        },
        {
          key: 'account',
          line: 2,
          label: '所属账号',
          options: qs ? [mainName] : accNames,
          fixed: qs,
          fixedTip: '本页固定范围',
          values: (u) => [u.account || mainName],
        },
        {
          key: 'group',
          line: 3,
          label: '目标群',
          options: gOpts,
          fixed: gOpts.length <= 1,
          fixedTip: '在「分群与模拟」中调整',
          values: (u) => [u.group?.name || '默认推送群'],
        },
        {
          key: 'status',
          line: 3,
          label: '平台状态',
          hideZero: true,
          options: DOC_STATUSES,
          values: (u) => u.statuses.map(statusText),
        },
        {
          key: 'basis',
          line: 3,
          label: '车牌依据',
          hideZero: true,
          options: PLATE_SOURCES.concat(['平台登记']),
          values: (u) => (u.plateSource ? [u.plateSource] : []),
        },
      ];
    };
  }, [anntoAccountSpecs, config?.wecom?.routes, drafts, driverSites, normalUnits, qingshuiUnits]);

  const normalGroups = useMemo(() => buildFilterGroups('normal'), [buildFilterGroups]);
  const qingshuiGroups = useMemo(() => buildFilterGroups('qingshui'), [buildFilterGroups]);

  const visibleNormal = useMemo(
    () => filterUnits(normalUnits, normalGroups, pickedByTab.normal, queryByTab.normal),
    [normalGroups, normalUnits, pickedByTab.normal, queryByTab.normal],
  );
  const visibleQingshui = useMemo(
    () => filterUnits(qingshuiUnits, qingshuiGroups, pickedByTab.qingshui, queryByTab.qingshui),
    [qingshuiGroups, qingshuiUnits, pickedByTab.qingshui, queryByTab.qingshui],
  );

  const currentTabUnits = tab === 'normal' ? normalUnits : qingshuiUnits;
  const currentGroups = tab === 'normal' ? normalGroups : qingshuiGroups;
  const visibleList = tab === 'normal' ? visibleNormal : visibleQingshui;

  const facets = useMemo(
    () => computeFacets(currentTabUnits, currentGroups, pickedByTab[tab], queryByTab[tab]),
    [currentGroups, currentTabUnits, pickedByTab, queryByTab, tab],
  );

  const shownMap = useMemo(() => {
    const map: Record<string, boolean> = {};
    visibleNormal.forEach((u) => {
      map[u.id] = true;
    });
    visibleQingshui.forEach((u) => {
      map[u.id] = true;
    });
    return map;
  }, [visibleNormal, visibleQingshui]);

  const bag = useMemo(
    () => computeBag(allUnits, sel, shownMap, moved, onlyCurrentTab ? tab : ''),
    [allUnits, moved, onlyCurrentTab, sel, shownMap, tab],
  );

  // Pagination
  const pgInfo = useMemo(() => {
    const total = visibleList.length;
    if (!pageSize || pageSize <= 0) {
      return { rows: visibleList, total, page: 1, pages: 1, start: total ? 1 : 0, end: total };
    }
    const pages = Math.max(1, Math.ceil(total / pageSize));
    const page = Math.max(1, Math.min(pages, pageByTab[tab] || 1));
    const s = (page - 1) * pageSize;
    const e = Math.min(total, s + pageSize);
    return { rows: visibleList.slice(s, e), total, page, pages, start: total ? s + 1 : 0, end: e };
  }, [pageByTab, pageSize, tab, visibleList]);

  // Auto-open first car on wide screens (>= 1840px)
  useEffect(() => {
    const ids = pgInfo.rows.length ? pgInfo.rows.map((u) => u.id) : visibleList.map((u) => u.id);
    const next = autoOpenId(ids, openId, { shut, wide: isWide, auto: autoOpened });
    if (next !== openId) {
      setOpenId(next);
      setAutoOpened(!!next);
    }
  }, [autoOpened, isWide, openId, pgInfo.rows, setAutoOpened, setOpenId, shut, visibleList]);

  const openedUnit = useMemo(() => visibleList.find((u) => u.id === openId) || null, [openId, visibleList]);

  // Keyboard navigation: Up / Down / Escape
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

  // Rules & column rule badges
  const tabRules = useMemo(
    () => (policy?.rules || []).filter((r) => r.page === tab && r.card),
    [policy?.rules, tab],
  );

  const colConfig: DispatchTableColumnConfig = useMemo(() => {
    const qs = tab === 'qingshui';
    const ruleNumbers: Record<string, number> = {};
    tabRules.forEach((r, idx) => {
      if (RULE_COL[r.id]) ruleNumbers[RULE_COL[r.id]] = idx + 1;
    });
    const renderBasis = (text?: string) =>
      text ? <MiniBadge text={text} variant={text === PLATE_SOURCES[0] ? 'ok' : ''} /> : '-';

    return {
      rule: ruleNumbers,
      name: { basis: '车牌依据', qty: '台', no: 'CP 单号' },
      cap: {
        time: '平台叫确认时间',
        basis: '从哪认出来',
        driver: qs ? '按他合成一车' : '电话',
        to: '仓库简称 · 详细地址',
      },
      cells: (u: DispatchUnit) => {
        const none = !u.keys.length;
        const amount = (v: number | undefined, d: number) => (none ? '-' : fmtNum(v, d));
        return {
          time: u.time ? (
            <>
              <div>{mdhm(u.time)}</div>
              {u.since && md(u.since) !== md(u.time) ? <div className="s">{md(u.since)} 起装</div> : null}
            </>
          ) : (
            <>
              <div>未发车</div>
              <div className="s">建单 {md(u.createdAt)}</div>
            </>
          ),
          plate: (
            <>
              <div>
                <span className={`pl${qs ? '' : ' key'}`}>{u.plate || '未定'}</span>
              </div>
              <div className="s">
                {transitDiffers(u) ? <span className="warn-t nw">在途 {u.transitPlate} </span> : null}
                <span className="only-s">{renderBasis(u.plateSource)}</span>
              </div>
            </>
          ),
          basis: renderBasis(u.plateSource),
          driver: (
            <>
              <div>
                <span className={qs ? 'key' : ''}>{u.driver || '没有司机'}</span>
              </div>
              {u.phone ? <div className="s">{u.phone}</div> : null}
            </>
          ),
          to: (
            <>
              <div>
                <span className="el" title={u.destination || '-'}>
                  {u.destination || '-'}
                </span>
              </div>
              <div className="s">
                <span className="to1">
                  {u.fallbackName ? <MiniBadge text={TAGS.nomatch} variant="warn" /> : null}
                  <span className="el" title={u.address || ''}>
                    {u.address || ''}
                  </span>
                </span>
              </div>
            </>
          ),
          qty: amount(u.qty, 0),
          volume: <div>{amount(u.volume, 4)}</div>,
          gross: amount(u.gross, 3),
        };
      },
      sub: (d: UnitLine) => ({
        code: d.sentAt ? <MiniBadge text={`${md(d.sentAt)} 已发`} variant="red" /> : null,
        time: d.time ? mdhm(d.time) : '未发车',
        plate: <span className="nw">{d.plate || '-'}</span>,
        basis: <span className="s">在途车牌</span>,
        to: (
          <span className="el" title={[d.dest || '-', d.address].filter(Boolean).join(' · ')}>
            {[d.dest || '-', d.address].filter(Boolean).join(' · ')}
          </span>
        ),
        qty: fmtNum(d.qty, 0),
        volume: fmtNum(d.volume, 4),
        gross: d.counted ? (
          fmtNum(d.gross, 3)
        ) : (
          <span className="warn-t" title="还没装车，没有计入这一车的合计">
            未计入
          </span>
        ),
      }),
    };
  }, [tab, tabRules]);

  if (loading && !anntoState) {
    return (
      <div style={{ padding: '72px 0', textAlign: 'center' }}>
        <Spin size="large" tip="正在读取安得发运数据…" />
      </div>
    );
  }

  // Date controls & quick range
  const curRange = range.annto;
  const today = dayAgo(0);
  const quickPreset =
    curRange.to === today && curRange.from === today
      ? '0'
      : curRange.to === today && curRange.from === dayAgo(2)
        ? '2'
        : curRange.to === today && curRange.from === dayAgo(6)
          ? '6'
          : 'custom';

  const rangeErr = validateDateRange(curRange.from, curRange.to, 120);
  const fetchErr = rangeErr || (selectedSourceKeys.length ? '' : '请先勾选要更新的账号。');
  const fetchLabel = `获取安得（${
    selectedSourceNames.length === 1 ? `仅${selectedSourceNames[0]}` : selectedSourceNames.join('+') || '未选账号'
  }）`;
  const fetchNote =
    selectedSourceKeys.includes('main') || !selectedSourceKeys.length
      ? '一次拉取，同时更新普通中心与芜湖清水'
      : '只更新无锡报价线路，芜湖清水不变';

  // Account status gaps for Annto
  const anntoAccounts = accounts.filter((a) => a.platform === 'annto');
  const needLoginAccs = anntoAccounts.filter((a) => a.status === 'expired' || a.status === 'nologin');
  const accountErrors = (overview?.platformMeta?.annto?.accountErrors || []).filter(
    (e) => !needLoginAccs.some((a) => (`安得${e}`).startsWith(`安得${a.name}`)),
  );

  // Source fetch timestamps
  const sourceWhen = (key: string): { text: string; warn?: boolean } => {
    const hit = (anntoState?.scopeResults || anntoState?.accountResults || []).find((x) => (x.key || x.id) === key);
    if (anntoState?.empty || !hit) return { text: '尚未获取' };
    if (!hit.ok) return { text: '上次获取失败', warn: true };
    const n = allUnits.filter((u) => u.accountId === key).length;
    return { text: `${mdhm(hit.updatedAt || anntoState?.exportedAt)} · ${n} 车` };
  };

  // Switch tab helper
  const switchTab = (nextTab: AnntoTab) => {
    if (nextTab === tab) return;
    setTab(nextTab);
    setShut(false);
    setOpenId('');
  };

  // Quick filter from rules card
  const jumpRuleFilter = (targetTab: AnntoTab, groupKey: string, values: string[]) => {
    if (targetTab !== tab) setShut(false);
    setTab(targetTab);
    setPickedByTab((prev) => ({ ...prev, [targetTab]: { [groupKey]: values } }));
    setQueryByTab((prev) => ({ ...prev, [targetTab]: '' }));
    setPageByTab((prev) => ({ ...prev, [targetTab]: 1 }));
  };

  const renderRuleExtra = (ruleId: string) => {
    const see = (codes: string[], labelFn: (n: number) => string) => {
      const matched = currentTabUnits.filter((u) => codes.includes(u.code));
      if (!matched.length) return null;
      const labels = Array.from(new Set(matched.map((u) => u.label)));
      return (
        <>
          {' '}
          <button type="button" className="rule-link" onClick={() => jumpRuleFilter(tab, 'code', labels)}>
            {labelFn(matched.length)}
          </button>
        </>
      );
    };
    switch (ruleId) {
      case 'annto-ready':
      case 'qs-ready':
        return see(['held', 'unverified'], (n) => `${n} 车先不发`);
      case 'annto-repost':
      case 'qs-repost':
        return see(['repost'], (n) => `${n} 车待补发`);
      case 'annto-dedupe':
        return see(['sent'], (n) => `${n} 车已发送`);
      case 'qs-mixed':
        return see(['mixed'], (n) => `${n} 车待核对`);
      case 'annto-excel-only': {
        const n = anntoState?.excelOnlyCount || 0;
        return n ? (
          <>
            {' '}
            <button
              type="button"
              className="rule-link"
              disabled={!!busy.exporting}
              onClick={() => exportAnnto({ scope: 'excelOnly' })}
            >
              导出本次 {n} 车
            </button>
          </>
        ) : (
          ' 本次 0 车'
        );
      }
      default:
        return null;
    }
  };

  // Selection bag actions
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

  const toggleUnit = (id: string, checked: boolean) => {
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
  };

  const togglePageUnits = (ids: string[], checked: boolean) => {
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
  };

  const dropHiddenSelection = () => {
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
  };

  const curFold = foldByTab[tab];
  const allUnfolded = curFold.all === true;

  const usableCount = bag.usable.length;
  const exportTargets = usableCount ? bag.usable : visibleList.filter((u) => u.canExport);
  const bagParts = [
    bag.pages.normal ? { name: '普通中心', n: bag.pages.normal } : null,
    bag.pages.qingshui ? { name: '芜湖清水', n: bag.pages.qingshui } : null,
  ].filter((x): x is { name: string; n: number } => !!x);

  const tabMeta = (us: DispatchUnit[]) => {
    const readyN = us.filter((u) => u.code === 'ready').length;
    const repostN = us.filter((u) => u.code === 'repost').length;
    const selN = us.filter((u) => sel[u.id]).length;
    return `${us.length} 车 · 可发 ${readyN}${repostN ? ` · 待补发 ${repostN}` : ''}${selN ? ` · 已勾 ${selN}` : ''}`;
  };

  const blockedWait = bag.blocked.filter((u) => u.canSend).length;
  const blockedNever = bag.blocked.length - blockedWait;

  return (
    <div className={`bd ${tab}`}>
      {/* 页头 */}
      <header className="head">
        <div className="ttl">
          <h1>安得 · 数字化运营平台</h1>
          <span className="s">{whenText(overview?.platformMeta?.annto)}</span>
        </div>
        <div className="row">
          <Button
            size="small"
            icon={<LinkOutlined />}
            href="https://el.annto.com/#/microLsp/performance/dispatch-order"
            target="_blank"
            rel="noopener noreferrer"
          >
            打开平台网站
          </Button>
          <Button
            size="small"
            icon={<FolderOpenOutlined />}
            onClick={() => openLocalPath(records?.exportDirs?.annto || '', true)}
          >
            打开导出目录
          </Button>
        </div>
      </header>

      {/* 获取数据（极简单行：日期 + 账号勾选 + 获取按钮，详情按需展开） */}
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
              if (Number.isFinite(d)) setDateRange('annto', dayAgo(d), today);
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
                setDateRange('annto', vals[0].format('YYYY-MM-DD'), vals[1].format('YYYY-MM-DD'));
              }
            }}
          />
          <span className="f-sep" aria-hidden="true" />
          <div className="src-inline" role="group" aria-label="本次联网更新账号">
            <span className="src-lbl">账号</span>
            {anntoAccountSpecs.map((a) => {
              const on = !!srcChecked[a.key];
              const info = sourceWhen(a.key);
              const tip = a.sites.length
                ? `${info.text} · 仅${a.sites.join('/')} · ${a.cities.length} 城报价`
                : `${info.text} · ${MAIN_SCOPE} · ${driverSites.join('/')} · ${excelOnlySites.join('/')}仅导 Excel`;
              return (
                <Tooltip key={a.key} title={tip}>
                  <Checkbox
                    checked={on}
                    disabled={!!busy.query}
                    onChange={(e) => setSrcChecked((prev) => ({ ...prev, [a.key]: e.target.checked }))}
                  >
                    {a.name}
                    {info.warn ? <span className="src-warn-dot">失败</span> : null}
                  </Checkbox>
                </Tooltip>
              );
            })}
            <Popover
              placement="bottomLeft"
              title="账号覆盖范围与更新时间"
              content={
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxWidth: 460 }}>
                  {anntoAccountSpecs.map((a) => {
                    const info = sourceWhen(a.key);
                    return (
                      <div key={a.key} className="src-drawer-item">
                        <b>{a.name}</b>
                        <span className={`s${info.warn ? ' warn-t b7' : ''}`}>{info.text}</span>
                        <span>
                          {a.sites.length ? (
                            `仅${a.sites.join('/')} · ${a.cities.length} 城报价`
                          ) : (
                            <>
                              {MAIN_SCOPE} ·{' '}
                              <button
                                type="button"
                                className="star-btn"
                                title="切到芜湖清水分页"
                                onClick={() => switchTab('qingshui')}
                              >
                                ★{driverSites.join('/')}
                              </button>{' '}
                              · {excelOnlySites.join('/')}仅导 Excel
                            </>
                          )}
                        </span>
                      </div>
                    );
                  })}
                </div>
              }
            >
              <button type="button" className="src-scope-btn">
                账号范围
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
                onClick={() => queryAnnto(selectedSourceKeys, anntoAccountSpecs.length)}
              >
                {busy.query ? '获取中…' : fetchLabel}
              </Button>
            </Tooltip>
            {busy.query ? (
              <Button danger type="primary" size="middle" icon={<StopOutlined />} onClick={() => cancelJobs('annto')}>
                中止
              </Button>
            ) : null}
          </div>
        </div>

        {fetchErr ? <div className="warn-t">{fetchErr}</div> : null}
        {!fetchErr && dirtyRange.annto && !busy.query ? (
          <div className="warn-t">条件已修改，下面还是上次的结果。点「{fetchLabel}」更新。</div>
        ) : null}
        {anntoState?.narrow ? (
          <div className="warn-t">这批数据是旧版按条件取的，整车可能缺单。请重新获取，之后才能预览。</div>
        ) : null}
      </section>

      {/* 账号需要登录 / 上次获取报错提醒 */}
      {needLoginAccs.length ? (
        <Alert
          type="warning"
          showIcon
          message={
            <span>
              <b>{needLoginAccs.map((a) => `安得${a.name}`).join('、')}需要登录。</b> 登录后可联网更新数据。
            </span>
          }
          action={
            needLoginAccs.length === 1 ? (
              <Button
                size="small"
                disabled={needLoginAccs[0].loginState === 'waiting'}
                onClick={() => triggerLogin('annto', needLoginAccs[0].key)}
              >
                {needLoginAccs[0].loginState === 'waiting'
                  ? '等你在弹出的窗口里登录'
                  : `登录安得${needLoginAccs[0].name}`}
              </Button>
            ) : (
              <Button size="small" onClick={() => go('accounts')}>
                去登录
              </Button>
            )
          }
        />
      ) : null}

      {accountErrors.length ? (
        <Alert
          type="warning"
          showIcon
          message={
            <span>
              <b>上次获取有账号未成功：</b>
              {accountErrors.map((e) => `安得${e}`).join('；')}。重新获取后更新。
            </span>
          }
        />
      ) : null}

      {overviewErr ? <Alert type="error" showIcon message={`群发记录读取失败，暂不能预览。${overviewErr}`} /> : null}

      {/* 双分页：普通中心 / 芜湖清水 */}
      <div className="btabs" role="tablist">
        <button
          type="button"
          role="tab"
          className="normal"
          aria-selected={tab === 'normal'}
          onClick={() => switchTab('normal')}
        >
          普通中心
          <small>{tabMeta(normalUnits)}</small>
        </button>
        <button
          type="button"
          role="tab"
          className="qingshui"
          aria-selected={tab === 'qingshui'}
          onClick={() => switchTab('qingshui')}
        >
          芜湖清水
          <small>{tabMeta(qingshuiUnits)}</small>
        </button>
        <span className="s">取一次数，两边各用各的规则，勾选合并计算</span>
      </div>

      {/* 本平台规则（默认单行大字标题 + 竖线分隔，点击展开第二行详细说明） */}
      {rulesOpen ? (
        <section className="band rules">
          <div className="rh">
            <h2 className="rules-title">
              本平台规则
              {tab === 'qingshui' ? <span className="rules-scope-tag">只用于{driverSites.join('、')}</span> : null}
            </h2>
            <button
              type="button"
              className="rules-toggle"
              aria-expanded={true}
              onClick={() => {
                setRulesOpen(false);
                try {
                  localStorage.setItem('console.rules.v3.annto', 'false');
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
                  {tab === 'qingshui' ? null : <i>{r.scope}。</i>}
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
            {tab === 'qingshui' ? <span className="rules-scope-tag">芜湖清水</span> : null}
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
                localStorage.setItem('console.rules.v3.annto', 'true');
              } catch {
                // ignore
              }
            }}
          >
            展开说明 <DownOutlined />
          </button>
        </section>
      )}

      {/* 筛选查看（固定三行常展开 + 标题左色条底色隔断） */}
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
            placeholder="车牌、司机、电话、单号、仓库、地址"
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
              const clean = pasted.replace(/[\r\n]+/g, ' ').trim();
              setQueryByTab((prev) => ({ ...prev, [tab]: clean }));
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
                          <label
                            key={o.value}
                            className={`chip${o.on ? ' on' : ''}${o.count || o.on ? '' : ' zero'}`}
                          >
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

      {/* 使用栏（吸顶操作条） */}
      <section ref={useBarRef} className="band use" id="useBar">
        <div className="row">
          <h2>使用</h2>
          <span className="picked">
            {usableCount ? (
              <>
                已选{' '}
                {bagParts.map((p, idx) => (
                  <React.Fragment key={p.name}>
                    {idx > 0 ? ' + ' : ''}
                    {p.name} <b>{p.n}</b> 车
                  </React.Fragment>
                ))}{' '}
                → <b>{bag.send.length}</b> 条消息
              </>
            ) : (
              '还没有勾选'
            )}
          </span>
          <Button size="small" data-a="pickUnits" data-v="ready" onClick={() => pickUnits('ready')}>
            选可发
          </Button>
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
          <Checkbox
            checked={onlyCurrentTab}
            style={{ fontSize: 12, color: '#475569', whiteSpace: 'nowrap', flex: 'none' }}
            onChange={(e) => setOnlyCurrentTab(e.target.checked)}
          >
            仅操作当前分页
          </Checkbox>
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
                  共 <b>{currentTabUnits.length}</b> 车
                </>
              ) : (
                <>
                  筛出 <b>{visibleList.length}</b> / {currentTabUnits.length} 车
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

          {lastExport.annto ? (
            <Button
              type="link"
              size="small"
              style={{ paddingInline: 4 }}
              onClick={() => openLocalPath(lastExport.annto, false)}
            >
              打开刚导出的
            </Button>
          ) : null}

          <Button
            className="btn-emerald-outline"
            icon={<ExportOutlined />}
            disabled={!exportTargets.length || !!busy.query || !!busy.exporting}
            loading={!!busy.exporting}
            onClick={() => exportAnnto({ keys: exportKeys(exportTargets) })}
          >
            {busy.exporting ? '导出中…' : `导出 Excel · ${usableCount ? `已选 ${usableCount}` : `当前 ${exportTargets.length}`}`}
          </Button>

          <Button
            className="btn-emerald-solid"
            icon={<SendOutlined />}
            disabled={!bag.send.length || !!busy.query || !!busy.exporting || !!busy.preview}
            loading={!!busy.preview}
            onClick={() => openConfirm('annto', bag.send)}
          >
            群发预览 · {bag.send.length} 条
          </Button>
        </div>

        {bag.hidden.length || bag.elsewhere.length || bag.blocked.length ? (
          <div className="row notes">
            {bag.hidden.length ? (
              <span>
                另有 <b>{bag.hidden.length}</b> 车已勾但被筛掉，不会导出或发群{' '}
                <Button size="small" style={{ marginLeft: 6 }} onClick={dropHiddenSelection}>
                  取消这 {bag.hidden.length} 车勾选
                </Button>
              </span>
            ) : null}
            {bag.elsewhere.length ? (
              <span>
                另一个分页勾了 <b>{bag.elsewhere.length}</b> 车，这次不带上
              </span>
            ) : null}
            {bag.blocked.length ? (
              <span>
                {[
                  blockedWait ? `${blockedWait} 车要先点开详情确认，才能进群发预览` : '',
                  blockedNever ? `${blockedNever} 车现在不能发，只能导出` : '',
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
              {anntoState?.empty
                ? `选好日期和账号，点「${fetchLabel}」开始。`
                : currentTabUnits.length
                  ? '没有符合筛选条件的车。'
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
                setPageByTab({ normal: 1, qingshui: 1 });
              }}
              colConfig={colConfig}
              sel={sel}
              moved={moved}
              drafts={drafts}
              openId={openId}
              fold={curFold}
              onToggleUnit={toggleUnit}
              onTogglePage={togglePageUnits}
              onToggleFoldOne={(id) =>
                setFoldByTab((prev) => {
                  const cur = prev[tab];
                  const unit = visibleList.find((x) => x.id === id);
                  const nowOpen =
                    cur.one[id] != null
                      ? cur.one[id]
                      : cur.all != null
                        ? cur.all
                        : !['ready', 'sent', 'repost', 'departed', 'signed'].includes(unit?.code || '');
                  return {
                    ...prev,
                    [tab]: { ...cur, one: { ...cur.one, [id]: !nowOpen } },
                  };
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
          <AnntoDetailPane
            unit={openedUnit}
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
          />
        ) : null}
      </div>
    </div>
  );
};
